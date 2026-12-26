"""Tranche-1 tests: store, scanner (inventory + capture + source tick), desk (render, tick-back, capture, conflict, idempotent replay).
Run: python3 -m unittest discover -s tests -v (42 tests)   (uses a temp vault and temp DB; never touches the real vault)"""
import importlib, os, shutil, sys, tempfile, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent

class T(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        v = self.tmp / "vault"
        for d in ["2.journal/1.daily", "1.field/meetings", "1.field/people", "1.field/projects/p", "4.reference/templates", "9.restricted"]:
            (v / d).mkdir(parents=True)
        (v / "4.reference/templates/Daily.md").write_text(
            '---\ntype: daily\n---\n# <% tp.date.now("dddd D MMMM YYYY") %>\n\n## Top 3\n- [ ] \n\n<!-- gtd-desk:start -->\n<!-- gtd-desk:end -->\n\n## Capture\n- [ ] \n')
        (v / "1.field/people/Ravi Kumar.md").write_text('---\ntype: person\nemail: "ravi@x.in"\n---\n# Ravi Kumar\n\n## About\n- me\n')
        (v / "1.field/meetings/20261001 - Old.md").write_text("# Old\n- [ ] Existing old task #task\n")
        (v / "9.restricted/secret.md").write_text("- [ ] private #task\n")
        os.environ.update(KNOWLEDGE_VAULT=str(v), GTD_TWIN_DATA=str(self.tmp / "data"), GTD_TWIN_ALERT_DIR=str(self.tmp / "bot-inbox-ea"), GTD_TWIN_TZ="UTC")
        os.environ.pop("GTD_TWIN_DRY", None)
        os.environ.pop("GTD_OWNER_NAME", None)           # the computer running the tests may set it
        os.environ["GTD_TWIN_JOURNAL_WRITES"] = "1"      # legacy tests exercise direct writes; EA mode tested below
        sys.path.insert(0, str(ROOT))
        import twin.config, twin.people, twin.util, twin.store, twin.scanner, twin.desk, twin.surfaces, twin.hygiene
        for m in (twin.config, twin.util, twin.people, twin.store, twin.scanner, twin.desk, twin.surfaces, twin.hygiene):
            importlib.reload(m)
        twin.config.BACKUP = self.tmp / "backup"
        twin.people._cache = None
        self.v, self.store, self.scanner, self.desk = v, twin.store, twin.scanner, twin.desk

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_owner_and_time_zone_come_from_the_environment(self):
        import twin.config as c, twin.email_adapter as ea, twin.llm as llm, twin.util as u
        with mock.patch.dict(os.environ, GTD_OWNER_NAME="Sam (Lee)", GTD_TWIN_TZ="Asia/Tokyo"):
            importlib.reload(c); importlib.reload(u)
        self.assertEqual((f"{u.now():%Z}", u.iso()[-6:]), ("JST", "+09:00"))
        self.assertTrue(llm.junk_text("sam (lee) must approve the invoice"))
        self.assertFalse(llm.junk_text("Owner must approve the invoice"))
        with mock.patch.object(c, "OWNER", "Sam"):
            self.assertFalse(llm.junk_text("Sample the new invoice layout"))
        self.assertEqual(self.scanner.parse("Send it [owner:: [[Sam (Lee)]]] #task")[1], "mine")
        seen = []
        self._email_run(self._direct(), lambda prompt, **kw: seen.append(prompt))
        self.assertIn("commitments for Sam (Lee) from ONE email", seen[0])
        self.assertNotIn("<<", seen[0])
        with mock.patch.dict(os.environ, GTD_TWIN_TZ="Mars/Base"), self.assertRaises(SystemExit):
            importlib.reload(c); importlib.reload(u)

    def test_a_blank_time_zone_means_this_computers_own(self):
        import runpy, twin.config as c, twin.util as u
        with mock.patch.dict(os.environ, GTD_TWIN_TZ=" "):
            importlib.reload(c); importlib.reload(u)
            runpy.run_path(str(ROOT / "bin" / "gtd-capture-digest.py"), run_name="digest")   # stops on a wrong zone
        self.assertEqual(c.TZ_NAME, "")

    def test_an_owner_name_set_on_this_computer_does_not_reach_the_tests(self):
        with mock.patch.dict(os.environ, GTD_OWNER_NAME="Host Person"):
            other = T("tearDown")
            other.setUp()
            try:
                import twin.config as c
                self.assertEqual(c.OWNER, "Owner")
            finally:
                other.tearDown()

    def test_ea_owns_journal_handoff_and_ticks_read(self):
        """Owner decision 2026-10-27: daily/weekly notes are written only by the EA; gtd-twin writes handoff files, reads ticks."""
        import twin.config as c, twin.util as u
        area, week = self._area_week()
        c.JOURNAL_WRITES = False
        con = self.store.connect()
        a1, _ = self.store.add_action(con, "Send the DPMO report", "owe", "capture", person="Ravi Kumar", due=str(self.desk.today()))
        a2, _ = self.store.add_action(con, "Check PI 020 status", "owed", "email", person="Ravi Kumar", status="provisional", source_ref="t1")
        con.commit()
        wk_before = week.read_text()
        st = self.desk.run(log=lambda *a: None)
        day = self.desk.daily_path(self.desk.today())
        self.assertFalse(day.exists())                       # never created by gtd-twin
        wk = week.read_text()
        self.assertIn("<!-- gtd-weekly-plan:start -->", wk)
        self.assertIn("<!-- gtd-weekly-review:start -->", wk)
        # only the gtd-weekly blocks may change; the rest of the weekly note is untouched
        import re
        def outside(s):
            s = re.sub(r"(?s)<!-- gtd-weekly-plan:start -->.*?<!-- gtd-weekly-plan:end -->", "", s)
            return re.sub(r"(?s)<!-- gtd-weekly-review:start -->.*?<!-- gtd-weekly-review:end -->", "", s)
        self.assertEqual(outside(wk), outside(wk_before))
        self.assertIn("Due this week", wk)
        h = c.HANDOFF / f"daily-{self.desk.today():%Y-%m-%d}.md"
        self.assertEqual(st["handoff_daily"], str(h))
        ht = h.read_text()
        self.assertIn("<!-- gtd-desk:start -->", ht); self.assertIn(f"[aid:: {a1}]", ht)
        wh = (c.HANDOFF / f"weekly-{week.stem}.md").read_text()
        self.assertIn("<!-- gtd-weekly-plan:start -->", wh); self.assertIn("<!-- gtd-weekly-review:start -->", wh)
        self.assertIn("Send the DPMO report", (self.v / "1.field/people/Ravi Kumar.md").read_text())   # people unchanged
        self.assertIn("Send the DPMO report", c.ALL_OPEN.read_text())
        # EA pastes the block; the owner ticks; gtd-twin applies the tick but leaves the note byte-identical
        tick = ht.replace(f"- [ ] Send the DPMO report", "- [x] Send the DPMO report", 1)
        tick = "\n".join(l.replace("- [ ]", "- [x]", 1) if f"[aid:: {a2}]" in l else l for l in tick.split("\n"))
        day.write_text("# Today\n\n## Stay\nkeep me\n\n" + tick)
        self.desk.run(log=lambda *a: None)
        after = day.read_text()
        self.assertIn("# Today", after)
        self.assertIn("## Stay\nkeep me", after)            # text outside gtd-desk is untouched
        self.assertEqual(self.store.get(con, a1)["status"], "archived")
        self.assertEqual(self.store.get(con, a2)["status"], "active")     # To confirm tick = confirm
        self.assertTrue(u.journal(day)); self.assertFalse(u.write_note(day, "x", lambda *a: None))


    def test_ea_mode_applies_desk_into_existing_placeholder_note(self):
        """When today's note already exists (template placeholder), EA-mode sync fills gtd-desk only."""
        import twin.config as c
        c.JOURNAL_WRITES = False
        day = self.desk.daily_path(self.desk.today())
        placeholder = (
            "---\n# Today\n\n## Top 3\n- [ ] my item\n\n"
            "<!-- gtd-desk:start -->\n"
            "%% Rendered by gtd-twin from the store. Act here: [x] done, [-] cancel, "
            "[defer:: YYYY-MM-DD], [delegate:: [[Name]]], [file:: aor/x or [[Project]]]. "
            "Do not write below this line until gtd-desk:end; new tasks go in Capture. %%\n"
            "<!-- gtd-desk:end -->\n\n## Capture\n- [ ] \n"
        )
        day.write_text(placeholder)
        con = self.store.connect()
        a, _ = self.store.add_action(con, "Send the DPMO report", "owe", "capture", person="Ravi Kumar")
        con.commit()
        st = self.desk.run(log=lambda *a: None)
        self.assertTrue(st.get("desk_applied"))
        t = day.read_text()
        self.assertIn("# Today", t)
        self.assertIn("## Top 3\n- [ ] my item", t)
        self.assertIn("## Capture", t)
        self.assertIn("Send the DPMO report", t)
        self.assertIn(f"[aid:: {a}]", t)
        self.assertNotIn("from the store", t)
        self.assertIn("Rendered by gtd-twin", t)
        # handoff is still written
        h = c.HANDOFF / f"daily-{self.desk.today():%Y-%m-%d}.md"
        self.assertTrue(h.exists())
        self.assertIn("Send the DPMO report", h.read_text())
        # a second run with no store change is not a correction
        rev = self.store.get(con, a)["rev"]
        self.desk.run(log=lambda *a: None)
        self.assertEqual(self.store.get(self.store.connect(), a)["rev"], rev)
        self.assertIn("## Top 3\n- [ ] my item", day.read_text())

    def test_inventory_then_capture_and_source_tick(self):
        con = self.store.connect()
        self.scanner.run(con, log=lambda *a: None)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM actions").fetchone()[0], 0)   # C-70: existing lines never captured
        f = self.v / "1.field/meetings/20261001 - Old.md"
        f.write_text(f.read_text() + "- [ ] Send budget to Ravi #task #person/ravi [due:: 2026-10-17]\n")
        self.scanner.run(con, log=lambda *a: None)
        a = con.execute("SELECT * FROM actions").fetchone()
        self.assertEqual((a["direction"], a["person"], a["due"]), ("owe", "Ravi Kumar", "2026-10-17"))
        self.assertIn(f"^{a['aid']}", f.read_text())
        f.write_text(f.read_text().replace("- [ ] Send budget", "- [x] Send budget"))
        self.scanner.run(con, log=lambda *a: None)
        self.assertEqual(self.store.get(con, a["aid"])["status"], "archived")
        self.assertNotIn("private", str([dict(r) for r in con.execute("SELECT text FROM actions")]))

    def test_desk_capture_render_tick_conflict(self):
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today())
        p.write_text(p.read_text().replace("## Capture\n", "## Capture\n- [ ] Call the bank about the loan\n", 1))
        self.desk.run(log=lambda *a: None)
        t = p.read_text()
        self.assertIn("Call the bank about the loan <!-- [aid::", t)
        self.assertTrue(t.endswith("## Capture\n"))            # no empty checkbox stub (2026-10-26)
        con = self.store.connect()
        aid = con.execute("SELECT aid FROM actions").fetchone()[0]
        p.write_text(t.replace("- [ ] Call the bank", "- [x] Call the bank"))
        self.desk.run(log=lambda *a: None); self.desk.run(log=lambda *a: None)          # replay is idempotent
        con = self.store.connect()
        self.assertEqual(self.store.get(con, aid)["status"], "archived")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM events WHERE kind='done'").fetchone()[0], 1)
        self.assertNotIn("Call the bank", self.desk.get_block(p.read_text(), "gtd-desk"))
        # stale rev -> conflict, not applied
        b, _ = self.store.add_action(con, "Review the plan", "mine", "capture"); con.commit()
        self.desk.run(log=lambda *a: None)
        t = p.read_text()
        self.store.transition(con, b, kind="edited", due="2026-10-17"); con.commit()
        p.write_text(t.replace("- [ ] Review the plan", "- [x] Review the plan"))
        self.desk.run(log=lambda *a: None)
        self.assertEqual(self.store.get(self.store.connect(), b)["status"], "active")
        self.assertIn("Changed elsewhere since render", p.read_text())

    def test_clarify_confirm_and_person_section(self):
        con = self.store.connect()
        aid, _ = self.store.add_action(con, "Send the vendor list", "owe", "gmail-work", person="Ravi Kumar",
                                       status="provisional", source_ref="gmail:t:m"); con.commit()
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today()); t = p.read_text()
        self.assertIn("Confirm: Send the vendor list", t)
        self.assertIn("### To confirm (1)", (self.v / "1.field/people/Ravi Kumar.md").read_text())   # 2026-10-25: unconfirmed shown, marked
        p.write_text(t.replace("- [ ] Confirm: Send", "- [x] Confirm: Send"))
        self.desk.run(log=lambda *a: None)
        self.assertEqual(self.store.get(self.store.connect(), aid)["status"], "active")
        self.assertIn("### I owe (1)\n- [ ] Send the vendor list <!-- [who:: [[Ravi Kumar]]] [aid::", (self.v / "1.field/people/Ravi Kumar.md").read_text())   # fields hidden in a comment (27 Nov 2026)

    def test_history_import_and_restore(self):
        con = self.store.connect()
        j = self.tmp / "h.jsonl"
        j.write_text('{"file":"a.md","line":3,"status":"done","text":"- [x] old","completion":"2026-01-01"}\n' * 2)
        self.assertEqual(self.store.import_history(con, j), (1, 1))
        self.store.add_conflicts(con, ["c-open", "c-acked"]); self.store.ack_conflict(con, 2); con.commit()
        out = self.store.export_jsonl(con, self.tmp / "bk")
        r = self.store.restore(out, self.tmp / "r.db")
        self.assertEqual(r.execute("SELECT COUNT(*) FROM history_import").fetchone()[0], 1)
        self.assertEqual([tuple(x) for x in r.execute("SELECT cid, msg, acked IS NOT NULL FROM conflicts ORDER BY cid")],
                         [(1, "c-open", 0), (2, "c-acked", 1)])      # conflicts survive restore with ids and ack state

    def test_dry_run_writes_nothing(self):
        os.environ["GTD_TWIN_DRY"] = "1"; self.desk.config.DRY = True
        try:
            self.desk.run(log=lambda *a: None)
            self.assertFalse(self.desk.daily_path(self.desk.today()).exists())
            self.assertFalse((self.tmp / "data/actions.db").exists() and
                             self.store.connect(self.tmp / "data/actions.db").execute("SELECT COUNT(*) FROM heartbeats").fetchone()[0])
        finally:
            self.desk.config.DRY = False; os.environ.pop("GTD_TWIN_DRY")

    def test_purge_scrubs_events(self):
        con = self.store.connect()
        aid, _ = self.store.add_action(con, "Secret thing to do", "mine", "capture")
        self.store.transition(con, aid, kind="rejected", status="purged", resolution="rejected"); con.commit()
        dump = str([tuple(r) for r in con.execute("SELECT * FROM events")]) + str(tuple(con.execute("SELECT * FROM actions").fetchone()))
        self.assertNotIn("Secret thing", dump)

    def test_edited_legacy_line_not_captured(self):
        con = self.store.connect()
        self.scanner.run(con, log=lambda *a: None)
        f = self.v / "1.field/meetings/20261001 - Old.md"
        f.write_text(f.read_text().replace("Existing old task #task", "Existing old task now edited #task"))
        self.scanner.run(con, log=lambda *a: None)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM actions").fetchone()[0], 0)
        f.write_text(f.read_text().replace("edited #task", "edited #task [due:: 2099-01-01]"))
        self.scanner.run(con, log=lambda *a: None)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM actions").fetchone()[0], 1)

    def test_fence_refuses_private_and_executive(self):
        import twin.util as u
        with self.assertRaises(RuntimeError):
            u.write_note(self.v / "9.restricted/x.md", "x", log=lambda *a: None)
        with self.assertRaises(RuntimeError):
            u.write_note(self.v / "1.field/projects/work/Executive & Admin/Executive register/x.md", "x", log=lambda *a: None)

    def test_saturated_block_stays_in_budget(self):
        con = self.store.connect()
        for i in range(30):
            self.store.add_action(con, f"Mine task {i}", "mine", "capture")
            self.store.add_action(con, f"Owe task {i}", "owe", "capture", person="Ravi Kumar")
            self.store.add_action(con, f"Owed task {i}", "owed", "capture", person="Ravi Kumar", due="2026-01-01")
            self.store.add_action(con, f"Maybe task {i}", "owe", "gmail-work", status="provisional")
        for i in range(12):
            con.execute("INSERT INTO meetings VALUES(?,?,?,?,?)", (f"e{i}", f"{self.desk.today()}T09:{i:02d}:00+00:00", f"M{i}", f"1.field/meetings/m{i}.md", "[]"))
        import datetime as dt
        for i in range(3):
            con.execute("INSERT INTO meetings VALUES(?,?,?,?,?)", (f"t{i}", f"{self.desk.today() + dt.timedelta(days=1)}T10:{i:02d}:00+00:00", f"T{i}", f"1.field/meetings/t{i}.md", "[]"))
        con.commit()
        self.desk.run(log=lambda *a: None)
        b = self.desk.get_block(self.desk.daily_path(self.desk.today()).read_text(), "gtd-desk").strip().split("\n")
        import twin.config as _c; self.assertLessEqual(len(b), _c.BLOCK_MAX_LINES)
        allo = (self.v / "-1.atlas/All open.md").read_text()
        self.assertIn("Mine task 29", allo); self.assertIn("Maybe task 29", allo)
        heads = [l for l in b if l.startswith("### ")]
        for h in ("Next actions", "I owe", "Owed to me", "Today's meetings"):       # every capped header links to All open
            self.assertTrue(any(x.startswith("### " + h) and "all in [[All open]]" in x for x in heads), h)
        self.assertTrue(any(x.startswith("### Clarify") and "rest in [[All open]]" in x for x in heads))
        for a in con.execute("SELECT aid FROM actions WHERE status IN ('active','provisional')"):   # complete coverage
            self.assertIn(f"[aid:: {a[0]}]", allo)
        for i in range(12):
            self.assertIn(f"|M{i}]]", allo)
        for i in range(3):                                                           # tomorrow: All open only
            self.assertIn(f"|T{i}]]", allo)
            self.assertNotIn(f"|T{i}]]", "\n".join(b))

    def test_triage_precedence(self):
        import twin.email_adapter as e
        m = {"from": "alerts@vendor.com", "to": "operator@ops.example.org", "cc": "", "subject": "x", "labels": ["IMPORTANT"]}
        self.assertEqual(e.triage(m)[0], "relevant")
        m.update(labels=[], **{"from": "Ravi <ravi@x.in>"})
        self.assertEqual(e.triage(m), ("relevant", "roster"))
        m.update(**{"from": "noreply@x.com"})
        self.assertEqual(e.triage(m)[0], "ignore")
        m.update(labels=["CATEGORY_UPDATES"], **{"from": "Asha <asha@vendor.com>"})
        self.assertEqual(e.triage(m), ("relevant", "direct-to-me"))
        m.update(labels=[], to="team@ops.example.org", cc="operator@ops.example.org")
        self.assertEqual(e.triage(m), ("maybe", "cc or wide list"))

    def _ticked_note(self, text="Pay the school fees"):
        con = self.store.connect(); aid, _ = self.store.add_action(con, text, "mine", "capture"); con.commit()
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today())
        p.write_text(p.read_text().replace(f"- [ ] {text}", f"- [x] {text}"))
        return aid, p

    def test_crash_mid_sync_replays_once(self):
        aid, p = self._ticked_note()
        orig = self.desk.render
        self.desk.render = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("crash"))
        with self.assertRaises(RuntimeError):
            self.desk.run(log=lambda *a: None)
        self.desk.render = orig
        self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual(self.store.get(con, aid)["status"], "archived")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM events WHERE kind='done'").fetchone()[0], 1)

    def test_rollover_applies_yesterday_ticks(self):
        import datetime as dt
        aid, p = self._ticked_note("Renew the passport")
        y = self.desk.daily_path(self.desk.today() - dt.timedelta(days=1))
        p.rename(y)
        self.desk.run(log=lambda *a: None)
        self.assertEqual(self.store.get(self.store.connect(), aid)["status"], "archived")
        self.assertIn("Moved to [[", y.read_text())

    def test_file_changed_during_sync_is_not_overwritten(self):
        aid, p = self._ticked_note("Book the cab")
        orig = self.desk.render
        def sneaky(*a, **k):
            p.write_text(p.read_text() + "\nOwner typed this during the sync\n"); return orig(*a, **k)
        self.desk.render = sneaky
        try:
            self.desk.run(log=lambda *a: None)
        finally:
            self.desk.render = orig
        self.assertIn("Owner typed this during the sync", p.read_text())
        self.assertEqual(self.store.get(self.store.connect(), aid)["status"], "archived")

    def test_sweep_needs_committed_line(self):
        con = self.store.connect(); self.scanner.run(con, log=lambda *a: None)
        f = self.v / "1.field/meetings/20261001 - Old.md"
        f.write_text(f.read_text() + "- [ ] Send the deck #task\n"); self.scanner.run(con, log=lambda *a: None)
        f.write_text(f.read_text().replace("- [ ] Send the deck", "- [x] Send the deck")); self.scanner.run(con, log=lambda *a: None)
        con.execute("UPDATE actions SET closed_at='2000-01-01T00:00:00+00:00'"); con.commit()
        self.desk._committed = lambda *a: False
        self.assertEqual(self.desk.sweep(con, log=lambda *a: None), 0)
        self.assertIn("Send the deck", f.read_text())
        self.desk._committed = lambda *a: True
        self.assertEqual(self.desk.sweep(con, log=lambda *a: None), 1)
        self.assertNotIn("Send the deck", f.read_text())

    def test_conflict_overflow_persists_until_acked(self):
        con = self.store.connect()
        aids = [self.store.add_action(con, f"Conflict task {i}", "mine", "capture")[0] for i in range(7)]
        con.commit()
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today()); t = p.read_text()
        con = self.store.connect()
        for a in aids:                                       # changed elsewhere after render -> rev mismatch
            self.store.transition(con, a, None, kind="edited", due="2026-12-01")
        con.commit()
        for i in range(7):
            t = t.replace(f"- [ ] Conflict task {i} ", f"- [x] Conflict task {i} ")
        p.write_text(t)
        self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual(len(self.store.open_conflicts(con)), 7)
        allo = (self.v / "-1.atlas/All open.md").read_text()
        self.assertEqual(allo.count("[cid:: "), 7)                       # uncapped review page holds all 7
        b = self.desk.get_block(p.read_text(), "gtd-desk")
        self.assertEqual(b.count("[cid:: "), 6)
        self.assertIn("### Clarify (6 of 7, rest in [[All open]])", b)
        self.desk.run(log=lambda *a: None); self.desk.run(log=lambda *a: None)   # replay: no loss, no duplicates
        con = self.store.connect()
        self.assertEqual(len(self.store.open_conflicts(con)), 7)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM conflicts").fetchone()[0], 7)
        for a in aids:
            self.assertEqual(self.store.get(con, a)["status"], "active")   # conflicting tick never applied
        ao = self.v / "-1.atlas/All open.md"
        ao.write_text(ao.read_text().replace("- [ ] Conflict: ", "- [x] Conflict: "))   # acknowledge on the review page
        self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual(len(self.store.open_conflicts(con)), 0)
        self.assertNotIn("[cid:: ", self.desk.get_block(p.read_text(), "gtd-desk"))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM events WHERE kind='conflict-acked'").fetchone()[0], 7)

    def test_sparse_day_still_links_all_open(self):
        import datetime as dt
        con = self.store.connect()
        self.store.add_action(con, "Future task", "mine", "capture", due=str(self.desk.today() + dt.timedelta(days=10)))
        con.execute("INSERT INTO meetings VALUES(?,?,?,?,?)", ("t9", f"{self.desk.today() + dt.timedelta(days=1)}T10:00:00+00:00", "Tomorrow sync", "1.field/meetings/t9.md", "[]"))
        con.commit()
        self.desk.run(log=lambda *a: None)
        b = self.desk.get_block(self.desk.daily_path(self.desk.today()).read_text(), "gtd-desk")
        self.assertNotIn("Future task", b); self.assertNotIn("Tomorrow sync", b)
        self.assertIn("[[All open]]", b)                                   # permanent link even when nothing overflows
        allo = (self.v / "-1.atlas/All open.md").read_text()
        self.assertIn("Future task", allo); self.assertIn("|Tomorrow sync]]", allo)

    def _email_run(self, metas, gen):
        import twin.email_adapter as e, twin.gws as g
        importlib.reload(e)
        e._helpers = lambda: (gen, lambda s: s)
        e._meta = lambda mid: metas[mid]
        e._body = lambda mid: "body"
        e.time.sleep = lambda s: None
        g_call = g.call
        g.call = lambda acct, args: {"messages": [{"id": k} for k in metas]}
        import twin.cli as c; c.alert = lambda *a, **k: None
        try:
            return e.run(log=lambda *a: None)
        finally:
            g.call = g_call

    def test_middle_tier_mail_goes_to_glm(self):
        base = {"subject": "Q3 plan", "labels": [], "date": "d", "thread": "t1", "epoch": 1792090000}
        metas = {"m1": dict(base, id="m1", **{"from": "Asha <asha@vendor.com>", "to": "team@ops.example.org", "cc": "operator@ops.example.org"})}
        st = self._email_run(metas, lambda *a, **k: None)                 # GLM down: no rule suggestion, retried later
        con = self.store.connect()
        self.assertEqual((st.get("maybe"), st["quarantined"], st["actions"]), (1, 1, 0))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM actions").fetchone()[0], 0)
        st = self._email_run(metas, lambda *a, **k: '{"actions":[{"text":"Send Q3 numbers to Asha","direction":"owe","who":"asha@vendor.com","confidence":0.8}]}')
        con = self.store.connect()
        self.assertEqual((st["actions"], st["quarantined"]), (1, 0))
        a = con.execute("SELECT * FROM actions").fetchone()
        self.assertEqual((a["status"], a["text"]), ("provisional", "Send Q3 numbers to Asha"))
        st = self._email_run(metas, lambda *a, **k: None)                 # replay: already seen, nothing new
        self.assertEqual(st["new"], 0)

    def test_edit_operations_defer_delegate_file_merge(self):
        import datetime
        later = str(self.desk.today() + datetime.timedelta(days=30))              # past the horizon on any date
        con = self.store.connect()
        ids = [self.store.add_action(con, f"Op task {i}", "mine", "capture")[0] for i in range(5)]
        con.commit()
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today()); t = p.read_text()
        def edit(i, add):
            nonlocal t
            k = t.index(f"- [ ] Op task {i} "); j = t.index("\n", k); t = t[:j] + " " + add + t[j:]
        edit(0, f"[defer:: {later}]"); edit(1, "[delegate:: [[Ravi Kumar]]]"); edit(2, "[file:: aor/health]")
        edit(3, "[file:: [[Project X]]]"); edit(4, f"[merge:: {ids[0]}]")
        p.write_text(t)
        self.desk.run(log=lambda *a: None); self.desk.run(log=lambda *a: None)      # replay is idempotent
        con = self.store.connect(); g = lambda i: self.store.get(con, ids[i])
        self.assertEqual(g(0)["due"], later)
        self.assertEqual((g(1)["direction"], g(1)["person"]), ("owed", "Ravi Kumar"))
        self.assertEqual(g(2)["aor"], "health"); self.assertEqual(g(3)["project"], "Project X")
        self.assertEqual((g(4)["status"], g(4)["resolution"]), ("superseded", f"merged:{ids[0]}"))
        b = self.desk.get_block(p.read_text(), "gtd-desk"); allo = (self.v / "-1.atlas/All open.md").read_text()
        self.assertNotIn("Op task 4", b + allo)                                  # merged line gone
        self.assertIn(f"Op task 0 [due:: {later}]", allo)                     # deferred: out of horizon, on All open
        self.assertNotIn("Op task 0", b)
        self.assertIn("Op task 1 <!-- [who:: [[Ravi Kumar]]]", b)                    # delegated: now under Owed to me
        self.assertIn("health", b)                                               # Areas line counts the filed aor
        n = con.execute("SELECT COUNT(*) FROM events WHERE kind IN ('deferred','delegated','merged')").fetchone()[0]
        self.assertEqual(n, 3)

    def test_meetings_note_prep_and_rerun_unique(self):
        import shutil as sh, twin.meetings as mt
        importlib.reload(mt)
        sh.copy(ROOT / "specs/002-knowledge_garden-operating-loop/templates/Meeting.md", self.v / "4.reference/templates/Meeting.md")
        con = self.store.connect(); self.store.add_action(con, "Share the deck", "owe", "capture", person="Ravi Kumar"); con.commit()
        d = self.desk.today()
        evs = [{"id": "ev1", "summary": "Ravi 1:1", "start": {"dateTime": f"{d}T11:00:00+00:00"}, "attendees": [{"email": "ravi@x.in"}, {"email": "me", "self": True}]},
               {"id": "ev2", "summary": "Out of office", "eventType": "outOfOffice", "start": {"dateTime": f"{d}T09:00:00+00:00"}}]
        class MP:
            should_capture = staticmethod(lambda ev: (True, ""))
            filename_for = staticmethod(lambda ev: f"{ev['start']['dateTime'][:10].replace('-', '')} - {ev['summary']}.md")
        mt._mp = lambda: MP
        mt.fetch = lambda off: evs if off == 0 else []
        s1 = mt.run(log=lambda *a: None); s2 = mt.run(log=lambda *a: None)
        self.assertEqual((s1["events"], s1["created"], s1["skipped"]), (1, 1, 1))
        self.assertEqual(s2["created"], 0)                                       # repeat run: no second note
        notes = [f for f in (self.v / "1.field/meetings").rglob("*.md") if "event_id: ev1" in f.read_text()]
        self.assertEqual(len(notes), 1)
        self.assertIn("- I owe: Share the deck", self.desk.get_block(notes[0].read_text(), "prep"))
        con = self.store.connect()
        self.assertEqual([tuple(r) for r in con.execute("SELECT event_id FROM meetings")], [("ev1",)])

    def _fm(self, replies):
        import twin.llm as llm
        importlib.reload(llm)
        it = iter(replies)
        llm._call = lambda prompt: next(it, None)
        return llm.generate

    def _direct(self):
        return {"m1": {"id": "m1", "from": "Asha <asha@vendor.com>", "to": "operator@ops.example.org", "cc": "",
                       "subject": "Q3 plan", "labels": [], "date": "d", "thread": "t1", "epoch": 1792090000}}

    def test_malformed_model_output_is_held(self):
        gen = self._fm(['{"error":"cannot extract"}', '{"actions":[{"text":"x","direction":"maybe"}]}'])
        st = self._email_run(self._direct(), gen)
        con = self.store.connect()
        self.assertEqual((st["quarantined"], st.get("llm_down"), st["actions"]), (1, 1, 1))   # held + one fallback line
        self.assertEqual(con.execute("SELECT verdict FROM source_items").fetchone()[0], "quarantined")
        self.assertEqual(con.execute("SELECT ok FROM heartbeats WHERE job='email-work'").fetchone()[0], 0)
        gen = self._fm(['{"actions": []}'])                                                    # valid empty is not malformed
        st = self._email_run(self._direct(), gen)
        self.assertEqual((st["new"], st["quarantined"], st.get("llm_down")), (1, 0, None))   # held message retried

    def test_fallback_replaced_on_recovery(self):
        st = self._email_run(self._direct(), self._fm([]))                                     # outage
        con = self.store.connect()
        fb = con.execute("SELECT * FROM actions").fetchone()
        self.assertEqual((fb["review"], fb["status"]), ("fallback", "provisional"))
        ok = '{"actions":[{"text":"Send Q3 numbers to Asha","direction":"owe","who":"asha@vendor.com","confidence":0.8}]}'
        st = self._email_run(self._direct(), self._fm([ok]))                                   # recovery
        con = self.store.connect()
        self.assertEqual((st["actions"], st["fallback_replaced"], st["quarantined"]), (1, 1, 0))
        self.assertEqual(self.store.get(con, fb["aid"])["status"], "superseded")
        self.assertEqual([r[0] for r in con.execute("SELECT text FROM actions WHERE status='provisional'")], ["Send Q3 numbers to Asha"])
        st = self._email_run(self._direct(), self._fm([ok]))                                   # rerun: nothing new
        self.assertEqual(st["new"], 0)
        self.assertEqual(self.store.connect().execute("SELECT COUNT(*) FROM actions").fetchone()[0], 2)

    def _email_live_alert(self, metas, gen):
        """_email_run with the real alert path (writes into the temp EA bot-inbox)."""
        import twin.email_adapter as e, twin.gws as g, twin.cli as c
        importlib.reload(c); importlib.reload(e)
        e._helpers = lambda: (gen, lambda s: s)
        e._meta = lambda mid: metas[mid]; e._body = lambda mid: "body"; e.time.sleep = lambda s: None
        g_call = g.call; g.call = lambda acct, args: {"messages": [{"id": k} for k in metas]}
        try:
            return e.run(log=lambda *a: None)
        finally:
            g.call = g_call

    def test_llm_down_is_red_and_alerts_ea_inbox(self):
        """EA 23 Nov 2026: llm_down>0 fails loudly: ok=0, state red, a new bot-inbox note; repeat throttled; cleared note."""
        import json as js, twin.config as c
        inbox = c.ALERT_DIR
        st = self._email_live_alert(self._direct(), self._fm([]))                      # outage
        con = self.store.connect()
        ok, detail = con.execute("SELECT ok, detail FROM heartbeats WHERE job='email-work'").fetchone()
        self.assertEqual((ok, js.loads(detail)["state"], st["llm_down"]), (0, "red", 1))
        self.assertTrue(detail.startswith('{"state": "red"'))                         # survives the 500-char cut
        notes = sorted(inbox.glob("gtd-twin-alert-email-*.md"))
        self.assertEqual(len(notes), 1)
        self.assertIn("llm_down=1", notes[0].read_text()); self.assertIn("severity: red", notes[0].read_text())
        self._email_live_alert(self._direct(), self._fm([]))                           # still down: throttled, no spam
        self.assertEqual(len(list(inbox.glob("gtd-twin-alert-email-*.md"))), 1)
        ok_reply = '{"actions":[{"text":"Send Q3 numbers to Asha","direction":"owe","who":"asha@vendor.com","confidence":0.8}]}'
        import time; time.sleep(1.1)                                                   # distinct second in the note name
        st = self._email_live_alert(self._direct(), self._fm([ok_reply]))              # recovery
        self.assertEqual(st["state"], "green")
        cleared = list(inbox.glob("gtd-twin-alert-email-*-cleared.md"))
        self.assertEqual(len(cleared), 1)
        self.assertEqual(list(c.DATA.glob("alert-email-*")), [])                       # next outage alerts at once

    def test_quarantine_only_reds_do_not_flap_inbox(self):
        """Per-message quarantines (no outage) alert once per 6 h; green runs between them write no cleared note."""
        import twin.config as c, twin.gws as g, twin.cli as cl, twin.email_adapter as e
        importlib.reload(cl); importlib.reload(e)
        good = self._direct()["m1"]
        def meta(mid):
            if mid == "m1":
                return good
            raise g.GwsError("[work] ['gmail', 'users', 'messages'] -> {'code': 500, 'message': 'HTTP request failed'}")
        e._helpers = lambda: (self._fm(['{"actions": []}']), lambda s: s)
        e._meta = meta; e._body = lambda mid: "body"; e.time.sleep = lambda s: None
        g_call = g.call
        try:
            for ids, want in ((["a"], "red"), (["m1"], "green"), (["b"], "red")):
                g.call = lambda acct, args, ids=ids: {"messages": [{"id": i} for i in ids]}
                e._helpers = lambda: (self._fm(['{"actions": []}']), lambda s: s)
                self.assertEqual(e.run(log=lambda *a: None)["state"], want)
        finally:
            g.call = g_call
        notes = sorted(p.name for p in c.ALERT_DIR.glob("gtd-twin-alert-email-*.md"))
        self.assertEqual(len(notes), 1, notes)
        self.assertNotIn("cleared", notes[0])

    def test_backlog_reprocesses_quarantine_without_duplicates(self):
        import twin.email_adapter as e
        metas = self._direct()
        metas["m2"] = dict(metas["m1"], id="m2", thread="t2", subject="Vendor contract")
        self._email_run(metas, self._fm([]))                                           # outage: both quarantined
        con = self.store.connect()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM source_items WHERE verdict='quarantined'").fetchone()[0], 2)
        ok_reply = '{"actions":[{"text":"Send Q3 numbers to Asha","direction":"owe","who":"asha@vendor.com","confidence":0.8}]}'
        e._helpers = lambda: (self._fm([ok_reply, '{"actions": []}']), lambda s: s)
        e._model_up = lambda: False
        st = e.backlog(log=lambda *a: None)                                            # model still down: untouched
        self.assertIn("refused", st); self.assertEqual(st["remaining"], 2)
        e._model_up = lambda: True
        import twin.cli as c; c.alert = lambda *a, **k: None
        st = e.backlog(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual((st["quarantined_before"], st["processed"], st["quarantined_after"], st["actions"]), (2, 2, 0, 1))
        self.assertEqual(st["fallback_replaced"], 2)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM source_items").fetchone()[0], 2)   # one row per message
        self.assertEqual(con.execute("SELECT COUNT(*) FROM actions WHERE status='provisional'").fetchone()[0], 1)
        st = e.backlog(log=lambda *a: None)                                            # rerun: nothing left
        self.assertEqual((st["quarantined_before"], st["processed"]), (0, 0))
        st = self._email_run(metas, self._fm([ok_reply]))                              # normal run: already seen
        self.assertEqual(st["new"], 0)

    def test_deleted_message_is_gone_not_quarantined(self):
        import twin.email_adapter as e, twin.gws as g
        importlib.reload(e)
        def meta(mid):
            raise g.GwsError("[work] ['gmail', 'users', 'messages'] -> {'code': 404, 'message': 'Requested entity was not found.', 'reason': 'notFound'}")
        e._helpers = lambda: (self._fm([]), lambda s: s); e._meta = meta; e.time.sleep = lambda s: None
        g_call = g.call; g.call = lambda acct, args: {"messages": [{"id": "gone1"}]}
        import twin.cli as c; c.alert = lambda *a, **k: None
        try:
            st = e.run(log=lambda *a: None)
        finally:
            g.call = g_call
        con = self.store.connect()
        self.assertEqual((st["quarantined"], st.get("gone"), st["state"]), (0, 1, "green"))
        self.assertEqual(con.execute("SELECT verdict FROM source_items WHERE native_id='gone1'").fetchone()[0], "gone")

    def test_fallback_kept_when_owner_acted_or_recovery_empty(self):
        self._email_run(self._direct(), self._fm([]))
        con = self.store.connect(); fb = con.execute("SELECT aid FROM actions").fetchone()[0]
        self.store.transition(con, fb, 1, kind="confirmed", status="active", review=None); con.commit()   # the owner confirmed it
        self._email_run(self._direct(), self._fm(['{"actions": []}']))
        con = self.store.connect()
        self.assertEqual(self.store.get(con, fb)["status"], "active")
        self.tearDown(); self.setUp()
        self._email_run(self._direct(), self._fm([]))
        st = self._email_run(self._direct(), self._fm(['{"actions": []}']))                     # recovery says: nothing to do
        con = self.store.connect()
        self.assertEqual((st["fallback_replaced"], st["actions"]), (1, 0))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM actions WHERE status='provisional'").fetchone()[0], 0)

    def test_extraction_prompt_has_single_word_directions(self):
        import json, re, twin.email_adapter as e
        p = e.PROMPT
        self.assertNotIn("owe|owed", p)                                        # fm copied the alternation literally
        exs = [json.loads(x) for x in re.findall(r'^\{"actions".*\}$', p, re.M)]
        self.assertEqual([a["direction"] for x in exs for a in x["actions"]], ["owe", "owed"])
        self.assertIn({"actions": []}, exs)                                    # explicit empty-list example
        import twin.llm as llm
        self.assertTrue(all(llm.shape_error(x) is None for x in exs))
        self.assertIsNotNone(llm.shape_error({"actions": [{"text": "VERB-first next action, max 15 words", "direction": "owe"}]}))

    def _area_week(self):
        import twin.config as c, twin.surfaces as s
        importlib.reload(s)
        (self.v / "1.field/projects/p/VOC note.md").write_text("---\ntype: project\n---\n# VOC\n\nbody\n")
        c.AREAS = {"voc": ("1.field/projects/p/VOC note.md", "Ravi Kumar")}
        c.WEEKLY_DIR.mkdir(parents=True, exist_ok=True)
        w = s.weekly_path()
        w.write_text("# Week\n## Review\n<!-- gtd-weekly-review:start -->\n<!-- gtd-weekly-review:end -->\n## Plan\n"
                     "<!-- gtd-weekly-plan:start -->\n<!-- gtd-weekly-plan:end -->\n")
        return self.v / "1.field/projects/p/VOC note.md", w

    def test_area_and_weekly_render_with_links(self):
        area, week = self._area_week()
        con = self.store.connect()
        a1, _ = self.store.add_action(con, "Close the DPMO report", "owe", "capture", person="Ravi Kumar", due=str(self.desk.today()))
        self.store.transition(con, a1, kind="edited", aor="voc"); con.commit()
        self.desk.run(log=lambda *a: None)
        at, wt = area.read_text(), week.read_text()
        self.assertIn("### Filed in this area (1)\n- [ ] Close the DPMO report", at)
        self.assertIn("[who:: [[Ravi Kumar]]] [area:: [[VOC note|voc]]] [aid:: " + a1, at)
        self.assertIn("[[All open]]", at)
        self.assertIn("Due this week or overdue, mine (1)\n- [ ] Close the DPMO report", wt)
        self.assertIn("- [[VOC note|voc]]: 1 open", wt)   # one bullet per area (27 Nov 2026)
        person = (self.v / "1.field/people/Ravi Kumar.md").read_text()
        self.assertIn("Close the DPMO report", person)
        daily = self.desk.daily_path(self.desk.today()).read_text()
        self.assertIn("[area:: [[VOC note|voc]]]", daily)

    def test_tick_in_area_and_weekly_syncs_back(self):
        area, week = self._area_week()
        con = self.store.connect()
        a1, _ = self.store.add_action(con, "Close the DPMO report", "owe", "capture", person="Ravi Kumar", due=str(self.desk.today()))
        self.store.transition(con, a1, kind="edited", aor="voc")
        a2, _ = self.store.add_action(con, "Draft the QA memo", "mine", "capture", due=str(self.desk.today())); con.commit()
        self.desk.run(log=lambda *a: None)
        area.write_text(area.read_text().replace("- [ ] Close the DPMO", "- [x] Close the DPMO"))
        week.write_text(week.read_text().replace("- [ ] Draft the QA memo", "- [x] Draft the QA memo"))
        self.desk.run(log=lambda *a: None); self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual([self.store.get(con, x)["status"] for x in (a1, a2)], ["archived", "archived"])
        self.assertEqual(con.execute("SELECT COUNT(*) FROM events WHERE kind='done'").fetchone()[0], 2)
        wt = week.read_text()
        self.assertIn("### Done this week (2)", wt)
        self.assertNotIn("- [ ] Draft the QA memo", wt)
        self.assertNotIn("Close the DPMO", self.desk.get_block(area.read_text(), "gtd-area"))

    def test_tick_during_sync_not_overwritten_any_surface(self):
        """design-qa pass 11 HIGH 1: a tick made in an area, weekly or person note while sync runs must survive."""
        import twin.hygiene as h
        area, week = self._area_week()
        person = self.v / "1.field/people/Ravi Kumar.md"
        con = self.store.connect()
        a1, _ = self.store.add_action(con, "Close the DPMO report", "owe", "capture", person="Ravi Kumar", due=str(self.desk.today()))
        self.store.transition(con, a1, kind="edited", aor="voc")
        a2, _ = self.store.add_action(con, "Draft the QA memo", "mine", "capture", due=str(self.desk.today()))
        a3, _ = self.store.add_action(con, "Send Ravi the deck", "owe", "capture", person="Ravi Kumar"); con.commit()
        self.desk.run(log=lambda *a: None)
        orig = h.run
        def tick_mid_sync(c):
            area.write_text(area.read_text().replace("- [ ] Close the DPMO", "- [x] Close the DPMO"))
            week.write_text(week.read_text().replace("- [ ] Draft the QA memo", "- [x] Draft the QA memo"))
            person.write_text(person.read_text().replace("- [ ] Send Ravi the deck", "- [x] Send Ravi the deck"))
            ao = self.v / "-1.atlas/All open.md"; ao.write_text(ao.read_text() + "\nOwner typed this mid-sync\n")
            return orig(c)
        h.run = tick_mid_sync
        try:
            st = self.desk.run(log=lambda *a: None)
        finally:
            h.run = orig
        self.assertEqual(len(st.get("retry_notes", [])), 4)
        self.assertIn("Owner typed this mid-sync", (self.v / "-1.atlas/All open.md").read_text())
        self.assertIn("- [x] Close the DPMO", area.read_text())
        self.assertIn("- [x] Draft the QA memo", week.read_text())
        self.assertIn("- [x] Send Ravi the deck", person.read_text())
        self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual([self.store.get(con, x)["status"] for x in (a1, a2, a3)], ["archived"] * 3)

    def test_last_week_ticks_applied_after_changeover(self):
        """design-qa pass 11 HIGH 2: ticks in last week's note after the week changes are applied, then retired."""
        import datetime as dt, twin.surfaces as s, twin.config as c
        area, week = self._area_week()
        con = self.store.connect()
        a2, _ = self.store.add_action(con, "Draft the QA memo", "mine", "capture", due=str(self.desk.today())); con.commit()
        self.desk.run(log=lambda *a: None)
        self.assertIn("- [ ] Draft the QA memo", week.read_text())
        week.write_text(week.read_text().replace("- [ ] Draft the QA memo", "- [x] Draft the QA memo"))
        real = s.today
        s.today = lambda: real() + dt.timedelta(days=7)          # next week; last week's note is `week`
        try:
            self.assertEqual(s.prev_weekly_path(), week)
            con = self.store.connect()
            self.assertEqual(s.sync(con, [], lambda *a: None), 1); con.commit()
            self.assertEqual(self.store.get(con, a2)["status"], "archived")
            self.assertIn("Moved to [[", s.get_block(week.read_text(), "gtd-weekly-plan"))
            self.assertEqual(s.sync(con, [], lambda *a: None), 0)   # retired: not applied twice
        finally:
            s.today = real

    def test_rollover_crash_before_commit_keeps_tick(self):
        """design-qa pass 12 F1: a crash after rollover apply but before the main commit must not lose the tick."""
        import datetime as dt, twin.surfaces as s
        area, week = self._area_week()
        con = self.store.connect()
        a2, _ = self.store.add_action(con, "Draft the QA memo", "mine", "capture", due=str(self.desk.today())); con.commit()
        self.desk.run(log=lambda *a: None)
        week.write_text(week.read_text().replace("- [ ] Draft the QA memo", "- [x] Draft the QA memo"))
        rs, rd = s.today, self.desk.today
        nxt = lambda: rs() + dt.timedelta(days=7)
        s.today = nxt; self.desk.today = nxt
        orig = self.desk.ingest_capture
        def boom(c, t): raise RuntimeError("crash")
        self.desk.ingest_capture = boom
        try:
            with self.assertRaises(RuntimeError):
                self.desk.run(log=lambda *a: None)
        finally:
            self.desk.ingest_capture = orig
        try:
            con = self.store.connect()
            self.assertEqual(self.store.get(con, a2)["status"], "archived")
            self.assertIn("Moved to [[", s.get_block(week.read_text(), "gtd-weekly-plan"))
        finally:
            s.today, self.desk.today = rs, rd

    def test_daily_rollover_crash_before_commit_keeps_tick(self):
        """design-qa pass 12 F1 (daily): yesterday's tick survives a crash after the desk block is retired."""
        import datetime as dt
        con = self.store.connect()
        a3, _ = self.store.add_action(con, "Call the auditor", "mine", "capture"); con.commit()
        self.desk.run(log=lambda *a: None)
        y = self.desk.daily_path(self.desk.today())
        y.write_text(y.read_text().replace("- [ ] Call the auditor", "- [x] Call the auditor"))
        rd, orig = self.desk.today, self.desk.ingest_capture
        self.desk.today = lambda: rd() + dt.timedelta(days=1)
        def boom(c, t): raise RuntimeError("crash")
        self.desk.ingest_capture = boom
        try:
            with self.assertRaises(RuntimeError):
                self.desk.run(log=lambda *a: None)
            self.assertIn("Moved to [[", y.read_text())
            self.assertEqual(self.store.get(self.store.connect(), a3)["status"], "archived")
        finally:
            self.desk.today, self.desk.ingest_capture = rd, orig

    def test_retry_after_skip_no_false_conflict(self):
        """design-qa pass 12 F2: a confirm applied on a run whose render was skipped is not a conflict next run."""
        import twin.hygiene as h
        area, week = self._area_week()
        con = self.store.connect()
        a1, _ = self.store.add_action(con, "Approve the trainer list", "owe", "gmail-work", person="Ravi Kumar",
                                      status="provisional", source_ref="gmail:t:m"); con.commit()
        self.desk.run(log=lambda *a: None)
        person = self.v / "1.field/people/Ravi Kumar.md"
        person.write_text(person.read_text().replace("- [ ] Confirm: Approve the trainer", "- [x] Confirm: Approve the trainer"))
        orig = h.run
        def edit_mid(c):
            person.write_text(person.read_text() + "\nnote typed mid-sync\n"); return orig(c)
        h.run = edit_mid
        try:
            self.desk.run(log=lambda *a: None)
        finally:
            h.run = orig
        self.assertEqual(self.store.get(self.store.connect(), a1)["status"], "active")
        self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM conflicts").fetchone()[0], 0)
        self.assertEqual(self.store.get(con, a1)["status"], "active")

    def _gid(self, days_ago):
        import time
        return "%016x" % (int((time.time() - days_ago * 86400) * 1000) << 20 | 0x1234)

    def test_hygiene_noise_merge_stale(self):
        import twin.hygiene as h
        importlib.reload(h)
        con = self.store.connect()
        n1, _ = self.store.add_action(con, "View ticket comment", "owe", "gmail-work", status="provisional", source_ref=f"gmail:t:{self._gid(1)}")
        k, _ = self.store.add_action(con, "Ensure a senior field_specialist is assigned.", "owe", "gmail-work", status="provisional", source_ref=f"gmail:t:{self._gid(2)}")
        d, _ = self.store.add_action(con, "Ensure a senior field_specialist is assigned", "owe", "gmail-work", status="provisional", source_ref=f"gmail:t2:{self._gid(1)}")
        s, _ = self.store.add_action(con, "Approve the trainer incentives", "owe", "gmail-work", status="provisional", source_ref=f"gmail:t3:{self._gid(9)}")
        c, _ = self.store.add_action(con, "Old but confirmed", "owe", "gmail-work", status="provisional", source_ref=f"gmail:t4:{self._gid(9)}")
        self.store.transition(con, c, kind="confirmed", status="active", review=None); con.commit()
        st = h.run(con)
        self.assertEqual(st, {"noise": 1, "junk": 0, "merged": 1, "stale": 1})
        self.assertEqual(list(st), ["noise", "junk", "stale", "merged"])
        g = lambda x: dict(self.store.get(con, x))
        self.assertEqual((g(n1)["resolution"], g(d)["resolution"], g(s)["resolution"]), ("retired:noise-ticket", f"merged:{k}", "retired:unconfirmed-7d"))
        self.assertEqual((g(k)["status"], g(c)["status"]), ("provisional", "active"))
        self.assertEqual(len(h.sources_of(con, k)), 2)                                 # both source emails still linked
        self.assertEqual(h.run(con), {"noise": 0, "junk": 0, "merged": 0, "stale": 0})           # idempotent
        self.store.transition(con, s, kind="restored", status="provisional", resolution=None); con.commit()
        self.assertEqual(g(s)["status"], "provisional")                                 # recoverable, never deleted

    def test_ticket_notifications_are_noise(self):
        import twin.email_adapter as e
        importlib.reload(e)
        meta = {"from": "Support Mail <support@x.in>", "to": "operator@ops.example.org", "cc": "", "labels": [],
                "subject": "Ticket Updated - [Sample Alert] LOC-01"}
        self.assertEqual(e.triage(meta)[0], "ignore")
        self.assertEqual(e.triage(dict(meta, subject="#100042 - [Sample Check] LOC"))[0], "ignore")

    def test_to_confirm_in_area_and_person_ticks_confirm(self):
        area, week = self._area_week()
        con = self.store.connect()
        a, _ = self.store.add_action(con, "Share the audit plan", "owe", "gmail-work", person="Ravi Kumar", status="provisional",
                                     due=str(self.desk.today()), source_ref=f"gmail:t:{self._gid(1)}"); con.commit()
        self.desk.run(log=lambda *x: None)
        at = area.read_text(); pt = (self.v / "1.field/people/Ravi Kumar.md").read_text(); wt = week.read_text()
        for t in (at, pt, wt):
            self.assertIn("- [ ] Confirm: Share the audit plan", t)
        area.write_text(at.replace("- [ ] Confirm: Share", "- [x] Confirm: Share"))
        self.desk.run(log=lambda *x: None)
        con = self.store.connect()
        self.assertEqual(self.store.get(con, a)["status"], "active")                   # confirmed, not done
        pt = (self.v / "1.field/people/Ravi Kumar.md").read_text()
        self.assertIn("### I owe (1)\n- [ ] Share the audit plan", pt)
        self.assertNotIn("Confirm: Share", pt)

    def test_junk_text_rejected_and_retired(self):
        import twin.llm as llm, twin.hygiene as h
        for t in ("None", "N/A", "  - ", "Call Ravi", "Owner must approve the invoice", "owner should not be late"):
            self.assertIsNotNone(llm.shape_error({"actions": [{"text": t, "direction": "owe"}]}), t)
        self.assertIsNone(llm.shape_error({"actions": [{"text": "Approve the trainer invoice", "direction": "owe"}]}))
        con = self.store.connect()
        j, _ = self.store.add_action(con, "None", "owe", "gmail-work", status="provisional", source_ref=f"gmail:t:{self._gid(1)}")
        ok, _ = self.store.add_action(con, "Approve the trainer invoice", "owe", "gmail-work", status="provisional", source_ref=f"gmail:t2:{self._gid(1)}")
        cap, _ = self.store.add_action(con, "Gym", "mine", "capture")                     # the owner's own captures are never judged
        con.commit()
        self.assertEqual(h.run(con)["junk"], 1)
        self.assertEqual([self.store.get(con, x)["status"] for x in (j, ok, cap)], ["superseded", "provisional", "active"])
        self.assertEqual(self.store.get(con, j)["resolution"], "retired:junk-text")

    def test_mixed_age_duplicates_keep_the_fresh_one(self):
        import twin.hygiene as h
        con = self.store.connect()
        old, _ = self.store.add_action(con, "Approve the trainer invoice", "owe", "gmail-work", status="provisional", source_ref=f"gmail:t:{self._gid(9)}")
        new, _ = self.store.add_action(con, "Approve the trainer invoice.", "owe", "gmail-work", status="provisional", source_ref=f"gmail:t2:{self._gid(1)}")
        con.commit()
        h.run(con)
        self.assertEqual([self.store.get(con, x)["status"] for x in (old, new)], ["superseded", "provisional"])

    def test_confirm_and_reject_from_every_surface(self):
        area, week = self._area_week()
        con = self.store.connect()
        ids = {}
        for where in ("area", "week", "person", "allopen"):
            for verb, box in (("confirm", "x"), ("reject", "-")):
                aid, _ = self.store.add_action(con, f"Review the {where} {verb} item", "owe", "gmail-work", person="Ravi Kumar",
                                               status="provisional", due=str(self.desk.today()), source_ref=f"gmail:{where}{verb}:{self._gid(1)}")
                ids[(where, verb)] = (aid, box)
        con.commit()
        self.desk.run(log=lambda *x: None)
        files = {"area": area, "week": week, "person": self.v / "1.field/people/Ravi Kumar.md", "allopen": self.desk.config.ALL_OPEN}
        for (where, verb), (aid, box) in ids.items():
            f = files[where]; t = f.read_text()
            line = next(l for l in t.split("\n") if f"Review the {where} {verb} item" in l and "Confirm:" in l)
            f.write_text(t.replace(line, line.replace("- [ ] ", f"- [{box}] ", 1)))
        self.desk.run(log=lambda *x: None)
        con = self.store.connect()
        for (where, verb), (aid, box) in ids.items():
            a = self.store.get(con, aid)
            want = ("active", None) if verb == "confirm" else ("purged", "rejected")
            self.assertEqual((a["status"], a["resolution"]), want, (where, verb))

    def test_sync_excludes_reference_wiki_raw_hidden_atlas(self):
        from twin.util import excluded
        for r in ("4.reference/templates/Daily.md", "1.field/wiki/x.md", "1.field/people/raw/x.md", "1.field/.trash/x.md", "-1.atlas/Index.md"):
            self.assertTrue(excluded(r), r)
        for r in ("-1.atlas/All open.md", "1.field/people/Ravi Kumar.md", "2.journal/1.daily/2026-10-25.md"):
            self.assertFalse(excluded(r), r)

    def test_legacy_markers_migrate_to_gtd_prefix(self):
        from twin.util import migrate_markers
        t = migrate_markers("<!-- people-actions:start -->\nx\n<!-- people-actions:end -->\n<!-- weekly-review:start --><!-- weekly-review:end -->")
        self.assertNotIn("people-actions", t); self.assertIn("<!-- gtd-people:start -->", t); self.assertIn("<!-- gtd-weekly-review:end -->", t)


    # ---- readable notes (owner decision 27 Nov 2026): each distinct fact on its own bullet, machine fields hidden ----
    def _visible(self, s):
        import re
        return re.sub(r"(?s)<!--.*?-->", "", s)

    def test_readable_lines_hide_fields_and_nest_facts(self):
        import twin.config as c, twin.desk as d
        (self.v / "1.field/projects/p/VOC note.md").write_text("---\ntype: project\n---\n# VOC\n")
        c.AREAS = {"voc": ("1.field/projects/p/VOC note.md", None)}
        con = self.store.connect()
        a1, _ = self.store.add_action(con, "Close the DPMO report", "owe", "capture", person="Ravi Kumar", due=str(d.today()), project="Q4 plan")
        self.store.transition(con, a1, kind="edited", aor="voc"); con.commit()
        self.desk.run(log=lambda *a: None)
        b = self.desk.get_block(self.desk.daily_path(self.desk.today()).read_text(), "gtd-desk")
        vis = self._visible(b)
        for raw in ("[aid::", "[rev::", "[who::", "[project::", "[area::", "[ref::"):
            self.assertNotIn(raw, vis, raw)                      # the visible text carries no machine field
        self.assertIn("[aid:: " + a1 + "]", b)                   # but the file still does
        self.assertIn(f"- [ ] Close the DPMO report [due:: {d.today()}] <!--", b)
        for line in ("  - with [[Ravi Kumar]]", "  - project: [[Q4 plan]]", "  - area: [[VOC note|voc]]"):
            self.assertIn(line + "\n", b + "\n", line)         # each fact its own nested bullet
        self.assertNotIn(" · ", vis)
        areas = vis.split("### Areas", 1)[1].strip().split("\n")
        self.assertEqual(areas, ["- voc: 1 open", "- everything: [[All open]]"])   # one bullet per area, no ', ' list

    def test_tick_syncs_from_the_new_form_and_the_old_one(self):
        con = self.store.connect()
        a1, _ = self.store.add_action(con, "New form task", "mine", "capture")
        a2, _ = self.store.add_action(con, "Old form task", "mine", "capture"); con.commit()
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today()); t = p.read_text()
        rev2 = self.store.get(con, a2)["rev"]
        lines = [(f"- [x] Old form task [aid:: {a2}] [rev:: {rev2}]" if f"[aid:: {a2}]" in l else l.replace("- [ ] New form task", "- [x] New form task")) for l in t.split("\n")]
        p.write_text("\n".join(lines)); self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual(self.store.get(con, a1)["status"], "archived")
        self.assertEqual(self.store.get(con, a2)["status"], "archived")

    def test_no_stray_brackets_and_no_phantom_correction(self):
        con = self.store.connect()
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today())
        p.write_text(p.read_text().replace("## Capture\n", "## Capture\n- [ ] Send the file [delegate:: [[Ravi Kumar]]]\n", 1))
        self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        texts = [r[0] for r in con.execute("SELECT text FROM actions")]
        self.assertEqual(texts, ["Send the file"])               # no ' ]]' left behind by the capture parser
        # a legacy row that already carries a stray ']]' is shown clean and a re-read is not a correction
        a, _ = self.store.add_action(con, "Send the sheet back to [[Alex]] ]]", "mine", "capture"); con.commit()
        self.desk.run(log=lambda *a: None)
        rev = self.store.get(con, a)["rev"]; b = self.desk.get_block(p.read_text(), "gtd-desk")
        self.assertIn("- [ ] Send the sheet back to [[Alex]] <!--", b)
        self.assertNotIn("]] ]]", self._visible(b))
        self.desk.run(log=lambda *a: None); self.desk.run(log=lambda *a: None)
        self.assertEqual(self.store.get(self.store.connect(), a)["rev"], rev)

    def test_duplicates_shown_once_and_close_together(self):
        con = self.store.connect()
        ids = [self.store.add_action(con, "Pay the school fees", "mine", "capture", source_ref=f"r{i}")[0] for i in range(3)]; con.commit()
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today()); b = self.desk.get_block(p.read_text(), "gtd-desk")
        self.assertEqual(self._visible(b).count("Pay the school fees"), 1)
        self.assertIn("  - 2 more copies of this task, hidden; they close with it", b)
        allo = (self.v / "-1.atlas/All open.md").read_text()
        self.assertEqual(allo.count("Pay the school fees"), 1)   # All open also dedupes; copies ride in [dups::]
        self.assertIn("2 more copies of this task, hidden; they close with it", allo)
        p.write_text(p.read_text().replace("- [ ] Pay the school fees", "- [x] Pay the school fees", 1))
        self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual([self.store.get(con, i)["status"] for i in ids], ["archived"] * 3)

    def test_conflict_and_stale_lines_hide_ids(self):
        con = self.store.connect()
        a, _ = self.store.add_action(con, "Review the plan", "mine", "capture"); con.commit()
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today()); t = p.read_text()
        self.store.transition(con, a, kind="edited", due="2026-10-17"); con.commit()
        p.write_text(t.replace("- [ ] Review the plan", "- [x] Review the plan"))
        self.desk.run(log=lambda *a: None)
        b = self.desk.get_block(p.read_text(), "gtd-desk")
        self.assertIn("Conflict: Changed elsewhere since render, re-check: Review the plan <!--", b)
        self.assertNotIn(a, self._visible(b))                    # the raw id is only in the comment



    def test_moment_format_vault_tokens_and_offsets(self):
        """Every tp.date.now token in 4.reference/templates/Daily.md, plus lowercase week and a year-boundary ISO week."""
        import datetime as dt
        from twin.desk import moment_format, new_daily
        d = dt.date(2026, 11, 5)  # Thursday, unpadded D, ISO week 45
        self.assertEqual(moment_format(d, "YYYY-MM-DD"), "2026-11-05")
        self.assertEqual(moment_format(d, "YYYY-MM"), "2026-11")
        self.assertEqual(moment_format(d, "GGGG-[W]WW"), "2026-W45")
        self.assertEqual(moment_format(d, "gggg-[W]ww"), "2026-W45")
        self.assertEqual(moment_format(d, "dddd D MMMM YYYY"), "Thursday 5 November 2026")
        self.assertEqual(moment_format(d, "ddd"), "Thu")
        self.assertEqual(moment_format(d, "MMM"), "Nov")
        self.assertEqual(moment_format(dt.date(2025, 12, 29), "GGGG-[W]WW"), "2026-W01")
        self.assertEqual(moment_format(dt.date(2025, 12, 29), "YYYY-MM-DD"), "2025-12-29")
        tpl = (
            '# <% tp.date.now("dddd D MMMM YYYY") %>\n'
            'week: <% tp.date.now("GGGG-[W]WW") %>\n'
            'today: <% tp.date.now("YYYY-MM-DD") %>\n'
            'month: <% tp.date.now("YYYY-MM") %>\n'
            'prev: <% tp.date.now("YYYY-MM-DD", -1) %>\n'
            'next: <% tp.date.now("YYYY-MM-DD", 1) %>\n'
            'loose: <%  tp.date.now( "YYYY-MM" , 0 )  %>\n'
        )
        (self.v / "4.reference/templates/Daily.md").write_text(tpl)
        self.assertEqual(new_daily(d), (
            "# Thursday 5 November 2026\n"
            "week: 2026-W45\n"
            "today: 2026-11-05\n"
            "month: 2026-11\n"
            "prev: 2026-11-04\n"
            "next: 2026-11-06\n"
            "loose: 2026-11\n"
        ))

    def test_new_daily_unknown_token_left_visible_and_note_still_created(self):
        """An unrenderable token stays visible, is logged, and does not prevent the note from being created."""
        import datetime as dt
        from twin.desk import new_daily
        (self.v / "4.reference/templates/Daily.md").write_text(
            '# <% tp.date.now("YYYY-MM-DD") %>\n'
            'bad: <% tp.date.now("YYYY-XXXX") %>\n'
            'month: <% tp.date.now("YYYY-MM") %>\n'
        )
        d = dt.date(2026, 11, 28)
        with self.assertLogs("twin.desk", level="WARNING") as cm:
            out = new_daily(d)
        self.assertIn("# 2026-11-28\n", out)
        self.assertIn('bad: <% tp.date.now("YYYY-XXXX") %>\n', out)
        self.assertIn("month: 2026-11\n", out)
        self.assertTrue(any("YYYY-XXXX" in m for m in cm.output))
        (self.v / "4.reference/templates/Daily.md").write_text(
            '---\ntype: daily\n---\n# <% tp.date.now("YYYY-MM-DD") %>\n'
            'month <% tp.date.now("YYYY-MM") %>\n'
            'bad <% tp.date.now("XXXX") %>\n\n'
            '<!-- gtd-desk:start -->\n<!-- gtd-desk:end -->\n\n## Capture\n- [ ] \n'
        )
        day = self.desk.daily_path(self.desk.today())
        if day.exists():
            day.unlink()
        self.desk.run(log=lambda *a: None)
        self.assertTrue(day.exists())
        text = day.read_text()
        self.assertIn(f"# {self.desk.today():%Y-%m-%d}", text)
        self.assertIn(f"month {self.desk.today():%Y-%m}", text)
        self.assertIn('bad <% tp.date.now("XXXX") %>', text)

    def test_display_strips_gmail_ids_and_mid_line_brackets(self):
        from twin.desk import display, tidy
        self.assertEqual(display("Follow up on the invoice (Gmail 0123456789abcdef)"), "Follow up on the invoice")
        self.assertEqual(display("Ping (due 18:00 UTC, Gmail fedcba9876543210)"), "Ping (due 18:00 UTC)")
        self.assertEqual(display("Thread #all/0123456789abcdef next"), "Thread next")
        self.assertEqual(display("Bare 0123456789abcdef id"), "Bare id")
        self.assertEqual(display("Send the sheet back to [[Alex]] ]] (no mail yet)"),
                         "Send the sheet back to [[Alex]] (no mail yet)")
        self.assertEqual(tidy("Send the sheet back to [[Alex]] ]]"), "Send the sheet back to [[Alex]]")
        self.assertEqual(display("Order ORD-12345 (Gmail 0123456789abcdef)"), "Order ORD-12345")
        self.assertNotIn("0123456789abcdef", display("Order ORD-12345 (Gmail 0123456789abcdef)"))

    def test_gmail_id_and_mid_brackets_hidden_on_render_not_in_store(self):
        """Render-time cleanup only: stored text keeps the Gmail id and leftover ]], a re-run is not a correction."""
        stored_g = "Follow up on the invoice (Gmail 0123456789abcdef)"
        stored_b = "Send the sheet back to [[Alex]] ]] (no mail yet)"
        con = self.store.connect()
        a, _ = self.store.add_action(con, stored_g, "mine", "email")
        b, _ = self.store.add_action(con, stored_b, "mine", "capture")
        con.commit()
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today())
        block = self.desk.get_block(p.read_text(), "gtd-desk")
        vis = self._visible(block)
        self.assertIn("- [ ] Follow up on the invoice <!--", block)
        self.assertNotIn("0123456789abcdef", vis)
        self.assertNotIn("Gmail", vis)
        self.assertIn("- [ ] Send the sheet back to [[Alex]] (no mail yet) <!--", block)
        self.assertNotIn("]] ]]", vis)
        self.assertEqual(self.store.get(con, a)["text"], stored_g)
        self.assertEqual(self.store.get(con, b)["text"], stored_b)
        rev_a, rev_b = self.store.get(con, a)["rev"], self.store.get(con, b)["rev"]
        self.desk.run(log=lambda *a: None)
        self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        self.assertEqual(self.store.get(con, a)["rev"], rev_a)
        self.assertEqual(self.store.get(con, b)["rev"], rev_b)
        self.assertEqual(self.store.get(con, a)["text"], stored_g)
        self.assertEqual(self.store.get(con, b)["text"], stored_b)

    def test_capture_keeps_gmail_id_in_store(self):
        """A newly captured line still stores the Gmail id; only the rendered line is cleaned."""
        self.desk.run(log=lambda *a: None)
        p = self.desk.daily_path(self.desk.today())
        p.write_text(p.read_text().replace("## Capture\n", "## Capture\n- [ ] Capture this thread (Gmail 0123456789abcdef)\n", 1))
        self.desk.run(log=lambda *a: None)
        con = self.store.connect()
        texts = [r[0] for r in con.execute("SELECT text FROM actions")]
        self.assertIn("Capture this thread (Gmail 0123456789abcdef)", texts)
        block = self.desk.get_block(p.read_text(), "gtd-desk")
        vis = self._visible(block)
        self.assertIn("- [ ] Capture this thread <!--", block)
        self.assertNotIn("0123456789abcdef", vis)
        self.assertNotIn("Gmail", vis)


class Hygiene20261026(unittest.TestCase):
    def test_clean_title(self):
        from twin.util import clean_title
        self.assertEqual(clean_title("Jordan Taylor\nIT Support | Program Implementation Officer\n+91 9000000099"),
                         "Jordan Taylor IT Support - Program Implementation Officer")
        self.assertEqual(clean_title("Block 1 - interview slot "), "Block 1 - interview slot")
        t = clean_title("x [y] #z ^w " + "long " * 30)
        self.assertLessEqual(len(t), 60)
        for ch in "|[]#^\n":
            self.assertNotIn(ch, t)

    def test_actionable(self):
        from twin.email_adapter import actionable
        self.assertFalse(actionable("Bhejne ki zaroorat hai"))
        self.assertFalse(actionable("ok"))
        self.assertTrue(actionable("Attend MDM Installation on laptop"))

    def test_short_display_is_not_a_correction(self):
        from twin.desk import short
        t = "add Employee ID for 10 records in Darwinbox, including " + "someone.name123, " * 10
        s = short(t)
        self.assertLessEqual(len(s), 90); self.assertTrue(s.endswith("…"))
        self.assertEqual(short("short"), "short")


class StampSkipTests(unittest.TestCase):
    def test_write_note_skips_stamp_only_rewrite(self):
        import tempfile, twin.config as cfg
        from twin.util import write_note
        with tempfile.TemporaryDirectory() as d:
            old_v, old_d, old_w = cfg.VAULT, cfg.DAILY_DIR, cfg.WEEKLY_DIR
            try:
                cfg.VAULT = Path(d)
                cfg.DAILY_DIR = Path(d) / "2.journal/1.daily"
                cfg.WEEKLY_DIR = Path(d) / "2.journal/2.weekly"
                p = Path(d) / "1.field/people/RimaTest.md"
                p.parent.mkdir(parents=True, exist_ok=True)
                t1 = "# RimaTest\n\n<!-- gtd-people:start -->\n%% Rendered by gtd-twin 2026-11-30 12:00. Today: [[2026-11-30]], everything: [[All open]]. %%\n- [ ] Task A\n<!-- gtd-people:end -->\n"
                t2 = "# RimaTest\n\n<!-- gtd-people:start -->\n%% Rendered by gtd-twin 2026-11-30 12:15. Today: [[2026-11-30]], everything: [[All open]]. %%\n- [ ] Task A\n<!-- gtd-people:end -->\n"
                t3 = "# RimaTest\n\n<!-- gtd-people:start -->\n%% Rendered by gtd-twin 2026-11-30 12:30. Today: [[2026-11-30]], everything: [[All open]]. %%\n- [ ] Task B\n<!-- gtd-people:end -->\n"
                self.assertTrue(write_note(p, t1, log=lambda *a: None))
                mt1 = p.stat().st_mtime_ns
                self.assertFalse(write_note(p, t2, log=lambda *a: None))
                self.assertEqual(p.read_text(), t1)
                self.assertEqual(p.stat().st_mtime_ns, mt1)
                self.assertTrue(write_note(p, t3, log=lambda *a: None))
                self.assertIn("Task B", p.read_text())
            finally:
                cfg.VAULT, cfg.DAILY_DIR, cfg.WEEKLY_DIR = old_v, old_d, old_w

if __name__ == "__main__":
    unittest.main()
