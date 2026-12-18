import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import sqlite3  # noqa: E402

from sandboxd import agents  # noqa: E402
from sandboxd.agents import kiro  # noqa: E402
from sandboxd.config import Config, SbxdError, parse_config  # noqa: E402
from sandboxd.dockerargs import build_run_args  # noqa: E402


def pairs(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


class KiroArgsTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(os.path.realpath(d.name))
        self.private = self.home / "git/dotfiles-private/kiro"
        (self.private / "steering").mkdir(parents=True)
        (self.private / "skills").mkdir()
        (self.home / ".kiro/agents").mkdir(parents=True)
        (self.home / ".kiro/settings").mkdir()
        os.symlink(self.private / "steering", self.home / ".kiro/steering")
        os.symlink(self.private / "skills", self.home / ".kiro/skills")
        (self.home / ".kiro/settings/kiro_cli_theme.json").write_text("{}")
        (self.home / ".kiro/settings/cli.json").write_text("{}")
        (self.home / ".kiro/settings/mcp.json").write_text("{}")
        (self.home / ".local/share/kiro-cli").mkdir(parents=True)                # ホストの認証データ
        self.environ = {}
        self.warnings = []

    def args(self):
        return kiro.run_args(self.environ, self.home, {}, warn=self.warnings.append)

    def test_auth_is_sbxd_own_and_host_auth_hidden(self):
        v = pairs(self.args(), "-v")
        self.assertIn(f"{self.home}/.local/share/sbxd/kiro-cli:{self.home}/.local/share/kiro-cli:rw", v)
        self.assertFalse([x for x in v if x.startswith(f"{self.home}/.local/share/kiro-cli:")])

    def test_kiro_dir_is_sbxd_own_and_overlays_come_after(self):
        v = pairs(self.args(), "-v")
        own = f"{self.home}/.local/share/sbxd/kiro:{self.home}/.kiro:rw"
        self.assertIn(own, v)
        steering = f"{self.private}/steering:{self.home}/.kiro/steering:ro"
        self.assertLess(v.index(own), v.index(steering))

    def test_prepare_creates_mount_points_as_user(self):
        (self.home / ".kiro/agents/sandbox-d.json").write_text("{}")
        kiro.prepare(self.environ, self.home, {})
        root = self.home / ".local/share/sbxd/kiro"
        self.assertTrue((root / "steering").is_dir())
        self.assertTrue((root / "skills").is_dir())
        self.assertTrue((root / "agents/sandbox-d.json").is_file())
        self.assertTrue((root / "settings/kiro_cli_theme.json").is_file())
        self.assertFalse((root / "vendor_skills").exists())          # ホストにないものは作らない

    def test_steering_skills_theme_ro_by_real_path(self):
        v = pairs(self.args(), "-v")
        self.assertIn(f"{self.private}/steering:{self.home}/.kiro/steering:ro", v)
        self.assertIn(f"{self.private}/skills:{self.home}/.kiro/skills:ro", v)
        self.assertIn(f"{self.home}/.kiro/settings/kiro_cli_theme.json:{self.home}/.kiro/settings/kiro_cli_theme.json:ro", v)

    def test_other_settings_and_whole_kiro_not_shared(self):
        v = " ".join(pairs(self.args(), "-v"))
        for name in ("cli.json", "mcp.json", "hooks"):
            self.assertNotIn(name, v)
        sources = [x.split(":")[0] for x in pairs(self.args(), "-v")]
        self.assertNotIn(f"{self.home}/.kiro", sources)          # ホストの ~/.kiro 全体は、バインドの元にしない

    def test_missing_agent_warns(self):
        self.args()
        self.assertTrue(any("sandbox-d" in w for w in self.warnings))
        (self.home / ".kiro/agents/sandbox-d.json").write_text("{}")
        self.warnings.clear()
        v = pairs(self.args(), "-v")
        self.assertIn(f"{self.home}/.kiro/agents/sandbox-d.json:{self.home}/.kiro/agents/sandbox-d.json:ro", v)
        self.assertEqual(self.warnings, [])

    def test_missing_steering_warns(self):
        os.unlink(self.home / ".kiro/steering")
        self.args()
        self.assertTrue(any("steering" in w for w in self.warnings))

    def test_xdg_data_home(self):
        v = pairs(kiro.run_args({"XDG_DATA_HOME": "/d"}, self.home, {}), "-v")
        self.assertIn(f"/d/sbxd/kiro-cli:{self.home}/.local/share/kiro-cli:rw", v)

    def test_prepare_makes_dirs_and_warns_without_host_auth(self):
        kiro.prepare(self.environ, self.home, {}, warn=self.warnings.append)
        self.assertTrue(any("認証がありません" in w for w in self.warnings))
        root = self.home / ".local/share/sbxd"
        for d in ("kiro-cli", "kiro"):
            self.assertTrue((root / d).is_dir(), d)

    def test_explicit_defaults_are_the_same_as_omitted(self):
        (self.home / ".kiro/agents/sandbox-d.json").write_text("{}")
        explicit = {"kiro_agent": "sandbox-d", "ro": ["steering", "skills"],
                    "ro_optional": ["vendor_skills", "agents/sandbox-d.json", "settings/kiro_cli_theme.json"]}
        self.assertEqual(kiro.run_args(self.environ, self.home, explicit), kiro.run_args(self.environ, self.home, {}))
        self.assertEqual(kiro.command(explicit, ["hi"]), kiro.command({}, ["hi"]))

    def test_custom_agent_name_follows_the_agent_json(self):
        (self.home / ".kiro/agents/other.json").write_text("{}")
        settings = {"kiro_agent": "other"}
        v = pairs(kiro.run_args(self.environ, self.home, settings, warn=self.warnings.append), "-v")
        self.assertIn(f"{self.home}/.kiro/agents/other.json:{self.home}/.kiro/agents/other.json:ro", v)
        self.assertEqual(self.warnings, [])
        self.assertEqual(kiro.command(settings), ["kiro-cli", "chat", "--agent", "other"])

    def test_custom_ro_replaces_the_defaults(self):
        (self.home / ".kiro/prompts").mkdir()
        settings = {"ro": ["prompts"], "ro_optional": ["nothing"]}
        v = pairs(kiro.run_args(self.environ, self.home, settings, warn=self.warnings.append), "-v")
        self.assertIn(f"{self.home}/.kiro/prompts:{self.home}/.kiro/prompts:ro", v)
        self.assertFalse([x for x in v if x.endswith("/.kiro/steering:ro")])
        self.assertEqual(self.warnings, [])                          # ro_optional のものは、なくても警告しない
        os.rmdir(self.home / ".kiro/prompts")
        kiro.run_args(self.environ, self.home, settings, warn=self.warnings.append)
        self.assertTrue(any("prompts" in w for w in self.warnings))   # ro のものは、なければ警告する
        kiro.prepare(self.environ, self.home, {"ro": ["settings"]})
        self.assertTrue((self.home / ".local/share/sbxd/kiro/settings").is_dir())


def make_host_db(path):
    """kiro-cli と同じスキーマの、ホストのデータ（認証、会話の記録あり）。"""
    c = sqlite3.connect(path)
    c.executescript("""
        CREATE TABLE migrations (id INTEGER PRIMARY KEY, version INTEGER NOT NULL, migration_time INTEGER NOT NULL);
        CREATE TABLE history (id INTEGER PRIMARY KEY, command TEXT);
        CREATE TABLE auth_kv (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE state (key TEXT PRIMARY KEY, value BLOB);
        CREATE TABLE conversations (key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE conversations_v2 (key TEXT NOT NULL, conversation_id TEXT NOT NULL, value TEXT NOT NULL,
            created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, PRIMARY KEY (key, conversation_id));
        CREATE INDEX idx_conversations_v2_updated_at ON conversations_v2(updated_at DESC);
        CREATE TABLE pinned_bin_versions (version TEXT PRIMARY KEY, last_used_at INTEGER NOT NULL);
        INSERT INTO migrations VALUES (1, 1, 0), (2, 2, 0);
        INSERT INTO history VALUES (1, 'secret command');
        INSERT INTO auth_kv VALUES ('kirocli:odic:token', 'tok1'), ('kirocli:odic:device-registration', 'reg1');
        INSERT INTO state VALUES ('auth.idc.region', 'us-east-1'), ('auth.idc.start-url', 'https://x'),
            ('api.codewhisperer.profile', 'p'), ('telemetryUserId', 'u');
        INSERT INTO conversations VALUES ('/home/u/wt', 'host chat');
        INSERT INTO conversations_v2 VALUES ('/home/u/wt', 'c1', 'host chat v2', 0, 0);
        INSERT INTO pinned_bin_versions VALUES ('2.33.1', 0);
    """)
    c.commit()
    c.close()


class SyncAuthTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.host = self.dir / "host.sqlite3"
        self.sbxd = self.dir / "sbxd/data.sqlite3"
        make_host_db(self.host)

    def rows(self, table):
        c = sqlite3.connect(self.sbxd)
        try:
            return sorted(c.execute(f"select * from {table}").fetchall())
        finally:
            c.close()

    def test_fresh_copy_has_auth_and_schema_but_no_conversations(self):
        self.assertTrue(kiro.sync_auth(self.host, self.sbxd))
        self.assertEqual(oct(self.sbxd.stat().st_mode & 0o777), "0o600")
        self.assertEqual(self.rows("auth_kv"), [("kirocli:odic:device-registration", "reg1"), ("kirocli:odic:token", "tok1")])
        self.assertEqual(self.rows("state"), [("api.codewhisperer.profile", "p"), ("auth.idc.region", "us-east-1"),
                                              ("auth.idc.start-url", "https://x")])
        self.assertEqual(len(self.rows("migrations")), 2)
        for table in ("conversations", "conversations_v2", "history", "pinned_bin_versions"):
            self.assertEqual(self.rows(table), [], table)          # 表はあるが、行はコピーしない
        self.assertNotIn(b"host chat", self.sbxd.read_bytes())
        self.assertNotIn(b"secret command", self.sbxd.read_bytes())

    def test_host_file_is_not_modified(self):
        before = self.host.read_bytes()
        kiro.sync_auth(self.host, self.sbxd)
        self.assertEqual(self.host.read_bytes(), before)

    def test_resync_replaces_auth_and_keeps_sbxd_conversations(self):
        kiro.sync_auth(self.host, self.sbxd)
        c = sqlite3.connect(self.sbxd)
        c.execute("insert into conversations values ('/w', 'sandbox chat')")
        c.execute("insert into auth_kv values ('kirocli:stale', 'x')")
        c.commit()
        c.close()
        h = sqlite3.connect(self.host)
        h.execute("update auth_kv set value = 'tok2' where key = 'kirocli:odic:token'")
        h.commit()
        h.close()
        self.assertTrue(kiro.sync_auth(self.host, self.sbxd))
        self.assertIn(("kirocli:odic:token", "tok2"), self.rows("auth_kv"))
        self.assertNotIn(("kirocli:stale", "x"), self.rows("auth_kv"))
        self.assertEqual(self.rows("conversations"), [("/w", "sandbox chat")])

    def test_no_host_auth(self):
        self.assertFalse(kiro.sync_auth(self.dir / "none.sqlite3", self.sbxd))
        h = sqlite3.connect(self.host)
        h.execute("delete from auth_kv")
        h.commit()
        h.close()
        self.assertFalse(kiro.sync_auth(self.host, self.sbxd))
        self.assertFalse(self.sbxd.exists())

    def test_broken_host_db(self):
        bad = self.dir / "bad.sqlite3"
        bad.write_text("not a db")
        with self.assertRaises(SbxdError):
            kiro.sync_auth(bad, self.sbxd)


class AgentConfigTest(unittest.TestCase):
    def test_default_and_settings(self):
        self.assertIs(agents.get(None), kiro)
        c = parse_config({"agent": {"name": "kiro", "host_data": "~/Library/Application Support/kiro-cli"}})
        self.assertEqual((c.agent_name, c.agent_settings), ("kiro", {"host_data": "~/Library/Application Support/kiro-cli"}))
        self.assertEqual(kiro.host_data_dir(c.agent_settings, Path("/Users/u")),
                         Path("/Users/u/Library/Application Support/kiro-cli"))
        self.assertEqual(kiro.host_data_dir({}, Path("/home/u")), kiro.default_host_data(Path("/home/u")))

    def test_invalid(self):
        for bad in ({"agent": {"name": "nope"}}, {"agent": {"zzz": 1}}, {"agent": {"host_data": "rel"}},
                    {"agent": {"name": 1}}, {"agent": 1},
                    {"agent": {"kiro_agent": ""}}, {"agent": {"kiro_agent": "a b"}}, {"agent": {"kiro_agent": "../x"}},
                    {"agent": {"kiro_agent": 1}},
                    {"agent": {"ro": "steering"}}, {"agent": {"ro": [""]}}, {"agent": {"ro": [1]}},
                    {"agent": {"ro": ["/etc"]}}, {"agent": {"ro": ["../x"]}},
                    {"agent": {"ro_optional": "x"}}, {"agent": {"ro_optional": ["a/../../b"]}}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)

    def test_new_settings(self):
        c = parse_config({"agent": {"kiro_agent": "other", "ro": ["steering"], "ro_optional": ["agents/other.json"]}})
        self.assertEqual(c.agent_settings, {"kiro_agent": "other", "ro": ["steering"], "ro_optional": ["agents/other.json"]})
        self.assertEqual(kiro.ro_items(c.agent_settings), ("steering",))
        self.assertEqual(kiro.ro_optional_items({"kiro_agent": "other"}),
                         ("vendor_skills", "agents/other.json", "settings/kiro_cli_theme.json"))
        self.assertEqual(kiro.ro_items({}), ("steering", "skills"))

    def test_command(self):
        self.assertEqual(kiro.command({}, ["hi"]), ["kiro-cli", "chat", "--agent", "sandbox-d", "hi"])


class HomeTest(unittest.TestCase):
    def test_container_home_is_host_home_tmpfs(self):
        with tempfile.TemporaryDirectory() as d:
            a = build_run_args([d], Config(), Path("/home/u"), {}, 1000, 1000)
        self.assertIn("HOME=/home/u", pairs(a, "--env"))
        self.assertIn("/home/u:uid=1000,gid=1000,mode=0700", pairs(a, "--tmpfs"))


if __name__ == "__main__":
    unittest.main()
