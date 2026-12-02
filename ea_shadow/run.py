#!/usr/bin/env python3
"""Dormant EA preflight. Deliberately has no model, shell, note or action executor."""
from pathlib import Path
import sys


def blockers(root):
    reasons = []
    source = root / "SOURCE.md"
    if not source.is_file() or not source.stat().st_size:
        reasons.append("SOURCE.md missing or empty; export the cloud EA definition")
    # These are implementation gates, not switches that a SOURCE file can open.
    reasons.extend([
        "vault scope approved; sync and exclusions recorded in vault-sync/README.md",
        "cloud schedule not validated; timer not installed",
        "model-call and token/quota limits not implemented or verified",
        "read-only vault, append-only inbox and gateway-only tool boundary not implemented",
        "EA runtime not implemented; scaffold only",
    ])
    return reasons


def main():
    for reason in blockers(Path(__file__).resolve().parent):
        print("BLOCKED: " + reason, flush=True)
    return 78


if __name__ == "__main__":
    sys.exit(main())
