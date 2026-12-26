# Low-Level Design (LLD) & Operations Runbook — Executive Assistant - Turiya version

This document defines the module responsibilities, environment contract, and operational procedures for `grok-ea-bot-public`.

## 1. Module and File Inventory

| Path | Responsibility |
|---|---|
| `bin/turiya-assistant`, `turiya_assistant/cli.py` | The `setup`, `doctor`, `undo`, `demo`, `run`, `status`, `boot`, `ask`, `capture` and `settings` commands |
| `turiya_assistant/settings.py`, `config.example.toml` | The settings file: read, checked, and refused if anything in it is wrong |
| `turiya_assistant/clock.py` | Finds the time zone of this computer. `twin/` uses it too |
| `turiya_assistant/route.py` | Runs the five steps for `demo` and `run`, and records their health |
| `turiya_assistant/demo.py` | Gives the sample data, time and user to the route |
| `turiya_assistant/collect.py` | Collect: the `Source` and `Item` contract, and the fallback to the last good load |
| `turiya_assistant/sources/__init__.py` | Builds the list of sources from the settings, and reads the secrets when they are needed |
| `turiya_assistant/sources/folder.py` | `.md` and `.txt` notes that changed in the last days. Skips notes this assistant writes |
| `turiya_assistant/sources/ics.py` | The iCalendar reader. No network |
| `turiya_assistant/sources/repeat.py` | The dates of a repeating event. Works on dates only, and opens nothing |
| `turiya_assistant/sources/web.py` | Fetches the private calendar address: `https` only, public addresses only, no redirects |
| `turiya_assistant/sources/imap.py` | The mailbox, read-only |
| `turiya_assistant/sources/whatsapp.py` | The file that the WhatsApp reader writes. No network |
| `readers/whatsapp/src/sync.js` | The optional WhatsApp reader: the connection, the messages and the files |
| `readers/whatsapp/src/heartbeat.js`, `version.js`, `status-ack.js` | If it is connected, which version it says it is, and the receipt for status posts |
| `tests/whatsapp_guard.py` | The check that the reader can only read and that its library is pinned |
| `turiya_assistant/understand.py` | Understand: people, requests, promises and due dates |
| `turiya_assistant/file.py`, `text.py` | File: the four outputs, what goes to the archive, and the escaping of incoming text |
| `turiya_assistant/answer.py` | Answer: word matching over the notes |
| `turiya_assistant/door.py` | The door for bots: `boot` and `capture`. No network, and no file is opened except through `vault.py` |
| `turiya_assistant/guide.py` | `setup` and `undo`: the questions, the preview, the writing and the way back |
| `turiya_assistant/edit.py` | Changes some settings in the text of a TOML or JSON file |
| `turiya_assistant/own.py` | Our files outside the notes: never through a link, mode `0600`, replaced in one step. Also the record of setup |
| `turiya_assistant/timers.py` | The systemd and launchd files, and the only place that starts a program |
| `turiya_assistant/doctor.py` | The checks. Changes nothing |
| `docs/bots/` | What to paste into each AI |
| `turiya_assistant/act.py` | Act: proposals only |
| `turiya_assistant/vault.py` | The only module that opens notes: private folders, links, markers, archive, state and status |
| `turiya_assistant/samples/` | Invented sample data. `demo.json` sets the time and the user |
| `twin/desk.py` | Core GTD matter triage, status transitions, and action-item extraction |
| `twin/meetings.py` | Calendar invite reader and attendee-context pre-meeting brief generator |
| `twin/email_adapter.py` | Read-only email normalization and thread grouping adapter |
| `twin/store.py` | Markdown + frontmatter persistence and duplicate-action supersession |
| `ea_shadow/broker.py` | Integer-coded `ActionBroker` enforcing `PAUSE`, `DRY_RUN`, and per-run token/request caps |
| `ea_shadow/run.py` | Fail-closed preflight checker and `SOURCE.template.md` contract |
| `bin/ea-demo.py` | Standalone local simulation of shadow triage and audit logging |
| `tests/` | Tests covering the assistant demo, route, sources, filing and door, setup and undo, WhatsApp, GTD matter lifecycle, duplicate supersession, OB exclusions, and broker gates |

### `turiya-assistant` commands

| Command | Exit codes |
|---|---|
| `setup [--dry-run] [--yes] [--vault DIR] [--config FILE] [--private NAME]` | `0` set up, or a dry run, or you said no; `1` written, but a check found a problem or the timer did not start; `2` could not run, or was stopped. Nothing was written, unless the message says otherwise |
| `doctor [--json] [--vault DIR] [--config FILE] [--private NAME]` | `0` no problems, also with warnings; `1` a problem; `2` could not run |
| `undo [--dry-run] [--yes] [--config FILE]` | `0` undone, or nothing left to undo, or a dry run, or you said no; `2` could not run, or was stopped |
| `demo [--out DIR] [--samples DIR] [--timezone ZONE] [--config FILE] [--private NAME]` | `0` done, also when a source failed (see the warning); `1` a note could not be written, or a step failed; `2` could not run |
| `run [--sample] [--vault DIR] [--timezone ZONE] [--config FILE] [--private NAME]` | As for `demo` |
| `status [--vault DIR] [--config FILE] [--private NAME]` | `0` the last run finished, also when a source failed; `1` a step failed, or there was no run yet; `2` could not run |
| `ask [--vault DIR] [--config FILE] [--private NAME] "QUESTION"` | `0` answered; `1` nothing found; `2` could not run |
| `boot [--json] [--max-chars N] [--vault DIR] [--timezone ZONE] [--config FILE] [--private NAME]` | `0` shown, also when a source is stale; `1` there are no notes from the assistant yet; `2` could not run |
| `capture [--person NAME] [--tag WORD] [--vault DIR] [--timezone ZONE] [--config FILE] [--private NAME] [TEXT or -]` | `0` saved, or saved before on the same day; `2` nothing was saved |
| `settings [--vault DIR] [--timezone ZONE] [--config FILE] [--private NAME]` | `0` shown; `2` a setting is wrong |

`--settings FILE` is another name for `--config FILE`. Without a terminal, `setup` and `undo` need `--yes`.

The environment variables it uses are the standard `HOME` and `TZ`, `PATH` to find `systemctl` or `launchctl`, and the secrets `TURIYA_IMAP_PASSWORD` and `TURIYA_CALENDAR_ADDRESS`, only when mail or the online calendar is on. Python's own TLS settings, such as `SSL_CERT_FILE`, apply too. The table in section 2 is for the older engine.

### `turiya-assistant` settings

The file is `--config FILE`, or `~/.config/turiya-assistant/config.toml` or `config.json`. Two files there are an error, because they could disagree about what is private. A broken link or a folder that cannot be looked into, anywhere on the way there, is an error too. Without a file, the defaults apply.

| Setting | Default | Rule |
|---|---|---|
| `owner.name`, `owner.email` | not set | An address needs a name |
| `notes.folder` | not set | A full path, or one that starts with `~/`. `--vault` wins. `run`, `status`, `boot`, `ask` and `capture` need the folder to exist |
| `notes.private` | `[]` | Folder names, not paths. Added to the built-in `private` and `0.capture`. `--private` adds more |
| `notes.include_default_private` | `true` | `false` drops the two built-in names, so only `notes.private` and `--private` apply |
| `time.zone` | `"auto"` | `auto` uses `TZ`, then `/etc/localtime`. `--timezone` wins |
| `time.work_start`, `time.work_end` | `"09:00"`, `"18:00"` | Two different times. The end may be on the next day. Meetings outside them are marked in the daily note and the brief |
| `time.brief` | not set | A time such as `07:00`. `setup` puts it into the timer, in the time of this computer. After a change, run `setup` again |
| `bots.names` | `[]` | Shown at the end of `run` |
| `sources.folder` | not set | A full path, or one that starts with `~/`. May hold `calendar.json`, `mail.json` and `chat.json` for `run`, which needs the folder to exist. A real calendar or mailbox replaces its file |
| `sources.off` | `[]` | `calendar`, `mail`, `chat`, `folder` or `whatsapp`. Drops the stored copies of its messages, so its to-dos leave the list for the archive |
| `sources.timeout` | `15` | Seconds for each source, 1 to 600 |
| `sources.days` | `7` | 1 to 90. How far back mail and notes go, and the calendar both ways |
| `folder.paths` | `[]` | Full paths. Private folders, hidden folders and links inside them are never opened |
| `calendar.file` | not set | An `.ics` file, at most 10 MB. Not together with `calendar.online` |
| `calendar.online` | `false` | Reads the address in `TURIYA_CALENDAR_ADDRESS`, or in `calendar.address_file` |
| `mail.user` | not set | Switches mail on. The password is in `TURIYA_IMAP_PASSWORD`, or in `mail.password_file` |
| `mail.server`, `mail.port`, `mail.folder` | `imap.gmail.com`, `993`, `INBOX` | IMAP over TLS. The certificate is always checked |
| `whatsapp.file` | not set | Switches WhatsApp on. The file of the reader, with mode `0600` or stricter, not a link, and not in a private folder |
| `whatsapp.share_with_ai` | `false` | May chat text go to an AI company? With `false`, also while WhatsApp is switched off, `setup` names no bot of a company in `bots.names`, and `doctor` reports one as a problem |
| `open_brain.enabled` | `false` | `true` shows "optional: unavailable", because no adapter ships yet |

Mail and the calendar need `owner.email`. A secret file must be your own, with mode `0600` or stricter, not a link, and not in a private folder.

An unknown or wrong setting stops the command with exit code `2` before any note is opened. `demo` and `run --sample` never write to `notes.folder` unless you name that folder yourself: sample data does not belong in real notes.

A `demo.json` of your own may leave out `me` and `now`. They then come from `owner` and from the clock in `time.zone`.

### `setup`, the timer, `doctor` and `undo`

`setup` works on `--config FILE`, or on the file in its usual place. If there is none it makes `config.toml`, or `config.json` on Python 3.9 and 3.10. These files stand next to it:

| File | What is in it |
|---|---|
| `config.toml.before-setup` | Your settings as they were before the first setup, byte for byte. Only if there were any |
| `config.toml.setup.json` | What setup did: if it made the settings file, its old mode, and a SHA-256 of each file it wrote |
| `config.toml.kept`, `.kept-2` and so on | From `undo`: settings that you edited after setup. Timer files are kept in the same way |

The copy and the record have mode `0600`, and so has a settings file that setup makes. A `.kept` file is the edited file under a new name, so it keeps the mode it had. New folders have `0700`. A link is refused in any of these paths below the home folder, and elsewhere too unless the system made it. So is `..`, because after a link it leads somewhere else. The notes folder may not be a link, private, or the home folder itself; the folder above it must exist.

Only the settings you chose are written. In TOML, comments and order stay, except inside a list of several lines that changes. A form that cannot be changed safely, such as `notes = {folder = "~/Notes"}`, is refused with the lines to change yourself. A settings file with a mistake is refused and stays as it is.

| | Linux | macOS |
|---|---|---|
| Files | `~/.config/systemd/user/turiya-assistant.service` and `.timer` | `~/Library/LaunchAgents/dev.turiya.assistant.plist` |
| When | 2 minutes after the computer starts, 15 minutes after each run, and at `time.brief` | When you sign in, every 900 seconds, and at `time.brief` |
| Switched on with | `systemctl --user` `daemon-reload`, `enable`, `restart` | `launchctl bootstrap gui/UID` |
| Switched off with | `systemctl --user disable --now`, `daemon-reload` | `launchctl bootout gui/UID/dev.turiya.assistant` |
| Limits | Stops when you sign out, unless `loginctl enable-linger` is set | Not tried on a real Mac. macOS may refuse a background program access to Documents, Desktop or iCloud |

If the timer files are right and the timer is off, `setup` shows that it will start it, and asks first. A dry run asks the scheduler only if the timer is on. The first run starts at once. A timer needs a source, and a secret in a file: it does not see environment variables. There is one timer for each user of the computer.

`undo` switches the timer off, removes its files, and restores or removes the settings file. If the timer cannot be switched off, or the scheduler does not answer, it stops there and changes nothing. For `launchctl`, only exit code `113` means "not loaded"; another error is no answer. It also stops if the settings, their copy, the record or a timer file changed while it was asking. If the copy of your old settings is gone, the settings stay as they are now. Empty folders stay, and so does the notes folder.

`doctor --json` prints `version` (1), `ok`, and `checks`. Each check has `part`, `state` (`ok`, `warning` or `problem`), `text` and `fix`. A source that failed is a problem; one that has not loaded today, a missing source, and no run yet are warnings. A missing Open Brain is `ok`.

### A source plug-in

`Source(name, read, timeout)` in `collect.py`. `read()` returns a list of records, or raises `SourceError` with a reason that is safe to write into the notes. `read=None` means switched off. `read()` runs in its own thread. After `timeout` seconds the source counts as failed, with the reason `timed out`. A record that breaks the contract fails its whole source, so nothing goes missing quietly.

| Field of a record | Meaning |
|---|---|
| `id` | Text that stays the same on every run |
| `time`, `end` | Local time without a zone, such as `2026-03-02T08:30`. `end` is optional |
| `all_day` | Optional. `true` for an event without hours |
| `from`, `to` | The people: one, and a list. Each has a `name`, and an `email` if known |
| `title`, `text`, `link` | Text. Only a plain `https` link is written |

### Repeating events

`ics.py` gives one record for each date of a repeating event within `sources.days` of today, before or after.

| Part of the calendar | What happens |
|---|---|
| `RRULE` with `FREQ` `DAILY`, `WEEKLY`, `MONTHLY` or `YEARLY` | Read, with `INTERVAL` (1 to 9,999), `COUNT`, `UNTIL` (included), `BYDAY` (such as `MO`, and `2TU` or `-1FR` by month or year), `BYMONTHDAY` (also `-1`), `BYMONTH` and `WKST`. More than one `RRULE` is fine |
| `FREQ` `HOURLY`, `MINUTELY` or `SECONDLY`; `BYSETPOS`, `BYYEARDAY`, `BYWEEKNO`, `BYHOUR`, `BYMINUTE`, `BYSECOND`; a damaged rule | That rule is not used. The first date stays, and its title says that not all repeats can be read |
| `EXDATE` | Takes a date away. It must be the same moment, in any time zone. A date without a time takes away only whole days |
| `RDATE` | Adds a date. A `PERIOD` is left out |
| An event with the same `UID` and a `RECURRENCE-ID` | Stands in for that date, also at another time. With `STATUS:CANCELLED` the date is gone. `RANGE=THISANDFUTURE` counts for that one date only |
| `DTEND` or `DURATION` | The length of every date. `DTEND` gives an exact length; days in `DURATION` are calendar days |

Dates are worked out in the time zone of the event, so its local time stays the same when summer time starts or ends. A day that a month does not have, such as 31 April or 29 February, is skipped. The first date always counts, also for `COUNT`.

The `id` is made from the `UID` and the date by the rule, in UTC if its zone is known. So a moved meeting keeps its ID, and no two dates share one. An event that does not repeat has the same ID as before.

Without `COUNT`, the search starts near today, however old the series is. With it, the days since the first date are counted. One rule may look at 40,000 days and a whole calendar at 500,000, and each date found counts as five more. Past that, a rule counts as one that cannot be read. One event gives at most 200 dates, and a calendar 2,000 events: the ones nearest to now.

### The WhatsApp file

`messages.jsonl` has one JSON object on each line, and new ones are added at the end. A line of more than 100,000 bytes, or one that breaks the form, is left out and counted in the daily note. A last line without a line end is still being written, so it is waited for. If no line can be read, the source fails and its last good messages are used.

| Field | Meaning |
|---|---|
| `v` | `1` |
| `id`, `chat`, `sender` | The message, and codes for the chat and the person. `sender` is null for your own |
| `ts` | When it was sent, in whole seconds since 1970 |
| `group`, `from_me` | `true` or `false` |
| `chat_name`, `sender_name` | Names, or null. The newest name in the file counts |
| `type` | `text`, `image`, `video`, `document`, `audio`, `sticker` or `other` |
| `text` | The words, at most 10,000 characters, or null |

`health.json` beside it has `state` (`open`, or `quiet` when no message was sent to you for a day), `ts`, `last_message` and `first_open`. It is written each minute while the reader is connected, so `doctor` warns when `ts` is more than 10 minutes old.

The reader uses one environment variable, `TURIYA_WHATSAPP_DIR`. It ends with `0` after Ctrl-C or a normal stop, `1` after a fault, and `3` when it needs you. After a lost connection it tries again after 2 seconds, then twice as long each time, up to 5 minutes.

### The door: `boot`, `ask` and `capture`

The command needs Python 3.9 or newer on Linux or macOS (POSIX), because it locks with `fcntl`. Windows is not supported.

`boot` reads `To-do.md`, `Inbox.md`, one note in `Briefs`, one in `Daily`, and `status.json`. It never opens a source or `state.json`, and it follows no links. A note that cannot be read is named in its place as "Not shown", and the other parts go on.

| Part of `boot` | What is in it |
|---|---|
| `sources` | The last run, and each source. One that failed, or did not load today, is "not loaded since HH:MM", or "not loaded yet" if it never worked, and comes first. A damaged status file is said, apart from a missing one |
| `todos` | Open boxes in `To-do.md`, also your own: `Late`, `Due in the next 7 days`, then `Later, or no date`. Dates are compared with today and not with the last run |
| `brief` | The brief of today, or the newest before it with "NOT from today". Without what is due or waited for, which is in `todos` |
| `daily` | The daily note, chosen in the same way, with your own lines. Without the meetings if the brief of that day has them |
| `captures` | The newest five |

A row has at most 300 characters. The parts take turns adding one row until `--max-chars` (2,000 to 50,000, default 8,000) is reached. The limit counts characters of the whole output, in text and in JSON.

`--json` prints `version` (1), `now`, `today`, `notice`, `stale_sources` (names; if they do not fit, the last entry is "and N more"), `sections` and `how`. Each section has `name`, `title`, `see` (where the rest is), `rows` (each with `group` and `text`) and `left_out` (a count).

`capture` adds one row at the end of the `x:capture` block in `Inbox.md`:

`- 2026-03-02 08:30 · about Priya Shah · #lease · "The words." (2026-03-02T08:30:00Z) ^c-0123456789`

The first time is local, the second is UTC. The ID is made from the UTC date, words, person and tag, so the same capture on the same day adds nothing. If you remove the row, it can be saved again. Line ends become spaces. At most 4,000 characters are taken; more, or nothing, is refused and writes nothing. The words are escaped and quoted like a message, and no address in them is opened. `Inbox.md` may not be a link. Captures take turns with a lock on `.turiya-assistant/lock`; an editor that saves `Inbox.md` in the same instant does not know that lock.

### Markers and the archive

Each note has one or more blocks, from `<!-- x:NAME -->` to `<!-- /x:NAME -->`. The names are `day`, `calendar`, `mail`, `chat`, `folder` and `whatsapp` in the daily note, and `person`, `todo`, `brief`, `archive` and `capture` in the others. A note without the markers gets the block at its end. A note is left alone, with a problem and exit code `1` from `run`, or an error and exit code `2` from `capture`, if a marker is missing, doubled, in the wrong order or misspelled, or if another `x:` marker is inside the block. To mend it, restore the two markers, or remove both. Marker text in a row that is written into a block is made harmless (`&lt;!-- x:…`).

`Archive/YYYY-MM.md` gets the rows that leave `To-do.md` and the "Mail, meetings and chats" of a person, under the day they were archived. The month is the one of the run.

| Part of a row | Meaning |
|---|---|
| `[ ]` or `[x]` | A to-do, and if it was ticked |
| `You owe`, `Waiting for others`, or names | The list it was in, or the people whose notes it was in |
| `^t-…`, `^i-…` | The ID of a to-do or a message. A row whose ID is in any monthly note is not added again, unless its tick has changed |

`Archive` and its notes may not be links, and may not be private. Then nothing can be archived: every run exits with `1`, and the notes that would lose a row stay as they are. If `Archive` cannot be read, `To-do.md` stays as it is too, because a ticked to-do may come back from there.

In what is written, a link stays a link only if it is `http`, `https` or `mailto`, or a path that stays in the notes folder and out of private folders, however it is written. Any other becomes plain text. An address in angle brackets, such as `<file:///…>` or `<private/plan.md>`, is checked in the same way and becomes "a note". HTML tags and comments stay as they are.

### `.turiya-assistant/status.json`

`run` holds a lock on `.turiya-assistant/run.lock`, so a second `run` waits for the first.

It has `version`, `run_at`, `ok`, and one entry for each of `steps`, `sources` and `optional`. `ok` is true when all five steps worked; a failed source or Open Brain does not change it. The file is replaced in one step and has mode `0600`.

| Field of an entry | Meaning |
|---|---|
| `state` | Steps: `ok`, `failed`, `not run`. Sources: `ok`, `failed`, `off`. Open Brain: `ok`, `not configured`, `optional: unavailable` |
| `last_ok` | When it last worked, or null |
| `last_error`, `last_error_at` | The latest fault, kept after it works again, or null |
| `duration_ms` | How long it took. If nothing else in the file changed, the earlier durations stay |
| `items_count` | Collect and sources: items in use, with those kept from the last good load. Understand: to-dos. File and Answer: notes. Act: proposals |

## 2. Environment Variable Contract

| Variable | Default / Example | Required | Description |
|---|---|---|---|
| `EA_DRY_RUN` | `true` | Yes | Keep true in shadow mode so proposed mutations log 1010 DRY-RUN without executing |
| `EA_STATE_DIR` | `~/.local/state/ea-bot` | Yes | Directory holding PAUSE flag and broker-audit.jsonl |
| `EA_MAX_REQUESTS_PER_RUN` | `1` | Yes | Maximum model invocations permitted per scheduled tick |
| `EA_MAX_TOKENS_PER_RUN` | `8000` | Yes | Hard token ceiling per run enforced by ActionBroker |
| `VAULT_PATH` | `./sample-vault` | Yes | Read-only path to your Markdown knowledge vault |
| `BOT_OUTBOX_PATH` | `./sample-vault/bot-inbox/ea` | Yes | Exclusive create-only directory for assistant note outputs |
| `LLM_PROVIDER` | `grok` | Yes | Model CLI/provider backend (grok, claude, or local) |
| `GTD_OWNER_NAME` | `Owner` | No | The name of the person the GTD desk works for |
| `GTD_TWIN_TZ` | empty | No | Time zone of the GTD desk, such as `Europe/London`. Empty means the zone of this computer |

## 3. Extension Recipe

1. Run `python3 bin/ea-demo.py` and `python3 -m unittest discover -s tests` to inspect the GTD matter format and broker audit log locally.
2. Copy `ea_shadow/SOURCE.template.md` to `ea_shadow/SOURCE.md` and fill in your schedule, timezone, watched folders, and allowed read accounts.
3. Run in `EA_DRY_RUN=true` shadow mode for one full week, reviewing `broker-audit.jsonl` (`1010 DRY-RUN`) before unlocking any live write path.

## 4. Operations Runbook

### 1. Emergency pause all scheduled assistant runs

```bash
touch ~/.local/state/ea-bot/PAUSE   # every subsequent run logs 1050 BLOCKED: pause
```

### 2. Resume shadow dry-run mode

```bash
rm -f ~/.local/state/ea-bot/PAUSE && export EA_DRY_RUN=true
```

### 3. Inspect recent broker decisions

```bash
tail -n 20 ~/.local/state/ea-bot/broker-audit.jsonl
```

### 4. Run full regression suite

```bash
python3 -m unittest discover -s tests
(cd readers/whatsapp && node --test)
```
