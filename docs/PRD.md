# Product Requirements Document — Autonomous Executive Assistant & GTD Operating Loop

A fail-closed, self-hosted AI Executive Assistant and GTD (Getting Things Done) operating loop that triages email threads into stateful matters, generates pre-meeting briefs from calendar invites and semantic memory, chases open commitments, and enforces `PAUSE`, `DRY-RUN`, token-budget, and outbox-isolation guardrails outside model discretion.

## 1. Problem

Giving an autonomous LLM direct write access to your email, calendar, and notes is a security and reliability minefield: a prompt-injected email can trigger an outbound message, a retry loop can burn quota overnight, and stateless polling creates duplicate tasks every hour. This repository separates deterministic GTD state management (`twin/`) from a fail-closed shadow runner and action broker (`ea_shadow/`) so every proposed mutation is bounded, deduplicated, and auditable.

## 2. Users and Jobs-to-be-Done

| Persona | Job-to-be-Done |
|---|---|
| Executive / Founder / VP | Wake up to deduplicated email matters (`action_needed`, `waiting_for`, `fyi`), pre-meeting context briefs, and overdue commitment chasers. |
| Security-Conscious Self-Hoster | Run an unattended Grok, Claude, or local LLM assistant in `1010 DRY-RUN` shadow mode with a filesystem `PAUSE` switch and systemd cgroup limits. |
| PKM / Obsidian User | Receive structured assistant outputs in `bot-inbox/ea/` without granting bots write access to authored vault folders. |

## 3. Core Capabilities

- Stateful GTD Desk (`twin/desk.py`, `twin/store.py`, `twin/scanner.py`) mapping multi-message email threads into deduplicated matter files with explicit next owners and due dates.
- Automated Pre-Meeting Briefs (`twin/meetings.py`, `twin/people.py`) resolving calendar attendees against historical threads and open commitments.
- Fail-closed `ActionBroker` (`ea_shadow/broker.py`) with 4-digit integer state codes (`1000 EXECUTED`, `1010 DRY-RUN`, `1050 BLOCKED: pause`, `1060 BLOCKED: budget`).
- Dormant-by-default preflight (`ea_shadow/run.py`), `SOURCE.template.md` specification contract, and hardened `systemd` unit/timer templates (`120s` timeout, zero auto-restart).
- Zero-credential local simulation (`python3 bin/ea-demo.py`) and 71 passing unit tests (`tests/`).

## 4. Configurable Inputs

Adopters configure the system for their own organization without editing core application logic:

| Variable | Default / Example | Purpose |
|---|---|---|
| `EA_DRY_RUN` | `true` | Keep true in shadow mode so proposed mutations log 1010 DRY-RUN without executing |
| `EA_STATE_DIR` | `~/.local/state/ea-bot` | Directory holding PAUSE flag and broker-audit.jsonl |
| `EA_MAX_REQUESTS_PER_RUN` | `1` | Maximum model invocations permitted per scheduled tick |
| `EA_MAX_TOKENS_PER_RUN` | `8000` | Hard token ceiling per run enforced by ActionBroker |
| `VAULT_PATH` | `./sample-vault` | Read-only path to your Markdown knowledge vault |
| `BOT_OUTBOX_PATH` | `./sample-vault/bot-inbox/ea` | Exclusive create-only directory for assistant note outputs |
| `LLM_PROVIDER` | `grok` | Model CLI/provider backend (grok, claude, or local) |

## 5. Phasing and Stability Exit Criteria

1. **Phase 1 (Local Synthetic Run):** Clone the repository, copy `.env.example` to `.env`, and run the quickstart commands against synthetic seed data. Exit criterion: smoke checks pass with zero external credentials.
2. **Phase 2 (Read-Only Shadow Wiring):** Connect read-only credentials or webhook listeners in shadow/dry-run mode. Exit criterion: 100 consecutive events or queries reconcile cleanly against source records.
3. **Phase 3 (Production Cutover):** Enable live writes, alerts, or routing behind bounded retry and idempotency guards.

## 6. Non-Goals

- Shipping organization-specific business rules hardcoded in application source.
- Storing credentials, personal customer records, or tenant URLs inside version control.
- Replacing deterministic validation or arithmetic with unconstrained model prompts.
