import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd.config import Config  # noqa: E402
from sandboxd.dockerargs import build_run_args  # noqa: E402
from sandboxd.gitprotect import git_mount_args, git_protection  # noqa: E402


def git(cwd, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)


class GitProtectionTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(os.path.realpath(d.name))
        self.main = self.root / "main"
        self.main.mkdir()
        git(self.main, "init", "-q", "-b", "main")
        git(self.main, "commit", "-q", "--allow-empty", "-m", "init")
        self.wt = self.root / "wt"
        git(self.main, "worktree", "add", "-q", "-b", "feat", str(self.wt))

    def test_main_worktree(self):
        rw, ro, empty, nulls = git_protection(self.main)
        self.assertEqual(rw, [])                         # .git は worktree の中にあるので、rw は不要
        self.assertIn(self.main / ".git/config", ro)
        self.assertIn(self.main / ".git/hooks", ro)

    def test_linked_worktree(self):
        rw, ro, empty, nulls = git_protection(self.wt)
        self.assertEqual(rw, [self.main / ".git"])        # .git 本体は書き込み可
        self.assertIn(self.wt / ".git", ro)                # ポインタは読み取り専用
        self.assertIn(self.main / ".git/config", ro)
        self.assertIn(self.main / ".git/hooks", ro)

    def test_missing_hooks_become_empty_tmpfs(self):
        os.system(f"rm -rf '{self.main}/.git/hooks'")
        rw, ro, empty, nulls = git_protection(self.wt)
        self.assertEqual(empty, [self.main / ".git/hooks"])
        args = git_mount_args([self.wt])
        self.assertIn(f"type=tmpfs,destination={self.main}/.git/hooks,readonly", args)

    def test_worktree_config_enabled_blocks_missing_config_worktree(self):
        git(self.main, "config", "extensions.worktreeConfig", "true")
        rw, ro, empty, nulls = git_protection(self.wt)
        self.assertIn(self.main / ".git/config.worktree", nulls)
        self.assertIn(f"/dev/null:{self.main}/.git/config.worktree:ro", git_mount_args([self.wt]))

    def test_not_a_repo(self):
        plain = self.root / "plain"
        plain.mkdir()
        self.assertEqual(git_protection(plain), ([], [], [], []))

    def test_submodule_hooks_and_config(self):
        mod = self.main / ".git/modules/sub"
        (mod / "hooks").mkdir(parents=True)
        (mod / "config").write_text("")
        rw, ro, empty, nulls = git_protection(self.wt)
        self.assertIn(mod / "hooks", ro)
        self.assertIn(mod / "config", ro)

    def test_args_order_rw_before_ro(self):
        a = git_mount_args([self.wt])
        v = [a[i + 1] for i, x in enumerate(a) if x == "-v"]
        rw_i = v.index(f"{self.main}/.git:{self.main}/.git:rw")
        ro_i = v.index(f"{self.main}/.git/config:{self.main}/.git/config:ro")
        self.assertLess(rw_i, ro_i)

    def test_build_run_args_includes_protection(self):
        a = build_run_args([str(self.wt)], Config(), Path("/home/u"), {}, 1, 1)
        v = [a[i + 1] for i, x in enumerate(a) if x == "-v"]
        self.assertIn(f"{self.wt}:{self.wt}:rw", v)
        self.assertIn(f"{self.main}/.git:{self.main}/.git:rw", v)
        self.assertIn(f"{self.wt}/.git:{self.wt}/.git:ro", v)


if __name__ == "__main__":
    unittest.main()
