"""`doctor`: looks at everything the assistant needs, and says how to mend what is wrong.

It changes nothing and uses no AI and no network: a private address or a password is only checked for its form and its
file. The one program it may start is the scheduler, to ask if a timer that is installed is also on.
"""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from . import door, file, own, settings, sources, timers
from .collect import SourceError
from .route import FAILED, OK as WORKED
from .settings import Settings, SettingsError
from .sources import web, whatsapp
from .text import clean
from .timers import Machine
from .vault import OWN, STATE, STATUS, Vault, VaultError, load_secret

OK, WARNING, PROBLEM = "ok", "warning", "problem"
GOOGLE = "See docs/GOOGLE-SETUP.md"
WHATSAPP = "See docs/WHATSAPP-SETUP.md"
SETUP, RUN = "turiya-assistant setup", "turiya-assistant run"
BLOCK = re.compile(rb"<!--\s*/?\s*x\s*:\s*([a-z]+)", re.I)


@dataclass
class Check:
    part: str
    state: str
    text: str
    fix: str = ""


def _reason(err: Exception) -> str:
    return err.strerror or type(err).__name__ if isinstance(err, OSError) else str(err)


def _start(text: str) -> str:
    """With a capital, and the rest as it is: a path must not change."""
    return text[:1].upper() + text[1:]


def _platform() -> Iterator[Check]:
    version = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info < (3, 9) or os.name != "posix":
        yield Check("computer", PROBLEM, f"Python {version} on {sys.platform}", "Use Python 3.9 or newer on Linux or macOS")
    else:
        yield Check("computer", OK, f"Python {version} on {sys.platform}")


def _settings(path: Path | None, vault: Path | None) -> tuple[list[Check], Settings | None]:
    try:
        chosen = settings.load(path)
    except SettingsError as err:
        return [Check("settings", PROBLEM, str(err), "Mend that line, or restore the file from a backup")], None
    if chosen.source is None:
        return [Check("settings", WARNING if vault else PROBLEM, "There is no settings file, so the defaults apply", SETUP)], chosen
    info, where = os.stat(chosen.source), chosen.source
    mode = stat.S_IMODE(info.st_mode)
    if mode & 0o022 or info.st_uid not in (os.getuid(), 0):
        return [Check("settings", PROBLEM, f"{where} can be changed by others", f"chmod 600 {own.shell_word(where)}")], chosen
    found = [Check("settings", OK, f"{where} is valid")]
    if mode & 0o077:
        found = [Check("settings", WARNING, f"{where} is valid, and others on this computer can read it", f"chmod 600 {own.shell_word(where)}")]
    if os.path.islink(where):
        found.append(Check("settings", WARNING, f"{where} is a link. It works, but setup will not write through it",
                           "Put the file itself there if you want to use setup"))
    return found, chosen


def _notes(chosen: Settings) -> tuple[list[Check], Vault | None]:
    if chosen.vault is None:
        return [Check("notes", PROBLEM, "No notes folder is set", SETUP)], None
    try:
        vault = Vault(chosen.vault, chosen.private)
    except VaultError as err:
        return [Check("notes", PROBLEM, str(err), SETUP)], None
    if not vault.root.is_dir():
        return [Check("notes", PROBLEM, f"There is no notes folder at {vault.root}", SETUP)], None
    if not os.access(vault.root, os.R_OK | os.W_OK | os.X_OK):
        return [Check("notes", PROBLEM, f"{vault.root} cannot be read and written", f"chmod u+rwx {own.shell_word(vault.root)}")], None
    if chosen.vault.expanduser().is_symlink():
        found = [Check("notes", WARNING, f"The notes folder is a link to {vault.root}. It works, but setup will refuse it",
                       "Give the real folder as notes.folder")]
    else:
        found = [Check("notes", OK, f"{vault.root} can be read and written")]
    names = ", ".join(sorted(vault.private))
    found.append(Check("private", OK, f"Never opened: {names}") if names else
                 Check("private", WARNING, "No folder is private", "Set notes.private, or take include_default_private out"))
    return found, vault


def _own_notes(vault: Vault) -> Iterator[Check]:
    """The notes that are always there, the archive, and our own folder: no link in the way, and whole markers."""
    good, months = [], []
    try:
        months = list(vault.archived())
    except (VaultError, OSError) as err:
        yield Check("archive", PROBLEM, _reason(err), "Put a real folder with real notes there")
    for rel, name in ((file.TODO, "todo"), (door.INBOX, "capture"), *((rel, "archive") for rel in months)):
        try:
            vault.block(rel, name, no_links=True)
            strange = {found.decode().lower() for found in BLOCK.findall(vault.read(rel))} - {name}
            if strange:  # as a marker inside a block it stops the note, and elsewhere it does nothing
                yield Check("notes", WARNING, f"{rel} has a marker that does not belong there: {', '.join(sorted(strange))}")
            good += [rel] if vault.read(rel) else []
        except (VaultError, OSError) as err:
            fix = "Restore the two markers, or take both out" if "markers" in str(err) else "Put a real file there"
            yield Check("notes", PROBLEM, f"{rel}: {_reason(err)}".replace(f"{rel}: {rel}:", f"{rel}:"), fix)
    if good:
        yield Check("notes", OK, f"Markers are whole, and there is no link in the way: {', '.join(good)}")
    if os.path.islink(vault.root / OWN):  # first, so that nothing is looked at through it
        yield Check("notes", PROBLEM, f"{OWN} is a link", "Put a real folder there")
        return
    for rel in (STATE, STATUS):  # copies of mail and chats, and the health
        try:
            info = os.lstat(vault.root / rel)
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode):
            yield Check("notes", PROBLEM, f"{rel} is not a file", f"Move it away, and then: {RUN}")
        elif info.st_mode & 0o077:
            yield Check("notes", PROBLEM, f"{rel} can be opened by others", f"chmod 600 {own.shell_word(vault.root / rel)}")


def _one_source(name: str, chosen: Settings) -> str:
    """What is set, if it looks right. An error says what is wrong, and never holds the password or the address."""
    if name == "folder":
        for path in chosen.folders:
            if not Vault(path, chosen.private, "sources").root.is_dir():
                raise SourceError(f"there is no folder at {path}")
        return f"folders of notes that are there: {len(chosen.folders)}"
    if name == "files":
        if not Vault(chosen.sources, chosen.private, "sources").root.is_dir():
            raise SourceError(f"there is no folder at {chosen.sources}")
        return "the sources folder is there"
    if name == "mail":
        file_ = chosen.mail.password_file  # a file that is set must be right, also if a variable is set and wins
        if not (load_secret(file_, chosen.private, "mail password") if file_ else sources.mail_password(chosen)):
            raise SourceError("the mail password file is empty")
        return "the password is there and private. The sign-in was not tried"
    if chosen.calendar_online:
        file_ = chosen.calendar_address_file
        address = load_secret(file_, chosen.private, "calendar address") if file_ else sources.calendar_address(chosen)
        if not address:
            raise SourceError("the calendar address file is empty")
        web.check(address)
        return "the private address is there and starts with https://. It was not opened"
    path = chosen.calendar_file
    start = Vault(path.parent, chosen.private, "calendar").load(path.name, 200)
    if b"BEGIN:VCALENDAR" not in start.upper():
        raise SourceError(f"{path} is not a calendar")
    return f"{path} is a calendar"


def _whatsapp(chosen: Settings, now: datetime) -> Iterator[Check]:
    """The chat file and its reader. Says how many lines there are, and nothing of what is in them."""
    path = chosen.whatsapp
    good, bad = whatsapp.check(path, chosen.private, chosen.zone)
    yield Check("whatsapp", OK, f"The chat file is there and yours alone. Messages in it: {good}")
    if bad:
        yield Check("whatsapp", WARNING, f"Lines in the chat file that make no sense: {bad}. They are left out", WHATSAPP)
    seen = whatsapp.health(path, chosen.private)
    if seen is None:  # another program made the file, or the reader has never connected
        changed = datetime.fromtimestamp(Vault(path.parent, chosen.private).changed(path.name), chosen.zone)
        if now - changed > timedelta(days=1):
            yield Check("whatsapp", WARNING, f"The chat file has not changed since {changed:%Y-%m-%d %H:%M}, so the reader may have stopped", WHATSAPP)
        return
    ts, live = seen
    if now.timestamp() - ts > 600:
        yield Check("whatsapp", WARNING, f"The reader is not running, or is not connected. It last was at {datetime.fromtimestamp(ts, chosen.zone):%Y-%m-%d %H:%M}", WHATSAPP)
    elif not live:
        yield Check("whatsapp", WARNING, "The reader is connected, but no message has come in for a day. If that is unlikely, start it again", WHATSAPP)


def _sources(chosen: Settings, timer: bool, now: datetime) -> Iterator[Check]:
    wanted = {"folder": chosen.folders, "calendar": chosen.calendar_file or chosen.calendar_online, "mail": chosen.mail,
              "files": chosen.sources, "whatsapp": chosen.whatsapp}
    if chosen.chats_stay_here and chosen.company_bots:
        yield Check("whatsapp", PROBLEM, f"The notes can hold WhatsApp chats that may not go to an AI company, and bots.names has {', '.join(chosen.company_bots)}",
                    f"{SETUP} asks again. Or take that bot out, and do not give it `boot` or `ask`")
    if not any(wanted.values()):
        yield Check("sources", WARNING, "No source is set, so there is nothing to read yet", SETUP)
        return
    if chosen.owner is None:
        yield Check("sources", PROBLEM, "owner.name is not set, so your messages cannot be told from other people's", SETUP)
    for name in (name for name, there in wanted.items() if there):
        if name in chosen.off:
            yield Check(name, OK, "Switched off")
            continue
        secret = {"mail": chosen.mail and (chosen.mail.password_file, "mail.password_file"),
                  "calendar": chosen.calendar_online and (chosen.calendar_address_file, "calendar.address_file")}.get(name)
        if timer and secret and not secret[0]:
            yield Check(name, PROBLEM, "The background timer cannot see an environment variable, so it has no way to sign in",
                        f"Save the secret in a file and set {secret[1]}. {GOOGLE}")
            continue
        try:
            if name == "whatsapp":
                yield from _whatsapp(chosen, now)
                continue
            yield Check(name, OK, _start(_one_source(name, chosen)))
        except FileNotFoundError:
            yield Check(name, PROBLEM, "The file is missing", GOOGLE if name in ("calendar", "mail") else SETUP)
        except (SourceError, VaultError, OSError, OverflowError, ValueError) as err:
            fix = GOOGLE if name in ("calendar", "mail") else SETUP
            if name == "whatsapp":
                fix = f"chmod 600 {own.shell_word(chosen.whatsapp)}" if "chmod 600" in str(err) and "health" not in str(err) else WHATSAPP
            yield Check(name, PROBLEM, _start(_reason(err)), fix)


def _last_run(vault: Vault, now: datetime) -> Iterator[Check]:
    try:
        status = vault.load_own(STATUS)
        if not status:
            try:
                vault.changed(STATUS)
            except FileNotFoundError:
                yield Check("last run", WARNING, "It has not run on these notes yet", RUN)
                return
        failed = [name for name, step in status["steps"].items() if step["state"] == FAILED]
        health = [(entry["state"], *door.source_health(name, entry, now)) for name, entry in sorted(status["sources"].items())]
        ran = datetime.fromisoformat(status["run_at"])
        good = status["ok"] is True
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        yield Check("last run", PROBLEM, f"{STATUS} is damaged, so the last run is not known", f"{RUN} writes a new one")
        return
    except (VaultError, OSError) as err:
        yield Check("last run", PROBLEM, _reason(err), "Put a real folder there")
        return
    if good:
        yield Check("last run", OK, f"It finished at {ran:%Y-%m-%d %H:%M}")
    else:
        yield Check("last run", PROBLEM, f"It stopped at {ran:%Y-%m-%d %H:%M}. Failed: {', '.join(failed) or 'not known'}",
                    f"{RUN} shows the reason")
    for state, stale, line in health:
        if stale:
            yield Check("last run", WARNING if state == WORKED else PROBLEM, line, RUN)


def _timer(machine: Machine, chosen: Settings | None) -> tuple[list[Check], bool]:
    """The background timer, and if there is one for these settings."""
    def check(state: str, text: str, fix: str = "") -> Check:
        return Check("timer", state, text, fix)

    if machine.kind is None:
        return [check(OK, "Off. This system has no scheduler that setup knows")], False
    source = chosen and chosen.source
    path, record, unseen = Path(source).absolute() if source else None, None, ""
    try:
        if path:
            own.no_links(own.record_path(path), machine.home)
    except VaultError as err:  # a link or "..": it matters only if there is a timer
        unseen = str(err)
    try:
        record = own.load_record(path, machine.home) if path and not unseen else None
    except (VaultError, OSError) as err:
        return [check(PROBLEM, _reason(err), "Put the real file there")], False
    made = record and record["timer"]
    try:
        files = timers.installed(machine)
        if unseen:
            return [check(PROBLEM if files else WARNING, unseen, "Put the real file there")], False
        if not files:
            return [check(PROBLEM, "The files of the timer are gone", SETUP) if made else
                    check(OK, "Off. It runs only when you ask")], False
        makers = {timers.made_for(data) for data in files.values()}
        if None in makers:
            return [check(WARNING, f"{machine.folder} has a timer of this name that setup did not make. I leave it alone")], False
        if makers != {str(path)}:
            other = sorted(makers - {str(path)})[0]
            if not os.path.exists(other):
                return [check(PROBLEM, f"The timer uses settings that are gone: {other}", f"turiya-assistant undo --settings {own.shell_word(other)}")], False
            return [check(WARNING, f"The timer is for other settings: {other}")], False
        python = made["python"] if made else machine.python
        wanted = timers.render(machine, path, chosen.brief or settings.BRIEF, python)
        loose = [one for one in files if os.lstat(one).st_mode & 0o022]
    except (VaultError, OSError) as err:  # without a timer of ours, a link there is the person's own business
        return [check(PROBLEM if made else WARNING, f"It cannot be looked at. {_reason(err)}")], bool(made)
    if loose:
        return [check(PROBLEM, f"{loose[0]} can be changed by others", f"chmod 600 {own.shell_word(loose[0])}")], True
    if set(files) != set(wanted):
        return [check(PROBLEM, "A part of the timer is missing", SETUP)], True
    if files != wanted:
        return [check(PROBLEM, "The timer does not fit the settings, or was edited, or this program has moved", SETUP)], True
    if not (os.path.isfile(python) and os.access(python, os.X_OK)):
        return [check(PROBLEM, f"The timer uses a Python that is gone: {python}", SETUP)], True
    on = timers.active(machine)
    if on:
        return [check(OK, f"On. It runs every {timers.MINUTES} minutes")], True
    if on is None:
        return [check(WARNING, "Installed, but the scheduler cannot be asked if it is on")], True
    return [check(PROBLEM, "Installed, but not on", timers.by_hand(machine))], True


def look(path: Path | None, private: tuple[str, ...], vault: Path | None, machine: Machine, now: datetime) -> list[Check]:
    """Every check, in order. `now` has a time zone."""
    found = list(_platform())
    checks, chosen = _settings(path, vault)
    found += checks
    timer_checks, timer = _timer(machine, chosen)
    if chosen:
        chosen = replace(chosen, private=tuple(dict.fromkeys((*chosen.private, *private))), vault=vault or chosen.vault)
        checks, notes = _notes(chosen)
        found += checks
        if notes:
            found += _own_notes(notes)
        found += _sources(chosen, timer, now.astimezone(chosen.zone))
        if notes:
            found += _last_run(notes, now.astimezone(chosen.zone))
    found += timer_checks
    found.append(Check("open brain", OK, "On, but no adapter ships yet. It is optional" if chosen and chosen.open_brain else
                       "Off. It is optional"))
    return [Check(c.part, c.state, clean(c.text, 4096), clean(c.fix, 4096)) for c in found]


def healthy(checks: list[Check]) -> bool:
    return not any(check.state == PROBLEM for check in checks)


def as_text(checks: list[Check]) -> str:
    lines = []
    for one in checks:
        lines.append(f"  {one.state:<9}{_start(one.part).replace('n brain', 'n Brain').replace('Whatsapp', 'WhatsApp'):<12}{one.text}")
        if one.fix:
            lines.append(f"  {'':<21}Fix: {one.fix}")
    count = [sum(one.state == state for one in checks) for state in (PROBLEM, WARNING)]
    return "\n".join([*lines, "", f"Problems: {count[0]}. Warnings: {count[1]}."])


def as_json(checks: list[Check]) -> str:
    return json.dumps({"version": 1, "ok": healthy(checks), "checks": [asdict(one) for one in checks]}, ensure_ascii=False, indent=1)
