"""The notes folder. The only module that opens notes.

Two promises live here. A private folder is never opened, listed or written. In a note, only the bytes between
our own markers ever change.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from pathlib import Path

from .text import fold  # names are compared the way macOS and Windows disks compare them

DEFAULT_PRIVATE = ("private", "0.capture")
OWN = ".turiya-assistant"           # our own folder in the notes folder, for its owner only
STATE = f"{OWN}/state.json"        # the last good records of each source
STATUS = f"{OWN}/status.json"      # the health of each step and source
MAX_LINKS = 40  # as many as Linux follows


class VaultError(Exception):
    pass


class PrivateError(VaultError):
    pass


def private_names(names: tuple[str, ...]) -> frozenset[str]:
    """Folder names, ready to compare."""
    folded = frozenset(fold(name.strip().strip("/")) for name in names)
    if any(name in ("", ".", "..") or "/" in name or "\\" in name for name in folded):
        raise VaultError("A private folder is given by its name, such as Family, and not by a path.")
    return folded


def _named_parts(path: Path) -> tuple[str, ...]:
    """The parts of a path that somebody named. macOS keeps /etc, /tmp and /var inside its own /private.

    Not when ".." comes straight after: /private/var/.. is /private itself.
    """
    parts = path.parts
    if (sys.platform == "darwin" and parts[:2] == ("/", "private") and parts[2:3] in (("etc",), ("tmp",), ("var",))
            and parts[3:4] != ("..",)):
        return parts[2:]
    return parts


def load_secret(path: Path, private: tuple[str, ...], what: str) -> str:
    """A password or private address from a file that only its owner can open. The errors hold neither text nor path."""
    vault = Vault(path.parent, private, what)
    try:
        vault._path(path.name)  # refuses a private folder
        # Not through a link, and without waiting if it is a pipe. The checks are on the file that was opened.
        fd = os.open(vault.root / path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except VaultError:
        raise VaultError(f"the {what} file is a link, or is in a private folder") from None
    except OSError:
        raise VaultError(f"the {what} file is missing or could not be opened") from None
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise VaultError(f"the {what} file can be opened by others. Make it yours alone with chmod 600")
        data = f.read(10_000)
    try:
        return data.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise VaultError(f"the {what} file is not text") from None


class Vault:
    def __init__(self, root: Path, private: tuple[str, ...] = DEFAULT_PRIVATE, kind: str = "notes"):
        self.kind = kind  # what the folder holds, for messages
        self.private = private_names(private)
        try:
            given = Path(root).expanduser().absolute()
        except RuntimeError as err:  # ~someone who does not exist
            raise VaultError(f"{root}: {err}") from None
        try:
            self.root = self._follow(given)
        except PrivateError:
            raise VaultError("That folder is inside a private folder, so I will not open it.") from None

    def _is_private(self, path: Path) -> bool:
        return any(fold(part) in self.private for part in _named_parts(path))

    def _follow(self, path: Path) -> Path:
        """Like Path.resolve(), but one link at a time, and it refuses before it looks inside a private folder.

        resolve() shows only where a chain of links ends. A link in the middle can sit in a private folder.
        """
        if self._is_private(path):  # before the disk is touched at all
            raise PrivateError
        here, todo, links = Path(path.anchor), list(reversed(path.parts[1:])), 0
        while todo:
            part = todo.pop()
            if part == "..":
                here = here.parent
                if self._is_private(here):  # going up can land in one, such as /private on macOS
                    raise PrivateError
                continue
            here /= part
            # With the next part, because on macOS /private alone does not yet say if it is the system's own.
            if self._is_private(here / todo[-1] if todo else here):
                raise PrivateError
            try:
                target = Path(os.readlink(here))
            except OSError:  # not a link, or not there yet
                continue
            links += 1
            if links > MAX_LINKS:
                raise VaultError(f"{path.name}: too many links, one after another")
            if target.is_absolute():
                here = Path(target.anchor)
                todo.extend(reversed(target.parts[1:]))
            else:
                here = here.parent
                todo.extend(reversed(target.parts))
        if self._is_private(here):
            raise PrivateError
        return here

    def _path(self, rel: str) -> Path:
        """The real path of a note. No part of the way there, links included, may be in a private folder."""
        try:
            path = self._follow(self.root / rel)
        except PrivateError:
            raise VaultError(f"{rel}: this is in a private folder") from None
        if self.root not in path.parents:
            raise VaultError(f"{rel}: this is outside the {self.kind} folder")
        return path

    def load(self, rel: str, limit: int = -1) -> bytes:
        """The file, or its first `limit` bytes."""
        with open(self._path(rel), "rb") as f:
            return f.read(limit)

    def changed(self, rel: str) -> float:
        """When the file last changed, in seconds since 1970."""
        return self._path(rel).stat().st_mtime

    def read(self, rel: str) -> bytes:
        """Like load(), but a file that is not there is empty."""
        try:
            return self.load(rel)
        except FileNotFoundError:
            return b""

    def _write(self, rel: str, data: bytes) -> bool:
        """Replace the file in one step, and only if it changes."""
        path = self._path(rel)
        if path.exists() and path.read_bytes() == data:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        mode = path.stat().st_mode & 0o777 if not rel.startswith(f"{OWN}/") and path.exists() else 0o600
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

    def notes(self, endings: tuple[str, ...] = (".md",)) -> list[str]:
        """Every Markdown note, or every file with one of these endings, without entering private folders, hidden folders or linked folders."""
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
                        elif entry.name.endswith(endings) and entry.is_file(follow_symlinks=False):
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

    def _own(self, rel: str) -> Path:
        """Where one of our own files is. Never through a link: it could lead to a note, or to the notes folder."""
        path = self.root / rel
        if os.path.islink(self.root / OWN) or os.path.islink(path) or self._path(rel) != path:
            raise VaultError(f"{rel}: there is a link in the way, so I will not use it")
        return path

    def load_own(self, rel: str) -> dict:
        """STATE or STATUS. A damaged one counts as empty."""
        self._own(rel)
        try:
            data = json.loads(self.read(rel))
        except (ValueError, RecursionError):
            return {}
        return data if isinstance(data, dict) else {}

    def save_own(self, rel: str, data: dict) -> bool:
        """The state file holds copies of mail and chats, so only its owner may open our files or their folder."""
        path = self._own(rel)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        # ASCII, because a message can hold half a character, which has no UTF-8 form.
        changed = self._write(rel, (json.dumps(data, indent=1, sort_keys=True) + "\n").encode())
        os.chmod(path, 0o600)  # also when nothing changed and an older run left it open to others
        return changed
