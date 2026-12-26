"""Executive Assistant - Turiya version: setup, the background timer, doctor and undo.

Everything happens in a home folder made for the test, with a scheduler that only writes down what it is asked. The real
one is never started: one test runs the command itself, under the hook of test_assistant_demo that blocks any program.
Run: python3 -m unittest tests.test_assistant_setup -v
"""
import io, json, os, plistlib, re, subprocess, sys, tempfile, shutil, unittest
from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from turiya_assistant import cli, doctor, edit, guide, own, settings, timers  # noqa: E402
from turiya_assistant.settings import SettingsError, tomllib  # noqa: E402
from turiya_assistant.vault import RUN_LOCK, STATUS, Vault, VaultError  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = ROOT / "bin" / "turiya-assistant"
NOW = datetime(2026, 3, 2, 8, 30, tzinfo=timezone.utc)
SECRET = "zebra-secret"
REAL_RUN = subprocess.run  # every test takes it away from the program
AS_ROOT = os.getuid() == 0
SETTINGS = {"owner": {"name": "Alex Doe", "email": "alex@acme.example"}, "sources": {"days": 3}}


class Scheduler:
    """Knows if the timer is on, and writes down every command."""

    def __init__(self, broken=()):
        self.asked, self.on, self.broken = [], False, broken

    def __call__(self, argv):
        self.asked.append(argv)
        verb = next(w for w in argv[1:] if not w.startswith("--"))
        if verb in self.broken:
            return 1
        if verb in ("is-active", "print"):
            return 0 if self.on else 113 if verb == "print" else 3
        if verb in ("restart", "bootstrap"):
            self.on = True
        if verb in ("disable", "bootout"):
            self.on = False
        return 0


class Case(unittest.TestCase):
    KIND = timers.SYSTEMD

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "home & <co> 100% \"x\" $HOME"   # every sign that a timer file must escape
        self.home.mkdir()
        self.src = self.home / "src"
        self.src.mkdir()
        (self.src / "a.md").write_text("A note\n", encoding="utf-8")
        env = {"HOME": str(self.home), "TZ": "Europe/London", "PATH": "/nonexistent"}
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        for name in ("socket.create_connection", "socket.getaddrinfo"):
            stop = mock.patch(name, side_effect=AssertionError("the network was used"))
            stop.start()
            self.addCleanup(stop.stop)
        stop = mock.patch.object(subprocess, "run", side_effect=AssertionError("a program was started"))
        stop.start()
        self.addCleanup(stop.stop)
        self.scheduler = Scheduler()
        self.machine = timers.Machine(self.home, self.KIND, True, sys.executable, PROGRAM, self.scheduler, 501)
        self.folder = self.home / ".config" / "turiya-assistant"
        self.path = self.folder / "config.json"
        self.notes = self.home / "Notes"

    def config(self, raw=None, mode=0o600, path=None):
        path = path or self.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(raw if isinstance(raw, str) else json.dumps(raw or SETTINGS), encoding="utf-8")
        path.chmod(mode)
        return path

    def talk(self, answers=None):
        """A terminal that types these answers, and keeps what it shows."""
        self.shown, left = [], iter(answers or ())
        self.asked = []

        def ask(prompt):
            self.asked.append(prompt)
            try:
                return next(left)
            except StopIteration:
                raise EOFError from None
        return guide.Terminal(ask, self.shown.append)

    @property
    def out(self):
        return "\n".join(self.shown)

    def setup_(self, answers=None, code=0, given=None, vault=None, private=(), **kw):
        got = guide.setup(self.talk(answers), given, vault, private, self.machine, yes=answers is None, **kw)
        self.assertEqual(got, code, self.out)
        return self.out

    def undo(self, code=0, given=None, answers=None, **kw):
        got = guide.undo(self.talk(answers), given, self.machine, yes=answers is None, **kw)
        self.assertEqual(got, code, self.out)
        return self.out

    def background(self):
        """Setup with one source and the background timer. SETTINGS has the name already, so it is not asked."""
        self.config()
        # Notes, sources, its folder, private, AI, brief, background, write
        return self.setup_(["", "folder", "~/src", "", "", "06:30", "background", "y"])

    def snapshot(self, root=None, times=True):
        root = root or self.home
        return {p.relative_to(root).as_posix(): (p.is_symlink(), p.lstat().st_mode, p.read_bytes() if p.is_file() else None,
                                                 p.lstat().st_mtime_ns if times else 0) for p in root.rglob("*")}

    def timer_files(self):
        return [p for p in self.machine.files() if p.exists()]


class Mac:
    KIND = timers.LAUNCHD


class DryRun(Case):
    def test_yes_writes_nothing_and_asks_nothing(self):
        before = self.snapshot()
        out = self.setup_(dry_run=True)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual((self.asked, self.scheduler.asked), ([], []))
        for part in (str(self.notes), "config.", 'notes.folder = "~/Notes"', "Nothing was written"):
            self.assertIn(part, out)

    def test_a_dry_run_with_answers_shows_the_timer_and_writes_nothing(self):
        self.config()
        before = self.snapshot()
        out = self.setup_(["", "folder", "~/src", "", "", "", "background"], dry_run=True)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.scheduler.asked, [])
        for path in self.machine.files():
            self.assertIn(str(path), out)

    def test_a_dry_run_of_undo_changes_nothing(self):
        self.background()
        before, asked = self.snapshot(), len(self.scheduler.asked)
        self.assertIn("Nothing was changed", self.undo(dry_run=True))
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.scheduler.asked), asked)

    def test_a_dry_run_with_a_timer_there_only_asks_if_it_is_on(self):
        self.background()
        asked = len(self.scheduler.asked)
        self.assertNotIn("start   the background timer", self.setup_(dry_run=True))
        self.assertTrue(all({"is-active", "print"} & set(argv) for argv in self.scheduler.asked[asked:]))

    def test_a_stopped_timer_is_shown_and_not_started_by_a_dry_run(self):
        self.background()
        self.scheduler.on = False
        before, asked = self.snapshot(), len(self.scheduler.asked)
        self.assertIn("start   the background timer", self.setup_(dry_run=True))
        self.assertEqual((self.snapshot(), self.scheduler.on), (before, False))
        self.assertTrue(all({"is-active", "print"} & set(argv) for argv in self.scheduler.asked[asked:]))


class DryRunOnMac(Mac, DryRun):
    pass


class Setup(Case):
    def settings_file(self):
        return next(self.folder / n for n in settings.NAMES if (self.folder / n).exists())

    def test_fresh_with_yes(self):
        out = self.setup_()
        path = self.settings_file()
        self.assertEqual(path.suffix, ".toml" if tomllib else ".json")
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.notes.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(self.notes.iterdir()), [])
        self.assertEqual((self.timer_files(), self.scheduler.asked), ([], []))   # the background is off unless chosen
        now = settings.load()
        self.assertEqual((now.vault, now.brief, now.open_brain, now.mail, now.bots), (self.notes, "07:00", False, None, ()))
        for step in range(1, 7):
            self.assertIn(f"Step {step} of 6", out)
        self.assertIn("turiya-assistant undo", out)

    def test_twice_changes_no_file(self):
        for first in (self.setup_, self.background):
            with self.subTest(first=first.__name__):
                shutil.rmtree(self.folder, ignore_errors=True)
                first()
                before, asked = self.snapshot(), len(self.scheduler.asked)
                self.assertIn("Nothing needs to change", self.setup_())
                self.assertEqual(self.snapshot(), before)
                verbs = {"is-active", "print"}
                self.assertTrue(all(verbs & set(argv) for argv in self.scheduler.asked[asked:]))

    def test_the_same_answers_twice_change_no_file(self):
        self.background()
        before = self.snapshot()
        self.setup_(["", "folder", "~/src", "", "", "06:30", "background"])
        self.assertEqual(self.snapshot(), before)

    def test_a_stopped_timer_starts_only_after_a_yes(self):
        self.background()
        self.scheduler.on = False
        before = self.snapshot()
        same = ["", "", "", "", "", "", ""]
        self.assertIn("start   the background timer", self.setup_([*same, "n"]))
        self.assertIn("Write this?", self.asked[-1])
        self.assertEqual((self.snapshot(), self.scheduler.on), (before, False))
        self.setup_([*same, "y"])
        self.assertEqual((self.snapshot(), self.scheduler.on), (before, True))

    def test_the_account_name_is_not_written_unasked(self):
        with mock.patch.object(guide, "_account_name", return_value="Sam Account"):
            self.setup_()
        self.assertIsNone(settings.load().owner)

    def test_no_ai_takes_the_company_bots_out_and_keeps_your_own_names(self):
        self.config({**SETTINGS, "bots": {"names": ["grok", "Mine", "Claude"]}})
        self.setup_(["", "", "", "none", "", "y"])
        self.assertEqual(settings.load().bots, ("Mine",))

    def test_a_folder_to_read_can_be_replaced_or_forgotten(self):
        for name in ("new", "kept"):
            (self.home / name).mkdir()
        self.config({**SETTINGS, "folder": {"paths": ["~/gone", "~/kept"]}})
        self.setup_(["", "folder", "", "~/new", "", "", "", "", "y"])
        self.assertIn("Give a folder that is there", self.out)
        self.assertEqual(settings.load().folders, (self.home / "new", self.home / "kept"))
        self.setup_(["", "folder", "NONE", "", "", "", "y"])
        self.assertEqual((settings.load().folders, settings.load().off), ((), ("folder",)))

    def test_enter_takes_the_usual_secret_file_when_a_variable_was_used(self):
        raw = {**SETTINGS, "mail": {"user": "alex@acme.example"}, "calendar": {"online": True}}
        os.environ.update(TURIYA_IMAP_PASSWORD=SECRET, TURIYA_CALENDAR_ADDRESS="https://calendar.example/x")
        self.config(raw)
        self.setup_(code=0)
        self.assertNotIn("password_file", self.path.read_text(encoding="utf-8"))
        self.setup_(["", "calendar, mail", "", "", "", "", "", "", "", "", "y"], code=1)
        now = settings.load()
        self.assertEqual((now.mail.password_file, now.calendar_address_file),
                         (self.folder / "mail-password", self.folder / "calendar-address"))

    def test_words_are_read_in_any_case(self):
        self.config({**SETTINGS, "bots": {"names": ["grok"]}})
        self.setup_(["", "calendar", "Online", "", "None", "company", "", "", "", "y"], code=1)
        self.assertTrue(settings.load().calendar_online)
        self.assertEqual((settings.load().bots, settings.load().private), (("grok",), ("private", "0.capture")))
        self.assertFalse(any("goes to" in prompt for prompt in self.asked))

    def test_a_calendar_in_a_private_folder_is_not_looked_at(self):
        (self.home / "private").mkdir()
        (self.home / "private" / "a.ics").write_text("BEGIN:VCALENDAR\n", encoding="utf-8")
        with mock.patch.object(Path, "is_file", side_effect=AssertionError("looked at")):
            with self.assertRaisesRegex(VaultError, "private folder"):
                guide._calendar("~/private/a.ics", ("private",))

    def test_at_most_seven_questions(self):
        self.background()
        self.assertEqual(sorted(set(re.findall(r"(\d) of 7\.", self.out))), list("1234567"))

    def test_nothing_is_written_without_a_yes(self):
        self.config()
        before = self.snapshot()
        for last in ("n", "", None):
            with self.subTest(last=last):
                answers = ["", "", "", "", "", *([] if last is None else [last])]
                self.setup_(answers, code=2 if last is None else 0)
                self.assertIn("Nothing was changed", self.out)
                self.assertEqual(self.snapshot(), before)

    def test_existing_settings_are_merged_and_backed_up(self):
        raw = '{"sources": {"days": 3},\n   "owner": {"email": "alex@acme.example", "name": "Alex Doe"}}'
        self.config(raw, mode=0o640)
        self.setup_()
        new = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(new, {**json.loads(raw), "notes": {"folder": "~/Notes"}, "time": {"brief": "07:00"}})
        backup = own.backup_path(self.path)
        self.assertEqual((backup.read_text(encoding="utf-8"), backup.stat().st_mode & 0o777), (raw, 0o600))
        self.undo()
        self.assertEqual((self.path.read_text(encoding="utf-8"), self.path.stat().st_mode & 0o777), (raw, 0o640))
        self.assertEqual([p.name for p in self.folder.iterdir()], ["config.json"])

    def test_the_first_backup_stays_when_setup_changes_the_file_again(self):
        self.config()
        first = self.path.read_bytes()
        self.setup_()
        self.setup_(vault=self.home / "Other")
        self.assertEqual(own.backup_path(self.path).read_bytes(), first)
        self.undo()
        self.assertEqual(self.path.read_bytes(), first)

    def test_damaged_or_wrong_settings_are_refused_and_left_alone(self):
        for raw in ("{", "[]", '{"notes": {"privat": ["Family"]}}', '{"other": {}}'):
            with self.subTest(raw=raw):
                self.config(raw)
                before = self.snapshot()
                with self.assertRaises(SettingsError):
                    self.setup_()
                self.assertEqual(self.snapshot(), before)

    def test_links_are_refused_and_not_followed(self):
        real = self.home / "real"
        real.mkdir()
        (real / "file").write_text("{}", encoding="utf-8")
        cases = {
            "settings": lambda: (self.folder.mkdir(parents=True), self.path.symlink_to(real / "file")),
            "settings folder": lambda: (self.folder.parent.mkdir(), self.folder.symlink_to(real)),
            "backup": lambda: (self.config(), own.backup_path(self.path).symlink_to(real / "file")),
            "record": lambda: (self.config(), own.record_path(self.path).symlink_to(real / "file")),
            "notes": lambda: self.notes.symlink_to(real)}
        for name, make in cases.items():
            with self.subTest(name=name):
                make()
                before = self.snapshot()
                with self.assertRaisesRegex(VaultError, "link"):
                    self.setup_()
                self.assertEqual(self.snapshot(), before)
                for path in (self.folder, self.notes):
                    path.unlink() if path.is_symlink() else shutil.rmtree(path, ignore_errors=True)
                shutil.rmtree(self.home / ".config", ignore_errors=True)

    def test_the_file_is_never_opened_through_a_link(self):
        """Also when the check before it is fooled."""
        self.folder.mkdir(parents=True)
        self.path.symlink_to(self.src / "a.md")
        with mock.patch.object(own, "no_links"), self.assertRaises(OSError):
            own.read(self.path, self.home)

    def test_a_private_home_or_unlikely_notes_folder_is_refused(self):
        (self.home / "private").mkdir()
        (self.home / "file").write_text("x", encoding="utf-8")
        for bad, why in (("private/Notes", "private folder"), ("", "folder of its own"), ("file", "not a folder"),
                         ("typo/Notes", "no folder at")):
            with self.subTest(bad=bad), self.assertRaisesRegex(VaultError, why):
                self.setup_(vault=self.home / bad)
        self.assertFalse(self.folder.exists())

    def test_whatsapp_cannot_be_switched_on(self):
        self.config()
        self.setup_(["", "whatsapp", "folder, WhatsApp", "none", "", "", "", "y"])
        self.assertEqual(self.out.count("WhatsApp comes in a later build"), 2)
        self.assertNotIn("whatsapp", self.path.read_text(encoding="utf-8").casefold())

    def test_an_answer_that_cannot_be_used_is_asked_again(self):
        self.config()
        self.setup_(["relative", "", "folder", "~/nowhere", "~/src", "a/b", "", "robot", "", "7am", "24:00", "07:30", "", "y"])
        self.assertEqual(settings.load().brief, "07:30")
        self.assertEqual(settings.load().folders, (self.src,))

    def test_a_folder_chosen_before_cannot_be_made_private(self):
        self.config()
        self.setup_(["", "folder", "~/src", "SRC", "Notes", "Family", "", "", "", "y"])
        self.assertEqual(settings.load().private, ("private", "0.capture", "Family"))

    def test_mail_and_calendar_are_set_without_their_secrets(self):
        # Notes, sources, calendar, its file, mail user, its file, own name, own address, private, AI, brief, background, write
        out = self.setup_(["", "calendar, mail", "online", "", "alex@acme.example", "", "Alex Doe", "", "", "", "", "", "y"], code=1)
        now = settings.load()
        self.assertTrue(now.calendar_online)
        self.assertEqual(now.mail.password_file, self.folder / "mail-password")
        self.assertEqual(now.owner.email, "alex@acme.example")
        self.assertIn("something still needs you", out)   # the two files are not there yet
        self.assertIn("GOOGLE-SETUP.md", out)

    def test_the_company_is_named_and_asked_about_first(self):
        self.config()
        for bot, (name, company) in guide.BOTS.items():
            with self.subTest(bot=bot):
                self.config()
                self.setup_(["", "", "", "company", "", bot, "n", "y"], code=0)
                self.assertTrue(any(f"goes to {company}" in prompt for prompt in self.asked))
                self.assertEqual(settings.load().bots, ())
                self.undo()
                self.setup_(["", "", "", "company", "", bot, "y", "y"])
                self.assertEqual(settings.load().bots, (name,))
                self.assertIn(f"{bot}.md", self.out)
                self.assertTrue((ROOT / "docs" / "bots" / f"{bot}.md").is_file())
                self.undo()

    def test_no_ai_means_no_bot(self):
        self.config()
        self.setup_(["", "", "", "none", "", "y"])
        self.assertEqual(settings.load().bots, ())
        self.assertIn("no AI in it and sends no text to any company", self.out)

    def test_a_source_that_is_left_out_is_switched_off_and_its_settings_stay(self):
        self.background()
        self.setup_(["", "none", "", "", "", "y"])
        now = settings.load()
        self.assertEqual((now.off, now.folders), (("folder",), (self.src,)))
        self.setup_(["", "folder", "", "", "", "", "manual", "y"])
        self.assertEqual(settings.load().off, ())

    def test_the_calendar_can_change_from_online_to_a_file_and_back(self):
        ics = self.home / "work.ics"
        ics.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR\n", encoding="utf-8")
        self.config({**SETTINGS, "calendar": {"online": True, "address_file": "~/x"}})
        self.setup_(["", "calendar", "~/work.ics", "", "", "", "", "y"])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["calendar"], {"file": "~/work.ics"})
        self.setup_(["", "calendar", "online", "~/x", "", "", "", "", "y"], code=1)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["calendar"], {"online": True, "address_file": "~/x"})

    def test_obsidian_is_asked_for_its_own_list_and_nothing_is_searched(self):
        vaults = [self.home / name for name in ("Mine", "private", "gone")]
        for path in vaults[:2]:
            path.mkdir()
        listed = self.home / ".config" / "obsidian" / "obsidian.json"
        listed.parent.mkdir(parents=True)
        listed.write_text(json.dumps({"vaults": {str(n): {"path": str(p)} for n, p in enumerate(vaults)}}), encoding="utf-8")
        self.setup_()
        self.assertEqual(settings.load().vault, vaults[0])
        for damaged in ("{", "[]", '{"vaults": [1]}', '{"vaults": {"a": 1}}'):
            listed.write_text(damaged, encoding="utf-8")
            self.assertEqual(guide._obsidian(self.home, ("private",)), [])
        listed.write_text(json.dumps({"vaults": {"a": {"path": str(vaults[1])}, "b": {"path": "a\x00b"}}}), encoding="utf-8")
        with mock.patch.object(os.path, "isdir", side_effect=AssertionError("looked at")):
            self.assertEqual(guide._obsidian(self.home, ("private",)), [])
        real = listed.with_name("real.json")
        real.write_text(json.dumps({"vaults": {"a": {"path": str(vaults[0])}}}), encoding="utf-8")
        listed.unlink()
        listed.symlink_to(real)
        self.assertEqual(guide._obsidian(self.home, ("private",)), [])
        listed.unlink()
        listed.write_bytes(real.read_bytes() + b" " * own.MAX_BYTES)
        self.assertEqual(guide._obsidian(self.home, ("private",)), [])

    def test_a_path_with_two_dots_is_refused(self):
        for kw in ({"given": Path("~/sub/../x.json")}, {"vault": self.home / "sub" / ".." / "Notes"}):
            with self.subTest(kw=kw), self.assertRaisesRegex(VaultError, r"without \.\."):
                self.setup_(**kw)

    def test_a_settings_file_somewhere_else(self):
        path = self.home / "else where" / "my.json"
        self.setup_(given=path)
        self.assertEqual(settings.load(path).vault, self.notes)
        self.assertFalse(self.folder.exists())
        self.assertIn(own.shell_word(path), self.out)
        self.undo(given=path)
        self.assertEqual(list(path.parent.iterdir()), [])

    def test_a_change_while_the_questions_are_open_stops_the_write(self):
        self.config()
        found = guide.detect(self.path, self.machine)
        plan = guide.make_plan(guide.recommend(found), found, self.machine)
        self.config({**SETTINGS, "time": {"zone": "Etc/UTC"}})
        before = self.snapshot()
        with self.assertRaisesRegex(VaultError, "changed by something else"):
            guide.write(plan, found, self.machine)
        self.assertEqual(self.snapshot(), before)

    def test_after_a_crash_undo_still_works(self):
        """The write stops at every point in turn."""
        for stop_at in range(1, 7):
            with self.subTest(stop_at=stop_at):
                shutil.rmtree(self.home / ".config", ignore_errors=True)
                self.config()
                first, real, calls = self.path.read_bytes(), own.write, []

                def write(*args, **kw):
                    calls.append(args)
                    if len(calls) == stop_at:
                        raise OSError(28, "disk full", str(args[0]))
                    return real(*args, **kw)
                with mock.patch.object(own, "write", write):
                    try:
                        self.setup_(["", "folder", "~/src", "", "", "", "background", "y"])
                    except OSError:
                        pass
                self.undo()
                self.assertEqual(self.path.read_bytes(), first)
                self.assertEqual(self.timer_files(), [])
                self.assertEqual([p.name for p in self.folder.iterdir()], ["config.json"])


@unittest.skipUnless(tomllib, "TOML needs Python 3.11")
class Toml(Case):
    TEXT = ('# mine\n[owner]\nname = "Alex Doe"  # me\nemail = "alex@acme.example"\n\n[notes]   # where\n'
            'private = [\n  "Family",\n  "a # b",\n]\n\n[ "time" ]\nzone = "auto"  # as "here"\n\n# the end\n')

    def test_only_the_lines_that_change_are_touched(self):
        path = self.config(self.TEXT, path=self.folder / "config.toml")
        self.setup_(private=("Diary",))
        self.assertEqual(path.read_text(encoding="utf-8"), self.TEXT.replace(
            '[\n  "Family",\n  "a # b",\n]\n', '["Family", "a # b", "Diary"]\nfolder = "~/Notes"\n').replace(
            'zone = "auto"  # as "here"\n', 'zone = "auto"  # as "here"\nbrief = "07:00"\n'))
        self.undo()
        self.assertEqual(path.read_text(encoding="utf-8"), self.TEXT)

    def test_comments_and_line_ends_stay(self):
        for end in ("\n", "\r\n"):
            text = self.TEXT.replace("\n", end)
            new = edit.change(text, tomllib.loads(text), {("time", "zone"): "Etc/UTC", ("owner", "email"): None}, False)
            self.assertEqual(new, text.replace('"auto"', '"Etc/UTC"').replace(f'email = "alex@acme.example"{end}', ""))

    def test_a_form_that_cannot_be_changed_safely_is_refused(self):
        for text in ('notes = {folder = "~/A"}\n', 'notes.folder = "~/A"\n'):
            with self.subTest(text=text), self.assertRaisesRegex(SettingsError, "Change these settings yourself"):
                edit.change(text, tomllib.loads(text), {("notes", "folder"): "~/B"}, False)
        text = '[bots]\nnames = ["""\n[notes]\nfolder = 1\n"""]\n\n[notes]\nfolder = "~/A"\n'   # a setting inside a text
        with self.assertRaises(SettingsError):
            edit.change(text, tomllib.loads(text), {("notes", "folder"): "~/B"}, False)

    def test_odd_paths_survive(self):
        for value in ('~/a "b" \\ c', "~/é 漢", "~/a#b", "~/'x'"):
            new = edit.change("", {}, {("notes", "folder"): value}, False)
            self.assertEqual(tomllib.loads(new), {"notes": {"folder": value}})


class Timers(Case):
    def words(self, line):
        """What systemd makes of an ExecStart line."""
        words = [re.sub(r"\\(.)", r"\1", w).replace("%%", "%") for w in re.findall(r'"((?:[^"\\]|\\.)*)"', line)]
        return [words[0], *(w.replace("$$", "$") for w in words[1:])]

    def test_setup_makes_the_timer_and_starts_it(self):
        out = self.background()
        self.assertEqual(self.timer_files(), self.machine.files())
        self.assertTrue(self.scheduler.on)
        for path in self.timer_files():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.check_files({p.name: p.read_bytes() for p in self.timer_files()})
        self.assertIn("every 15 minutes", out)
        self.assertIn("It sends nothing", out)

    def check_files(self, files):
        service, timer = files["turiya-assistant.service"].decode(), files["turiya-assistant.timer"].decode()
        line = re.search(r"^ExecStart=(.*)$", service, re.M)[1]
        self.assertEqual(self.words(line), [sys.executable, str(PROGRAM), "run", "--settings", str(self.path)])
        self.assertIn("100%% ", line)
        self.assertIn("$$HOME", line)
        for part in ("OnBootSec=2min", "OnUnitActiveSec=15min", "OnCalendar=*-*-* 06:30:00", "Persistent=true",
                     "WantedBy=timers.target"):
            self.assertIn(f"\n{part}\n", timer)

    def test_a_path_with_a_line_end_or_control_code_is_refused(self):
        for bad in ("/a\nExecStart=/bin/x", "/a\rb", "/a\x00b", "/a\x1bb", "/a\x85b", "/a\u2028b", "/a\udc80b"):
            for make in (timers.systemd, timers.launchd):
                with self.subTest(bad=bad, make=make.__name__):
                    for args in ((bad, PROGRAM, self.path), ("/p", Path(bad), self.path), ("/p", PROGRAM, Path(bad))):
                        with self.assertRaises(VaultError):
                            make(*args, "07:00")
            with self.assertRaises(VaultError):
                own.no_links(Path(bad), self.home)
        for make in (timers.systemd, timers.launchd):
            with self.assertRaisesRegex(VaultError, "full path"):
                make("", PROGRAM, self.path, "07:00")

    def test_a_python_that_systemd_cannot_name_is_refused(self):
        for ch in "\"'\\":
            with self.assertRaisesRegex(VaultError, "quote or backslash"):
                timers.systemd(f"/a{ch}b/python3", PROGRAM, self.path, "07:00")

    def test_a_shell_string_in_a_path_stays_one_word(self):
        path = Path("/a'; rm -rf ~; \"$(x)\" `y` && z.json")
        made = timers.systemd("/p", PROGRAM, path, "07:00")["turiya-assistant.service"].decode()
        self.assertEqual(self.words(re.search(r"^ExecStart=(.*)$", made, re.M)[1])[-1], str(path))
        self.assertEqual(plistlib.loads(timers.launchd("/p", PROGRAM, path, "07:00")["dev.turiya.assistant.plist"])
                         ["ProgramArguments"], ["/p", str(PROGRAM), "run", "--settings", str(path)])

    def test_a_timer_that_is_not_ours_is_never_touched(self):
        self.config()
        path = self.machine.files()[0]
        path.parent.mkdir(parents=True)
        for text in ("[Unit]\nDescription=my own\n", "", "<?xml", "<plist><dict/></plist>", timers.MARK + "{", timers.MARK + "[]\n"):
            with self.subTest(text=text):
                path.write_text(text, encoding="utf-8")
                before = path.read_bytes(), path.stat().st_mtime_ns
                self.setup_(["", "folder", "~/src", "", "", "", "y"])         # question 7 is not asked
                self.assertIn("I leave it alone", self.out)
                self.assertIn("not from setup", self.undo())
                self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
        self.assertEqual(self.scheduler.asked, [])

    def test_a_timer_for_other_settings_is_left_alone_and_named(self):
        self.background()
        other = self.home / "other.json"
        before = self.snapshot(self.machine.folder)
        self.config(path=other)
        self.setup_(["", "folder", "~/src", "", "", "", "y"], given=other)
        self.assertIn(str(self.path), self.undo(given=other))
        self.assertEqual(self.snapshot(self.machine.folder), before)

    def test_links_on_the_way_to_the_timer_are_refused(self):
        self.config()
        real = self.home / "real"
        real.mkdir()
        self.machine.folder.parent.mkdir(parents=True, exist_ok=True)
        self.machine.folder.symlink_to(real)
        self.setup_(["", "folder", "~/src", "", "", "", "y"])
        self.assertIn("is a link", self.out)
        self.machine.folder.unlink()
        self.machine.folder.mkdir()
        self.machine.files()[0].symlink_to(self.src / "a.md")
        self.setup_(["", "", "", "", "", ""])
        self.assertEqual((list(real.iterdir()), (self.src / "a.md").read_text()), ([], "A note\n"))

    def test_an_edited_timer_is_not_replaced_and_undo_keeps_it(self):
        self.background()
        path = self.machine.files()[-1]
        edited = path.read_bytes().replace(b"15min", b"60min").replace(b"900", b"3600")
        path.write_bytes(edited)
        with self.assertRaisesRegex(VaultError, "was edited after setup"):
            self.setup_()
        self.undo()
        self.assertFalse(self.scheduler.on)
        self.assertEqual(self.timer_files(), [])
        self.assertEqual(path.with_name(path.name + ".kept").read_bytes(), edited)

    def test_back_to_manual_takes_the_timer_away(self):
        self.background()
        self.setup_(["", "", "", "", "", "", "manual", "y"])
        self.assertEqual((self.timer_files(), self.scheduler.on), ([], False))
        self.assertIsNone(own.load_record(self.path, self.home)["timer"])

    def test_a_new_time_or_a_moved_program_updates_the_timer(self):
        self.background()
        self.setup_(["", "", "", "", "", "08:15", "background", "y"])
        self.assertTrue(any(b"08:15" in p.read_bytes() or b"<integer>8</integer>" in p.read_bytes() for p in self.timer_files()))
        self.machine = replace(self.machine, python="/another/python")    # the one that works stays
        before = self.snapshot()
        self.setup_()
        self.assertEqual(self.snapshot(), before)

    def test_a_scheduler_that_says_no_is_reported(self):
        self.config()
        self.scheduler.broken = ("restart", "bootstrap")
        self.setup_(["", "folder", "~/src", "", "", "", "background", "y"], code=1)
        self.assertIn("could not be switched on", self.out)
        self.assertIn(timers.by_hand(self.machine), self.out)
        self.undo()
        self.assertEqual(self.timer_files(), [])

    def test_a_timer_that_cannot_be_switched_off_stops_undo(self):
        self.background()
        wants = self.machine.folder / "timers.target.wants"
        if self.KIND == timers.SYSTEMD:                                       # what `systemctl enable` makes
            wants.mkdir()
            (wants / "turiya-assistant.timer").symlink_to(self.machine.files()[1])
        self.scheduler.broken = ("disable", "bootout")
        before = self.snapshot()
        with mock.patch.object(timers, "sleep"), self.assertRaisesRegex(VaultError, "could not be switched off"):
            self.undo()
        self.assertEqual(self.snapshot(), before)

    def test_a_scheduler_that_cannot_be_asked_stops_undo(self):
        """No answer is not the same as "off"."""
        self.background()
        before = self.snapshot()
        with mock.patch.object(self.scheduler.__class__, "__call__", return_value=None), mock.patch.object(timers, "sleep"):
            with self.assertRaisesRegex(VaultError, "could not be switched off"):
                self.undo()
        self.assertEqual(self.snapshot(), before)

    def test_a_timer_that_stays_on_stops_undo_without_the_link(self):
        self.background()
        self.scheduler.broken = ("disable", "bootout")                        # and there is no link from `enable`
        with mock.patch.object(timers, "sleep"), self.assertRaisesRegex(VaultError, "could not be switched off"):
            self.undo()
        self.assertEqual(self.timer_files(), self.machine.files())

    def test_manual_changes_nothing_if_the_timer_stays_on(self):
        self.background()
        self.scheduler.broken = ("disable", "bootout")
        before = self.snapshot()
        with mock.patch.object(timers, "sleep"), self.assertRaisesRegex(VaultError, "could not be switched off"):
            self.setup_(["", "", "", "", "", "09:09", "manual", "y"])
        self.assertEqual(self.snapshot(), before)

    def test_a_reload_that_fails_is_reported_and_setup_goes_on(self):
        self.background()
        self.scheduler.broken = ("restart", "bootout")
        with mock.patch.object(timers, "sleep"):
            self.setup_(["", "", "", "", "", "09:09", "background", "y"], code=1)
        self.assertIn(timers.by_hand(self.machine), self.out)
        self.assertIn("Step 6 of 6", self.out)

    def test_after_a_crash_while_the_timer_changes_both_ways_work(self):
        for stop_at in range(1, 7):
            for way in ("undo", "setup"):
                with self.subTest(stop_at=stop_at, way=way):
                    shutil.rmtree(self.machine.folder, ignore_errors=True)
                    shutil.rmtree(self.folder, ignore_errors=True)
                    self.background()
                    real, calls = own.write, []

                    def write(*args, **kw):
                        calls.append(args)
                        if len(calls) == stop_at:
                            raise OSError(28, "disk full", str(args[0]))
                        return real(*args, **kw)
                    answers = ["", "", "", "", "", "08:15", "background", "y"]
                    with mock.patch.object(own, "write", write):
                        try:
                            self.setup_(answers)
                        except OSError:
                            pass
                    if way == "setup":
                        self.setup_([*answers])
                        self.assertEqual(settings.load().brief, "08:15")
                    self.undo()
                    self.assertEqual(self.timer_files(), [])
                    self.assertEqual([p.name for p in self.machine.folder.iterdir()], [])
                    self.assertEqual([p.name for p in self.folder.iterdir()], ["config.json"])

    def test_yes_leaves_a_timer_that_is_right_alone(self):
        self.background()
        before = self.snapshot()
        with mock.patch.object(self, "machine", replace(self.machine, available=False)):
            self.setup_()
        self.assertEqual(self.snapshot(), before)
        self.config({**json.loads(self.path.read_text(encoding="utf-8")), "sources": {"off": ["folder"]}})
        self.setup_()
        self.assertEqual(self.timer_files(), self.machine.files())

    def test_no_source_or_no_scheduler_means_no_timer(self):
        self.config()
        self.setup_(["", "none", "", "", "", "y"])
        self.assertIn("nothing to read", self.out)
        self.machine = replace(self.machine, available=False)
        self.setup_(["", "folder", "~/src", "", "", "", "y"])
        self.assertIn("No scheduler", self.out)
        self.assertEqual(self.timer_files(), [])

    def test_a_program_that_is_missing_or_hangs_is_no_crash(self):
        for error in (FileNotFoundError(), PermissionError(), subprocess.TimeoutExpired("x", 1)):
            with mock.patch.object(subprocess, "run", side_effect=error):
                self.assertIsNone(timers.start_program(("systemctl", "--user", "daemon-reload")))


class Schedulers(Case):
    def test_an_answer_that_is_no_answer_is_not_off(self):
        wants = self.machine.folder / "timers.target.wants"
        self.assertFalse(wants.exists())
        for kind, available, code in ((timers.SYSTEMD, True, 1), (timers.LAUNCHD, True, 1), (timers.LAUNCHD, True, 5),
                                      (timers.LAUNCHD, False, 1)):
            with self.subTest(kind=kind, available=available, code=code):
                machine = replace(self.machine, kind=kind, available=available, runner=lambda argv: code)
                self.assertIsNone(timers.active(machine))
                with mock.patch.object(timers, "sleep"), self.assertRaisesRegex(VaultError, "could not be switched off"):
                    timers.stop(machine)

    def test_without_launchctl_nothing_is_asked(self):
        asked = []
        machine = replace(self.machine, kind=timers.LAUNCHD, available=False, runner=asked.append)
        with self.assertRaisesRegex(VaultError, "could not be switched off"):
            timers.stop(machine)
        self.assertEqual(asked, [])

    def test_launchctl_113_is_off(self):
        machine = replace(self.machine, kind=timers.LAUNCHD, runner=lambda argv: 113)
        self.assertIs(timers.active(machine), False)
        timers.stop(machine)

    def test_only_a_scheduler_is_started(self):
        for argv in ((), ("sh", "-c", "true"), ("/bin/systemctl",)):
            with self.subTest(argv=argv), self.assertRaisesRegex(ValueError, "not a scheduler"):
                timers.start_program(argv)

    def test_a_brief_that_is_no_time_makes_no_timer(self):
        for make in (timers.systemd, timers.launchd):
            for bad in ("7:00", "24:00", "07:00\nExecStart=/bin/x", ""):
                with self.subTest(make=make.__name__, bad=bad), self.assertRaisesRegex(VaultError, "time such as"):
                    make("/p", PROGRAM, self.path, bad)

    def test_a_folder_is_not_a_scheduler_program(self):
        (self.home / "bin" / "launchctl").mkdir(parents=True)
        os.environ["PATH"] = str(self.home / "bin")
        self.assertFalse(timers._available(timers.LAUNCHD))


class HalfOurs(Case):
    def test_a_timer_of_somebody_else_stays_on_beside_our_service(self):
        self.background()
        theirs = self.machine.files()[1]
        theirs.write_text("[Timer]\nOnCalendar=daily\n", encoding="utf-8")
        self.undo()
        self.assertTrue(self.scheduler.on)
        self.assertEqual(self.timer_files(), [theirs])

    def test_a_systemd_that_cannot_be_reached_is_not_off(self):
        for code, on in ((0, True), (3, False), (4, False), (1, None), (None, None)):
            self.assertEqual(timers.active(replace(self.machine, runner=lambda argv: code)), on)


class TimersOnMac(Mac, Timers):
    def check_files(self, files):
        data = plistlib.loads(files["dev.turiya.assistant.plist"])
        self.assertEqual(data, {"Label": "dev.turiya.assistant", "RunAtLoad": True, "StartInterval": 900,
                                "StartCalendarInterval": {"Hour": 6, "Minute": 30}, "ProcessType": "Background",
                                "ProgramArguments": [sys.executable, str(PROGRAM), "run", "--settings", str(self.path)],
                                timers.KEY: str(self.path)})
        self.assertIn(b"&amp; &lt;co&gt;", files["dev.turiya.assistant.plist"])
        self.assertIn(("launchctl", "bootstrap", "gui/501", str(self.machine.files()[0])), self.scheduler.asked)


class Undo(Case):
    def own_notes(self):
        """Notes of the person and of the assistant, a link, an empty folder and a private one."""
        Vault(self.notes).write_blocks("To-do.md", {"todo": "- [ ] A task"})
        for rel in ("Mine.md", "private/diary.md", ".obsidian/app.json", "Deep/er/x.md"):
            (self.notes / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.notes / rel).write_bytes(b"\xff my own \r\n")
        (self.notes / "Empty").mkdir()
        (self.notes / "link").symlink_to("Mine.md")

    def test_everything_goes_back_and_the_notes_stay(self):
        self.config(mode=0o644)
        before = self.path.read_bytes()
        self.setup_(["", "folder", "~/src", "", "", "", "background", "y"])
        self.own_notes()
        notes, inode = self.snapshot(self.notes), self.notes.stat().st_ino
        real_open, opened = os.open, []
        with mock.patch.object(os, "open", lambda path, *a, **kw: (opened.append(str(path)), real_open(path, *a, **kw))[1]):
            self.undo()
        self.assertEqual(self.snapshot(self.notes), notes)
        self.assertEqual(self.notes.stat().st_ino, inode)
        self.assertFalse([path for path in opened if path.startswith(str(self.notes))])
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mode & 0o777), (before, 0o644))
        self.assertEqual((self.timer_files(), self.scheduler.on), ([], False))
        self.assertEqual([p.name for p in self.folder.iterdir()], ["config.json"])

    def test_a_file_that_setup_made_goes(self):
        self.setup_()
        self.undo()
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertTrue(self.notes.is_dir())

    def test_twice_is_safe(self):
        self.background()
        self.undo()
        before, asked = self.snapshot(), len(self.scheduler.asked)
        self.assertIn("nothing left to undo", self.undo())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(len(self.scheduler.asked), asked)

    def test_settings_edited_since_are_kept_beside(self):
        for known in (False, True):                                             # and if setup ran again after the edit
            for there in (False, True):
                with self.subTest(known=known, there=there):
                    shutil.rmtree(self.folder, ignore_errors=True)
                    if there:
                        self.config()
                    first = self.path.read_bytes() if there else None
                    self.setup_(given=self.path)
                    edited = json.dumps({**json.loads(self.path.read_text(encoding="utf-8")), "bots": {"names": ["Mine"]}})
                    self.path.write_text(edited, encoding="utf-8")
                    if known:
                        self.setup_(given=self.path, vault=self.home / "Other")
                    now = self.path.read_bytes()
                    self.assertIn(b"Mine", now)
                    self.assertIn("because you edited them", self.undo(given=self.path))
                    self.assertEqual((self.folder / "config.json.kept").read_bytes(), now)
                    self.assertEqual(self.path.read_bytes() if self.path.exists() else None, first)

    def test_a_kept_file_is_never_overwritten(self):
        self.setup_(given=self.path)
        self.path.write_text(self.path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        kept = self.folder / "config.json.kept"
        kept.write_text("older", encoding="utf-8")
        self.undo(given=self.path)
        self.assertEqual(kept.read_text(encoding="utf-8"), "older")
        self.assertTrue((self.folder / "config.json.kept-2").exists())

    def test_a_lost_copy_leaves_the_settings_and_still_removes_the_timer(self):
        self.background()
        own.backup_path(self.path).unlink()
        now = self.path.read_bytes()
        self.assertIn("is gone", self.undo())
        self.assertEqual((self.path.read_bytes(), self.timer_files()), (now, []))

    def test_a_damaged_record_changes_nothing(self):
        self.background()
        for text in ("{", "[]", '{"version": 2, "settings": null, "timer": null}',
                     '{"version": 1, "settings": {"created": "x"}, "timer": null}'):
            with self.subTest(text=text):
                own.record_path(self.path).write_text(text, encoding="utf-8")
                before = self.snapshot()
                with self.assertRaisesRegex(VaultError, "damaged"):
                    self.undo()
                self.assertEqual(self.snapshot(), before)

    def test_it_works_when_the_settings_are_damaged(self):
        self.config()
        first = self.path.read_bytes()
        self.setup_()
        self.path.write_text("{", encoding="utf-8")
        self.undo()
        self.assertEqual(self.path.read_bytes(), first)

    def test_no_means_no(self):
        self.background()
        before = self.snapshot()
        for answers, code in ((["n"], 0), ([""], 0), ([], 2)):
            self.undo(answers=answers, code=code)
            self.assertEqual(self.snapshot(), before)

    def test_a_change_while_the_question_is_open_stops_undo(self):
        for name in ("settings", "copy", "timer"):
            with self.subTest(name=name):
                shutil.rmtree(self.folder, ignore_errors=True)
                shutil.rmtree(self.machine.folder, ignore_errors=True)
                self.background()
                path = {"settings": self.path, "copy": own.backup_path(self.path), "timer": self.machine.files()[0]}[name]
                after = []

                def ask(prompt):
                    path.write_bytes(path.read_bytes() + b"\n")
                    after.append((self.snapshot(), len(self.scheduler.asked)))
                    return "y"
                with self.assertRaisesRegex(VaultError, "changed by something else"):
                    guide.undo(guide.Terminal(ask, lambda text: None), None, self.machine)
                self.assertEqual((self.snapshot(), len(self.scheduler.asked)), after[0])

    def test_a_record_with_a_version_that_is_not_a_number_is_damaged(self):
        for version in ("true", "1.0"):
            self.folder.mkdir(parents=True, exist_ok=True)
            own.record_path(self.path).write_text(f'{{"version": {version}, "settings": null, "timer": null}}', encoding="utf-8")
            with self.assertRaisesRegex(VaultError, "damaged"):
                own.load_record(self.path, self.home)

    def test_links_are_refused(self):
        self.background()
        own.backup_path(self.path).unlink()
        own.backup_path(self.path).symlink_to(self.src / "a.md")
        before = self.snapshot()
        with self.assertRaisesRegex(VaultError, "link"):
            self.undo()
        self.assertEqual(self.snapshot(), before)


class UndoOnMac(Mac, Undo):
    pass


class Doctor(Case):
    def healthy(self):
        """Settings, notes, one source and a run that worked."""
        self.config({**SETTINGS, "notes": {"folder": "~/Notes"}, "folder": {"paths": ["~/src"]}})
        self.notes.mkdir(exist_ok=True)
        Vault(self.notes).write_blocks("To-do.md", {"todo": "- [ ] A task"})
        entry = {"state": "ok", "last_ok": NOW.isoformat(), "last_error": None, "last_error_at": None, "duration_ms": 1,
                 "items_count": 1}
        self.status = {"version": 1, "run_at": NOW.isoformat(), "ok": True, "sources": {"folder": dict(entry)},
                       "steps": {name: dict(entry) for name in ("collect", "understand", "file", "answer", "act")},
                       "optional": {}}
        self.save()

    def save(self):
        Vault(self.notes).save_own(STATUS, self.status)

    def look(self, now=NOW, **kw):
        before = self.snapshot()
        found = doctor.look(kw.get("path"), kw.get("private", ()), kw.get("vault"), self.machine, now)
        self.assertEqual(self.snapshot(), before)                               # it changes nothing
        return found

    def problems(self, **kw):
        return " | ".join(f"{c.part}: {c.text} -> {c.fix}" for c in self.look(**kw) if c.state == doctor.PROBLEM)

    def warnings(self, **kw):
        return " | ".join(f"{c.part}: {c.text} -> {c.fix}" for c in self.look(**kw) if c.state == doctor.WARNING)

    def test_healthy_without_open_brain(self):
        self.healthy()
        found = self.look()
        self.assertEqual({c.state for c in found}, {doctor.OK}, found)
        self.assertIn("Off. It is optional", [c.text for c in found if c.part == "open brain"])
        self.assertEqual(self.scheduler.asked, [])
        self.config({**json.loads(self.path.read_text(encoding="utf-8")), "open_brain": {"enabled": True}})
        self.assertTrue(doctor.healthy(self.look()))

    def test_json(self):
        self.healthy()
        out = json.loads(doctor.as_json(self.look()))
        self.assertEqual((set(out), out["version"], out["ok"]), ({"version", "ok", "checks"}, 1, True))
        for one in out["checks"]:
            self.assertEqual(set(one), {"part", "state", "text", "fix"})
            self.assertIn(one["state"], (doctor.OK, doctor.WARNING, doctor.PROBLEM))

    def test_settings(self):
        self.assertIn("There is no settings file", self.problems())
        self.healthy()
        self.path.chmod(0o644)
        self.assertIn("others on this computer can read it", self.warnings())
        self.path.chmod(0o666)
        self.assertIn("can be changed by others", self.problems())
        self.config('{"notes": {"privat": []}}')
        self.assertIn("no setting called notes.privat", self.problems())
        self.config("{")
        self.assertIn("settings:", self.problems())

    def test_notes_folder(self):
        self.healthy()
        shutil.rmtree(self.notes)
        self.assertIn("There is no notes folder", self.problems())
        self.notes.symlink_to(self.src)
        self.assertIn("is a link", self.warnings())
        self.notes.unlink()
        self.notes.mkdir(mode=0o500)
        if not AS_ROOT:
            self.assertIn("cannot be read and written", self.problems())
        self.assertIn("inside a private folder", self.problems(private=("Notes",)))

    def test_links_and_damaged_markers_in_our_notes(self):
        self.healthy()
        (self.notes / "Inbox.md").symlink_to(self.src / "a.md")
        self.assertIn("Inbox.md: there is a link in the way", self.problems())
        (self.notes / "Inbox.md").unlink()
        (self.notes / "To-do.md").write_text("<!-- x:todo -->\nno end\n", encoding="utf-8")
        self.assertIn("x:todo markers are damaged", self.problems())
        (self.notes / "To-do.md").unlink()
        (self.notes / "Archive").symlink_to(self.src)
        self.assertIn("archive: ", self.problems())
        (self.notes / "Archive").unlink()
        (self.notes / "Archive").mkdir()
        (self.notes / "Archive" / "2026-02.md").write_text("<!-- /x:archive -->\n", encoding="utf-8")
        self.assertIn("x:archive markers are damaged", self.problems())

    def test_the_last_run(self):
        self.healthy()
        path = self.notes / STATUS
        path.chmod(0o644)
        self.assertIn("can be opened by others", self.problems())
        self.assertIn("not loaded since", self.warnings(now=NOW + timedelta(days=2)))
        self.status["sources"]["folder"].update(state="failed", last_error="timed out")
        self.save()
        self.assertIn("timed out", self.problems())
        self.status["sources"] = {}
        self.status["ok"], self.status["steps"]["file"]["state"] = False, "failed"
        self.save()
        self.assertIn("Failed: file", self.problems())
        for damaged in ("{", "[]", "", '{"ok": true}', '{"ok": true, "steps": [], "sources": {}, "run_at": "x"}'):
            path.write_text(damaged, encoding="utf-8")
            self.assertIn("is damaged", self.problems(), damaged)
        path.unlink()
        self.assertIn("has not run on these notes yet", self.warnings())
        self.assertEqual(self.problems(), "")

    def with_mail(self, **more):
        self.healthy()
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.config({**raw, "mail": {"user": "alex@acme.example", "password_file": "~/pw"}, **more})
        self.secret = self.home / "pw"
        self.secret.write_text(SECRET, encoding="utf-8")
        self.secret.chmod(0o600)

    def test_a_mail_password_is_checked_and_never_shown(self):
        self.with_mail()
        self.assertEqual(self.problems(), "")
        self.secret.chmod(0o644)
        self.assertIn("chmod 600", self.problems())
        self.secret.unlink()
        self.assertIn("missing", self.problems())
        self.secret.symlink_to(self.src / "a.md")
        self.assertIn("could not be opened", self.problems())
        self.assertNotIn(SECRET, doctor.as_json(self.look()))

    def test_a_calendar_address_is_checked_and_never_opened_or_shown(self):
        self.with_mail(calendar={"online": True, "address_file": "~/address"})
        address = self.home / "address"
        for text, why in ((f"https://calendar.example/{SECRET}", ""), (f"http://calendar.example/{SECRET}", "https://"),
                          (f"file:///{SECRET}", "https://"), (f"https://u:{SECRET}@calendar.example/", "not a web address"), ("", "is empty")):
            address.write_text(text, encoding="utf-8")
            address.chmod(0o600)
            found = self.problems()
            self.assertIn(why, found) if why else self.assertEqual(found, "")
            self.assertNotIn(SECRET, doctor.as_json(self.look()))

    def test_other_sources(self):
        self.healthy()
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.config({**raw, "calendar": {"file": "~/src/a.md"}, "folder": {"paths": ["~/gone"]}, "sources": {"folder": "~/none"}})
        found = self.problems()
        for part in ("is not a calendar", f"no folder at {self.home / 'gone'}", f"no folder at {self.home / 'none'}"):
            self.assertIn(part, found)
        self.config({**raw, "calendar": {"file": "~/none.ics"}})
        self.assertIn("The file is missing", self.problems())
        self.config({**raw, "calendar": {"file": "~/none.ics"}, "sources": {"off": ["calendar"]}})
        self.assertEqual(self.problems(), "")

    def test_the_timer(self):
        self.background()
        self.assertEqual(self.problems(), "")
        self.assertIn("On. It runs every 15 minutes", [c.text for c in self.look()])
        self.scheduler.on = False
        self.assertIn("not on", self.problems())
        self.machine = replace(self.machine, available=False)
        self.assertIn("cannot be asked", self.warnings())
        first = self.machine.files()[0]
        kept = first.read_bytes()
        first.write_bytes(kept + b"\n")
        self.assertIn("does not fit the settings", self.problems())
        first.write_bytes(kept)
        moved = replace(self.machine, program=Path("/moved/bin/turiya-assistant"))
        with mock.patch.object(self, "machine", moved):
            self.assertIn("this program has moved", self.problems())
        self.assertIn("The timer is for other settings", self.warnings(path=self.config(path=self.home / "o.json")))
        self.path.unlink()
        self.assertIn("settings that are gone", self.problems())
        first.write_text("[Unit]\n", encoding="utf-8")
        self.assertIn("setup did not make", self.warnings())

    def test_a_timer_file_with_a_broken_path_is_no_crash(self):
        self.healthy()
        path = self.machine.files()[0]
        path.parent.mkdir(parents=True)
        for bad in ("/tmp/\\u0000x", "/tmp/\\ud800"):
            path.write_text(timers.MARK + f'"{bad}"\n', encoding="utf-8")
            self.assertIsNone(timers.made_for(path.read_bytes()))
            found = self.look()
            self.assertIn("setup did not make", " ".join(c.text for c in found))
            json.loads(doctor.as_json(found).encode("utf-8"))

    def test_a_settings_folder_that_is_a_link_is_no_problem_without_a_timer(self):
        self.healthy()
        real = self.home / "dotfiles"
        self.folder.rename(real)
        self.folder.symlink_to(real)
        self.assertEqual(self.problems(), "")
        self.assertIn("is a link", self.warnings())

    def test_our_folder_as_a_link_is_not_looked_into(self):
        self.healthy()
        shutil.rmtree(self.notes / ".turiya-assistant")
        (self.notes / ".turiya-assistant").symlink_to(self.src)
        real = os.lstat

        def lstat(path, *args, **kw):
            self.assertNotIn(".turiya-assistant/", str(path))
            return real(path, *args, **kw)
        with mock.patch.object(os, "lstat", lstat):
            self.assertIn(".turiya-assistant is a link", " ".join(c.text for c in doctor._own_notes(Vault(self.notes))))

    def test_a_variable_does_not_hide_a_bad_file(self):
        self.with_mail(calendar={"online": True, "address_file": "~/address"})
        os.environ.update(TURIYA_IMAP_PASSWORD=SECRET, TURIYA_CALENDAR_ADDRESS="https://calendar.example/x")
        self.secret.chmod(0o644)
        found = self.problems()
        self.assertIn("mail: ", found)
        self.assertIn("calendar: ", found)

    def test_a_timer_that_others_can_change_or_that_is_a_link(self):
        self.background()
        first = self.machine.files()[0]
        first.chmod(0o666)
        self.assertIn("can be changed by others", self.problems())
        first.unlink()
        first.symlink_to(self.src / "a.md")
        self.assertIn("is a link", self.problems())
        for path in self.machine.files():
            path.unlink()
        self.assertIn("files of the timer are gone", self.problems())
        record = own.record_path(self.path)
        for text in ("{", record.read_text(encoding="utf-8").replace(json.dumps(sys.executable), '""')):
            record.write_text(text, encoding="utf-8")
            self.assertIn("is damaged", self.problems())

    def test_a_secret_in_the_environment_does_not_reach_the_timer(self):
        self.background()
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.config({**raw, "mail": {"user": "alex@acme.example"}})
        os.environ["TURIYA_IMAP_PASSWORD"] = SECRET
        self.assertIn("cannot see an environment variable", self.problems())
        self.assertEqual([c.state for c in self.look() if c.part == "mail"], [doctor.PROBLEM])
        self.assertNotIn(SECRET, doctor.as_json(self.look()))


class DoctorOnMac(Mac, Doctor):
    pass


class Command(Case):
    """The command as a person runs it, alone and under the hook that blocks the network and every program."""

    def cmd(self, *args, code=0):
        from tests.test_assistant_demo import TRACER
        env = {"HOME": str(self.home), "PATH": "/nonexistent", "PYTHONDONTWRITEBYTECODE": "1", "TZ": "Etc/UTC"}
        r = REAL_RUN([sys.executable, "-I", "-S", "-c", TRACER, str(self.tmp / "trace"), str(PROGRAM), *map(str, args)],
                           env=env, cwd=self.tmp, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        self.assertNotRegex((self.tmp / "trace").read_text(encoding="utf-8"), r"(?m)^(subprocess|socket|os\.(system|exec|posix|fork))")
        return r.stdout + r.stderr

    def test_the_whole_way(self):
        before = self.snapshot()
        self.cmd("setup", "--dry-run", "--yes")
        self.assertEqual(self.snapshot(), before)
        self.cmd("setup", "--yes")
        self.assertIn("Problems: 0", self.cmd("doctor"))
        self.assertTrue(json.loads(self.cmd("doctor", "--json"))["ok"])
        self.assertIn("nothing", self.cmd("boot", code=1).casefold())
        self.cmd("undo", "--yes")
        self.assertIn("nothing left to undo", self.cmd("undo", "--yes"))
        self.assertIn("Problems: 2", self.cmd("doctor", code=1))
        self.assertIn("nobody here to ask", self.cmd("setup", code=2))
        self.assertIn("nobody here to ask", self.cmd("undo", code=2))

    def test_settings_is_another_name_for_config(self):
        path = self.config({**SETTINGS, "notes": {"folder": "~/Mine"}}, path=self.home / "x.json")
        for flag in ("--settings", "--config"):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(["settings", flag, str(path)]), 0)
            self.assertIn("Mine", out.getvalue())

    def test_a_run_waits_for_the_one_before_it(self):
        self.config({**SETTINGS, "notes": {"folder": "~/Notes"}, "folder": {"paths": ["~/src"]}})
        self.notes.mkdir()
        held = []
        real = Vault.lock

        def lock(vault, *rel):
            held.append(rel)
            return real(vault, *rel)
        with mock.patch.object(Vault, "lock", lock), redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["run"]), 0)
        self.assertEqual(held, [(RUN_LOCK,)])


if __name__ == "__main__":
    unittest.main()
