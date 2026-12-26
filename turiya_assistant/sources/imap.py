"""A mailbox over IMAP, read-only.

The folder is opened with EXAMINE, which gives no right to change it, and messages are read with BODY.PEEK, which
does not mark them as read. A test fails if this module calls anything that could change a mailbox.
The password and the server's words never go into an error.
"""
from __future__ import annotations

import imaplib
import re
import socket
import ssl
from collections.abc import Iterator
from contextlib import suppress
from datetime import datetime, timedelta, timezone, tzinfo
from email import message_from_bytes
from email.errors import HeaderParseError
from email.header import decode_header
from email.message import Message
from email.utils import getaddresses
from html.parser import HTMLParser

from ..collect import TIMED_OUT, SourceError
from ..settings import Mailbox

MAX_MESSAGES = 200       # the newest ones
MAX_BYTES = 65_536       # of each message; the rest is not fetched
MAX_TOTAL = (MAX_MESSAGES + 10) * 2 * MAX_BYTES  # of everything the server sends in one visit
MAX_PEOPLE = 50          # of each message
MAX_TEXT = 4_000
BATCH = 25
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")  # in every language
ARRIVED = re.compile(rb'INTERNALDATE "([ \d]\d)-(\w{3})-(\d{4}) (\d\d):(\d\d):(\d\d) ([+-])(\d\d)(\d\d)"')
NUMBER = re.compile(rb"\bUID (\d+)")
# Where the earlier message starts in a reply. Its requests were made by somebody else.
EARLIER = re.compile(r"^(?:On\b[^\n]*(?:\n[^\n]+)?\bwrote:\s*$|-{2,} ?Original Message ?-{2,})", re.M)


class _Server(imaplib.IMAP4_SSL):
    received = 0  # bytes so far

    def read(self, size: int) -> bytes:
        if size > 2 * MAX_BYTES:  # the server announces this number, and we asked for less
            raise SourceError("the mail server sent more than it was asked for")
        return self._counted(super().read(size))

    def readline(self) -> bytes:
        return self._counted(super().readline())

    def _counted(self, data: bytes) -> bytes:
        self.received += len(data)
        if self.received > MAX_TOTAL:  # many small answers must not add up without end
            raise SourceError("the mail server sent more than it was asked for")
        return data


def _words(value) -> str:
    """A header as text. A sender can write any nonsense here."""
    out = []
    try:
        for part, charset in decode_header(str(value)):
            out += [_decode(part, charset) if isinstance(part, bytes) else part]
    except (HeaderParseError, ValueError):
        return str(value)
    return "".join(out)


def _decode(data: bytes, charset: str | None) -> str:
    try:
        return data.decode(charset or "utf-8", "replace")
    except (LookupError, ValueError):  # a character set that does not exist
        return data.decode("utf-8", "replace")


def _people(message: Message, *headers: str) -> list[dict[str, str]]:
    # Split into addresses first, and only then decoded: a decoded name can hold a comma or an address.
    raw = [str(value) for header in headers for value in message.get_all(header, [])]
    return [{"name": _words(name).strip() or email, "email": email}
            for name, email in getaddresses(raw) if email.strip()][:MAX_PEOPLE]


class _Html(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.out: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs) -> None:
        self.hidden += tag in ("script", "style")
        self.out += ["\n"] if tag in ("br", "p", "div", "tr", "li", "h1", "h2", "h3") else []

    def handle_endtag(self, tag) -> None:
        self.hidden -= tag in ("script", "style") and self.hidden > 0

    def handle_data(self, data) -> None:
        self.out += [] if self.hidden else [" ".join(data.split()) + " "]


def _body(message: Message) -> str:
    """The plain text, or the web page as text. Attachments are not read."""
    found = {}
    for part in message.walk():
        kind = part.get_content_type()
        if kind in ("text/plain", "text/html") and part.get_content_disposition() != "attachment":
            found.setdefault(kind, part)
    part = found.get("text/plain") or found.get("text/html")
    if part is None:
        return ""
    text = _decode(part.get_payload(decode=True) or b"", part.get_content_charset())
    if part.get_content_type() == "text/html":
        page = _Html()
        page.feed(text)
        text = "".join(page.out)
    return _own_words(text)


def _own_words(text: str) -> str:
    """Without the earlier messages below it, and with the lines that were only wrapped joined again."""
    text = text.replace("\r\n", "\n")
    earlier = EARLIER.search(text)
    lines = (text[:earlier.start()] if earlier else text).split("\n")
    out, wrapped = "", False
    for line in lines:
        if line.startswith(">"):
            wrapped = False
            continue
        out += (" " if wrapped and line.strip() else "\n") + line.strip()
        wrapped = len(line) >= 60
    return out.strip()[:MAX_TEXT]


def _record(number: str, when: datetime, raw: bytes) -> dict:
    record = {"id": f"m-{number}", "time": when.isoformat(), "link": ""}
    try:
        message = message_from_bytes(raw)
        sender = _people(message, "From") or [{"name": "Unknown", "email": ""}]
        return {**record, "from": sender[0], "to": _people(message, "To", "Cc"),
                "title": _words(message.get("Subject", "")), "text": _body(message)}
    except Exception:  # one odd message must not hide the others, and it must not go missing either
        return {**record, "from": {"name": "Unknown", "email": ""}, "to": [],
                "title": "(this message could not be read)", "text": ""}


def _arrived(meta: bytes, zone: tzinfo) -> datetime:
    """When the server got the message. The Date header is the sender's own claim."""
    m = ARRIVED.search(meta)
    if not m:
        raise ValueError("no arrival time")
    offset = timedelta(hours=int(m[8]), minutes=int(m[9])) * (-1 if m[7] == b"-" else 1)
    when = datetime(int(m[3]), MONTHS.index(m[2].decode().title()) + 1, int(m[1]), int(m[4]), int(m[5]), int(m[6]),
                    tzinfo=timezone(offset))
    return when.astimezone(zone).replace(tzinfo=None)


def _ok(answer: tuple[str, list]) -> list:
    if answer[0] != "OK":
        raise SourceError("the mail server refused a request")
    return answer[1]


def _messages(server: _Server, numbers: list[bytes]) -> Iterator[tuple[bytes, bytes]]:
    """What the server says about each message, and its first bytes."""
    for n in range(0, len(numbers), BATCH):
        data = _ok(server.uid("FETCH", b",".join(numbers[n:n + BATCH]).decode("ascii"),
                              f"(UID INTERNALDATE BODY.PEEK[]<0.{MAX_BYTES}>)"))
        for i, part in enumerate(data):
            if isinstance(part, tuple):  # the facts may stand before the message or after it
                after = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
                yield part[0] + b" " + after, part[1]


def _quoted(text: str) -> str:
    """One argument of a command. imaplib quotes the password itself, and nothing else."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _read(server: _Server, box: Mailbox, password: str, zone: tzinfo, now: datetime, days: int) -> list[dict]:
    try:
        server.login(_quoted(box.user), password)
    except (imaplib.IMAP4.abort, OSError):
        raise
    except (imaplib.IMAP4.error, ValueError):  # its message holds the server's answer
        raise SourceError("the mail server refused the sign-in") from None
    if server.select(_quoted(box.folder), readonly=True)[0] != "OK":  # EXAMINE
        raise SourceError("the mail folder could not be opened")
    first = now.date() - timedelta(days=days)
    since = first - timedelta(days=1)  # the server counts days in a time zone of its own
    found = _ok(server.uid("SEARCH", "SINCE", f"{since.day}-{MONTHS[since.month - 1]}-{since.year}"))
    every = b" ".join(line for line in found if line).split()  # the answer can come in more than one line
    numbers = sorted(every, key=int)[-MAX_MESSAGES:]
    validity = (server.response("UIDVALIDITY")[1] or [None])[0] or b"0"
    out = []
    for meta, raw in _messages(server, numbers):
        number, when = NUMBER.search(meta), _arrived(meta, zone)
        if number is None:
            raise ValueError("no number")
        if when.date() >= first:
            out += [_record(f"{validity.decode('ascii')}.{number[1].decode('ascii')}", when, raw[:MAX_BYTES])]
    return out


def _close(server: _Server, worked: bool) -> None:
    """Says goodbye only after a visit that worked. After a failure the server may never answer, or may still be
    sending, so waiting for it would take a second time limit.
    """
    if worked:
        try:
            server.logout()
            return
        except (imaplib.IMAP4.error, OSError, SourceError):
            pass  # logout() closes the connection only when it works
    with suppress(OSError):
        server.shutdown()


def records(box: Mailbox, password: str, zone: tzinfo, now: datetime, days: int, timeout: float) -> list[dict]:
    if any(ch < " " or ch > "~" for ch in password):
        raise SourceError("the mail password holds a character that cannot be sent")
    server, worked = None, False
    try:
        server = _Server(box.server, box.port, ssl_context=ssl.create_default_context(), timeout=timeout)
        found = _read(server, box, password, zone, now, days)
        worked = True
        return found
    except (socket.timeout, TimeoutError):  # two names on Python 3.9
        raise SourceError(TIMED_OUT) from None
    except ssl.SSLCertVerificationError:
        raise SourceError("the mail server's certificate is not valid") from None
    except OSError:
        raise SourceError("the mail server could not be reached") from None
    except (imaplib.IMAP4.error, ValueError, OverflowError):
        raise SourceError("the mail server's answer made no sense") from None
    finally:
        if server is not None:
            _close(server, worked)
