"""The real sources: a folder of notes, a calendar, a mailbox and WhatsApp chats. Each one only reads.

Only `web.py` and `imap.py` here use the network, and only when the settings ask for it.
"""
from __future__ import annotations

import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from ..collect import FOLDER, WHATSAPP, Source, SourceError, file_sources
from ..settings import Settings
from ..vault import Vault, VaultError, load_secret
from . import folder, ics, imap, web, whatsapp

ADDRESS_VARIABLE, PASSWORD_VARIABLE = "TURIYA_CALENDAR_ADDRESS", "TURIYA_IMAP_PASSWORD"


def configured(settings: Settings) -> bool:
    return bool(settings.sources or settings.folders or settings.calendar_file or settings.calendar_online
                or settings.mail or settings.whatsapp)


def _secret(variable: str, file: Path | None, private: tuple[str, ...], what: str) -> str:
    """Read when it is needed, and kept nowhere else."""
    value = os.environ.get(variable, "").strip() or (load_secret(file, private, what) if file else "")
    if not value:
        raise SourceError(f"the {what} is not set. Give it in {variable} or in a file")
    return value


def calendar_address(settings: Settings) -> str:
    return _secret(ADDRESS_VARIABLE, settings.calendar_address_file, settings.private, "calendar address")


def mail_password(settings: Settings) -> str:
    return _secret(PASSWORD_VARIABLE, settings.mail.password_file, settings.private, "mail password")


def _calendar(settings: Settings) -> bytes:
    if settings.calendar_online:
        return web.fetch(calendar_address(settings), ics.MAX_BYTES, settings.timeout)
    path = settings.calendar_file
    return Vault(path.parent, settings.private, "calendar").load(path.name, ics.MAX_BYTES + 1)


def build(settings: Settings, inbox: Vault | None, now: datetime) -> list[Source]:
    """Every source, in the order of the daily note. A real calendar or mailbox replaces calendar.json or mail.json.

    `inbox` is the folder with the JSON files, if there is one. A source with nowhere to read from counts as off.
    """
    found: dict[str, Callable[[], list]] = {}
    if inbox:
        found = {one.name: one.read for one in file_sources(inbox.load)}
    if settings.calendar_file or settings.calendar_online:
        found["calendar"] = lambda: ics.records(_calendar(settings), settings.zone, settings.owner, now, settings.days)
    if settings.mail:
        found["mail"] = lambda: imap.records(
            settings.mail, mail_password(settings), settings.zone, now, settings.days, settings.timeout)
    names = ["calendar", "mail", "chat"]
    if settings.folders:
        found[FOLDER] = lambda: folder.records(settings.folders, settings.private, settings.zone, settings.owner, now,
                                               settings.days)
        names.append(FOLDER)
    if settings.whatsapp:
        found[WHATSAPP] = lambda: whatsapp.records(settings.whatsapp, settings.private, settings.zone, settings.owner, now,
                                                   settings.days)
        names.append(WHATSAPP)

    def plain(read: Callable[[], list]) -> Callable[[], list]:
        def run() -> list:
            try:
                return read()
            except VaultError as err:
                raise SourceError(str(err)) from None
            except FileNotFoundError:
                raise SourceError("the file or folder is missing") from None
            except OSError:
                raise SourceError("the file or folder could not be opened") from None
        return run
    return [Source(name, plain(found[name]) if name in found and name not in settings.off else None, settings.timeout)
            for name in names]
