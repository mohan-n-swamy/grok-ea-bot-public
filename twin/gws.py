"""Google Workspace CLI wrapper. Errors are loud (C-41): an API error never looks like an empty result."""
import json, os, subprocess
from . import config

class GwsError(RuntimeError):
    pass

def call(account, args, timeout=90):
    env = dict(os.environ, HOME=str(config.HOME / ".gws" / account), GOOGLE_WORKSPACE_CLI_KEYRING_BACKEND="file")
    try:
        r = subprocess.run([config.GWS] + args, env=env, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise GwsError(f"[{account}] timeout on {args[:3]}")
    lines = r.stdout.splitlines()
    start = next((i for i, l in enumerate(lines) if l.strip().startswith("{")), -1)
    data = None
    if start >= 0:
        try:
            data = json.loads("\n".join(lines[start:]))
        except json.JSONDecodeError:
            data = None
    if isinstance(data, dict) and "error" in data:
        raise GwsError(f"[{account}] {args[:3]} -> {str(data['error'])[:300]}")
    if r.returncode != 0 or data is None:
        raise GwsError(f"[{account}] {args[:3]} rc={r.returncode} {r.stderr.strip()[:200]!r}")
    return data
