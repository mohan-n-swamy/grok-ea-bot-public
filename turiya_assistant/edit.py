"""Changes a few settings in the text of a settings file, and leaves the rest of the text as it is.

The standard library reads TOML but does not write it. So this edits lines, reads the result again, and refuses if that
is not exactly what was wanted. A file in an unusual form is therefore never damaged: it is left alone.
"""
from __future__ import annotations

import json
import re

from .settings import SettingsError, tomllib

Changes = dict  # {(table, key): value}. None takes the setting away


def apply(raw: dict, changes: Changes) -> dict:
    """The settings with these changes in them."""
    out = {table: dict(values) for table, values in raw.items()}
    for (table, key), value in changes.items():
        if value is not None:
            out.setdefault(table, {})[key] = value
        elif key in out.get(table, {}):
            del out[table][key]
    return out


def needed(raw: dict, changes: Changes) -> Changes:
    """Only the changes that change something."""
    return {(table, key): value for (table, key), value in changes.items() if raw.get(table, {}).get(key) != value}


def written(value) -> str:
    """A value as TOML. JSON writes text, numbers, true and lists of text in the same way."""
    return json.dumps(value, ensure_ascii=False)


def change(text: str, raw: dict, changes: Changes, is_json: bool) -> str:
    """The new text of a settings file. `raw` is what the old text says."""
    if not changes:
        return text
    wanted = apply(raw, changes)
    if is_json:
        return json.dumps(wanted, ensure_ascii=False, indent=2) + "\n"
    if tomllib is None:
        raise SettingsError("TOML needs Python 3.11 or newer. Use a settings file that ends in .json.")
    out = _toml(text, changes)
    try:
        good = tomllib.loads(out) == wanted
    except ValueError:
        good = False
    if not good:
        lines = "\n".join(f"  {table}.{key}" + (f" = {written(v)}" if v is not None else ": take it out")
                          for (table, key), v in changes.items())
        raise SettingsError("this file is in a form that I cannot change safely, so I left it alone. "
                            f"Change these settings yourself:\n{lines}")
    return out


def _any(name: str) -> str:
    return rf"(?:{name}|\"{name}\"|'{name}')"


def _reads(text: str) -> dict | None:
    try:
        return tomllib.loads(text.replace("\r", ""))  # a line cut from a file with Windows line ends
    except ValueError:
        return None


def _comment(line: str) -> str:
    """The comment at the end of a line such as: zone = "auto"  # as this computer."""
    whole = _reads(line)
    for spot in re.finditer(r"\s*#", line):
        if whole is not None and _reads(line[:spot.start()]) == whole:
            return line[spot.start():].rstrip("\r")
    return ""


def _toml(text: str, changes: Changes) -> str:
    end = "\r" if "\r\n" in text else ""
    lines = text.split("\n")
    for (table, key), value in changes.items():
        head = re.compile(rf"\s*\[\s*{_any(table)}\s*\]\s*(?:#.*)?")
        start = next((n for n, line in enumerate(lines) if head.fullmatch(line)), None)
        if start is None:
            if value is None:
                continue
            while lines and not lines[-1].strip():
                lines.pop()
            lines += [*([end] if lines else []), f"[{table}]{end}", ""]
            start = len(lines) - 2
        stop = next((n for n in range(start + 1, len(lines)) if re.match(r"\s*\[", lines[n])), len(lines))
        first = next((n for n in range(start + 1, stop) if re.match(rf"\s*{_any(key)}\s*=", lines[n])), None)
        new = f"{key} = {written(value)}"
        if first is not None:
            last = next((n for n in range(first + 1, stop + 1) if _reads("\n".join(lines[first:n])) is not None), stop)
            indent = re.match(r"\s*", lines[first])[0]
            note = _comment(lines[first]) if last == first + 1 else ""
            lines[first:last] = [] if value is None else [f"{indent}{new}{note}{end}"]
        elif value is not None:
            used = [n for n in range(start, stop) if lines[n].strip() and not lines[n].lstrip().startswith("#")]
            lines.insert(used[-1] + 1, new + end)
    return "\n".join(lines)
