# Connect Gmail and Google Calendar

**Not tested against a live Google account.** The tests use small fake servers on the same computer. The steps on Google's side come from its help pages, read on 2026-12-26.

Both connections only read. Mail and calendar are off until you set them.

## Before you start

`turiya-assistant setup` asks for all the settings on this page, and you make the secret files yourself as shown here. By hand, set `owner.name` and `owner.email` in the [settings file](../README.md#settings). The address tells your own messages from other people's.

Never put a password or a private address in the settings file or on the command line. The assistant takes each one from an environment variable, or from a file that only you can open. The variable wins. The background timer does not see your environment variables, so it needs the file.

| Secret | Environment variable | Setting that names a file |
|---|---|---|
| App password for mail | `TURIYA_IMAP_PASSWORD` | `mail.password_file` |
| Private calendar address | `TURIYA_CALENDAR_ADDRESS` | `calendar.address_file` |

A file is refused if anyone else can open it, if it is a link, or if it is in a private folder.

## Gmail

This uses IMAP with an app password.

An app password opens your whole mailbox, not only for reading. The assistant only reads, but anyone who gets the password can do more. Google [advises against app passwords](https://support.google.com/accounts/answer/185833) where "Sign in with Google" is possible. The assistant does not offer that sign-in (OAuth) yet.

1. Turn on 2-Step Verification for your Google Account. App passwords need it.
2. Open <https://myaccount.google.com/apppasswords> and make one. The page is missing if you use a work or school account, Advanced Protection, or only security keys. Then this way does not work for you.
3. Save the 16 letters without spaces. Run this, paste them, press Enter, then Ctrl-D:

   ```bash
   mkdir -p ~/.config/turiya-assistant
   (umask 077; cat > ~/.config/turiya-assistant/mail-password)
   chmod 600 ~/.config/turiya-assistant/mail-password
   ```

4. Add this to the settings file:

   ```toml
   [mail]
   user = "you@gmail.com"
   password_file = "~/.config/turiya-assistant/mail-password"
   ```

It reads the inbox. To include the mail you sent, set `folder = "[Gmail]/All Mail"`. That name can differ if Gmail is not in English. For another mail provider, set `server` too. It must offer IMAP over TLS.

To stop, remove the `[mail]` lines and delete the file. Then remove the app password on Google's page. Changing your Google password also cancels it.

## Google Calendar

The [private address](https://support.google.com/calendar/answer/37648) lets anyone who has it read your calendar. It cannot be used to change anything.

1. Open Google Calendar on a computer. Choose Settings, then your calendar on the left, then **Integrate calendar**.
2. Copy the **Secret address in iCal format**. If it is missing on a work or school account, your administrator may have switched it off.
3. Save it in the same way as the password:

   ```bash
   (umask 077; cat > ~/.config/turiya-assistant/calendar-address)
   chmod 600 ~/.config/turiya-assistant/calendar-address
   ```

4. Add this to the settings file:

   ```toml
   [calendar]
   online = true
   address_file = "~/.config/turiya-assistant/calendar-address"
   ```

If the address gets out, use **Reset** on the same page. To use an exported `.ics` file and no network, set `calendar.file` instead.

**Repeating meetings show on each of their dates**, also when one was moved or called off. A few rare kinds of repeat are not read. The [known limits](PRD.md#6-known-limits) name them.

## Check it

```bash
bin/turiya-assistant settings   # shows what is on, and no secret
bin/turiya-assistant doctor     # checks the files and the form of the address, without the network
bin/turiya-assistant run        # shows how each source did
```

| What it says | What to do |
|---|---|
| `the mail server refused the sign-in` | Make a new app password. Check `mail.user` |
| `can be opened by others` | Run `chmod 600` on that file |
| `timed out` | Try again, or raise `sources.timeout` |
| `not a calendar` | The address opens a web page. Copy the iCal address again |
| `leads to a private network` | Only addresses on the open internet are used. For a calendar on your own network, export a file |
