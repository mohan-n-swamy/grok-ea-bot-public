"""gtd-twin CLI. Jobs call `gtd-twin <job>`; failures alert within the run (C-41, F27)."""
import argparse, json, os, subprocess, sys, traceback
from . import config

def _stamp(job, kind):
    return config.DATA / f"alert-{job}-{kind[:20].replace(' ', '_')}"

def alert(job, msg, every_s=6 * 3600, kind=None):
    """A failing run alerts the owner's EA: a new note in the EA bot-inbox (config.ALERT_DIR), plus a macOS banner on a Mac.
    At most once per every_s per job and kind while the failure lasts; the heartbeat records every run.
    Returns the note path when one was written, else None."""
    import time
    from .util import now
    kind = kind or msg.split(':')[0][:20]
    stamp = _stamp(job, kind)
    try:
        if stamp.exists() and time.time() - stamp.stat().st_mtime < every_s:
            return None
        config.DATA.mkdir(parents=True, exist_ok=True); stamp.touch()
    except OSError:
        pass
    note = None
    try:
        t = now()
        config.ALERT_DIR.mkdir(parents=True, exist_ok=True)
        note = config.ALERT_DIR / f"gtd-twin-alert-{job}-{t:%Y%m%dT%H%M%S}.md"
        note.write_text("---\ntype: alert\nsource: gtd-twin\n"
                        f"job: {job}\nkind: {kind}\nseverity: red\nts: {t.isoformat(timespec='seconds')}\n---\n"
                        f"# gtd-twin {job} failed ({t:%d %b %H:%M %Z})\n\n{msg}\n\n"
                        "Heartbeat: `heartbeats` table in ~/.local/share/gtd-twin/actions.db (ok=0), "
                        f"~/.local/state/ops-heartbeat/gtd-twin-{job}.json (fail). The unit exits 1 on every failing run.\n"
                        f"Repeats at most every {every_s // 3600} h while the failure lasts; a 'cleared' note follows recovery.\n")
        os.chmod(note, 0o600)
    except OSError as e:
        print(f"gtd-twin alert: bot-inbox write failed: {e}", file=sys.stderr); note = None
    print(f"gtd-twin ALERT {job}: {msg}", file=sys.stderr)
    if sys.platform == "darwin":
        try:
            subprocess.run(["osascript", "-e", f'display notification {json.dumps(msg[:180])} with title "gtd-twin {job} failed"'],
                           timeout=5, capture_output=True)
        except Exception:
            pass
    return note

def alert_clear(job, msg, kinds=("llm_down",)):
    """Healthy run after an outage alert: drop that alert's stamp and leave one 'cleared' note. Silent if it was not
    raised. Only outage kinds clear: a quarantine-only alert is not "cleared" by the next green run, it simply
    repeats at most every 6 h, so per-message quarantines cannot flap red/green notes into the EA inbox."""
    from .util import now
    stamps = [_stamp(job, k) for k in kinds if _stamp(job, k).exists()]
    if not stamps:
        return None
    for s in stamps:
        try:
            s.unlink()
        except OSError:
            pass
    try:
        t = now()
        config.ALERT_DIR.mkdir(parents=True, exist_ok=True)
        note = config.ALERT_DIR / f"gtd-twin-alert-{job}-{t:%Y%m%dT%H%M%S}-cleared.md"
        note.write_text(f"---\ntype: alert\nsource: gtd-twin\njob: {job}\nseverity: cleared\nts: {t.isoformat(timespec='seconds')}\n---\n"
                        f"# gtd-twin {job} healthy again ({t:%d %b %H:%M %Z})\n\n{msg}\n")
        os.chmod(note, 0o600)
        return note
    except OSError:
        return None

def main(argv=None):
    ap = argparse.ArgumentParser(prog="gtd-twin")
    ap.add_argument("job", choices=["email", "email-backlog", "meetings", "sync", "scan", "backup", "import-history", "history", "status", "restore-test"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--dry-run", action="store_true", help="read everything, write nothing (temp DB copy, diffs only)")
    a = ap.parse_args(argv)
    if a.dry_run:
        os.environ["GTD_TWIN_DRY"] = "1"; config.DRY = True
    from . import store
    try:
        if a.job == "email":
            from . import email_adapter; email_adapter.run()
        elif a.job == "email-backlog":
            from . import email_adapter
            st = email_adapter.backlog(int(a.arg or config.EMAIL_MAX_PER_RUN), log=lambda *x: None)
            print(json.dumps(st)); sys.exit(0 if not st.get("refused") and not st.get("still_quarantined") else 1)
        elif a.job == "meetings":
            from . import meetings; meetings.run()
        elif a.job == "sync":
            from . import desk; desk.run()
        elif a.job == "scan":
            from . import scanner; print(scanner.run())
        elif a.job == "backup":
            print(store.export_jsonl(store.connect()))
        elif a.job == "import-history":
            con = store.connect(); n, dup = store.import_history(con, a.arg)
            store.event(con, None, "history-imported", file=a.arg, rows=n, duplicates=dup); con.commit()
            print(json.dumps({"imported": n, "duplicates": dup, "total": con.execute("SELECT COUNT(*) FROM history_import").fetchone()[0]}))
        elif a.job == "history":
            con = store.connect(); q = f"%{a.arg or ''}%"
            for r in con.execute("SELECT ts, kind, aid, payload FROM events WHERE payload LIKE ? ORDER BY id DESC LIMIT 20", (q,)):
                print(r["ts"], r["kind"], r["aid"], r["payload"][:120])
            for r in con.execute("SELECT status, completion, file, text FROM history_import WHERE text LIKE ? ORDER BY completion DESC LIMIT 20", (q,)):
                print("import", r["status"], r["completion"] or "-", r["file"], r["text"][:100])
        elif a.job == "status":
            con = store.connect()
            print(json.dumps({"actions": {r[0]: r[1] for r in con.execute("SELECT status, COUNT(*) FROM actions GROUP BY status")},
                              "history_import": con.execute("SELECT COUNT(*) FROM history_import").fetchone()[0],
                              "heartbeats": [dict(r) for r in con.execute("SELECT * FROM heartbeats")],
                              "watermarks": [dict(r) for r in con.execute("SELECT * FROM watermarks")]}, indent=1))
        elif a.job == "restore-test":
            import tempfile
            con = store.connect(); out = store.export_jsonl(con, tempfile.mkdtemp())
            r = store.restore(out, os.path.join(tempfile.mkdtemp(), "restore.db"))
            import hashlib
            q = lambda c, t: hashlib.sha1(json.dumps([tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY 1,2")], default=str).encode()).hexdigest()[:12]
            res = {t: [q(con, t), q(r, t)] for t in ("actions", "events", "watermarks", "history_import", "conflicts")}
            print(json.dumps(res)); sys.exit(0 if all(x == y for x, y in res.values()) else 1)
    except Exception as e:
        traceback.print_exc()
        try:
            store.heartbeat(store.connect(), a.job, False, f"{type(e).__name__}: {e}")
        except Exception:
            pass
        alert(a.job, f"{type(e).__name__}: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()
