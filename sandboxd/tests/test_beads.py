import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import beads  # noqa: E402
from sandboxd.config import SbxdError, parse_config  # noqa: E402

SHIM = Path(__file__).resolve().parents[1] / "shims" / "bd"


def completed(stdout="", stderr="", code=0):
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=code)


class ConfigTest(unittest.TestCase):
    def test_default_is_disabled(self):
        self.assertFalse(parse_config({}).beads)

    def test_enabled(self):
        self.assertTrue(parse_config({"beads": {"enabled": True}}).beads)

    def test_invalid(self):
        for bad in ({"enabled": "yes"}, {"zzz": 1}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config({"beads": bad})


class ResolveDatabaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.realpath(self.tmp.name)

    def resolve(self, run, which=lambda name: f"/usr/bin/{name}", environ=None):
        with mock.patch("sandboxd.beads.shutil.which", side_effect=which):
            return beads.resolve_database("/wt", environ or {}, warn=self.warnings.append, run=run)

    def test_runs_bd_where_through_direnv_without_inherited_beads_dir(self):
        self.warnings = []
        run = mock.Mock(return_value=completed(f'{{"path": "{self.db}"}}'))
        got = self.resolve(run, environ={"BEADS_DIR": "/other", "PATH": "/usr/bin"})
        self.assertEqual(got, self.db)
        args, kwargs = run.call_args
        self.assertEqual(args[0], ["direnv", "exec", "/wt", "bd", "where", "--json"])
        self.assertEqual(kwargs["cwd"], "/wt")
        self.assertNotIn("BEADS_DIR", kwargs["env"])
        self.assertEqual(kwargs["env"]["PATH"], "/usr/bin")

    def test_without_direnv_runs_bd_directly(self):
        self.warnings = []
        run = mock.Mock(return_value=completed(f'{{"path": "{self.db}"}}'))
        self.resolve(run, which=lambda name: None if name == "direnv" else f"/usr/bin/{name}")
        self.assertEqual(run.call_args[0][0], ["bd", "where", "--json"])

    def test_no_bd_returns_none(self):
        self.warnings = []
        run = mock.Mock()
        self.assertIsNone(self.resolve(run, which=lambda name: None))
        run.assert_not_called()

    def test_project_without_beads_is_silent(self):
        self.warnings = []
        run = mock.Mock(return_value=completed(stderr="Error: no beads project found", code=1))
        self.assertIsNone(self.resolve(run))
        self.assertEqual(self.warnings, [])

    def test_blocked_envrc_warns(self):
        self.warnings = []
        run = mock.Mock(return_value=completed(stderr="direnv: error /wt/.envrc is blocked. Run `direnv allow`", code=1))
        self.assertIsNone(self.resolve(run))
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("direnv allow", self.warnings[0])

    def test_bad_output_and_missing_dir(self):
        for out in ("not json", '{"x": 1}', '{"path": "relative"}', '{"path": "/no/such/dir/for/beads"}'):
            self.warnings = []
            with self.subTest(out=out):
                self.assertIsNone(self.resolve(mock.Mock(return_value=completed(out))))

    def test_timeout_warns(self):
        self.warnings = []
        run = mock.Mock(side_effect=subprocess.TimeoutExpired("bd", 30))
        self.assertIsNone(self.resolve(run))
        self.assertEqual(len(self.warnings), 1)


class RunArgsTest(unittest.TestCase):
    def test_mounts_rw_at_same_path(self):
        self.assertEqual(beads.run_args(["/home/u/.beads-by/.beads"], ["/home/u/git/app"]),
                         ["-v", "/home/u/.beads-by/.beads:/home/u/.beads-by/.beads:rw"])

    def test_skips_db_inside_a_worktree(self):
        self.assertEqual(beads.run_args(["/home/u/git/app/.beads"], ["/home/u/git/app"]), [])

    def test_gate_lock_next_to_the_db_is_mounted(self):
        with tempfile.TemporaryDirectory() as t:
            t = os.path.realpath(t)
            os.mkdir(f"{t}/.beads")
            Path(f"{t}/.beads.gate.lock").touch()
            self.assertEqual(beads.run_args([f"{t}/.beads"], ["/home/u/git/app"]),
                             ["-v", f"{t}/.beads:{t}/.beads:rw", "-v", f"{t}/.beads.gate.lock:{t}/.beads.gate.lock:rw"])

    def test_role_is_passed_as_git_config_env(self):
        run = mock.Mock(return_value=completed("maintainer\n"))
        self.assertEqual(beads.role_args(run), ["--env", "GIT_CONFIG_COUNT=1", "--env", "GIT_CONFIG_KEY_0=beads.role",
                                                "--env", "GIT_CONFIG_VALUE_0=maintainer"])

    def test_role_unset_or_unknown_is_not_passed(self):
        self.assertEqual(beads.role_args(mock.Mock(return_value=completed("", code=1))), [])
        self.assertEqual(beads.role_args(mock.Mock(return_value=completed("admin\n"))), [])

    def test_databases_are_deduplicated(self):
        with mock.patch("sandboxd.beads.resolve_database", side_effect=["/a/.beads", "/a/.beads", None, "/b/.beads"]):
            self.assertEqual(beads.databases(["w1", "w2", "w3", "w4"], {}), ["/a/.beads", "/b/.beads"])


class ShimTest(unittest.TestCase):
    """shims/bd を、偽の bd と direnv で動かす。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.real = self.root / "real_bd"
        self.real.write_text('#!/bin/sh\nprintf "cwd=%s beads_dir=%s args=%s\\n" "$PWD" "${BEADS_DIR:-}" "$*"\n')
        self.real.chmod(0o755)
        self.work = self.root / "work"
        self.work.mkdir()

    def add_direnv(self):
        direnv = self.bin / "direnv"          # direnv exec DIR CMD... : DIR の .envrc を読んだことにして、BEADS_DIR を設定する
        direnv.write_text('#!/bin/sh\nshift 2\nexport BEADS_DIR=/from/direnv\nexec "$@"\n')
        direnv.chmod(0o755)

    def run_shim(self, *args, env=None):
        environ = {"PATH": str(self.bin), "SBXD_BD": str(self.real), **(env or {})}
        return subprocess.run(["/bin/sh", str(SHIM), *args], cwd=self.work, env=environ, capture_output=True, text=True)

    def test_directory_option_becomes_cd_and_direnv_decides_beads_dir(self):
        self.add_direnv()
        target = self.root / "other"
        target.mkdir()
        r = self.run_shim("-C", str(target), "list", "--limit", "2", env={"BEADS_DIR": "/inherited"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), f"cwd={target} beads_dir=/from/direnv args=list --limit 2")

    def test_long_directory_option_with_equals(self):
        self.add_direnv()
        r = self.run_shim(f"--directory={self.root}", "ready")
        self.assertIn(f"cwd={self.root} ", r.stdout)
        self.assertIn("args=ready", r.stdout)

    def test_inherited_beads_dir_is_dropped_without_direnv(self):
        r = self.run_shim("where", env={"BEADS_DIR": "/inherited"})
        self.assertEqual(r.stdout.strip(), f"cwd={self.work} beads_dir= args=where")

    def test_missing_directory_argument_and_missing_real_bd(self):
        self.assertEqual(self.run_shim("-C").returncode, 2)
        missing = subprocess.run(["/bin/sh", str(SHIM), "list"], cwd=self.work, capture_output=True, text=True,
                                 env={"PATH": str(self.bin), "SBXD_BD": str(self.root / "nope")})
        self.assertEqual(missing.returncode, 127)

    def test_unknown_directory_fails(self):
        self.assertEqual(self.run_shim("-C", str(self.root / "nope"), "list").returncode, 2)


if __name__ == "__main__":
    unittest.main()
