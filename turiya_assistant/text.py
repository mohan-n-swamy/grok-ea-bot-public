"""Turns text from outside into one safe line of Markdown.

Everything that arrives by mail, calendar or chat is hostile until shown otherwise. It must not be able to
close our markers, start a task, embed a remote image, or run a query in a notes app.
"""
from __future__ import annotations

import re
import unicodedata

JOINERS = "\u200c\u200d"  # needed by several Indian scripts and by emoji
LINK = re.compile(r"https://[A-Za-z0-9./_~:?&=%#+@,-]+")


def clean(value: str, limit: int = 400) -> str:
    """One line, without control characters, invisible characters or direction overrides."""
    out = []
    for ch in value:
        kind = unicodedata.category(ch)
        if kind in ("Cc", "Zl", "Zp"):
            out.append(" ")
        elif kind in ("Cf", "Co", "Cs", "Cn") and ch not in JOINERS:
            continue
        else:
            out.append(ch)
    line = " ".join("".join(out).split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def md(value: str, limit: int = 400) -> str:
    """Clean text, escaped so that Markdown and notes apps show it and never act on it."""
    line = clean(value, limit)
    line = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    line = re.sub(r"([\\`*\[\]#|~$^])", r"\\\1", line)
    return line.replace("%%", r"\%\%").replace("==", r"\=\=")


def quote(value: str) -> str:
    return f'"{md(value)}"'


def safe_link(value: str) -> str:
    """A plain https link, or nothing."""
    return value if LINK.fullmatch(value) else ""


def file_name(value: str) -> str:
    """A person's name as a file name: no path separators, no leading dots."""
    kept = "".join(c if c.isalnum() or unicodedata.category(c).startswith("M") or c in " -'" + JOINERS else " "
                   for c in clean(value, 80))
    return " ".join(kept.split()).strip(" -'") or "Unknown"
