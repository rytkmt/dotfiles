import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import dockerargs, ruby  # noqa: E402
from sandboxd.config import SbxdError, parse_config  # noqa: E402


def pairs(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


class DetectVersionTest(unittest.TestCase):
    def detect(self, text):
        with tempfile.TemporaryDirectory() as d:
            if text is not None:
                (Path(d) / ".ruby-version").write_text(text)
            return ruby.detect_version(d)

    def test_versions(self):
        self.assertEqual(self.detect("3.4.13\n"), "3.4.13")
        self.assertEqual(self.detect("ruby-3.4.10\n"), "3.4.10")
        self.assertEqual(self.detect("3.5.0-preview1\n"), "3.5.0-preview1")

    def test_none(self):
        self.assertIsNone(self.detect(None))

    def test_invalid(self):
        for bad in ("", "latest\n", "3.4.13; rm -rf /\n", "../../etc\n"):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                self.detect(bad)


class RunArgsTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.cache = Path(d.name)
        (self.cache / "rbenv/versions/3.4.13/bin").mkdir(parents=True)
        (self.cache / "rbenv/versions/3.4.13/bin/ruby").write_text("")

    def test_binds(self):
        a = ruby.ruby_run_args("3.4.13", self.cache)
        v = pairs(a, "-v")
        self.assertIn(f"{self.cache}/rbenv/versions/3.4.13:/opt/rbenv-src/versions/3.4.13:ro", v)
        self.assertIn(f"{self.cache}/bundle/3.4.13:/opt/sbxd/bundle:rw", v)
        self.assertTrue((self.cache / "bundle/3.4.13").is_dir())     # ホストのユーザーが作る

    def test_env(self):
        env = pairs(ruby.ruby_run_args("3.4.13", self.cache), "--env")
        self.assertEqual(ruby.ruby_bin_dir("3.4.13"), "/opt/rbenv-src/versions/3.4.13/bin")
        self.assertFalse([e for e in env if e.startswith("PATH=")])     # PATH は、cli が1つにまとめて決める
        self.assertIn("BUNDLE_PATH=/opt/sbxd/bundle", env)
        self.assertIn("BUNDLE_APP_CONFIG=/tmp/.bundle", env)

    def test_volume_mode(self):
        v = pairs(ruby.ruby_run_args("3.4.13", self.cache, "volume"), "-v")
        self.assertIn("sbxd-bundle-3.4.13:/opt/sbxd/bundle:rw", v)
        self.assertFalse((self.cache / "bundle").exists())

    def test_not_installed(self):
        with self.assertRaisesRegex(SbxdError, "sbxd prepare 3.3.10"):
            ruby.ruby_run_args("3.3.10", self.cache)

    def test_bad_version(self):
        with self.assertRaises(SbxdError):
            ruby.ruby_run_args("3.4.13:/etc", self.cache)


class PrepareArgsTest(unittest.TestCase):
    def test_args(self):
        a = ruby.prepare_args("3.4.13", "/c", "sbxd:x", 1000, 1001)
        self.assertEqual(pairs(a, "--cap-drop"), ["ALL"])
        self.assertEqual(pairs(a, "--user"), ["1000:1001"])
        self.assertIn("/c/rbenv/versions:/opt/rbenv-src/versions:rw", pairs(a, "-v"))
        self.assertEqual(a[-3:], ["/opt/rbenv-src/plugins/ruby-build/bin/ruby-build", "3.4.13", "/opt/rbenv-src/versions/3.4.13"])
        self.assertNotIn("--network", a)       # 準備の手順は、外へ自由に通信できる


class BundleShimTest(unittest.TestCase):
    def test_shim_is_executable_and_locks_mutations(self):
        shim = dockerargs.SHIMS_SRC / "bundle"
        self.assertTrue(os.access(shim, os.X_OK))
        text = shim.read_text()
        self.assertIn("flock", text)
        self.assertIn("install", text)


class CacheConfigTest(unittest.TestCase):
    def test_bundle_cache(self):
        self.assertEqual(parse_config({}).bundle_cache, "bind")
        self.assertEqual(parse_config({"cache": {"bundle": "volume"}}).bundle_cache, "volume")
        for bad in ({"cache": {"bundle": "x"}}, {"cache": {"zzz": 1}}, {"cache": 1}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)


if __name__ == "__main__":
    unittest.main()
