import importlib.machinery
import importlib.util
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
os.environ["SBX_CONFIG"] = "/nonexistent/sbx-config.toml"   # ホストの全体の設定ファイルに、テストが影響されないように
_loader = importlib.machinery.SourceFileLoader("sbx", str(REPO / "bin" / "sbx"))
_spec = importlib.util.spec_from_loader("sbx", _loader)
sbx = importlib.util.module_from_spec(_spec)
_loader.exec_module(sbx)


def has_seq(args, seq):
    return seq_index(args, seq) is not None


def seq_index(args, seq):
    n = len(seq)
    for i in range(len(args) - n + 1):
        if args[i:i + n] == seq:
            return i
    return None


class ValidateWorktreesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home" / "u"
        self.home.mkdir(parents=True)
        self.wt = self.root / "home" / "u" / "workspace" / "app"
        self.wt.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_accepts_directory_and_removes_duplicates(self):
        result = sbx.validate_worktrees([str(self.wt), str(self.wt)], self.home)
        self.assertEqual(result, [self.wt])

    def test_resolves_symlinks(self):
        link = self.root / "link"
        link.symlink_to(self.wt)
        self.assertEqual(sbx.validate_worktrees([str(link)], self.home), [self.wt])

    def test_rejects_empty_missing_and_file(self):
        with self.assertRaises(sbx.SbxError):
            sbx.validate_worktrees([], self.home)
        with self.assertRaises(sbx.SbxError):
            sbx.validate_worktrees([str(self.root / "nope")], self.home)
        f = self.root / "file"
        f.write_text("x")
        with self.assertRaises(sbx.SbxError):
            sbx.validate_worktrees([str(f)], self.home)

    def test_rejects_root_home_and_parent_of_home(self):
        for bad in ("/", str(self.home), str(self.home.parent)):
            with self.assertRaises(sbx.SbxError, msg=bad):
                sbx.validate_worktrees([bad], self.home)


class SandboxEnvTest(unittest.TestCase):
    def test_secrets_in_host_environment_are_not_passed(self):
        environ = {"AWS_SECRET_ACCESS_KEY": "x", "GITLAB_TOKEN": "y", "LANG": "ja_JP.UTF-8", "TERM": "xterm"}
        env = sbx.sandbox_env(environ, "/h", [])
        self.assertEqual((env["LANG"], env["TERM"]), ("ja_JP.UTF-8", "xterm"))
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
        self.assertNotIn("GITLAB_TOKEN", env)

    def test_pass_env_adds_named_variables_only(self):
        environ = {"FOO": "1", "BAR": "2"}
        env = sbx.sandbox_env(environ, "/h", [], pass_env=["FOO"])
        self.assertEqual(env.get("FOO"), "1")
        self.assertNotIn("BAR", env)

    def test_path_uses_only_existing_tool_dirs_in_order(self):
        env = sbx.sandbox_env({}, "/h", ["/h/.rbenv", "/h/.pixi", "/h/.local/bin"])
        self.assertEqual(env["PATH"], "/h/.rbenv/shims:/h/.rbenv/bin:/h/.pixi/bin:/h/.local/bin:/usr/local/bin:/usr/bin:/bin")
        env = sbx.sandbox_env({}, "/h", [])
        self.assertEqual(env["PATH"], "/usr/local/bin:/usr/bin:/bin")

    def test_proxy_variables_point_to_local_relay_and_loopback_is_excluded(self):
        env = sbx.sandbox_env({}, "/h", [])
        for k in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
            self.assertEqual(env[k], "http://127.0.0.1:18080")
        self.assertIn("127.0.0.1", env["NO_PROXY"])
        self.assertEqual(env["HOME"], "/h")


class BwrapArgsTest(unittest.TestCase):
    def setUp(self):
        self.args = sbx.bwrap_args([Path("/w/a"), Path("/w/b")], "/run/user/1/sbx/x", ["echo", "hi"],
                                   "/h", ["/h/.pixi"], {"A": "1"}, relay_py="/r/relay.py")

    def test_isolation_flags(self):
        for flag in ("--unshare-net", "--unshare-pid", "--die-with-parent", "--clearenv"):
            self.assertIn(flag, self.args)

    def test_new_session_follows_the_kernel_tiocsti_setting(self):
        base = ([Path("/w/a")], "/r", ["true"], "/h", [], {})
        self.assertIn("--new-session", sbx.bwrap_args(*base, new_session=True))
        self.assertNotIn("--new-session", sbx.bwrap_args(*base, new_session=False))
        with tempfile.TemporaryDirectory() as d:
            knob = Path(d) / "legacy_tiocsti"
            knob.write_text("0\n")
            self.assertFalse(sbx.needs_new_session(knob))       # TIOCSTI が無効なら、切り離さない（SIGWINCH を届ける）
            knob.write_text("1\n")
            self.assertTrue(sbx.needs_new_session(knob))
            self.assertTrue(sbx.needs_new_session(Path(d) / "missing"))   # 読めなければ、安全側
        self.assertEqual(self.args[:4], ["bwrap", "--ro-bind", "/", "/"])

    def test_home_and_system_dirs_are_hidden_by_tmpfs(self):
        for path in ("/h", "/tmp", "/run", "/mnt"):
            self.assertTrue(has_seq(self.args, ["--tmpfs", path]), path)

    def test_mount_order_tmpfs_before_binds_and_clearenv_before_setenv(self):
        home_tmpfs = seq_index(self.args, ["--tmpfs", "/h"])
        tool_bind = seq_index(self.args, ["--ro-bind", "/h/.pixi", "/h/.pixi"])
        self.assertLess(home_tmpfs, tool_bind)
        self.assertLess(self.args.index("--clearenv"), self.args.index("--setenv"))
        run_tmpfs = seq_index(self.args, ["--tmpfs", "/run"])
        sock_bind = seq_index(self.args, ["--ro-bind", "/run/user/1/sbx/x", "/run/sbx/sock"])
        self.assertLess(run_tmpfs, sock_bind)

    def test_worktrees_are_writable_and_first_is_cwd(self):
        self.assertTrue(has_seq(self.args, ["--bind", "/w/a", "/w/a"]))
        self.assertTrue(has_seq(self.args, ["--bind", "/w/b", "/w/b"]))
        self.assertTrue(has_seq(self.args, ["--chdir", "/w/a"]))

    def test_home_is_not_bound_writable_and_tools_are_read_only(self):
        self.assertFalse(has_seq(self.args, ["--bind", "/h", "/h"]))
        self.assertTrue(has_seq(self.args, ["--ro-bind", "/h/.pixi", "/h/.pixi"]))

    def test_run_dir_and_relay_are_mounted_read_only_at_fixed_paths(self):
        self.assertTrue(has_seq(self.args, ["--ro-bind", "/run/user/1/sbx/x", "/run/sbx/sock"]))
        self.assertTrue(has_seq(self.args, ["--ro-bind", "/r/relay.py", "/run/sbx/relay.py"]))

    def test_command_comes_last_after_relay_spec(self):
        self.assertEqual(self.args[-2:], ["echo", "hi"])
        self.assertEqual(self.args[-3], "18080=/run/sbx/sock/proxy.sock")


class MiscTest(unittest.TestCase):
    def test_exit_code_maps_signals_to_shell_convention(self):
        self.assertEqual(sbx.exit_code(0), 0)
        self.assertEqual(sbx.exit_code(7), 7)
        self.assertEqual(sbx.exit_code(-15), 143)
        self.assertEqual(sbx.exit_code(-2), 130)

    def test_split_command(self):
        self.assertEqual(sbx.split_command(["a", "--", "b", "c"]), (["a"], ["b", "c"]))
        self.assertEqual(sbx.split_command(["a", "b"]), (["a", "b"], []))
        self.assertEqual(sbx.split_command(["a", "--"]), (["a"], []))
        with self.assertRaises(sbx.SbxError):
            sbx.split_command(["a", "b"], required=True)
        with self.assertRaises(sbx.SbxError):
            sbx.split_command(["a", "--"], required=True)

    def test_parse_args(self):
        args = sbx.parse_args(["-w", "--mode", "log", "--pass-env", "A", "--pass-env", "B", "/w/a", "/w/b", "--", "echo", "x"])
        self.assertEqual(args.mode, "log")
        self.assertEqual(args.pass_env, ["A", "B"])
        self.assertEqual(args.worktrees, ["/w/a", "/w/b"])
        self.assertEqual(args.command, ["echo", "x"])
        self.assertEqual(sbx.parse_args(["-w", "/w/a", "--", "ls"]).mode, "enforce")


class StaleRunDirTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def _dir(self, name, pid=None, age=0):
        path = Path(self.base) / name
        path.mkdir()
        if pid is not None:
            (path / "pid").write_text(str(pid))
        (path / "secret").write_text("x")
        old = path.stat().st_mtime - age
        os.utime(path, (old, old))
        return path

    def _dead_pid(self):
        import subprocess
        p = subprocess.Popen(["true"])
        p.wait()
        return p.pid

    def test_dir_of_a_dead_process_is_removed_and_a_live_one_is_kept(self):
        dead = self._dir("sbx-dead", pid=self._dead_pid())
        alive = self._dir("sbx-alive", pid=os.getpid())
        removed = sbx.cleanup_stale_run_dirs(self.base)
        self.assertEqual(removed, [str(dead)])
        self.assertFalse(dead.exists())
        self.assertTrue(alive.exists())

    def test_dir_without_pid_is_kept_only_while_it_is_fresh(self):
        fresh = self._dir("sbx-fresh")
        old = self._dir("sbx-old", age=sbx.STALE_GRACE_SECONDS + 5)
        sbx.cleanup_stale_run_dirs(self.base)
        self.assertTrue(fresh.exists())
        self.assertFalse(old.exists())

    def test_other_names_and_files_are_never_touched(self):
        other = self._dir("keep-me", pid=self._dead_pid())
        (Path(self.base) / "sbx-file").write_text("x")
        sbx.cleanup_stale_run_dirs(self.base)
        self.assertTrue(other.exists())
        self.assertTrue((Path(self.base) / "sbx-file").exists())

    def test_missing_base_is_fine(self):
        self.assertEqual(sbx.cleanup_stale_run_dirs(None), [])
        self.assertEqual(sbx.cleanup_stale_run_dirs(os.path.join(self.base, "nope")), [])

    def test_make_run_dir_records_the_pid(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.base}):
            path = sbx.make_run_dir()
        self.assertEqual((path / "pid").read_text(), str(os.getpid()))
        self.assertEqual(path.parent, Path(self.base) / "sbx")


class OuterProcessesTest(unittest.TestCase):
    def test_proxy_is_started_and_stopped(self):
        with tempfile.TemporaryDirectory() as d:
            sock_path = os.path.join(d, "proxy.sock")
            allow = os.path.join(d, "allow.txt")
            log = os.path.join(d, "state", "proxy.log")
            with sbx.outer_processes(d, "enforce", allow, "443", log):
                s = socket.socket(socket.AF_UNIX)
                s.connect(sock_path)
                s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
                self.assertTrue(s.recv(100).startswith(b"HTTP/1.1 403"))
                s.close()
            s = socket.socket(socket.AF_UNIX)
            with self.assertRaises(OSError):
                s.connect(sock_path)
            s.close()
            with open(log, encoding="utf-8") as f:
                self.assertIn('"decision": "deny"', f.read())


if __name__ == "__main__":
    unittest.main()
