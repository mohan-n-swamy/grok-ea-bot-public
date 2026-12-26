#!/usr/bin/env python3
"""Install a hard stop at the top of writers whose vault blocks were removed on 2026-10-16 (C-110, C-117):
person-brain-sync.py, people-desk-sync.py, goals-nav-sweep.py, goals-nav-dispatch.sh. Idempotent. Undo: --remove."""
import sys
from pathlib import Path
BIN = Path.home() / ".local/bin"
TAG = "# gtd-twin retired-writer guard (2026-10-16, C-117)"
PY = f'{TAG}\nimport sys as _s; print("retired by gtd-twin 002 (C-117); its vault blocks were removed. Exit."); _s.exit(0)\n'
SH = f'{TAG}\necho "retired by gtd-twin 002 (C-117); exit"; exit 0\n'
for name in ["person-brain-sync.py", "people-desk-sync.py", "goals-nav-sweep.py", "goals-nav-dispatch.sh"]:
    p = BIN / name; t = p.read_text()
    lines = t.split("\n"); head = 1 if lines[0].startswith("#!") else 0
    fut = [i for i, l in enumerate(lines) if l.startswith("from __future__")]
    if fut and name.endswith(".py"):
        head = fut[-1] + 1                     # Python requires __future__ imports first
    if "--remove" in sys.argv:
        if TAG in t:
            g = (PY if name.endswith(".py") else SH).rstrip("\n").split("\n")
            k = next(i for i, l in enumerate(lines) if l == TAG)
            p.write_text("\n".join(lines[:k] + lines[k + len(g):])); print("removed", name)
        continue
    if TAG in t:
        print("already", name); continue
    p.write_text("\n".join(lines[:head]) + ("\n" if head else "") + (PY if name.endswith(".py") else SH) + "\n".join(lines[head:]))
    print("guarded", name)
