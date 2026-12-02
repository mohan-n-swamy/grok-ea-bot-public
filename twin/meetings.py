"""Meetings job (F04, F14). Calendar -> one note per event (matched by event_id) + Prep from the store.

Replaces pre-meeting-brief / -tomorrow / -sweep. Emails nothing (C-29). No backfill (C-28).
"""
import datetime as dt, importlib.util, json, re
from . import config, gws, people, store
from .util import clean_title, TZ, iso, now, replace_block, write_note, rel

ACCOUNT = "work"

def _mp():
    spec = importlib.util.spec_from_file_location("meeting_prep", config.LOCAL_BIN / "meeting-prep.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m

def fetch(day_offset):
    start = now().replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=day_offset)
    params = {"calendarId": "primary", "timeMin": start.isoformat(), "timeMax": (start + dt.timedelta(days=1)).isoformat(),
              "singleEvents": True, "orderBy": "startTime", "maxResults": 50}
    return gws.call(ACCOUNT, ["calendar", "events", "list", "--params", json.dumps(params)]).get("items", []) or []

def find_note(event_id, yyyymmdd):
    for f in config.MEETINGS_DIR.rglob(f"{yyyymmdd}*.md"):
        try:
            if event_id in f.read_text(encoding="utf-8", errors="replace")[:2000]:
                return f
        except OSError:
            pass
    return None

def build_note(ev, start, stems, title):
    t = (config.TEMPLATES / "Meeting.md").read_text(encoding="utf-8")
    t = t.replace('<% tp.date.now("YYYY-MM-DD") %>', start.strftime("%Y-%m-%d")).replace("<% tp.file.title %>", title)
    tags = "".join(f"\n  - {people.tag(s)}" for s in stems)                           # C-107
    t = t.replace("tags:\n  - meeting", "tags:\n  - meeting" + tags, 1)                # C-104: meeting first
    t = re.sub(r"^time:.*$", f"time: \"{start:%H:%M}\"", t, count=1, flags=re.M)
    t = re.sub(r"^attendees: \[\]$", "attendees: [" + ", ".join(f'"[[{s}]]"' for s in stems) + "]", t, count=1, flags=re.M)
    t = re.sub(r"^event_id:.*$", f"event_id: {ev['id']}", t, count=1, flags=re.M)
    return t

def prep_body(con, stems):
    lines = []
    acts = store.open_actions(con)
    for s in stems:
        mine = [a for a in acts if a["person"] == s]
        owe = [a for a in mine if a["direction"] in ("owe", "mine")]
        owed = [a for a in mine if a["direction"] == "owed"]
        if not (owe or owed):
            continue
        lines.append(f"**[[{s}]]**")
        lines += [f"- I owe: {a['text']}" + (f" (due {a['due']})" if a["due"] else "") for a in owe[:5]]
        lines += [f"- Owes me: {a['text']}" + (f" (due {a['due']})" if a["due"] else "") for a in owed[:5]]
    return "\n".join(lines) or "%% No open items with these attendees. %%"

def run(log=print):
    con = store.connect()
    mp = _mp()
    stats = {"events": 0, "skipped": 0, "created": 0, "prepped": 0}
    for off in (0, 1):
        for ev in fetch(off):
            ok, why = mp.should_capture(ev)
            if ev.get("eventType") in ("outOfOffice", "focusTime", "workingLocation") or \
               re.search(r"\bout of office\b|\booo\b", ev.get("summary", ""), re.I):
                ok = False                             # not a meeting
            day = (now() + dt.timedelta(days=off)).strftime("%Y-%m-%d")
            if ev.get("start", {}).get("dateTime", "")[:10] < day:
                ok = False                             # multi-day event that started earlier: no new note, no prep
            if not ok or not ev.get("start", {}).get("dateTime"):
                stats["skipped"] += 1
                continue
            stats["events"] += 1
            start = dt.datetime.fromisoformat(ev["start"]["dateTime"].replace("Z", "+00:00")).astimezone(TZ)
            stems = sorted({s for s in (people.by_email(a.get("email")) for a in ev.get("attendees") or [] if not a.get("self")) if s})
            title = clean_title(ev.get("summary") or "(no title)")
            fname = f"{start:%Y%m%d} - {title}.md"
            note = find_note(ev["id"], start.strftime("%Y%m%d"))
            if note is None:
                note = config.MEETINGS_DIR / fname
                if note.exists():                      # same title, another event: never overwrite
                    stats["skipped"] += 1
                    continue
                write_note(note, build_note(ev, start, stems, title), log); stats["created"] += 1
                log(f"+ meeting note {rel(note)}")
            con.execute("INSERT OR REPLACE INTO meetings VALUES(?,?,?,?,?)",
                        (ev["id"], start.isoformat(), title, rel(note), json.dumps(stems)))
            text = note.read_text(encoding="utf-8") if note.exists() else build_note(ev, start, stems, title)
            new = replace_block(text, "prep", prep_body(con, stems))
            if new is not None and write_note(note, new, log):
                stats["prepped"] += 1
    con.commit()
    store.heartbeat(con, "meetings", True, json.dumps(stats))
    log(json.dumps(stats))
    return stats
