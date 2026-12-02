# Staged: keep capture digests out of Open Brain (A27, zero phone numbers)

~/lean/bin is not a git repo, so this diff is staged here and NOT applied. Apply on worker_node with:

    patch -p1 -d ~/lean/bin -i ops/ob-capture-exclude.diff

It makes ob-mirror's --skip path-aware (an entry with a slash is a path under the root) and adds
`0.inbox/capture` and `raw/captures/digest` to the KnowledgeGarden skip list in ob-ingest-stripped. The proposed home,
raw/captures/digest, is already skipped by the existing `raw` entry, so the patch only matters if the EA picks
0.inbox/capture. The second guard already exists: ob-mirror strips every note through phone-strip and
ob-ingest-stripped refuses to ingest when phone-strip --count finds any residue.
Test: python3 -m unittest tests/test_capture_ob_exclusion.py
