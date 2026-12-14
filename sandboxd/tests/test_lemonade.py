import importlib.machinery
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sandboxd import lemonade  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("sbxd_lemonade_shim", str(ROOT / "sandboxd/shims/lemonade"))
shim = importlib.util.module_from_spec(importlib.util.spec_from_loader("sbxd_lemonade_shim", _loader))
_loader.exec_module(shim)


class FakeClipboard:
    def __init__(self):
        self.text = b"from-host"
        self.calls = []

    def __call__(self, path, op, data=b""):
        self.calls.append((path, op))
        if op == "COPY":
            self.text = data
            return True, b""
        return True, self.text


class HandleRequestTest(unittest.TestCase):
    def setUp(self):
        self.clip = FakeClipboard()

    def req(self, raw, token="tok"):
        return lemonade.handle_request(raw, "/x/lemonade", token, self.clip)

    def test_copy_and_paste(self):
        self.assertEqual(self.req(b"tok\nCOPY\nhello"), b"OK\n")
        self.assertEqual(self.req(b"tok\nPASTE\n"), b"OK\nhello")

    def test_wrong_or_missing_token(self):
        for raw in (b"bad\nCOPY\nx", b"COPY\nx", b""):
            with self.subTest(raw=raw):
                self.assertTrue(self.req(raw).startswith(b"ERR "))
        self.assertEqual(self.clip.calls, [])

    def test_other_operations_refused(self):
        for raw in (b"tok\nOPEN\nhttps://x", b"tok\nPASTE\nbody", b"tok\nCOPY"):
            with self.subTest(raw=raw):
                self.assertTrue(self.req(raw).startswith(b"ERR "))
        self.assertEqual(self.clip.calls, [])

    def test_runner_failure(self):
        r = lemonade.handle_request(b"tok\nPASTE\n", "/x", "tok", lambda *a: (False, "だめ"))
        self.assertEqual(r, "ERR だめ\n".encode())

    def test_run_lemonade_missing_binary(self):
        ok, msg = lemonade.run_lemonade("/nonexistent/lemonade", "PASTE")
        self.assertFalse(ok)


class BrokerAndShimTest(unittest.TestCase):
    def setUp(self):
        self.clip = FakeClipboard()
        self.broker = lemonade.Broker("127.0.0.1", "/x/lemonade", runner=self.clip).start()
        self.addCleanup(self.broker.stop)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.addr = Path(d.name) / "lemonade"
        self.addr.write_text(self.broker.address + "\n")

    def run_shim(self, argv, stdin=b"", token=None):
        out = io.BytesIO()
        code = shim.main(["lemonade", *argv], stdin=io.BytesIO(stdin), stdout=out, address_file=str(self.addr),
                         token=self.broker.token if token is None else token)
        return code, out.getvalue()

    def test_roundtrip(self):
        self.assertEqual(self.run_shim(["copy", "テキスト"]), (0, b""))
        self.assertEqual(self.clip.text, "テキスト".encode())
        self.assertEqual(self.run_shim(["copy"], stdin=b"stdin-body"), (0, b""))
        self.assertEqual(self.run_shim(["paste"]), (0, b"stdin-body"))

    def test_bad_token_and_unsupported(self):
        self.assertEqual(self.run_shim(["paste"], token="wrong")[0], 1)
        self.assertEqual(self.run_shim(["open", "https://x"])[0], 2)
        self.assertEqual(self.run_shim(["copy", "-x", "y"])[0], 2)

    def test_tokens_are_random(self):
        other = lemonade.Broker("127.0.0.1", "/x")
        other.server.server_close()
        self.assertNotEqual(other.token, self.broker.token)
        self.assertEqual(len(self.broker.token), 32)

    def test_no_address_file(self):
        out = io.BytesIO()
        self.assertEqual(shim.main(["lemonade", "paste"], stdout=out, address_file="/nonexistent", token="t"), 1)


class HostClipboardFallbackTest(unittest.TestCase):
    """ホストに lemonade がない（macOS など）ときは、bin/clipcopy と bin/clippaste が、ホストのクリップボードのコマンドを選ぶ。"""

    def make_bin(self, files):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for name, body in files.items():
            p = Path(d.name) / name
            p.write_text("#!/bin/sh\n" + body)
            p.chmod(0o755)
        return d.name

    def test_host_argv_uses_lemonade_when_given(self):
        self.assertEqual(lemonade.host_argv("/x/lemonade", "COPY"), ["/x/lemonade", "copy"])
        self.assertEqual(lemonade.host_argv("/x/lemonade", "PASTE"), ["/x/lemonade", "paste"])

    def test_host_argv_falls_back_to_wrappers(self):
        copy = lemonade.host_argv(None, "COPY")
        paste = lemonade.host_argv(None, "PASTE")
        self.assertEqual([Path(copy[0]).name, Path(paste[0]).name], ["clipcopy", "clippaste"])
        for argv in (copy, paste):
            self.assertEqual(len(argv), 1)
            self.assertTrue(os.access(argv[0], os.X_OK), argv[0])

    def test_roundtrip_with_native_commands(self):
        store = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(store, ignore_errors=True))
        fake = self.make_bin({"pbcopy": f'cat > "{store}/clip"\n', "pbpaste": f'cat "{store}/clip"\n'})
        with mock.patch.dict(os.environ, {"PATH": f"{fake}:/usr/bin:/bin"}):      # PATH に lemonade はない
            self.assertEqual(lemonade.run_lemonade(None, "COPY", b"hello"), (True, b""))
            self.assertEqual(lemonade.run_lemonade(None, "PASTE"), (True, b"hello"))

    def test_no_clipboard_command(self):
        empty = self.make_bin({})
        with mock.patch.dict(os.environ, {"PATH": empty}):      # ラッパーは sh の組み込みだけで動くので、PATH が空でも判定できる
            ok, msg = lemonade.run_lemonade(None, "COPY", b"x")
        self.assertFalse(ok)
        self.assertIn("クリップボードのコマンド", msg)


class HerdrOpenNvimShimTest(unittest.TestCase):
    def test_uses_sbxd_tmux_socket(self):
        text = (ROOT / "sandboxd/shims/herdr-open-nvim").read_text()
        self.assertIn("/tmp/sbxd-tmux.sock", text)
        self.assertTrue(os.access(ROOT / "sandboxd/shims/herdr-open-nvim", os.X_OK))


if __name__ == "__main__":
    unittest.main()
