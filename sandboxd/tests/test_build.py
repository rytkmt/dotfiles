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


class ExtrasTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        for name, body in (("base", "FROM x\n"), ("ext1", "ARG BASE\nFROM ${BASE}\nRUN a\n"), ("ext2", "ARG BASE\nFROM ${BASE}\nRUN b\n")):
            (self.root / name).mkdir()
            (self.root / name / "Dockerfile").write_text(body)
        self.base, self.e1, self.e2 = (str(self.root / n) for n in ("base", "ext1", "ext2"))

    def run_ensure(self, existing, **kw):
        calls = []

        def fake_run(cmd, **_):
            calls.append(cmd)
            if cmd[:3] == ["docker", "image", "inspect"]:
                return mock.Mock(returncode=0 if cmd[3] in existing else 1)
            return mock.Mock(returncode=0)

        with mock.patch.object(build.subprocess, "run", fake_run):
            return build.ensure_image(self.base, **kw), [c for c in calls if c[1] == "build"]

    def test_tags_are_stacked_and_stable(self):
        t0 = build.image_tag(self.base)
        t1 = build.image_tag(self.base, [self.e1])
        t2 = build.image_tag(self.base, [self.e1, self.e2])
        self.assertTrue(t1.startswith("sbxd:ext-") and t2.startswith("sbxd:ext-"))
        self.assertEqual(len({t0, t1, t2}), 3)
        self.assertEqual(t2, build.image_tag(self.base, [self.e1, self.e2]))
        self.assertNotEqual(t2, build.image_tag(self.base, [self.e2, self.e1]))     # 順番も効く

    def test_changing_the_base_or_an_extra_changes_the_tag(self):
        before = build.image_tag(self.base, [self.e1])
        (self.root / "ext1" / "Dockerfile").write_text("ARG BASE\nFROM ${BASE}\nRUN c\n")
        self.assertNotEqual(before, build.image_tag(self.base, [self.e1]))
        after_ext = build.image_tag(self.base, [self.e1])
        (self.root / "base" / "Dockerfile").write_text("FROM y\n")
        self.assertNotEqual(after_ext, build.image_tag(self.base, [self.e1]))

    def test_builds_only_missing_layers_with_base_arg(self):
        t0, t1 = build.image_tag(self.base), build.image_tag(self.base, [self.e1])
        (tag, built), builds = self.run_ensure({t0}, extras=[self.e1])
        self.assertEqual((tag, built), (t1, True))
        self.assertEqual(builds, [["docker", "build", "--build-arg", f"BASE={t0}", "--tag", t1, self.e1]])
        (tag, built), builds = self.run_ensure({t0, t1}, extras=[self.e1])
        self.assertEqual((tag, built, builds), (t1, False, []))

    def test_rebuilt_base_rebuilds_the_extras(self):
        (tag, built), builds = self.run_ensure(set(), extras=[self.e1, self.e2])
        self.assertEqual([b[-1] for b in builds], [self.base, self.e1, self.e2])

    def test_missing_dockerfile(self):
        (self.root / "empty").mkdir()
        with self.assertRaisesRegex(SbxdError, "Dockerfile"):
            build.image_tag(self.base, [str(self.root / "empty")])

    def test_config(self):
        from sandboxd.config import parse_config
        self.assertEqual(parse_config({"image": {"extra": ["~/x/image"]}}).image_extra, ["~/x/image"])
        for bad in ({"image": {"extra": ["rel"]}}, {"image": {"x": 1}}, {"image": {"extra": "~/x"}}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)


class RealDockerfileTest(unittest.TestCase):
    def test_pinned_versions_and_no_ruby(self):
        text = (build.DOCKER_DIR / "Dockerfile").read_text()
        self.assertRegex(text, r"ARG KIRO_CLI_VERSION=\d+\.\d+\.\d+")
        self.assertNotIn("rbenv install", text)

    def test_base_has_only_what_the_code_needs(self):
        text = (build.DOCKER_DIR / "Dockerfile").read_text()
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        for needed in ("tmux", "git", "direnv", "python3", "cli.kiro.dev", "ruby-build", "build-essential"):
            self.assertIn(needed, code)
        for moved in ("NODE_VERSION", "NVIM_VERSION", "GLAB_VERSION", "FZF_VERSION", "ripgrep", "libpq-dev", "shared-mime-info"):
            self.assertNotIn(moved, code)


class ExampleImageTest(unittest.TestCase):
    EXAMPLE = Path(build.__file__).resolve().parent / "examples" / "image"

    def test_is_a_valid_extra_layer(self):
        build.check_extras([str(self.EXAMPLE)])
        lines = (self.EXAMPLE / "Dockerfile").read_text().splitlines()
        self.assertEqual(lines[0], "# check=skip=InvalidDefaultArgInFrom")
        self.assertIn("ARG BASE", lines)
        self.assertIn("FROM ${BASE}", lines)

    def test_pinned_versions_and_shared_mime_info(self):
        text = (self.EXAMPLE / "Dockerfile").read_text()
        for arg in ("NODE_VERSION", "NVIM_VERSION", "GLAB_VERSION", "FZF_VERSION"):
            self.assertRegex(text, rf"ARG {arg}=\d+\.\d+\.\d+")
        self.assertIn("shared-mime-info", text)

    def test_tag_depends_on_base_and_example(self):
        base_tag = build.image_tag()
        self.assertTrue(build.image_tag(build.DOCKER_DIR, [str(self.EXAMPLE)]).startswith("sbxd:ext-"))
        self.assertNotEqual(build.image_tag(build.DOCKER_DIR, [str(self.EXAMPLE)]), base_tag)


if __name__ == "__main__":
    unittest.main()
