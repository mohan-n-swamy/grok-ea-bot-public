"""The actions store (PRD item 1, C-47, C-66, C-111). SQLite outside the vault, append-only events.

Deep module: callers use add_action / transition / open_actions / history; the schema stays inside.
"""
import gzip, json, os, shutil, sqlite3, tempfile
from pathlib import Path
from . import config
from .util import iso, make_aid, now

STATUSES = ("provisional", "active", "inactive", "suspended", "archived", "superseded", "purged")
DIRECTIONS = ("mine", "owe", "owed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions(
  aid TEXT PRIMARY KEY, text TEXT NOT NULL, direction TEXT NOT NULL CHECK(direction IN ('mine','owe','owed')),
  person TEXT, aor TEXT, project TEXT, due TEXT, status TEXT NOT NULL, resolution TEXT,
  confidence REAL DEFAULT 1.0, source TEXT NOT NULL, source_ref TEXT, note_path TEXT, line_text TEXT,
  meeting TEXT, created TEXT NOT NULL, last_touched TEXT NOT NULL, closed_at TEXT, rev INTEGER NOT NULL DEFAULT 1,
  review TEXT, swept INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, aid TEXT, ts TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT);
CREATE TABLE IF NOT EXISTS source_items(source TEXT, native_id TEXT, ts TEXT, sender TEXT, subject TEXT,
  verdict TEXT, reason TEXT, PRIMARY KEY(source, native_id));
CREATE TABLE IF NOT EXISTS watermarks(source TEXT PRIMARY KEY, value TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS heartbeats(job TEXT PRIMARY KEY, ts TEXT, ok INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS inventory(fp TEXT PRIMARY KEY, path TEXT, taken TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS meetings(event_id TEXT PRIMARY KEY, start TEXT, title TEXT, note_path TEXT, attendees TEXT);
CREATE TABLE IF NOT EXISTS history_import(id INTEGER PRIMARY KEY, file TEXT, line INTEGER, status TEXT, text TEXT,
  completion TEXT, due TEXT, created TEXT, tags TEXT, children TEXT, exported_at TEXT, UNIQUE(file, line, text));
CREATE TABLE IF NOT EXISTS conflicts(cid INTEGER PRIMARY KEY, aid TEXT, msg TEXT NOT NULL, created TEXT NOT NULL, acked TEXT);
CREATE INDEX IF NOT EXISTS ix_actions_status ON actions(status);
CREATE INDEX IF NOT EXISTS ix_events_aid ON events(aid);
"""

def connect(path=None):
    path = Path(path or config.DB)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    if config.DRY and path == config.DB:
        # dry-run: work on a throw-away copy, never the real store
        tmp = Path(tempfile.mkdtemp()) / "dry.db"
        if path.exists():
            src = sqlite3.connect(path); dst = sqlite3.connect(tmp); src.backup(dst); src.close(); dst.close()
        path = tmp
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con

def event(con, aid, kind, **payload):
    con.execute("INSERT INTO events(aid, ts, kind, payload) VALUES(?,?,?,?)",
                (aid, iso(), kind, json.dumps(payload, ensure_ascii=False)))

def get(con, aid):
    r = con.execute("SELECT * FROM actions WHERE aid=?", (aid,)).fetchone()
    return dict(r) if r else None

def add_action(con, text, direction, source, *, person=None, aor=None, project=None, due=None,
               status="active", confidence=1.0, source_ref=None, note_path=None, line_text=None,
               meeting=None, aid=None, review=None):
    """Create an action once. Same aid again is a no-op (idempotent replay). Returns (aid, created)."""
    assert direction in DIRECTIONS and status in STATUSES
    text = " ".join(text.split())
    if not text:
        raise ValueError("blank action text")          # C-102
    aid = aid or make_aid(text, person, source_ref or source)
    if get(con, aid):
        return aid, False
    ts = iso()
    con.execute("""INSERT INTO actions(aid,text,direction,person,aor,project,due,status,confidence,source,source_ref,
                   note_path,line_text,meeting,created,last_touched,rev,review) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                (aid, text, direction, person, aor, project, due, status, confidence, source, source_ref,
                 note_path, line_text, meeting, ts, ts, review))
    event(con, aid, "captured", text=text, direction=direction, source=source, source_ref=source_ref,
          person=person, due=due, status=status, confidence=confidence, note_path=note_path, line_text=line_text)
    return aid, True

FIELDS = ("text", "direction", "person", "aor", "project", "due", "status", "resolution", "review", "line_text", "swept")

def transition(con, aid, expected_rev=None, kind="edited", **changes):
    """Apply a change if expected_rev matches (or is None). Bumps rev; logs the full before-row. Returns 'ok'|'conflict'|'noop'|'missing'."""
    a = get(con, aid)
    if not a:
        return "missing"
    if expected_rev is not None and int(expected_rev) != a["rev"]:
        return "conflict"
    changes = {k: v for k, v in changes.items() if k in FIELDS and a.get(k) != v}
    if not changes:
        return "noop"
    if changes.get("status") in ("archived", "superseded", "purged"):
        changes["closed_at"] = iso()
    sets = ", ".join(f"{k}=?" for k in changes) + ", rev=rev+1, last_touched=?"
    con.execute(f"UPDATE actions SET {sets} WHERE aid=?", (*changes.values(), iso(), aid))
    if changes.get("status") == "purged":   # purge keeps only id, source id and reason (PRD item 1)
        con.execute("UPDATE actions SET text='[purged]', line_text=NULL, person=NULL WHERE aid=?", (aid,))
        con.execute("UPDATE events SET payload=? WHERE aid=?", (json.dumps({"purged": True}), aid))
        event(con, aid, kind, after={"status": "purged", "resolution": changes.get("resolution")})
        return "ok"
    event(con, aid, kind, before={k: a[k] for k in changes if k in a}, after=changes)
    return "ok"

def open_actions(con, statuses=("active",)):
    q = f"SELECT * FROM actions WHERE status IN ({','.join('?'*len(statuses))}) ORDER BY COALESCE(due,'9999'), created"
    return [dict(r) for r in con.execute(q, statuses)]

def heartbeat(con, job, ok, detail=""):
    con.execute("INSERT OR REPLACE INTO heartbeats VALUES(?,?,?,?)", (job, iso(), 1 if ok else 0, detail[:500]))
    con.commit()

def watermark(con, source, value=None):
    if value is None:
        r = con.execute("SELECT value FROM watermarks WHERE source=?", (source,)).fetchone()
        return r["value"] if r else None
    con.execute("INSERT OR REPLACE INTO watermarks VALUES(?,?,?)", (source, value, iso()))

def import_history(con, jsonl_path):
    """Load the 2026-10-16 closed-line export as read-only history (C-111). Not actions: C-70 forbids importing live work."""
    n = dup = 0
    for line in open(jsonl_path, encoding="utf-8"):
        r = json.loads(line)
        try:
            con.execute("""INSERT INTO history_import(file,line,status,text,completion,due,created,tags,children,exported_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (r["file"], r["line"], r["status"], r["text"], r.get("completion"), r.get("due"),
                         r.get("created"), json.dumps(r.get("tags") or []), json.dumps(r.get("children") or []),
                         r.get("exported_at")))
            n += 1
        except sqlite3.IntegrityError:
            dup += 1
    con.commit()
    return n, dup

def export_jsonl(con, dest_dir=None, keep_days=config.BACKUP_DAYS):
    """Nightly backup: one gzip JSONL per day, owner-only, 14 days kept. Purged payloads are already gone."""
    dest = Path(dest_dir or config.BACKUP)
    dest.mkdir(parents=True, exist_ok=True); os.chmod(dest, 0o700)
    out = dest / f"actions-{now():%Y%m%d}.jsonl.gz"
    with gzip.open(out, "wt", encoding="utf-8") as f:
        for table in ("actions", "events", "source_items", "watermarks", "inventory", "meetings", "history_import", "conflicts"):
            for r in con.execute(f"SELECT * FROM {table}"):
                f.write(json.dumps({"table": table, **dict(r)}, ensure_ascii=False) + "\n")
    os.chmod(out, 0o600)
    cutoff = now().timestamp() - keep_days * 86400
    for old in dest.glob("actions-*.jsonl.gz"):
        if old.stat().st_mtime < cutoff:
            old.unlink()
    return out

def restore(jsonl_gz, db_path):
    """Rebuild a store from an export (week-1 restore test)."""
    con = connect(db_path)
    with gzip.open(jsonl_gz, "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line); t = r.pop("table")
            cols = ",".join(r); con.execute(f"INSERT OR REPLACE INTO {t}({cols}) VALUES({','.join('?'*len(r))})", tuple(r.values()))
    con.commit()
    return con


# ---------- conflicts: persisted until the owner acknowledges them (design-qa pass 4) ----------

def add_conflicts(con, msgs, aid_of=lambda m: None):
    """Store each new conflict once; an open conflict with the same message is not duplicated."""
    from .util import now as _now
    n = 0
    for m in msgs:
        if con.execute("SELECT 1 FROM conflicts WHERE msg=? AND acked IS NULL", (m,)).fetchone():
            continue
        con.execute("INSERT INTO conflicts(aid,msg,created) VALUES(?,?,?)", (aid_of(m), m, _now().isoformat(timespec="seconds")))
        n += 1
    return n

def open_conflicts(con):
    return con.execute("SELECT * FROM conflicts WHERE acked IS NULL ORDER BY cid").fetchall()

def ack_conflict(con, cid):
    from .util import now as _now
    t = _now().isoformat(timespec="seconds")
    r = con.execute("UPDATE conflicts SET acked=? WHERE cid=? AND acked IS NULL", (t, cid))
    if r.rowcount:
        con.execute("INSERT INTO events(aid,ts,kind,payload) VALUES(NULL,?,?,?)", (t, "conflict-acked", str(cid)))
    return r.rowcount
