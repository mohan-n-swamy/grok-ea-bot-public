#!/usr/bin/env python3
"""ea-demo.py — Zero-credential local simulation of the Autonomous EA & GTD Operating Loop."""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "ea_shadow"))
from broker import ActionBroker, RunBudget  # noqa: E402

SAMPLE_THREADS = [
    {"id": "th-101", "from": "vendor@supply.example.com", "subject": "Equipment delivery ETA confirmation", "needs_reply": True, "due": "2026-12-03"},
    {"id": "th-102", "from": "digest@news.example.com", "subject": "Weekly Industry Digest", "needs_reply": False, "due": None},
]

with tempfile.TemporaryDirectory() as td:
    broker = ActionBroker(Path(td), dry_run=True, budget=RunBudget(max_requests=1, max_tokens=8000))
    broker.record_llm_turn(tokens=1420)
    results = []
    for th in SAMPLE_THREADS:
        if th["needs_reply"]:
            results.append(broker.propose("stage_gmail_draft_and_matter", {"thread_id": th["id"], "status": "action_needed", "due": th["due"]}))
        else:
            results.append(broker.propose("classify_fyi_matter", {"thread_id": th["id"], "status": "fyi"}))
    print(json.dumps({"mode": "shadow-dry-run", "processed_threads": len(SAMPLE_THREADS), "audit_entries": results}, indent=2))
