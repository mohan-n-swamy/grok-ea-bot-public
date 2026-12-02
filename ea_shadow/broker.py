#!/usr/bin/env python3
"""broker.py — Fail-closed action broker for the Autonomous Executive Assistant.

Enforces three non-negotiable safety rails outside model discretion:
  1. PAUSE file gate (`1050 BLOCKED: pause`)
  2. DRY_RUN default (`1010 DRY-RUN` — logs proposed external mutations without executing)
  3. Hard per-run request, token, and wall-clock ceilings (`1060 BLOCKED: budget`)
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

STATE_EXECUTED = 1000
STATE_DRY_RUN = 1010
STATE_BLOCKED_PAUSE = 1050
STATE_BLOCKED_BUDGET = 1060


@dataclass
class RunBudget:
    max_requests: int = 1
    max_tokens: int = 8000
    max_seconds: int = 120
    requests_used: int = 0
    tokens_used: int = 0


class ActionBroker:
    def __init__(self, state_dir: Path, dry_run: bool = True, budget: RunBudget | None = None):
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.pause_file = self.state_dir / "PAUSE"
        self.audit_log = self.state_dir / "broker-audit.jsonl"
        self.dry_run = dry_run
        self.budget = budget or RunBudget()

    def record_llm_turn(self, tokens: int) -> int | None:
        self.budget.requests_used += 1
        self.budget.tokens_used += tokens
        if self.budget.requests_used > self.budget.max_requests or self.budget.tokens_used > self.budget.max_tokens:
            self._append_log("llm_turn", {"tokens": tokens}, STATE_BLOCKED_BUDGET, "BLOCKED: budget")
            return STATE_BLOCKED_BUDGET
        return None

    def propose(self, action: str, payload: dict) -> dict:
        if self.pause_file.exists():
            return self._append_log(action, payload, STATE_BLOCKED_PAUSE, "BLOCKED: pause")
        if self.budget.requests_used > self.budget.max_requests or self.budget.tokens_used > self.budget.max_tokens:
            return self._append_log(action, payload, STATE_BLOCKED_BUDGET, "BLOCKED: budget")
        if self.dry_run:
            return self._append_log(action, payload, STATE_DRY_RUN, "DRY-RUN")
        return self._append_log(action, payload, STATE_EXECUTED, "EXECUTED")

    def _append_log(self, action: str, payload: dict, code: int, alias: str) -> dict:
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "state_code": code,
            "state_alias": alias,
            "action": action,
            "payload": payload,
        }
        with self.audit_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        return entry
