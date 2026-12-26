"""Executive Assistant - Turiya version: filing. The archive, damaged markers, notes that were there first, and links.

Run: python3 -m unittest discover -s tests -p 'test_assistant_filing.py' -v
"""
import json, os, re, shutil, sys, unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]
from test_assistant_demo import BRIEF, DAILY, SAMPLES, TODO  # noqa: E402
from test_assistant_route import RouteCase  # noqa: E402
from turiya_assistant import file  # noqa: E402
from turiya_assistant.collect import Source  # noqa: E402
from turiya_assistant.vault import Vault, VaultError  # noqa: E402

ARCHIVE = "Archive/2026-03.md"
PRIYA = "People/Priya Shah.md"
OWN = b"---\r\ntags: [mine]\r\n---\r\nMy words \xe2\x9c\x93 \xff\xfe\t \r\nno newline at the end"
TARGET = re.compile(r"\]\(<([^>]+)>\)")


class FilingCase(RouteCase):
    def go(self, *gone, now="2026-03-02T08:30", **chosen):
        """The route on the samples, without the records whose ID is in `gone`."""
        def source(name):
            records = json.loads((SAMPLES / f"{name}.json").read_text(encoding="utf-8"))
            return Source(name, lambda: [r for r in records if r["id"] not in gone])
        return self.route([source(name) for name in ("calendar", "mail", "chat")], now=now, **chosen)

    def assertSameAgain(self, *gone, **kw):
        """The same run again changes no byte and no modification time, in any file."""
        before = self.snapshot()
        self.assertEqual(self.go(*gone, **kw).changed, 0)
        self.assertEqual(self.snapshot(), before)

    def tick(self, words, rel=TODO):
        text = self.text(rel)
        line = next(l for l in text.splitlines() if words in l)
        (self.vault / rel).write_text(text.replace(line, line.replace("[ ]", "[x]")), encoding="utf-8")

    def rows(self, words, rel=ARCHIVE):
        return [l for l in self.text(rel).splitlines() if words in l]


class Archive(FilingCase):
    def test_nothing_is_archived_while_nothing_leaves(self):
        self.go()
        self.go(now="2026-03-02T17:00")
        self.assertFalse((self.vault / "Archive").exists())

    def test_a_todo_that_leaves_the_list_is_in_the_archive_and_stays_there(self):
        self.go()
        row = next(l for l in self.text(TODO).splitlines() if "signed quote" in l)
        self.go("m-001", now="2026-03-09T08:30")
        self.assertNotIn("signed quote", self.text(TODO))
        self.assertEqual(self.rows("signed quote")[0],
                         row.replace("- [ ] ", "- [ ] You owe · ").replace("<People/", "<../People/"))
        self.assertIn("- [ ] Waiting for others · [Priya Shah](<../People/Priya Shah.md>): \"I will share", self.text(ARCHIVE))
        self.assertIn("## Archived on Monday, 9 March 2026\n- [ ] ", self.text(ARCHIVE))
        self.assertSameAgain("m-001", now="2026-03-09T08:30")
        first = (self.vault / ARCHIVE).read_bytes()
        self.go("m-001", now="2026-03-10T08:30")                        # nothing new has left
        self.go("m-001", now="2026-04-10T08:30")
        self.assertEqual((self.vault / ARCHIVE).read_bytes(), first)
        self.assertEqual([p.name for p in (self.vault / "Archive").iterdir()], ["2026-03.md"])

    def test_every_row_that_leaves_is_archived_once(self):
        self.go()
        tasks = set(re.findall(r"\^(t-\w+)", self.text(TODO)))
        messages = {i for p in (self.vault / "People").iterdir() for i in re.findall(r"\^(i-\w+)", p.read_text(encoding="utf-8"))}
        self.go(*(f"m-00{n}" for n in range(1, 5)), "h-001", "h-002", "c-003", now="2026-03-09T08:30")
        self.go(*(f"m-00{n}" for n in range(1, 5)), "h-001", "h-002", "c-002", "c-003", now="2026-03-10T08:30")
        archived = re.findall(r"\^([ti]-\w+)$", self.text(ARCHIVE), re.M)
        self.assertEqual(len(archived), len(set(archived)))
        kept = set(re.findall(r"\^(t-\w+)", self.text(TODO)))
        self.assertEqual({i for i in archived if i[0] == "t"}, tasks - kept)
        self.assertLessEqual({i for i in archived if i[0] == "i"}, messages)
        self.assertEqual(self.text(ARCHIVE).count("## Archived on"), 2)

    def test_a_message_that_leaves_a_person_is_archived_with_everyone_it_was_filed_under(self):
        self.go()
        self.go("c-001")                                                # Bob and Alice are both in other messages too
        rows = self.rows("Budget review")
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0].startswith("- [Bob Martin](<../People/Bob Martin.md>), [Alice Chen](<../People/Alice Chen.md>)"
                                           " · Mon 2 Mar 10:00 · \"Budget review\""), rows[0])
        self.assertNotIn("Budget review", self.text("People/Bob Martin.md"))
        self.assertSameAgain("c-001")

    def test_a_second_run_on_one_day_adds_below_the_same_heading(self):
        self.go()
        self.go("m-001")
        first = (self.vault / ARCHIVE).read_bytes()
        self.go("m-001", "m-002")
        text = self.text(ARCHIVE)
        self.assertEqual(text.count("## Archived on"), 1)
        self.assertTrue(text.encode().startswith(first[:first.index(b"\n<!-- /x:archive -->")]))
        self.assertGreater(text.index("hiring plan"), text.index("signed quote"))
        self.assertNotIn("\n\n- ", text)

    def test_the_next_month_gets_its_own_note_and_the_earlier_one_still_counts(self):
        self.go()
        self.go("m-001", now="2026-03-31T08:30")
        march = (self.vault / ARCHIVE).read_bytes()
        self.go(now="2026-04-01T08:30")                                 # it is back
        self.assertIn("signed quote", self.text(TODO))
        self.go("m-001", "m-002", now="2026-04-02T08:30")
        self.assertEqual((self.vault / ARCHIVE).read_bytes(), march)
        self.assertEqual(self.rows("signed quote", "Archive/2026-04.md"), [])  # it is in March already
        self.assertEqual(len([r for r in self.rows("hiring plan", "Archive/2026-04.md") if "^t-" in r]), 1)

    def test_a_tick_goes_along_to_the_archive_and_comes_back(self):
        self.go()
        self.tick("signed quote")
        self.go("m-001", now="2026-03-09T08:30")
        self.assertTrue(self.rows("signed quote")[0].startswith("- [x] You owe"))
        self.go(now="2026-03-10T08:30")
        self.assertIn("- [x] [Priya Shah](<People/Priya Shah.md>): \"Please send the signed quote", self.text(TODO))
        self.assertNotIn("signed quote", self.text("Briefs/2026-03-10.md"))

        text = self.text(TODO)                                          # the list wins: a box that is emptied stays empty
        (self.vault / TODO).write_text(text.replace("- [x]", "- [ ]"), encoding="utf-8")
        self.go(now="2026-03-10T08:30")
        self.assertNotIn("- [x]", self.text(TODO))
        self.go("m-001", now="2026-03-11T08:30")                        # a new fact, so a new row; the old one stays
        self.assertEqual([r[:5] for r in self.rows("signed quote") if "^t-" in r], ["- [x]", "- [ ]"])
        self.assertSameAgain("m-001", now="2026-03-11T08:30")

    def test_switching_a_source_off_archives_its_todos(self):
        self.go()
        self.demo("--config", self.config(sources={"off": ["chat"]}))
        self.assertNotIn("supplier list", self.text(TODO))
        self.assertEqual(len(self.rows("supplier list")), 2)            # the to-do, and the message itself

    def test_rows_the_person_wrote_between_our_markers_are_not_lost(self):
        self.go()
        path = self.vault / TODO
        own = b"- [ ] buy milk \xff\n  - oat, not soy\n"
        path.write_bytes(path.read_bytes().replace(b"## You owe\n", b"## You owe\n" + own))
        self.go()
        data = (self.vault / ARCHIVE).read_bytes()
        self.assertRegex(data, rb"(?m)^- \[ \] You owe \xc2\xb7 buy milk \xff \^i-\w{10}$")
        self.assertIn(b"oat, not soy", data)
        self.assertSameAgain()

    def test_notes_from_before_the_ids_are_not_archived_again(self):
        self.go()
        for path in (self.vault / "People").iterdir():
            path.write_text(re.sub(r" \^i-\w+", "", path.read_text(encoding="utf-8")), encoding="utf-8")
        self.go()
        self.assertFalse((self.vault / "Archive").exists())
        self.assertIn(" ^i-", self.text(PRIYA))

    def test_ask_finds_archived_rows_and_says_that_they_are(self):
        self.go()
        self.go("m-001", now="2026-03-09T08:30")
        out = self.ask("What do I owe Priya?")
        self.assertIn("Archived on Monday, 9 March 2026 · You owe · Priya Shah: \"Please send the signed quote", out)
        self.assertNotIn("^", out)
        self.go(now="2026-03-10T08:30")                                 # back in the list: what is current comes first
        self.assertNotIn("Archived on", self.ask("What do I owe Priya?").split("\n\n", 1)[1].splitlines()[0])


class ArchiveIsSafe(FilingCase):
    def test_own_text_in_and_around_the_archive_block_is_kept_byte_for_byte(self):
        self.go()
        self.go("m-001")
        path = self.vault / ARCHIVE
        inside = path.read_bytes().replace(b"\n<!-- /x:archive -->", b"\r\nmy remark \xff inside\r\n<!-- /x:archive -->")
        path.write_bytes(OWN + b"\r\n" + inside + OWN)
        before = path.read_bytes()
        self.go("m-001", "m-002")
        cut = before.index(b"<!-- /x:archive -->")
        after = path.read_bytes()
        self.assertTrue(after.startswith(before[:cut]) and after.endswith(before[cut:]))
        self.assertGreater(len(after), len(before))
        self.assertSameAgain("m-001", "m-002")

    def test_a_note_of_your_own_with_that_name_only_grows(self):
        self.go()
        (self.vault / "Archive").mkdir()
        (self.vault / ARCHIVE).write_bytes(OWN)
        (self.vault / "Archive" / "old plans.md").write_bytes(OWN)
        self.go("m-001")
        self.assertTrue((self.vault / ARCHIVE).read_bytes().startswith(OWN + b"\n\n<!-- x:archive -->\n"))
        self.assertEqual((self.vault / "Archive" / "old plans.md").read_bytes(), OWN)

    def assertHeld(self, reason, *gone, **kw):
        """The archive could not be written, so the notes that would lose a row are as they were, and the rest go on."""
        before = {rel: (self.vault / rel).read_bytes() for rel in (TODO, PRIYA)}
        (self.vault / DAILY).unlink()
        result = self.go("m-001", *gone, **kw)
        self.assertRegex(result.problems[0], reason)
        self.assertIn(f"{TODO}: left as it is, because its old rows could not be archived", result.problems)
        self.assertEqual({rel: (self.vault / rel).read_bytes() for rel in before}, before)
        self.assertIn("Budget review", self.text(DAILY))
        step = result.status["steps"]["file"]
        self.assertEqual((step["state"], result.status["steps"]["act"]["state"]), ("failed", "ok"))
        self.assertEqual(step["last_error"], f"notes that could not be written: {len(result.problems)}")

    def test_damaged_archive_markers_stop_the_archive_and_nothing_is_lost(self):
        self.go()
        (self.vault / "Archive").mkdir()
        for damaged in (b"<!-- x:archive -->\r\nmine \xff", b"mine\n<!-- /x:archive -->", b"<!-- x:archive -->\n<!-- /x:archive -->\n" * 2):
            with self.subTest(damaged=damaged):
                (self.vault / ARCHIVE).write_bytes(damaged)
                self.assertHeld(r"^Archive/2026-03\.md: the x:archive markers are damaged")
                self.assertEqual((self.vault / ARCHIVE).read_bytes(), damaged)
        (self.vault / ARCHIVE).unlink()
        self.assertEqual(self.go("m-001").problems, [])                 # once it is mended, the rows follow
        self.assertEqual(len([r for r in self.rows("signed quote") if "^t-" in r]), 1)

    def test_a_link_at_the_archive_is_refused(self):
        outside = self.tmp / "outside"
        for place, target in (("Archive", outside), ("Archive", self.vault / "Work"), ("Archive", self.tmp / "gone"),
                              (ARCHIVE, outside / "note.md"), (ARCHIVE, self.vault / "Work" / "note.md"),
                              (ARCHIVE, self.tmp / "gone.md"), ("Archive/2025-01.md", self.vault / "Work" / "note.md")):
            with self.subTest(place=place, target=target.name):
                shutil.rmtree(self.vault, ignore_errors=True)
                shutil.rmtree(outside, ignore_errors=True)
                self.go()
                for folder in (outside, self.vault / "Work"):
                    folder.mkdir()
                    (folder / "note.md").write_bytes(OWN)
                (self.vault / place).parent.mkdir(exist_ok=True)
                (self.vault / place).symlink_to(target)
                self.assertHeld("there is a link in the way|outside the notes folder")
                for folder in (outside, self.vault / "Work"):
                    self.assertEqual([p.name for p in folder.iterdir()], ["note.md"])
                    self.assertEqual((folder / "note.md").read_bytes(), OWN)
                self.assertTrue((self.vault / place).is_symlink())
                self.assertFalse((self.tmp / "gone").exists() or (self.tmp / "gone.md").exists())

    def test_a_private_archive_folder_is_never_opened(self):
        self.demo()
        (self.vault / "Archive").mkdir()
        (self.vault / ARCHIVE).write_text("zebra-secret")
        todo = self.text(TODO)
        r = self.demo("--private", "archive", "--samples", self.samples(mail=[]), code=1)
        self.assertNeverTouched("archive")
        self.assertIn("this is in a private folder", r.stderr)
        self.assertEqual((self.text(TODO), self.text(ARCHIVE)), (todo, "zebra-secret"))

    def test_the_archive_is_written_before_the_notes_lose_anything(self):
        self.go()
        real = os.replace

        def replace(new, target):
            if str(target).endswith(TODO):
                raise OSError(28, "No space left on device")
            real(new, target)
        with mock.patch("os.replace", replace):
            self.assertIn(f"{TODO}: could not be written (No space left on device)", self.go("m-001").problems)
        self.assertIn("signed quote", self.text(TODO))
        self.assertEqual(self.go("m-001").problems, [])
        self.assertNotIn("signed quote", self.text(TODO))
        self.assertEqual(len([r for r in self.rows("signed quote") if "^t-" in r]), 1)

    def test_a_full_disk_at_the_archive_keeps_the_notes(self):
        self.go()
        real = os.replace

        def replace(new, target):
            if str(target).endswith(ARCHIVE):
                raise OSError(28, "No space left on device")
            real(new, target)
        with mock.patch("os.replace", replace):
            self.assertHeld("No space left on device")
        self.assertEqual(list((self.vault / "Archive").iterdir()), [])


class Markers(FilingCase):
    def damaged(self, name):
        start, end = f"<!-- x:{name} -->".encode(), f"<!-- /x:{name} -->".encode()
        return {"no end": start + b"\n", "no start": end + b"\n", "wrong way round": end + b"\n" + start,
                "twice": (start + b"\n" + end + b"\n") * 2, "two starts": start + b"\n" + start + b"\n" + end,
                "two ends": start + b"\n" + end + b"\n" + end, "cut short": start + b"\n<!-- /x:" + name.encode(),
                "no spaces": f"<!--x:{name}-->\n<!--/x:{name}-->".encode(), "capitals": start + b"\n" + end.upper(),
                "another marker inside": start + b"\n<!-- x:mine -->\n" + end}

    def test_damaged_markers_leave_the_note_byte_for_byte_and_are_reported(self):
        for rel, name in ((TODO, "todo"), (PRIYA, "person"), (DAILY, "mail"), (BRIEF, "brief")):
            for kind, marks in self.damaged(name).items():
                with self.subTest(note=rel, kind=kind):
                    shutil.rmtree(self.vault, ignore_errors=True)
                    path = self.vault / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(OWN + b"\r\n" + marks + b"\r\n" + OWN)
                    before = path.read_bytes(), path.stat().st_mtime_ns
                    result = self.go()
                    self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)
                    self.assertEqual(result.problems, [f"{rel}: the x:{name} markers are damaged, so I left this note alone"])
                    self.assertEqual(result.status["steps"]["act" if rel == BRIEF else "file"]["state"], "failed")
                    self.assertEqual(len(list(self.vault.rglob("*.md"))), 7)  # all the others are there

    def test_rows_in_a_damaged_note_wait_there_until_it_is_mended(self):
        self.go()
        path = self.vault / TODO
        good = path.read_bytes()
        path.write_bytes(good.replace(b"<!-- /x:todo -->", b""))
        self.go("m-001")
        self.assertIn("signed quote", self.text(TODO))
        path.write_bytes(good)
        self.go("m-001")
        self.assertEqual(len([r for r in self.rows("signed quote") if "^t-" in r]), 1)

    def test_other_markers_and_comments_of_your_own_are_fine(self):
        self.vault.mkdir()
        own = b"<!-- x:todo-old -->\r\nmine\r\n<!-- todo -->\r\n"
        (self.vault / TODO).write_bytes(own)
        self.assertEqual(self.go().problems, [])
        self.assertTrue((self.vault / TODO).read_bytes().startswith(own + b"\n<!-- x:todo -->"))


class NotesThatWereThereFirst(FilingCase):
    def test_a_note_without_markers_keeps_every_byte_and_gets_the_block_at_its_end(self):
        for rel, name in ((TODO, "todo"), (PRIYA, "person"), (DAILY, "day"), (BRIEF, "brief")):
            for own, gap in ((OWN, b"\n\n"), (OWN + b"\r\n", b"\n"), (b"", b""), (b"\xef\xbb\xbfcaf\xe9\r\n", b"\n")):
                with self.subTest(note=rel, own=own):
                    shutil.rmtree(self.vault, ignore_errors=True)
                    path = self.vault / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(own)
                    path.chmod(0o640)
                    self.assertEqual(self.go().problems, [])
                    self.assertTrue(path.read_bytes().startswith(own + gap + f"<!-- x:{name} -->\n".encode()))
                    self.assertEqual(path.stat().st_mode & 0o777, 0o640)
                    self.assertSameAgain()

    def test_no_file_is_ever_removed(self):
        self.demo()
        before = set(self.snapshot())
        self.demo("--samples", self.samples(mail=[], chat=[], calendar=[], demo=self.setup_at("2026-04-02T08:30")))
        self.assertLessEqual(before, set(self.snapshot()))
        self.assertEqual([e for e in self.events if e[0] in ("os.remove", "os.rmdir", "shutil.rmtree")], [])
        self.assertIn("signed quote", self.text("Archive/2026-04.md"))


class LinksOut(FilingCase):
    def assertLinksAreSafe(self, private=("private", "0.capture")):
        vault, seen = Vault(self.vault, private), 0
        for path in self.vault.rglob("*.md"):
            if path.is_symlink():
                continue
            for target in TARGET.findall(path.read_text(encoding="utf-8", errors="replace")):
                vault._path(os.path.normpath(path.relative_to(self.vault).parent / target))
                seen += 1
        return seen

    def test_the_links_of_a_normal_run_all_stay_inside(self):
        self.go()
        self.go("m-001")
        self.assertGreater(self.assertLinksAreSafe(), 20)
        for target in TARGET.findall(self.text(ARCHIVE)):
            self.assertTrue((self.vault / "Archive" / target).is_file(), target)

    def test_a_private_people_folder_is_never_linked_to(self):
        result = self.go(notes={"private": ["people"]})
        self.assertTrue(all("private folder" in p for p in result.problems))
        for rel in (DAILY, BRIEF, TODO):
            self.assertNotIn("People/", self.text(rel))
        self.assertIn('- [ ] Priya Shah: "Please send the signed quote', self.text(TODO))
        self.go("m-001", notes={"private": ["people"]})
        self.assertIn('- [ ] You owe · Priya Shah: "Please send', self.text(ARCHIVE))
        self.assertNotIn("People/", self.text(ARCHIVE))

    def test_a_people_folder_that_leads_away_is_never_linked_to(self):
        for target in (self.tmp / "outside", self.vault / "private"):
            with self.subTest(target=target.name):
                shutil.rmtree(self.vault, ignore_errors=True)
                self.vault.mkdir()
                target.mkdir()
                (self.vault / "People").symlink_to(target)
                self.go()
                self.assertNotIn("People/", self.text(DAILY) + self.text(TODO) + self.text(BRIEF))
                self.assertEqual(list(target.iterdir()), [])

    def test_a_daily_folder_that_is_a_link_does_not_hide_where_people_leads(self):
        (self.vault / "Work" / "Deep" / "Daily").mkdir(parents=True)
        (self.tmp / "outside").mkdir()
        (self.vault / "Daily").symlink_to("Work/Deep/Daily")            # on the disk, ../People is now Work/Deep/People
        (self.vault / "People").symlink_to(self.tmp / "outside")
        self.go()
        self.assertIn("Budget review", self.text(DAILY))
        self.assertNotIn("People/", self.text(DAILY))

    def test_a_row_of_your_own_with_a_private_link_is_archived_as_text(self):
        self.go()
        path = self.vault / TODO
        rows = {"[plan](private/plan.md)": "plan", "[plan](<private/my plan.md>)": "plan", "[plan](%70rivate/plan.md)": "plan",
                "[plan](../../elsewhere.md)": "plan", "[plan](/etc/passwd)": "plan", "[plan](file:///etc/passwd)": "plan",
                "[plan](Work/../private/plan.md)": "plan", "[[private/plan]]": "a note", "[[0.capture/plan#x|the plan]]": "the plan",
                "[web](https://example.com/private/x)": "[web](https://example.com/private/x)", "[[garden]]": "[[garden]]"}
        for n, (row, kept) in enumerate(rows.items()):
            with self.subTest(row=row):
                path.write_text(self.text(TODO).replace("## You owe\n", f"## You owe\n- row {n}: {row} end\n"), encoding="utf-8")
                self.assertEqual(self.go().problems, [])
                self.assertRegex(self.text(ARCHIVE), rf"(?m)row {n}: {re.escape(kept)} end \^i-")

    def test_text_from_outside_is_not_changed_by_the_check(self):
        text = "Please see [x](private/x) and [[private/y]] today."
        self.demo("--samples", self.samples(mail=self.mail(text)))
        self.assertIn(r'"Please see \[x\](private/x) and \[\[private/y\]\] today."', self.text(TODO))


class VaultArchive(FilingCase):
    def test_the_archive_refuses_a_link_by_itself(self):
        (self.vault / "Work").mkdir(parents=True)
        (self.vault / "Archive").symlink_to("Work")
        vault = Vault(self.vault)
        for act in (vault.archived, lambda: vault.add_to_archive(ARCHIVE, "# A", "- x")):
            with self.assertRaisesRegex(VaultError, "link in the way"):
                act()
        self.assertEqual(list((self.vault / "Work").iterdir()), [])

    def test_a_private_archive_is_refused_before_the_disk_is_touched(self):
        vault = Vault(self.vault, ("ARCHIVE",))
        looked = AssertionError("looked at the disk")
        with mock.patch("os.path.islink", side_effect=looked), mock.patch("os.readlink", side_effect=looked):
            for act in (vault.archived, lambda: vault.add_to_archive(ARCHIVE, "# A", "- x")):
                with self.assertRaisesRegex(VaultError, "private folder"):
                    act()

    def test_two_messages_that_look_alike_are_two_rows(self):
        old = "## Mail, meetings and chats\n- Mon 2 Mar 08:00 · \"ok\" (chat) ^i-aaaaaaaaaa\n- Mon 2 Mar 08:00 · \"ok\" (chat) ^i-bbbbbbbbbb"
        self.assertEqual(list(file.leaving(PRIYA, old, old.rsplit("\n", 1)[0])), ["i-bbbbbbbbbb"])


if __name__ == "__main__":
    unittest.main()
