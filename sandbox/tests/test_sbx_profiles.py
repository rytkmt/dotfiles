import argparse
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_sbx import sbx  # noqa: E402

CORE = '[mounts]\nro = ["{ws}"]\n[gitlab]\nhost = "gl.test"\n[db]\nsettings_files = ["spec/dummy/config/settings/test.local.yml"]\n'
APP = '[mounts]\nro = ["{ws}"]\n[env]\npass = ["A"]\n[gitlab]\nhost = "gl.test"\n[db]\nsettings_files = ["config/settings/test.local.yml"]\n'


class MultiProfileFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.ws = self.root / "workspace"
        self.home = self.root / "home"
        self.home.mkdir()
        self.dev = self.root / "dev"
        self.core = self.ws / "core__feat"
        self.app = self.ws / "app__feat"
        self.other = self.ws / "other__feat"
        for wt, rel in ((self.core, "spec/dummy/config/settings"), (self.app, "config/settings")):
            (wt / rel).mkdir(parents=True)
            target = self.dev / wt.name / "test.local.yml"
            target.parent.mkdir(parents=True)
            target.write_text("db:\n  user: postgres\n  password: x\n", encoding="utf-8")
            (wt / rel / "test.local.yml").symlink_to(target)
        self.other.mkdir()
        self.profiles = self.root / "profiles"
        self.profiles.mkdir()
        (self.profiles / "core.toml").write_text(CORE.format(ws=self.ws), encoding="utf-8")
        (self.profiles / "app.toml").write_text(APP.format(ws=self.ws), encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"SBX_PROFILE_DIR": str(self.profiles), "XDG_DATA_HOME": str(self.root / "data"),
                                                "HOME": str(self.home)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _plan(self, *worktrees, profile=None):
        args = argparse.Namespace(worktrees=[str(w) for w in worktrees], profile=profile, ro=[], pass_env=[])
        return sbx.build_plan(args, self.home, [], config=sbx.Config())


class ResolveProfilesTest(MultiProfileFixture):
    def test_each_worktree_gets_its_own_profile(self):
        applied = sbx.resolve_profiles([str(self.core), str(self.app), str(self.other)], None, self.profiles)
        self.assertEqual([(n, wt) for n, wt, _ in applied], [("core", self.core), ("app", self.app)])

    def test_explicit_profile_applies_to_all_and_must_exist(self):
        applied = sbx.resolve_profiles([str(self.core), str(self.app)], "app", self.profiles)
        self.assertEqual([(n, wt) for n, wt, _ in applied], [("app", None)])
        with self.assertRaises(sbx.SbxError):
            sbx.resolve_profiles([str(self.core)], "nope", self.profiles)

    def test_same_profile_for_two_worktrees_is_read_once_and_applied_to_both(self):
        app2 = self.ws / "app__other"
        app2.mkdir()
        with mock.patch.object(sbx, "load_profile", wraps=sbx.load_profile) as m:
            applied = sbx.resolve_profiles([str(self.app), str(app2)], None, self.profiles)
        self.assertEqual(m.call_count, 1)
        self.assertEqual([wt for _, wt, _ in applied], [self.app, app2])


class MergeProfilesTest(unittest.TestCase):
    def test_lists_are_unioned_in_order(self):
        a = sbx.Profile(ro=["x"], pass_env=["A"], secret_env=["S"], link_exclude=["k"])
        b = sbx.Profile(ro=["x", "y"], pass_env=["B", "A"], rw=["r"])
        m = sbx.merge_profiles([a, b])
        self.assertEqual((m.ro, m.pass_env, m.secret_env, m.link_exclude, m.rw), (["x", "y"], ["A", "B"], ["S"], ["k"], ["r"]))

    def test_db_settings_files_are_unioned_and_other_values_must_agree(self):
        a = sbx.Profile(db=sbx.DbConfig(settings_files=["a.yml"]))
        b = sbx.Profile(db=sbx.DbConfig(settings_files=["b.yml", "a.yml"]))
        self.assertEqual(sbx.merge_profiles([a, b]).db.settings_files, ["a.yml", "b.yml"])
        self.assertEqual(a.db.settings_files, ["a.yml"], "元のプロファイルは、変更しない")
        c = sbx.Profile(db=sbx.DbConfig(settings_files=["c.yml"], slot_min=10, slot_max=12))
        with self.assertRaises(sbx.SbxError):
            sbx.merge_profiles([a, c])

    def test_conflicting_gitlab_is_an_error_and_one_gitlab_is_kept(self):
        g1 = sbx.Profile(gitlab=sbx.GitlabConfig(host="a.test"))
        g2 = sbx.Profile(gitlab=sbx.GitlabConfig(host="b.test"))
        self.assertEqual(sbx.merge_profiles([g1, sbx.Profile(), g1]).gitlab.host, "a.test")
        with self.assertRaises(sbx.SbxError):
            sbx.merge_profiles([g1, g2])

    def test_empty(self):
        m = sbx.merge_profiles([])
        self.assertEqual((m.ro, m.db, m.gitlab), ([], None, None))


class BuildPlanMultiTest(MultiProfileFixture):
    def test_both_profiles_apply_and_each_db_settings_file_is_overridden(self):
        plan, pass_env = self._plan(self.core, self.app)
        self.assertEqual(plan.profiles, [("core", self.core), ("app", self.app)])
        self.assertEqual(plan.db_targets, [self.dev / "core__feat" / "test.local.yml", self.dev / "app__feat" / "test.local.yml"])
        self.assertEqual(plan.gitlab.host, "gl.test")
        self.assertEqual(pass_env, ["A"])
        self.assertEqual(plan.ro, [self.ws])

    def test_db_settings_of_one_project_are_not_looked_up_in_another(self):
        # app の settings_files（config/settings/...）を、core の worktree の中では探さない
        (self.core / "config" / "settings").mkdir(parents=True)
        (self.core / "config" / "settings" / "test.local.yml").write_text("db:\n  user: x\n", encoding="utf-8")
        plan, _ = self._plan(self.core, self.app)
        self.assertNotIn(self.core / "config" / "settings" / "test.local.yml", plan.db_targets)

    def test_worktree_without_a_profile_gets_nothing_extra(self):
        plan, _ = self._plan(self.other, self.app)
        self.assertEqual(plan.profiles, [("app", self.app)])
        self.assertEqual(plan.db_targets, [self.dev / "app__feat" / "test.local.yml"])
        plan, _ = self._plan(self.other)
        self.assertEqual((plan.profiles, plan.db, plan.gitlab, plan.ro), ([], None, None, []))

    def test_explicit_profile_looks_up_db_settings_in_all_worktrees(self):
        plan, _ = self._plan(self.core, self.app, profile="app")
        self.assertEqual(plan.profiles, [("app", None)])
        self.assertEqual(plan.db_targets, [self.dev / "app__feat" / "test.local.yml"])

    def test_missing_db_settings_file_is_an_error(self):
        (self.app / "config" / "settings" / "test.local.yml").unlink()
        with self.assertRaises(sbx.SbxError):
            self._plan(self.app)

    def test_conflicting_db_settings_between_profiles_is_an_error(self):
        (self.profiles / "core.toml").write_text(CORE.format(ws=self.ws) + "slot_min = 50\nslot_max = 59\n", encoding="utf-8")
        with self.assertRaises(sbx.SbxError):
            self._plan(self.core, self.app)

    def test_workspaces_env_lists_the_writable_worktrees_in_order(self):
        plan, _ = self._plan(self.core, self.app)
        self.assertEqual(sbx.workspaces_env(plan), f"{self.core}:{self.app}")
        self.assertNotIn(".git", sbx.workspaces_env(plan))

    def test_show_lists_the_worktrees_and_marks_the_first(self):
        code, text = sbx.show_workspaces({"SBX_WORKSPACES": "/w/core:/w/app"})
        self.assertEqual(code, 0)
        self.assertEqual(text.splitlines()[1:], ["  /w/core  ← 作業ディレクトリ", "  /w/app"])
        code, text = sbx.show_workspaces({})
        self.assertEqual(code, 1)
        self.assertIn("サンドボックスの外", text)

    def test_summary_lists_the_applied_profiles(self):
        plan, _ = self._plan(self.core, self.app)
        self.assertIn("プロファイル: core（core__feat）, app（app__feat）", sbx.summarize(plan))


if __name__ == "__main__":
    unittest.main()
