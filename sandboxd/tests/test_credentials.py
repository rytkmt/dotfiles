import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import credentials  # noqa: E402
from sandboxd.config import Config, SbxdError, parse_config  # noqa: E402
from sandboxd.dockerargs import build_run_args  # noqa: E402


class RunDirTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.base = d.name
        self.environ = {"XDG_RUNTIME_DIR": self.base}

    def test_location_prefers_xdg_runtime_dir_then_tmpdir(self):
        self.assertEqual(credentials.run_base(self.environ), Path(self.base) / "sbxd")
        self.assertEqual(credentials.run_base({"TMPDIR": self.base}), Path(self.base) / "sbxd")
        self.assertEqual(credentials.run_base({"XDG_RUNTIME_DIR": "/nonexistent"}),
                         Path(f"/tmp/sbxd-{os.getuid()}"))

    def test_permissions_and_removal(self):
        run = credentials.create_run_dir("s1", self.environ)
        self.assertEqual(stat.S_IMODE(run.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(run.parent.stat().st_mode), 0o700)
        credentials.write_secret(run, "TOKEN", "s3cret")
        f = run / "secrets/TOKEN"
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual(f.read_text(), "s3cret")
        credentials.remove_run_dir(run)
        self.assertFalse(run.exists())

    def test_bad_secret_name(self):
        run = credentials.create_run_dir("s2", self.environ)
        for bad in ("../x", "A B", "1A", ""):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                credentials.write_secret(run, bad, "v")

    def test_no_overwrite(self):
        run = credentials.create_run_dir("s3", self.environ)
        credentials.write_secret(run, "A", "1")
        with self.assertRaises(FileExistsError):
            credentials.write_secret(run, "A", "2")


class MaterializeTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(d.name)
        self.environ = {"XDG_RUNTIME_DIR": d.name, "HOME": d.name, "XDG_CONFIG_HOME": d.name + "/c",
                        "GIT_CONFIG_GLOBAL": d.name + "/gitconfig_host"}
        (self.home / "gitconfig_host").write_text("[user]\n\tname = Tester\n\temail = t@example.com\n")
        os.environ["GIT_CONFIG_GLOBAL"] = d.name + "/gitconfig_host"
        self.addCleanup(os.environ.pop, "GIT_CONFIG_GLOBAL", None)
        self.run_dir = credentials.create_run_dir("m1", self.environ)
        self.warnings = []

    def mat(self, config, environ=None):
        credentials.materialize(self.run_dir, config, {**self.environ, **(environ or {})}, self.home,
                                warn=self.warnings.append)

    def secrets(self):
        return {p.name: p.read_text() for p in (self.run_dir / "secrets").iterdir()}

    def test_secrets_from_environment(self):
        self.mat(Config(secret_env=["A_KEY", "MISSING"]), {"A_KEY": "v1"})
        self.assertEqual(self.secrets(), {"A_KEY": "v1"})
        self.assertTrue(any("MISSING" in w for w in self.warnings))
        self.assertFalse(any("v1" in w for w in self.warnings))

    def test_gitconfig_has_identity_and_no_token(self):
        self.mat(Config(gitlab_host="gitlab.example.test"), {"GITLAB_TOKEN": "tok123"})
        text = (self.run_dir / "gitconfig").read_text()
        self.assertIn('name = "Tester"', text)
        self.assertIn('email = "t@example.com"', text)
        self.assertIn('[credential "https://gitlab.example.test"]', text)
        self.assertNotIn("tok123", text)
        self.assertEqual(self.secrets(), {"GITLAB_TOKEN": "tok123"})

    def test_token_file_takes_priority_and_must_be_private(self):
        tf = self.home / "token"
        tf.write_text("filetok\n")
        os.chmod(tf, 0o644)
        env = {"SBXD_GITLAB_TOKEN_FILE": str(tf), "GITLAB_TOKEN": "envtok"}
        with self.assertRaisesRegex(SbxdError, "権限"):
            self.mat(Config(gitlab_host="gitlab.example.test"), env)
        os.chmod(tf, 0o600)
        self.mat(Config(gitlab_host="gitlab.example.test"), env)
        self.assertEqual(self.secrets(), {"GITLAB_TOKEN": "filetok"})

    def test_no_token_warns_without_failing(self):
        self.mat(Config(gitlab_host="gitlab.example.test"))
        self.assertEqual(self.secrets(), {})
        self.assertTrue(any("トークンがありません" in w for w in self.warnings))

    def test_no_gitlab_host_no_credential_helper(self):
        self.mat(Config())
        self.assertNotIn("credential", (self.run_dir / "gitconfig").read_text())


class RunArgsTest(unittest.TestCase):
    def test_args_have_no_secret_values(self):
        a = credentials.run_args("/run/user/1/sbxd/ab", "gitlab.example.test")
        self.assertIn("/run/user/1/sbxd/ab:/run/sbxd:ro", a)
        self.assertEqual(a[a.index("--entrypoint") + 1], "/opt/sbxd/shims/sbxd-init")
        self.assertIn("GIT_CONFIG_GLOBAL=/run/sbxd/gitconfig", a)
        self.assertIn("GITLAB_HOST=gitlab.example.test", a)
        self.assertFalse([x for x in a if "TOKEN=" in x])

    def test_build_run_args_never_uses_env_file_and_mounts_shims(self):
        with tempfile.TemporaryDirectory() as d:
            a = build_run_args([d], Config(secret_env=["TOKEN"]), Path("/home/u"), {"TOKEN": "zzz"}, 1, 1)
        self.assertNotIn("--env-file", a)
        self.assertFalse([x for x in a if "zzz" in x])
        self.assertTrue([x for x in a if x.endswith(":/opt/sbxd/shims:ro")])
        self.assertEqual(a[-2:], ["sbxd:latest", "bash"])


class GitlabConfigTest(unittest.TestCase):
    def test_parse(self):
        c = parse_config({"gitlab": {"host": "gitlab.example.test", "token_env": "MY_TOKEN"}})
        self.assertEqual((c.gitlab_host, c.gitlab_token_env), ("gitlab.example.test", "MY_TOKEN"))
        self.assertIsNone(parse_config({}).gitlab_host)

    def test_invalid(self):
        for bad in ({"gitlab": {"host": "a b"}}, {"gitlab": {"host": 1}}, {"gitlab": {"token_env": "1X"}},
                    {"gitlab": {"x": 1}}, {"gitlab": 1}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)


class InitShimTest(unittest.TestCase):
    def test_exports_secrets_and_execs(self):
        shim = Path(__file__).resolve().parents[1] / "shims" / "sbxd-init"
        self.assertTrue(os.access(shim, os.X_OK))
        text = shim.read_text()
        self.assertIn('exec "$@"', text)


if __name__ == "__main__":
    unittest.main()
