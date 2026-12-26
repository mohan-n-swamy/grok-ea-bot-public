"""The route: Collect, Understand, File, Answer, Act, in that order. `demo` and `run` both use it.

A source that fails never stops the route, and Open Brain is optional. The health of every step and source goes into
.turiya-assistant/status.json: no message text, only times, counts and reasons.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, time, tzinfo
from time import monotonic

from . import act, file
from .collect import Loaded, Setup, Source, SourceError, collect, to_state
from .settings import Settings
from .text import clean
from .understand import outside_hours, understand
from .vault import ARCHIVE, STATE, STATUS, Vault, VaultError

STEPS = ("collect", "understand", "file", "answer", "act")
OK, FAILED, OFF, NOT_RUN = "ok", "failed", "off", "not run"
NOT_CONFIGURED, UNAVAILABLE = "not configured", "optional: unavailable"

# Says how many memories it can reach, or raises. Its answer goes into the status and never into the notes.
OpenBrain = Callable[[], int]


@dataclass
class Result:
    daily: str
    brief: str
    people: list[str] = field(default_factory=list)
    changed: int = 0
    problems: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    status: dict = field(default_factory=dict)


@dataclass
class _Step:
    items: int = 0
    error: str = ""


class _Health:
    """Builds the status of this run on top of the last one, so it still knows when something last worked."""

    def __init__(self, old: dict, now: datetime, zone: tzinfo):
        self.old, self.zone, self.now = old, zone, self._stamp(now, zone)
        self.new = {"version": 1, "run_at": self.now, "ok": False, "sources": {}, "optional": {},
                    "steps": {name: self._entry("steps", name, NOT_RUN) for name in STEPS}}

    @staticmethod
    def _stamp(when: datetime, zone: tzinfo) -> str:
        return when.replace(tzinfo=zone).isoformat(timespec="minutes")

    def _entry(self, group: str, name: str, state: str, error: str = "", took: int = 0, items: int = 0) -> dict:
        before = self.old.get(group)
        before = before.get(name) if isinstance(before, dict) else None
        before = before if isinstance(before, dict) else {}
        kept = {key: before[key] if isinstance(before.get(key), str) else None
                for key in ("last_ok", "last_error", "last_error_at")}
        for key in ("last_ok", "last_error_at"):
            if not _is_time(kept[key]):
                kept[key] = None
        if state == OK:
            kept["last_ok"] = self.now
        if error:
            kept.update(last_error=error, last_error_at=self.now)
        return {"state": state, **kept, "duration_ms": took, "items_count": items}

    @contextmanager
    def step(self, name: str):
        """Times one step. An error in it is recorded, and then stops the route."""
        step, start = _Step(), monotonic()
        try:
            yield step
        except BaseException as err:  # Ctrl-C too: a step that was cut short did not work
            if isinstance(err, VaultError):
                step.error = clean(str(err)) or "no reason given"
            else:
                step.error = f"it stopped with {type(err).__name__}"
            raise
        finally:
            self.new["steps"][name] = self._entry("steps", name, FAILED if step.error else OK, step.error,
                                                  round((monotonic() - start) * 1000), step.items)

    def source(self, one: Loaded) -> None:
        entry = self._entry("sources", one.source, OFF if one.off else FAILED if one.error else OK, one.error, one.took,
                            len(one.items))
        entry["last_ok"] = self._stamp(one.since, self.zone) if one.since else None  # as the notes say it
        self.new["sources"][one.source] = entry

    def open_brain(self, hook: OpenBrain | None) -> None:
        state, error, items, start = NOT_CONFIGURED, "", 0, monotonic()
        if hook:
            try:
                state, items = OK, int(hook())
            except SourceError as err:
                state, error = UNAVAILABLE, clean(str(err)) or "no reason given"
            except (Exception, SystemExit) as err:
                state, error = UNAVAILABLE, f"it stopped with {type(err).__name__}"
        self.new["optional"]["open_brain"] = self._entry("optional", "open_brain", state, error,
                                                         round((monotonic() - start) * 1000), items)

    def finish(self) -> dict:
        """The new status. If only the durations differ, the old one stands, so the same run twice changes no file."""
        self.new["ok"] = all(step["state"] == OK for step in self.new["steps"].values())
        return self.old if _untimed(self.old) == _untimed(self.new) else self.new


def _is_time(value) -> bool:
    try:
        datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return True


def _untimed(status: dict) -> str:
    """The status as text with every whole-number duration alike.

    Anything damaged stays different, so it is written again: a duration that is missing or is no whole number, and
    1 where true belongs.
    """
    def alike(value):
        if isinstance(value, dict):
            return {key: 0 if key == "duration_ms" and type(v) is int else alike(v) for key, v in value.items()}
        return value
    return json.dumps(alike(status), sort_keys=True)


def _not_shipped() -> int:
    raise SourceError("this release has no Open Brain adapter")


def open_brain(settings: Settings) -> OpenBrain | None:
    """No adapter ships yet, so switching it on gives "optional: unavailable"."""
    return _not_shipped if settings.open_brain else None


def run(vault: Vault, sources: list[Source], setup: Setup, settings: Settings,
        brain: OpenBrain | None = None) -> Result:
    now, today = setup.now, setup.now.date()
    health = _Health(vault.load_own(STATUS), now, settings.zone)
    result = Result(f"Daily/{today}.md", f"Briefs/{today}.md")

    def problem(rel: str, err: VaultError | OSError) -> None:
        result.problems.append(str(err) if isinstance(err, VaultError) else f"{rel}: could not be written ({err.strerror})")

    def write(notes: dict[str, dict[str, str]], step: _Step, bad: int = 0) -> None:
        """One note that cannot be written does not stop the others. `bad` counts those that failed before."""
        for rel, blocks in notes.items():
            try:
                result.changed += vault.write_blocks(rel, blocks)
                step.items += 1
            except (VaultError, OSError) as err:
                problem(rel, err)
                bad += 1
        if bad:
            step.error = f"notes that could not be written: {bad}"

    def archive_first(notes: dict[str, dict[str, str]], archive: dict[str, str] | None) -> dict[str, dict[str, str]]:
        """Archives every row that these notes are about to lose, and returns the notes that may now be written.

        If that fails, a note that would lose a row stays as it is. `archive` is None if it could not be read. Then the
        to-do list stays too: a task that comes back may be ticked only in the archive, and the list wins over it.
        """
        leavers = {}
        for rel in sorted(notes, key=lambda rel: rel != file.TODO):  # to-dos first, then what was said
            blocks = notes[rel]
            for name in {"todo", "person"} & set(blocks):
                try:
                    leavers[rel] = file.leaving(rel, vault.block(rel, name), blocks[name])
                except (VaultError, OSError):  # write() meets the same error, reports it, and leaves the note alone
                    pass
        if archive is not None:
            rows = file.archive_rows(list(leavers.values()), archive)
            if not rows:
                return notes
            rel = file.archive_path(today)
            try:
                rel, head, text = file.archive_note(rows, vault.block(rel, "archive"), today)
                result.changed += vault.add_to_archive(rel, head, text)
                return notes
            except (VaultError, OSError) as err:
                problem(rel, err)
        waiting = [rel for rel, rows in leavers.items() if rows]
        result.problems += [f"{rel}: left as it is, because its old rows could not be archived" for rel in waiting]
        if archive is None and file.TODO not in waiting:
            result.problems.append(f"{file.TODO}: left as it is, because the archive could not be read for your ticks")
            waiting.append(file.TODO)
        return {rel: blocks for rel, blocks in notes.items() if rel not in waiting}

    try:
        with health.step("collect") as step:
            loaded = collect(sources, vault.load_own(STATE), now)
            step.items = sum(len(one.items) for one in loaded)
            for one in loaded:
                health.source(one)
        health.open_brain(brain)

        with health.step("understand") as step:
            picture = understand([i for one in loaded for i in one.items], setup.me)
            hours = time.fromisoformat(settings.work_start), time.fromisoformat(settings.work_end)
            outside = frozenset(i for i in picture.others if i.source == "calendar" and i.time.date() == today
                                and not i.all_day and outside_hours(i, *hours))
            step.items = len(picture.tasks)

        with health.step("file") as step:
            todo, archive = vault.read(file.TODO), None
            try:
                archive = vault.archived()
            except (VaultError, OSError) as err:
                problem(ARCHIVE, err)
            done = file.ticked(todo, archive or {})
            people = file.person_notes(picture, done, today)
            result.people = list(people)
            filed = {result.daily: file.daily_note(loaded, picture, now, outside), **people,
                     file.TODO: file.todo_list(picture, done, today)}
            ready = archive_first(filed, archive)
            write(ready, step, len(result.problems))  # the first problems of a run are from this step
            vault.save_own(STATE, to_state(loaded))

        with health.step("answer") as step:  # `ask` reads only the notes, so they must be there to read
            for rel in filed:
                try:
                    step.items += bool(vault.read(rel))
                except (VaultError, OSError):
                    pass
            if step.items < len(filed):
                step.error = f"notes that could not be read back: {len(filed) - step.items}"

        with health.step("act") as step:  # ideas in the brief, no more
            open_ = [t for t in picture.tasks if t.id not in done]
            proposals = act.propose(open_, today)
            write({result.brief: file.morning_brief(loaded, picture, open_, proposals, now, outside)}, step)
            step.items = len(proposals)
    finally:
        result.status = health.finish()
        vault.save_own(STATUS, result.status)
    result.missing = [f"{one.source}: {file.not_loaded(one, now)}" for one in loaded if one.error]
    return result
