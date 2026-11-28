import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_sbx import sbx  # noqa: E402


class GitlabProfileTest(unittest.TestCase):
    def test_valid(self):
        p = sbx.parse_profile({"gitlab": {"host": "gitlab.example.com"}})
        self.assertEqual((p.gitlab.host, p.gitlab.token_env), ("gitlab.example.com", "GITLAB_TOKEN"))
        p = sbx.parse_profile({"gitlab": {"host": "gl.test", "token_env": "MY_TOKEN"}})
        self.assertEqual(p.gitlab.token_env, "MY_TOKEN")

    def test_absent_means_no_gitlab(self):
        self.assertIsNone(sbx.parse_profile({}).gitlab)

    def test_invalid(self):
        for table in ({}, {"host": ""}, {"host": "a b"}, {"host": "https://x"}, {"host": "x/y"}, {"host": 1},
                      {"host": "gl.test", "token_env": "1BAD"}, {"host": "gl.test", "token_env": "A-B"},
                      {"host": "gl.test", "token_env": 5}):
            with self.assertRaises(sbx.SbxError, msg=str(table)):
                sbx.parse_profile({"gitlab": table})


class GitlabTokenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "gitlab_token"
        self.gl = sbx.GitlabConfig(host="gl.test")

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, text, mode=0o600):
        self.path.write_text(text, encoding="utf-8")
        self.path.chmod(mode)

    def test_dedicated_file_takes_precedence_over_the_host_environment(self):
        self._write("file-token\n")
        token, source = sbx.load_gitlab_token(self.gl, {"GITLAB_TOKEN": "env-token"}, self.path)
        self.assertEqual(token, "file-token")
        self.assertIn("専用", source)

    def test_falls_back_to_the_host_environment(self):
        token, source = sbx.load_gitlab_token(self.gl, {"GITLAB_TOKEN": " env-token "}, self.path)
        self.assertEqual(token, "env-token")
        self.assertIn("GITLAB_TOKEN", source)

    def test_custom_environment_variable_name(self):
        gl = sbx.GitlabConfig(host="gl.test", token_env="MY_TOKEN")
        self.assertEqual(sbx.load_gitlab_token(gl, {"MY_TOKEN": "x", "GITLAB_TOKEN": "y"}, self.path)[0], "x")

    def test_no_token_returns_none_with_a_reason(self):
        token, reason = sbx.load_gitlab_token(self.gl, {}, self.path)
        self.assertIsNone(token)
        self.assertIn("GITLAB_TOKEN", reason)

    def test_loose_permissions_and_empty_file_are_errors_without_leaking_the_value(self):
        self._write("TOP-SECRET-TOKEN\n", 0o644)
        with self.assertRaises(sbx.SbxError) as cm:
            sbx.load_gitlab_token(self.gl, {}, self.path)
        self.assertNotIn("TOP-SECRET-TOKEN", str(cm.exception))
        self._write("\n")
        with self.assertRaises(sbx.SbxError):
            sbx.load_gitlab_token(self.gl, {}, self.path)

    def test_gitlab_env_has_no_token(self):
        env = sbx.gitlab_env(self.gl)
        self.assertEqual(env["GITLAB_HOST"], "gl.test")
        self.assertNotIn("GITLAB_TOKEN", env)          # トークンは、bwrap の引数に載せない（一時ファイルで渡す）
        self.assertEqual((env["GLAB_NO_PROMPT"], env["GLAB_CHECK_UPDATE"]), ("1", "false"))


class GitCredentialHelperTest(unittest.TestCase):
    """生成した gitconfig の credential helper が、本物の git で動くことを確認する。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Path(self.tmp.name) / "gitconfig"
        self.config.write_text(sbx.render_gitconfig("N", "n@example.com", None, "gl.test"), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _fill(self, host, token="tok-123"):
        env = {"PATH": os.environ["PATH"], "HOME": self.tmp.name, "GIT_CONFIG_GLOBAL": str(self.config),
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"}
        if token:
            env["GITLAB_TOKEN"] = token
        return subprocess.run(["git", "credential", "fill"], input=f"protocol=https\nhost={host}\n\n",
                              capture_output=True, text=True, env=env)

    def test_returns_the_token_for_the_configured_host(self):
        r = self._fill("gl.test")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("username=oauth2", r.stdout)
        self.assertIn("password=tok-123", r.stdout)

    def test_does_not_give_the_token_to_other_hosts(self):
        r = self._fill("evil.example.org")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("tok-123", r.stdout)

    def test_no_credential_section_without_a_gitlab_host(self):
        self.assertNotIn("credential", sbx.render_gitconfig("N", "e", None, None))

    def test_wrapper_exports_files_in_the_secrets_directory(self):
        self.assertIn("/run/sbx/sock/secrets/*", sbx.INNER_WRAPPER)
        self.assertLess(sbx.INNER_WRAPPER.index("secrets"), sbx.INNER_WRAPPER.index('exec "$@"'))


class WrapperSecretsTest(unittest.TestCase):
    """起動ラッパーの、secrets/ の読み込み部分だけを、本物の bash で確認する。"""

    def test_files_become_environment_variables(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "GITLAB_TOKEN").write_text("abc-def\n", encoding="utf-8")
            fragment = f'for f in {d}/*; do [ -f "$f" ] && export "${{f##*/}}=$(cat "$f")"; done; env'
            out = subprocess.run(["bash", "-c", fragment], capture_output=True, text=True, env={"PATH": os.environ["PATH"]}).stdout
            self.assertIn("GITLAB_TOKEN=abc-def\n", out)

    def test_empty_directory_is_harmless(self):
        with tempfile.TemporaryDirectory() as d:
            fragment = f'for f in {d}/*; do [ -f "$f" ] && export "${{f##*/}}=$(cat "$f")"; done; echo done'
            r = subprocess.run(["bash", "-c", fragment], capture_output=True, text=True, env={"PATH": os.environ["PATH"]})
            self.assertEqual(r.stdout.strip(), "done")


if __name__ == "__main__":
    unittest.main()
