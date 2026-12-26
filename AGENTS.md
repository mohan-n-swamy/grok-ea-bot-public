# AGENTS.md — Executive Assistant - Turiya version

Read this file first before modifying `grok-ea-bot-public`.

## Purpose

Reads your mail, calendar and chats, writes what matters into your own notes, and lets any AI answer from them. Today: it runs on sample data, a folder of notes, a calendar, an IMAP mailbox and, only if you choose it, WhatsApp chats, all read-only, and answers offline. It has not been tested against a live Google or WhatsApp account. It sends no mail or chat message.

The repo also holds an older, separate engine: a fail-closed, self-hosted AI Executive Assistant and GTD (Getting Things Done) operating loop that triages email threads into stateful matters, generates pre-meeting briefs from calendar invites and semantic memory, chases open commitments, and enforces `PAUSE`, `DRY-RUN`, token-budget, and outbox-isolation guardrails outside model discretion.

## Commands

```bash
bin/turiya-assistant demo --out ./turiya-assistant-demo   # build sample notes; no login, AI or network
bin/turiya-assistant ask --vault ./turiya-assistant-demo "What do I owe Priya?"   # answer from the notes
bin/turiya-assistant boot --vault ./turiya-assistant-demo   # the briefing a bot reads first; --json for JSON
bin/turiya-assistant capture --vault ./turiya-assistant-demo "Ask Priya about the lease"   # save a thought in Inbox.md
bin/turiya-assistant status --vault ./turiya-assistant-demo   # health of each step and source
bin/turiya-assistant setup --dry-run    # the guided setup, without writing anything
bin/turiya-assistant doctor             # check everything offline; --json for JSON
bin/turiya-assistant undo --dry-run     # what undo would take back
bin/turiya-assistant run                # the five steps on your own sources, from the settings
bin/turiya-assistant settings           # show the settings in use
python3 bin/ea-demo.py                  # run zero-credential shadow triage simulation
python3 ea_shadow/run.py || true        # verify fail-closed preflight exit 78 until SOURCE.md is configured
python3 -m unittest discover -s tests   # run every test
python3 tests/whatsapp_guard.py         # the WhatsApp reader can only read, and its library is pinned
(cd readers/whatsapp && node --test)    # the tests of that reader; Node 22.18 or newer, nothing to install
```

## Module Map

  - `bin/turiya-assistant`: The `setup`, `doctor`, `undo`, `demo`, `run`, `status`, `boot`, `ask`, `capture` and `settings` commands
  - `config.example.toml`, `turiya_assistant/settings.py`: The settings file; `clock.py` finds the time zone
  - `turiya_assistant/`: `route.py` runs the five steps: `collect.py`, `understand.py`, `file.py`, `answer.py`, `act.py`; `door.py` holds `boot` and `capture`; `vault.py` is the only module that opens notes
  - `turiya_assistant/guide.py`: `setup` and `undo`. `edit.py` changes a settings file, `own.py` reads and writes our files outside the notes, `timers.py` makes and starts the background timer, and `doctor.py` checks it all
  - `docs/bots/`: What to paste into Grok, Claude, Gemini and ChatGPT. The text to copy is the same in all four
  - `turiya_assistant/sources/`: The real sources: `folder.py`, `ics.py` with `repeat.py` for repeating events, `imap.py`, `web.py` for the private calendar link, and `whatsapp.py` for the file of the WhatsApp reader
  - `readers/whatsapp/`: The optional WhatsApp reader for Node.js: `sync.js`, `heartbeat.js`, `version.js` and `status-ack.js`. Off unless the person starts it
  - `twin/desk.py`: Core GTD matter triage, status transitions, and action-item extraction
  - `twin/meetings.py`: Calendar invite reader and attendee-context pre-meeting brief generator
  - `twin/email_adapter.py`: Read-only email normalization and thread grouping adapter
  - `twin/store.py`: Markdown + frontmatter persistence and duplicate-action supersession
  - `ea_shadow/broker.py`: Integer-coded `ActionBroker` enforcing `PAUSE`, `DRY_RUN`, and per-run token/request caps
  - `ea_shadow/run.py`: Fail-closed preflight checker and `SOURCE.template.md` contract
  - `bin/ea-demo.py`: Standalone local simulation of shadow triage and audit logging
  - `tests/`: Tests covering the assistant demo, route, sources, filing and door, setup and undo, WhatsApp, GTD matter lifecycle, duplicate supersession, OB exclusions, and broker gates

## Invariants

1. Keep all organization names, credentials, domains, and thresholds in `.env` or external config files. Never hardcode company names, host IPs, or secrets in source files.
2. Deterministic business logic belongs in code and lookup tables, not inside LLM prompts.
3. Update `docs/HLD.md`, `docs/LLD.md`, and `.env.example` in the same commit whenever an interface or environment variable changes.
4. Run the repository smoke check and secret scan before opening a pull request.
5. In `turiya_assistant/`: use the standard library only, never add a way to send, and never open a file outside `vault.py` except the samples of `demo`, the settings file, `/etc/localtime`, Obsidian's own list of folders, and what `own.py` holds: the settings, their backup, the record of setup and the timer files. Those are never opened through a link. Only `timers.py` may start a program, and only `systemctl` or `launchctl` with the fixed words in `COMMANDS`. `setup` writes nothing before a yes and nothing in a dry run. `undo` never opens the notes folder, and never removes a timer that names other settings or was edited. Only `sources/web.py` and `sources/imap.py` may use the network, and only to read. A password or private address never goes into the settings, a note, the status, an error or the output. A wrong setting is an error and is never skipped. A fault in one source, or in Open Brain, never stops the route. Text from a source goes through `md()` or `quote()` before it is written. `boot`, `ask` and `capture` use no AI and no network, and `boot` never prints more than `--max-chars`. Nothing is deleted: a row that leaves the to-do list or a person's history is written to `Archive/` first.
6. In `readers/whatsapp/`: never add a way to send a chat message, mark one as read or show the person as online. `sendMessageAck` in `status-ack.js` is a receipt of the protocol, and the only thing we add to what goes out. Keep `@whiskeysockets/baileys` at exactly `7.0.0-rc14`, in the lock file too, until somebody has checked a newer version for all of this. Never log or print a message, name, number, address or error text. Folders are `0700`, files `0600`, and no link is followed. Never link a real account in a test. WhatsApp stays off by default, the risk and the question about AI companies stay two separate questions with "n" as the default, and nothing here deletes chats or the sign-in. `tests/whatsapp_guard.py` checks what it can.
7. No real person, employer or machine name anywhere in the repo. `tests/test_assistant_demo.py` checks for the known ones. `LICENSE` is the one exception.
