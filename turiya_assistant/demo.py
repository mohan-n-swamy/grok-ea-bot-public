"""Runs the five steps over the sample data."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import act, file
from .collect import collect, load_setup, to_state
from .settings import Settings
from .understand import understand
from .vault import Vault, VaultError

SAMPLES = Path(__file__).resolve().parent / "samples"


@dataclass
class Result:
    daily: str
    brief: str
    people: list[str]
    changed: int = 0
    problems: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


def run(vault: Vault, samples: Path, settings: Settings) -> Result:
    setup = load_setup(samples, settings.owner, datetime.now(settings.zone).replace(tzinfo=None))
    now, today = setup.now, setup.now.date()

    loaded = collect(samples, vault.load_state(), now)                          # Collect
    picture = understand([i for one in loaded for i in one.items], setup.me)    # Understand
    done = file.ticked(vault.read(file.TODO))
    open_ = [t for t in picture.tasks if t.id not in done]
    proposals = act.propose(open_, today)                                       # Act: ideas for the brief, no more

    people = file.person_notes(picture, done, today)
    result = Result(f"Daily/{today}.md", f"Briefs/{today}.md", list(people))
    notes = {                                                                   # File
        result.daily: file.daily_note(loaded, picture, now),
        **people,
        file.TODO: file.todo_list(picture, done, today),
        result.brief: file.morning_brief(loaded, picture, open_, proposals, now),
    }
    for rel, blocks in notes.items():
        try:
            result.changed += vault.write_blocks(rel, blocks)
        except VaultError as err:
            result.problems.append(str(err))
        except OSError as err:
            result.problems.append(f"{rel}: could not be written ({err.strerror})")
    vault.save_state(to_state(loaded))
    result.missing = [f"{one.source}: {file.not_loaded(one, now)}" for one in loaded if one.error]
    return result                                                               # Answer: see answer.ask
