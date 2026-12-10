import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import pick, profiles  # noqa: E402
from sandboxd.config import Config, DbConfig, SbxdError  # noqa: E402

RX1 = """
[mounts]
ro = ["~/workspace"]
rw = []
[links]
exclude = ["secret"]
[env]
pass = ["A"]
[gitlab]
host = "gitlab.example.test"
[db]
settings_files = ["config/settings/test.local.yml"]
database_prefix = "test_x"
"""
CORE = """
[env]
pass = ["B"]
[gitlab]
host = "gitlab.example.test"
[db]
settings_files = ["spec/dummy/config/settings/test.local.yml"]
database_prefix = "test_x"
"""


class ProfilesTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        (self.dir / "rx_1.toml").write_text(RX1)
        (self.dir / "rx_1_core.toml").write_text(CORE)

    def test_detect_name(self):
        self.assertEqual(profiles.detect_profile_name("/w/rx_1__feature_x"), "rx_1")
        self.assertEqual(profiles.detect_profile_name("/w/rx_1"), "rx_1")

    def test_resolve_by_worktree_name(self):
        got = profiles.resolve_profiles(["/w/rx_1__a", "/w/rx_1_core__b", "/w/other"], None, self.dir)
        self.assertEqual([(n, str(wt)) for n, wt, _ in got], [("rx_1", "/w/rx_1__a"), ("rx_1_core", "/w/rx_1_core__b")])

    def test_explicit(self):
        got = profiles.resolve_profiles(["/w/a", "/w/b"], "rx_1", self.dir)
        self.assertEqual([(n, wt) for n, wt, _ in got], [("rx_1", None)])
        with self.assertRaises(SbxdError):
            profiles.resolve_profiles(["/w/a"], "none", self.dir)

    def test_merge(self):
        applied = profiles.resolve_profiles(["/w/rx_1__a", "/w/rx_1_core__b"], None, self.dir)
        merged, extra_rw, db_files = profiles.apply_profiles(Config(pass_env=["G"]), applied)
        self.assertEqual(merged.pass_env, ["G", "A", "B"])
        self.assertEqual(merged.ro, ["~/workspace"])
        self.assertEqual(merged.link_exclude, ["secret"])
        self.assertEqual(merged.gitlab_host, "gitlab.example.test")
        self.assertEqual(merged.db.database_prefix, "test_x")
        self.assertEqual(db_files, [(Path("/w/rx_1__a"), ["config/settings/test.local.yml"]),
                                    (Path("/w/rx_1_core__b"), ["spec/dummy/config/settings/test.local.yml"])])

    def test_conflicts(self):
        (self.dir / "a.toml").write_text('[gitlab]\nhost = "one.example"\n')
        (self.dir / "b.toml").write_text('[gitlab]\nhost = "two.example"\n')
        (self.dir / "c.toml").write_text('[db]\ndatabase_prefix = "other"\n')
        for wts in (["/w/a", "/w/b"], ["/w/rx_1", "/w/c"]):
            with self.subTest(wts=wts), self.assertRaises(SbxdError):
                profiles.apply_profiles(Config(), profiles.resolve_profiles(wts, None, self.dir))

    def test_global_db_and_gitlab_kept(self):
        cfg = Config(db=DbConfig(database_prefix="test_x", settings_files=["g.yml"]), gitlab_host="gitlab.example.test")
        merged, _, db_files = profiles.apply_profiles(cfg, profiles.resolve_profiles(["/w/rx_1"], None, self.dir))
        self.assertEqual(db_files[0], (None, ["g.yml"]))
        self.assertEqual(merged.gitlab_host, "gitlab.example.test")

    def test_invalid_profile(self):
        for text in ("[shell]\npath = '/bin/sh'\n", "[mounts]\nstate = []\n", "[gitlab]\nhost = 'a b'\n", "[db\n"):
            (self.dir / "bad.toml").write_text(text)
            with self.subTest(text=text), self.assertRaises(SbxdError):
                profiles.load_profile("bad", self.dir)


class CopyLegacyTest(unittest.TestCase):
    def test_copy_once(self):
        with tempfile.TemporaryDirectory() as d:
            old, new = Path(d) / "sbx", Path(d) / "sbxd"
            (old / "profiles").mkdir(parents=True)
            (old / "config.toml").write_text("[env]\n")
            (old / "profiles/rx_1.toml").write_text("[env]\n")
            self.assertEqual(profiles.copy_legacy_config(new, old), [new / "config.toml", new / "profiles"])
            self.assertTrue((new / "profiles/rx_1.toml").is_file())
            (old / "config.toml").write_text("[env]\npass = ['X']\n")
            self.assertEqual(profiles.copy_legacy_config(new, old), [])
            self.assertEqual((new / "config.toml").read_text(), "[env]\n")

    def test_nothing_to_copy(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(profiles.copy_legacy_config(Path(d) / "a", Path(d) / "b"), [])


class PickTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(os.path.realpath(d.name))
        for n in ("a", "b", ".hidden"):
            (self.root / "ws" / n).mkdir(parents=True)

    def test_candidates_and_order(self):
        cands = pick.list_candidates(f"{self.root}/ws:/nonexistent", self.root)
        self.assertEqual(cands, [self.root / "ws/a", self.root / "ws/b"])
        with self.assertRaises(SbxdError):
            pick.list_candidates("", self.root)

    def test_pick_puts_cwd_first_and_preselects(self):
        seen = {}

        def fake(lines, pre):
            seen["lines"], seen["pre"] = lines, pre
            return [str(self.root / "ws/b"), str(self.root / "ws/a")]

        got = pick.pick_worktrees(self.root / "ws/a", {"REPOS": f"{self.root}/ws"}, self.root, fzf=fake)
        self.assertEqual(got, [str(self.root / "ws/a"), str(self.root / "ws/b")])
        self.assertEqual(seen["lines"][0], str(self.root / "ws/a"))
        self.assertTrue(seen["pre"])

    def test_cancel(self):
        with self.assertRaises(SbxdError):
            pick.pick_worktrees(self.root, {"REPOS": f"{self.root}/ws"}, self.root, fzf=lambda *_: None)


if __name__ == "__main__":
    unittest.main()
