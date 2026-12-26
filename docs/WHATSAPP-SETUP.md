# Connect WhatsApp

**Read this before you decide. WhatsApp does not support this, and your account could be restricted or banned.**

WhatsApp is off unless you choose it. The rest of the assistant works without it, and without Node.

**Not tested against a live WhatsApp account.** The tests use a stand-in for the library. Nobody has linked this version of the reader to an account yet.

## The risk

The reader is a small program that links to your account like WhatsApp Web does. It uses an unofficial library, [`@whiskeysockets/baileys`](https://github.com/WhiskeySockets/Baileys), at exactly version `7.0.0-rc14`.

Read [WhatsApp's Terms of Service](https://www.whatsapp.com/legal/terms-of-service) yourself. This is what the page said on 2026-12-26, in the version with the effective date January 4, 2021. A different text can apply where you live.

- It does not name linked-device libraries. It does rule out use of the service "in impermissible or unauthorized manners", also "through automated or other means".
- It rules out "any non-personal use of our Services unless otherwise authorized by us".
- It rules out to "reverse engineer, alter, modify, create derivative works from, decompile, or extract code from our Services", and to "collect information of or about our users in any impermissible or unauthorized manner".
- "If you violate our Terms or policies, we may take action with respect to your account, including disabling or suspending your account".

This is a summary and not legal advice. If losing the account would hurt you, do not use this.

**For a business or for automation**, WhatsApp has an official way: the [WhatsApp Business Platform](https://developers.facebook.com/docs/whatsapp/cloud-api), also called the Cloud API. It is for business numbers, and this assistant has no source for it.

## What it does and does not do

| | |
|---|---|
| Sends a chat message | Never. A test and a separate check in CI fail if a send call is in the code |
| Marks messages as read, or shows you as online | No |
| Sends technical receipts | **Yes, as every linked device does.** The library tells WhatsApp that a message has arrived, and asks for it again if it could not be read |
| Adds a receipt of its own | **Yes, one kind.** WhatsApp wants a receipt for each status post. Version `7.0.0-rc14` of the library does not give one, and WhatsApp then holds back your incoming messages. So `status-ack.js` calls `sendMessageAck`, which sends `<ack class="status">`. It is not a chat message, and it does not mark the status as viewed |
| Uses the network | To WhatsApp. At each connection it also asks `web.whatsapp.com`, or else `raw.githubusercontent.com`, for the current version number |
| Reads | Private and group chats that arrive while it is linked, and what WhatsApp sends of the last 90 days when you link. Not status posts, channels or broadcast lists |
| Keeps | Text, captions and file names. No photos, voice messages or files. A message to be seen once is noted without its words |

## Where your chats are

Everything stays in one folder on this computer, `~/.local/share/turiya-whatsapp`. Only you can open the folder (mode `0700`) and its files (`0600`).

| File | What is in it |
|---|---|
| `auth/` | The sign-in. **Whoever has it can read your chats and write as you.** Never copy it, share it or put it in a synced folder |
| `messages.jsonl` | The chats, one message on each line. Phone numbers of people are replaced by codes, but a number inside a message stays |
| `names.json` | The names of people and groups |
| `health.json` | When the reader was last connected. No names and no text |
| `key` | Makes the codes |

The log never holds a message, name, number or address. `turiya-assistant run` copies messages of the last days into your notes and into `.turiya-assistant/state.json` there. If you sync your notes, the chats go along.

**Sending chat text to an AI company is a separate question**, because chats are other people's words. `setup` asks it on its own, and the answer is no unless you say yes. After a no:

- `whatsapp.share_with_ai` is `false`, and `setup` does not offer or name the bot of a company.
- `boot`, `ask` and `run` remind you of it, and `doctor` reports a problem if such a bot is named in the settings.
- **The commands cannot see who reads their output.** If you gave Claude, Grok, Gemini or ChatGPT the instructions before, take them out yourself. The same holds if a company's AI can open your notes folder.

The answer still counts after you switch WhatsApp off, because the notes keep the older chats.

## Set it up

You need [Node.js](https://nodejs.org) 22.18 or newer, and only for the reader. Some of the packages under the library ask for that version.

**Licences.** The code of the reader is MIT, like the rest of this repo. `npm ci` also downloads packages of others with their own licences. One of them, `libsignal` 6.0.1, which the library depends on, is GPL-3.0. Look at that before you pass on a copy that includes it.

**Not yet tested live.** The install below skips the install scripts of packages. Whether the library and `protobufjs` then load and run has still to be checked against WhatsApp, with a spare number.

1. Install the library. `npm ci` takes exactly the versions in `package-lock.json`:

   ```bash
   cd readers/whatsapp
   npm ci --ignore-scripts
   ```

2. Start the reader in a terminal:

   ```bash
   npm start
   ```

   It shows a code. On your phone, open WhatsApp, then **Settings**, **Linked devices**, **Link a device**, and scan it. The code gives access to your chats, so show it to nobody.

3. Leave it running, and in another terminal choose `whatsapp` under sources:

   ```bash
   bin/turiya-assistant setup
   ```

By hand, set `owner.name` and add this to the settings file:

```toml
[whatsapp]
file = "~/.local/share/turiya-whatsapp/messages.jsonl"
share_with_ai = false
```

The assistant only reads that file. It never starts, stops or updates the reader. To keep the files elsewhere, set `TURIYA_WHATSAPP_DIR` to a full path when you start the reader.

## Keep it running

The reader only gets messages while it runs. WhatsApp keeps some for a while when it is off.

**Memory.** Readers of this kind that run for weeks can grow until the system stops them. `npm start` limits the memory of JavaScript to 512 MB with `--max-old-space-size=512`. The process needs some more than that, so a limit around it must be higher. These numbers are a careful start and have not been measured. After a stop the reader can simply start again: every message is written as it arrives.

On Linux, a systemd user service can do that. Save this as `~/.config/systemd/user/turiya-whatsapp.service` and change the two paths. `which node` shows the first one:

```ini
[Unit]
Description=Read-only WhatsApp reader for turiya-assistant

[Service]
WorkingDirectory=/full/path/to/readers/whatsapp
ExecStart=/full/path/to/node --max-old-space-size=512 src/sync.js
Restart=on-failure
RestartSec=60
RestartPreventExitStatus=3
MemoryMax=1G
UMask=0077
NoNewPrivileges=yes

[Install]
WantedBy=default.target
```

Then run `systemctl --user enable --now turiya-whatsapp`. Link the account in a terminal first: a service never shows the code. Run only one reader for each folder.

Exit code `3` means that it needs you, and starting again would not help: it is not linked, WhatsApp refused the account, or another reader uses the same sign-in. The log says which.

## Check it

`bin/turiya-assistant doctor` looks at the file and not at WhatsApp.

| What it says | What to do |
|---|---|
| `can be opened by others` | Run the `chmod 600` line that it shows |
| `is missing` | Start the reader once, or mend `whatsapp.file` |
| `The reader is not running, or is not connected` | Start it, and read what it says |
| `no message has come in for a day` | If your chats are usually busy, stop the reader and start it again |
| `Lines in the chat file that make no sense` | They are left out. The rest is used |

## Limits

- It reads the last 20 MB of the file and the newest 500 messages in `sources.days`. The file only grows. To start a new one, stop the reader and move `messages.jsonl` away.
- People choose their own name unless they are in your address book. Two people with the same name share one note, and somebody can use the name of a person you know.
- In a group, every "please" counts as asked of you.
- A later edit or deletion of a message is not seen.

## Stop it

1. On your phone, open **Linked devices**, choose the device and log it out.
2. Stop the reader. If you made the service: `systemctl --user disable --now turiya-whatsapp`.
3. Run `bin/turiya-assistant setup` and leave `whatsapp` out.

`turiya-assistant undo` never touches your chats, the sign-in or the reader. To remove them, delete `~/.local/share/turiya-whatsapp` yourself. Notes that hold chats stay until you delete them. After `undo` the settings no longer know about WhatsApp, so nothing reminds you of those chats before you give the notes to an AI company.
