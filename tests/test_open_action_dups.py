"""Scanner attaches existing open rows instead of minting a new aid;
All open dedupes NORM-equal copies; hygiene dry-runs and supersedes later copies.
Temp vault + temp DB only. Run: python3 -m unittest tests.test_open_action_dups -v
"""
import importlib, os, sqlite3, shutil, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class OpenActionDups(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        v = self.tmp / "vault"
        for d in ["2.journal/1.daily", "1.field/meetings", "1.field/people",
                  "1.field/projects/p", "4.reference/templates", "9.restricted"]:
            (v / d).mkdir(parents=True)
        (v / "4.reference/templates/Daily.md").write_text(
            '---\ntype: daily\n---\n# day\n\n<!-- gtd-desk:start -->\n<!-- gtd-desk:end -->\n\n## Capture\n- [ ] \n')
        (v / "1.field/people/Ravi Kumar.md").write_text('---\ntype: person\n---\n# Ravi Kumar\n')
        os.environ.update(KNOWLEDGE_VAULT=str(v), GTD_TWIN_DATA=str(self.tmp / "data"),
                          GTD_TWIN_ALERT_DIR=str(self.tmp / "bot-inbox-ea"), GTD_TWIN_TZ="UTC")
        os.environ.pop("GTD_TWIN_DRY", None)
        os.environ["GTD_TWIN_JOURNAL_WRITES"] = "1"
        sys.path.insert(0, str(ROOT))
        import twin.config, twin.people, twin.util, twin.store, twin.scanner, twin.desk, twin.surfaces, twin.hygiene
        for m in (twin.config, twin.util, twin.people, twin.store, twin.scanner, twin.desk, twin.surfaces, twin.hygiene):
            importlib.reload(m)
        twin.people._cache = None
        self.v, self.store, self.scanner, self.desk = v, twin.store, twin.scanner, twin.desk

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_scanner_attaches_existing_open_instead_of_minting(self):
        con = self.store.connect()
        aid, _ = self.store.add_action(con, "Send KY the store and ServiceHub openings file", "mine", "capture")
        con.commit()
        self.scanner.run(con, log=lambda *a: None)  # inventory + no new capture
        f = self.v / "1.field/meetings/20261002 - Later.md"
        f.write_text("# Later\n- [ ] ⚠ Send KY the store and ServiceHub openings file ]] #task\n")
        st = self.scanner.run(con, log=lambda *a: None)
        rows = [a for a in self.store.open_actions(con, ("active", "inactive", "suspended", "provisional"))
                if "openings file" in (a["text"] or "")]
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]["aid"], aid)
        self.assertIn("^" + aid, f.read_text())
        self.assertGreaterEqual(st.get("attached", 0), 1)
        self.assertEqual(st.get("captured", 0), 0)

    def test_scanner_still_captures_a_new_distinct_task(self):
        con = self.store.connect()
        self.scanner.run(con, log=lambda *a: None)
        f = self.v / "1.field/meetings/20261003 - New.md"
        f.write_text("# New\n- [ ] Book the Monday cab #task\n")
        st = self.scanner.run(con, log=lambda *a: None)
        self.assertEqual(st.get("captured"), 1)
        rows = self.store.open_actions(con, ("active",))
        self.assertEqual(len(rows), 1)
        self.assertIn("Book the Monday cab", rows[0]["text"])
        self.assertIn("^" + rows[0]["aid"], f.read_text())

    def test_render_all_open_dedupes_norm_equal_copies(self):
        con = self.store.connect()
        a1, _ = self.store.add_action(con, "Send KY the store and ServiceHub openings file", "mine", "capture")
        a2, _ = self.store.add_action(con, "⚠ Send KY the store and ServiceHub openings file ]]", "mine", "note",
                                      source_ref="2.journal/1.daily/2026-10-28.md:abc")
        a3, _ = self.store.add_action(con, "⚠ Send KY the store and ServiceHub openings file ]]", "mine", "note",
                                      source_ref="2.journal/1.daily/2026-10-29.md:def")
        # a different person must stay a separate row
        a4, _ = self.store.add_action(con, "Send KY the store and ServiceHub openings file", "owe", "capture",
                                      person="Ravi Kumar")
        con.commit()
        text = self.desk.render_all_open(con)
        # one next-action bullet for the three mine copies; I owe keeps the Ravi row
        self.assertIn("### Next actions (1)", text)
        self.assertIn("### I owe (1)", text)
        self.assertEqual(text.count("Send KY the store and ServiceHub openings file"), 2)  # one mine, one owe
        self.assertIn(a1, text)
        self.assertIn(a2, text)  # hidden dups field
        self.assertIn(a3, text)
        self.assertIn(a4, text)

    def test_hygiene_dry_run_leaves_store_untouched(self):
        import subprocess
        db = self.tmp / "data" / "actions.db"
        con = self.store.connect()
        self.store.add_action(con, "Send KY the store and ServiceHub openings file", "mine", "capture")
        self.store.add_action(con, "⚠ Send KY the store and ServiceHub openings file ]]", "mine", "note",
                              source_ref="daily:28")
        con.commit(); con.close()
        r = subprocess.run([sys.executable, str(ROOT / "bin/supersede-open-duplicates.py"), "--db", str(db)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("DRY-RUN", r.stdout)
        self.assertIn("later copies to supersede: 1", r.stdout)
        con = sqlite3.connect(db)
        n = con.execute("SELECT COUNT(*) FROM actions WHERE status='active'").fetchone()[0]
        s = con.execute("SELECT COUNT(*) FROM actions WHERE status='superseded'").fetchone()[0]
        con.close()
        self.assertEqual(n, 2)
        self.assertEqual(s, 0)

    def test_hygiene_apply_supersedes_later_keeps_earliest(self):
        import subprocess
        db = self.tmp / "data" / "actions.db"
        con = self.store.connect()
        keep, _ = self.store.add_action(con, "Send KY the store and ServiceHub openings file", "mine", "capture")
        later, _ = self.store.add_action(con, "⚠ Send KY the store and ServiceHub openings file ]]", "mine", "note",
                                         source_ref="daily:28")
        con.commit(); con.close()
        r = subprocess.run([sys.executable, str(ROOT / "bin/supersede-open-duplicates.py"),
                            "--db", str(db), "--apply"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("applied: superseded 1", r.stdout)
        con = sqlite3.connect(db)
        con.row_factory = sqlite3.Row
        a = {r["aid"]: r for r in con.execute("SELECT aid, status, resolution FROM actions")}
        con.close()
        self.assertEqual(a[keep]["status"], "active")
        self.assertEqual(a[later]["status"], "superseded")
        self.assertEqual(a[later]["resolution"], f"merged:{keep}")

    def test_hygiene_refuses_apply_on_missing_db(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "bin/supersede-open-duplicates.py"),
                            "--db", str(self.tmp / "nope.db")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
