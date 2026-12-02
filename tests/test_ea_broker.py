import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "ea_shadow"))
from broker import ActionBroker, STATE_BLOCKED_BUDGET, STATE_BLOCKED_PAUSE, STATE_DRY_RUN  # noqa: E402


class BrokerSafetyTests(unittest.TestCase):
    def test_pause_file_blocks_all_actions_with_1050(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "PAUSE").write_text("paused\n")
            b = ActionBroker(p, dry_run=False)
            res = b.propose("send_mail", {"to": "a@example.com"})
            self.assertEqual(res["state_code"], STATE_BLOCKED_PAUSE)

    def test_dry_run_logs_1010_without_live_mutation(self):
        with tempfile.TemporaryDirectory() as td:
            b = ActionBroker(Path(td), dry_run=True)
            res = b.propose("create_draft", {"subject": "Follow up"})
            self.assertEqual(res["state_code"], STATE_DRY_RUN)

    def test_token_ceiling_blocks_with_1060(self):
        with tempfile.TemporaryDirectory() as td:
            b = ActionBroker(Path(td), dry_run=False)
            code = b.record_llm_turn(tokens=9500)
            self.assertEqual(code, STATE_BLOCKED_BUDGET)
