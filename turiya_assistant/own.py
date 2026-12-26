"""Our own files outside the notes: the settings, their backup, the record of what setup did, and the timer files.

Never through a link, for its owner only, and replaced in one step. The person's notes are never opened from here.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unicodedata
from pathlib import Path

from .vault import VaultError

MAX_BYTES = 1_000_000


def plain(text: str) -> str:
    """The text, or an error if it holds a line end, another control character or a broken letter."""
    if any(unicodedata.category(ch) in ("Cc", "Cs", "Zl", "Zp") for ch in text):
        raise VaultError("A path or name may not hold a line end or another control character.")
    return text


def shell_word(path: Path | str) -> str:
    """A path to paste into a shell, as one word whatever is in it."""
    return "'" + str(path).replace("'", "'\\''") + "'"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def no_links(path: Path, home: Path) -> Path:
    """The path itself, if no part of it that belongs to the person is a link.

    Above the home folder a link counts too, unless the system made it, such as /tmp on macOS.
    """
    plain(str(path))
    if ".." in path.parts:
        raise VaultError(f"{path}: give the path without ..")
    for part in (path, *path.parents):
        if part == home:
            break
        if os.path.islink(part) and (part == path or home in part.parents or os.lstat(part).st_uid != 0):
            raise VaultError(f"{part} is a link, so I will not write there. Give the real path.")
    return path


def read(path: Path, home: Path) -> tuple[bytes, int] | None:
    """The file and its mode, or None if it is not there."""
    no_links(path, home)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # without waiting if it is a pipe
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise VaultError(f"{path} is not a file of yours, so I will not use it.")
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise VaultError(f"{path} is too large.")
    return data, stat.S_IMODE(info.st_mode)


def make_folder(path: Path, home: Path) -> None:
    """The folder and those above it that are missing, each for its owner only."""
    no_links(path, home)
    for part in (*reversed(path.parents), path):
        if not part.is_dir():
            os.mkdir(part, 0o700)


def write(path: Path, data: bytes, home: Path, mode: int = 0o600) -> bool:
    """Replace the file in one step, and only if it changes."""
    if read(path, home) == (data, mode):
        return False
    make_folder(path.parent, home)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".turiya-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(fd)
        os.chmod(tmp, mode)
        os.replace(tmp, path)  # a link that appears here now is replaced and not followed
    except BaseException:
        os.unlink(tmp)
        raise
    return True


def take_away(path: Path, home: Path) -> None:
    """Delete one file that we made."""
    no_links(path, home)
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def free_name(path: Path) -> Path:
    """Where a file that somebody has edited is kept: NAME.kept, or NAME.kept-2 if that is taken."""
    n, found = 1, path.with_name(f"{path.name}.kept")
    while os.path.lexists(found):
        n += 1
        found = path.with_name(f"{path.name}.kept-{n}")
    return found


def set_aside(path: Path, home: Path) -> Path:
    """Rename a file that somebody has edited, so that nothing they wrote is lost."""
    no_links(path, home)
    kept = free_name(path)
    os.rename(path, kept)
    return kept


# What setup did, so that undo can take back exactly that. All three stand next to the settings file.

def record_path(settings: Path) -> Path:
    return settings.with_name(f"{settings.name}.setup.json")


def backup_path(settings: Path) -> Path:
    return settings.with_name(f"{settings.name}.before-setup")


def load_record(settings: Path, home: Path) -> dict | None:
    """The record, or None if setup did not change anything here."""
    path = record_path(settings)
    found = read(path, home)
    if found is None:
        return None
    try:
        record = json.loads(found[0])
        file, timer = record["settings"], record["timer"]
        good = type(record["version"]) is int and record["version"] == 1 and set(record) == {"version", "settings", "timer"}
        if file is not None:
            good = good and (type(file["created"]), type(file["edited"]), type(file["mode"]), type(file["written"])) == (
                bool, bool, int, list) and 0 <= file["mode"] <= 0o777
        if timer is not None:
            good = good and os.path.isabs(timer["python"]) and all(isinstance(one, list) for one in timer["files"].values())
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        good = False
    if not good:
        raise VaultError(f"{path} is damaged, so I do not know what setup changed. I left everything as it is. "
                         f"If there was a settings file before setup, it is in {backup_path(settings)}.")
    return record


def save_record(settings: Path, record: dict, home: Path) -> None:
    write(record_path(settings), (json.dumps(record, indent=1, sort_keys=True) + "\n").encode(), home)
