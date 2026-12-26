"""The settings file: who you are, where your notes are, what is private, your time zone, hours and bots.

TOML on Python 3.11 or newer, or the same settings as JSON on any version. Without a file, the defaults apply.
A wrong or unknown setting is an error and never skipped: a typing mistake must not open a private folder.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import tzinfo
from pathlib import Path

from .clock import named_zone, system_zone
from .collect import FOLDER as NOTES_FOLDER, SOURCES, TIMEOUT, WHATSAPP, Person
from .text import fold, safe_address
from .vault import DEFAULT_PRIVATE, VaultError, private_names

try:
    import tomllib
except ImportError:  # Python 3.9 and 3.10
    tomllib = None

FOLDER = "~/.config/turiya-assistant"
NAMES = ("config.toml", "config.json")
KNOWN = {"owner": {"name", "email"}, "notes": {"folder", "private", "include_default_private"},
         "time": {"zone", "work_start", "work_end", "brief"}, "bots": {"names"}, "sources": {"folder", "off", "timeout", "days"},
         "folder": {"paths"}, "calendar": {"file", "online", "address_file"},
         "mail": {"user", "server", "port", "folder", "password_file"},
         "whatsapp": {"file", "share_with_ai"}, "open_brain": {"enabled"}}
# The bots of a company, by the name that setup writes: what they are called, and who gets the text they read.
BOTS = {"grok": ("Grok", "xAI"), "claude": ("Claude", "Anthropic"), "gemini": ("Gemini", "Google"), "chatgpt": ("ChatGPT", "OpenAI")}
SERVER = re.compile(r"[A-Za-z0-9.-]+")
PRINTABLE = re.compile(r"[ -~]+")
BRIEF = "07:00"  # when the timer makes sure of a morning brief, if time.brief is not set
HOUR = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")


class SettingsError(Exception):
    pass


@dataclass(frozen=True)
class Mailbox:
    """Where the mail is. The password is not here: it is read when it is needed."""
    user: str
    server: str
    port: int
    folder: str
    password_file: Path | None


@dataclass(frozen=True)
class Settings:
    zone: tzinfo
    zone_name: str
    zone_found: bool = False        # True: taken from this computer. False: chosen by the person.
    source: Path | None = None      # the file, or None for the defaults
    owner: Person | None = None
    vault: Path | None = None
    private: tuple[str, ...] = DEFAULT_PRIVATE
    work_start: str = "09:00"
    work_end: str = "18:00"
    bots: tuple[str, ...] = ()
    sources: Path | None = None     # the folder with calendar.json, mail.json and chat.json
    off: tuple[str, ...] = ()       # sources that are switched off
    timeout: int = TIMEOUT          # seconds each source may take
    days: int = 7                   # how far back mail and notes go, and the calendar both ways
    folders: tuple[Path, ...] = ()  # folders of notes to read
    calendar_file: Path | None = None
    calendar_online: bool = False   # read the calendar from its private web address, which is kept elsewhere
    calendar_address_file: Path | None = None
    mail: Mailbox | None = None
    open_brain: bool = False
    brief: str = ""                 # when the morning brief is wanted. `setup` puts it into the background timer
    whatsapp: Path | None = None    # the file that the WhatsApp reader writes
    share_chats: bool = False       # may WhatsApp text go to an AI company? Only the person can say so

    @property
    def chats_stay_here(self) -> bool:
        """The notes hold WhatsApp text, or held it before it was switched off, and it may not go to a company."""
        return self.whatsapp is not None and not self.share_chats

    @property
    def company_bots(self) -> tuple[str, ...]:
        """The named bots that belong to a company."""
        return tuple(name for name in self.bots if fold(name) in {fold(bot) for bot, _ in BOTS.values()})


def _there(path: Path) -> bool:
    """Is something at this path? "I cannot tell" is an error, never "no": the file may name private folders."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError as err:
        raise SettingsError(f"{path}: {err.strerror}") from None
    return True


def find() -> Path | None:
    """The settings file in its usual place. Two files could disagree about what is private, so that is an error."""
    try:
        folder = Path(FOLDER).expanduser()
    except RuntimeError as err:
        raise SettingsError(f"{FOLDER}: {err}") from None
    for part in (*reversed(folder.parents), folder):
        if not _there(part):
            return None
        try:
            os.stat(part)  # follows a link, so a broken one on the way is an error
        except OSError as err:
            raise SettingsError(f"{part}: {err.strerror}") from None
    found = [folder / name for name in NAMES if _there(folder / name)]  # a broken link is an error, not "none"
    if len(found) > 1:
        raise SettingsError(f"{folder} holds both {' and '.join(NAMES)}. Keep one of them.")
    return found[0] if found else None


def parse(data: bytes, path: Path) -> dict:
    """What the file says. The end of its name tells if it is JSON or TOML."""
    is_json = path.suffix.lower() == ".json"
    if not is_json and tomllib is None:
        raise SettingsError(f"{path}: TOML needs Python 3.11 or newer. Write the same settings as JSON in config.json.")
    try:
        text = data.decode("utf-8")
    except ValueError:
        raise SettingsError(f"{path}: this is not UTF-8 text") from None
    try:
        raw = json.loads(text) if is_json else tomllib.loads(text)
    except (ValueError, RecursionError) as err:
        raise SettingsError(f"{path}: {err}") from None
    if not isinstance(raw, dict):
        raise SettingsError(f"{path}: the settings are not in the expected form")
    return raw


def choose_zone(name: str) -> tuple[str, tzinfo, bool]:
    """Name, zone, and whether it was detected. "auto" detects it."""
    if name == "auto":
        return (*system_zone(), True)
    zone = named_zone(name)
    if zone is None:
        raise SettingsError(f"{name!r} is not a time zone this computer knows. Use a name such as Europe/London, or auto.")
    return name, zone, False


def _build(raw: dict, source: Path | None) -> Settings:
    """The settings, checked."""
    for table, values in raw.items():
        if table not in KNOWN:
            raise SettingsError(f"there is no setting called {table}")
        if not isinstance(values, dict):
            raise SettingsError(f"{table} must be a group of settings")
        for key in values:
            if key not in KNOWN[table]:
                raise SettingsError(f"there is no setting called {table}.{key}")

    def text(table: str, key: str, default: str = "") -> str:
        value = raw.get(table, {}).get(key, default)
        if not isinstance(value, str):
            raise SettingsError(f"{table}.{key} must be text in quotes")
        return value.strip()

    def names(table: str, key: str, default: tuple[str, ...]) -> tuple[str, ...]:
        value = raw.get(table, {}).get(key, default)
        if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) and v.strip() for v in value):
            raise SettingsError(f"{table}.{key} must be a list of names in quotes")
        return tuple(v.strip() for v in value)

    def full_path(value: str, label: str) -> Path:
        try:
            path = Path(value).expanduser()
        except RuntimeError:  # ~someone who does not exist
            path = Path()
        if not path.is_absolute():
            raise SettingsError(f"{label} must be a full path, or start with ~/")
        return path

    def place(table: str, key: str = "folder") -> Path | None:
        value = text(table, key)
        return full_path(value, f"{table}.{key}") if value else None

    def number(table: str, key: str, default: int, most: int) -> int:
        value = raw.get(table, {}).get(key, default)
        if type(value) is not int or not 1 <= value <= most:
            raise SettingsError(f"{table}.{key} must be a whole number from 1 to {most}")
        return value

    def switch(table: str, key: str, default: bool) -> bool:
        value = raw.get(table, {}).get(key, default)
        if not isinstance(value, bool):
            raise SettingsError(f"{table}.{key} must be true or false")
        return value

    owner, email = text("owner", "name"), text("owner", "email").lower()
    if email and not owner:
        raise SettingsError("owner.email needs owner.name too")
    if email and not safe_address(email):
        raise SettingsError("owner.email is not a mail address")

    private = names("notes", "private", ())
    if switch("notes", "include_default_private", True):
        private = tuple(dict.fromkeys((*DEFAULT_PRIVATE, *private)))
    private_names(private)

    start, end = text("time", "work_start", "09:00"), text("time", "work_end", "18:00")
    if not HOUR.fullmatch(start) or not HOUR.fullmatch(end) or start == end:
        raise SettingsError("time.work_start and time.work_end must be two different times such as 09:00 and 18:00")
    brief = text("time", "brief")
    if brief and not HOUR.fullmatch(brief):
        raise SettingsError("time.brief must be a time such as 07:00")
    zone_name, zone, zone_found = choose_zone(text("time", "zone", "auto"))

    off = names("sources", "off", ())
    for name in off:
        if name not in (known := (*SOURCES, NOTES_FOLDER, WHATSAPP)):
            raise SettingsError(f"sources.off: there is no source called {name}. The sources are {', '.join(known)}.")

    calendar_file, online = place("calendar", "file"), switch("calendar", "online", False)
    if calendar_file and online:
        raise SettingsError("calendar.file and calendar.online are both set. Keep one of them.")
    address_file = place("calendar", "address_file")
    if address_file and not online:
        raise SettingsError("calendar.address_file needs calendar.online = true")

    mail, user = None, text("mail", "user")
    if user:
        server, box = text("mail", "server", "imap.gmail.com"), text("mail", "folder", "INBOX")
        if not SERVER.fullmatch(server):
            raise SettingsError("mail.server must be a server name such as imap.gmail.com")
        if not all(PRINTABLE.fullmatch(value) for value in (user, box)):
            raise SettingsError("mail.user and mail.folder must be plain letters, digits and signs")
        mail = Mailbox(user, server, number("mail", "port", 993, 65535), box, place("mail", "password_file"))
    elif raw.get("mail"):
        raise SettingsError("mail.user is not set")
    if (mail or calendar_file or online) and not email:
        raise SettingsError("mail and calendar need owner.email, to tell your messages from other people's")

    whatsapp, share = place("whatsapp", "file"), switch("whatsapp", "share_with_ai", False)
    if raw.get("whatsapp") and not whatsapp:
        raise SettingsError("whatsapp.file is not set")

    return Settings(zone, zone_name, zone_found, source, Person(owner, email) if owner else None, place("notes"),
                    private, start, end, names("bots", "names", ()), place("sources"), off,
                    number("sources", "timeout", TIMEOUT, 600), number("sources", "days", 7, 90),
                    tuple(full_path(value, "folder.paths") for value in names("folder", "paths", ())),
                    calendar_file, online, address_file, mail,
                    switch("open_brain", "enabled", False), brief, whatsapp, share)


def build(raw: dict, path: Path) -> Settings:
    try:
        return _build(raw, path)
    except (SettingsError, VaultError) as err:
        raise SettingsError(f"{path}: {err}") from None


def load(path: Path | None = None) -> Settings:
    """The settings in this file, or in the usual place, or the defaults if there is no file there."""
    try:
        path = path.expanduser() if path else find()
    except RuntimeError as err:  # ~someone who does not exist
        raise SettingsError(f"{path}: {err}") from None
    if path is None:
        return _build({}, None)
    try:
        data = path.read_bytes()
    except OSError as err:
        raise SettingsError(f"{path}: {err.strerror}") from None
    return build(parse(data, path), path)
