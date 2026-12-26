"""The notes folder. The only module that opens notes.

Three promises live here. A private folder is never opened, listed, written or linked to. In a note, only the bytes
between our own markers ever change. In the archive, not even those: rows are only added.
"""
from __future__ import annotations

import fcntl
import html
import json
import os
import re
import stat
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .text import fold  # names are compared the way macOS and Windows disks compare them

DEFAULT_PRIVATE = ("private", "0.capture")
OWN = ".turiya-assistant"           # our own folder in the notes folder, for its owner only
STATE = f"{OWN}/state.json"        # the last good records of each source
STATUS = f"{OWN}/status.json"      # the health of each step and source
LOCK = f"{OWN}/lock"              # held while a thought is saved
RUN_LOCK = f"{OWN}/run.lock"      # held by `run`, because the timer and the person may start it at the same moment
ARCHIVE = "Archive"                # one note for each month, such as Archive/2026-03.md
MONTH = re.compile(r"\d{4}-\d{2}\.md")
MAX_LINKS = 40  # as many as Linux follows
MARKER = re.compile(rb"<!--\s*/?\s*x\s*:", re.I)  # any marker, also one that is not written quite right
# Links are [[target|text]] and [text](target). Text from outside is escaped, so it never looks like either.
WIKI_LINK = re.compile(r"\[\[([^\[\]|\n]*(?:\|(?:(?!\[\[|\]\](?!\]))[^\n])*)?)\]\]")  # the words may hold [brackets]
ANGLED = re.compile(r"(?<!\\)(\\*)<([^<>\n]*)>")  # <address>, a link without words, and any backslashes before it
TAG = re.compile(r"[!?].*|/?(?:[a-z][a-z0-9-]*)?\s*/?", re.I)  # a comment or an HTML tag such as </b>, and no address
BLANK = re.compile(r"(?:\n(?:[ \t]*>)*|\s)*")
SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:", re.I)
OPEN_SCHEMES = ("http:", "https:", "mailto:")  # every other scheme can open something on this computer
RUNNABLE = ("data:", "file:", "javascript:", "obsidian:", "vbscript:")  # blocked also when a space follows
C0_OR_SPACE = "".join(map(chr, range(33)))
ESCAPE = re.compile(r"\\([!-/:-@\[-`{-~])")  # a backslash before punctuation stands for the punctuation alone


class VaultError(Exception):
    pass


class PrivateError(VaultError):
    pass


def _as_url(text: str) -> str:
    """As a browser reads an address: no tabs or line ends anywhere, no control characters or spaces around it."""
    return re.sub(r"[\t\r\n]", "", text).strip(C0_OR_SPACE)


def _unquote(text: str) -> str:
    """The text with its %xx decoded. On bytes, because one letter can be several %xx."""
    raw = text.encode("utf-8", "surrogateescape")
    raw = re.sub(rb"%([0-9a-fA-F]{2})", lambda code: bytes([int(code[1], 16)]), raw)
    return raw.decode("utf-8", "surrogateescape")


def _space(text: str, i: int) -> int:
    """Past the spaces and line ends from `i` on, and the ">" that starts the next line of a quote."""
    return BLANK.match(text, i).end()


def _closing(text: str, i: int, close: str, opening: str = "") -> int:
    """Where `close` is, from `i` on. Escaped characters and nested pairs are passed over. -1 if it is not there."""
    depth = 0
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == close:
            if not depth:
                return i
            depth -= 1
        elif text[i] == opening:
            depth += 1
        i += 1
    return -1


def _destination(text: str, i: int) -> tuple[str, int, bool] | None:
    """The target of the link whose "(" is at `i`, where the link ends, and if it is loose. None if no ")" closes it.

    Read as CommonMark does: <target> or a bare one with pairs of parentheses, then perhaps a title. What is no
    CommonMark link may still be one to a notes app, such as a path with spaces, so then all of it is the target.
    That is a loose one.
    """
    j, target = _space(text, i + 1), None
    if text.startswith("<", j):
        end = _closing(text, j + 1, ">")
        if end >= 0:
            target, j = text[j + 1:end], end + 1
    else:
        end, depth = j, 0
        while end < len(text) and not text[end].isspace():
            if text[end] == "\\":
                end += 1
            elif text[end] == "(":
                depth += 1
            elif text[end] == ")":
                if not depth:
                    break
                depth -= 1
            end += 1
        target, j = text[j:end], end
    if target is not None:
        k = _space(text, j)
        if k > j and k < len(text) and text[k] in "\"'(":
            end = _closing(text, k + 1, ")" if text[k] == "(" else text[k])
            k = _space(text, end + 1) if end >= 0 else len(text)
        if text.startswith(")", k):
            return target, k + 1, False
    stop = text.find("\n", i)  # only on this line: a ")" further down belongs to something else
    end = _closing(text if stop < 0 else text[:stop], i + 1, ")", "(")
    return None if end < 0 else (text[i + 1:end], end + 1, True)


def _strip_links(text: str, safe) -> str:
    """Every [text](target) whose target is not safe becomes its text. Links inside links are seen too."""
    out, opened, i = [], [], 0  # `opened` holds where in `out` each "[" is that has no "]" yet
    any_opened = False
    while i < len(text):
        ch = text[i]
        if ch == "\\":  # an escaped character, also an escaped backslash
            out.extend(text[i:i + 2])
            i += 2
            continue
        if ch == "[":
            opened.append(len(out))
            any_opened = True
        elif ch == "]":
            start = opened.pop() if opened else None
            # Also without a "[" to go with it: code spans can hide one from us and not from a notes app.
            found = _destination(text, i + 1) if any_opened and text.startswith("(", i + 1) else None
            if found and not safe(found[0], found[2]):
                i = found[1]
                if start is None:
                    out.append("]")
                    continue
                words = out[start + 1:] or list("a note")
                if start and out[start - 1] == "!" and out[max(start - 2, 0):start - 1] != ["\\"]:
                    start -= 1  # an image or embed
                out[start:] = words
                continue
        out.append(ch)
        i += 1
    return "".join(out)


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


@contextmanager
def open_own(path: Path, private: tuple[str, ...], what: str):
    """A file that only its owner can open, such as a password or chats. The errors hold neither text nor path."""
    vault = Vault(path.parent, private, what)
    try:
        vault._path(path.name)  # refuses a private folder
        # Not through a link, and without waiting if it is a pipe. The checks are on the file that was opened.
        fd = os.open(vault.root / path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except VaultError:
        raise VaultError(f"the {what} file is a link, or is in a private folder") from None
    except OSError:
        raise VaultError(f"the {what} file is missing or could not be opened") from None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):  # a folder cannot be opened below, and a pipe never ends
        os.close(fd)
        raise VaultError(f"the {what} file is not a file")
    with os.fdopen(fd, "rb") as f:
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise VaultError(f"the {what} file can be opened by others. Make it yours alone with chmod 600")
        yield f


def load_secret(path: Path, private: tuple[str, ...], what: str) -> str:
    """A password or private address."""
    with open_own(path, private, what) as f:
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

    def _span(self, rel: str, data: bytes, name: str) -> tuple[int, int] | None:
        """Where the text between these markers starts and ends, or None if the note has no such markers.

        Anything else is an error: one marker missing, two of a kind, the wrong way round, not written quite right, or
        another marker in between. Guessing could destroy what the person wrote.
        """
        start, end = f"<!-- x:{name} -->".encode(), f"<!-- /x:{name} -->".encode()
        alike = len(re.findall(rb"<!--\s*/?\s*x\s*:\s*" + name.encode() + rb"(?!\w|-(?!->))", data, re.I))
        if not alike:
            return None
        if (data.count(start), data.count(end), alike) == (1, 1, 2):
            first, last = data.index(start) + len(start), data.index(end)
            if first <= last and not MARKER.search(data, first, last):
                return first, last
        raise VaultError(f"{rel}: the x:{name} markers are damaged, so I left this note alone")

    def block(self, rel: str, name: str, no_links: bool = False) -> str:
        """The text between these markers now, or nothing. Bytes that are not UTF-8 survive the way back."""
        if no_links:
            self._no_links(rel)
        data = self.read(rel)
        span = self._span(rel, data, name)
        return data[slice(*span)].decode("utf-8", "surrogateescape") if span else ""

    def _safe_target(self, rel: str, target: str, wiki: bool, loose: bool = False) -> bool:
        """Does a link in `rel` to this target stay in the notes folder and out of private folders?

        Apps differ in how they read a target, so every reading of it must be safe. A space after the colon makes
        words such as "Note: call Bob" no address, but only in a wikilink or a loose link.
        """
        plain = ESCAPE.sub(r"\1", target)
        try:
            texts = (target, plain, html.unescape(target), html.unescape(plain))
            if loose:  # <target> and then words is no link, but an app may still take the target, with or without them
                texts += tuple(found for text in texts for found in (
                    text.strip().lstrip("<").partition(">")[0], re.sub("[<>]", "", text)))
            for read in {read for text in texts for read in (text.strip(), _as_url(text))}:
                for url in (read, _as_url(_unquote(read))):
                    scheme = SCHEME.match(url)
                    if not scheme or scheme[0].lower() in OPEN_SCHEMES:
                        continue
                    words = url[scheme.end():][:1].isspace()
                    if not (words and (wiki or loose and scheme[0].lower() not in RUNNABLE)):
                        return False
                if read.lower().startswith(OPEN_SCHEMES):
                    continue
                # A "?" starts a query for one app and is part of a file name for another, so both are checked.
                for cut in {read.split("#")[0], re.split(r"[#?]", read, maxsplit=1)[0]}:
                    path = _unquote(cut).strip()
                    # Also with "/" for "\\", as on Windows and in apps made for it.
                    for path in {p for q in (path, _as_url(path)) for p in (q, q.replace("\\", "/"))}:
                        if not path:  # a heading in this same note
                            continue
                        beside = os.path.join(os.path.dirname(rel), path)
                        # As the disk reads it and as a notes app does. They differ if a folder on the way is a link.
                        for way in {beside, os.path.normpath(beside), *([path] if wiki else ())}:
                            there = self._follow(self.root / way)  # refuses a private folder, also one on the way
                            if self.root not in there.parents and (there != self.root or way != "."):
                                return False
        except (VaultError, ValueError):  # ValueError: a zero byte
            return False
        return True

    def _safe_links(self, rel: str, body: str) -> str:
        """A link into a private folder, or out of the notes folder, becomes plain text. So does a marker in a block."""
        def wiki(m):
            before = m.string[:m.start()]
            if (len(before) - len(before.rstrip("\\"))) % 2:  # escaped, so it is no link
                return m[0]
            target, _, words = m[1].partition("|")
            if _ and target.endswith("\\"):  # in a table the "|" is written "\|"
                target = target[:-1]
            return m[0] if self._safe_target(rel, target, True) else words or "a note"

        def angled(m):
            before, target = m.groups()
            if len(before) % 2 or TAG.fullmatch(target):  # an odd one escapes the "<"
                return m[0]
            # With a space in it, it is prose or a tag with attributes, unless it starts with a scheme.
            if re.search(r"\s", target) and not SCHEME.match(_as_url(html.unescape(ESCAPE.sub(r"\1", target)))):
                return m[0]
            return m[0] if self._safe_target(rel, target, False, True) else before + "a note"

        before = None
        while before != body:  # what is left of one link can form another
            before = body
            body = _strip_links(WIKI_LINK.sub(wiki, body),
                                lambda target, loose: self._safe_target(rel, target, False, loose))
            body = ANGLED.sub(angled, body)
        # Last, because taking a link away can put a marker together.
        return re.sub(r"<(?=!--\s*/?\s*x\s*:)", "&lt;", body, flags=re.I)

    def write_blocks(self, rel: str, blocks: dict[str, str]) -> bool:
        """Put each block between its markers. A block that is not in the note yet goes at the end."""
        data = self.read(rel)
        for name, body in blocks.items():
            text = b"\n" + self._safe_links(rel, body).strip("\n").encode("utf-8", "surrogateescape") + b"\n"
            span = self._span(rel, data, name)
            if span:
                data = data[:span[0]] + text + data[span[1]:]
            else:
                gap = b"" if not data else b"\n" if data.endswith(b"\n") else b"\n\n"
                data += gap + f"<!-- x:{name} -->".encode() + text + f"<!-- /x:{name} -->\n".encode()
        return self._write(rel, data)

    def archived(self) -> dict[str, str]:
        """Every monthly archive note, oldest first. Never through a link, like our own files."""
        notes = {}
        for rel in self.listed(ARCHIVE, MONTH):
            self._no_links(rel)
            notes[rel] = self.load(rel).decode("utf-8", "surrogateescape")
        return notes

    def listed(self, folder: str, name: re.Pattern) -> list[str]:
        """The notes in one of our folders whose file name fits, in order. Never through a link."""
        try:
            return sorted(f"{folder}/{found}" for found in os.listdir(self._no_links(folder)) if name.fullmatch(found))
        except FileNotFoundError:
            return []

    def finished(self, rel: str) -> str:
        """One of our notes, to show to a bot. Never through a link. Empty if it is not there."""
        self._no_links(rel)
        return self.read(rel).decode("utf-8", "replace")

    def add_to_archive(self, rel: str, head: str, rows: str) -> bool:
        return self.add_rows(rel, "archive", head, rows)

    def add_rows(self, rel: str, name: str, head: str, rows: str) -> bool:
        """Add rows at the end of this block. Every byte that is there already stays. `head` starts a new block."""
        self._no_links(rel)
        data = self.read(rel)
        span = self._span(rel, data, name)
        if not span:
            return self.write_blocks(rel, {name: f"{head}\n{rows}"})
        gap = b"" if data[:span[1]].endswith(b"\n") else b"\n"
        text = self._safe_links(rel, rows).encode("utf-8", "surrogateescape")
        return self._write(rel, data[:span[1]] + gap + text + b"\n" + data[span[1]:])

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

    def _no_links(self, rel: str) -> Path:
        """Where one of our own files is. Never through a link: it could lead to a note, or to the notes folder."""
        path = self.root / rel
        if self._is_private(path):  # before the disk is touched at all
            raise VaultError(f"{rel}: this is in a private folder")
        if os.path.islink(path.parent) or os.path.islink(path) or self._path(rel) != path:
            raise VaultError(f"{rel}: there is a link in the way, so I will not use it")
        return path

    @contextmanager
    def lock(self, rel: str = LOCK):
        """One at a time, for a note that is read, added to and written back. Two bots may save at the same moment."""
        path = self._no_links(rel)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise VaultError(f"{rel}: this is not a file, so I will not use it")
            os.fchmod(fd, 0o600)  # also one that was there already, open to others
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)  # this also gives the lock back

    def load_own(self, rel: str) -> dict:
        """STATE or STATUS. A damaged one counts as empty."""
        self._no_links(rel)
        try:
            data = json.loads(self.read(rel))
        except (ValueError, RecursionError):
            return {}
        return data if isinstance(data, dict) else {}

    def save_own(self, rel: str, data: dict) -> bool:
        """The state file holds copies of mail and chats, so only its owner may open our files or their folder."""
        path = self._no_links(rel)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(path.parent, 0o700)
        # ASCII, because a message can hold half a character, which has no UTF-8 form.
        changed = self._write(rel, (json.dumps(data, indent=1, sort_keys=True) + "\n").encode())
        os.chmod(path, 0o600)  # also when nothing changed and an older run left it open to others
        return changed
