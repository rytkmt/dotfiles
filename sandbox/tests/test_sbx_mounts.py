import argparse
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_sbx import has_seq, sbx, seq_index  # noqa: E402

GIT_ENV = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, check=True, capture_output=True)


class GitFixture(unittest.TestCase):
    """main（通常のリポジトリ）と、そこから作った linked worktree（wt）を用意する。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.main = self.root / "main"
        self.main.mkdir()
        git(self.main, "init", "-q", "-b", "master")
        git(self.main, "commit", "-q", "--allow-empty", "-m", "init")
        self.wt = self.root / "wt"
        git(self.main, "worktree", "add", "-q", "-b", "t", str(self.wt))
        self.common = self.main / ".git"

    def tearDown(self):
        self.tmp.cleanup()


class GitProtectionTest(GitFixture):
    def test_linked_worktree_exposes_common_dir_rw_and_protects_hooks_config_and_pointer(self):
        rw, ro, empty_dirs, nulls = sbx.git_protection(self.wt)
        self.assertIn(self.common, rw)
        self.assertIn(self.wt / ".git", ro)
        self.assertIn(self.common / "config", ro)
        self.assertIn(self.common / "hooks", ro)
        self.assertEqual((empty_dirs, nulls), ([], []))

    def test_plain_repository_protects_hooks_and_config_without_extra_rw(self):
        rw, ro, _, _ = sbx.git_protection(self.main)
        self.assertEqual(rw, [])
        self.assertIn(self.common / "config", ro)
        self.assertIn(self.common / "hooks", ro)
        self.assertNotIn(self.main / ".git", ro)

    def test_relative_gitdir_pointer_is_resolved(self):
        (self.wt / ".git").write_text("gitdir: ../main/.git/worktrees/wt\n")
        rw, ro, _, _ = sbx.git_protection(self.wt)
        self.assertIn(self.common, rw)
        self.assertIn(self.common / "config", ro)

    def test_missing_hooks_dir_is_covered_by_an_empty_dir(self):
        shutil.rmtree(self.common / "hooks")
        _, ro, empty_dirs, _ = sbx.git_protection(self.wt)
        self.assertEqual(empty_dirs, [self.common / "hooks"])
        self.assertNotIn(self.common / "hooks", ro)

    def test_worktree_config_files_are_protected_when_the_extension_is_enabled(self):
        git(self.main, "config", "extensions.worktreeConfig", "true")
        _, ro, _, nulls = sbx.git_protection(self.wt)
        self.assertIn(self.common / "config.worktree", nulls)
        self.assertIn(self.common / "worktrees" / "wt" / "config.worktree", nulls)
        (self.common / "config.worktree").write_text("[core]\n")
        _, ro, _, nulls = sbx.git_protection(self.wt)
        self.assertIn(self.common / "config.worktree", ro)
        self.assertNotIn(self.common / "config.worktree", nulls)

    def test_worktree_config_is_not_touched_when_the_extension_is_off(self):
        _, _, _, nulls = sbx.git_protection(self.wt)
        self.assertEqual(nulls, [])

    def test_submodule_hooks_and_config_are_protected(self):
        sub = self.common / "modules" / "libs" / "foo"
        (sub / "hooks").mkdir(parents=True)
        (sub / "config").write_text("[core]\n")
        _, ro, _, _ = sbx.git_protection(self.wt)
        self.assertIn(sub / "hooks", ro)
        self.assertIn(sub / "config", ro)

    def test_directory_without_git_has_nothing_to_protect(self):
        plain = self.root / "plain"
        plain.mkdir()
        self.assertEqual(sbx.git_protection(plain), ([], [], [], []))


class ScanLinksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.dev = self.root / "dev"
        (self.dev / "somedir").mkdir(parents=True)
        for name in ("a.yml", "ok.key", "production.key", "staging.key", "my_secret.key"):
            (self.dev / name).write_text("x")
        self.wt = self.root / "wt"
        (self.wt / "config" / "credentials").mkdir(parents=True)
        (self.wt / "real.txt").write_text("x")

    def tearDown(self):
        self.tmp.cleanup()

    def _link(self, rel, target):
        p = self.wt / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.symlink_to(target)

    def test_files_outside_are_included_and_production_staging_are_excluded(self):
        self._link("config/a.yml", "../../dev/a.yml")                       # 相対リンク
        self._link("config/credentials/ok.key", self.dev / "ok.key")
        self._link("config/credentials/production.key", self.dev / "production.key")
        self._link("config/credentials/Staging.key", self.dev / "staging.key")   # 大文字小文字を区別しない
        self._link("innocent_name", self.dev / "production.key")            # リンク先の名前で除外
        included, excluded, _ = sbx.scan_links(self.wt, sbx.DEFAULT_LINK_EXCLUDE, [])
        self.assertEqual(sorted(included), [self.dev / "a.yml", self.dev / "ok.key"])
        self.assertEqual(sorted(excluded), ["config/credentials/Staging.key", "config/credentials/production.key", "innocent_name"])

    def test_extra_exclude_keywords_from_the_profile(self):
        self._link("k", self.dev / "my_secret.key")
        included, excluded, _ = sbx.scan_links(self.wt, [*sbx.DEFAULT_LINK_EXCLUDE, "secret"], [])
        self.assertEqual((included, excluded), ([], ["k"]))

    def test_directories_dangling_internal_and_already_visible_links_are_skipped(self):
        self._link("dirlink", self.dev / "somedir")
        self._link("dangling", self.root / "nope")
        self._link("internal", self.wt / "real.txt")
        self._link("visible", self.dev / "a.yml")
        included, excluded, skipped = sbx.scan_links(self.wt, sbx.DEFAULT_LINK_EXCLUDE, [self.dev])
        self.assertEqual((included, excluded), ([], []))
        joined = "\n".join(skipped)
        for expected in ("dirlink: ディレクトリ", "dangling: リンク先がありません", "internal: worktree 内", "visible: すでに見える"):
            self.assertIn(expected, joined)

    def test_skip_dirs_and_depth_limit(self):
        self._link("vendor/bundle/x", self.dev / "a.yml")
        self._link("node_modules/y", self.dev / "a.yml")
        deep = "/".join(["d"] * (sbx.LINK_SCAN_MAX_DEPTH + 1)) + "/z"
        self._link(deep, self.dev / "a.yml")
        ok_depth = "/".join(["d"] * sbx.LINK_SCAN_MAX_DEPTH) + "/z"
        self._link(ok_depth, self.dev / "ok.key")
        included, _, _ = sbx.scan_links(self.wt, sbx.DEFAULT_LINK_EXCLUDE, [])
        self.assertEqual(included, [self.dev / "ok.key"])

    def test_symlinked_directories_are_not_followed(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "inner").symlink_to(self.dev / "a.yml")
        self._link("dirlink", outside)
        included, _, _ = sbx.scan_links(self.wt, sbx.DEFAULT_LINK_EXCLUDE, [])
        self.assertEqual(included, [])

    def test_same_target_is_included_once(self):
        self._link("one", self.dev / "a.yml")
        self._link("two", self.dev / "a.yml")
        included, _, _ = sbx.scan_links(self.wt, sbx.DEFAULT_LINK_EXCLUDE, [])
        self.assertEqual(included, [self.dev / "a.yml"])


class PlanMountsTest(GitFixture):
    def test_plan_combines_git_links_and_references(self):
        dev = self.root / "dev"
        dev.mkdir()
        (dev / "t.key").write_text("x")
        (dev / "production.key").write_text("x")
        (self.wt / "t.key").symlink_to(dev / "t.key")
        (self.wt / "production.key").symlink_to(dev / "production.key")
        ref = self.root / "ref"
        ref.mkdir()
        plan = sbx.plan_mounts([self.wt], [ref], [], [])
        self.assertEqual(plan.cwd, self.wt)
        self.assertEqual(plan.rw, [self.wt, self.common])
        self.assertEqual(plan.ro, [ref])
        self.assertEqual(plan.links, [dev / "t.key"])
        self.assertEqual(plan.excluded_links, ["wt/production.key"])
        self.assertIn(self.common / "hooks", plan.ro_overlays)

    def test_two_worktrees_of_the_same_repository_are_deduplicated(self):
        wt2 = self.root / "wt2"
        git(self.main, "worktree", "add", "-q", "-b", "t2", str(wt2))
        plan = sbx.plan_mounts([self.wt, wt2], [], [], [])
        self.assertEqual(plan.rw.count(self.common), 1)
        self.assertEqual(len(plan.ro_overlays), len(set(plan.ro_overlays)))

    def test_bwrap_mount_order_is_ref_then_rw_then_overlays_then_links(self):
        dev = self.root / "dev"
        dev.mkdir()
        (dev / "t.key").write_text("x")
        (self.wt / "t.key").symlink_to(dev / "t.key")
        ref = self.root / "ref"
        ref.mkdir()
        plan = sbx.plan_mounts([self.wt], [ref], [], [])
        args = sbx.bwrap_args(plan.rw, self.root / "run", ["true"], "/h", [], {}, plan=plan)
        i_ref = seq_index(args, ["--ro-bind", str(ref), str(ref)])
        i_rw = seq_index(args, ["--bind", str(self.common), str(self.common)])
        i_hooks = seq_index(args, ["--ro-bind", str(self.common / "hooks"), str(self.common / "hooks")])
        i_pointer = seq_index(args, ["--ro-bind", str(self.wt / ".git"), str(self.wt / ".git")])
        i_link = seq_index(args, ["--ro-bind", str(dev / "t.key"), str(dev / "t.key")])
        self.assertTrue(i_ref < i_rw < i_hooks < i_link)
        self.assertLess(i_rw, i_pointer)
        self.assertTrue(has_seq(args, ["--chdir", str(self.wt)]))

    def test_missing_hooks_and_null_overlays_use_the_empty_dir_and_dev_null(self):
        shutil.rmtree(self.common / "hooks")
        git(self.main, "config", "extensions.worktreeConfig", "true")
        plan = sbx.plan_mounts([self.wt], [], [], [])
        args = sbx.bwrap_args(plan.rw, "/run/x", ["true"], "/h", [], {}, plan=plan)
        self.assertTrue(has_seq(args, ["--ro-bind", "/run/x/empty", str(self.common / "hooks")]))
        self.assertTrue(has_seq(args, ["--ro-bind", "/dev/null", str(self.common / "config.worktree")]))


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name).resolve()

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, name, text):
        (self.dir / f"{name}.toml").write_text(text, encoding="utf-8")

    def test_load_valid_profile(self):
        self._write("app", '[mounts]\nro = ["~/workspace"]\nrw = ["/x"]\n[links]\nexclude = ["secret"]\n[env]\npass = ["FOO"]\n')
        p = sbx.load_profile("app", self.dir)
        self.assertEqual((p.ro, p.rw, p.link_exclude, p.pass_env), (["~/workspace"], ["/x"], ["secret"], ["FOO"]))

    def test_missing_profile_is_none_and_empty_profile_is_default(self):
        self.assertIsNone(sbx.load_profile("nope", self.dir))
        self._write("empty", "")
        p = sbx.load_profile("empty", self.dir)
        self.assertEqual((p.ro, p.rw, p.link_exclude, p.pass_env), ([], [], [], []))

    def test_invalid_profiles_raise(self):
        self._write("bad1", "[mounts]\nro = \"x\"\n")
        self._write("bad2", "mounts = 1\n")
        self._write("bad3", "[mounts\n")
        for name in ("bad1", "bad2", "bad3"):
            with self.assertRaises(sbx.SbxError, msg=name):
                sbx.load_profile(name, self.dir)

    def test_detect_profile_name(self):
        self.assertEqual(sbx.detect_profile_name("/w/app__feature_x"), "app")
        self.assertEqual(sbx.detect_profile_name("/w/core__a__b"), "core")
        self.assertEqual(sbx.detect_profile_name("/w/app"), "app")

    def test_expand_dirs_handles_glob_tilde_and_missing(self):
        (self.dir / "a1").mkdir()
        (self.dir / "a2").mkdir()
        (self.dir / "file").write_text("x")
        found, warnings = sbx.expand_dirs([str(self.dir / "a*"), str(self.dir / "file"), str(self.dir / "none")])
        self.assertEqual(found, [str(self.dir / "a1"), str(self.dir / "a2")])
        self.assertEqual(len(warnings), 2)


class BuildPlanTest(GitFixture):
    def _args(self, **kw):
        base = dict(worktrees=[str(self.root / "proj__feat")], profile=None, ro=[], pass_env=[])
        base.update(kw)
        return argparse.Namespace(**base)

    def setUp(self):
        super().setUp()
        self.home = self.root / "home"
        self.home.mkdir()
        self.proj = self.root / "proj__feat"
        self.proj.mkdir()
        self.profiles = self.root / "profiles"
        self.profiles.mkdir()
        self.ref = self.root / "refs" / "other"
        self.ref.mkdir(parents=True)

    def test_profile_is_found_from_the_worktree_name_and_applied(self):
        (self.profiles / "proj.toml").write_text(f'[mounts]\nro = ["{self.root}/refs/*"]\n[env]\npass = ["FOO"]\n')
        with mock.patch.dict(os.environ, {"SBX_PROFILE_DIR": str(self.profiles)}):
            plan, pass_env = sbx.build_plan(self._args(), self.home, [])
        self.assertEqual(plan.ro, [self.ref])
        self.assertEqual(pass_env, ["FOO"])

    def test_cli_ro_option_is_added_and_missing_profile_is_fine_when_not_requested(self):
        with mock.patch.dict(os.environ, {"SBX_PROFILE_DIR": str(self.profiles)}):
            plan, _ = sbx.build_plan(self._args(ro=[str(self.ref)]), self.home, [])
        self.assertEqual(plan.ro, [self.ref])

    def test_explicit_missing_profile_is_an_error(self):
        with mock.patch.dict(os.environ, {"SBX_PROFILE_DIR": str(self.profiles)}):
            with self.assertRaises(sbx.SbxError):
                sbx.build_plan(self._args(profile="nope"), self.home, [])

    def test_profile_extra_rw_and_link_exclude(self):
        (self.proj / "k").symlink_to(self.root / "dev_secret.key")
        (self.root / "dev_secret.key").write_text("x")
        (self.profiles / "proj.toml").write_text(f'[mounts]\nrw = ["{self.wt}"]\n[links]\nexclude = ["secret"]\n')
        with mock.patch.dict(os.environ, {"SBX_PROFILE_DIR": str(self.profiles)}):
            plan, _ = sbx.build_plan(self._args(), self.home, [])
        self.assertEqual(plan.rw[:2], [self.proj, self.wt])
        self.assertEqual(plan.links, [])
        self.assertEqual(plan.excluded_links, ["proj__feat/k"])


class GitConfigTest(unittest.TestCase):
    def test_render_gitconfig(self):
        self.assertEqual(sbx.render_gitconfig("Taro Yamada", "t@example.com"),
                         '[user]\n\tname = "Taro Yamada"\n\temail = "t@example.com"\n[push]\n\tdefault = current\n')
        self.assertEqual(sbx.render_gitconfig(None, None), "[push]\n\tdefault = current\n")

    def test_render_gitconfig_escapes_quotes_and_backslashes(self):
        self.assertIn('name = "a\\"b\\\\c"', sbx.render_gitconfig('a"b\\c', None))

    def test_sandbox_env_points_git_to_the_generated_config(self):
        env = sbx.sandbox_env({}, "/h", [])
        self.assertEqual(env["GIT_CONFIG_GLOBAL"], "/run/sbx/sock/gitconfig")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")

    def test_render_gitconfig_with_excludes_file(self):
        self.assertEqual(sbx.render_gitconfig(None, None, "/run/sbx/sock/gitignore"),
                         '[core]\n\texcludesfile = "/run/sbx/sock/gitignore"\n[push]\n\tdefault = current\n')
        self.assertTrue(sbx.render_gitconfig("a", "b", "/x").startswith("[user]\n"))


class HostGitConfigTest(unittest.TestCase):
    def test_include_directives_are_followed_and_tilde_is_expanded(self):
        with tempfile.TemporaryDirectory() as d:
            inc = Path(d) / "inc"
            inc.write_text("[core]\n\texcludesfile = ~/ign\n[user]\n\tname = N\n\temail = n@example.com\n", encoding="utf-8")
            main = Path(d) / "gitconfig"
            main.write_text(f"[include]\n\tpath = {inc}\n", encoding="utf-8")
            (Path(d) / "ign").write_text("secret-file\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(main), "HOME": d}):
                self.assertEqual(sbx.host_git_identity(), ("N", "n@example.com"))
                self.assertEqual(sbx.host_global_excludes(Path(d)), "secret-file\n")


class GlobalExcludesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_configured_file_is_read(self):
        f = self.home / "my_ignore"
        f.write_text(".envrc\n.kiro/\n", encoding="utf-8")
        self.assertEqual(sbx.read_global_excludes(str(f), self.home), ".envrc\n.kiro/\n")

    def test_default_location_is_xdg_config_git_ignore(self):
        (self.home / ".config" / "git").mkdir(parents=True)
        (self.home / ".config" / "git" / "ignore").write_text("a\n", encoding="utf-8")
        self.assertEqual(sbx.read_global_excludes(None, self.home), "a\n")
        xdg = self.home / "xdg"
        (xdg / "git").mkdir(parents=True)
        (xdg / "git" / "ignore").write_text("b\n", encoding="utf-8")
        self.assertEqual(sbx.read_global_excludes(None, self.home, str(xdg)), "b\n")

    def test_missing_file_is_empty(self):
        self.assertEqual(sbx.read_global_excludes(str(self.home / "none"), self.home), "")
        self.assertEqual(sbx.read_global_excludes(None, self.home), "")


if __name__ == "__main__":
    unittest.main()
