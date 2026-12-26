"""A27 guard for capture digests: Open Brain must stay at zero phone numbers.

Runs the LIVE lean ingest selection (~/lean/bin/ob-mirror.py with the skip list read from ob-ingest-stripped)
on a fixture vault, plus the path-aware patch (ops/ob-capture-exclude.diff; applied to a copy when the live bin lacks it), and asserts that
(1) a capture note holding a fake number never reaches the mirror Open Brain reads, and
(2) any note that does reach it has zero numbers left (phone-strip, the second guard).
Run: python3 -m unittest tests/test_capture_ob_exclusion.py   (LEAN_BIN overrides ~/lean/bin)
"""
import json, os, re, shutil, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LEAN = Path(os.environ.get("LEAN_BIN", REPO / "ops/lean-bin"))
FAKE = "+91 90000 00000"
NOTE = f"---\nsource: whatsapp\ndate: 2026-11-16\nitems: 1\n---\n- 10:00 UTC · hello · Test Person {FAKE} · `wa/1`\n"


def live_skip():
    m = re.search(r"ob-mirror\.py \$HOME/vaults/KnowledgeGarden \S+ --skip (\S+)", (LEAN / "ob-ingest-stripped").read_text())
    return m.group(1)


def mirror(script, src, dst, skip):
    r = subprocess.run([sys.executable, str(script), str(src), str(dst), "--skip", skip], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return {str(p.relative_to(dst)) for p in Path(dst).rglob("*.md")}


def residue(path):
    return subprocess.run([sys.executable, str(LEAN / "phone-strip"), "--count", str(path)], capture_output=True).returncode


@unittest.skipUnless((LEAN / "ob-ingest-stripped").is_file(), "host-only: needs ~/lean/bin")
class CaptureExcludedFromOpenBrain(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.v = self.t / "vault"
        for rel in ("raw/captures/digest/2026-11-16-whatsapp.md", "0.inbox/capture/2026-11-16-whatsapp.md",
                    "0.capture/loose-note.md"):
            (self.v / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.v / rel).write_text(NOTE)

    def tearDown(self):
        shutil.rmtree(self.t)

    def test_live_ingest_skips_proposed_capture_dir(self):
        got = mirror(LEAN / "ob-mirror.py", self.v, self.t / "m1", live_skip())
        self.assertNotIn("raw/captures/digest/2026-11-16-whatsapp.md", got)

    def test_note_that_reaches_mirror_has_zero_numbers(self):
        got = mirror(LEAN / "ob-mirror.py", self.v, self.t / "m2", live_skip())
        self.assertIn("0.capture/loose-note.md", got)          # not skipped, so the strip guard must hold
        self.assertNotIn(FAKE, (self.t / "m2/0.capture/loose-note.md").read_text())
        self.assertEqual(residue(self.t / "m2"), 0)

    def test_staged_patch_skips_0_inbox_capture(self):
        lb = self.t / "lean-bin"; shutil.copytree(LEAN, lb, ignore=shutil.ignore_patterns("__pycache__"))
        if "rr = os.path.relpath(root, src)" not in (lb / "ob-mirror.py").read_text():   # live copy not patched yet
            r = subprocess.run(["patch", "-s", "-p1", "-d", str(lb), "-i", str(REPO / "ops/ob-capture-exclude.diff")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        skip = re.search(r"ob-mirror\.py \$HOME/vaults/KnowledgeGarden \S+ --skip (\S+)", (lb / "ob-ingest-stripped").read_text()).group(1)
        got = mirror(lb / "ob-mirror.py", self.v, self.t / "m3", skip)
        self.assertNotIn("0.inbox/capture/2026-11-16-whatsapp.md", got)
        self.assertNotIn("raw/captures/digest/2026-11-16-whatsapp.md", got)
        self.assertIn("0.capture/loose-note.md", got)          # path-aware: other folders are still ingested
        self.assertEqual(residue(self.t / "m3"), 0)


class DigestWritesOnlyCaptureDir(unittest.TestCase):
    def test_idempotent_and_confined(self):
        t = Path(tempfile.mkdtemp())
        try:
            data = t / "data"; data.mkdir(); vault = t / "vault"; vault.mkdir()
            con = sqlite3.connect(data / "actions.db")
            con.execute("CREATE TABLE source_items(source TEXT, native_id TEXT, ts TEXT, sender TEXT, subject TEXT, verdict TEXT, reason TEXT)")
            con.execute("CREATE TABLE meetings(event_id TEXT PRIMARY KEY, start TEXT, title TEXT, note_path TEXT, attendees TEXT)")
            con.execute("INSERT INTO source_items VALUES('gmail-work','abc123','2026-11-16T10:00:00+00:00','Asha',"
                        "'Budget from a.b@example.com','relevant','roster')")
            con.execute("INSERT INTO meetings VALUES('ev1','2026-11-16T11:00:00+00:00','WBR','x','[\"Asha\"]')")
            con.commit(); con.close()
            env = dict(os.environ, GTD_TWIN_DATA=str(data), KNOWLEDGE_VAULT=str(vault), GTD_TWIN_TZ="UTC")
            cmd = [sys.executable, str(REPO / "bin/gtd-capture-digest.py"), "--date", "2026-11-16"]
            for _ in range(2):
                subprocess.run(cmd, env=env, check=True, capture_output=True)
            files = sorted(str(p.relative_to(vault)) for p in vault.rglob("*") if p.is_file())
            self.assertEqual(files, ["raw/captures/digest/2026-11-16-calendar-work.md", "raw/captures/digest/2026-11-16-gmail-work.md"])
            g = (vault / files[1]).read_text()
            self.assertIn("items: 1", g); self.assertNotIn("@example.com", g); self.assertIn("`gmail-work/abc123`", g)
        finally:
            shutil.rmtree(t)


if __name__ == "__main__":
    unittest.main()
