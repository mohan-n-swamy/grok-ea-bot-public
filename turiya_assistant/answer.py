"""Step 4, Answer: find the lines in the finished notes that fit a question.

Word matching only: no AI and no network. It reads the notes and never the mail, calendar or chats.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass

from .file import FLAG
from .text import clean, cut, fold
from .vault import ARCHIVE, Vault, VaultError

WORD = re.compile(r"[^\W_]+")
QUOTED = re.compile(r'"([^"]+)"')
FILLER = frozenset("""a about am an and any are as at be been by can could did do does for from had has have he her him
his how i in is it its me my of on or our she should tell that the their them they this to us was we were what when
where which who whom why will with would you your""".split())


@dataclass(frozen=True)
class Hit:
    note: str
    line: int
    heading: str  # tells "You owe them" from "They owe you"
    text: str


def words(text: str) -> set[str]:
    """Lower-case words without fillers. A plural or "owes" matches its short form."""
    text = re.sub(r"\]\([^)]*\)|\^[cti]-[0-9a-f]+|&(?:quot|amp|lt|gt);", " ", text)  # link targets, IDs, entities
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in WORD.findall(text.casefold().replace("'s", "").replace("’s", "")) if w not in FILLER}


def readable(line: str) -> str:
    """A note line for the terminal: no list mark or ID, and no links, since they only work inside the note."""
    # An escaped bracket is somebody's text and starts no link. Else a "](" in a quote could take its end away.
    line = re.sub(r"(?<!\\)\[((?:\\.|[^\]\\])*)\]\((?:<[^>]*>|[^)]*)\)", r"\1", line)
    return re.sub(r"^\s*[-*+] (?:\[.\] )?|\s*\^[cti]-[0-9a-f]+$", "", line)


def short_row(text: str, limit: int) -> str:
    """A row cut to size. The label on text aimed at an AI is kept."""
    if len(text) > limit and FLAG in text:
        return cut(text.replace(FLAG, ""), limit - len(FLAG)) + FLAG
    return cut(text, limit)


def ask(vault: Vault, question: str, limit: int = 5) -> list[Hit]:
    wanted = words(question)
    rows = []  # (hit, words on the line, words of the note name and headings above it)
    for note in vault.notes():
        try:
            text = vault.read(note).decode("utf-8", "replace")
        except (OSError, VaultError):
            continue
        name = words(note.rsplit("/", 1)[-1][:-3])
        title, heading = "", set()
        for number, line in enumerate(text.splitlines(), 1):
            if line.startswith("#"):
                title = clean(line.lstrip("#"))
                heading = words(title)
            elif line.strip() and not line.startswith("<!--"):
                rows.append((Hit(note, number, title, readable(short_row(line, 1000))), words(line), name | heading))
    seen_in = Counter(w for _, on_line, around in rows for w in wanted & (on_line | around))
    scored = []
    for hit, on_line, around in rows:
        score = sum(math.log(1 + len(rows) / seen_in[w]) * (1 if w in on_line else 0.6)
                    for w in wanted & (on_line | around))
        if wanted & on_line or (wanted and wanted <= around):
            folder, slash, _ = hit.note.partition("/")
            # An archived row never comes before a current one that fits as well. The disk may spell it "archive".
            past = bool(slash) and fold(folder) == fold(ARCHIVE)
            scored.append((-score * (0.6 if past else 1), past, hit.note, hit.line, hit))
    scored.sort(key=lambda s: s[:4])
    best: list[Hit] = []
    shown: list[str] = []
    for score, *_, hit in scored:
        if score > scored[0][0] / 2:  # scores are negative: less than half as good as the best line
            break
        fact = max(QUOTED.findall(hit.text), key=len, default=hit.text)
        if any(fact in other for other in shown):  # the same fact in a second note
            continue
        best.append(hit)
        shown.append(hit.text)
        if len(best) == limit:
            break
    return best
