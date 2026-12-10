import importlib.machinery
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_loader = importlib.machinery.SourceFileLoader("sbxd_issue_note", str(REPO / "sandboxd" / "shims" / "sbxd-issue-note"))
_spec = importlib.util.spec_from_loader("sbxd_issue_note", _loader)
note = importlib.util.module_from_spec(_spec)
_loader.exec_module(note)


class FakeGitlab:
    def __init__(self, body="既存の本文\n"):
        self.calls = []
        self.body = body

    def __call__(self, method, endpoint, payload=None):
        self.calls.append((method, endpoint, payload))
        if method == "GET":
            return json.dumps({"id": 7, "body": self.body})
        if method == "POST":
            return json.dumps({"id": 99})
        return "{}"


class ProjectRefTest(unittest.TestCase):
    def test_path_is_url_encoded(self):
        self.assertEqual(note.project_ref("group/sub/project"), "group%2Fsub%2Fproject")
        self.assertEqual(note.project_ref("/group/project/"), "group%2Fproject")
        self.assertEqual(note.project_ref("61"), "61")

    def test_bad_projects_are_rejected(self):
        for bad in ("", "-x", "a/../b", "a b", "a?b=c", "a#b", "a;b", "a$(x)"):
            with self.assertRaises(note.NoteError, msg=bad):
                note.project_ref(bad)

    def test_positive_int(self):
        self.assertEqual(note.positive_int("12", "X"), 12)
        for bad in ("0", "-1", "a", "1/2", "", "1 "):
            with self.assertRaises(note.NoteError, msg=bad):
                note.positive_int(bad, "X")


class BodyFileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "outputs"
        self.dir.mkdir()
        self.outside = Path(self.tmp.name) / "outside.md"
        self.outside.write_text("秘密", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_a_file_under_the_allowed_directory(self):
        (self.dir / "a.md").write_text("本文\n", encoding="utf-8")
        self.assertEqual(note.read_body_file(self.dir / "a.md", self.dir), "本文\n")

    def test_rejects_files_outside_and_traversal_and_symlinks(self):
        with self.assertRaises(note.NoteError):
            note.read_body_file(self.outside, self.dir)
        with self.assertRaises(note.NoteError):
            note.read_body_file(self.dir / ".." / "outside.md", self.dir)
        os.symlink(self.outside, self.dir / "link.md")
        with self.assertRaises(note.NoteError):
            note.read_body_file(self.dir / "link.md", self.dir)

    def test_rejects_missing_empty_and_huge_files(self):
        with self.assertRaises(note.NoteError):
            note.read_body_file(self.dir / "none.md", self.dir)
        (self.dir / "empty.md").write_text(" \n", encoding="utf-8")
        with self.assertRaises(note.NoteError):
            note.read_body_file(self.dir / "empty.md", self.dir)
        (self.dir / "big.md").write_text("x" * (note.MAX_BODY + 1), encoding="utf-8")
        with self.assertRaises(note.NoteError):
            note.read_body_file(self.dir / "big.md", self.dir)


class NoteOperationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "add.md").write_text("\n追記の本文\n\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_appended_body_joins_with_one_blank_line(self):
        self.assertEqual(note.appended_body("既存\n\n\n", "\n追記\n"), "既存\n\n追記\n")

    def test_add_posts_the_file_body_to_the_issue_notes(self):
        glab = FakeGitlab()
        out = note.add_note("g/p", "2595", self.dir / "add.md", glab, self.dir)
        self.assertEqual(glab.calls, [("POST", "projects/g%2Fp/issues/2595/notes", {"body": "\n追記の本文\n\n"})])
        self.assertIn("99", out)

    def test_append_reads_then_puts_existing_plus_addition(self):
        glab = FakeGitlab("既存の本文\n")
        note.append_note("g/p", "2595", "1106088", self.dir / "add.md", glab, self.dir)
        endpoint = "projects/g%2Fp/issues/2595/notes/1106088"
        self.assertEqual(glab.calls, [("GET", endpoint, None), ("PUT", endpoint, {"body": "既存の本文\n\n追記の本文\n"})])

    def test_append_stops_when_the_existing_body_is_missing(self):
        glab = lambda method, endpoint, payload=None: "{}"
        with self.assertRaises(note.NoteError):
            note.append_note("g/p", "1", "2", self.dir / "add.md", glab, self.dir)

    def test_nothing_is_sent_when_the_arguments_are_bad(self):
        glab = FakeGitlab()
        for args in (("g/p", "x", self.dir / "add.md"), ("a b", "1", self.dir / "add.md"), ("g/p", "1", "/etc/passwd")):
            with self.assertRaises(note.NoteError):
                note.add_note(*args, glab, self.dir)
        self.assertEqual(glab.calls, [])

    def test_main_prints_usage_for_wrong_arguments(self):
        self.assertEqual(note.main(["sbxd-issue-note"]), 2)
        self.assertEqual(note.main(["sbxd-issue-note", "delete", "a", "1", "f"]), 2)


if __name__ == "__main__":
    unittest.main()
