#!/usr/bin/env python3
"""One-shot hygiene: supersede later open copies of the same NORM(text)+direction+person.

Keeps the earliest capture (created, then aid). Dry-run by default: prints what
it would change and writes nothing. --apply updates only the --db file.

Never defaults to the live store. Pass --db explicitly. This script must not be
hooked into the regular sync.
"""
from __future__ import annotations

import argparse, os, sqlite3, sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Import NORM from desk without connecting to a live vault/db: tests and dry-runs
# set KNOWLEDGE_VAULT / GTD_TWIN_DATA first when they need a store, but NORM is a
# pure function. We load only the regex helper here to stay import-light if the
# package path is awkward; fall back to a local copy that must stay in step.
def _norm(t):
    import re
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"\]\]|\[\[|⚠|^confirm:", "", (t or "").lower())).strip()

OPEN = ("active", "inactive", "suspended", "provisional")
LIVE_DEFAULT = Path.home() / ".local/share/gtd-twin/actions.db"


def key_of(text, direction, person):
    return (_norm(text), direction or "", (person or "").strip().lower())


def groups_from(con):
    rows = [dict(r) for r in con.execute(
        f"SELECT aid, text, direction, person, due, status, source, source_ref, created, rev "
        f"FROM actions WHERE status IN ({','.join('?' * len(OPEN))})",
        OPEN,
    )]
    groups = defaultdict(list)
    for a in rows:
        groups[key_of(a["text"], a["direction"], a["person"])].append(a)
    return groups


def plan(groups):
    """List (keep, [later, ...]) for every group with copies. Keep earliest created, then aid."""
    out = []
    for rows in groups.values():
        if len(rows) < 2:
            continue
        rows = sorted(rows, key=lambda a: (
            a.get("created") or "",
            0 if (a.get("source") or "") == "capture" else 1,
            a["aid"],
        ))
        out.append((rows[0], rows[1:]))
    out.sort(key=lambda kv: (kv[0].get("created") or "", kv[0]["aid"]))
    return out


def counts(con):
    def n(where, args=()):
        return con.execute("SELECT COUNT(*) FROM actions WHERE " + where, args).fetchone()[0]
    open_all = n(f"status IN ({','.join('?'*len(OPEN))})", OPEN)
    na = n(f"status IN ('active','inactive','suspended') AND direction='mine'")
    ea = n(f"status IN ('active','provisional')")
    return {"open": open_all, "next_actions": na, "ea_tasks": ea}


def unique_open(con, statuses, direction=None):
    q = f"SELECT text, direction, person FROM actions WHERE status IN ({','.join('?'*len(statuses))})"
    args = list(statuses)
    if direction:
        q += " AND direction=?"
        args.append(direction)
    seen = set()
    for t, d, p in con.execute(q, args):
        seen.add(key_of(t, d, p))
    return len(seen)


def fmt_row(a):
    text = (a["text"] or "").replace("\n", " ")
    if len(text) > 80:
        text = text[:77] + "..."
    return (f"{a['aid']} rev {a['rev']} {a['status']} {a['source']} "
            f"created={a['created'] or '-'} due={a['due'] or '-'} {text}")


def apply(con, planned):
    n = 0
    for keep, later in planned:
        for a in later:
            con.execute(
                "UPDATE actions SET status='superseded', resolution=?, rev=rev+1, last_touched=datetime('now') "
                "WHERE aid=? AND aid!=? AND status IN ('active','inactive','suspended','provisional')",
                (f"merged:{keep['aid']}", a["aid"], keep["aid"]),
            )
            if con.execute("SELECT changes()").fetchone()[0]:
                n += 1
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", required=True, help="path to an actions.db copy (required; no live default)")
    ap.add_argument("--apply", action="store_true", help="write superseded rows (off by default)")
    ap.add_argument("--allow-live", action="store_true",
                    help="required together with --apply if --db is the live store")
    args = ap.parse_args(argv)
    db = Path(args.db).expanduser().resolve()
    if not db.is_file():
        print(f"supersede-open-duplicates: no db at {db}", file=sys.stderr)
        return 2
    live = LIVE_DEFAULT.resolve() if LIVE_DEFAULT.exists() else LIVE_DEFAULT
    if args.apply and db == live and not args.allow_live:
        print("supersede-open-duplicates: REFUSE: --apply on the live store requires --allow-live", file=sys.stderr)
        return 2
    mode = "rw" if args.apply else "ro"
    con = sqlite3.connect(f"file:{db}?mode={mode}", uri=True)
    con.row_factory = sqlite3.Row
    try:
        before = counts(con)
        before_na_u = unique_open(con, ("active", "inactive", "suspended"), "mine")
        before_ea_u = unique_open(con, ("active", "provisional"))
        planned = plan(groups_from(con))
        later_n = sum(len(x[1]) for x in planned)
        print(f"db: {db}")
        print(f"mode: {'APPLY' if args.apply else 'DRY-RUN (no writes)'}")
        print(f"groups with copies: {len(planned)}")
        print(f"later copies to supersede: {later_n}")
        print(f"next actions (mine, open): {before['next_actions']} -> {before_na_u} unique")
        print(f"EA tasks (active+provisional): {before['ea_tasks']} -> {before_ea_u} unique")
        # highlight the KY x3 example when present
        print("examples:")
        shown = 0
        ky = [p for p in planned if "store and occ openings file" in _norm(p[0]["text"])]
        for keep, later in (ky or planned)[:8]:
            print(f"  KEEP  {fmt_row(keep)}")
            for a in later:
                print(f"    SUPERSEDE {fmt_row(a)}")
            shown += 1
        if len(planned) > shown:
            print(f"  ... {len(planned) - shown} more groups")
        if args.apply:
            n = apply(con, planned)
            con.commit()
            after = counts(con)
            print(f"applied: superseded {n}")
            print(f"next actions after: {after['next_actions']}")
            print(f"EA tasks after: {after['ea_tasks']}")
        else:
            print("dry-run: no rows changed")
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
