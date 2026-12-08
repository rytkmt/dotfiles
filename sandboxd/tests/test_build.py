import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import build  # noqa: E402
from sandboxd.config import SbxdError  # noqa: E402


class ContextHashTest(unittest.TestCase):
    def make(self, files):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for name, body in files.items():
            (Path(d.name) / name).write_text(body)
        return d.name

    def test_stable_and_content_sensitive(self):
        a = self.make({"Dockerfile": "FROM x\n"})
        b = self.make({"Dockerfile": "FROM x\n"})
        c = self.make({"Dockerfile": "FROM y\n"})
        self.assertEqual(build.context_hash(a), build.context_hash(b))
        self.assertNotEqual(build.context_hash(a), build.context_hash(c))
        self.assertEqual(len(build.context_hash(a)), 12)

    def test_other_files_and_names_count(self):
        a = self.make({"Dockerfile": "FROM x\n"})
        b = self.make({"Dockerfile": "FROM x\n", "extra.conf": "1"})
        self.assertNotEqual(build.context_hash(a), build.context_hash(b))

    def test_empty_directory(self):
        with self.assertRaises(SbxdError):
            build.context_hash(self.make({}))

    def test_tag(self):
        d = self.make({"Dockerfile": "FROM x\n"})
        self.assertEqual(build.image_tag(d), f"sbxd:{build.context_hash(d)}")


class EnsureImageTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        (Path(d.name) / "Dockerfile").write_text("FROM x\n")
        self.dir = d.name

    def run_ensure(self, exists, **kw):
        calls = []

        def fake_run(cmd, **_):
            calls.append(cmd)
            code = (0 if exists else 1) if cmd[:3] == ["docker", "image", "inspect"] else 0
            return mock.Mock(returncode=code)

        with mock.patch.object(build.subprocess, "run", fake_run):
            return build.ensure_image(self.dir, **kw), calls

    def test_skips_build_when_present(self):
        (tag, built), calls = self.run_ensure(exists=True)
        self.assertFalse(built)
        self.assertFalse([c for c in calls if c[1] == "build"])

    def test_builds_when_missing(self):
        (tag, built), calls = self.run_ensure(exists=False)
        self.assertTrue(built)
        self.assertEqual([c for c in calls if c[1] == "build"], [["docker", "build", "--tag", tag, self.dir]])

    def test_force(self):
        (tag, built), calls = self.run_ensure(exists=True, force=True)
        self.assertTrue(built)

    def test_build_failure(self):
        with mock.patch.object(build.subprocess, "run", lambda cmd, **_: mock.Mock(returncode=1)):   # inspect も build も失敗
            with self.assertRaises(SbxdError):
                build.ensure_image(self.dir)


class RealDockerfileTest(unittest.TestCase):
    def test_pinned_versions_and_no_ruby(self):
        text = (build.DOCKER_DIR / "Dockerfile").read_text()
        for arg in ("KIRO_CLI_VERSION", "NODE_VERSION"):
            self.assertRegex(text, rf"ARG {arg}=\d+\.\d+\.\d+")
        self.assertIn("shared-mime-info", text)
        self.assertNotIn("rbenv install", text)


if __name__ == "__main__":
    unittest.main()
