# High-Level Design (HLD) — Executive Assistant - Turiya version

A fail-closed, self-hosted AI Executive Assistant and GTD (Getting Things Done) operating loop that triages email threads into stateful matters, generates pre-meeting briefs from calendar invites and semantic memory, chases open commitments, and enforces `PAUSE`, `DRY-RUN`, token-budget, and outbox-isolation guardrails outside model discretion.

## 0. The assistant (`turiya_assistant/`)

```mermaid
flowchart LR
    W["WhatsApp reader (Node.js), only if chosen"] -->|messages.jsonl| S
    S["Sources: calendar, mail, chat, folder of notes, WhatsApp"] -->|read-only| C[Collect] --> U[Understand] --> F[File] --> Q[Answer] --> A["Act: propose only"]
    F --> N["Notes folder (Markdown)"]
    A -->|morning brief| N
    N --> K["Door: boot, ask"] --> B["Any AI"]
    B -->|capture| I["Inbox.md"]
    H -.-> K
    C & U & F & Q & A -.-> H["status.json"]
    O["Open Brain, optional"] -.-> H
    G["setup, undo"] -->|writes, restores| T["Settings file"] --> C
    G -->|only if chosen| M["systemd or launchd timer"] -->|every 15 min: run| C
    D["doctor"] -.->|only looks| T & M & N & H
```

`route.py` runs the steps in this order, for both `demo` and `run`. File archives what is about to leave, then writes the daily note, person notes and to-do list. Answer checks that they can be read back, because `ask` reads nothing else. Act writes the morning brief, which holds its proposals.

| Decision | Reason |
|---|---|
| No function can carry out a proposal | A hostile message has nothing to trigger. The assistant does not use `ActionBroker`, which has a live mode |
| One module (`vault.py`) opens notes | Private folders and markers are checked in one place. Links are followed one at a time, and each stop on the way is checked before it is opened |
| A wrong setting stops the command | Skipping a misspelled `private` would open the folder it was meant to protect |
| Check names as well as text for orders to an AI | Senders choose their own names. The label is a hint; the safety is that nothing can act |
| Escape incoming text when it is written | A message cannot close a marker, start a task, load a remote image or run a query in a notes app |
| Keep each source's last good records in `.turiya-assistant/state.json` | When a source fails, its tasks stay and the note can say when it last worked. This file holds message text, so treat it like the notes |
| `demo` and `run` differ only in where the files, the time and the user come from | One engine cannot behave in two ways |
| A source is a name and a function that returns records | Any fault in it is caught in one place, and only the kind of fault is recorded: its message may hold a path or someone's words |
| Each source runs in its own thread with a time limit | A source that hangs is marked "timed out". Python cannot stop the thread, so it is left behind and its late answer is never used |
| Only `sources/web.py` and `sources/imap.py` may use the network | A test holds the list, so a new way out cannot slip in |
| Mail is opened with `EXAMINE` and read with `BODY.PEEK` | The server itself then refuses changes, and unread mail stays unread |
| A message is known by the server's number, not by its `Message-ID` | The sender writes the `Message-ID`, and could copy one to hide another message |
| The calendar address is looked up once, and that checked address is used | Looking it up again could lead into a private network. Redirects are refused for the same reason |
| The dates of a repeating meeting are worked out in its own time zone, and only near today | 9:00 stays 9:00 when summer time starts or ends. A series that began in 1970 costs no more than a new one, unless its dates have to be counted (`COUNT`) |
| A rule that cannot be read in full is not used at all | Leaving out one part of it would show wrong dates. The first date stays, and the title says that the others are missing |
| Repeats have a limit on work for one rule and for the whole calendar | Anyone can send an invitation, so one must not be able to hold up the calendar |
| Secrets come from the environment or a file with mode `0600` | A settings file gets copied and shared |
| Open Brain is not a step | It cannot make the route fail. Its state is "not configured", "optional: unavailable" or "ok" |
| A status that differs only in durations is not written | The same run twice changes no file |
| Damaged markers stop that one note | Guessing where a block ends could destroy the person's text. Markers that are almost right, such as `<!--x:todo-->`, count as damaged too |
| The archive is written before the notes, and compares with what the notes say now | A crash in between repeats a step and loses nothing. The state file could be damaged; the note is what the person sees |
| If the archive fails, the notes that would lose a row are not written | A list that is out of date for a day is better than a to-do that is gone |
| A row is known by the ID at its end, in any month | The same row is never archived twice. A to-do is added again only if its tick has changed |
| Rows are added before the closing marker, and nothing else in the archive is rewritten | What the person adds there stays |
| Links are checked where notes are written | No output can link into a private folder or out of the notes folder. This includes an address in angle brackets, such as `<file:///…>`. Such a link, and any scheme other than `http`, `https` or `mailto`, becomes plain text |
| Bots use three commands and never the folder | Any AI can be swapped for another, and none needs access to mail, secrets or private folders |
| `boot`, `ask` and `capture` use no AI and no network | The same notes give every bot the same briefing |
| `boot` has a size limit, and its parts take turns until it is reached | A long to-do list cannot push out the brief, and what is left out is counted |
| `boot` shows older notes when there are none from today, and says so | A bot that is told nothing may guess |
| Captures go to `Inbox.md` in their own block | `0.capture` is private by default, and the assistant must not open it |
| The same capture twice in one day (UTC) is one row | A bot that got no reply can safely try again |
| `capture` holds a lock while it adds a row | Two bots may save at the same moment, and neither row may be lost |
| `setup` writes nothing before a yes, and the copy and the record go before everything else | A crash at any point can still be undone |
| `undo` follows the record and does not guess | It takes back what setup did and nothing else. It never opens the notes folder |
| What the person edited after setup is renamed and never removed | Their work is not ours to delete |
| A settings file is changed line by line, read again and compared | The standard library cannot write TOML. A file in an unusual form is refused and stays as it was |
| Each timer file names the settings file it was made for | That is how we know it is ours. A timer without that line, or for other settings, is left alone |
| The timer names the Python that ran setup | A scheduler has a short `PATH`, and may find a Python that cannot read TOML |
| Only `timers.py` starts a program, from a fixed list of commands and without a shell | A test compares the list, so nothing else can be started |
| The background is off unless chosen | It reads and writes without asking, so the person must know |
| WhatsApp is read by a program of its own, and a file is all that connects the two | The unofficial library and the many packages it needs stay out of the assistant, which needs only Python. If the reader breaks, one source is old and the rest goes on |
| The reader has no code to send with, and a check holds a list of what it may use | WhatsApp has no read-only sign-in, so the limit must be in our code |
| The reader never has a message to give when WhatsApp asks for one again | Sending again is sending |
| The reader answers `<status>` with a receipt | Without it WhatsApp holds back the chat messages. It is the only thing we add to what the library sends |
| Phone numbers become codes made with a key that stays in that folder | A number is not needed to tell people apart, and must not get into the notes |
| The library's log and the console are switched off in the reader | They print addresses and keys. The reader logs only its own fixed sentences and error codes |
| The reader stops if it cannot write | WhatsApp counts a message as delivered, so going on would lose it |
| If messages may go to an AI company is a setting of its own | Chats are other people's words. The commands cannot know who reads them, so setup keeps the bots of companies away |
| `run` holds a lock | The timer and the person may start it at the same moment, and two at once could lose a row of the archive |
| `doctor` uses no network | It can be run at any time. It checks the form of an address and the file of a password, and tries neither |

The sections below describe the older engine.

## 1. System Topology

```mermaid
flowchart LR
    Mail["Read-Only Mail & Calendar"] --> Twin["twin/ GTD Matter Engine"]
    OB["Open Brain MCP (Search Only)"] --> Twin
    Twin --> Shadow["ea_shadow/ LLM Runner (1 req / 8K tok)"]
    Shadow --> Broker["ActionBroker (PAUSE · Budget · DRY-RUN)"]
    Broker -->|"1010 DRY-RUN / 1000 EXEC"| Audit["broker-audit.jsonl"]
    Twin -->|"create-only"| Outbox["bot-inbox/ea/*.md"]
```

## 2. Architectural Decisions and Rejected Alternatives

| Decision | Why It Holds | Rejected Alternative |
|---|---|---|
| Containment outside model prompts | Prompt instructions cannot stop prompt injection from untrusted emails; `PAUSE`, `DRY_RUN`, and read-only mounts enforce boundaries in OS/Python code. | Prompt-only 'ask before sending' rules |
| Thread-to-Matter projection instead of per-email tasks | A 12-message email thread is one GTD matter whose state updates as replies arrive, preventing duplicate task explosion. | One task per unread email |
| Exit 78 fail-closed preflight (`ea_shadow/run.py`) | Refuses unattended execution until `SOURCE.md`, schedule, and credential boundaries are explicitly provisioned. | Silent fallback defaults on unconfigured hosts |

## 3. Data Flow and Failure Boundaries

1. **Configuration Boundary:** Startup validates `.env` variables and declarative config schemas before accepting traffic or running scheduled jobs.
2. **Adapter Boundary:** External services (databases, chat channels, HRMS, warehouses, or LLM providers) sit behind explicit adapter modules so failures stay isolated and testable with local mocks.
3. **Observability and Audit:** State transitions and job executions emit structured logs and deterministic status records rather than mutating state silently.

## 4. Scaling Notes

- **1x to 10x load:** Single-node Docker Compose or process supervisor handles standard team workloads with indexed database queries and bounded worker concurrency.
- **First bottleneck at 10x+:** High-frequency webhook or batch ingestion queues; mitigate by separating the stateless HTTP receiver from background worker processes sharing Redis or PostgreSQL locks.
