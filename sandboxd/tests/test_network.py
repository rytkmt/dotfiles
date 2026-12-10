import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import network  # noqa: E402
from sandboxd.config import SbxdError  # noqa: E402


def pairs(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


class NetworkArgsTest(unittest.TestCase):
    def setUp(self):
        self.net = network.Net("ab12", *network.names("ab12"))

    def test_names(self):
        self.assertEqual((self.net.network, self.net.proxy), ("sbxd-ab12", "sbxd-proxy-ab12"))

    def test_network_is_internal_and_labeled(self):
        a = network.network_create_args(self.net)
        self.assertIn("--internal", a)
        self.assertEqual(pairs(a, "--label")[0], "sbxd.session=ab12")
        self.assertTrue(pairs(a, "--label")[1].startswith(f"sbxd.owner={os.getpid()}:"))

    def test_proxy_container(self):
        a = network.proxy_run_args(self.net, "sbxd:x", "enforce", "/h/allowlist.txt", 1000, 1001)
        self.assertEqual(pairs(a, "--network"), ["sbxd-ab12"])             # 最初は内部だけ。外向きは、あとで connect
        self.assertEqual(pairs(a, "--cap-drop"), ["ALL"])
        self.assertEqual(pairs(a, "--user"), ["1000:1001"])
        self.assertIn("--read-only", a)
        self.assertIn("/h/allowlist.txt:/etc/sbxd/allowlist.txt:ro", pairs(a, "-v"))
        self.assertEqual(pairs(a, "--mode"), ["enforce"])
        self.assertNotIn("-p", a)                                           # ホストのポートは公開しない
        self.assertNotIn("--publish", a)

    def test_proxy_connects_to_bridge(self):
        self.assertEqual(network.proxy_connect_args(self.net), ["network", "connect", "bridge", "sbxd-proxy-ab12"])

    def test_bad_mode(self):
        with self.assertRaises(SbxdError):
            network.proxy_run_args(self.net, "sbxd:x", "off", "/a", 1, 1)

    def test_sandbox_args(self):
        a = network.sandbox_args(self.net)
        self.assertEqual(pairs(a, "--network"), ["sbxd-ab12"])
        self.assertEqual(pairs(a, "--name"), ["sbxd-box-ab12"])
        self.assertEqual(pairs(a, "--label")[0], "sbxd.session=ab12")
        self.assertTrue(pairs(a, "--label")[1].startswith(f"sbxd.owner={os.getpid()}:"))
        env = pairs(a, "--env")
        self.assertIn("HTTPS_PROXY=http://sbxd-proxy-ab12:3128", env)
        self.assertIn("https_proxy=http://sbxd-proxy-ab12:3128", env)

    def test_sessions_are_unique(self):
        self.assertEqual(len({network.new_session() for _ in range(50)}), 50)


class StopTest(unittest.TestCase):
    def setUp(self):
        self.net = network.Net("ab12", *network.names("ab12"))

    def test_stop_removes_containers_then_network(self):
        from unittest import mock
        calls = []
        with mock.patch.object(network.subprocess, "run", lambda cmd, **_: calls.append(cmd) or mock.Mock(returncode=0)):
            network.stop(self.net)
        self.assertEqual(calls, [["docker", "rm", "--force", "sbxd-box-ab12", "sbxd-proxy-ab12", "sbxd-relay-ab12"],
                                 ["docker", "network", "rm", "sbxd-ab12"]])

    def test_detached_stop_runs_in_a_new_session_without_waiting(self):
        from unittest import mock
        with mock.patch.object(network.subprocess, "Popen") as popen:
            network.stop(self.net, detach=True)
        argv, kw = popen.call_args
        self.assertEqual(argv[0][:2], ["sh", "-c"])
        self.assertIn("docker rm --force sbxd-box-ab12 sbxd-proxy-ab12 sbxd-relay-ab12 ; docker network rm sbxd-ab12", argv[0][2])
        self.assertTrue(kw["start_new_session"])


class AllowlistTest(unittest.TestCase):
    def test_existing_is_used(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "allowlist.txt").write_text("a.com\n")
            self.assertEqual(network.ensure_allowlist(d, "/nonexistent"), Path(d) / "allowlist.txt")

    def test_copied_once_from_legacy(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as old:
            legacy = Path(old) / "allowlist.txt"
            legacy.write_text("a.com\n")
            target = Path(d) / "sbxd"
            path = network.ensure_allowlist(target, legacy)
            self.assertEqual(path.read_text(), "a.com\n")
            legacy.write_text("b.com\n")                                    # その後は同期しない
            self.assertEqual(network.ensure_allowlist(target, legacy).read_text(), "a.com\n")

    def test_missing_both(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(SbxdError):
                network.ensure_allowlist(d, "/nonexistent")


if __name__ == "__main__":
    unittest.main()
