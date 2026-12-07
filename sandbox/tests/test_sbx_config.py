import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_sbx import has_seq, sbx  # noqa: E402


class ParseConfigTest(unittest.TestCase):
    def test_full(self):
        c = sbx.parse_config({"env": {"pass": ["A"], "secrets": ["B_TOKEN"]},
                              "mounts": {"ro": ["~/.zshrc"], "rw": ["~/.kiro/outputs"],
                                         "state": ["~/.zsh_history", "~/.local/share/zoxide/"]},
                              "shell": {"path": "/usr/bin/zsh"}})
        self.assertEqual(c.rw, ["~/.kiro/outputs"])
        self.assertEqual((c.pass_env, c.secret_env, c.ro, c.state, c.shell),
                         (["A"], ["B_TOKEN"], ["~/.zshrc"], ["~/.zsh_history", "~/.local/share/zoxide/"], "/usr/bin/zsh"))

    def test_empty_and_missing_file(self):
        c = sbx.parse_config({})
        self.assertEqual((c.pass_env, c.secret_env, c.ro, c.state, c.shell), ([], [], [], [], None))
        self.assertEqual(sbx.load_config("/nonexistent/config.toml"), sbx.Config())

    def test_invalid(self):
        bad = [{"env": {"pass": ["1BAD"]}}, {"env": {"secrets": ["A-B"]}}, {"env": {"pass": "A"}}, {"mounts": {"ro": "x"}},
               {"shell": {"path": "zsh"}}, {"shell": {"path": 1}}, {"mounts": 1}, {"unknown": {}}]
        for data in bad:
            with self.assertRaises(sbx.SbxError, msg=str(data)):
                sbx.parse_config(data)

    def test_invalid_toml_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "config.toml"
            p.write_text("[env\n", encoding="utf-8")
            with self.assertRaises(sbx.SbxError):
                sbx.load_config(p)

    def test_profile_secrets(self):
        p = sbx.parse_profile({"env": {"pass": ["A"], "secrets": ["S"]}})
        self.assertEqual((p.pass_env, p.secret_env), (["A"], ["S"]))
        with self.assertRaises(sbx.SbxError):
            sbx.parse_profile({"env": {"secrets": ["bad name"]}})


class HomeFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.dotfiles = self.home / "git" / "dotfiles"
        self.private = self.home / "git" / "dotfiles-private"
        for d in (self.dotfiles / "sheldon", self.private, self.home / ".ssh", self.home / ".config" / "glab-cli",
                  self.home / ".config" / "bat", self.home / ".local" / "share" / "sheldon"):
            d.mkdir(parents=True)
        (self.dotfiles / ".zshrc").write_text("x")
        (self.private / "secret.zsh").write_text("x")
        (self.home / ".zshrc").symlink_to(self.dotfiles / ".zshrc")
        (self.home / ".config" / "sheldon").symlink_to(self.dotfiles / "sheldon")
        (self.home / ".zshrc.private").symlink_to(self.private / "secret.zsh")
        (self.home / ".zprofile.local").write_text("export GITLAB_TOKEN=x")

    def tearDown(self):
        self.tmp.cleanup()


class DeniedTest(HomeFixture):
    def test_denied_paths_and_their_parents(self):
        for rel in (".ssh", ".ssh/id_rsa", ".zprofile.local", ".config/glab-cli", ".config", "git/dotfiles-private",
                    "git", ".kiro", ".local/share/kiro-cli", ".zsh_history"):
            self.assertIsNotNone(sbx.denied_reason(self.home / rel, self.home), rel)

    def test_home_itself_is_denied(self):
        self.assertIsNotNone(sbx.denied_reason(self.home, self.home))

    def test_links_into_denied_places_are_denied(self):
        self.assertIsNotNone(sbx.denied_reason(self.home / ".zshrc.private", self.home))

    def test_ordinary_config_is_allowed(self):
        for rel in (".zshrc", ".config/sheldon", ".config/bat", ".local/share/sheldon", "git/dotfiles"):
            self.assertIsNone(sbx.denied_reason(self.home / rel, self.home), rel)


class KiroOutputsExceptionTest(HomeFixture):
    def setUp(self):
        super().setUp()
        (self.home / ".kiro" / "outputs" / "specs").mkdir(parents=True)
        (self.home / ".kiro" / "agents").mkdir(parents=True)

    def test_kiro_outputs_is_allowed_but_the_rest_of_kiro_is_not(self):
        self.assertIsNone(sbx.denied_reason(self.home / ".kiro/outputs", self.home))
        self.assertIsNone(sbx.denied_reason(self.home / ".kiro/outputs/specs", self.home))
        for rel in (".kiro", ".kiro/agents", ".kiro/outputs_other"):
            self.assertIsNotNone(sbx.denied_reason(self.home / rel, self.home), rel)

    def test_link_from_outputs_to_a_denied_place_is_still_denied(self):
        (self.home / ".kiro/outputs/leak").symlink_to(self.home / ".ssh")
        self.assertIsNotNone(sbx.denied_reason(self.home / ".kiro/outputs/leak", self.home))

    def test_rw_entries_become_shared_writable_mounts_after_read_only_items(self):
        pairs, _ = sbx.plan_home_mounts([str(self.home / ".kiro/outputs")], self.home, "rw")
        self.assertEqual(pairs, [(self.home / ".kiro/outputs", self.home / ".kiro/outputs")])
        with self.assertRaises(sbx.SbxError) as cm:
            sbx.plan_home_mounts([str(self.home / ".ssh")], self.home, "rw")
        self.assertIn("[mounts] rw", str(cm.exception))
        plan = sbx.MountPlan(cwd=Path("/w"), rw=[Path("/w")])
        plan.extra_ro_files.append((self.home / ".kiro/agents", self.home / ".kiro/agents"))
        plan.shared_rw = pairs
        args = sbx.bwrap_args(plan.rw, "/run/x", ["true"], str(self.home), [], {}, plan=plan)
        self.assertTrue(has_seq(args, ["--bind", str(self.home / ".kiro/outputs"), str(self.home / ".kiro/outputs")]))
        self.assertLess(args.index(str(self.home / ".kiro/agents")), args.index(str(self.home / ".kiro/outputs")))

    def test_private_kiro_references_is_an_exception_but_the_rest_of_private_is_not(self):
        (self.private / "kiro" / "references").mkdir(parents=True)
        (self.private / "kiro" / "agents").mkdir(parents=True)
        self.assertIsNone(sbx.denied_reason(self.private / "kiro/references", self.home))
        for p in (self.private, self.private / "kiro", self.private / "kiro/agents", self.private / "secret.zsh"):
            self.assertIsNotNone(sbx.denied_reason(p, self.home), p)

    def test_kiro_outputs_is_no_longer_a_sandbox_specific_state_dir(self):
        self.assertNotIn("outputs", sbx.KIRO_STATE_DIRS)


class PlanHomeMountsTest(HomeFixture):
    def test_links_are_shown_as_their_real_targets_at_the_same_path(self):
        pairs, warnings = sbx.plan_home_mounts([str(self.home / ".zshrc"), str(self.home / ".config/sheldon")], self.home)
        self.assertEqual(pairs, [(self.dotfiles / ".zshrc", self.home / ".zshrc"),
                                 (self.dotfiles / "sheldon", self.home / ".config/sheldon")])
        self.assertEqual(warnings, [])

    def test_tilde_and_glob(self):
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            pairs, _ = sbx.plan_home_mounts(["~/.config/b*"], self.home)
        self.assertEqual(pairs, [(self.home / ".config/bat", self.home / ".config/bat")])

    def test_missing_entries_are_warnings(self):
        pairs, warnings = sbx.plan_home_mounts([str(self.home / ".nope")], self.home)
        self.assertEqual(pairs, [])
        self.assertEqual(len(warnings), 1)

    def test_denied_entries_stop_with_an_error(self):
        for entry in (".ssh", ".zprofile.local", ".config", ".zshrc.private", "git/dotfiles-private/secret.zsh"):
            with self.assertRaises(sbx.SbxError, msg=entry):
                sbx.plan_home_mounts([str(self.home / entry)], self.home)

    def test_glob_that_matches_a_denied_path_is_an_error(self):
        with self.assertRaises(sbx.SbxError):
            sbx.plan_home_mounts([str(self.home / ".config/*")], self.home)


class PlanStateMountsTest(HomeFixture):
    def test_files_and_directories_under_the_state_root(self):
        root = self.root / "state"
        out = sbx.plan_state_mounts([str(self.home / ".zsh_history"), str(self.home / ".local/share/zoxide") + "/"],
                                    self.home, root)
        self.assertEqual(out, [(root / ".zsh_history", self.home / ".zsh_history", False),
                               (root / ".local/share/zoxide", self.home / ".local/share/zoxide", True)])

    def test_outside_home_or_home_itself_is_an_error(self):
        for entry in ("/etc/passwd", str(self.home), str(self.root / "other")):
            with self.assertRaises(sbx.SbxError, msg=entry):
                sbx.plan_state_mounts([entry], self.home, self.root / "state")

    def test_state_is_mounted_writable_after_the_read_only_items(self):
        plan = sbx.MountPlan(cwd=Path("/w"), rw=[Path("/w")])
        plan.extra_ro_files.append((self.dotfiles / ".zshrc", self.home / ".zshrc"))
        plan.state_mounts = [(self.root / "state/.zsh_history", self.home / ".zsh_history", False)]
        args = sbx.bwrap_args(plan.rw, "/run/x", ["true"], str(self.home), [], {}, plan=plan)
        i_ro = args.index(str(self.home / ".zshrc"))
        i_state = args.index(str(self.home / ".zsh_history"))
        self.assertLess(i_ro, i_state)
        self.assertTrue(has_seq(args, ["--bind", str(self.root / "state/.zsh_history"), str(self.home / ".zsh_history")]))


class BuildPlanWithConfigTest(HomeFixture):
    def test_config_and_profile_are_merged(self):
        wt = self.root / "proj__x"
        wt.mkdir()
        profiles = self.root / "profiles"
        profiles.mkdir()
        (profiles / "proj.toml").write_text('[env]\npass = ["P1", "C1"]\nsecrets = ["PS"]\n', encoding="utf-8")
        config = sbx.Config(pass_env=["C1"], secret_env=["CS"], ro=[str(self.home / ".zshrc")],
                            state=[str(self.home / ".zsh_history")], shell="/usr/bin/zsh")
        import argparse
        args = argparse.Namespace(worktrees=[str(wt)], profile=None, ro=[], pass_env=["A1"])
        with mock.patch.dict(os.environ, {"SBX_PROFILE_DIR": str(profiles), "XDG_DATA_HOME": str(self.root / "data"),
                                          "HOME": str(self.home)}):
            plan, pass_env = sbx.build_plan(args, self.home, [], config=config)
        self.assertEqual(pass_env, ["C1", "P1", "A1"])                     # 重複は1つに
        self.assertEqual(plan.secret_env, ["CS", "PS"])
        self.assertIn((self.dotfiles / ".zshrc", self.home / ".zshrc"), plan.extra_ro_files)
        self.assertEqual(plan.state_mounts[0][1], self.home / ".zsh_history")
        self.assertEqual(plan.shell, "/usr/bin/zsh")


if __name__ == "__main__":
    unittest.main()


class SandboxBundleAndExcludesTest(unittest.TestCase):
    def test_vendor_bundle_is_added_to_the_global_excludes_once(self):
        self.assertEqual(sbx.sandbox_global_excludes(""), "# sbx（サンドボックスの中だけ）\nvendor/bundle/\n")
        self.assertEqual(sbx.sandbox_global_excludes(".kiro/\n"), ".kiro/\n# sbx（サンドボックスの中だけ）\nvendor/bundle/\n")
        self.assertEqual(sbx.sandbox_global_excludes(".kiro/"), ".kiro/\n# sbx（サンドボックスの中だけ）\nvendor/bundle/\n")
        self.assertEqual(sbx.sandbox_global_excludes(".kiro/\nvendor/bundle/\n"), ".kiro/\nvendor/bundle/\n")

    def test_bundle_user_config_sets_only_the_path(self):
        self.assertEqual(sbx.BUNDLE_USER_CONFIG_TEXT, '---\nBUNDLE_PATH: "vendor/bundle"\n')
        env = sbx.sandbox_env({}, Path("/home/u"), [])
        self.assertEqual(env["BUNDLE_USER_CONFIG"], "/run/sbx/sock/bundle_config")
