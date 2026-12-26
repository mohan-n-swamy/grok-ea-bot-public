#!/usr/bin/env python3
"""gtd-capture-digest: one short daily digest note per source per day, from gtd-twin's actions.db, into the vault.

Owner decision 16 Nov 2026: every input lands on worker_node, is filtered, is captured in Obsidian on the way, then
reaches the EA. This writes the "captured in Obsidian" step. STAGED: no unit or timer runs it until the EA says go.

  gtd-capture-digest.py [--date YYYY-MM-DD] [--source gmail-work|calendar-work|all] [--out /tmp/FILE.md] [--dry-run]

Writes <vault>/<CAPTURE_DIR>/YYYY-MM-DD-<source>.md (CAPTURE_DIR default raw/captures/digest; Open Brain's ingest
already skips raw/). A rerun overwrites the same day's note (temp file, then rename). Writes nowhere else: no
gtd-desk markers, no daily or weekly notes. --out writes one note to an explicit path under /tmp (samples).

Per item: time in your time zone (GTD_TWIN_TZ, or this computer's own), subject or title, sender or attendee NAME only (people-note stems), and the source id.
Never: mail bodies, email addresses (masked in subjects), WhatsApp JIDs or internal ids. Phone numbers that appear
in a subject or title are KEPT in the vault note (owner decision 16 Nov 2026: they identify who wrote); Open Brain stays
at zero numbers because its ingest never reads CAPTURE_DIR and strips numbers from everything it does read.
Reads actions.db read-only. Prints counts only. With GTD_CAPTURE_HEARTBEAT=1 (the unit sets it) it writes the
ops-heartbeat gtd-capture-digest (ok with counts, or fail with the error) through ~/.local/bin/ops_helpers.
"""
import argparse, datetime as dt, json, os, re, sqlite3, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from turiya_assistant.clock import zone_or_system  # noqa: E402

TZ = zone_or_system(os.environ.get("GTD_TWIN_TZ", "").strip())
HOME = Path.home()
VAULT = Path(os.environ.get("KNOWLEDGE_VAULT", HOME / "vaults/KnowledgeGarden"))
DB = Path(os.environ.get("GTD_TWIN_DATA", HOME / ".local/share/gtd-twin")) / "actions.db"
CAPTURE_DIR = os.environ.get("CAPTURE_DIR", "raw/captures/digest")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
WA_JID = re.compile(r"\b\d{8,15}@(?:s\.whatsapp\.net|c\.us|g\.us)\b")
SOURCES = ("gmail-work", "calendar-work")


def clean(text, limit=120):
    t = WA_JID.sub("[wa-id]", text or "")
    t = EMAIL.sub("[email]", t)
    t = re.sub(r"[\r\n|]+", " ", t).strip()
    return (t[: limit - 1] + "…") if len(t) > limit else t


def local(ts):
    d = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=TZ)).astimezone(TZ)


def gmail_items(con, day):
    counts, items = {}, []
    for r in con.execute("SELECT native_id, ts, sender, subject, verdict FROM source_items WHERE source='gmail-work'"):
        t = local(r[1])
        if t.date() != day:
            continue
        counts[r[4]] = counts.get(r[4], 0) + 1
        if r[4] in ("relevant", "maybe"):  # passed the filter; ignored and quarantined are counted, not listed
            items.append((t, f"{t:%H:%M %Z} · {clean(r[3]) or '(no subject)'} · {clean(r[2], 60) or '(not in people notes)'}"
                             f" · `gmail-work/{r[0]}`"))
    return items, {"seen_" + k: v for k, v in sorted(counts.items())}


def calendar_items(con, day):
    items = []
    for r in con.execute("SELECT event_id, start, title, attendees FROM meetings"):
        t = local(r[1])
        if t.date() != day:
            continue
        names = ", ".join(clean(s, 40) for s in json.loads(r[3] or "[]")) or "(no known attendees)"
        items.append((t, f"{t:%H:%M %Z} · {clean(r[2])} · {names} · `calendar-work/{r[0]}`"))
    return items, {}


def render(source, day, items, extra):
    fm = ["---", f"source: {source}", f"date: {day}", f"items: {len(items)}"]
    fm += [f"{k}: {v}" for k, v in extra.items()]
    fm += [f"generated: {dt.datetime.now(TZ):%Y-%m-%dT%H:%M%z}", "generator: gtd-capture-digest", "tags:", "  - capture-digest", "---"]
    body = [f"# {day} · {source}", ""] + ([f"- {line}" for _, line in sorted(items)] or ["_Nothing captured._"])
    return "\n".join(fm + [""] + body) + "\n"


def write(path, text):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def beat(status, detail):
    if os.environ.get("GTD_CAPTURE_HEARTBEAT") != "1":
        return
    sys.path.insert(0, str(HOME / ".local/bin"))
    from ops_helpers import heartbeat
    heartbeat("gtd-capture-digest", status, detail)


def main(argv=None):
    try:
        done = run(argv)
    except SystemExit as e:
        if e.code not in (0, None):
            beat("fail", str(e.code))
        raise
    except Exception as e:
        beat("fail", f"{type(e).__name__}: {e}"[:300])
        raise
    beat("ok", json.dumps(done))
    return 0


def run(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default=dt.datetime.now(TZ).date().isoformat())
    ap.add_argument("--source", default="all", choices=SOURCES + ("all",))
    ap.add_argument("--out")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    day = dt.date.fromisoformat(a.date)
    sources = SOURCES if a.source == "all" else (a.source,)
    if a.out and (len(sources) != 1 or not os.path.realpath(a.out).startswith("/tmp/")):
        sys.exit("--out needs one --source and a path under /tmp")
    base = (VAULT / CAPTURE_DIR).resolve()
    done = {}
    with sqlite3.connect(f"file:{DB}?mode=ro", uri=True) as con:
        for s in sources:
            items, extra = (gmail_items if s == "gmail-work" else calendar_items)(con, day)
            path = Path(a.out) if a.out else base / f"{day}-{s}.md"
            if not a.out and path.resolve().parent != base:
                sys.exit("refusing to write outside the capture dir")
            if not a.dry_run:
                write(path, render(s, day, items, extra))
            print(json.dumps({"source": s, "date": str(day), "items": len(items), **extra,
                              "path": str(path), "written": not a.dry_run}))
            done[s] = len(items)
    return done


if __name__ == "__main__":
    sys.exit(main())
