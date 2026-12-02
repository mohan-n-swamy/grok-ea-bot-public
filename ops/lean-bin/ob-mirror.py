#!/usr/bin/env python3
"""ob-mirror (P2/R7): phone-stripped mirror of one ingest root, so Open Brain only ever reads stripped text.
  ob-mirror.py SRC DST [--skip a,b,...]
Copies every .md under SRC (skipped folders never copied: 9.restricted etc.) through phone-strip's strip() into DST,
keeping the source mtime (the importer's --after window and date fallback read mtime). Unchanged files (same mtime
+ size of source recorded in DST/.ob-mirror.json) are skipped. A mirror file whose source is gone is moved to
DST/../.removed/<date>/ (never deleted). Prints counts only, never content. Exit 0 ok, 2 error."""
import os, sys, json, time, shutil, importlib.machinery, importlib.util, argparse
L = os.path.dirname(os.path.abspath(__file__))
ld = importlib.machinery.SourceFileLoader("phone_strip", os.path.join(L, "phone-strip"))
spec = importlib.util.spec_from_loader("phone_strip", ld); ps = importlib.util.module_from_spec(spec); ld.exec_module(ps)
ap = argparse.ArgumentParser(); ap.add_argument("src"); ap.add_argument("dst"); ap.add_argument("--skip", default="")
a = ap.parse_args()
src, dst = os.path.realpath(a.src), os.path.abspath(a.dst)
skip = {s for s in a.skip.split(",") if s} | {".git", ".obsidian", ".trash"}
os.makedirs(dst, mode=0o700, exist_ok=True)
idxp = os.path.join(dst, ".ob-mirror.json")
try: idx = json.load(open(idxp))
except Exception: idx = {}
seen, wrote, same, keys, nums = set(), 0, 0, 0, 0
for root, dirs, files in os.walk(src):
    rr = os.path.relpath(root, src)  # a skip entry with a slash is a path under SRC (0.inbox/capture), else a folder name
    dirs[:] = [d for d in dirs if d not in skip and os.path.normpath(os.path.join(rr, d)) not in skip]
    for f in files:
        if not f.endswith(".md"): continue
        sp = os.path.join(root, f); rel = os.path.relpath(sp, src); seen.add(rel)
        try: st = os.stat(sp)
        except OSError: continue
        sig = [st.st_mtime, st.st_size]; dp = os.path.join(dst, rel)
        if idx.get(rel) == sig and os.path.exists(dp): same += 1; continue
        with open(sp, encoding="utf-8", errors="replace") as fh: text = fh.read()
        r = ps.strip(text); out, k, n = (r[0], r[1], r[2]) if isinstance(r, tuple) else (r, 0, 0)
        keys += k; nums += n
        os.makedirs(os.path.dirname(dp), mode=0o700, exist_ok=True)
        tmp = dp + ".ob-tmp"
        with open(tmp, "w", encoding="utf-8") as fh: fh.write(out)
        os.utime(tmp, (st.st_atime, st.st_mtime)); os.replace(tmp, dp); idx[rel] = sig; wrote += 1
moved = 0
for rel in sorted(set(idx) - seen):
    dp = os.path.join(dst, rel)
    if os.path.exists(dp):
        q = os.path.join(os.path.dirname(dst), ".removed", time.strftime("%F"), os.path.basename(dst), rel)
        os.makedirs(os.path.dirname(q), mode=0o700, exist_ok=True); shutil.move(dp, q); moved += 1
    idx.pop(rel, None)
t = idxp + ".tmp"; json.dump(idx, open(t, "w")); os.replace(t, idxp)
print(f"ob-mirror {os.path.basename(dst)}: files={len(seen)} written={wrote} unchanged={same} removed_to_archive={moved} stripped_keys={keys} stripped_numbers={nums}")
