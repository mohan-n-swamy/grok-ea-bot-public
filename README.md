# Autonomous Executive Assistant & GTD Operating Loop

A fail-closed, self-hosted AI Executive Assistant and GTD (Getting Things Done) operating loop that triages email threads into stateful matters, generates pre-meeting briefs from calendar invites and semantic memory, chases open commitments, and enforces `PAUSE`, `DRY-RUN`, token-budget, and outbox-isolation guardrails outside model discretion.

![Autonomous Executive Assistant & GTD Operating Loop Overview](docs/screens/overview.png)

![Workflow & Execution Surface](docs/screens/workflow.png)

## Why This Exists

Giving an autonomous LLM direct write access to your email, calendar, and notes is a security and reliability minefield: a prompt-injected email can trigger an outbound message, a retry loop can burn quota overnight, and stateless polling creates duplicate tasks every hour. This repository separates deterministic GTD state management (`twin/`) from a fail-closed shadow runner and action broker (`ea_shadow/`) so every proposed mutation is bounded, deduplicated, and auditable.

## Key Capabilities

- Stateful GTD Desk (`twin/desk.py`, `twin/store.py`, `twin/scanner.py`) mapping multi-message email threads into deduplicated matter files with explicit next owners and due dates.
- Automated Pre-Meeting Briefs (`twin/meetings.py`, `twin/people.py`) resolving calendar attendees against historical threads and open commitments.
- Fail-closed `ActionBroker` (`ea_shadow/broker.py`) with 4-digit integer state codes (`1000 EXECUTED`, `1010 DRY-RUN`, `1050 BLOCKED: pause`, `1060 BLOCKED: budget`).
- Dormant-by-default preflight (`ea_shadow/run.py`), `SOURCE.template.md` specification contract, and hardened `systemd` unit/timer templates (`120s` timeout, zero auto-restart).
- Zero-credential local simulation (`python3 bin/ea-demo.py`) and 71 passing unit tests (`tests/`).

## Quickstart (Under 5 Minutes)

```bash
git clone https://github.com/mohan-n-swamy/grok-ea-bot-public.git
cd grok-ea-bot-public
cp .env.example .env
python3 bin/ea-demo.py                  # run zero-credential shadow triage simulation
python3 ea_shadow/run.py || true        # verify fail-closed preflight exit 78 until SOURCE.md is configured
pytest -q tests/                        # run all 71 GTD twin + broker containment tests
```

## Configure for Your Organization

Set your inputs in `.env` (see `.env.example` for every option):

| Variable | Example | Purpose |
|---|---|---|
| `EA_DRY_RUN` | `true` | Keep true in shadow mode so proposed mutations log 1010 DRY-RUN without executing |
| `EA_STATE_DIR` | `~/.local/state/ea-bot` | Directory holding PAUSE flag and broker-audit.jsonl |
| `EA_MAX_REQUESTS_PER_RUN` | `1` | Maximum model invocations permitted per scheduled tick |
| `EA_MAX_TOKENS_PER_RUN` | `8000` | Hard token ceiling per run enforced by ActionBroker |
| `VAULT_PATH` | `./sample-vault` | Read-only path to your Markdown knowledge vault |
| `BOT_OUTBOX_PATH` | `./sample-vault/bot-inbox/ea` | Exclusive create-only directory for assistant note outputs |
| `LLM_PROVIDER` | `grok` | Model CLI/provider backend (grok, claude, or local) |

## Adaptation Steps

1. Run `python3 bin/ea-demo.py` and `pytest -q tests/` to inspect the GTD matter format and broker audit log locally.
2. Copy `ea_shadow/SOURCE.template.md` to `ea_shadow/SOURCE.md` and fill in your schedule, timezone, watched folders, and allowed read accounts.
3. Run in `EA_DRY_RUN=true` shadow mode for one full week, reviewing `broker-audit.jsonl` (`1010 DRY-RUN`) before unlocking any live write path.

## Documentation & AI Agent Discovery

- **[AI-README.md](AI-README.md)** — Machine-readable capabilities, required inputs, and adaptation playbook for Claude Code, Codex, Cursor, and AI agents.
- **Live Web & AI Index Page:** `https://mohan-n-swamy.github.io/repos/grok-ea-bot-public/`
- **[llms.txt](llms.txt)** & **[llms-full.txt](llms-full.txt)** — Structured `llmstxt.org` index and single-file complete specification corpus.
- **[ai-manifest.json](ai-manifest.json)** & **[.well-known/agent.json](.well-known/agent.json)** — Schema.org `SoftwareSourceCode` & Agent Card JSON metadata.
- **[AGENTS.md](AGENTS.md)** — Repository commands and invariants for coding agents.
- **[Product Requirements (PRD)](docs/PRD.md)** — Personas, jobs-to-be-done, inputs, and phasing.
- **[Working-Backwards PR-FAQ](docs/PR-FAQ.md)** — Press release, adopter FAQ, and engineering FAQ.
- **[High-Level Design (HLD)](docs/HLD.md)** — Mermaid architecture diagram, decisions, and scaling boundaries.
- **[Low-Level Design & Runbook (LLD)](docs/LLD.md)** — Module map, `.env` contract, and operational runbook.
- **[2026 Research & Landscape Notes](docs/RESEARCH-2026.md)** — Ecosystem comparison, standards alignment, and modernization decisions.

## Search Keywords

`executive-assistant`, `gtd`, `ai-agents`, `personal-assistant`, `task-automation`, `email-triage`, `workflow-automation`, `second-brain`, `python`, `systemd`

## License

MIT — see [LICENSE](LICENSE).
