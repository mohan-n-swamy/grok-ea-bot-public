# AGENTS.md — Autonomous Executive Assistant & GTD Operating Loop

Read this file first before modifying `grok-ea-bot-public`.

## Purpose

A fail-closed, self-hosted AI Executive Assistant and GTD (Getting Things Done) operating loop that triages email threads into stateful matters, generates pre-meeting briefs from calendar invites and semantic memory, chases open commitments, and enforces `PAUSE`, `DRY-RUN`, token-budget, and outbox-isolation guardrails outside model discretion.

## Commands

```bash
python3 bin/ea-demo.py                  # run zero-credential shadow triage simulation
python3 ea_shadow/run.py || true        # verify fail-closed preflight exit 78 until SOURCE.md is configured
pytest -q tests/                        # run all 71 GTD twin + broker containment tests
```

## Module Map

  - `twin/desk.py`: Core GTD matter triage, status transitions, and action-item extraction
  - `twin/meetings.py`: Calendar invite reader and attendee-context pre-meeting brief generator
  - `twin/email_adapter.py`: Read-only email normalization and thread grouping adapter
  - `twin/store.py`: Markdown + frontmatter persistence and duplicate-action supersession
  - `ea_shadow/broker.py`: Integer-coded `ActionBroker` enforcing `PAUSE`, `DRY_RUN`, and per-run token/request caps
  - `ea_shadow/run.py`: Fail-closed preflight checker and `SOURCE.template.md` contract
  - `bin/ea-demo.py`: Standalone local simulation of shadow triage and audit logging
  - `tests/`: 71-test suite covering GTD matter lifecycle, duplicate supersession, OB exclusions, and broker gates

## Invariants

1. Keep all organization names, credentials, domains, and thresholds in `.env` or external config files. Never hardcode company names, host IPs, or secrets in source files.
2. Deterministic business logic belongs in code and lookup tables, not inside LLM prompts.
3. Update `docs/HLD.md`, `docs/LLD.md`, and `.env.example` in the same commit whenever an interface or environment variable changes.
4. Run the repository smoke check and secret scan before opening a pull request.
