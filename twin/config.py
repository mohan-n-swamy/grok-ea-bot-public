"""Paths, caps and switches. One place (F31, F32)."""
import os
import shutil
from pathlib import Path

HOME = Path.home()
VAULT = Path(os.environ.get("KNOWLEDGE_VAULT", HOME / "Obsidian/KnowledgeGarden"))
REPO = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("GTD_TWIN_DATA", HOME / ".local/share/gtd-twin"))
DB = DATA / "actions.db"
BACKUP = REPO / "backup"
BACKUP_DAYS = 14
LOCAL_BIN = HOME / ".local/bin"
GWS = os.environ.get("GTD_TWIN_GWS") or shutil.which("gws") or "/opt/homebrew/bin/gws"
SELF_EMAIL = os.environ.get("GTD_SELF_EMAIL", "operator@ops.example.org").lower()
TZ_NAME = os.environ.get("GTD_TWIN_TZ", "").strip()   # such as Europe/London; empty means this computer's own zone
OWNER = os.environ.get("GTD_OWNER_NAME", "").strip() or "Owner"   # the person the desk works for

DAILY_DIR = VAULT / "2.journal/1.daily"
WEEKLY_DIR = VAULT / "2.journal/2.weekly"
MEETINGS_DIR = VAULT / "1.field/meetings"
PEOPLE_DIR = VAULT / "1.field/people"
TEMPLATES = VAULT / "4.reference/templates"

# Never read or written by any part of the twin (9.restricted README fence, C-39 executive boundary).
EXCLUDED_PREFIXES = ("9.restricted/", "1.field/projects/work/Executive & Admin/Executive register/",
                     "4.reference/templates/", ".trash/", ".obsidian/")
SCAN_PREFIXES = ("1.field/meetings/", "1.field/projects/", "2.journal/1.daily/")

CAPS = {"next": 8, "owe": 5, "owed": 5, "clarify": 6, "meetings": 6, "chase": 3}   # C-59, C-67
BLOCK_MAX_LINES = 90        # C-34: hard total, chase drafts and Clarify extras included. 45 before 27 Nov 2026: each task now carries nested bullets (owner: scroll is fine, lack of clarity is not)
# Area (AOR) notes: key -> (vault-relative note, DR person note stem). Executive & Admin is fenced (never written).
AREAS = {
    "voc": ("1.field/projects/work/VOC/_VOC - QualityLead - dept note.md", "QualityLead"),
    "crm": ("1.field/projects/work/CRM/_CRM - AuditLead - dept note.md", "AuditLead"),
    "ld": ("1.field/projects/work/L&D/_L&D - TrainingLead - dept note.md", "TrainingLead"),
    "owner": ("1.field/projects/work/Owner/Goal Movement - Owner.md", None),
}
ALL_OPEN = VAULT / "-1.atlas/All open.md"   # PRD item 6: uncapped, refreshed each sync
HORIZON_OVERDUE_DAYS = 30   # C-84
STALE_DAYS = 7              # C-40
SWEEP_AFTER_HOURS = 24      # M13
EMAIL_MAX_PER_RUN = 40
DRY = os.environ.get("GTD_TWIN_DRY") == "1"
# Owner decision 2026-10-27: only the owner's EA writes the daily and weekly notes. gtd-twin still READS their ticks, but writes
# the rendered daily/weekly blocks to HANDOFF for the EA to paste. GTD_TWIN_JOURNAL_WRITES=1 restores direct writes.
JOURNAL_WRITES = os.environ.get("GTD_TWIN_JOURNAL_WRITES") == "1"
HANDOFF = DATA / "handoff"
# EA 23 Nov 2026: a failing run must reach the EA, not a macOS banner nobody sees on worker_node. Alerts are new notes in the
# EA bot-inbox (the unattended-job write path, AGENTS.md); never an edit to an existing note.
ALERT_DIR = Path(os.environ.get("GTD_TWIN_ALERT_DIR", HOME / "vaults/bot-inbox/KnowledgeGarden/ea"))
