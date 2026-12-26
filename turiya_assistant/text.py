"""Turns text from outside into one safe line of Markdown.

Everything that arrives by mail, calendar or chat is hostile until shown otherwise. It must not be able to
close our markers, start a task, embed a remote image, or run a query in a notes app.
"""
from __future__ import annotations

import re
import unicodedata

JOINERS = "\u200c\u200d"  # needed by several Indian scripts and by emoji
LINK = re.compile(r"https://[A-Za-z0-9./_~:?&=%#+@,-]+")
ADDRESS = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# A note's file name is at most "name - address 9999.md", and disks allow 255 bytes.
NAME_BYTES = 120


def fold(name: str) -> str:
    """For comparing names: the same letters typed two ways, or in another case, are one name."""
    return unicodedata.normalize("NFC", name).casefold()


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


def label(source: str) -> str:
    """The name of a source, for a heading or the start of a line."""
    return "WhatsApp" if source == "whatsapp" else source.capitalize()


def md(value: str, limit: int = 400) -> str:
    """Clean text, escaped so that Markdown and notes apps show it and never act on it."""
    line = clean(value, limit)
    line = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    line = re.sub(r"([\\`*\[\]#|~$^])", r"\\\1", line)
    return line.replace("%%", r"\%\%").replace("==", r"\=\=")


def quote(value: str, limit: int = 400) -> str:
    """Someone else's words in double quotes. A quote mark inside becomes &quot;, so it cannot close them."""
    inside = md(value, limit).replace('"', "&quot;")
    return f'"{inside}"'


def cut(line: str, limit: int) -> str:
    """A line of a note, cleaned and made short. If the cut is inside a quote, the quote is closed again."""
    whole = clean(line, len(line) + 1)
    if len(whole) <= limit:
        return whole
    short = whole[:limit - 2].rstrip()
    return short + ('…"' if short.count('"') % 2 else "…")


def safe_link(value: str) -> str:
    """A plain https link, or nothing."""
    return value if LINK.fullmatch(value) else ""


def safe_address(value: str) -> str:
    """A plain mail address, or nothing."""
    return value if len(value) <= 254 and ADDRESS.fullmatch(value) else ""


def file_name(value: str) -> str:
    """A person's name as a file name: no path separators, no leading dots."""
    kept = "".join(c if c.isalnum() or unicodedata.category(c).startswith("M") or c in " -'" + JOINERS else " "
                   for c in clean(value, 80))
    short = " ".join(kept.split()).encode()[:NAME_BYTES].decode(errors="ignore")  # never half a character
    return short.strip(" -'") or "Unknown"
