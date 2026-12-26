"""`setup` and `undo`.

Setup takes six steps: Detect, Ask, Preview, Write, Test, Finish. It writes nothing before a yes, keeps a copy of the
settings file that was there, and records what it did next to it. Undo takes back exactly that.
Neither of them uses AI or the network, and undo never opens the notes folder.
"""
from __future__ import annotations

import json
import os
import pwd
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import doctor, door, edit, own, settings, sources, timers
from .clock import system_zone
from .collect import SourceError
from .settings import BOTS, HOUR, Settings, SettingsError
from .sources import whatsapp
from .text import clean, fold, safe_address
from .timers import Machine
from .vault import Vault, VaultError, private_names

KINDS = ("folder", "calendar", "mail", "whatsapp")
CHATS = "~/.local/share/turiya-whatsapp/messages.jsonl"  # where the reader writes, unless told otherwise
TERMS = "https://www.whatsapp.com/legal/terms-of-service"
GUIDES = Path(__file__).resolve().parents[1] / "docs"
NEW_NOTES = "~/Notes"
OBSIDIAN = (".config/obsidian/obsidian.json", "Library/Application Support/obsidian/obsidian.json",  # its own list of folders
            ".var/app/md.obsidian.Obsidian/config/obsidian/obsidian.json")
HEAD = "# Settings for turiya-assistant, made by `turiya-assistant setup`. All of them: config.example.toml\n"
STOPPED = "Stopped. Nothing was changed."


@dataclass
class Choices:
    """The answers. They start as the recommended ones, and those are what is set already, if anything is."""
    notes: str
    brief: str
    private: list[str] = field(default_factory=list)   # names to add
    sources: tuple[str, ...] = ()
    owner: str = ""
    email: str = ""
    folders: list[str] = field(default_factory=list)
    calendar: str = ""                                 # an .ics file, or "online"
    address_file: str = ""
    mail_user: str = ""
    password_file: str = ""
    whatsapp: str = ""                                 # the chat file, also if it was set before and is off now
    share: bool = False                                # may chat text go to an AI company?
    reader: str = "none"
    bot: str = "none"
    background: bool = False

    @property
    def chats_stay_here(self) -> bool:
        return bool(self.whatsapp) and not self.share


@dataclass
class Found:
    """What is on this computer now."""
    path: Path                      # the settings file
    old: tuple[bytes, int] | None   # what it holds, and its mode
    raw: dict
    now: Settings
    record: dict | None
    timer: dict[Path, bytes]        # every timer file that is there
    blocked: str                    # why there can be no timer: a link in the way
    vaults: list[str]               # folders that Obsidian knows


# Step 1, Detect

def settings_path(given: Path | None, undo: bool = False) -> Path:
    """The settings file to work on: the one given, the one in its usual place, or else where a new one goes."""
    try:
        if given:
            return given.expanduser().absolute()  # with any "..", which no_links() refuses: after a link it leads elsewhere
        folder = Path(settings.FOLDER).expanduser()
    except RuntimeError as err:  # ~someone who does not exist
        raise VaultError(f"{given or settings.FOLDER}: {err}") from None
    if undo:  # the file itself may be gone, or be damaged
        known = [folder / name for name in settings.NAMES if os.path.lexists(own.record_path(folder / name))]
        if len(known) == 1:
            return known[0]
    return settings.find() or folder / settings.NAMES[settings.tomllib is None]


def _obsidian(home: Path, private: tuple[str, ...]) -> list[str]:
    """The folders in Obsidian's own list. No folder is searched, and a private one is not looked at."""
    found = []
    for place in OBSIDIAN:
        try:
            there = own.read(home / place, home)  # bounded, and not through a link
            listed = [one["path"] for one in json.loads(there[0])["vaults"].values()] if there else []
        except (VaultError, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue
        for path in listed:
            try:
                if isinstance(path, str) and os.path.isdir(Vault(Path(own.plain(path)), private).root):
                    found.append(path)
            except (VaultError, OSError, ValueError):
                continue
    return list(dict.fromkeys(found))


def detect(path: Path, machine: Machine) -> Found:
    old = own.read(path, machine.home)
    raw = settings.parse(old[0], path) if old else {}
    now = settings.build(raw, path)
    vaults = []
    for name in _obsidian(machine.home, now.private):
        try:
            vaults.append(_notes_folder(name, now.private, machine))
        except (VaultError, OSError):
            continue
    record = own.load_record(path, machine.home)
    timer, blocked = _timer_files(machine, record)
    return Found(path, old, raw, now, record, timer, blocked, vaults)


def _timer_files(machine: Machine, record: dict | None) -> tuple[dict[Path, bytes], str]:
    """The timer files, and what is in the way. A link there stops us only if setup made a timer: else it is not ours."""
    try:
        return timers.installed(machine), ""
    except VaultError as err:
        if record and record["timer"]:
            raise
        return {}, str(err)


def _account_name() -> str:
    try:
        return own.plain(pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0].strip())
    except (KeyError, VaultError):
        return ""


def _set_up(now: Settings) -> dict:
    return {"folder": now.folders, "calendar": now.calendar_file or now.calendar_online, "mail": now.mail, "whatsapp": now.whatsapp}


def recommend(found: Found, vault: Path | None = None, private: tuple[str, ...] = ()) -> Choices:
    raw, now = found.raw, found.now

    def said(table: str, key: str, default=""):
        return raw.get(table, {}).get(key, default)

    known = [key for key, (name, _) in BOTS.items() if fold(name) in map(fold, now.bots) and not now.chats_stay_here]
    set_up = _set_up(now)
    here = settings.FOLDER
    return Choices(
        notes=(str(vault) if str(vault).startswith("~") else str(vault.absolute())) if vault else
        said("notes", "folder") or (found.vaults[0] if len(found.vaults) == 1 else NEW_NOTES),
        brief=now.brief or settings.BRIEF, private=list(private),
        sources=tuple(name for name in KINDS if set_up[name] and name not in now.off),
        owner=said("owner", "name") or _account_name(), email=said("owner", "email"),
        folders=list(said("folder", "paths", [])),
        calendar="online" if now.calendar_online else said("calendar", "file"),
        address_file=said("calendar", "address_file") if now.calendar_online else f"{here}/calendar-address",
        mail_user=said("mail", "user"), password_file=said("mail", "password_file") if now.mail else f"{here}/mail-password",
        whatsapp=said("whatsapp", "file"), share=now.share_chats,
        reader="company" if known else "none", bot=known[0] if known else "none",
        background=bool(timers.ours(found.timer, found.path)))


# What an answer must be. Each of these returns the answer, or raises with the reason.

def _full(answer: str) -> Path:
    try:
        path = Path(own.plain(answer)).expanduser()
    except RuntimeError as err:
        raise VaultError(f"{answer}: {err}") from None
    if not path.is_absolute():
        raise VaultError("Give a full path, or one that starts with ~/")
    return path


def _notes_folder(answer: str, private: tuple[str, ...], machine: Machine) -> str:
    path = own.no_links(_full(answer), machine.home)
    if path in (machine.home, Path(path.anchor)):
        raise VaultError("Give a folder of its own for the notes, such as ~/Notes. Everything in it is searched.")
    Vault(path, private)  # refuses a private folder
    if path.exists() and not path.is_dir():
        raise VaultError(f"{path} is a file and not a folder.")
    if not path.parent.is_dir():
        raise VaultError(f"There is no folder at {path.parent}, so I will not make one inside it.")
    return answer


def _names(answer: str) -> list[str]:
    names = [own.plain(name).strip() for name in answer.split(",") if name.strip()] if fold(answer) != "none" else []
    private_names(tuple(names))
    return names


def _kinds(answer: str) -> tuple[str, ...]:
    chosen = {fold(name.strip()) for name in answer.split(",") if name.strip()} - {"none"}
    if chosen - set(KINDS):
        raise VaultError(f"Choose from {', '.join(KINDS)}, with commas between them, or none.")
    return tuple(name for name in KINDS if name in chosen)


def _one_of(*allowed: str) -> Callable[[str], str]:
    def check(answer: str) -> str:
        if fold(answer) not in allowed:
            raise VaultError(f"Choose one of: {', '.join(allowed)}.")
        return fold(answer)
    return check


def _yes(answer: str) -> bool:
    return _one_of("y", "yes", "n", "no")(answer) in ("y", "yes")


def _time(answer: str) -> str:
    if not HOUR.fullmatch(answer):
        raise VaultError("Give a time such as 07:00.")
    return answer


def _text(answer: str) -> str:
    if not own.plain(answer):
        raise VaultError("This is needed.")
    return answer


def _address(answer: str) -> str:
    if not safe_address(answer):
        raise VaultError("Give a mail address such as alex@acme.example.")
    return answer


def _file(answer: str) -> str:
    _full(answer)
    return answer


def _calendar(answer: str, private: tuple[str, ...]) -> str:
    if fold(answer) == "online":
        return "online"
    there = False
    if answer.lower().endswith(".ics"):
        path = _full(answer)
        there = Vault(path.parent, private, "calendar")._path(path.name).is_file()  # refuses a private folder first
    if not there:
        raise VaultError("Give an .ics file that is there, or the word online.")
    return answer


def _chat_file(answer: str, private: tuple[str, ...], machine: Machine) -> str:
    """The file, or nothing for none."""
    if fold(answer) == "none":
        return ""
    path = _full(answer)
    if ".." not in path.parts:  # else no_links() says so. A private folder is refused before the disk is touched
        Vault(path.parent, private, "chat")._path(path.name)
    own.no_links(path, machine.home)
    try:
        whatsapp.check(path, private, system_zone()[1])
    except SourceError as err:
        raise VaultError(f"{err}. Give the file that the reader writes, or none.") from None
    return answer


# Step 2, Ask

class Terminal:
    def __init__(self, ask: Callable[[str], str] = input, say: Callable[[str], None] = print):
        self.ask, self.out = ask, say

    def say(self, text: str = "") -> None:
        """Spaces stay as they are. A path can hold codes that a terminal would obey, so those are shown as "?"."""
        self.out("".join(ch if ch == "\n" or unicodedata.category(ch)[0] != "C" else "?" for ch in text))

    def question(self, text: str, default: str, check: Callable):
        """Asks until the answer is one that can be used. Enter takes the recommended one."""
        while True:
            try:
                return check(self.ask(f"{text}{f' [{clean(default, 4096)}]' if default else ''}: ").strip() or default)
            except (VaultError, SettingsError) as err:
                self.say(f"  {err}")
            except UnicodeError:
                self.say("  That was not UTF-8 text.")


def ask_all(term: Terminal, c: Choices, found: Found, machine: Machine) -> Choices:
    """At most seven questions. A choice may need a detail, such as which file."""
    term.say("Seven questions at most. Press Enter to take the answer in [brackets], which is the recommended one.\n")
    private = tuple(dict.fromkeys((*found.now.private, *c.private)))

    term.say("1 of 7. Where should your notes live? An Obsidian folder or any other. A new one is made if it is not there.")
    for one in found.vaults:
        term.say(f"  Obsidian knows {one}")
    c.notes = term.question("  Notes folder", c.notes, lambda a: _notes_folder(a, private, machine))

    term.say("\n2 of 7. Which sources? Each one is only read.\n"
             "  folder    a folder of .md and .txt notes\n"
             "  calendar  an .ics file, or your calendar's private web address\n"
             "  mail      Gmail with an app password, or another mailbox over IMAP\n"
             "  whatsapp  your chats, through an unofficial reader that you start yourself. Off, and your account is at risk")
    c.sources = term.question("  Sources, with commas between them, or none", ", ".join(c.sources) or "none", _kinds)
    if "folder" in c.sources:
        hint = " (it takes the place of the one in brackets; none forgets them all)" if c.folders else ""
        added = term.question(f"  Folder to read{hint}", c.folders[0] if c.folders else "", lambda a: _read_folder(a, private))
        if added:
            c.folders = [added, *(one for one in c.folders[1:] if one != added)]
        else:
            c.folders, c.sources = [], tuple(name for name in c.sources if name != "folder")
    if "calendar" in c.sources:
        c.calendar = term.question("  The .ics file, or online for the private address", c.calendar or "online",
                                   lambda a: _calendar(a, private))
        if c.calendar == "online":
            c.address_file = term.question("  File that holds the address. Not the address itself",
                                           c.address_file or f"{settings.FOLDER}/calendar-address", _file)
    if "mail" in c.sources:
        c.mail_user = term.question("  Mail address to sign in with", c.mail_user, _address)
        c.password_file = term.question("  File that holds the app password. Not the password itself",
                                        c.password_file or f"{settings.FOLDER}/mail-password", _file)
    _ask_whatsapp(term, c, private, machine)
    if c.sources and not found.now.owner:
        c.owner = term.question("  Your name, to tell your messages from other people's", c.owner, _text)
    if ("mail" in c.sources or "calendar" in c.sources) and not c.email:
        c.email = term.question("  Your own mail address, for the same reason", c.mail_user, _address)

    term.say(f"\n3 of 7. Which folders must I never read? These are never opened: {', '.join(private) or 'none'}.")
    c.private += term.question("  More folder names, with commas between them, or none", "none",
                               lambda a: _checked_private(a, c, private, machine))

    term.say("\n4 of 7. Which AI may read your mail and chats?\n"
             "  turiya-assistant has no AI in it and sends no text to any company. Only a bot that you give the output of\n"
             "  `boot` and `ask` sees it, and that holds words from your mail and chats.\n"
             "  none     no AI\n"
             "  local    an AI that runs on this computer\n" +
             ("  A bot of a company is not offered, because your WhatsApp chats may not go to one." if c.chats_stay_here else
              "  company  a bot of a company. Question 6 names the company and asks again"))
    if c.chats_stay_here:
        c.reader = term.question("  none or local", "none" if c.reader == "company" else c.reader, _one_of("none", "local"))
    else:
        c.reader = term.question("  none, local or company", c.reader, _one_of("none", "local", "company"))

    zone = system_zone()[0]
    term.say(f"\n5 of 7. When do you want the morning brief? This computer is in the time zone {zone}.")
    c.brief = term.question("  Time", c.brief, _time)

    if c.reader == "company":
        term.say("\n6 of 7. Which bot will you ask?")
        default = c.bot if c.bot != "none" else "none"
        c.bot = term.question(f"  {', '.join(BOTS)} or none", default, _one_of(*BOTS, "none"))
        if c.bot != "none" and fold(BOTS[c.bot][0]) not in map(fold, found.now.bots):
            name, company = BOTS[c.bot]
            if not term.question(f"  What `boot` and `ask` print, with words from your mail and chats, then goes to {company}. "
                                 "Is that all right? y or n", "n", _yes):
                c.bot = "none"
    else:
        term.say("\n6 of 7. Which bot will you ask? " + (
            "One on this computer. The text to give it is the same as for the others, in docs/bots."
            if c.reader == "local" else "None, because no AI may read your mail and chats."))
        c.bot = "none"

    term.say("\n7 of 7. Run in the background, or only when you ask?")
    why_not = _no_timer(c, found, machine)
    if why_not:
        term.say(f"  Only when you ask. {why_not}")
        c.background = False
    else:
        term.say(f"  In the background it runs `turiya-assistant run` every {timers.MINUTES} minutes while you are signed in, without\n"
                 f"  asking, and also at {c.brief}. The first run starts at once. It reads the sources you chose, and mail and an online\n"
                 "  calendar use the network. It writes notes in the notes folder, only between its own markers. It sends nothing.\n"
                 "  `turiya-assistant undo` takes it away.")
        c.background = term.question("  manual or background", "background" if c.background else "manual",
                                     _one_of("manual", "background")) == "background"
    return c


def _ask_whatsapp(term: Terminal, c: Choices, private: tuple[str, ...], machine: Machine) -> None:
    """Two questions of their own, both with "n" as the recommended answer: the risk, and chat text for an AI company."""
    if "whatsapp" in c.sources:
        term.say("\n  WhatsApp, before you decide:\n"
                 "  - The reader uses an unofficial library (@whiskeysockets/baileys 7.0.0-rc14). WhatsApp does not support it.\n"
                 "    Your account could be restricted or banned.\n"
                 f"  - Read WhatsApp's terms first: {TERMS}\n"
                 "  - The reader sends no chat message. It does send technical receipts, as every linked device does. One kind is added\n"
                 "    by us (status-ack.js), because without it WhatsApp holds back your incoming messages.\n"
                 "  - Chats are kept in a file on this computer that only you can open, and are copied into your notes.\n"
                 f"  How to start the reader, and what it does: {GUIDES / 'WHATSAPP-SETUP.md'}")
        chosen = term.question("  Use WhatsApp and take this risk? y or n", "n", _yes)
        file = term.question("  The chat file that the reader writes, or none to leave WhatsApp off", c.whatsapp or CHATS,
                             lambda a: _chat_file(a, private, machine)) if chosen else ""
        if file:
            c.whatsapp = file
        else:
            c.sources = tuple(name for name in c.sources if name != "whatsapp")
            term.say("  WhatsApp stays off.")
    if c.whatsapp:  # also if it is off now: the notes can still hold chats from before
        term.say("\n  Chats are other people's words, and `boot` and `ask` print them from your notes.")
        c.share = term.question("  May a bot you run with `boot` or `ask` send WhatsApp chat text to an AI company? y or n", "n", _yes)
        if not c.share:
            term.say("  Then setup names no bot of a company. The commands cannot see who reads their output, so do not give it to\n"
                     "  one yourself.")


def _read_folder(answer: str, private: tuple[str, ...]) -> str:
    """The folder, or nothing for none."""
    if fold(answer) == "none":
        return ""
    if not answer or not Vault(_full(answer), private, "sources").root.is_dir():
        raise VaultError("Give a folder that is there.")
    return answer


def _checked_private(answer: str, c: Choices, private: tuple[str, ...], machine: Machine) -> list[str]:
    """The names, if the folders chosen before are not inside one of them."""
    names = _names(answer)
    whole = (*private, *names)
    _notes_folder(c.notes, whole, machine)
    for one in c.folders if "folder" in c.sources else ():
        Vault(_full(one), whole, "sources")
    if "whatsapp" in c.sources:
        path = _full(c.whatsapp)
        Vault(path.parent, whole, "chat")._path(path.name)
    return names


def _no_timer(c: Choices, found: Found, machine: Machine) -> str:
    """Why there can be no background timer, or nothing."""
    if machine.kind is None or not machine.available:
        return "No scheduler was found here (systemd for users, or launchd)."
    if found.blocked:
        return found.blocked
    if not (c.sources or found.now.sources):
        return "No source is chosen, so there is nothing to read."
    if any(timers.made_for(data) != str(found.path) for data in found.timer.values()):
        return "There is a timer of this name already that is not for these settings, and I leave it alone."
    return ""


# Step 3, Preview

def changes(c: Choices, found: Found) -> edit.Changes:
    """The settings that say what was chosen. What was not asked is not in here."""
    raw, now = found.raw, found.now
    out: edit.Changes = {("notes", "folder"): c.notes, ("time", "brief"): c.brief}
    have = {fold(name) for name in now.private}
    new = [name for name in c.private if fold(name) not in have]
    if new:
        out["notes", "private"] = [*raw.get("notes", {}).get("private", []), *dict.fromkeys(new)]
    if c.owner and (c.sources or "name" in raw.get("owner", {})):  # not the account's name, unasked
        out["owner", "name"] = c.owner
        if c.email:
            out["owner", "email"] = c.email
    set_up = _set_up(now)
    off = [*(name for name in now.off if name not in c.sources),
           *(name for name in KINDS if set_up[name] and name not in c.sources and name not in now.off)]
    if set(off) != set(now.off):
        out["sources", "off"] = off
    if "folder" in c.sources or (not c.folders and raw.get("folder", {}).get("paths")):
        out["folder", "paths"] = c.folders
    if "calendar" in c.sources and c.calendar == "online":
        out.update({("calendar", "file"): None, ("calendar", "online"): True, ("calendar", "address_file"): c.address_file or None})
    elif "calendar" in c.sources:
        out.update({("calendar", "file"): c.calendar, ("calendar", "address_file"): None})
        if now.calendar_online:
            out["calendar", "online"] = None
    if "mail" in c.sources:
        out.update({("mail", "user"): c.mail_user, ("mail", "password_file"): c.password_file or None})
    if c.whatsapp:
        out.update({("whatsapp", "file"): c.whatsapp, ("whatsapp", "share_with_ai"): c.share})
    bots = list(now.bots)
    if c.reader == "none" or c.chats_stay_here:  # then none of the company bots stays named. Names of your own do
        bots = [name for name in bots if name not in now.company_bots]
    elif c.bot != "none" and fold(BOTS[c.bot][0]) not in map(fold, bots):
        bots.append(BOTS[c.bot][0])
    if bots != list(now.bots):
        out["bots", "names"] = bots
    return edit.needed(raw, out)


@dataclass
class Plan:
    folder: Path | None                 # the notes folder, if it is to be made
    data: bytes | None                  # the new settings file, or None if it stays as it is
    said: list[str]                     # the settings that change
    chosen: Settings                    # the settings as they will be
    timer: dict[Path, bytes] | None     # the timer files as they will be, or None for no timer
    remove: dict[Path, bytes]           # timer files to take away
    python: str = ""
    start: bool = False                 # the timer files stay as they are, and the timer is off

    def new_timer(self, found: Found) -> dict[Path, bytes]:
        return {path: data for path, data in (self.timer or {}).items() if found.timer.get(path) != data}


def make_plan(c: Choices, found: Found, machine: Machine) -> Plan:
    """Everything that setup will do. Whatever could go wrong later is refused here, before anything is written."""
    todo = changes(c, found)
    text = found.old[0].decode("utf-8") if found.old else ""
    is_json = found.path.suffix.lower() == ".json"
    new = edit.change(text or ("" if is_json else HEAD), found.raw, todo, is_json)
    chosen = settings.build(edit.apply(found.raw, todo), found.path)
    notes = _full(_notes_folder(c.notes, chosen.private, machine))
    data = new.encode("utf-8") if todo else None
    if data is not None:
        _check_backup(found, machine)

    mine = timers.ours(found.timer, found.path)
    if not c.background:
        return Plan(None if notes.is_dir() else notes, data, _said(todo), chosen, None, mine)
    python = ((found.record or {}).get("timer") or {}).get("python", "")  # not another one each time, while it works
    if not (os.path.isfile(python) and os.access(python, os.X_OK)):
        python = machine.python
    timer = timers.render(machine, found.path, chosen.brief, python)
    why_not = _no_timer(c, found, machine)
    if why_not and any(found.timer.get(path) != data for path, data in timer.items()):  # one that is right already may stay
        raise VaultError(f"There can be no background timer. {why_not}")
    if not machine.program.is_file():
        raise VaultError(f"{machine.program} is missing, so a timer would have nothing to start.")
    for path, there in mine.items():
        if there != timer[path] and not timers.as_left(path, there, found.record):
            raise VaultError(f"{path} was edited after setup, so I will not replace it. Run undo first: it keeps your copy.")
    plan = Plan(None if notes.is_dir() else notes, data, _said(todo), chosen, timer, {}, python)
    plan.start = not plan.new_timer(found) and timers.active(machine) is False
    return plan


def _said(todo: edit.Changes) -> list[str]:
    return [f"{table}.{key} = {edit.written(value)}" if value is not None else f"{table}.{key} is taken out"
            for (table, key), value in todo.items()]


def _check_backup(found: Found, machine: Machine) -> None:
    """A copy of an older file must not be replaced by a newer one, and one we know nothing of is not ours."""
    path = own.backup_path(found.path)
    there = own.read(path, machine.home)
    known = (found.record or {}).get("settings")
    if there and not known and (not found.old or there[0] != found.old[0]):
        raise VaultError(f"{path} is there already, and I do not know from when. Move it away first.")
    if known and not known["created"] and not there:
        raise VaultError(f"{path} is gone. It held your settings from before setup. Put it back, or remove {own.record_path(found.path)}.")


def _leaving(files: dict[Path, bytes], record: dict | None) -> list[str]:
    return [f"  remove  {path} (and switch the timer off)" if timers.as_left(path, data, record) else
            f"  rename  {path} (it is not as setup left it, so it is kept, switched off)" for path, data in files.items()]


def preview(term: Terminal, plan: Plan, found: Found, machine: Machine) -> bool:
    """Shows every file that will change, and a timer that will start. False if there is nothing."""
    lines = []
    if plan.folder:
        lines.append(f"  make    {plan.folder} (an empty folder for your notes)")
    if plan.data is not None:
        if found.old and not (found.record or {}).get("settings"):
            lines.append(f"  make    {own.backup_path(found.path)} (a copy of your settings as they are now)")
        lines.append(f"  {'change' if found.old else 'make  '}  {found.path}")
        lines += [f"            {one}" for one in plan.said]
    for path in plan.new_timer(found):
        lines.append(f"  {'change' if path in found.timer else 'make  '}  {path}")
    if plan.new_timer(found):
        lines.append(f"            starts: {plan.python} {machine.program} run --settings {found.path}")
    if plan.start:
        lines.append("  start   the background timer (its files are there, and it is off)")
    lines += _leaving(plan.remove, found.record)
    if plan.data is not None or plan.new_timer(found) or plan.remove:
        lines.append(f"  {'change' if found.record else 'make  '}  {own.record_path(found.path)} (what setup did, for undo)")
    term.say("\nWhat will change:" if lines else "\nNothing needs to change.")
    if lines:
        term.say("\n".join(lines))
    return bool(lines)


# Step 4, Write

def _same(found: Found, machine: Machine) -> None:
    if own.read(found.path, machine.home) != found.old:
        raise VaultError(f"{found.path} was changed by something else just now. Nothing was written. Run setup again.")


def write(plan: Plan, found: Found, machine: Machine) -> None:
    """The copy and the record go first, so that undo works also after a crash in the middle."""
    home, path = machine.home, found.path
    _same(found, machine)
    if plan.folder:
        own.make_folder(plan.folder, home)
    record = found.record or {"version": 1, "settings": None, "timer": None}
    after = dict(record)  # once every file is written. Until then the record holds the hashes of the old files too
    if plan.data is not None:
        old, known = found.old, record["settings"]
        if known is None:
            if old:
                own.write(own.backup_path(path), old[0], home)
            known = {"created": old is None, "edited": False, "mode": old[1] if old else 0o600, "written": []}
        elif old and own.digest(old[0]) not in known["written"]:
            before = own.read(own.backup_path(path), home)
            known["edited"] = known["edited"] or not before or before[0] != old[0]
        new = own.digest(plan.data)
        record["settings"] = {**known, "written": [new, *([own.digest(old[0])] if old else [])]}
        after["settings"] = {**known, "written": [new]}
    files = {p.name: [own.digest(data)] for p, data in (plan.timer or {}).items()}
    if plan.new_timer(found):
        old_ones = {p.name: [own.digest(found.timer[p])] if p in found.timer else [] for p in plan.timer}
        record["timer"] = {"python": plan.python, "files": {name: files[name] + old_ones[name] for name in files}}
        after["timer"] = {"python": plan.python, "files": files}
    if plan.data is not None or plan.new_timer(found):
        own.save_record(path, record, home)
    if plan.data is not None:
        own.write(path, plan.data, home)
    for one, data in plan.new_timer(found).items():
        own.write(one, data, home)
    if after != record:
        own.save_record(path, after, home)


def remove_timer(term: Terminal, plan: Plan, found: Found, machine: Machine) -> None:
    """Before anything is written: if the timer cannot be switched off, everything stays as it is."""
    _same(found, machine)
    for line in timers.take_away(machine, plan.remove, found.record):
        term.say(f"  {line}")
    if found.record and found.record["settings"]:
        found.record = {**found.record, "timer": None}
        own.save_record(found.path, found.record, machine.home)
    elif found.record:
        found.record = None
        own.take_away(own.record_path(found.path), machine.home)


def start_timer(term: Terminal, plan: Plan, found: Found, machine: Machine) -> bool:
    """Start the timer if it is new, changed or off, as the preview said. False if that did not work."""
    if plan.timer and (plan.new_timer(found) or plan.start):
        if not timers.start(machine):
            term.say(f"  The timer files are there, but the timer could not be switched on. To do it yourself:\n  {timers.by_hand(machine)}")
            return False
    return True


# All six steps

def setup(term: Terminal, given: Path | None, vault: Path | None, private: tuple[str, ...], machine: Machine,
          yes: bool = False, dry_run: bool = False) -> int:
    found = detect(settings_path(given), machine)
    term.say("Step 1 of 6. What I found")
    scheduler = f"{machine.kind}, for a background timer" if machine.available else "none that setup can use"
    for label, value in (
            ("Computer", next(iter(doctor._platform())).text), ("Time zone", system_zone()[0]),
            ("Settings", f"{found.path}{'' if found.old else ' (not there yet)'}"),
            ("Notes", str(found.now.vault or ", ".join(found.vaults) or "not set, and Obsidian lists none")),
            ("Scheduler", scheduler), ("Timer", "on file for these settings" if timers.ours(found.timer, found.path) else "none"),
            ("Bots", f"instructions for {', '.join(name for key, (name, _) in BOTS.items() if (GUIDES / 'bots' / f'{key}.md').is_file())}"),
            ("Open Brain", "on" if found.now.open_brain else "off. It is optional")):
        term.say(f"  {label:<12}{value}")

    c = recommend(found, vault, private)
    try:
        term.say("\nStep 2 of 6. Questions")
        if yes:
            term.say("  None, because of --yes. I take what is set already, or else the recommended answers.")
        else:
            c = ask_all(term, c, found, machine)
        plan = make_plan(c, found, machine)
        term.say("\nStep 3 of 6. Preview")
        anything = preview(term, plan, found, machine)
        if dry_run:
            term.say("\nThis was a dry run. Nothing was written.")
            return 0
        if anything and not yes and not term.question("Write this? y or n", "n", _yes):
            term.say(STOPPED)
            return 0
    except (EOFError, KeyboardInterrupt):
        term.say(f"\n{STOPPED}")
        return 2

    term.say("\nStep 4 of 6. Write")
    if plan.remove:
        remove_timer(term, plan, found, machine)
    if anything:
        write(plan, found, machine)
    good = start_timer(term, plan, found, machine)
    term.say("  Done." if good else "  Done, except for the timer.") if anything or not good else term.say("  Nothing to write.")

    term.say("\nStep 5 of 6. Test, without the network")
    now = datetime.now(plan.chosen.zone)
    checks = doctor.look(found.path, (), None, machine, now)
    term.out(doctor.as_text(checks))
    _, there = door.boot(Vault(plan.chosen.vault, plan.chosen.private), now)
    term.say("  `boot` can read your notes." if there else "  `boot` works. There are no notes from the assistant to show yet.")

    _finish(term, plan, c, found, machine)
    if doctor.healthy(checks):
        return 0 if good else 1
    term.say("\nSetup is written, and something still needs you: see \"Fix\" in step 5.")
    return 1


def _finish(term: Terminal, plan: Plan, c: Choices, found: Found, machine: Machine) -> None:
    flag = "" if found.path in [Path(settings.FOLDER).expanduser() / name for name in settings.NAMES] else f" --settings {own.shell_word(found.path)}"
    chosen = plan.chosen
    term.say(f"\nStep 6 of 6. Finished\n"
             f"  Notes        {chosen.vault}\n"
             f"  Settings     {found.path}")
    if os.path.lexists(own.backup_path(found.path)):
        term.say(f"  Copy         {own.backup_path(found.path)} (your settings from before setup)")
    if plan.timer:
        term.say(f"  Background   every {timers.MINUTES} minutes and at {chosen.brief}. Files in {machine.folder}")
        if machine.kind == timers.SYSTEMD:
            term.say("               It stops when you sign out. To keep it on: loginctl enable-linger")
    else:
        term.say(f"  Background   off. For a brief at {chosen.brief}, run `turiya-assistant run{flag}` then")
    if "mail" in c.sources or ("calendar" in c.sources and c.calendar == "online"):
        term.say(f"  Secrets      never in the settings. How to make each file: {GUIDES / 'GOOGLE-SETUP.md'}")
    if chosen.whatsapp and "whatsapp" not in chosen.off:
        term.say(f"  WhatsApp     read from {chosen.whatsapp}. The reader is yours to start and stop: {GUIDES / 'WHATSAPP-SETUP.md'}")
    if chosen.chats_stay_here:
        term.say("  Chats        may not go to an AI company, so give what `boot` and `ask` print only to an AI on this computer")
    if c.bot != "none":
        term.say(f"  Your bot     copy the text from {GUIDES / 'bots' / f'{c.bot}.md'}")
    elif c.reader == "local":
        term.say(f"  Your bot     copy the text from a page in {GUIDES / 'bots'}")
    if not sources.configured(chosen):
        term.say("  Next         choose a source with setup, or look at the sample: turiya-assistant demo")
    elif not plan.timer:
        term.say(f"  Next         turiya-assistant run{flag}")
    term.say(f"  To change    run setup again, or edit the settings file\n"
             f"  To check     turiya-assistant doctor{flag}\n"
             f"  To undo      turiya-assistant undo{flag}. It keeps your notes.")


# Undo

def undo(term: Terminal, given: Path | None, machine: Machine, yes: bool = False, dry_run: bool = False) -> int:
    path, home = settings_path(given, undo=True), machine.home
    record = own.load_record(path, home)
    there, _ = _timer_files(machine, record)
    mine = timers.ours(there, path)
    known = (record or {}).get("settings")
    old, backup = own.read(path, home), own.read(own.backup_path(path), home)
    gone = bool(known and not known["created"] and not backup)
    if gone:  # the timer still goes, and the settings stay as they are
        known = None

    spare = bool(not record and backup and old and backup[0] == old[0])  # setup stopped after the copy and before the rest

    # What goes back, and if what is there now was edited and so is kept too.
    back = (backup[0], known["mode"]) if known and not known["created"] else None
    edited = bool(known and old and (not back or old[0] != back[0]) and (known["edited"] or own.digest(old[0]) not in known["written"]))
    lines = _leaving(mine, record)
    if gone:
        lines.append(f"  leave   {path} (the copy from before setup is gone: {own.backup_path(path)})")
    if edited:
        lines.append(f"  keep    {own.free_name(path)} (your settings as they are now, because you edited them after setup)")
    if back:
        lines += [f"  restore {path} (as it was before setup)", f"  remove  {own.backup_path(path)}"]
    elif known and old and not edited:
        lines.append(f"  remove  {path} (setup made it)")
    if record:
        lines.append(f"  remove  {own.record_path(path)}")
    if spare:
        lines.append(f"  remove  {own.backup_path(path)} (the same as your settings now)")
    for one, data in there.items():
        if one not in mine:
            maker = timers.made_for(data)
            term.say(f"{one} is not from setup, so I leave it alone." if maker is None else
                     f"{one} is for other settings. To undo those: turiya-assistant undo --settings {own.shell_word(maker)}")
    if not lines:
        term.say(f"There is nothing left to undo for {path}.")
        return 0
    term.say("What will be undone:\n" + "\n".join(lines))
    term.say("Your notes folder is not opened, changed or removed.")
    if dry_run:
        term.say("This was a dry run. Nothing was changed.")
        return 0
    try:
        if not yes and not term.question("Undo this? y or n", "n", _yes):
            term.say(STOPPED)
            return 0
    except (EOFError, KeyboardInterrupt):
        term.say(f"\n{STOPPED}")
        return 2
    if (own.load_record(path, home), timers.ours(_timer_files(machine, record)[0], path), own.read(path, home),
            own.read(own.backup_path(path), home)) != (record, mine, old, backup):
        raise VaultError(f"{path}, its copy, its record or a timer file was changed by something else just now. "
                         "Nothing was changed. Run undo again.")

    if mine:  # first, so that nothing runs with settings that are half gone
        for line in timers.take_away(machine, mine, record):
            term.say(line)
    if edited:
        term.say(f"Kept your edited settings as {own.set_aside(path, home)}")
    if back:
        own.write(path, back[0], home, back[1])
        own.take_away(own.backup_path(path), home)
        term.say(f"Restored {path}")
    elif known and old and not edited:
        own.take_away(path, home)
        term.say(f"Removed {path}")
    if spare:
        own.take_away(own.backup_path(path), home)
    if record:  # last, so that undo can be run again after a crash
        own.take_away(own.record_path(path), home)
    term.say("Done. Your notes are as they were. Files with a password or address that you made yourself are "
             "still there, and so are WhatsApp chats and the sign-in of its reader.")
    return 0
