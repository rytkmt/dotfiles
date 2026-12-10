import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import cli, session  # noqa: E402
from sandboxd.config import SbxdError, parse_config  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class TmuxCommandTest(unittest.TestCase):
    def test_agent_then_shell(self):
        c = session.tmux_command(["kiro-cli", "chat", "--agent", "sandbox-d", "hi"], window_name="kiro")
        self.assertEqual(c[:5], ["tmux", "-S", session.TMUX_SOCKET, "-f", session.TMUX_CONF])
        self.assertEqual(c[5:9], ["new-session", "-s", "sbxd", "-n"])
        self.assertEqual(c[9], "kiro")
        self.assertEqual(c[-5:], [";", "new-window", "-d", "-n", "shell"])
        self.assertIn("hi", c)

    def test_shell_only(self):
        self.assertEqual(session.tmux_command([])[-2:], ["-n", "shell"])

    def test_run_args(self):
        a = session.run_args()
        self.assertIn(f"{session.TMUX_CONF_SRC}:{session.TMUX_CONF}:ro", a)
        self.assertIn("SHELL=/bin/bash", a)
        self.assertIn("SHELL=/usr/bin/zsh", session.run_args("/usr/bin/zsh"))

    def test_tmux_conf_is_sbxd_own(self):
        text = session.TMUX_CONF_SRC.read_text()
        self.assertIn("/opt/sbxd/tmux.conf", text)
        self.assertNotIn("/run/sbx", text)


class ShowTest(unittest.TestCase):
    def test_show(self):
        code, text = session.show_workspaces({"SBXD_WORKSPACES": "/w/a:/w/b"})
        self.assertEqual(code, 0)
        self.assertIn("/w/a  ← 作業ディレクトリ", text)
        self.assertIn("  /w/b", text)
        self.assertEqual(session.show_workspaces({})[0], 1)

    def test_shim_show(self):
        shim = ROOT / "sandboxd/shims/sbxd"
        r = subprocess.run([str(shim), "show"], capture_output=True, text=True, env={"SBXD_WORKSPACES": "/w/a:/w/b", "PATH": os.environ["PATH"]})
        self.assertEqual(r.returncode, 0)
        self.assertIn("/w/a  ← 作業ディレクトリ", r.stdout)
        self.assertEqual(subprocess.run([str(shim), "show"], capture_output=True, env={"PATH": os.environ["PATH"]}).returncode, 1)
        self.assertEqual(subprocess.run([str(shim), "-w", "x"], capture_output=True, env={"PATH": os.environ["PATH"]}).returncode, 2)

    def test_host_show(self):
        r = subprocess.run([sys.executable, str(ROOT / "bin/sbxd"), "show"], capture_output=True, text=True,
                           env={**os.environ, "SBXD_WORKSPACES": "/w/a"})
        self.assertEqual(r.returncode, 0)
        self.assertIn("/w/a", r.stdout)


class ArgsTest(unittest.TestCase):
    def test_run_args_are_agent_args(self):
        a = cli.parse_args(["-w", "/w", "--", "最初の指示"])
        self.assertEqual((a.exec, a.agent_args), (False, ["最初の指示"]))

    def test_exec_requires_command(self):
        a = cli.parse_exec_args(["-w", "/w", "--mode", "log", "--", "ls", "-la"])
        self.assertEqual((a.exec, a.command, a.mode), (True, ["ls", "-la"], "log"))
        with self.assertRaises(SystemExit):
            cli.parse_exec_args(["-w", "/w"])

    def test_dry_run_opens_tmux_with_agent(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "allowlist.txt").write_text("example.com\n")
            env = {**os.environ, "SBXD_CONFIG": str(Path(d) / "none.toml"), "SBXD_CONFIG_DIR": d}
            r = subprocess.run([sys.executable, str(ROOT / "bin/sbxd"), "-w", d, "--dry-run", "--", "hi"],
                               capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        last = r.stdout.strip().splitlines()[-1]
        self.assertIn(f"tmux -S {session.TMUX_SOCKET}", last)
        self.assertIn("kiro-cli chat --agent sandbox-d hi", last)
        self.assertIn(f"SBXD_WORKSPACES={os.path.realpath(d)}", last)

    def test_no_terminal_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "allowlist.txt").write_text("example.com\n")
            env = {**os.environ, "SBXD_CONFIG": str(Path(d) / "none.toml"), "SBXD_CONFIG_DIR": d}
            r = subprocess.run([sys.executable, str(ROOT / "bin/sbxd"), "-w", d], capture_output=True, text=True,
                               env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2)
        self.assertIn("sbxd exec", r.stderr)


class ExitSignalsTest(unittest.TestCase):
    def test_repeated_signals_do_not_interrupt_cleanup(self):
        code = (
            "import os, signal, sys, time\n"
            f"sys.path.insert(0, {str(ROOT)!r})\n"
            "from sandboxd import cli\n"
            "cli.install_exit_signals()\n"
            "try:\n"
            "    os.kill(os.getpid(), signal.SIGHUP)\n"
            "    time.sleep(5)\n"
            "finally:\n"
            "    for s in (signal.SIGHUP, signal.SIGHUP, signal.SIGTERM):\n"
            "        os.kill(os.getpid(), s)\n"
            "    time.sleep(0.2)\n"
            "    print('cleanup-done', flush=True)\n")
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
        self.assertEqual(r.returncode, 129, r.stderr)
        self.assertIn("cleanup-done", r.stdout)


class StateTest(unittest.TestCase):
    def test_parse(self):
        c = parse_config({"mounts": {"state": ["~/.zsh_history", "~/.local/state/nvim/"]}, "shell": {"path": "/usr/bin/zsh"}})
        self.assertEqual((c.state, c.shell), (["~/.zsh_history", "~/.local/state/nvim/"], "/usr/bin/zsh"))
        for bad in ({"mounts": {"state": ["/etc/x"]}}, {"mounts": {"state": ["~/"]}}, {"mounts": {"state": ["~/../x"]}},
                    {"shell": {"path": "zsh"}}, {"shell": {"x": 1}}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)

    def test_mounts_and_prepare(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "state"
            pairs = cli.state_mounts(["~/.zsh_history", "~/.local/state/nvim/"], Path("/home/u"), root)
            self.assertEqual(pairs, [(root / ".zsh_history", Path("/home/u/.zsh_history"), False),
                                     (root / ".local/state/nvim", Path("/home/u/.local/state/nvim"), True)])
            cli.prepare_state(pairs)
            self.assertTrue((root / ".zsh_history").is_file())
            self.assertTrue((root / ".local/state/nvim").is_dir())


if __name__ == "__main__":
    unittest.main()
