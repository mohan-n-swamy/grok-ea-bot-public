"""Executive Assistant - Turiya version: the route, its sources, and the health it records.

The commands run under the same audit hook as in test_assistant_demo: reaching for the network or another program fails.
Run: python3 -m unittest discover -s tests -p 'test_assistant_route.py' -v
"""
import json, os, re, shutil, sys, time, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from test_assistant_demo import BRIEF, DAILY, SAMPLES, TODO, Case  # noqa: E402
from turiya_assistant import route, settings  # noqa: E402
from turiya_assistant.collect import Item, Person, Setup, Source, SourceError, file_sources  # noqa: E402
from turiya_assistant.understand import outside_hours  # noqa: E402
from turiya_assistant.vault import Vault, VaultError  # noqa: E402

SECRET = "zebra-secret"
ALEX = {"name": "Alex Doe", "email": "alex@acme.example"}


class RouteCase(Case):
    @property
    def status_file(self):
        return self.vault / ".turiya-assistant" / "status.json"

    def status(self):
        return json.loads(self.status_file.read_text(encoding="utf-8"))

    def config(self, **tables):
        path = self.tmp / "settings.json"
        path.write_text(json.dumps(tables), encoding="utf-8")
        return path

    def untimed(self):
        return {k: re.sub(rb'"duration_ms": \d+', b"", v[0]) for k, v in self.snapshot().items()}

    def route(self, sources=None, brain=None, now="2026-03-02T08:30", **chosen):
        """The route in this process, with plug-ins of our own."""
        if sources is None:
            sources = file_sources(lambda name: (SAMPLES / name).read_bytes())
        chosen = settings._build({"time": {"zone": "Etc/UTC"}, **chosen}, None)
        setup = Setup(datetime.fromisoformat(now), Person(ALEX["name"], ALEX["email"]))
        return route.run(Vault(self.vault, chosen.private), sources, setup, chosen, brain)

    def sample_source(self, name):
        return Source(name, lambda: json.loads((SAMPLES / f"{name}.json").read_text(encoding="utf-8")))


class FiveSteps(RouteCase):
    def test_completes_with_one_broken_source_one_switched_off_and_nothing_optional(self):
        r = self.demo("--samples", self.samples(chat="{not json"), "--config", self.config(sources={"off": ["calendar"]}))
        self.assertIn("Warning: chat: not loaded since 08:30", r.stderr)
        self.assertNotIn("calendar", r.stderr)                          # chosen, so it is no warning
        daily = self.text(DAILY)
        self.assertIn("- Calendar: switched off\n- Mail: loaded at 08:30\n- Chat: not loaded since 08:30 (first try:", daily)
        self.assertIn("Acme Co budget sheet", daily)
        self.assertNotIn("Budget review", daily)
        for rel in (BRIEF, TODO, "People/Priya Shah.md"):
            self.assertTrue(self.text(rel))
        status = self.status()
        self.assertIs(status["ok"], True)
        self.assertEqual({k: v["state"] for k, v in status["steps"].items()}, dict.fromkeys(route.STEPS, "ok"))
        self.assertEqual({k: v["state"] for k, v in status["sources"].items()},
                         {"calendar": "off", "mail": "ok", "chat": "failed"})
        self.assertEqual(status["optional"]["open_brain"]["state"], "not configured")

    def test_no_open_brain_no_obsidian_no_ai(self):
        # cmd() gives it no home folder, no PATH, no site-packages, and stops any network or program start.
        r = self.cmd("run", "--sample", "--vault", self.vault)
        self.assertIn("Route finished", r.stdout)
        self.assertRegex(r.stdout, r"Open Brain +not configured")
        self.assertEqual(r.stderr, "")
        self.assertNeverTouched("obsidian", "openbrain", "open-brain", "open_brain")
        self.assertFalse((self.vault / ".obsidian").exists())
        self.assertIs(self.status()["ok"], True)
        self.assertEqual(self.status()["optional"]["open_brain"]["state"], "not configured")
        for rel in (DAILY, BRIEF, TODO, "People/Priya Shah.md"):
            self.assertTrue(self.text(rel))

    def test_the_steps_run_in_their_order_and_the_brief_comes_last(self):
        self.demo()
        written = [e[2] for e in self.events if e[0] == "os.rename" and e[2].endswith(".md")]
        self.assertEqual(written[-1], str(self.vault / BRIEF))
        self.assertEqual(written[0], str(self.vault / DAILY))
        ran, step = [], route._Health.step
        with mock.patch.object(route._Health, "step", lambda health, name: ran.append(name) or step(health, name)):
            self.route()
        self.assertEqual(ran, ["collect", "understand", "file", "answer", "act"])

    def test_demo_and_run_give_the_same_folder(self):
        self.demo()
        first = self.untimed()
        self.vault = self.tmp / "other"
        self.cmd("run", "--sample", "--vault", self.vault)
        self.assertEqual(self.untimed(), first)

    def test_demo_and_run_both_go_through_the_route(self):
        from turiya_assistant import cli
        config = self.config(owner=ALEX, notes={"folder": str(self.vault)}, sources={"folder": str(self.samples())})
        self.vault.mkdir()
        for args in (["demo", "--out", str(self.vault)], ["run", "--sample", "--vault", str(self.vault)], ["run"]):
            with self.subTest(args=args), mock.patch.object(route, "run", side_effect=VaultError("the one engine")) as run, \
                    mock.patch("sys.stderr"):
                self.assertEqual(cli.main([*args, "--config", str(config)]), 2)
                run.assert_called_once()

    def test_act_only_proposes(self):
        self.demo()
        ideas = self.text(BRIEF).split("## Suggested actions\n")[1]
        self.assertTrue(ideas.startswith("Nothing has been sent or changed. These are only ideas."))
        self.assertEqual(self.status()["steps"]["act"]["items_count"], len(re.findall("^- ", ideas, re.M)))

    def test_a_step_that_cannot_go_on_is_recorded_and_the_rest_did_not_run(self):
        self.demo()
        (self.vault / TODO).unlink()
        (self.vault / TODO).symlink_to(self.tmp / "gone.md")
        self.demo("--samples", self.samples(demo=self.setup_at("2026-03-02T09:45")), code=2)
        steps = self.status()["steps"]
        self.assertEqual([steps[s]["state"] for s in route.STEPS], ["ok", "ok", "failed", "not run", "not run"])
        self.assertIn("outside the notes folder", steps["file"]["last_error"])
        self.assertEqual([steps[s]["last_ok"][11:16] for s in route.STEPS], ["09:45", "09:45", "08:30", "08:30", "08:30"])
        self.assertIn("Route FAILED", self.cmd("status", "--vault", self.vault, code=1).stdout)

    def test_a_note_that_cannot_be_written_fails_its_step_and_the_others_run(self):
        self.demo()
        (self.vault / DAILY).write_text("<!-- x:day -->\nmine")
        self.demo(code=1)
        steps = self.status()["steps"]
        self.assertEqual([steps[s]["state"] for s in route.STEPS], ["ok", "ok", "failed", "ok", "ok"])
        self.assertEqual(steps["file"]["last_error"], "notes that could not be written: 1")

    def test_an_interrupted_step_is_not_called_ok(self):
        def stop():
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.route([Source("mail", stop)])
        self.assertEqual(self.status()["steps"]["collect"]["state"], "failed")


    def test_an_error_without_words_still_fails_its_step(self):
        for message in ("", "\x1b\u202e"):
            with self.subTest(message=message), mock.patch.object(route.file, "ticked", side_effect=VaultError(message)):
                with self.assertRaises(VaultError):
                    self.route()
                step = self.status()["steps"]["file"]
                self.assertEqual((step["state"], step["last_error"]), ("failed", "no reason given"))

    def test_a_failed_step_without_a_problem_still_exits_1(self):
        from turiya_assistant import cli
        result = route.Result("d", "b", status={"ok": False})
        with mock.patch("sys.stderr"):
            self.assertEqual(cli._warn(result), 1)
            result.status["ok"] = True
            self.assertEqual(cli._warn(result), 0)


class Sources(RouteCase):
    def test_any_fault_in_one_plug_in_leaves_the_others_alone(self):
        def fault(err):
            def read():
                raise err
            return read
        mail = json.loads((SAMPLES / "mail.json").read_text())
        deep = []
        for _ in range(100_000):
            deep = [deep]
        faults = {"error": fault(RuntimeError(SECRET)), "exit": fault(SystemExit(SECRET)), "key": fault(KeyError(SECRET)),
                  "silent": fault(SourceError("")), "none": lambda: None, "tuple": lambda: tuple(mail),
                  "not json": lambda: [dict(mail[0], extra=datetime(2026, 3, 2))], "deep": lambda: [dict(mail[0], extra=deep)],
                  "bad id": lambda: [dict(mail[0], id="\ud800")], "one bad record": lambda: [*mail, {"id": SECRET}]}
        for name, read in faults.items():
            with self.subTest(fault=name):
                shutil.rmtree(self.vault, ignore_errors=True)
                result = self.route([self.sample_source("calendar"), Source("mail", read), self.sample_source("chat")])
                self.assertEqual((len(result.missing), result.problems, result.status["ok"]), (1, [], True))
                self.assertIn("- Mail: not loaded since 08:30 (first try: ", self.text(DAILY))
                self.assertNotIn("()", self.text(DAILY))
                self.assertIn("Budget review", self.text(DAILY))
                self.assertIn("chair colours", self.text(DAILY))
                self.assertEqual(self.status()["sources"]["mail"]["state"], "failed")
                for path in self.vault.rglob("*"):                      # the message of a fault may hold content
                    self.assertNotIn(SECRET, path.read_text(encoding="utf-8") if path.is_file() else "")

    def test_a_reason_cannot_break_the_note(self):
        def read():
            raise SourceError("<!-- /x:day -->\n# planted [[x]] \x1b[31m")
        self.route([Source("mail", read)])
        text = self.text(DAILY)
        self.assertEqual(text.count("<!-- /x:day -->"), 1)
        for bad in ("\n# planted", "[[", "\x1b"):
            self.assertNotIn(bad, text)

    def test_the_status_remembers_when_a_source_last_worked_and_last_failed(self):
        self.demo()
        self.demo("--samples", self.samples(chat=None, demo=self.setup_at("2026-03-02T09:45")))
        chat = self.status()["sources"]["chat"]
        self.assertEqual((chat["state"], chat["last_ok"][:16], chat["last_error"], chat["last_error_at"][:16], chat["items_count"]),
                         ("failed", "2026-03-02T08:30", "the file is missing", "2026-03-02T09:45", 3))
        self.demo("--samples", self.samples(demo=self.setup_at("2026-03-02T11:00")))
        chat = self.status()["sources"]["chat"]
        self.assertEqual((chat["state"], chat["last_ok"][:16], chat["last_error"], chat["last_error_at"][:16]),
                         ("ok", "2026-03-02T11:00", "the file is missing", "2026-03-02T09:45"))

    def test_switching_a_source_off_drops_its_messages_and_keeps_its_time(self):
        self.demo()
        off = self.config(sources={"off": ["chat"]})
        self.demo("--config", off, "--samples", self.samples(demo=self.setup_at("2026-03-02T09:00")))
        state = json.loads((self.vault / ".turiya-assistant" / "state.json").read_text())
        self.assertEqual(state["chat"], {"since": "2026-03-02T08:30", "records": []})
        self.assertIn("Nothing to show, because this is switched off.", self.text(DAILY))
        self.assertNotIn("chair colours", self.text(DAILY))
        self.assertNotIn("Missing today", self.text(BRIEF))
        self.demo("--samples", self.samples(chat=None, demo=self.setup_at("2026-03-02T09:45")))
        self.assertIn("- Chat: not loaded since 08:30 (the file is missing)", self.text(DAILY))

    def test_every_source_may_be_off(self):
        self.demo("--config", self.config(sources={"off": ["calendar", "mail", "chat"]}))
        self.assertIs(self.status()["ok"], True)
        self.assertEqual(self.status()["steps"]["collect"]["items_count"], 0)

    def test_odd_data_from_a_sender_does_not_stop_the_route(self):
        late = self.mail("Please reply by tomorrow. Please pay before Friday.")[0]
        late.update(id="m-901", time="9999-12-31T23:59")
        half = self.mail("Please call me \ud800 today.", name="Dana \ud800Lee")[0]
        meeting = dict(json.loads((SAMPLES / "calendar.json").read_text())[0], time="0001-01-01T00:00", end=None)
        r = self.demo("--samples", self.samples(mail=[late, half], calendar=[meeting]))
        self.assertEqual(r.stderr, "")
        self.assertIn('"Please call me today."', self.text(TODO))
        self.assertIn('"Please reply by tomorrow."', self.text(TODO))
        before = self.snapshot()
        self.demo("--samples", self.tmp / "samples")
        self.assertEqual(self.snapshot(), before)


class OpenBrain(RouteCase):
    def test_switched_on_without_an_adapter_is_unavailable_and_never_a_failure(self):
        r = self.demo("--config", self.config(open_brain={"enabled": True}))
        self.assertEqual(r.stderr, "")
        brain = self.status()["optional"]["open_brain"]
        self.assertEqual((brain["state"], brain["last_error"]),
                         ("optional: unavailable", "this release has no Open Brain adapter"))
        self.assertIs(self.status()["ok"], True)
        self.assertIn("optional: unavailable (this release", self.cmd("status", "--vault", self.vault).stdout)

    def test_the_notes_are_the_same_with_it_without_it_and_when_it_breaks(self):
        def broken():
            raise ConnectionError(SECRET)

        def leaves():
            raise SystemExit(SECRET)
        self.route()
        notes = {k: v for k, v in self.untimed().items() if k.endswith(".md")}
        for hook, state, count in ((broken, "optional: unavailable", 0), (leaves, "optional: unavailable", 0),
                                   (lambda: None, "optional: unavailable", 0), (lambda: 12, "ok", 12)):
            with self.subTest(state=state):
                shutil.rmtree(self.vault)
                result = self.route(brain=hook)
                brain = self.status()["optional"]["open_brain"]
                self.assertEqual((brain["state"], brain["items_count"], result.status["ok"], result.problems, result.missing),
                                 (state, count, True, [], []))
                self.assertNotIn(SECRET, self.status_file.read_text())
                self.assertEqual({k: v for k, v in self.untimed().items() if k.endswith(".md")}, notes)


class Health(RouteCase):
    def test_every_step_and_source_has_the_same_five_facts(self):
        self.demo()
        status = self.status()
        self.assertEqual(set(status["steps"]), set(route.STEPS))
        self.assertEqual(set(status["sources"]), {"calendar", "mail", "chat"})
        for entry in (*status["steps"].values(), *status["sources"].values(), *status["optional"].values()):
            self.assertEqual(set(entry), {"state", "last_ok", "last_error", "last_error_at", "duration_ms", "items_count"})
            self.assertIsInstance(entry["duration_ms"], int)
        self.assertEqual({k: v["items_count"] for k, v in status["sources"].items()}, {"calendar": 3, "mail": 4, "chat": 3})
        self.assertEqual(status["steps"]["collect"]["items_count"], 10)

    def test_it_holds_no_message_text_and_no_names(self):
        self.demo("--samples", self.samples(chat=None))
        text = self.status_file.read_text().casefold()
        for word in ("priya", "alex", "budget", "chairs", "example", str(self.tmp)):
            self.assertNotIn(word, text)

    def test_a_second_run_changes_no_file_even_if_it_takes_longer(self):
        def slow():
            time.sleep(0.03)
            return json.loads((SAMPLES / "mail.json").read_text())

        def broken():
            raise SourceError("the server is away")
        rest = [Source("chat", broken), Source("calendar", None)]
        self.route([self.sample_source("mail"), *rest])
        before = self.snapshot()
        self.assertIn(".turiya-assistant/status.json", before)
        self.assertEqual(self.route([Source("mail", slow), *rest]).changed, 0)
        self.assertEqual(self.snapshot(), before)                       # bytes and modification times
        self.route([Source("mail", slow), *rest], now="2026-03-02T08:45")  # control: a later run is written, and timed
        self.assertGreaterEqual(self.status()["sources"]["mail"]["duration_ms"], 25)

    def test_only_its_owner_may_open_it(self):
        self.addCleanup(os.umask, os.umask(0o022))
        self.demo()
        self.assertEqual(self.status_file.stat().st_mode & 0o777, 0o600)
        for samples in (SAMPLES, self.samples(demo=self.setup_at("2026-03-02T17:45"))):  # nothing new, then something
            self.status_file.chmod(0o644)
            self.status_file.parent.chmod(0o755)
            self.demo("--samples", samples)
            self.assertEqual(self.status_file.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.status_file.parent.stat().st_mode & 0o777, 0o700)

    def test_it_is_replaced_in_one_step(self):
        self.route()
        before, real, seen = self.status_file.read_bytes(), os.replace, []

        def replace(new, target):
            if Path(target) == self.status_file:
                json.loads(Path(new).read_text())                       # complete before it takes the place of the old one
                seen.append(Path(new).stat().st_mode & 0o777)
                raise OSError(28, "No space left on device")
            real(new, target)
        with mock.patch("os.replace", replace), self.assertRaises(OSError):
            self.route(now="2026-03-02T09:00")
        self.assertEqual(seen, [0o600])
        self.assertEqual(self.status_file.read_bytes(), before)
        self.assertEqual({p.name for p in self.status_file.parent.iterdir()}, {"state.json", "status.json"})

    def test_the_status_command_reads_one_file_and_writes_none(self):
        self.demo("--samples", self.samples(chat=None))
        before = self.snapshot()
        out = self.cmd("status", "--vault", self.vault).stdout
        self.assertRegex(out, r"Mail +ok +4 items")
        self.assertRegex(out, r"Chat +failed +0 items .*has not worked yet \(the file is missing\)")
        self.assertRegex(out, r"Answer +ok +6 notes")
        self.assertEqual(self.snapshot(), before)
        self.assertNeverTouched("samples", "state.json", ".md")

    def test_the_status_command_before_the_first_run(self):
        self.cmd("status", "--vault", self.vault, code=2)
        self.vault.mkdir()
        self.assertIn("has not run", self.cmd("status", "--vault", self.vault, code=1).stdout)
        self.assertEqual(list(self.vault.iterdir()), [])

    def test_a_damaged_status_file_is_an_error_to_show_and_harmless_to_a_run(self):
        self.demo()
        good = self.status()
        for change in ({"steps": []}, {"steps": {}}, {"run_at": "x"}, {"run_at": 3}, {"optional": 3}, {"sources": {"mail": 3}},
                       {"sources": {"mail": {"state": 1}}}, None, [], "[" * 100_000):
            with self.subTest(change=str(change)[:40]):
                self.status_file.write_text(change if isinstance(change, str) else
                                            json.dumps(dict(good, **change) if isinstance(change, dict) else change))
                r = self.cmd("status", "--vault", self.vault, code=2 if isinstance(change, dict) else 1)
                self.assertIn("damaged", r.stdout + r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.demo()
                self.assertEqual({k: v["state"] for k, v in self.status()["steps"].items()}, dict.fromkeys(route.STEPS, "ok"))

    def test_damaged_durations_and_times_are_written_anew_by_the_next_run(self):
        self.demo()
        good = self.status()

        def damaged(group, name, **change):
            status = json.loads(json.dumps(good))
            entry = status[group][name]
            entry.update(change)
            for key in [k for k, v in entry.items() if v == "drop"]:
                del entry[key]
            return status
        changes = [damaged(group, name, duration_ms=value)
                   for group, name in (("steps", "act"), ("sources", "mail"), ("optional", "open_brain"))
                   for value in ("bad", "drop", None, True, False, 1.5, "0")]
        changes += [damaged("optional", "open_brain", **{key: value})
                    for key in ("last_ok", "last_error_at") for value in ("bad", "", 3)]
        changes += [damaged("steps", "act", last_error_at="bad"), damaged("sources", "mail", items_count="4"),
                    dict(good, ok=1), dict(good, version=True)]
        for command in (("demo", "--out"), ("run", "--sample", "--vault")):
            for n, change in enumerate(changes):
                with self.subTest(command=command[0], change=n):
                    self.status_file.write_text(json.dumps(change))
                    self.cmd(*command, self.vault)
                    status = self.status()
                    self.assertIs(status["ok"], True)
                    self.assertEqual((status["version"], type(status["version"])), (1, int))
                    for group in ("steps", "sources", "optional"):
                        for entry in status[group].values():
                            self.assertIs(type(entry["duration_ms"]), int)
                            self.assertIs(type(entry["items_count"]), int)
                            for key in ("last_ok", "last_error_at"):
                                if entry[key] is not None:
                                    datetime.fromisoformat(entry[key])
                    self.assertIn("Route finished", self.cmd("status", "--vault", self.vault).stdout)

    def test_a_damaged_time_is_not_carried_into_a_step_that_did_not_run(self):
        self.demo()
        status = self.status()
        status["steps"]["act"].update(last_ok="bad", last_error_at="bad")
        self.status_file.write_text(json.dumps(status))
        (self.vault / TODO).unlink()
        (self.vault / TODO).symlink_to(self.tmp / "gone.md")
        self.demo(code=2)
        act = self.status()["steps"]["act"]
        self.assertEqual((act["state"], act["last_ok"], act["last_error_at"]), ("not run", None, None))
        self.assertIn("Route FAILED", self.cmd("status", "--vault", self.vault, code=1).stdout)

    def test_control_codes_in_the_status_file_do_not_reach_the_terminal(self):
        self.demo()
        status = self.status()
        status["sources"]["ma\x1b[31mil"] = dict(status["sources"].pop("mail"), state="failed", last_error="\x1b[31m\u202e")
        self.status_file.write_text(json.dumps(status))
        out = self.cmd("status", "--vault", self.vault).stdout
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\u202e", out)


class OwnFilesAreNeverLinks(RouteCase):
    def test_a_link_inside_the_notes_folder_is_refused_and_its_target_is_left_alone(self):
        own, status, state = (".turiya-assistant", ".turiya-assistant/status.json", ".turiya-assistant/state.json")
        cases = ((status, "Work/note.md", (status,)), (state, "Work/note.md", (state,)),
                 (status, "Work/gone.md", (status,)), (state, "Work/gone.md", (state,)),
                 (own, ".", (status, state)), (own, "Work", (status, state)), (own, "Work/gone", (status, state)))
        for link, target, refused in cases:
            with self.subTest(link=link, target=target):
                shutil.rmtree(self.vault, ignore_errors=True)
                (self.vault / "Work").mkdir(parents=True)
                (self.vault / "Work" / "note.md").write_text('{"mine": 1}')
                for folder in (self.vault, self.vault / "Work"):
                    folder.chmod(0o755)
                (self.vault / "Work" / "note.md").chmod(0o644)
                (self.vault / link).parent.mkdir(exist_ok=True)
                (self.vault / link).symlink_to(self.vault / target)

                def untouched():
                    self.assertEqual([p.stat().st_mode & 0o777 for p in
                                      (self.vault, self.vault / "Work", self.vault / "Work" / "note.md")],
                                     [0o755, 0o755, 0o644])
                    self.assertEqual((self.vault / "Work" / "note.md").read_text(), '{"mine": 1}')
                    self.assertEqual([p.name for p in (self.vault / "Work").iterdir()], ["note.md"])
                    self.assertTrue((self.vault / link).is_symlink())
                    if link == own:
                        self.assertFalse((self.vault / "status.json").exists())
                        self.assertFalse((self.vault / "state.json").exists())

                for rel in refused:
                    vault = Vault(self.vault)
                    with self.assertRaisesRegex(VaultError, "link in the way"):
                        vault.load_own(rel)
                    with self.assertRaisesRegex(VaultError, "link in the way"):
                        vault.save_own(rel, {"new": 1})
                    untouched()
                self.assertIn("link in the way", self.demo(code=2).stderr)
                untouched()


class OwnFiles(RouteCase):
    """`run` on source files of the person's own, with the real clock."""

    def setUp(self):
        super().setUp()
        self.vault.mkdir()
        self.inbox = self.tmp / "inbox"
        self.inbox.mkdir()
        # A zone where it is about noon now, so the day cannot change during the test.
        hour = datetime.now(timezone.utc).hour - 12
        self.zone = f"Etc/GMT{hour:+d}"
        self.today = (datetime.now(timezone.utc) - timedelta(hours=hour)).date().isoformat()
        self.put("mail", self.record("m-1", "09:15", "Budget", "Please send the budget today."))
        self.put("calendar", self.record("c-1", "07:00", "Early call", "", "07:30"),
                 self.record("c-2", "10:00", "Review", "", "10:30"))
        self.put("chat")

    def record(self, id, at, title, text, end=None):
        return {"id": id, "time": f"{self.today}T{at}", "end": end and f"{self.today}T{end}", "title": title, "text": text,
                "from": {"name": "Bob Martin", "email": "bob@acme.example"}, "to": [ALEX], "link": "https://mail.example.com/x"}

    def put(self, name, *records):
        (self.inbox / f"{name}.json").write_text(json.dumps(records), encoding="utf-8")

    def go(self, *args, code=0, **tables):
        base = {"owner": ALEX, "notes": {"folder": str(self.vault)}, "sources": {"folder": str(self.inbox)},
                "time": {"zone": self.zone}}
        for name, values in tables.items():
            base[name] = {**base.get(name, {}), **values}
        return self.cmd("run", "--config", self.config(**base), *args, code=code)

    def test_the_settings_decide_the_folders_the_day_the_hours_and_the_bots(self):
        r = self.go(time={"work_start": "08:00", "work_end": "17:00"}, bots={"names": ["Helper", "Scout\x1b[31m"]})
        daily = self.text(f"Daily/{self.today}.md")
        early, review = (next(l for l in daily.splitlines() if word in l) for word in ("Early call", "Review"))
        self.assertIn("outside your working hours", early)
        self.assertNotIn("outside your working hours", review)
        self.assertIn("outside your working hours", self.text(f"Briefs/{self.today}.md"))
        self.assertIn("Please send the budget today.", self.text(TODO))
        self.assertIn("Helper, Scout [31m", r.stdout)
        self.assertEqual(datetime.fromisoformat(self.status()["run_at"]).utcoffset(),
                         datetime.now(settings.named_zone(self.zone)).utcoffset())
        self.assertIn("Please send the budget", self.cmd("ask", "--vault", self.vault, "budget").stdout)

    def test_the_day_is_the_one_in_the_time_zone_of_the_settings(self):
        west, east = "Etc/GMT+12", "Pacific/Kiritimati"                 # 26 hours apart, so never the same day
        for computer, chosen in ((west, east), (east, west)):
            with self.subTest(chosen=chosen):
                shutil.rmtree(self.vault)
                self.vault.mkdir()
                self.env["TZ"] = computer
                days = {datetime.now(settings.named_zone(chosen)).date().isoformat()}
                self.go(time={"zone": chosen})
                days.add(datetime.now(settings.named_zone(chosen)).date().isoformat())  # midnight may pass meanwhile
                self.assertIn([p.stem for p in (self.vault / "Daily").iterdir()], [[day] for day in days])

    def test_the_source_files_are_only_read(self):
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.inbox.iterdir()}
        self.go()
        self.assertEqual({p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.inbox.iterdir()}, before)

    def test_a_missing_file_and_a_source_that_is_off(self):
        (self.inbox / "chat.json").unlink()
        r = self.go(sources={"off": ["calendar"]})
        self.assertRegex(r.stdout, r"Calendar +off")
        self.assertRegex(r.stdout, r"Chat +failed .*\(the file is missing\)")
        self.assertIn("Warning: chat", r.stderr)
        self.assertNeverTouched("calendar.json")
        self.assertIn("Budget", self.text(f"Daily/{self.today}.md"))

    def test_a_source_file_that_leads_elsewhere_is_named_as_outside_the_sources_folder(self):
        (self.inbox / "mail.json").rename(self.tmp / "mail.json")
        (self.inbox / "mail.json").symlink_to(self.tmp / "mail.json")
        self.assertIn("mail.json: this is outside the sources folder", self.go().stderr)

    def test_private_folders_hold_for_the_source_files_too(self):
        for name, extra in (("private", {}), ("Family", {"private": ["Family"]})):
            with self.subTest(name=name):
                folder = self.tmp / name
                shutil.copytree(self.inbox, folder)
                self.assertIn("inside a private folder", self.go(notes=extra, sources={"folder": str(folder)}, code=2).stderr)
                self.assertNeverTouched(name)
                (self.inbox / "mail.json").unlink()
                (self.inbox / "mail.json").symlink_to(folder / "mail.json")
                self.go(notes=extra)
                self.assertNeverTouched(name)
                daily = self.text(f"Daily/{self.today}.md")
                self.assertIn("this is in a private folder", daily)
                self.assertIn("Early call", daily)
        self.go(notes={"include_default_private": False}, sources={"folder": str(self.tmp / "private")})
        self.assertIn("- Mail: loaded at", self.text(f"Daily/{self.today}.md"))

    def test_private_notes_are_never_opened(self):
        for name in ("private", "0.capture", "Family"):
            (self.vault / name).mkdir()
            (self.vault / name / "note.md").write_text(SECRET)
        self.go(notes={"private": ["Family"]})
        self.assertNeverTouched("private", "0.capture", "Family")

    def test_what_it_needs_and_does_not_have_is_an_error_and_nothing_is_written(self):
        for tables, reason in (({"sources": {"folder": ""}}, "sources.folder is not set"),
                               ({"owner": {"name": "", "email": ""}}, "owner.name is not set"),
                               ({"notes": {"folder": ""}}, "Which notes?"),
                               ({"notes": {"folder": str(self.tmp / "mistyped")}}, "There is no notes folder"),
                               ({"sources": {"folder": str(self.tmp / "mistyped")}}, "There is no sources folder"),
                               ({"sources": {"folder": str(self.inbox / "mail.json")}}, "There is no sources folder")):
            with self.subTest(reason=reason):
                self.assertIn(reason, self.go(code=2, **tables).stderr)
        self.assertFalse((self.tmp / "mistyped").exists())
        self.assertEqual(list(self.vault.iterdir()), [])

    def test_sample_data_never_goes_into_the_notes_folder_of_the_settings(self):
        self.go("--sample")
        self.assertEqual(list(self.vault.iterdir()), [])
        self.assertTrue((self.tmp / "turiya-assistant-demo" / DAILY).is_file())


class WorkingHours(RouteCase):
    def test_the_first_and_the_last_day_there_are(self):
        def outside(start, end, hours):
            item = Item("c", "calendar", datetime.fromisoformat(start), end and datetime.fromisoformat(end),
                        Person("A"), (), "", "", "")
            return outside_hours(item, *(datetime.fromisoformat(f"2026-03-02T{h}").time() for h in hours))
        day, night = ("09:00", "18:00"), ("22:00", "06:00")
        for date in ("0001-01-01", "9999-12-31"):
            for start, end, hours, expected in (
                    ("00:00", None, day, True), ("10:00", "11:00", day, False), ("23:59", None, day, True),
                    ("00:00", None, night, False), ("05:00", "06:00", night, False), ("05:30", "06:30", night, True),
                    ("12:00", None, night, True), ("22:00", None, night, False), ("23:00", "23:59", night, False)):
                with self.subTest(date=date, start=start, end=end, hours=hours):
                    self.assertEqual(outside(f"{date}T{start}", end and f"{date}T{end}", hours), expected)
        self.assertTrue(outside("0001-01-01T10:00", "9999-12-31T23:59", day))

    def test_a_meeting_outside_the_hours_is_marked(self):
        self.demo("--config", self.config(time={"work_start": "11:00", "work_end": "18:00"}))
        for rel in (DAILY, BRIEF):
            lines = [l for l in self.text(rel).splitlines() if "outside your working hours" in l]
            self.assertEqual(len(lines), 1)
            self.assertIn("Budget review", lines[0])
        self.demo()
        self.assertNotIn("outside your working hours", self.text(DAILY) + self.text(BRIEF))

    def test_the_edges_and_hours_that_end_the_next_day(self):
        def outside(start, end, hours):
            day = "2026-03-02T"
            when = [datetime.fromisoformat(x if "T" in x else day + x) if x else None for x in (start, end)]
            item = Item("c", "calendar", when[0], when[1], Person("A"), (), "", "", "")
            return outside_hours(item, *(datetime.fromisoformat(day + h).time() for h in hours))
        day, night = ("09:00", "18:00"), ("22:00", "06:00")
        for start, end, hours, expected in (
                ("09:00", "18:00", day, False), ("08:59", "09:30", day, True), ("17:30", "18:01", day, True),
                ("18:00", None, day, True), ("17:59", None, day, False), ("10:00", "2026-03-03T10:00", day, True),
                ("23:00", "2026-03-03T01:00", night, False), ("05:00", "06:00", night, False), ("05:30", "06:30", night, True),
                ("12:00", "13:00", night, True), ("22:00", "2026-03-03T06:00", night, False)):
            with self.subTest(start=start, end=end, hours=hours):
                self.assertEqual(outside(start, end, hours), expected)


class RouteSettings(RouteCase):
    def test_a_wrong_setting_is_refused(self):
        for tables, reason in (({"sources": {"off": ["whatsup"]}}, "no source called whatsup"),
                               ({"sources": {"off": "mail"}}, "list of names"), ({"sources": {"folder": "inbox"}}, "full path"),
                               ({"sources": {"file": "x"}}, "no setting called"), ({"open_brain": {"enabled": "no"}}, "true or false")):
            with self.subTest(reason=reason):
                r = self.demo("--config", self.config(**tables), code=2)
                self.assertRegex(r.stderr, r"^Error: settings: ")
                self.assertIn(reason, r.stderr)
        self.assertFalse(self.vault.exists())


if __name__ == "__main__":
    unittest.main()
