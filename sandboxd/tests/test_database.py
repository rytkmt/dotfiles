import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import database  # noqa: E402
from sandboxd.config import DbConfig, SbxdError, parse_config  # noqa: E402


def pairs(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


class DbConfigTest(unittest.TestCase):
    def test_defaults_and_none(self):
        self.assertIsNone(parse_config({}).db)
        db = parse_config({"db": {}}).db
        self.assertEqual((db.host, db.pg_port, db.redis_port, db.database_prefix, db.slot_min, db.slot_max),
                         ("host.docker.internal", 5432, 6379, "test_db", 91, 99))

    def test_full(self):
        db = parse_config({"db": {"host": "db.internal", "pg_port": 15432, "database_prefix": "app_test",
                                  "slot_min": 91, "slot_max": 95, "settings_files": ["config/settings/test.local.yml"]}}).db
        self.assertEqual((db.host, db.pg_port, db.slot_max, db.settings_files),
                         ("db.internal", 15432, 95, ["config/settings/test.local.yml"]))

    def test_invalid(self):
        for bad in ({"zzz": 1}, {"host": "a b"}, {"pg_port": 0}, {"pg_port": "5432"}, {"pg_port": True},
                    {"database_prefix": "Bad-Prefix"}, {"slot_min": 99, "slot_max": 91},
                    {"settings_files": ["/etc/passwd"]}, {"settings_files": ["../x.yml"]}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config({"db": bad})


class CredentialsTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def write(self, name, text, mode=0o600):
        p = self.dir / name
        p.write_text(text)
        os.chmod(p, mode)
        return p

    def test_load(self):
        p = self.write("db.toml", 'user = "sbx"\npassword = "pw"\n')
        self.assertEqual(database.load_credentials(p), ("sbx", "pw"))

    def test_permissions(self):
        p = self.write("db.toml", 'user = "sbx"\npassword = "pw"\n', 0o644)
        with self.assertRaisesRegex(SbxdError, "権限"):
            database.load_credentials(p)

    def test_invalid(self):
        for text in ('user = "sbx"\n', 'user = ""\npassword = "x"\n', 'user = "A;drop"\npassword = "x"\n', "[x"):
            with self.subTest(text=text), self.assertRaises(SbxdError):
                database.load_credentials(self.write("bad.toml", text))

    def test_error_does_not_leak_password(self):
        p = self.write("db.toml", 'user = "A;drop"\npassword = "topsecret"\n')
        with self.assertRaises(SbxdError) as cm:
            database.load_credentials(p)
        self.assertNotIn("topsecret", str(cm.exception))

    def test_copy_once_from_legacy_with_0600(self):
        legacy = self.write("legacy.toml", 'user = "sbx"\npassword = "pw"\n')
        target = self.dir / "new" / "db.toml"
        path = database.ensure_credentials(target, legacy)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        legacy.write_text('user = "other"\npassword = "x"\n')
        self.assertEqual(database.load_credentials(database.ensure_credentials(target, legacy)), ("sbx", "pw"))

    def test_missing_both(self):
        with self.assertRaises(SbxdError):
            database.ensure_credentials(self.dir / "a.toml", self.dir / "b.toml")


class PatchSettingsTest(unittest.TestCase):
    def test_replaces_existing(self):
        out = database.patch_settings_yaml("db:\n  host: 127.0.0.1\n  user: postgres\n  password: root\nredis:\n  a: 1\n",
                                           "sbx", 'p"w')
        self.assertEqual(out, 'db:\n  host: 127.0.0.1\n  user: "sbx"\n  password: "p\\"w"\nredis:\n  a: 1\n')

    def test_adds_missing(self):
        out = database.patch_settings_yaml("db:\n  host: h\nother: 1\n", "sbx", "pw")
        self.assertIn('  user: "sbx"\n', out)
        self.assertIn('  password: "pw"\n', out)
        self.assertIn("other: 1", out)

    def test_no_db_block(self):
        for text in ("redis:\n  a: 1\n", "db:\n"):
            with self.subTest(text=text), self.assertRaises(SbxdError):
                database.patch_settings_yaml(text, "u", "p")


class TargetsAndOverridesTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(os.path.realpath(d.name))
        (self.root / "wt/config").mkdir(parents=True)
        (self.root / "wt/config/test.yml").write_text("db:\n  user: postgres\n  password: root\n")

    def test_find_targets_resolves_links(self):
        real = self.root / "shared.yml"
        real.write_text("db:\n  user: a\n")
        os.symlink(real, self.root / "wt/config/link.yml")
        got = database.find_targets([self.root / "wt"], ["config/test.yml", "config/link.yml"])
        self.assertEqual(got, [self.root / "wt/config/test.yml", real])

    def test_find_targets_none(self):
        with self.assertRaises(SbxdError):
            database.find_targets([self.root / "wt"], ["config/none.yml"])

    def test_write_overrides_and_mount_args(self):
        run = self.root / "run"
        run.mkdir()
        targets = database.find_targets([self.root / "wt"], ["config/test.yml"])
        database.write_overrides(run, targets, "sbx", "hunter2")
        f = run / "db0.yml"
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertIn('user: "sbx"', f.read_text())
        self.assertIn("root", (self.root / "wt/config/test.yml").read_text())      # 元のファイルは変えない
        args = database.override_mount_args(run, targets)
        self.assertEqual(pairs(args, "-v"), [f"{f}:{targets[0]}:ro"])
        self.assertNotIn("hunter2", " ".join(args))


class RelayArgsTest(unittest.TestCase):
    def setUp(self):
        self.db = DbConfig(host="host.docker.internal", pg_port=5432, redis_port=6379)

    def test_relay_container(self):
        a = database.relay_run_args("sbxd-ab", "ab", "sbxd:x", self.db, "sbx", 1000, 1001)
        self.assertEqual(pairs(a, "--network"), ["sbxd-ab"])
        self.assertEqual(pairs(a, "--add-host"), ["host.docker.internal:host-gateway"])
        self.assertEqual(pairs(a, "--cap-drop"), ["ALL"])
        self.assertIn("--read-only", a)
        self.assertEqual(pairs(a, "--pg-user"), ["sbx"])
        dbs = pairs(a, "--pg-database")
        self.assertEqual(dbs, [f"test_db{n}" for n in range(91, 100)] + ["postgres"])
        self.assertIn("pg:tcp:0.0.0.0:5432=host.docker.internal:5432", a)
        self.assertIn("tcp:0.0.0.0:6379=host.docker.internal:6379", a)
        self.assertNotIn("--publish", a)

    def test_sandbox_args_have_no_secrets(self):
        a = database.sandbox_args("ab", self.db, "/w/rx_1__feat x", Path("/s/slotlock"))
        env = pairs(a, "--env")
        self.assertIn("SBXD_FORWARDS=5432=sbxd-relay-ab:5432,6379=sbxd-relay-ab:6379", env)
        self.assertIn("SLOTLOCK_DB=/s/slotlock/slotlock.db", env)
        self.assertIn("SLOTLOCK_KEY=sbxd-rx_1__feat_x", env)
        self.assertIn("PSPE_MIN_SLOT=91", env)
        self.assertIn("PSPE_MAX_SLOTS=99", env)
        self.assertIn("/s/slotlock:/s/slotlock:rw", pairs(a, "-v"))


class ForwarderTest(unittest.IsolatedAsyncioTestCase):
    async def test_forwards_to_target(self):
        import asyncio
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("sbxd_relay", str(Path(__file__).resolve().parents[1] / "shims/sbxd-relay"))
        spec = importlib.util.spec_from_loader("sbxd_relay", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)

        async def echo(reader, writer):
            writer.write(await reader.read(10))
            await writer.drain()
            writer.close()

        target = await asyncio.start_server(echo, "127.0.0.1", 0)
        port = target.sockets[0].getsockname()[1]
        servers = await mod.start_relays([f"0=127.0.0.1:{port}"])
        try:
            r, w = await asyncio.open_connection("127.0.0.1", servers[0].sockets[0].getsockname()[1])
            w.write(b"ping")
            await w.drain()
            self.assertEqual(await asyncio.wait_for(r.read(4), 5), b"ping")
            w.close()
        finally:
            for s in (*servers, target):
                s.close()
                await s.wait_closed()

    def test_parse_spec(self):
        import importlib.machinery
        import importlib.util
        loader = importlib.machinery.SourceFileLoader("sbxd_relay2", str(Path(__file__).resolve().parents[1] / "shims/sbxd-relay"))
        spec = importlib.util.spec_from_loader("sbxd_relay2", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        self.assertEqual(mod.parse_spec("5432=sbxd-relay-ab:5432"), (5432, "sbxd-relay-ab", 5432))
        for bad in ("5432", "x=h:1", "1=h", "1=:1", "1=h:x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                mod.parse_spec(bad)


if __name__ == "__main__":
    unittest.main()
