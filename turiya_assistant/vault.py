"""The notes folder. The only module that opens notes.

Two promises live here. A private folder is never opened, listed or written. In a note, only the bytes between
our own markers ever change.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

from .text import fold  # names are compared the way macOS and Windows disks compare them

DEFAULT_PRIVATE = ("private", "0.capture")
STATE = ".turiya-assistant/state.json"


class VaultError(Exception):
    pass


def _named_parts(path: Path) -> tuple[str, ...]:
    """The parts of a path that somebody named. macOS keeps /etc, /tmp and /var inside its own /private."""
    parts = path.parts
    if sys.platform == "darwin" and parts[:2] == ("/", "private") and parts[2:3] in (("etc",), ("tmp",), ("var",)):
        return parts[2:]
    return parts


class Vault:
    def __init__(self, root: Path, private: tuple[str, ...] = ()):
        self.private = {fold(p.strip().strip("/")) for p in (*DEFAULT_PRIVATE, *private)}
        if any(p in ("", ".", "..") or "/" in p or "\\" in p for p in self.private):
            raise VaultError("A private folder is given by its name, such as Family, and not by a path.")
        given = Path(root).expanduser().absolute()
        # Check the path as given first: resolve() follows links, and a link can lead out of a private folder.
        if self._is_private(given) or self._is_private(given.resolve()):
            raise VaultError("That folder is inside a private folder, so I will not open it.")
        self.root = given.resolve()

    def _is_private(self, path: Path) -> bool:
        return any(fold(part) in self.private for part in _named_parts(path))

    def _path(self, rel: str) -> Path:
        """The real path of a note. Follows links before it checks, so a link cannot lead into a private folder."""
        path = (self.root / rel).resolve()
        if self._is_private(Path(rel)) or self._is_private(path):
            raise VaultError(f"{rel}: this is in a private folder")
        if self.root not in path.parents:
            raise VaultError(f"{rel}: this is outside the notes folder")
        return path

    def read(self, rel: str) -> bytes:
        try:
            return self._path(rel).read_bytes()
        except FileNotFoundError:
            return b""

    def _write(self, rel: str, data: bytes) -> bool:
        """Replace the file in one step, and only if it changes."""
        path = self._path(rel)
        if path.exists() and path.read_bytes() == data:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = path.stat().st_mode & 0o777 if rel != STATE and path.exists() else 0o600
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".turiya-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.chmod(tmp, mode)
            os.replace(tmp, path)
        except BaseException:
            os.unlink(tmp)
            raise
        return True

    def write_blocks(self, rel: str, blocks: dict[str, str]) -> bool:
        """Put each block between its markers. A block that is not in the note yet goes at the end."""
        data = self.read(rel)
        for name, body in blocks.items():
            start, end = f"<!-- x:{name} -->".encode(), f"<!-- /x:{name} -->".encode()
            block = start + b"\n" + body.strip("\n").encode() + b"\n" + end
            found = data.count(start), data.count(end)
            if found == (0, 0):
                gap = b"" if not data else b"\n" if data.endswith(b"\n") else b"\n\n"
                data += gap + block + b"\n"
            elif found == (1, 1) and data.index(start) < data.index(end):
                data = data[:data.index(start)] + block + data[data.index(end) + len(end):]
            else:
                raise VaultError(f"{rel}: the x:{name} markers are damaged, so I left this note alone")
        return self._write(rel, data)

    def notes(self) -> list[str]:
        """Every Markdown note, without entering private folders, hidden folders or linked folders."""
        found, todo = [], [self.root]
        while todo:
            folder = todo.pop()
            try:
                with os.scandir(folder) as entries:
                    for entry in entries:
                        path = Path(entry.path)
                        if entry.name.startswith(".") or fold(entry.name) in self.private:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            todo.append(path)
                        # A link is skipped without a look at where it leads.
                        elif entry.name.endswith(".md") and entry.is_file(follow_symlinks=False):
                            rel = path.relative_to(self.root).as_posix()
                            try:
                                self._path(rel)
                            except VaultError:
                                continue
                            found.append(rel)
            except OSError:
                if folder == self.root:  # "found nothing" would be untrue if the whole folder cannot be read
                    raise
        return sorted(found)

    def load_state(self) -> dict:
        try:
            state = json.loads(self.read(STATE))
        except ValueError:
            return {}
        return state if isinstance(state, dict) else {}

    def save_state(self, state: dict) -> bool:
        """The state file holds copies of mail and chats, so only its owner may open it or its folder."""
        path = self._path(STATE)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        changed = self._write(STATE, (json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode())
        os.chmod(path, 0o600)  # also when nothing changed and an older run left it open to others
        return changed
