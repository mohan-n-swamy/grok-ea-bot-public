"""Vault surfaces beyond the daily note (owner decision 2026-10-25): area (AOR) notes and the weekly note.

Same rules as the daily block: marker-bounded, atomic writes, every action line carries [aid::] [rev::] (in a hidden HTML comment since 27 Nov 2026) so a tick
or edit made here syncs back through desk.apply_edits. Links: each line links its person, project and area; each
block links back to today's daily note and [[All open]]. Provisional (Clarify) items appear only in the daily
note and All open, never here. Executive notes are fenced by util.write_note and are not listed in config.AREAS.
"""
import datetime as dt
from . import config, store
from .util import now, today, get_block, replace_block, write_note, excluded, rel, migrate_markers

def _desk():
    from . import desk
    return desk

def area_paths():
    return {k: config.VAULT / rel for k, (rel, _dr) in config.AREAS.items()}

def weekly_path(d=None):
    return config.WEEKLY_DIR / f"{_desk().iso_week(d or today())}.md"

def _back(d):
    return f"%% Rendered by gtd-twin {now():%Y-%m-%d %H:%M}. Today: [[{d:%Y-%m-%d}]], everything: [[All open]]. [x] done, [-] cancel; edits sync back. %%"

SEEN = {}   # path -> exact text read by sync(); renders write only if the note is still byte-identical

def prev_weekly_path(d=None):
    d = d or today()
    return weekly_path(d - dt.timedelta(days=7))

def surface_blocks():
    """(path, marker) for every surface whose ticks sync back. People notes are handled the same way.
    Last week's note is read too, so ticks made there after the week changes over are not lost."""
    out = [(p, "gtd-area") for p in area_paths().values()]
    out.append((prev_weekly_path(), "gtd-weekly-plan"))
    out.append((weekly_path(), "gtd-weekly-plan"))
    out += [(p, "gtd-people") for p in sorted(config.PEOPLE_DIR.rglob("*.md")) if not excluded(rel(p))]
    return out

def sync(con, conflicts, log):
    SEEN.clear()
    n = 0
    prev = prev_weekly_path()
    for p, marker in surface_blocks():
        if p.exists():
            raw = p.read_text(encoding="utf-8", errors="replace")
            SEEN[p] = raw
            b = get_block(migrate_markers(raw), marker)
            if b and "[aid::" in b:
                n += _desk().apply_edits(con, b, conflicts, log)
                con.commit()      # ticks durable before any retire write (crash-safe replay)
                if p == prev:     # week changeover: late ticks applied; retire last week's plan like yesterday's desk
                    t = replace_block(migrate_markers(raw), marker,
                                      f"%% Moved to [[{weekly_path().stem}]]. History lives in the store. %%")
                    if t and write_note(p, t, log, expect=raw):
                        SEEN[p] = p.read_text(encoding="utf-8", errors="replace")
    return n

def guarded_read(p):
    """Text to render from, plus the expect value for write_note. A note not seen by sync() is read now."""
    raw = p.read_text(encoding="utf-8", errors="replace")
    exp = SEEN.get(p, raw)
    return raw, exp

def _ensure(text, marker):
    if f"<!-- {marker}:start -->" in text:
        return text
    import re
    m = re.search(r"^# .*$", text, re.M)
    ins = f"\n\n<!-- {marker}:start -->\n<!-- {marker}:end -->"
    return text[: m.end()] + ins + text[m.end():] if m else text.rstrip("\n") + ins + "\n"

def render_areas(con, log):
    fmt, ordered, dedupe = _desk().fmt, _desk().ordered, _desk().dedupe
    act = store.open_actions(con)
    prov = _desk().with_sources(con, store.open_actions(con, ("provisional",)))
    n = 0
    for key, (rel, dr) in config.AREAS.items():
        p = config.VAULT / rel
        if not p.exists():
            continue
        filed = dedupe(ordered([a for a in act if a["aor"] == key]))
        body = [_back(today()), f"### Filed in this area ({len(filed)})"] + ([fmt(a) for a in filed] or ["- nothing filed yet; file from the daily note with [file:: aor/" + key + "]"])
        if dr:
            withdr = dedupe(ordered([a for a in act if a["person"] == dr and not a["aor"]]))
            body += [f"### Open with [[{dr}]], not yet filed ({len(withdr)})"] + ([fmt(a) for a in withdr] or ["- nothing open"])
        tbc = dedupe(ordered([a for a in prov if a["aor"] == key or (dr and a["person"] == dr and not a["aor"])]))
        body += [f"### To confirm ({len(tbc)}) — [x] confirm, [-] reject"] + ([_desk().confirm_line(a) for a in tbc] or ["- nothing to confirm"])
        raw, exp = guarded_read(p)
        text = _ensure(migrate_markers(raw), "gtd-area")
        if write_note(p, replace_block(text, "gtd-area", "\n".join(body)), log, expect=exp):
            n += 1
    return n

def render_weekly(con, log):
    """Weekly note for the current ISO week, only if it exists (created from the template by the owner's flow)."""
    d = today(); p = weekly_path(d)
    if not p.exists() and config.JOURNAL_WRITES:
        return 0
    desk = _desk(); fmt, ordered = desk.fmt, desk.ordered
    mon = d - dt.timedelta(days=d.weekday()); sun = mon + dt.timedelta(days=6)
    act = store.open_actions(con)
    done = con.execute("SELECT * FROM actions WHERE status='archived' AND resolution='done' AND closed_at>=? ORDER BY closed_at",
                       (mon.isoformat(),)).fetchall()
    display = desk.display
    rv = [_back(d), f"### Done this week ({len(done)})"] + ([f"- {display(a['text'])}\n  - done {a['closed_at'][:10]}" + (f"\n  - with [[{a['person']}]]" if a["person"] else "") for a in done] or ["- none yet"])
    owe = [a for a in act if a["direction"] == "owe"]; owed = [a for a in act if a["direction"] == "owed"]; mine = [a for a in act if a["direction"] == "mine"]
    rv += ["### Still open (all in [[All open]])", f"- I owe: {len(owe)}", f"- Owed to me: {len(owed)}", f"- Next actions: {len(mine)}"]
    areas = {}
    for a in act:
        areas[a["aor"] or "unfiled"] = areas.get(a["aor"] or "unfiled", 0) + 1
    links = {k: f"[[{config.AREAS[k][0].rsplit('/', 1)[-1][:-3]}|{k}]]" for k in config.AREAS}
    rv += ["### Per area"] + ([f"- {links.get(k, k)}: {v} open" for k, v in sorted(areas.items())] or ["- nothing open"])
    due = desk.dedupe(ordered([a for a in act if a["direction"] in ("owe", "mine") and a["due"] and a["due"] <= sun.isoformat()]))
    owed_wk = desk.dedupe(ordered([a for a in act if a["direction"] == "owed" and a["due"] and a["due"] <= sun.isoformat()]))
    cap = config.CAPS.get("weekly", 30)
    pc = [_back(d), f"### Due this week or overdue, mine ({len(due)})"] + ([fmt(a) for a in due[:cap]] or ["- nothing due"])
    if len(due) > cap:
        pc.append(f"- {len(due) - cap} more in [[All open]]")
    pc += [f"### Owed to me, due this week ({len(owed_wk)})"] + ([fmt(a) for a in owed_wk[:cap]] or ["- nothing due"])
    tbc = desk.dedupe(ordered([a for a in desk.with_sources(con, store.open_actions(con, ("provisional",))) if a["due"] and a["due"] <= sun.isoformat()]))
    pc += [f"### To confirm, due this week ({len(tbc)}) — [x] confirm, [-] reject"] + ([desk.confirm_line(a) for a in tbc[:cap]] or ["- nothing to confirm"])
    if len(tbc) > cap:
        pc.append(f"- {len(tbc) - cap} more in [[All open]]")
    if not config.JOURNAL_WRITES:        # EA owns the rest of the weekly note (owner decision 2026-10-27)
        from .util import write_handoff, apply_journal_blocks
        blocks = [("gtd-weekly-review", "\n".join(rv)), ("gtd-weekly-plan", "\n".join(pc))]
        write_handoff(f"weekly-{p.stem}.md", blocks, p.stem, log)
        if p.exists():
            raw, exp = guarded_read(p)
            apply_journal_blocks(p, blocks, log, expect=exp)
        return 1
    raw, exp = guarded_read(p)
    text = migrate_markers(raw)
    for m in ("gtd-weekly-review", "gtd-weekly-plan"):
        text = _ensure(text, m)
    text = replace_block(text, "gtd-weekly-review", "\n".join(rv))
    text = replace_block(text, "gtd-weekly-plan", "\n".join(pc))
    return 1 if write_note(p, text, log, expect=exp) else 0
