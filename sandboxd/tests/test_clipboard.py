import importlib.machinery
import importlib.util
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from sandboxd import clipboard  # noqa: E402
from sandboxd.config import SbxdError, parse_config  # noqa: E402

SHIMS = ROOT / "sandboxd/shims"
_loader = importlib.machinery.SourceFileLoader("sbxd_clipboard_shim", str(SHIMS / "sbxd-clipboard"))
shim = importlib.util.module_from_spec(importlib.util.spec_from_loader("sbxd_clipboard_shim", _loader))
_loader.exec_module(shim)


class FakeClipboard:
    def __init__(self):
        self.text = b"from-host"
        self.calls = []

    def __call__(self, backend, op, data=b""):
        self.calls.append((backend, op))
        if op == "COPY":
            self.text = data
            return True, b""
        return True, self.text


class HandleRequestTest(unittest.TestCase):
    def setUp(self):
        self.clip = FakeClipboard()

    def req(self, raw, token="tok"):
        return clipboard.handle_request(raw, ("fake", [], []), token, self.clip)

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
        r = clipboard.handle_request(b"tok\nPASTE\n", ("x", [], []), "tok", lambda *a: (False, "だめ"))
        self.assertEqual(r, "ERR だめ\n".encode())


class FindBackendTest(unittest.TestCase):
    def which_of(self, names):
        return lambda n: f"/usr/bin/{n}" if n in names else None

    def test_order(self):
        cases = [({"lemonade", "pbcopy", "pbpaste"}, "lemonade"), ({"pbcopy", "pbpaste", "xclip"}, "pbcopy"),
                 ({"wl-copy", "wl-paste", "xsel"}, "wl-copy"), ({"xclip"}, "xclip"), ({"xsel"}, "xsel")]
        for names, want in cases:
            with self.subTest(names=names):
                self.assertEqual(clipboard.find_backend(None, self.which_of(names))[0], want)

    def test_copy_without_paste_is_skipped(self):
        self.assertEqual(clipboard.find_backend(None, self.which_of({"pbcopy", "xsel"}))[0], "xsel")

    def test_none(self):
        self.assertIsNone(clipboard.find_backend(None, self.which_of(set())))

    def test_given_lemonade_first_and_ignored_when_not_executable(self):
        with tempfile.TemporaryDirectory() as d:
            lem = Path(d) / "lemonade.exe"
            lem.write_text("#!/bin/sh\n")
            lem.chmod(0o755)
            got = clipboard.find_backend(str(lem), self.which_of({"pbcopy", "pbpaste"}))
            self.assertEqual(got, ("lemonade", [str(lem), "copy"], [str(lem), "paste"]))
            lem.chmod(0o644)
            self.assertEqual(clipboard.find_backend(str(lem), self.which_of({"pbcopy", "pbpaste"}))[0], "pbcopy")

    def test_run_backend_roundtrip_and_errors(self):
        with tempfile.TemporaryDirectory() as d:
            store = Path(d) / "clip"
            fake = Path(d) / "fakeclip"
            fake.write_text(f'#!/bin/sh\ncase "$1" in copy) cat > {store} ;; paste) cat {store} ;; *) exit 3 ;; esac\n')
            fake.chmod(0o755)
            backend = ("fake", [str(fake), "copy"], [str(fake), "paste"])
            self.assertEqual(clipboard.run_backend(backend, "COPY", b"hello"), (True, b""))
            self.assertEqual(clipboard.run_backend(backend, "PASTE"), (True, b"hello"))
            ok, msg = clipboard.run_backend(("fake", [str(fake), "x"], [str(fake), "x"]), "COPY", b"")
            self.assertFalse(ok)
            self.assertIn("終了コード 3", msg)
        ok, _ = clipboard.run_backend(("none", ["/nonexistent/x"], ["/nonexistent/x"]), "PASTE")
        self.assertFalse(ok)


class ConfigTest(unittest.TestCase):
    def test_parse(self):
        c = parse_config({"clipboard": {"enabled": True, "lemonade": "~/.local/bin/lemonade"}})
        self.assertEqual((c.clipboard, c.clipboard_lemonade), (True, "~/.local/bin/lemonade"))
        self.assertEqual((parse_config({}).clipboard, parse_config({}).clipboard_lemonade), (False, None))

    def test_invalid(self):
        for bad in ({"clipboard": {"enabled": "yes"}}, {"clipboard": {"lemonade": "rel"}}, {"clipboard": {"path": "/x"}},
                    {"lemonade": {"path": "/x"}}):                      # 古い [lemonade] は、受け付けない
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)


class BrokerAndShimTest(unittest.TestCase):
    def setUp(self):
        self.clip = FakeClipboard()
        self.broker = clipboard.Broker("127.0.0.1", ("fake", [], []), runner=self.clip).start()
        self.addCleanup(self.broker.stop)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.addr = Path(d.name) / "clipboard"
        self.addr.write_text(self.broker.address + "\n")

    def run_shim(self, argv, stdin=b"", token=None):
        out = io.BytesIO()
        code = shim.main(["sbxd-clipboard", *argv], stdin=io.BytesIO(stdin), stdout=out, address_file=str(self.addr),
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
        other = clipboard.Broker("127.0.0.1", ("fake", [], []))
        other.server.server_close()
        self.assertNotEqual(other.token, self.broker.token)
        self.assertEqual(len(self.broker.token), 32)

    def test_no_address_file(self):
        out = io.BytesIO()
        self.assertEqual(shim.main(["sbxd-clipboard", "paste"], stdout=out, address_file="/nonexistent", token="t"), 1)

    def test_clipcopy_clippaste_lemonade_wrappers(self):
        env = {**os.environ, "SBXD_CLIPBOARD_ADDRESS_FILE": str(self.addr), "SBXD_CLIPBOARD_TOKEN": self.broker.token}
        run = lambda *argv, inp=b"": subprocess.run([str(SHIMS / argv[0]), *argv[1:]], input=inp, capture_output=True, env=env)
        self.assertEqual(run("clipcopy", "abc").returncode, 0)
        self.assertEqual(run("clippaste").stdout, b"abc")
        self.assertEqual(run("clipcopy", inp=b"from-stdin").returncode, 0)
        self.assertEqual(run("lemonade", "paste").stdout, b"from-stdin")
        self.assertEqual(run("clippaste", "x").returncode, 2)
        self.assertEqual(run("lemonade", "open", "https://x").returncode, 2)
        self.assertIn(b"lemonade", run("lemonade", "open", "x").stderr)


class HerdrOpenNvimShimTest(unittest.TestCase):
    def test_uses_sbxd_tmux_socket(self):
        text = (SHIMS / "herdr-open-nvim").read_text()
        self.assertIn("/tmp/sbxd-tmux.sock", text)
        self.assertTrue(os.access(SHIMS / "herdr-open-nvim", os.X_OK))


if __name__ == "__main__":
    unittest.main()
