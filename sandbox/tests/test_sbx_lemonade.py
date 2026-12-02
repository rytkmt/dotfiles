import importlib.machinery
import importlib.util
import io
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(mod)
    return mod


sbx = load("sbx", REPO / "bin" / "sbx")
broker = load("lemonade_broker", REPO / "sandbox" / "lemonade_broker.py")
shim = load("lemonade_shim", REPO / "sandbox" / "shims" / "lemonade")


class FakeRunner:
    def __init__(self, ok=True, out=b"from windows"):
        self.calls, self.ok, self.out = [], ok, out

    def __call__(self, lemonade, op, data=b""):
        self.calls.append((lemonade, op, data))
        return (self.ok, self.out if op == "PASTE" else b"") if self.ok else (False, "失敗の理由")


class HandleRequestTest(unittest.TestCase):
    def test_copy_and_paste(self):
        r = FakeRunner()
        self.assertEqual(broker.handle_request(b"COPY\nhello\nworld", "/x/lemonade", r), b"OK\n")
        self.assertEqual(broker.handle_request(b"PASTE\n", "/x/lemonade", r), b"OK\nfrom windows")
        self.assertEqual(r.calls, [("/x/lemonade", "COPY", b"hello\nworld"), ("/x/lemonade", "PASTE", b"")])

    def test_other_operations_are_refused_without_running_lemonade(self):
        r = FakeRunner()
        for raw in (b"OPEN\nhttps://example.com", b"open\n", b"COPY", b"", b"PASTE\nextra", b"SERVER\n"):
            self.assertTrue(broker.handle_request(raw, "/x/lemonade", r).startswith(b"ERR "), raw)
        self.assertEqual(r.calls, [])

    def test_failure_is_reported(self):
        self.assertEqual(broker.handle_request(b"PASTE\n", "/x", FakeRunner(ok=False)), "ERR 失敗の理由\n".encode())


class RunLemonadeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = Path(self.tmp.name) / "lemonade"
        self.fake.write_text('#!/bin/sh\ncase "$1" in copy) cat > "$(dirname "$0")/clip";; paste) cat "$(dirname "$0")/clip";;'
                             ' *) echo bad >&2; exit 3;; esac\n')
        self.fake.chmod(0o755)

    def tearDown(self):
        self.tmp.cleanup()

    def test_copy_then_paste_with_a_real_process(self):
        self.assertEqual(broker.run_lemonade(str(self.fake), "COPY", b"abc"), (True, b""))
        self.assertEqual(broker.run_lemonade(str(self.fake), "PASTE"), (True, b"abc"))

    def test_missing_or_failing_lemonade(self):
        ok, msg = broker.run_lemonade("/nonexistent/lemonade", "PASTE")
        self.assertFalse(ok)
        (Path(self.tmp.name) / "clip").unlink(missing_ok=True)
        ok, msg = broker.run_lemonade(str(self.fake), "PASTE")
        self.assertFalse(ok)


class EndToEndTest(unittest.TestCase):
    """中の lemonade（置き換え）→ unix ソケット → 外側の中継 → ホストの lemonade（偽物）を、実際のプロセスでつなぐ。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.fake = d / "lemonade"
        self.fake.write_text('#!/bin/sh\ncase "$1" in copy) cat > "$(dirname "$0")/clip";; paste) cat "$(dirname "$0")/clip";; esac\n')
        self.fake.chmod(0o755)
        self.sock = str(d / "lemonade.sock")
        self.proc = subprocess.Popen([sys.executable, str(REPO / "sandbox" / "lemonade_broker.py"),
                                      "--listen", self.sock, "--lemonade", str(self.fake)])
        for _ in range(100):
            if os.path.exists(self.sock):
                break
            time.sleep(0.05)

    def tearDown(self):
        self.proc.terminate()
        self.proc.wait(timeout=5)
        self.tmp.cleanup()

    def test_copy_and_paste_through_the_socket(self):
        self.assertEqual(oct(os.stat(self.sock).st_mode & 0o777), "0o600")
        out = io.BytesIO()
        self.assertEqual(shim.main(["lemonade", "copy"], stdin=io.BytesIO("日本語\nline2".encode()), path=self.sock), 0)
        self.assertEqual(shim.main(["lemonade", "paste"], stdout=out, path=self.sock), 0)
        self.assertEqual(out.getvalue(), "日本語\nline2".encode())
        self.assertEqual(shim.main(["lemonade", "copy", "arg text"], path=self.sock), 0)
        out = io.BytesIO()
        shim.main(["lemonade", "paste"], stdout=out, path=self.sock)
        self.assertEqual(out.getvalue(), b"arg text")

    def test_open_is_refused_by_the_broker_too(self):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(self.sock)
            s.sendall(b"OPEN\nhttps://example.com")
            s.shutdown(socket.SHUT_WR)
            self.assertTrue(s.recv(100).startswith(b"ERR "))


class ShimArgsTest(unittest.TestCase):
    def test_other_subcommands_and_options_are_refused(self):
        import contextlib
        with contextlib.redirect_stderr(io.StringIO()):
            for argv in (["lemonade"], ["lemonade", "open", "https://x"], ["lemonade", "--host=x", "paste"],
                         ["lemonade", "paste", "x"], ["lemonade", "copy", "a", "b"], ["lemonade", "server"]):
                self.assertEqual(shim.main(argv, path="/nonexistent.sock"), 2, argv)

    def test_without_the_socket(self):
        import contextlib
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(shim.main(["lemonade", "paste"], path="/nonexistent.sock"), 1)
        self.assertIn("[lemonade]", err.getvalue())


class ConfigAndPlanTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(sbx.parse_config({"lemonade": {}}).lemonade, "~/.local/bin/lemonade")
        self.assertEqual(sbx.parse_config({"lemonade": {"path": "/opt/l"}}).lemonade, "/opt/l")
        self.assertIsNone(sbx.parse_config({}).lemonade)
        for table in ({"path": "l"}, {"path": 1}, {"host": "x"}):
            with self.assertRaises(sbx.SbxError, msg=table):
                sbx.parse_config({"lemonade": table})

    def test_plan(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            exe = home / ".local/bin/lemonade"
            exe.parent.mkdir(parents=True)
            exe.write_text("#!/bin/sh\n")
            exe.chmod(0o755)
            plan = sbx.MountPlan()
            sbx.plan_lemonade(plan, "~/.local/bin/lemonade", home)
            self.assertEqual(plan.lemonade, exe)
            plan = sbx.MountPlan()
            sbx.plan_lemonade(plan, "~/none", home)
            self.assertIsNone(plan.lemonade)
            self.assertTrue(any("lemonade" in w for w in plan.warnings))

    def test_the_shim_is_exposed(self):
        self.assertIn("lemonade", [p.name for p in sbx.shim_files()])


if __name__ == "__main__":
    unittest.main()
