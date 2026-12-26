"""Note scanner (F06, F24). Captures human task lines first seen after go-live, by reference.

Go-live takes a fingerprint inventory of every existing task line: those are never captured (C-70).
A captured line gets a block id ^aid at once so its identity is stable. Ticks at the source close it.
"""
import difflib, hashlib, re
from . import config, people, store
from .util import iso, norm_text, rel, excluded, today, write_note

TASK = re.compile(r"^(\s*)- \[( |x|X|-)\] (.*\S)\s*$")
BLOCK = re.compile(r"\s\^(a[0-9a-f]{9})\s*$")
MARKER = re.compile(r"<!-- ([\w-]+):(auto:)?(start|end) -->|<!-- ([\w-]+):auto -->|<!-- end [\w-]+ -->")

def fp(relpath, text):
    return hashlib.sha1(f"{relpath}|{norm_text(text)}".encode()).hexdigest()[:20]

def files():
    for pre in config.SCAN_PREFIXES:
        for p in sorted((config.VAULT / pre).rglob("*.md")):
            r = rel(p)
            if excluded(r) or "/_archive/" in r:
                continue
            yield p, r

def task_lines(text):
    """Yield (index, indent, box, body) for task lines outside machine markers."""
    inside = 0
    for i, line in enumerate(text.split("\n")):
        m = MARKER.search(line)
        if m:
            if m.group(3) == "start" or m.group(4):
                inside += 1
            else:
                inside = max(0, inside - 1)
            continue
        if inside:
            continue
        t = TASK.match(line)
        if t and t.group(3).strip():
            yield i, t.group(1), t.group(2), t.group(3)

def is_task(body):
    return "#task" in body or "[due::" in body

def parse(body):
    person = None
    m = re.search(r"#person/([\w\-]+)", body)
    if m:
        person = people.by_name(m.group(1))
    if not person:
        m = re.search(r"\[(?:owner|delegate)::\s*\[\[([^\]|]+)", body)
        if m and m.group(1).strip().lower() != config.OWNER.lower():
            person = people.by_name(m.group(1))
    owed = "#status/delegated" in body or "#status/waiting" in body or bool(re.search(r"\[delegate::", body))
    due = (re.search(r"\[due::\s*(\d{4}-\d{2}-\d{2})", body) or [None, None])[1]
    aor = (re.search(r"#aor/([\w\-]+)", body) or [None, None])[1]
    clean = re.sub(r"\[[a-z_]+::[^\]]*\]|#[\w/&\-]+|\^a[0-9a-f]{9}", " ", body)
    return " ".join(clean.split()), ("owed" if owed else ("owe" if person else "mine")), person, due, aor

def take_inventory(con, log=print):
    n = 0
    for p, r in files():
        text = p.read_text(encoding="utf-8", errors="replace")
        for _, _, box, body in task_lines(text):
            if box == " ":
                con.execute("INSERT OR IGNORE INTO inventory VALUES(?,?,?,?)", (fp(r, body), r, iso(), norm_text(body))); n += 1
    store.watermark(con, "scanner", iso()); con.commit()
    log(f"inventory: {n} existing open task lines fingerprinted (never captured)")
    return n

def run(con=None, log=print, skip_paths=()):
    con = con or store.connect()
    if store.watermark(con, "scanner") is None:
        take_inventory(con, log)
    inv = {r["fp"] for r in con.execute("SELECT fp FROM inventory")}
    inv_text = {}
    for r0 in con.execute("SELECT path, text FROM inventory"):
        inv_text.setdefault(r0["path"], []).append(r0["text"] or "")
    golive = store.watermark(con, "scanner")[:10]

    def edited_legacy(r, body, due):
        # F24: an inventoried line the owner later edits stays uncaptured unless its due date is on or after go-live
        nt = norm_text(body)
        similar = any(t and (t in nt or nt in t or difflib.SequenceMatcher(None, nt, t).ratio() >= 0.7) for t in inv_text.get(r, []))
        return similar and not (due and due >= golive)
    stats = {"files": 0, "captured": 0, "closed_at_source": 0, "edited": 0}
    for p, r in files():
        if r in skip_paths:
            continue
        stats["files"] += 1
        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.split("\n"); changed = False
        for i, indent, box, body in list(task_lines(text)):
            b = BLOCK.search(body)
            if b:
                aid = b.group(1); a = store.get(con, aid)
                if not a:
                    continue
                if box in "xX-" and a["status"] in ("active", "provisional", "inactive", "suspended"):
                    store.transition(con, aid, kind="closed-at-source", status="archived",
                                     resolution="done" if box in "xX" else "cancelled", line_text=lines[i])
                    stats["closed_at_source"] += 1
                elif box == " " and a["status"] == "active":
                    t, d, person, due, aor = parse(body)
                    if t != a["text"] or due != a["due"]:
                        store.transition(con, aid, kind="edited-at-source", text=t, due=due, line_text=lines[i])
                        stats["edited"] += 1
                continue
            if box != " " or not is_task(body) or fp(r, body) in inv:
                continue
            t, d, person, due, aor = parse(body)
            if not t or edited_legacy(r, body, due):
                continue
            from .desk import find_open_match
            existing = find_open_match(con, t, d, person)
            if existing:
                aid = existing["aid"]
                if not BLOCK.search(lines[i]):
                    lines[i] = lines[i].rstrip() + f" ^{aid}"
                    changed = True
                stats["attached"] = stats.get("attached", 0) + 1
                continue
            aid, created = store.add_action(con, t, d, "note", person=person, due=due, aor=aor,
                                            source_ref=f"{r}:{fp(r, body)}", note_path=r)
            if created:
                lines[i] = lines[i].rstrip() + f" ^{aid}"
                store.transition(con, aid, kind="anchored", line_text=lines[i])
                stats["captured"] += 1; changed = True
        if changed:
            write_note(p, "\n".join(lines), log)
        con.commit()
    store.heartbeat(con, "scanner", True, str(stats))
    return stats
