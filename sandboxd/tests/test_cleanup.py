import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import cleanup, credentials  # noqa: E402


def dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


class AliveTest(unittest.TestCase):
    def test_self_is_alive_and_dead_pid_is_not(self):
        self.assertTrue(cleanup.alive(cleanup.owner_value()))
        self.assertFalse(cleanup.alive(f"{dead_pid()}:-"))

    def test_reused_pid_is_detected_by_start_time(self):
        if cleanup.process_start_time(os.getpid()) is None:
            self.skipTest("/proc がない")
        self.assertFalse(cleanup.alive(f"{os.getpid()}:1"))

    def test_garbage(self):
        self.assertFalse(cleanup.alive("x"))
        self.assertFalse(cleanup.alive(""))


class PlanTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.environ = {"XDG_RUNTIME_DIR": d.name}
        self.live = credentials.create_run_dir("live", self.environ)
        self.dead = credentials.create_run_dir("dead", self.environ)
        cleanup.write_owner(self.dead, pid=dead_pid())
        (self.dead / "secrets/TOKEN").write_text("s")
        self.starting = credentials.run_base(self.environ) / "starting"   # 印を書く前（作りかけ）
        self.starting.mkdir()
        me, gone = cleanup.owner_value(), f"{dead_pid()}:-"
        self.containers = {"sbxd-box-live": ("live", me), "sbxd-box-dead": ("dead", gone),
                           "sbxd-proxy-other": ("other", me),                 # 別の run ディレクトリの、動いているセッション
                           "sbxd-proxy-old": ("old", ""),                     # 持ち主のラベルがない、run ディレクトリもない
                           "sbxd-relay-live": ("live", "")}
        self.networks = {"sbxd-dead": ("dead", gone), "sbxd-live": ("live", me)}

    def fake_labeled(self, kind):
        return self.containers if kind == "container" else self.networks

    def test_plan_and_clean(self):
        calls = []
        with mock.patch.object(cleanup, "labeled", self.fake_labeled), \
                mock.patch.object(cleanup, "_docker", lambda *a: calls.append(a) or mock.Mock(stdout="")):
            stale_dirs, containers, networks, active = cleanup.plan(self.environ)
            self.assertEqual(stale_dirs, [self.dead])
            self.assertEqual(containers, ["sbxd-box-dead", "sbxd-proxy-old"])
            self.assertEqual(networks, ["sbxd-dead"])
            self.assertEqual(active, {"live", "starting"})
            removed = cleanup.clean(self.environ, dry_run=True)
            self.assertTrue(self.dead.exists())
            self.assertEqual(calls, [])
            removed = cleanup.clean(self.environ)
        self.assertEqual(removed, [str(self.dead), "sbxd-box-dead", "sbxd-proxy-old", "sbxd-dead"])
        self.assertFalse(self.dead.exists())
        self.assertTrue(self.live.exists())
        self.assertEqual(calls, [("rm", "--force", "sbxd-box-dead", "sbxd-proxy-old"), ("network", "rm", "sbxd-dead")])

    def test_owner_file_written_on_create(self):
        self.assertTrue(cleanup.owner_alive(self.live))
        self.assertFalse(cleanup.owner_alive(self.dead))

    def test_labeled_parses_docker_output(self):
        out = "sbxd-box-ab ab 12:34\nsbxd-proxy-cd cd\n\n"
        with mock.patch.object(cleanup, "_docker", lambda *a: mock.Mock(stdout=out)):
            self.assertEqual(cleanup.labeled("container"), {"sbxd-box-ab": ("ab", "12:34"), "sbxd-proxy-cd": ("cd", "")})


if __name__ == "__main__":
    unittest.main()
