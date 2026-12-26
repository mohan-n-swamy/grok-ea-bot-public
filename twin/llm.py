"""Extraction model: Apple Foundation Models (fm CLI) on the Mac mini over ssh (owner decision 2026-10-25).

Same route as mcp-brain-router's apple-fm tier: ssh BatchMode to host `mini` (override GTD_TWIN_FM_HOST),
`fm respond --no-stream`, task in --instructions, prompt on stdin. Returns None on any failure so the caller
falls back to a rule suggestion and retries next run. No API key, no network service beyond ssh.
"""
import json, os, re, shlex, socket, subprocess, time, urllib.parse, urllib.request
from . import config

HOST = os.environ.get("GTD_TWIN_FM_HOST", "mini")
TIMEOUT_S = 60
MAX_PROMPT_CHARS = 9000            # fm's on-device context is small; the body is trimmed first
INSTRUCTIONS = ("You extract commitments from one email. Use only the text you are given. "
                "Reply with one JSON object and nothing else.")
LAST_ERROR = None
# Fallback (EA go 16 Nov 2026): when fm on the mini is unreachable, a small instruct model on this host's
# own ollama. Same redacted prompt, same JSON shape check. Off unless GTD_TWIN_OLLAMA_FALLBACK=1. The URL must point
# at an address of THIS host (loopback or a local interface), so mail text never leaves the machine.
FALLBACK = os.environ.get("GTD_TWIN_OLLAMA_FALLBACK") == "1"
OLLAMA_URL = os.environ.get("GTD_TWIN_OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.environ.get("GTD_TWIN_OLLAMA_MODEL", "qwen2.5:3b-instruct")
OLLAMA_TIMEOUT_S = int(os.environ.get("GTD_TWIN_OLLAMA_TIMEOUT", "120"))
# Owner decision 23 Nov 2026: everything that runs continuously runs on worker_node. GTD_TWIN_LLM_BACKEND=ollama
# makes this host's model the primary (no fm probe, no ssh to the mini); default "fm" keeps fm first, fallback optional.
BACKEND = os.environ.get("GTD_TWIN_LLM_BACKEND", "fm")
# Threads must match the container's CPU share: the default runner on worker_node-inference (2 CPUs) oversubscribed and
# ran at ~11.7 s/token; num_thread=2 measured ~16 token/s (23 Nov 2026). keep_alive keeps the runner warm between runs.
OLLAMA_THREADS = int(os.environ.get("GTD_TWIN_OLLAMA_THREADS", "2"))
OLLAMA_KEEP_ALIVE = os.environ.get("GTD_TWIN_OLLAMA_KEEP_ALIVE", "30m")
OLLAMA_NUM_PREDICT = int(os.environ.get("GTD_TWIN_OLLAMA_NUM_PREDICT", "400"))
PROBE_S = 3
_FM_UP = None                      # probed once per process
USED = {}                          # model label -> {"calls", "ok", "ms", "lat": [ms, ...]}; the email heartbeat records it

def generate(prompt, json_mode=False, **_ignored):
    """json_mode: the reply must parse as a JSON object; one retry with a stricter note, else None."""
    import json
    for attempt in (prompt, prompt + "\n\nYour reply must be strictly valid JSON: double-quoted keys and strings, commas between items, no comments."):
        out = _call(attempt)
        if out is None or not json_mode:
            return out
        try:
            obj = json.loads(out[out.find("{"): out.rfind("}") + 1])
        except ValueError as e:
            globals()["LAST_ERROR"] = f"bad JSON: {e}"; continue
        err = shape_error(obj)
        if err is None:
            return out
        globals()["LAST_ERROR"] = f"bad shape: {err}"
    return None

def shape_error(obj):
    """None if obj is a valid extraction: {"actions": [ {text: non-empty str, direction: owe|owed, ...}, ... ]}.
    An empty list is valid (nothing to extract); anything else is malformed and the message is held."""
    if not isinstance(obj, dict) or not isinstance(obj.get("actions"), list):
        return "no actions list"
    for a in obj["actions"]:
        if not isinstance(a, dict) or not isinstance(a.get("text"), str) or not a["text"].strip():
            return "entry without text"
        if re.search(r"VERB-first|max 15 words|counterparty name", a["text"], re.I):
            return "entry text is the prompt placeholder"
        if junk_text(a["text"]):
            return "entry text is junk"
        if a.get("direction") not in ("owe", "owed"):
            return "entry direction not owe/owed"
    return None

JUNK = re.compile(r"^\W*(none|n/?a|null|nil|nothing|no action|-|tbd|unknown)\W*$", re.I)

def junk_text(t):
    """Text that is not a usable next action: None/N/A-style, under 3 words, or a third-person rule about the owner ("Owner must ...")."""
    t = (t or "").strip()
    return bool(JUNK.match(t) or len(re.findall(r"[A-Za-z0-9\u0900-\u097F]+", t)) < 3 or re.match(re.escape(config.OWNER) + r"(?!\w)", t, re.I))

def _fm_reachable():
    """Short TCP connect to the ssh endpoint of HOST (from `ssh -G`), once per process."""
    global _FM_UP
    if _FM_UP is None:
        try:
            g = subprocess.run(["/usr/bin/ssh", "-G", HOST], capture_output=True, text=True, timeout=5).stdout
            kv = dict(l.split(" ", 1) for l in g.splitlines() if " " in l)
            socket.create_connection((kv.get("hostname", HOST), int(kv.get("port", "22"))), timeout=PROBE_S).close()
            _FM_UP = True
        except Exception:
            _FM_UP = False
    return _FM_UP


_OLLAMA_UP = None

def _ollama_reachable():
    """GET /api/tags on the local model host, once per process (2 s)."""
    global _OLLAMA_UP
    if _OLLAMA_UP is None:
        try:
            with urllib.request.urlopen(OLLAMA_URL.rstrip("/") + "/api/tags", timeout=2) as r:
                _OLLAMA_UP = r.status == 200 and _local_host(OLLAMA_URL)
        except Exception:
            _OLLAMA_UP = False
    return _OLLAMA_UP


def available():
    """True when the configured model path answers."""
    if BACKEND == "ollama":
        return _ollama_reachable()
    return _fm_reachable() or (FALLBACK and _ollama_reachable())


def describe():
    """Backend in one line for alerts: no secrets, only names."""
    if BACKEND == "ollama":
        return f"local {OLLAMA_MODEL} at {OLLAMA_URL} (num_thread {OLLAMA_THREADS})"
    return f"fm via ssh host {HOST}" + (f", fallback {OLLAMA_MODEL} at {OLLAMA_URL}" if FALLBACK else ", fallback off")


def _local_host(url):
    """True only when the URL's host is an address of this machine (bind succeeds only for local addresses)."""
    host = urllib.parse.urlsplit(url).hostname or ""
    try:
        for fam, _, _, _, addr in socket.getaddrinfo(host, None):
            with socket.socket(fam, socket.SOCK_STREAM) as s:
                s.bind((addr[0], 0))
        return True
    except OSError:
        return False


def _note(label, ok, ms):
    u = USED.setdefault(label, {"calls": 0, "ok": 0, "ms": 0, "lat": []})
    u["calls"] += 1; u["ok"] += bool(ok); u["ms"] += int(ms); u["lat"].append(int(ms))


def latency(label):
    """{"n", "p50_ms", "p90_ms", "max_ms"} for one model label this process."""
    lat = sorted(USED.get(label, {}).get("lat", []))
    if not lat:
        return {"n": 0}
    pick = lambda q: lat[min(len(lat) - 1, int(q * len(lat)))]
    return {"n": len(lat), "p50_ms": pick(0.5), "p90_ms": pick(0.9), "max_ms": lat[-1]}


def _call(prompt):
    if BACKEND == "ollama":
        return _call_ollama(prompt)
    if _fm_reachable():
        return _call_fm(prompt)
    if FALLBACK:
        return _call_ollama(prompt)
    global LAST_ERROR
    LAST_ERROR = f"fm host {HOST} unreachable (connect probe {PROBE_S}s); fallback off"
    return None


def _call_ollama(prompt):
    global LAST_ERROR
    LAST_ERROR = None
    if not _local_host(OLLAMA_URL):
        LAST_ERROR = "ollama url is not on this host; refused"; return None
    body = {"model": OLLAMA_MODEL, "system": INSTRUCTIONS, "prompt": prompt[:MAX_PROMPT_CHARS], "format": "json",
            "stream": False, "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": {"temperature": 0.1, "num_predict": OLLAMA_NUM_PREDICT, "num_ctx": 4096, "num_thread": OLLAMA_THREADS}}
    t0 = time.monotonic()
    try:
        req = urllib.request.Request(OLLAMA_URL.rstrip("/") + "/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=OLLAMA_TIMEOUT_S) as r:
            out = (json.loads(r.read()).get("response") or "").strip()
    except Exception as e:
        _note("ollama:" + OLLAMA_MODEL, False, (time.monotonic() - t0) * 1000)
        LAST_ERROR = f"ollama {type(e).__name__}"; return None
    _note("ollama:" + OLLAMA_MODEL, bool(out), (time.monotonic() - t0) * 1000)
    if not out:
        LAST_ERROR = "ollama empty reply"; return None
    return re.sub(r"^```(?:json)?\s*|\s*```$", "", out)


def _call_fm(prompt):
    global LAST_ERROR
    LAST_ERROR = None
    if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", HOST):
        LAST_ERROR = "bad host"; return None
    argv = ["/usr/bin/ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", HOST,
            "fm respond --no-stream --instructions " + shlex.quote(INSTRUCTIONS)]
    t0 = time.monotonic()
    try:
        r = subprocess.run(argv, input=prompt[:MAX_PROMPT_CHARS], capture_output=True, text=True, timeout=TIMEOUT_S)
    except Exception as e:
        _note("fm", False, (time.monotonic() - t0) * 1000)
        LAST_ERROR = type(e).__name__; return None
    out = (r.stdout or "").strip()
    _note("fm", r.returncode == 0 and bool(out), (time.monotonic() - t0) * 1000)
    if r.returncode != 0 or not out:
        LAST_ERROR = f"rc {r.returncode}: {(r.stderr or '').strip()[:120]}"; return None
    out = re.sub(r"^```(?:json)?\s*|\s*```$", "", out)
    return out
