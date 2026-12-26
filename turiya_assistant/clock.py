"""Finds the time zone of this computer, and looks up a zone by name. Also used by the older engine in `twin/`."""
from __future__ import annotations

import os
from datetime import datetime, tzinfo
from zoneinfo import ZoneInfo

LOCALTIME = "/etc/localtime"


def named_zone(name: str) -> tzinfo | None:
    """The zone with this name, such as Europe/London, or None if this computer does not know it."""
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):  # unknown, not a plain name, or a folder such as "Europe"
        return None


def system_zone(localtime: str = LOCALTIME) -> tuple[str, tzinfo]:
    """The name and zone this computer uses. `TZ` wins, as it does for every other program."""
    setting = os.environ.get("TZ")
    if setting is None:
        # Linux and macOS make this file a link to .../zoneinfo/Area/City.
        _, found, name = os.path.realpath(localtime).partition("/zoneinfo/")
        zone = named_zone(name) if found else None
        if zone:
            return name, zone
        try:
            with open(localtime, "rb") as f:  # a copy and not a link: the rules are there, the name is not
                return "this computer's own", ZoneInfo.from_file(f)
        except (ValueError, OSError):
            pass
    else:
        name = setting.lstrip(":") or "UTC"
        zone = named_zone(name)
        if zone:
            return name, zone
    zone = datetime.now().astimezone().tzinfo  # today's offset only, so without summer time
    return str(zone), zone


def zone_or_system(name: str) -> tzinfo:
    """For the older engine: the named zone, or this computer's own when no name is set. A wrong name is an error."""
    if not name:
        return system_zone()[1]
    zone = named_zone(name)
    if zone is None:
        raise SystemExit(f"{name!r} is not a time zone this computer knows. Use a name such as Europe/London.")
    return zone
