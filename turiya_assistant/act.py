"""Step 5, Act: propose, and nothing else.

There is no function here or anywhere else in this package that carries out a proposal. A proposal is a line in
the morning brief. Its kind comes from the fixed list below and never from the text of a message.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .understand import Task

REPLY = "Reply to"
KEEP = "Keep your promise to"
CHASE = "Ask for an update from"


@dataclass(frozen=True)
class Proposal:
    kind: str
    task: Task


def propose(open_tasks: list[Task], today: date) -> list[Proposal]:
    """Answer requests, keep promises, and chase what others owe me once it is due."""
    out = []
    for task in open_tasks:
        if task.mine:
            out.append(Proposal(KEEP if task.promise else REPLY, task))
        elif task.due and task.due <= today:
            out.append(Proposal(CHASE, task))
    return out
