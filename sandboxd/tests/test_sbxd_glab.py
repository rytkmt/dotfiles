import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_loader = importlib.machinery.SourceFileLoader("sbxd_glab", str(REPO / "sandboxd" / "shims" / "sbxd-glab"))
g = importlib.util.module_from_spec(importlib.util.spec_from_loader("sbxd_glab", _loader))
_loader.exec_module(g)


class BuildArgvTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "outputs"
        self.dir.mkdir()
        self.body = self.dir / "body.md"
        self.body.write_text("# Summary\n- 本文 $(id) `x`\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_description_file_becomes_description(self):
        argv = g.build_argv(["mr", "create", "--title", "Draft: x yet", "--description-file", str(self.body), "--yes"], self.dir,
                            lambda: None)
        self.assertEqual(argv, ["glab", "mr", "create", "--title", "Draft: x yet", "--yes",
                                "--description", "# Summary\n- 本文 $(id) `x`\n"])
        argv = g.build_argv(["issue", "update", "12", f"--description-file={self.body}"], self.dir, lambda: None)
        self.assertEqual(argv[:4], ["glab", "issue", "update", "12"])
        self.assertEqual(argv[-2], "--description")

    def test_without_description_file_passes_through(self):
        self.assertEqual(g.build_argv(["mr", "update", "5", "--title", "y"], self.dir, lambda: None),
                         ["glab", "mr", "update", "5", "--title", "y"])

    def test_repo_is_added_from_origin_unless_given(self):
        find = lambda: "group/sub/project"
        self.assertEqual(g.build_argv(["mr", "create", "--title", "x"], self.dir, find)[-2:], ["--repo", "group/sub/project"])
        for given in (["--repo", "a/b"], ["-R", "a/b"], ["--repo=a/b"]):
            argv = g.build_argv(["mr", "create", *given], self.dir, find)
            self.assertNotIn("group/sub/project", argv, given)

    def test_origin_repo_parses_https_urls_only(self):
        cases = {"https://gitlab.example.com/group/project.git": "group/project",
                 "https://gitlab.example.com/group/sub/project": "group/sub/project",
                 "https://gitlab.example.com/group/project/": "group/project",
                 "git@gitlab.example.com:group/project.git": None,
                 "https://user:pass@gitlab.example.com/group/project.git": None,
                 "https://gitlab.example.com/project": None, "": None}
        for url, want in cases.items():
            self.assertEqual(g.origin_repo(lambda u=url: u), want, url)

    def test_other_subcommands_are_refused(self):
        for args in (["mr", "merge", "5"], ["mr", "approve", "5"], ["api", "projects"], ["issue", "close", "3"], ["mr"], []):
            with self.assertRaises(g.GlabError, msg=args):
                g.build_argv(args, self.dir)

    def test_description_and_ready_are_refused(self):
        for args in (["mr", "create", "--description", "x"], ["mr", "create", "-d", "x"], ["mr", "create", "--description=x"],
                     ["mr", "update", "5", "--ready"], ["mr", "update", "5", "-r"], ["mr", "update", "5", "--description-file"]):
            with self.assertRaises(g.GlabError, msg=args):
                g.build_argv(args, self.dir)

    def test_body_file_must_be_under_the_allowed_directory(self):
        outside = Path(self.tmp.name) / "secret.md"
        outside.write_text("x")
        os.symlink(outside, self.dir / "link.md")
        for path in (outside, self.dir / ".." / "secret.md", self.dir / "link.md", self.dir / "none.md"):
            with self.assertRaises(g.GlabError, msg=str(path)):
                g.build_argv(["mr", "create", "--description-file", str(path)], self.dir)


if __name__ == "__main__":
    unittest.main()
