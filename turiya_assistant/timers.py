"""The background timer: a systemd user timer on Linux, a launchd agent on macOS.

The only module that starts a program, and only `systemctl` or `launchctl` with the fixed words in COMMANDS. No shell.
Each file names the settings file it was made for. That line is how we know that a file is ours.
"""
from __future__ import annotations

import json
import os
import plistlib
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from time import sleep
from xml.parsers.expat import ExpatError

from . import own
from .settings import HOUR
from .vault import VaultError

SYSTEMD, LAUNCHD = "systemd", "launchd"
MINUTES = 15
NAME, LABEL = "turiya-assistant", "dev.turiya.assistant"
FOLDERS = {SYSTEMD: ".config/systemd/user", LAUNCHD: "Library/LaunchAgents"}
FILES = {SYSTEMD: (f"{NAME}.service", f"{NAME}.timer"), LAUNCHD: (f"{LABEL}.plist",)}
MARK = "# Made by turiya-assistant setup, and taken away by turiya-assistant undo. For the settings file "
KEY = "TuriyaAssistantSettings"
WAIT = 30  # seconds for one command
COMMANDS = {  # {uid} and {plist} are filled in by _ask()
    SYSTEMD: {"reload": ("systemctl", "--user", "daemon-reload"),
              "enable": ("systemctl", "--user", "enable", f"{NAME}.timer"),
              "start": ("systemctl", "--user", "restart", f"{NAME}.timer"),
              "stop": ("systemctl", "--user", "disable", "--now", f"{NAME}.timer"),
              "active": ("systemctl", "--user", "is-active", "--quiet", f"{NAME}.timer")},
    LAUNCHD: {"start": ("launchctl", "bootstrap", "gui/{uid}", "{plist}"),
              "stop": ("launchctl", "bootout", f"gui/{{uid}}/{LABEL}"),
              "active": ("launchctl", "print", f"gui/{{uid}}/{LABEL}")}}


def start_program(argv: tuple[str, ...]) -> int | None:
    """Its exit code, or None if it could not run. What it prints is not used."""
    if not argv or argv[0] not in ("systemctl", "launchctl"):
        raise ValueError(f"not a scheduler: {argv[:1]}")
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=WAIT, check=False).returncode
    except (OSError, subprocess.TimeoutExpired):
        return None


def _available(kind: str | None) -> bool:
    program = {SYSTEMD: "systemctl", LAUNCHD: "launchctl"}.get(kind)
    folders = [f for f in os.environ.get("PATH", "").split(os.pathsep) if f]
    return bool(program) and any(os.path.isfile(Path(f) / program) and os.access(Path(f) / program, os.X_OK) for f in folders) and (
        kind == LAUNCHD or os.path.isdir("/run/systemd/system"))


@dataclass(frozen=True)
class Machine:
    """This computer, as setup, doctor and undo see it. The tests make one that is not real."""
    home: Path
    kind: str | None                # systemd, launchd, or None if there is neither
    available: bool                 # can the scheduler be asked?
    python: str
    program: Path                   # bin/turiya-assistant
    runner: Callable[[tuple[str, ...]], int | None] = field(default=start_program)
    uid: int = field(default_factory=os.getuid)

    @property
    def folder(self) -> Path:
        return self.home / FOLDERS[self.kind]

    def files(self) -> list[Path]:
        return [self.folder / name for name in FILES[self.kind]] if self.kind else []


def this_computer() -> Machine:
    kind = LAUNCHD if sys.platform == "darwin" else SYSTEMD if sys.platform.startswith("linux") else None
    try:
        home = Path.home()
    except RuntimeError as err:
        raise VaultError(f"There is no home folder here: {err}") from None
    return Machine(home, kind, _available(kind), sys.executable or "",
                   Path(__file__).resolve().parents[1] / "bin" / NAME)


# What goes into the files

def _systemd_word(text: str, program: bool = False) -> str:
    """One word of ExecStart. In the program's own name systemd leaves a $ alone."""
    text = own.plain(text).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{text if program else text.replace("$", "$$")}"'


def _command(python: str, program: Path, settings: Path) -> list[str]:
    """The interpreter is named, because a scheduler has a short PATH and may find an older one or none."""
    words = [python, str(program), "run", "--settings", str(settings)]
    for word in (words[0], words[1], words[4]):
        if not os.path.isabs(own.plain(word)):
            raise VaultError(f"The timer needs a full path, and this is not one: {word!r}")
    return words


def _brief(brief: str) -> str:
    if not HOUR.fullmatch(brief):
        raise VaultError(f"The morning brief needs a time such as 07:00, and this is not one: {brief!r}")
    return brief


def systemd(python: str, program: Path, settings: Path, brief: str) -> dict[str, bytes]:
    _brief(brief)
    first, *rest = _command(python, program, settings)
    if set(first) & set("\"'\\"):  # systemd itself refuses these, and only here
        raise VaultError(f"systemd cannot start a program with a quote or backslash in its path: {first}")
    mark = MARK + json.dumps(str(settings))
    line = " ".join([_systemd_word(first, program=True), *map(_systemd_word, rest)])
    service = (f"{mark}\n[Unit]\nDescription=Executive Assistant - Turiya version: read the sources and write the notes\n\n"
               f"[Service]\nType=oneshot\nExecStart={line}\n")
    timer = (f"{mark}\n[Unit]\nDescription=Executive Assistant - Turiya version: every {MINUTES} minutes\n\n"
             f"[Timer]\nOnBootSec=2min\nOnUnitActiveSec={MINUTES}min\n# For the morning brief\nOnCalendar=*-*-* {brief}:00\n"
             f"Persistent=true\n\n[Install]\nWantedBy=timers.target\n")
    return dict(zip(FILES[SYSTEMD], (service.encode(), timer.encode())))


def launchd(python: str, program: Path, settings: Path, brief: str) -> dict[str, bytes]:
    hour, minute = map(int, _brief(brief).split(":"))
    data = {"Label": LABEL, "ProgramArguments": _command(python, program, settings), "RunAtLoad": True,
            "StartInterval": MINUTES * 60, "StartCalendarInterval": {"Hour": hour, "Minute": minute},
            "ProcessType": "Background", KEY: str(settings)}
    return {FILES[LAUNCHD][0]: plistlib.dumps(data)}


def render(machine: Machine, settings: Path, brief: str, python: str | None = None) -> dict[Path, bytes]:
    """Every file of the timer, by path."""
    made = {SYSTEMD: systemd, LAUNCHD: launchd}[machine.kind](python or machine.python, machine.program, settings, brief)
    return {machine.folder / name: data for name, data in made.items()}


# What is there now

def made_for(data: bytes) -> str | None:
    """The settings file that this timer file was made for, or None if we did not make it."""
    try:
        if data.startswith(MARK.encode()):
            found = json.loads(data.split(b"\n", 1)[0][len(MARK):])
        elif data.lstrip().startswith((b"<?xml", b"<plist")):
            found = plistlib.loads(data).get(KEY)
        else:
            return None
    except (ValueError, AttributeError, ExpatError, RecursionError, TypeError, KeyError, IndexError):
        return None
    try:
        return own.plain(found) if isinstance(found, str) else None
    except VaultError:  # setup never writes such a path, so this is not our file
        return None


def installed(machine: Machine) -> dict[Path, bytes]:
    """The timer files that are there. A link in the way is an error."""
    found = {path: own.read(path, machine.home) for path in machine.files()}
    return {path: one[0] for path, one in found.items() if one}


def ours(files: dict[Path, bytes], settings: Path) -> dict[Path, bytes]:
    """Of these files, the ones made for this settings file."""
    return {path: data for path, data in files.items() if made_for(data) == str(settings)}


# The scheduler

def _ask(machine: Machine, name: str) -> int | None:
    fill = {"uid": machine.uid, "plist": str(machine.files()[0])}
    # Word by word, so a path with spaces stays one word. A path is filled in last and is not looked at again.
    return machine.runner(tuple(word.format(**fill) for word in COMMANDS[machine.kind][name]))


def active(machine: Machine) -> bool | None:
    """Is the timer on? None if the scheduler cannot be asked."""
    code = _ask(machine, "active") if machine.available else None
    # Any other code means that there was no answer. launchctl ends with 113 for a service that is not loaded.
    if code not in ((0, 3, 4) if machine.kind == SYSTEMD else (0, 113)):
        return None
    return code == 0


def by_hand(machine: Machine) -> str:
    """The commands that start the timer, for a person to type."""
    if machine.kind == SYSTEMD:
        return f"systemctl --user daemon-reload && systemctl --user enable --now {NAME}.timer"
    return f'launchctl bootstrap gui/{machine.uid} "$HOME/{FOLDERS[LAUNCHD]}/{FILES[LAUNCHD][0]}"'


def start(machine: Machine) -> bool:
    """Load the files as they are now. True if the timer is on afterwards."""
    if not machine.available:
        return False
    if machine.kind == LAUNCHD:
        try:
            stop(machine)
        except VaultError:  # the caller says what to do by hand
            return False
        return _ask(machine, "start") == 0
    return all(_ask(machine, name) == 0 for name in ("reload", "enable", "start"))


def stop(machine: Machine) -> None:
    """Switch the timer off. An error if it may still be on, so that no file goes while it runs."""
    code = None
    if machine.kind == LAUNCHD and machine.available:
        if active(machine) is False:  # not loaded
            return
        code = _ask(machine, "stop")
        for _ in range(25):  # it goes away a moment later
            if code is None or active(machine) is False:
                break
            sleep(0.2)
        if active(machine) is False:
            return
    elif machine.kind == SYSTEMD:
        link = machine.folder / "timers.target.wants" / f"{NAME}.timer"
        code = _ask(machine, "stop") if machine.available else None
        answered = code is not None or not machine.available
        # Without the link, and with nobody to ask, it was never switched on.
        if code == 0 or answered and not os.path.islink(link) and (not machine.available or active(machine) is False):
            return
    raise VaultError("The background timer could not be switched off, so I left it and the settings as they are. "
                     "Try again after signing in to this computer in the usual way."
                     + (f" ({COMMANDS[machine.kind]['stop'][0]} ended with code {code})" if code else ""))


def as_left(path: Path, data: bytes, record: dict | None) -> bool:
    """Is this file as setup left it? While setup replaces a file, the record holds the hash of the old one too."""
    return own.digest(data) in ((record or {}).get("timer") or {}).get("files", {}).get(path.name, [])


def take_away(machine: Machine, files: dict[Path, bytes], record: dict | None) -> list[str]:
    """Switch the timer off and remove these files of ours. One that somebody has edited is renamed and kept."""
    if machine.files()[-1] in files:  # if only the .service is ours, the .timer is somebody else's and stays on
        stop(machine)
    said = []
    for path, data in files.items():
        if as_left(path, data, record):
            own.take_away(path, machine.home)
            said.append(f"Removed {path}")
        else:
            said.append(f"{path} is not as setup left it, so I kept it as {own.set_aside(path, machine.home).name}. It is off.")
    if machine.kind == SYSTEMD and machine.available:
        _ask(machine, "reload")
    return said
