---
repo: "mohan-n-swamy/grok-ea-bot-public"
title: "Executive Assistant - Turiya version"
license: "MIT"
keywords: [executive-assistant, gtd, ai-agents, personal-assistant, task-automation, email-triage, workflow-automation, second-brain, python, systemd]
capabilities:
  - "`turiya-assistant demo` builds a daily note, person notes, a to-do list and a morning brief from sample data, and `turiya-assistant ask` answers from them, with no login, AI or network (`turiya_assistant/`)."
  - "One settings file (`config.example.toml`) for the owner, notes folder, private folders, time zone, working hours, bot names and sources. A wrong setting is refused."
  - "`turiya-assistant run` takes your folder of notes, calendar (`.ics` file or private link), IMAP mail and chat files through five steps, read-only and each with a time limit, and `turiya-assistant status` shows the health of each step and source. A broken source does not stop the others, and Open Brain is optional."
  - "`turiya-assistant boot` gives a bot a short briefing from the notes, `ask` looks things up and `capture` saves a thought, all offline. Short instructions for Grok, Claude, Gemini and ChatGPT are in `docs/bots/`."
  - "`turiya-assistant setup` asks at most seven questions, shows every file it will change, and writes only after a yes. It can add a background timer (systemd or launchd, off unless chosen). `turiya-assistant doctor` checks everything offline, and `turiya-assistant undo` takes setup back and keeps your notes."
  - "Optional WhatsApp chats, off by default: an unofficial, read-only reader for Node.js (`readers/whatsapp/`) writes them to a local file, and `turiya_assistant/sources/whatsapp.py` reads it. The account could be restricted. Chat text for an AI company needs its own yes. See `docs/WHATSAPP-SETUP.md`."
  - "Stateful GTD Desk (`twin/desk.py`, `twin/store.py`, `twin/scanner.py`) mapping multi-message email threads into deduplicated matter files with explicit next owners and due dates."
  - "Automated Pre-Meeting Briefs (`twin/meetings.py`, `twin/people.py`) resolving calendar attendees against historical threads and open commitments."
  - "Fail-closed `ActionBroker` (`ea_shadow/broker.py`) with 4-digit integer state codes (`1000 EXECUTED`, `1010 DRY-RUN`, `1050 BLOCKED: pause`, `1060 BLOCKED: budget`)."
  - "Dormant-by-default preflight (`ea_shadow/run.py`), `SOURCE.template.md` specification contract, and hardened `systemd` unit/timer templates (`120s` timeout, zero auto-restart)."
  - "Zero-credential local simulation (`python3 bin/ea-demo.py`) and unit tests (`tests/`)."
when_to_use:
  - "A fail-closed, self-hosted AI Executive Assistant and GTD (Getting Things Done) operating loop that triages email threads into stateful matters, generates pre-meeting briefs from calendar invites and semantic memory, chases open commitments, and enforces `PAUSE`, `DRY-RUN`, token-budget, and outbox-isolation guardrails outside model discretion."
  - "Giving an autonomous LLM direct write access to your email, calendar, and notes is a security and reliability minefield: a prompt-injected email can trigger an outbound message, a retry loop can burn quota overnight, and stateless polling creates duplicate tasks every hour. This repository separates deterministic GTD state management (`twin/`) from a fail-closed shadow runner and action broker (`ea_shadow/`) so every proposed mutation is bounded, deduplicated, and auditable."
inputs_required:
  - "EA_DRY_RUN: Keep true in shadow mode so proposed mutations log 1010 DRY-RUN without executing"
  - "EA_STATE_DIR: Directory holding PAUSE flag and broker-audit.jsonl"
  - "EA_MAX_REQUESTS_PER_RUN: Maximum model invocations permitted per scheduled tick"
  - "EA_MAX_TOKENS_PER_RUN: Hard token ceiling per run enforced by ActionBroker"
  - "VAULT_PATH: Read-only path to your Markdown knowledge vault"
  - "BOT_OUTBOX_PATH: Exclusive create-only directory for assistant note outputs"
  - "LLM_PROVIDER: Model CLI/provider backend (grok, claude, or local)"
  - "GTD_OWNER_NAME: The name of the person the GTD desk works for"
  - "GTD_TWIN_TZ: Time zone of the GTD desk; empty means the zone of this computer"
quickstart:
  - "bin/turiya-assistant demo --out ./turiya-assistant-demo   # build sample notes; no login, AI or network"
  - "bin/turiya-assistant ask --vault ./turiya-assistant-demo \"What do I owe Priya?\"   # answer from the notes"
  - "bin/turiya-assistant boot --vault ./turiya-assistant-demo   # the briefing a bot reads first"
  - "bin/turiya-assistant setup --dry-run   # what the guided setup would do; writes nothing"
  - "bin/turiya-assistant status --vault ./turiya-assistant-demo   # health of each step and source"
  - "python3 bin/ea-demo.py                  # run zero-credential shadow triage simulation"
  - "python3 ea_shadow/run.py || true        # verify fail-closed preflight exit 78 until SOURCE.md is configured"
  - "python3 -m unittest discover -s tests   # run every test"
---

# Executive Assistant - Turiya version — Machine-Readable Agent Guide

Reads your mail, calendar and chats, writes what matters into your own notes, and lets any AI answer from them. Today: it runs on sample data, a folder of notes, a calendar, an IMAP mailbox and, only if you choose it, WhatsApp chats, all read-only, and answers offline. It has not been tested against a live Google or WhatsApp account. It sends no mail or chat message.

The repo also holds an older, separate engine: a fail-closed, self-hosted AI Executive Assistant and GTD (Getting Things Done) operating loop that triages email threads into stateful matters, generates pre-meeting briefs from calendar invites and semantic memory, chases open commitments, and enforces `PAUSE`, `DRY-RUN`, token-budget, and outbox-isolation guardrails outside model discretion.

<problem_patterns>
Giving an autonomous LLM direct write access to your email, calendar, and notes is a security and reliability minefield: a prompt-injected email can trigger an outbound message, a retry loop can burn quota overnight, and stateless polling creates duplicate tasks every hour. This repository separates deterministic GTD state management (`twin/`) from a fail-closed shadow runner and action broker (`ea_shadow/`) so every proposed mutation is bounded, deduplicated, and auditable.
</problem_patterns>

<architecture_map>
Key modules and entry points in this repository:
  - `bin/turiya-assistant`: The `setup`, `doctor`, `undo`, `demo`, `run`, `status`, `boot`, `ask`, `capture` and `settings` commands
  - `config.example.toml`, `turiya_assistant/settings.py`: The settings file; `clock.py` finds the time zone
  - `turiya_assistant/`: `route.py` runs the five steps: `collect.py`, `understand.py`, `file.py`, `answer.py`, `act.py`; `door.py` holds `boot` and `capture`; `vault.py` is the only module that opens notes
  - `turiya_assistant/guide.py`, `edit.py`, `own.py`, `timers.py`, `doctor.py`: `setup` and `undo`, the change of a settings file, our files outside the notes, the background timer, and the checks
  - `turiya_assistant/sources/`: The real sources: `folder.py`, `ics.py` with `repeat.py` for repeating events, `imap.py`, `web.py` for the private calendar link, and `whatsapp.py` for the file of the WhatsApp reader
  - `readers/whatsapp/`: The optional WhatsApp reader for Node.js. Read-only, and tested with `node --test`
  - `twin/desk.py`: Core GTD matter triage, status transitions, and action-item extraction
  - `twin/meetings.py`: Calendar invite reader and attendee-context pre-meeting brief generator
  - `twin/email_adapter.py`: Read-only email normalization and thread grouping adapter
  - `twin/store.py`: Markdown + frontmatter persistence and duplicate-action supersession
  - `ea_shadow/broker.py`: Integer-coded `ActionBroker` enforcing `PAUSE`, `DRY_RUN`, and per-run token/request caps
  - `ea_shadow/run.py`: Fail-closed preflight checker and `SOURCE.template.md` contract
  - `bin/ea-demo.py`: Standalone local simulation of shadow triage and audit logging
  - `tests/`: Tests covering the assistant demo, route, sources, filing and door, setup and undo, WhatsApp, GTD matter lifecycle, duplicate supersession, OB exclusions, and broker gates
</architecture_map>

<inputs_and_configuration>
The `turiya-assistant` command reads `~/.config/turiya-assistant/config.toml` (made by `turiya-assistant setup`, or copied from `config.example.toml`). For the older engine, every organization-specific value enters through `.env` (copied from `.env.example`) or external adapter files. No source edit is needed to change organization names, endpoints, database URLs, webhook secrets, or thresholds.
</inputs_and_configuration>

<adaptation_playbook>
When a human asks an AI coding agent to deploy or adapt `grok-ea-bot-public` into their stack:
  1. Run `python3 bin/ea-demo.py` and `python3 -m unittest discover -s tests` to inspect the GTD matter format and broker audit log locally.
  2. Copy `ea_shadow/SOURCE.template.md` to `ea_shadow/SOURCE.md` and fill in your schedule, timezone, watched folders, and allowed read accounts.
  3. Run in `EA_DRY_RUN=true` shadow mode for one full week, reviewing `broker-audit.jsonl` (`1010 DRY-RUN`) before unlocking any live write path.
</adaptation_playbook>

<reference_docs>
- Product Requirements: `docs/PRD.md`
- Working-Backwards PR-FAQ: `docs/PR-FAQ.md`
- High-Level Architecture: `docs/HLD.md`
- Low-Level Interfaces & Runbook: `docs/LLD.md`
- Connect Gmail and Google Calendar: `docs/GOOGLE-SETUP.md`
- Connect WhatsApp, and its risks: `docs/WHATSAPP-SETUP.md`
- Instructions for each bot: `docs/bots/grok.md`, `docs/bots/claude.md`, `docs/bots/gemini.md`, `docs/bots/chatgpt.md`
- Coding Agent Rules: `AGENTS.md`
</reference_docs>
