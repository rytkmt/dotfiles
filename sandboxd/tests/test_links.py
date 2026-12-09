import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import links  # noqa: E402
from sandboxd.config import SbxdError, parse_config  # noqa: E402


def pairs(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


class ScanLinksTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(os.path.realpath(d.name))
        self.home = self.root / "home"
        self.wt = self.home / "wt"
        self.outside = self.home / "dev_settings"
        for p in (self.wt / "config/credentials", self.outside, self.home / ".ssh", self.wt / "vendor"):
            p.mkdir(parents=True)
        for name in ("test.key", "production.key", "staging.key", "settings.yml"):
            (self.outside / name).write_text(name)
        (self.home / ".ssh/id_rsa").write_text("k")
        (self.wt / "inside.txt").write_text("i")

    def link(self, rel, target):
        p = self.wt / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, p)

    def scan(self, exclude=(), mounted=()):
        return links.scan_links(self.wt, list(exclude), [self.wt, *mounted], self.home)

    def test_outside_file_is_included(self):
        self.link("config/credentials/test.key", self.outside / "test.key")
        included, excluded, skipped = self.scan()
        self.assertEqual(included, [self.outside / "test.key"])

    def test_production_and_staging_always_excluded(self):
        self.link("config/credentials/production.key", self.outside / "production.key")
        self.link("config/credentials/staging.key", self.outside / "staging.key")
        self.link("config/prod_alias.yml", self.outside / "production.key")      # リンク先の名前でも除外
        included, excluded, _ = self.scan()
        self.assertEqual(included, [])
        self.assertEqual(sorted(excluded), ["config/credentials/production.key", "config/credentials/staging.key",
                                            "config/prod_alias.yml"])

    def test_configured_exclude(self):
        self.link("config/settings.yml", self.outside / "settings.yml")
        included, excluded, _ = self.scan(exclude=["SETTINGS"])
        self.assertEqual((included, excluded), ([], ["config/settings.yml"]))

    def test_skipped_kinds(self):
        self.link("dangling", self.outside / "none")
        self.link("inner", self.wt / "inside.txt")
        self.link("dirlink", self.outside)
        self.link("key", self.home / ".ssh/id_rsa")
        included, _, skipped = self.scan()
        self.assertEqual(included, [])
        text = "\n".join(skipped)
        for expected in ("dangling: リンク先がありません", "inner: worktree 内へのリンク",
                         "dirlink: ディレクトリへのリンク", "key: ~/.ssh"):
            self.assertIn(expected, text)

    def test_already_mounted(self):
        self.link("config/settings.yml", self.outside / "settings.yml")
        included, _, skipped = self.scan(mounted=[self.outside])
        self.assertEqual(included, [])
        self.assertIn("すでに見えるパス", skipped[0])

    def test_skip_dirs_not_scanned(self):
        self.link("vendor/x.key", self.outside / "test.key")
        self.assertEqual(self.scan()[0], [])

    def test_mount_args_dedup_and_skip_targets(self):
        self.link("a.key", self.outside / "test.key")
        self.link("b.key", self.outside / "test.key")
        self.link("settings.yml", self.outside / "settings.yml")
        args, _, _ = links.link_mount_args([self.wt], [], [self.wt], self.home,
                                           skip_targets=[self.outside / "settings.yml"])
        self.assertEqual(pairs(args, "-v"), [f"{self.outside / 'test.key'}:{self.outside / 'test.key'}:ro"])


class DeniedTest(unittest.TestCase):
    def test_denied(self):
        home = Path("/home/u")
        self.assertIsNotNone(links.denied_reason("/home/u/.ssh/id_rsa", home))
        self.assertIsNotNone(links.denied_reason("/home/u/git/dotfiles-private/x", home))
        self.assertIsNotNone(links.denied_reason("/home/u/.config/sbxd/db.toml", home))
        self.assertIsNotNone(links.denied_reason("/home/u", home))
        self.assertIsNone(links.denied_reason("/home/u/git/dev_settings/x.key", home))


class LinksConfigTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_config({"links": {"exclude": ["secret"]}}).link_exclude, ["secret"])
        self.assertEqual(parse_config({}).link_exclude, [])
        for bad in ({"links": {"exclude": "x"}}, {"links": {"zzz": []}}, {"links": 1}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)


if __name__ == "__main__":
    unittest.main()
