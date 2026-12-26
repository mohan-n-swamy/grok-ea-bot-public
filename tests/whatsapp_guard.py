"""Keeps the WhatsApp reader read-only. CI runs this file, and test_assistant_whatsapp.py uses the same checks.

It fails if shipped code can send a chat message, if the library is not pinned to one exact version, or if a file that
queues messages to send comes back. The banned words are put together from pieces, because the whole repo is scanned.
Run: python3 tests/whatsapp_guard.py
"""
import json, os, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READER = "readers/whatsapp"
LIBRARY, VERSION = "@whiskeysockets/baileys", "7.0.0-rc14"
DEPENDENCIES = {LIBRARY: VERSION, "qrcode-terminal": "0.12.0"}
SKIP = {".git", "node_modules", "__pycache__", ".venv"}
SCRIPTS = (".js", ".mjs", ".cjs", ".ts", ".jsx", ".tsx")

SEND = re.compile("send" + r"Message\s*\(")                      # the receipt is called sendMessageAck, and that is allowed
# In the reader also the name alone, under which it could be called in another way, and the other ways to send or change.
WAYS = re.compile("send" + r"Message(?!Ack\b)|relay" + r"Message|sendNode|sendRawMessage|sendPresenceUpdate|sendReceipts?\b|readMessages"
                  r"|chatModify|requestPairingCode|\bquery\s*\(|=\s*sock\b"
                  r"|\bgroup[A-Z]\w*|updateProfile\w*|updateBlockStatus|rejectCall|sendPeerDataOperation" + "Message")
QUEUE = re.compile("out" + r"box|WA_SEND_ENABLED|WA_QUEUE_NOTE", re.I)
SOCK = re.compile(r"\bsock\s*(?:\?\.|\.|\[)\s*(\w*)")          # what is used of the connection, also as sock[...]
MEMBERS = {"ev", "ws", "end", "sendMessageAck"}
# The connection is only handed to the two functions of status-ack.js, and its web socket is only listened to.
BARE = re.compile(r"(?<!installStatusAck\()(?<!ackStatus\()\bsock\b(?!\s*(?:\?\.|\.|\[|=(?!=)))")
WS = re.compile(r"\bws\s*(?:\?\.|\.|\[)\s*(\w*)")
WS_MEMBERS = {"on", "eventNames"}
WS_HANDED_ON = re.compile(r"(?<!hasStatusListener\()\bsock\s*\??\.\s*ws\b(?!\s*\??\.)")
# The library makes a connection in one way only, and it is kept under the name that is watched here.
MAKE = re.compile(r"\bmakeWASocket\b|\bbaileys\s*(?:\?\.|\.)\s*default\b|\bbaileys\s*(?:\?\.)?\s*\[")
IMPORT = re.compile(r"""(?:\bfrom\s+|\bimport\s*\(?\s*|\brequire\s*\(\s*)(['"])([^'"]+)\1""")
IMPORTS = {"node:crypto", "node:fs", "node:os", "node:path", "node:url", "./heartbeat.js", "./status-ack.js", "./version.js", *DEPENDENCIES}
DYNAMIC = re.compile(r"\bimport\s*\((?!\s*(?:'[^'\\]*'|\"[^\"\\]*\")\s*\))|\brequire\s*\(|\bfetch\s*\(|\beval\s*\(|\bFunction\s*\(")


def _files(root):
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP]
        yield from (Path(folder) / name for name in files)


def code_faults(text):
    """Every way in this source of the reader to do more than read."""
    found = [m[0] for scan in (WAYS, QUEUE, DYNAMIC, BARE, WS_HANDED_ON) for m in scan.finditer(text)]
    found += [m[0] for m in WS.finditer(text) if m[1] not in WS_MEMBERS]
    found += [m[0] for m in MAKE.finditer(text) if not (re.search(r"\bsock = \Z", text[:m.start()]) and text.startswith("(", m.end()))]
    found += [m[0] for m in SOCK.finditer(text) if m[1] not in MEMBERS]
    return found + [f"import {m[2]}" for m in IMPORT.finditer(text) if m[2] not in IMPORTS]


def _bound(spec):
    """(major, minor, patch) of a range that is one ">=" and nothing else, or None."""
    m = re.fullmatch(r"\s*>=\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?\s*", str(spec))
    return tuple(int(n or 0) for n in m.groups()) if m else None


def _node(one):
    engines = one.get("engines")
    return engines.get("node") if isinstance(engines, dict) else None


def package_faults(package, lock):
    """The library must be one exact version, in both files, and nothing else may come along."""
    found = []
    if package.get("dependencies") != DEPENDENCIES:
        found.append(f"dependencies must be exactly {DEPENDENCIES}")
    found += [f"{key} is not allowed" for key in package if key.endswith("ependencies") and key != "dependencies"]
    found += [f"script {name}" for name in package.get("scripts", {}) if name not in ("start", "test")]
    packages = lock.get("packages", {})
    found += [f"the lock file has another {name}" for name, version in DEPENDENCIES.items()
              if packages.get(f"node_modules/{name}", {}).get("version") != version]
    if packages.get("", {}).get("dependencies") != DEPENDENCIES:
        found.append("the lock file is for other dependencies")
    found += [f"{name} is not from the npm registry with a hash" for name, one in packages.items()
              if name and not (str(one.get("resolved", "")).startswith("https://registry.npmjs.org/") and one.get("integrity"))]
    ours = _bound(_node(package))
    if ours is None:
        return found + ['engines.node must be one ">=" version']
    # A package with another kind of range is not judged here.
    found += [f"{name} needs Node {_node(one)}, more than engines.node in package.json" for name, one in packages.items()
              if name and (_bound(_node(one)) or ours) > ours]
    return found


def faults(root=ROOT):
    root = Path(root)
    found = []
    for path in _files(root):
        rel = path.relative_to(root).as_posix()
        if re.match("out" + r"box.*\.[cm]?[jt]sx?$", path.name, re.I):
            found.append(f"{rel}: a file that queues messages")
        text = path.read_text(encoding="utf-8", errors="ignore")
        found += [f"{rel}: {m[0]}" for m in SEND.finditer(text)]
        if rel.startswith(f"{READER}/") and path.suffix in SCRIPTS and not rel.startswith(f"{READER}/test/"):
            found += [f"{rel}: {fault}" for fault in code_faults(text)]
    try:
        package, lock = (json.loads((root / READER / name).read_text(encoding="utf-8")) for name in ("package.json", "package-lock.json"))
    except (OSError, ValueError) as err:
        return found + [f"{READER}: package.json or package-lock.json cannot be read ({type(err).__name__})"]
    return found + [f"{READER}: {fault}" for fault in package_faults(package, lock)]


if __name__ == "__main__":
    wrong = faults()
    print("\n".join(wrong) if wrong else "The WhatsApp reader can only read, and its library is pinned.")
    sys.exit(bool(wrong))
