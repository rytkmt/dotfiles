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
        self.run_dir = self.cache / "run"
        self.run_dir.mkdir()

    def test_binds_all_versions_read_only_and_one_shared_gem_dir(self):
        a = ruby.ruby_run_args(self.cache, "bind", self.run_dir, "3.4.13", 1000, 1001)
        v = pairs(a, "-v")
        self.assertIn(f"{self.cache}/rbenv/versions:/opt/rbenv-src/versions:ro", v)
        self.assertIn(f"{self.cache}/bundle:/opt/sbxd/bundle:rw", v)
        self.assertIn(f"{self.run_dir}/rbenv-version:/opt/rbenv-src/version:ro", v)
        self.assertTrue((self.cache / "bundle").is_dir())           # ホストのユーザーが作る
        self.assertTrue((self.cache / "rbenv/versions").is_dir())

    def test_shims_tmpfs_is_executable_and_user_owned(self):
        a = ruby.ruby_run_args(self.cache, "bind", self.run_dir, None, 1000, 1001)
        self.assertEqual(pairs(a, "--tmpfs"), ["/opt/rbenv-src/shims:exec,mode=0755,uid=1000,gid=1001"])

    def test_env_has_no_rbenv_version_override(self):
        env = pairs(ruby.ruby_run_args(self.cache, "bind", self.run_dir, "3.4.13"), "--env")
        self.assertFalse([e for e in env if e.startswith(("PATH=", "RBENV_VERSION="))])   # RBENV_VERSION は .ruby-version に優先してしまう
        for want in ("RBENV_ROOT=/opt/rbenv-src", "SBXD_RBENV=1", "BUNDLE_PATH=/opt/sbxd/bundle", "BUNDLE_APP_CONFIG=/tmp/.bundle"):
            self.assertIn(want, env)

    def test_no_default_means_no_version_file_bind(self):
        v = pairs(ruby.ruby_run_args(self.cache, "bind", self.run_dir, None), "-v")
        self.assertFalse([x for x in v if x.endswith("/opt/rbenv-src/version:ro")])

    def test_volume_mode_uses_one_named_volume(self):
        v = pairs(ruby.ruby_run_args(self.cache, "volume", self.run_dir, None), "-v")
        self.assertIn("sbxd-bundle:/opt/sbxd/bundle:rw", v)
        self.assertFalse((self.cache / "bundle").exists())

    def test_write_default(self):
        path = ruby.write_default(self.run_dir, "3.3.10")
        self.assertEqual(path.read_text(), "3.3.10\n")
        with self.assertRaises(SbxdError):
            ruby.write_default(self.run_dir, "3.3.10:/etc")


class DefaultVersionTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name)

    def test_config_wins_then_host_rbenv_global_then_none(self):
        (self.home / ".rbenv").mkdir()
        (self.home / ".rbenv/version").write_text("3.3.10\n")
        self.assertEqual(ruby.default_version("3.4.13", self.home), "3.4.13")
        self.assertEqual(ruby.default_version(None, self.home), "3.3.10")
        (self.home / ".rbenv/version").write_text("system\n")             # 版でない値は、既定なし
        self.assertIsNone(ruby.default_version(None, self.home))
        self.assertIsNone(ruby.default_version(None, self.home / "none"))
        with self.assertRaises(SbxdError):
            ruby.default_version("3.4", self.home)


class MissingWarningsTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.cache = self.root / "cache"
        (self.cache / "rbenv/versions/3.4.13/bin").mkdir(parents=True)
        (self.cache / "rbenv/versions/3.4.13/bin/ruby").write_text("")
        for name, version in (("a", "3.4.13"), ("b", "3.4.10"), ("c", None)):
            (self.root / name).mkdir()
            if version:
                (self.root / name / ".ruby-version").write_text(version + "\n")

    def test_warns_only_for_missing_versions(self):
        w = ruby.missing_warnings([self.root / n for n in "abc"], "3.4.13", self.cache)
        self.assertEqual(len(w), 1)
        self.assertIn("sbxd prepare 3.4.10", w[0])
        self.assertIn("b", w[0])

    def test_default_missing_or_undecided(self):
        w = ruby.missing_warnings([self.root / "c"], "3.3.10", self.cache)
        self.assertEqual(len(w), 1)
        self.assertIn("sbxd prepare 3.3.10", w[0])
        w = ruby.missing_warnings([self.root / "c"], None, self.cache)
        self.assertIn("既定の Ruby の版がありません", w[0])

    def test_broken_ruby_version_is_a_warning(self):
        (self.root / "a" / ".ruby-version").write_text("latest\n")
        w = ruby.missing_warnings([self.root / "a"], "3.4.13", self.cache)
        self.assertTrue(any("読み取れません" in x for x in w))


class MigrateBundleCacheTest(unittest.TestCase):
    def test_moves_the_newest_per_version_dir_once(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / "bundle"
            for v in ("3.4.10", "3.4.13", "3.3.10"):
                (root / v / "ruby/x").mkdir(parents=True)
                (root / v / "ruby/x/marker").write_text(v)
            (root / "3.2.1").mkdir()                                   # ruby/ のない版は、対象にしない
            self.assertEqual(ruby.migrate_bundle_cache(d), "3.4.13")
            self.assertEqual((root / "ruby/x/marker").read_text(), "3.4.13")
            self.assertFalse((root / "3.4.13/ruby").exists())
            self.assertTrue((root / "3.4.10/ruby").exists())            # 残りは、そのまま（消さない）
            self.assertIsNone(ruby.migrate_bundle_cache(d))              # 2回目は、何もしない

    def test_nothing_to_migrate(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(ruby.migrate_bundle_cache(d))
            (Path(d) / "bundle").mkdir()
            self.assertIsNone(ruby.migrate_bundle_cache(d))


class PrepareArgsTest(unittest.TestCase):
    def test_args(self):
        a = ruby.prepare_args("3.4.13", "/c", "sbxd:x", 1000, 1001)
        self.assertEqual(pairs(a, "--cap-drop"), ["ALL"])
        self.assertEqual(pairs(a, "--user"), ["1000:1001"])
        self.assertIn("/c/rbenv/versions:/opt/rbenv-src/versions:rw", pairs(a, "-v"))
        self.assertEqual(a[-3:], ["/opt/rbenv-src/plugins/ruby-build/bin/ruby-build", "3.4.13", "/opt/rbenv-src/versions/3.4.13"])
        self.assertNotIn("--network", a)       # 準備の手順は、外へ自由に通信できる


class BundleShimTest(unittest.TestCase):
    def run_shim(self, path_order):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "bin"
            fake.mkdir()
            (fake / "bundle").write_text("#!/bin/sh\necho real-bundle\n")
            (fake / "bundle").chmod(0o755)
            dirs = {"shims": str(dockerargs.SHIMS_SRC), "fake": str(fake), "empty": d}
            path = ":".join(dirs[k] for k in path_order) + ":/usr/bin:/bin"
            return subprocess.run([str(dockerargs.SHIMS_SRC / "bundle"), "-v"], capture_output=True, text=True,
                                  env={"PATH": path}, timeout=10)

    def test_finds_the_real_bundle_wherever_the_shims_dir_is_in_path(self):
        for order in (["shims", "fake"], ["empty", "shims", "fake"], ["fake", "shims"]):
            with self.subTest(order=order):
                r = self.run_shim(order)
                self.assertEqual((r.returncode, r.stdout.strip()), (0, "real-bundle"))

    def test_no_real_bundle_fails_instead_of_looping(self):
        r = self.run_shim(["empty", "shims"])
        self.assertEqual(r.returncode, 127)
        self.assertIn("bundle がありません", r.stderr)

    def test_shim_is_executable_and_locks_mutations(self):
        shim = dockerargs.SHIMS_SRC / "bundle"
        self.assertTrue(os.access(shim, os.X_OK))
        text = shim.read_text()
        self.assertIn("flock", text)
        self.assertIn("install", text)


class RubyConfigTest(unittest.TestCase):
    def test_default(self):
        self.assertEqual(parse_config({"ruby": {"default": "3.3.10"}}).ruby_default, "3.3.10")
        self.assertIsNone(parse_config({}).ruby_default)
        for bad in ({"ruby": {"default": "3.3"}}, {"ruby": {"default": 3}}, {"ruby": {"x": 1}}, {"ruby": 1}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)


class InitScriptTest(unittest.TestCase):
    def test_rehashes_when_asked(self):
        text = (Path(dockerargs.SHIMS_SRC) / "sbxd-init").read_text()
        self.assertIn("SBXD_RBENV", text)
        self.assertIn("rbenv rehash", text)


class CacheConfigTest(unittest.TestCase):
    def test_bundle_cache(self):
        self.assertEqual(parse_config({}).bundle_cache, "bind")
        self.assertEqual(parse_config({"cache": {"bundle": "volume"}}).bundle_cache, "volume")
        for bad in ({"cache": {"bundle": "x"}}, {"cache": {"zzz": 1}}, {"cache": 1}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)


if __name__ == "__main__":
    unittest.main()
