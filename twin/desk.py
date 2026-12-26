"""Daily-note renderer + sync (F08, F12, F15, F17, F18, F20, F21, F25, F26, F35). The one surface (C-108, C-109).

Order per run: apply edits in yesterday's and today's gtd-desk block -> ingest Capture -> render today ->
person sections -> archive sweep -> nightly backup. Every write is atomic and marker-bounded (C-37).
"""
import datetime as dt, json, logging, re
from . import config, people, store
from .util import clean_title, iso, now, today, get_block, replace_block, write_note, rel, excluded, migrate_markers
LOG = logging.getLogger(__name__)

FIELD = re.compile(r"\[(\w+)::\s*((?:\[\[[^\]]*\]\]|[^\]])*)\]")
COMMENT = re.compile(r"<!--.*?-->")   # fields the owner does not need to read (aid, rev, who, project, area, from, ref, dups) live in one HTML comment; FIELD finds them there too
NORM = lambda t: re.sub(r"[^a-z0-9]+", " ", re.sub(r"\]\]|\[\[|⚠|^confirm:", "", (t or "").lower())).strip()

def open_match_key(text, direction, person=None):
    """Stable key for one open fact: NORM(text) + direction + person (empty if none)."""
    return (NORM(text), direction or "", (person or "").strip().lower())

def find_open_match(con, text, direction, person=None):
    """Earliest still-open row with the same open_match_key, or None. Never mints an aid."""
    key = open_match_key(text, direction, person)
    hits = [a for a in store.open_actions(con, ("active", "inactive", "suspended", "provisional"))
            if open_match_key(a["text"], a["direction"], a["person"]) == key]
    if not hits:
        return None
    return min(hits, key=lambda a: (a.get("created") or "", a["aid"]))


def tidy(t):
    """Display text: single spaces, and no unmatched ']]' (a capture line with '[delegate:: [[Name]]]' used to leave one behind; a legacy row may also carry one mid-line)."""
    t = " ".join((t or "").split())
    out, i, depth = [], 0, 0
    while i < len(t):
        if t.startswith("[[", i):
            depth += 1; out.append("[["); i += 2
        elif t.startswith("]]", i):
            if depth:
                depth -= 1; out.append("]]")
            i += 2
        else:
            out.append(t[i]); i += 1
    return " ".join("".join(out).split())

GMAIL_MARK = re.compile(r"(?i)\bGmail\s+[0-9a-f]{12,16}\b|#all/[0-9a-f]{12,16}|\b[0-9a-f]{16}\b")

def display(t):
    """What the owner sees on a rendered action line. Stored text is unchanged. Strips stray Gmail thread ids and unmatched ]]."""
    t = tidy(t)
    t = GMAIL_MARK.sub("", t)
    t = re.sub(r"\(\s*\)", "", t)
    t = re.sub(r",\s*\)", ")", t)
    t = re.sub(r"\(\s*,", "(", t)
    t = re.sub(r" +([,.;:])", r"\1", t)
    t = " ".join(t.split()).strip(" ,;")
    if t.endswith(")") and t.count("(") < t.count(")"):
        t = t[:-1].rstrip()
    if t.startswith("(") and t.count("(") > t.count(")"):
        t = t[1:].lstrip()
    return t.strip(" ,;")

def hidden(*fields):
    """One HTML comment with the machine fields: invisible in Reading view, still in the file for sync."""
    return "<!-- " + " ".join(f"[{k}:: {v}]" for k, v in fields if v not in (None, "")) + " -->"

def dedupe(rows):
    """One row per distinct text in a list; the others' aids ride in the kept row's hidden [dups::] field and close with it."""
    out, seen = [], {}
    for a in rows:
        k = (NORM(a["text"]), a["direction"])
        if k in seen:
            seen[k].setdefault("_dups", []).append(a["aid"]); continue
        a = dict(a); seen[k] = a; out.append(a)
    return out
LINE = re.compile(r"^- \[( |x|X|-)\] (.*)$")
def iso_week(d):
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"

def daily_path(d):
    return config.DAILY_DIR / f"{d:%Y-%m-%d}.md"

# Moment / Templater date tokens, longest first. [literal] is copied through (moment escaping).
_MOMENT = (
    "GGGG", "GG", "gggg", "gg",
    "YYYY", "YY",
    "MMMM", "MMM", "MM", "Mo", "M",
    "DDDD", "DDD", "DD", "Do", "D",
    "dddd", "ddd", "dd", "d",
    "WW", "Wo", "W",
    "ww", "wo", "w",
    "HH", "H", "hh", "h",
    "mm", "m",
    "ss", "s",
    "A", "a", "E", "Q",
)

def _ordinal(n):
    n = int(n)
    if 10 <= n % 100 <= 20:
        suf = "th"
    else:
        suf = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suf}"

def _moment_token(d, tok):
    iso = d.isocalendar()
    if tok in ("YYYY",): return f"{d.year:04d}"
    if tok == "YY": return f"{d.year % 100:02d}"
    if tok == "MMMM": return d.strftime("%B")
    if tok == "MMM": return d.strftime("%b")
    if tok == "MM": return f"{d.month:02d}"
    if tok == "Mo": return _ordinal(d.month)
    if tok == "M": return str(d.month)
    if tok == "DDDD": return f"{int(d.strftime('%j')):03d}"
    if tok == "DDD": return str(int(d.strftime("%j")))
    if tok == "DD": return f"{d.day:02d}"
    if tok == "Do": return _ordinal(d.day)
    if tok == "D": return str(d.day)
    if tok == "dddd": return d.strftime("%A")
    if tok == "ddd": return d.strftime("%a")
    if tok == "dd": return d.strftime("%a")[:2]
    if tok == "d": return d.strftime("%w")  # 0-6, Sunday is 0 (moment)
    if tok in ("GGGG", "gggg"): return f"{iso[0]:04d}"
    if tok in ("GG", "gg"): return f"{iso[0] % 100:02d}"
    if tok in ("WW", "ww"): return f"{iso[1]:02d}"
    if tok in ("W", "w"): return str(iso[1])
    if tok in ("Wo", "wo"): return _ordinal(iso[1])
    if tok == "E": return str(iso[2])  # ISO weekday 1-7
    if tok == "Q": return str((d.month - 1) // 3 + 1)
    if tok == "HH": return d.strftime("%H") if hasattr(d, "hour") else "00"
    if tok == "H": return str(getattr(d, "hour", 0))
    if tok == "hh": return f"{((getattr(d, 'hour', 0) % 12) or 12):02d}"
    if tok == "h": return str((getattr(d, "hour", 0) % 12) or 12)
    if tok == "mm": return f"{getattr(d, 'minute', 0):02d}"
    if tok == "m": return str(getattr(d, "minute", 0))
    if tok == "ss": return f"{getattr(d, 'second', 0):02d}"
    if tok == "s": return str(getattr(d, "second", 0))
    if tok == "A": return "AM" if getattr(d, "hour", 0) < 12 else "PM"
    if tok == "a": return "am" if getattr(d, "hour", 0) < 12 else "pm"
    raise ValueError(f"unknown moment token {tok!r}")

def moment_format(d, fmt):
    """Render a moment/Templater format string for date (or datetime) d. Raises ValueError on an unknown token."""
    out, i, n = [], 0, len(fmt)
    while i < n:
        if fmt[i] == "[":
            j = fmt.find("]", i + 1)
            if j < 0:
                raise ValueError("unclosed [literal] in " + fmt)
            out.append(fmt[i + 1:j]); i = j + 1
            continue
        hit = next((tok for tok in _MOMENT if fmt.startswith(tok, i)), None)
        if hit:
            out.append(_moment_token(d, hit)); i += len(hit)
            continue
        if fmt[i].isalpha():
            raise ValueError(f"unknown moment token starting at {fmt[i:i + 8]!r}")
        out.append(fmt[i]); i += 1
    return "".join(out)

TP_DATE = re.compile(r'<%\s*tp\.date\.now\(\s*"([^"]+)"(?:\s*,\s*(-?\d+))?\s*\)\s*%>')

def new_daily(d, log=None):
    """Fill 4.reference/templates/Daily.md for day d. An unknown Templater token is left visible and a warning is logged; the note is still created."""
    t = (config.TEMPLATES / "Daily.md").read_text(encoding="utf-8")
    def sub(m):
        raw, fmt, off = m.group(0), m.group(1), int(m.group(2) or 0)
        x = d + dt.timedelta(days=off)
        try:
            return moment_format(x, fmt)
        except ValueError as e:
            msg = f"new_daily: leaving unrendered token {raw} ({e})"
            LOG.warning(msg)
            if log:
                log(msg)
            return raw
    return TP_DATE.sub(sub, t)

def ensure_markers(text):
    if "<!-- gtd-desk:start -->" in text:
        if "\n## Capture" not in text:            # old Day-template notes: add the Capture list once (F08)
            text = text.replace("<!-- gtd-desk:end -->", "<!-- gtd-desk:end -->\n\n## Capture\n", 1)
        return text
    block = "<!-- gtd-desk:start -->\n<!-- gtd-desk:end -->\n"
    if "\n## Capture" in text:
        return text.replace("\n## Capture", "\n" + block + "\n## Capture", 1)
    return text.rstrip("\n") + "\n\n" + block + "\n## Capture\n"

# ---------- read edits back (tick-back and dispatch) ----------

def parse_block(block):
    section, out = None, []
    for line in (block or "").split("\n"):
        if line.startswith("### "):
            section = line[4:].split(" (")[0].strip().lower()
            continue
        m = LINE.match(line)
        if not m:
            continue
        fields = {k: v.strip() for k, v in FIELD.findall(m.group(2))}
        if "cid" in fields:                       # conflict notice: [x] or [-] acknowledges it
            out.append({"section": section, "box": m.group(1), "cid": fields["cid"]})
            continue
        if "aid" not in fields:
            continue
        text = FIELD.sub("", COMMENT.sub("", m.group(2)))
        text = re.sub(r"^Confirm:\s*", "", text).strip()
        out.append({"section": section, "box": m.group(1), "text": " ".join(text.split()), **fields})
    return out

def link_stem(v):
    m = re.search(r"\[\[([^\]|]+)", v or "")
    return m.group(1).strip() if m else None

def write_back(con, a, box, conflicts, log):
    """Tick in the daily note -> the source line the owner wrote, only if it is unchanged (PRD item 6)."""
    if not a.get("note_path") or not a.get("line_text"):
        return
    p = config.VAULT / a["note_path"]
    if not p.exists():
        return
    lines = p.read_text(encoding="utf-8").split("\n")
    for i, l in enumerate(lines):
        if l.rstrip().endswith(f"^{a['aid']}"):
            if l != a["line_text"]:
                conflicts.append(f"Source line changed, not ticked: [[{p.stem}]] {a['text'][:60]}")
                return
            mark = "x" if box in "xX" else "-"
            nl = re.sub(r"- \[ \]", f"- [{mark}]", l, count=1).replace(f" ^{a['aid']}", f" [completion:: {today()}] ^{a['aid']}")
            lines[i] = nl
            write_note(p, "\n".join(lines), log)
            store.transition(con, a["aid"], kind="written-back", line_text=nl)
            return

def apply_edits(con, block, conflicts, log):
    n = 0
    for e in parse_block(block):
        if "cid" in e:
            if e["box"] in "xX-" and e["cid"].isdigit():
                store.ack_conflict(con, int(e["cid"]))
            continue
        a = store.get(con, e["aid"])
        if not a or a["status"] in ("archived", "superseded", "purged"):
            continue
        rev = e.get("rev")
        ch, kind = {}, "edited"
        clarify = (e["section"] or "").startswith(("clarify", "to confirm"))   # daily, All open, person/area/weekly
        if e["box"] in "xX":
            if clarify and a["status"] == "provisional":
                ch, kind = {"status": "active", "review": None}, "confirmed"
            else:
                ch, kind = {"status": "archived", "resolution": "done"}, "done"
        elif e["box"] == "-":
            ch, kind = ({"status": "purged", "resolution": "rejected"}, "rejected") if clarify and a["status"] == "provisional" \
                else ({"status": "archived", "resolution": "cancelled"}, "cancelled")
        if "merge" in e and re.match(r"^a[0-9a-f]{9}$", e["merge"]):
            ch, kind = {"status": "superseded", "resolution": f"merged:{e['merge']}"}, "merged"
        if "defer" in e and re.match(r"^\d{4}-\d{2}-\d{2}$", e["defer"]):
            ch["due"] = e["defer"]; kind = "deferred" if kind == "edited" else kind
        if "delegate" in e and link_stem(e["delegate"]):
            ch.update(direction="owed", person=people.by_name(link_stem(e["delegate"])) or link_stem(e["delegate"])); kind = "delegated"
        if "file" in e:
            v = e["file"]
            if v.startswith("aor/"):
                ch["aor"] = v[4:]
            elif link_stem(v):
                ch["project"] = link_stem(v)
        forms = (a["text"], short(a["text"]), tidy(a["text"]), short(tidy(a["text"])), display(a["text"]), short(display(a["text"])))
        if e["text"] and e["text"] not in forms and "status" not in ch:
            ch["text"] = e["text"]; kind = "corrected"
        if not ch:
            continue
        r = store.transition(con, a["aid"], rev, kind=kind, **ch)
        if r == "conflict":
            already = (clarify and e["box"] in "xX" and a["status"] == "active") or all(a[k] == v for k, v in ch.items() if k in a.keys())
            if already:          # this line was applied on an earlier run whose render was skipped; not a conflict
                continue
            conflicts.append(f"Changed elsewhere since render, re-check: {a['text'][:70]} (ref {a['aid']})")
        elif r == "ok":
            n += 1
            for dup in (e.get("dups") or "").split():          # hidden copies of the same text close, confirm or reject with the shown one
                dch = {k: v for k, v in ch.items() if k in ("status", "resolution", "review")}
                da = store.get(con, dup) if re.match(r"^a[0-9a-f]{9}$", dup) else None
                if dch.get("status") and da and da["status"] not in ("archived", "superseded", "purged"):
                    store.transition(con, dup, kind=kind, **dch)
            if ch.get("status") == "archived":
                write_back(con, store.get(con, a["aid"]), e["box"], conflicts, log)
    return n

def ingest_capture(con, text):
    """Lines typed under ## Capture become actions; the line moves into the rendered section (F08)."""
    lines = text.split("\n")
    try:
        i = next(k for k, l in enumerate(lines) if l.strip() == "## Capture")
    except StopIteration:
        return text, 0
    j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("## ") or lines[k].startswith("<!-- ")), len(lines))
    keep, n = [], 0
    for l in lines[i + 1: j]:
        m = LINE.match(l.strip())
        body = m.group(2).strip() if m else ""
        if m and m.group(1) == " " and body and not body.startswith("? "):
            due = (re.search(r"\[due::\s*(\d{4}-\d{2}-\d{2})", body) or [None, None])[1]
            pm = re.search(r"#person/([\w\-]+)|\[\[([^\]|]+)", body)
            person = people.by_name((pm.group(1) or pm.group(2))) if pm else None
            owed = "#status/delegated" in body
            clean = tidy(re.sub(r"#[\w/&\-]+", " ", FIELD.sub(" ", body)))
            if clean:
                store.add_action(con, clean, "owed" if owed else ("owe" if person else "mine"), "capture",
                                 person=person, due=due, source_ref=f"capture:{today()}:{clean[:40]}")
                n += 1
                continue
        if l.strip() not in ("- [ ]", "- [ ] ", "-", ""):
            keep.append(l)
    if j == len(lines):
        keep.append("")                                   # file still ends with a newline; no empty checkbox stub
    return "\n".join(lines[: i + 1] + keep + lines[j:]), n

# ---------- render ----------

_chase_left = [0]

CLARIFY_TEXT = 90

def short(t, n=CLARIFY_TEXT):
    """Display text for a capped list. A line left as shown is never read back as a correction."""
    t = " ".join((t or "").split())
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"

def area_link(a):
    return f"[[{config.AREAS[a['aor']][0].rsplit('/', 1)[-1][:-3]}|{a['aor']}]]"

def fmt(a, chase=False, text=None, source=None):
    """One task line (owner decision 27 Nov 2026: each distinct fact on its own bullet): the task and its due date on the checkbox line, the machine
    fields in one HTML comment at its end, and who / project / area / source / copies as nested bullets under it."""
    s = f"- [ ] {display(text if text is not None else a['text'])}"
    if a["due"]:
        s += f" [due:: {a['due']}]"
    dups = a.get("_dups") or []
    area = area_link(a) if a.get("aor") in config.AREAS else None
    s += " " + hidden(("who", f"[[{a['person']}]]" if a["person"] else None), ("project", f"[[{a['project']}]]" if a.get("project") else None), ("area", area),
                      ("from", source), ("sources", a.get("_sources", 1) if a.get("_sources", 1) > 1 else None), ("dups", " ".join(dups)), ("aid", a["aid"]), ("rev", a["rev"]))
    nested = [f"with [[{a['person']}]]" if a["person"] else None, f"project: [[{a['project']}]]" if a.get("project") else None, f"area: {area}" if area else None,
              f"source: {source}" if source else None, f"{a['_sources']} emails merged into this one" if a.get("_sources", 1) > 1 else None,
              f"{len(dups)} more cop{'y' if len(dups) == 1 else 'ies'} of this task, hidden; they close with it" if dups else None]
    s += "".join(f"\n  - {n}" for n in nested if n)
    if chase and a["person"] and a["due"] and a["due"] < str(today()) and _chase_left[0] > 0:
        _chase_left[0] -= 1
        first = a["person"].split()[0]
        s += f"\n  - Draft chase (copy and send yourself): \"Hi {first}, checking on: {display(a['text'])}. Could you update me by {today() + dt.timedelta(days=2):%d %b}?\""
    return s

def in_horizon(a):
    if not a["due"]:
        return True
    t = today()
    return (t - dt.timedelta(days=config.HORIZON_OVERDUE_DAYS)).isoformat() <= a["due"] <= (t + dt.timedelta(days=1)).isoformat()

def ordered(rows):
    return sorted(rows, key=lambda a: (a["due"] is None, a["due"] or "", a["created"]))

def section(title, rows, cap, chase=False):
    more = len(rows) - cap
    head = f"### {title}" + (f" ({len(rows)}, showing {cap}, all in [[All open]])" if more > 0 else "")
    body = [fmt(a, chase) for a in rows[:cap]] or ["- nothing open"]
    return [head] + body

def conflict_line(c):
    ref = re.search(r"\s*\(ref (a[0-9a-f]{9})\)", c["msg"])      # the raw id moves into the hidden fields
    return f"- [ ] Conflict: {c['msg'].replace(ref.group(0), '') if ref else c['msg']} " + hidden(("cid", c["cid"]), ("ref", ref.group(1) if ref else None))

def render(con, conflicts=None):
    """Conflicts come from the store (persisted until acknowledged), never only from this run."""
    d = today()
    conflicts = [conflict_line(c) for c in store.open_conflicts(con)]
    _chase_left[0] = config.CAPS["chase"]
    act = store.open_actions(con)
    nxt = dedupe(ordered([a for a in act if a["direction"] == "mine" and in_horizon(a)]))
    owe = dedupe(ordered([a for a in act if a["direction"] == "owe" and in_horizon(a)]))
    owed = dedupe(ordered([a for a in act if a["direction"] == "owed"]))
    prov = dedupe(sorted(with_sources(con, store.open_actions(con, ("provisional",))), key=lambda a: (a["due"] is None, a["due"] or "", a["created"])))
    out = ["%% Rendered by gtd-twin " + now().strftime("%H:%M") + ". Act here: [x] done, [-] cancel, [defer:: YYYY-MM-DD], "
           "[delegate:: [[Name]]], [file:: aor/x or [[Project]]]. In Clarify: [x] confirm, [-] reject. New tasks go in Capture. %%"]
    if d.weekday() in (6, 0):
        out.append(f"**Weekly review and plan:** [[{iso_week(d)}]]")
    out += section("Next actions", nxt, config.CAPS["next"])
    out += section("I owe", owe, config.CAPS["owe"])
    out += section("Owed to me", owed, config.CAPS["owed"], chase=True)
    meets = con.execute("SELECT * FROM meetings WHERE substr(start,1,10)=? ORDER BY start", (str(d),)).fetchall()
    mc = config.CAPS["meetings"]
    out.append("### Today's meetings" + (f" ({len(meets)}, showing {mc}, all in [[All open]])" if len(meets) > mc else ""))
    out += [f"- {m['start'][11:16]} [[{m['note_path'][:-3]}|{clean_title(m['title'])}]]" for m in meets[:mc]] or ["- none"]
    stale_cut = (now() - dt.timedelta(days=config.STALE_DAYS)).isoformat(timespec="seconds")
    stale = [a for a in act if a["last_touched"] < stale_cut]
    extras = list(conflicts) + [f"- Stale {config.STALE_DAYS}+ days, close or keep? {display(a['text'])[:70]} (act on it in [[All open]]) " + hidden(("ref", a["aid"])) for a in stale]
    cap = config.CAPS["clarify"]
    room = max(0, cap - len(extras[:cap]))
    total = len(prov) + len(extras)
    shown_n = min(cap, len(extras)) + min(room, len(prov))
    out.append("### Clarify" + (f" ({shown_n} of {total}, rest in [[All open]])" if total > shown_n else ""))
    out += extras[:cap]
    def cl(a):
        src = "email" if a["source"].startswith("gmail") else a["source"]
        return fmt(a, text=short(display(a["text"])), source=src).replace("- [ ] ", "- [ ] Confirm: ", 1)
    shown = prov[:room]
    late = [a for a in shown if a["due"] and a["due"] < str(d)]
    rest = [a for a in shown if a not in late]
    if late:
        out.append(f"**Overdue ({len(late)})**")
        out += [cl(a) for a in late]
    if rest:
        if late:
            out.append("**Upcoming**")
        out += [cl(a) for a in rest]
    if not prov and not conflicts:
        out.append("- nothing to clarify")
    aors = {}
    for a in act:
        aors[a["aor"] or "none"] = aors.get(a["aor"] or "none", 0) + 1
    out.append("### Areas")
    out += [f"- {'unfiled' if k == 'none' else k}: {v} open" for k, v in sorted(aors.items())] or ["- none"]
    out.append("- everything: [[All open]]")
    lines = "\n".join(out).split("\n")
    if len(lines) > config.BLOCK_MAX_LINES:           # hard budget: never exceed, point at All open
        lines = lines[: config.BLOCK_MAX_LINES - 1] + ["- block trimmed to its line budget; everything is in [[All open]]"]
    return "\n".join(lines)

def render_all_open(con):
    """Uncapped list of every open and provisional action, editable like the daily block (PRD item 6)."""
    act = ordered(store.open_actions(con, ("active", "inactive", "suspended")))
    prov = ordered(with_sources(con, store.open_actions(con, ("provisional",))))
    out = [f"%% Rendered by gtd-twin {now():%Y-%m-%d %H:%M}. Every open action, uncapped. Edits here apply like in the daily note. %%"]
    for title, rows in (("Next actions", dedupe([a for a in act if a["direction"] == "mine"])),
                        ("I owe", dedupe([a for a in act if a["direction"] == "owe"])),
                        ("Owed to me", dedupe([a for a in act if a["direction"] == "owed"]))):
        out += [f"### {title} ({len(rows)})"] + ([fmt(a) for a in rows] or ["- nothing open"])
    meets = con.execute("SELECT * FROM meetings WHERE substr(start,1,10) IN (?,?) ORDER BY start",
                        (str(today()), str(today() + dt.timedelta(days=1)))).fetchall()
    out += [f"### Meetings today and tomorrow ({len(meets)})"] + ([f"- {m['start'][:10]} {m['start'][11:16]} [[{m['note_path'][:-3]}|{m['title']}]]" for m in meets] or ["- none"])
    cf = store.open_conflicts(con)
    out += [f"### Conflicts ({len(cf)}, tick [x] to acknowledge)"] + ([conflict_line(c) for c in cf] or ["- none"])
    prov = dedupe(prov)
    out += [f"### Clarify ({len(prov)})"] + ([fmt(a).replace("- [ ] ", "- [ ] Confirm: ", 1) for a in prov] or ["- nothing to clarify"])
    return "\n".join(out)

def with_sources(con, rows):
    m = dict(con.execute("SELECT substr(resolution,8), COUNT(*) FROM actions WHERE resolution LIKE 'merged:%' GROUP BY 1").fetchall())
    for a in rows:
        a["_sources"] = 1 + m.get(a["aid"], 0)
    return rows

def confirm_line(a):
    return fmt(a).replace("- [ ] ", "- [ ] Confirm: ", 1)

def person_sections(con, log):
    from .surfaces import guarded_read
    act = store.open_actions(con) + with_sources(con, store.open_actions(con, ("provisional",)))
    by = {}
    for a in act:
        if a["person"]:
            by.setdefault(a["person"], []).append(a)
    n = 0
    for p in sorted(config.PEOPLE_DIR.rglob("*.md")):
        if excluded(rel(p)):
            continue
        raw, exp = guarded_read(p)
        text = migrate_markers(raw)
        rows = by.get(p.stem, [])
        if "<!-- gtd-people:start -->" not in text:
            if not rows:
                continue
            m = re.search(r"^# .*$", text, re.M)
            ins = "\n\n<!-- gtd-people:start -->\n<!-- gtd-people:end -->"
            text = text[: m.end()] + ins + text[m.end():] if m else text.rstrip("\n") + ins + "\n"
        tbc = [a for a in rows if a["status"] == "provisional"]
        rows = [a for a in rows if a["status"] != "provisional"]
        owe = dedupe([a for a in rows if a["direction"] in ("owe", "mine")])
        owed = dedupe([a for a in rows if a["direction"] == "owed"])
        from .surfaces import _back
        body = [_back(today())] if rows or tbc else []
        if owe:
            body += [f"### I owe ({len(owe)})"] + [fmt(a) for a in ordered(owe)]
        if owed:
            body += [f"### Owes me ({len(owed)})"] + [fmt(a) for a in ordered(owed)]
        if tbc:
            body += [f"### To confirm ({len(tbc)}) — [x] confirm, [-] reject"] + [confirm_line(a) for a in ordered(tbc)]
        new = replace_block(text, "gtd-people", "\n".join(body) or "%% Nothing open. Closed items live in the database. %%")
        if new and write_note(p, new, log, expect=exp):
            n += 1
    return n

def _committed(note_path, line):
    """True only if vault git HEAD already holds the closed line, so git can restore it after removal."""
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(config.VAULT), "show", f"HEAD:{note_path}"], capture_output=True, text=True, timeout=20)
        return r.returncode == 0 and line in r.stdout.split("\n")
    except Exception:
        return False

def sweep(con, log):
    """Remove closed lines the owner wrote, 24h after closing, if unchanged since the store read them (F35, M13)."""
    cut = (now() - dt.timedelta(hours=config.SWEEP_AFTER_HOURS)).isoformat(timespec="seconds")
    n = 0
    rows = con.execute("SELECT * FROM actions WHERE status IN ('archived','superseded') AND note_path IS NOT NULL "
                       "AND swept=0 AND closed_at<=?", (cut,)).fetchall()
    for a in rows:
        p = config.VAULT / a["note_path"]
        if not p.exists():
            store.transition(con, a["aid"], kind="swept", swept=1); continue
        lines = p.read_text(encoding="utf-8").split("\n")
        idx = [i for i, l in enumerate(lines) if l.rstrip().endswith(f"^{a['aid']}")]
        committed = _committed(a["note_path"], a["line_text"])
        if idx and committed and lines[idx[0]] == a["line_text"] and re.match(r"^\s*- \[[xX-]\]", lines[idx[0]]):
            del lines[idx[0]]
            write_note(p, "\n".join(lines), log); n += 1
            store.transition(con, a["aid"], kind="swept", swept=1)
        elif not idx:
            store.transition(con, a["aid"], kind="swept", swept=1)
    return n

def run(log=print):
    from . import scanner
    con = store.connect()
    d = today(); path = daily_path(d)
    conflicts, stats = [], {}
    from .util import SKIPPED
    SKIPPED.clear()
    y = daily_path(d - dt.timedelta(days=1))
    if y.exists():                                           # day rollover: apply late edits first
        yt = y.read_text(encoding="utf-8")
        stats["yesterday_edits"] = apply_edits(con, get_block(yt, "gtd-desk"), conflicts, log)
        con.commit()                                         # ticks durable before the block is retired (crash-safe)
        if get_block(yt, "gtd-desk") and get_block(yt, "gtd-desk").strip():
            write_note(y, replace_block(yt, "gtd-desk", f"%% Moved to [[{d:%Y-%m-%d}]]. History lives in the store. %%"), log)
    original = path.read_text(encoding="utf-8") if path.exists() else None
    text = original if original is not None else new_daily(d, log=log)
    text = ensure_markers(text)
    stats["edits"] = apply_edits(con, get_block(text, "gtd-desk"), conflicts, log)
    ao = config.ALL_OPEN.read_text(encoding="utf-8") if config.ALL_OPEN.exists() else \
        "---\ntype: index\ntags:\n  - index\n---\n# All open\n\n<!-- gtd-all:start -->\n<!-- gtd-all:end -->\n"
    stats["all_open_edits"] = apply_edits(con, get_block(ao, "gtd-all"), conflicts, log)
    from . import surfaces
    stats["surface_edits"] = surfaces.sync(con, conflicts, log)     # person, area and weekly blocks tick back too
    stats["conflicts_new"] = store.add_conflicts(con, conflicts, lambda m: (re.search(r"\(ref (a[0-9a-f]{9})\)", m) or [None, None])[1])
    text, stats["captured"] = ingest_capture(con, text)
    con.commit()
    from . import hygiene
    stats["hygiene"] = hygiene.run(con)                       # noise, duplicates, unconfirmed > 7 days (standing rule)
    stats["scanner"] = scanner.run(con, log, skip_paths={rel(path)})
    text = replace_block(text, "gtd-desk", render(con, conflicts))
    if path.exists() and path.read_text(encoding="utf-8") != original:
        con.commit(); log("daily note changed during sync; edits kept, render retried next run")
        store.heartbeat(con, "desk", True, "retry: file changed during sync"); return stats
    if config.JOURNAL_WRITES:
        write_note(path, text, log)
    else:                                                    # EA owns the rest of the daily note (owner decision 2026-10-27)
        from .util import write_handoff, apply_journal_blocks
        desk_body = get_block(text, "gtd-desk")
        stats["handoff_daily"] = str(write_handoff(f"daily-{d:%Y-%m-%d}.md", [("gtd-desk", desk_body)], f"{d:%Y-%m-%d}", log))
        stats["desk_applied"] = apply_journal_blocks(path, [("gtd-desk", desk_body)], log, expect=original)
    write_note(config.ALL_OPEN, replace_block(ao, "gtd-all", render_all_open(con)), log,
               expect=ao if config.ALL_OPEN.exists() else None)
    stats["person_notes"] = person_sections(con, log)
    stats["area_notes"] = surfaces.render_areas(con, log)
    stats["weekly"] = surfaces.render_weekly(con, log)
    stats["swept"] = sweep(con, log)
    con.commit()
    if store.watermark(con, "backup") != str(d) and not config.DRY:
        stats["backup"] = str(store.export_jsonl(con)); store.watermark(con, "backup", str(d)); con.commit()
    if SKIPPED:
        stats["retry_notes"] = list(SKIPPED)    # edited mid-sync: left untouched, ticks applied next run
    store.heartbeat(con, "desk", True, json.dumps(stats, default=str))
    log(json.dumps(stats, default=str))
    return stats
