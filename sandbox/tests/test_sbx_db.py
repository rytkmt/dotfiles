import argparse
import asyncio
import os
import socket
import stat
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from test_sbx import has_seq, sbx, seq_index  # noqa: E402

SAMPLE = """db:
  host: localhost
  port: 5432
  user: postgres
  password: Super-Secret-0
redis:
  host: 127.0.0.1
  port: 6379
  user: do-not-touch
aws:
  s3:
    secret_key: do-not-touch
"""


class PatchSettingsYamlTest(unittest.TestCase):
    def test_replaces_user_and_password_only(self):
        out = sbx.patch_settings_yaml(SAMPLE, "sbx", "pw123")
        self.assertIn('  user: "sbx"\n', out)
        self.assertIn('  password: "pw123"\n', out)
        self.assertNotIn("Super-Secret-0", out)
        self.assertNotIn("postgres", out)
        self.assertIn("  user: do-not-touch\n", out)          # 他のブロックの user は変えない
        self.assertIn("    secret_key: do-not-touch\n", out)
        self.assertEqual(out.count("\n"), SAMPLE.count("\n"))

    def test_other_lines_are_unchanged(self):
        out = sbx.patch_settings_yaml(SAMPLE, "u", "p")
        keep = [l for l in SAMPLE.splitlines() if "user: postgres" not in l and "password:" not in l]
        for line in keep:
            self.assertIn(line, out.splitlines())

    def test_missing_keys_are_added_at_the_end_of_the_block(self):
        text = "db:\n  host: localhost\n  port: 5432\nredis:\n  host: x\n"
        out = sbx.patch_settings_yaml(text, "sbx", "pw")
        self.assertEqual(out, 'db:\n  host: localhost\n  port: 5432\n  user: "sbx"\n  password: "pw"\nredis:\n  host: x\n')

    def test_values_with_trailing_comments_and_duplicates_are_all_replaced(self):
        text = "db:\n  user: a  # comment\n  password: b\n  user: c\n"
        out = sbx.patch_settings_yaml(text, "sbx", "pw")
        self.assertEqual(out.count('user: "sbx"'), 2)
        self.assertNotIn("comment", out)
        self.assertNotIn(": b", out)

    def test_four_space_indent_and_comments_inside_the_block(self):
        text = "db:\n    # コメント\n    host: h\n    user: x\n    password: y\n\n# 次のブロック\nnext: 1\n"
        out = sbx.patch_settings_yaml(text, "sbx", "pw")
        self.assertIn('    user: "sbx"\n', out)
        self.assertIn('    password: "pw"\n', out)
        self.assertIn("# 次のブロック\nnext: 1\n", out)

    def test_nested_user_keys_deeper_than_the_block_indent_are_untouched(self):
        text = "db:\n  host: h\n  replica:\n    user: keep\n  user: x\n  password: y\n"
        out = sbx.patch_settings_yaml(text, "sbx", "pw")
        self.assertIn("    user: keep\n", out)
        self.assertIn('  user: "sbx"\n', out)

    def test_special_characters_are_quoted_safely(self):
        out = sbx.patch_settings_yaml("db:\n  user: a\n  password: b\n", "sbx", 'p"w\\#: x')
        self.assertIn('password: "p\\"w\\\\#: x"', out)

    def test_crlf_is_preserved(self):
        out = sbx.patch_settings_yaml("db:\r\n  user: a\r\n  password: b\r\n", "sbx", "pw")
        self.assertEqual(out, 'db:\r\n  user: "sbx"\r\n  password: "pw"\r\n')

    def test_unexpected_shapes_fail_closed(self):
        for text in ("redis:\n  host: x\n", "db:\nredis:\n  host: x\n", "  db:\n    user: a\n", ""):
            with self.assertRaises(sbx.SbxError, msg=repr(text)):
                sbx.patch_settings_yaml(text, "sbx", "pw")


class DbCredentialsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "db.toml"

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, text, mode=0o600):
        self.path.write_text(text, encoding="utf-8")
        self.path.chmod(mode)

    def test_valid(self):
        self._write('user = "sbx"\npassword = "abc"\n')
        self.assertEqual(sbx.load_db_credentials(self.path), ("sbx", "abc"))

    def test_missing_file_mentions_the_ansible_role(self):
        with self.assertRaises(sbx.SbxError) as cm:
            sbx.load_db_credentials(self.path)
        self.assertIn("sandbox_db", str(cm.exception))

    def test_loose_permissions_are_rejected_without_leaking_the_value(self):
        self._write('user = "sbx"\npassword = "TOPSECRET"\n', 0o644)
        with self.assertRaises(sbx.SbxError) as cm:
            sbx.load_db_credentials(self.path)
        self.assertNotIn("TOPSECRET", str(cm.exception))

    def test_invalid_contents(self):
        for text in ('user = "sbx"\n', 'user = 1\npassword = "x"\n', 'user = ""\npassword = "x"\n', "not toml ["):
            self._write(text)
            with self.assertRaises(sbx.SbxError, msg=text):
                sbx.load_db_credentials(self.path)

    def test_path_can_come_from_the_environment(self):
        self._write('user = "u"\npassword = "p"\n')
        with mock.patch.dict(os.environ, {"SBX_DB_CREDENTIALS": str(self.path)}):
            self.assertEqual(sbx.load_db_credentials(), ("u", "p"))


class DbProfileTest(unittest.TestCase):
    def test_db_section_with_defaults(self):
        p = sbx.parse_profile({"db": {"settings_files": ["config/settings/test.local.yml"]}})
        self.assertEqual((p.db.slot_min, p.db.slot_max, p.db.pg_port, p.db.redis_port), (91, 99, 5432, 6379))
        self.assertEqual(p.db.settings_files, ["config/settings/test.local.yml"])

    def test_no_db_section_means_no_db(self):
        self.assertIsNone(sbx.parse_profile({}).db)

    def test_overrides(self):
        p = sbx.parse_profile({"db": {"settings_files": ["a.yml"], "slot_min": 10, "slot_max": 12, "pg_port": 5433}})
        self.assertEqual((p.db.slot_min, p.db.slot_max, p.db.pg_port), (10, 12, 5433))

    def test_database_prefix_and_allowed_databases(self):
        p = sbx.parse_profile({"db": {"settings_files": ["a"], "slot_min": 91, "slot_max": 93}})
        self.assertEqual(sbx.allowed_databases(p.db),
                         ["test_db91", "test_db92", "test_db93", "postgres"])
        p = sbx.parse_profile({"db": {"settings_files": ["a"], "slot_min": 5, "slot_max": 5, "database_prefix": "app_test"}})
        self.assertEqual(sbx.allowed_databases(p.db), ["app_test5", "postgres"])

    def test_invalid_database_prefix(self):
        for prefix in ("", "a-b", "1abc", "a b", 5):
            with self.assertRaises(sbx.SbxError, msg=repr(prefix)):
                sbx.parse_profile({"db": {"settings_files": ["a"], "database_prefix": prefix}})

    def test_invalid_db_sections(self):
        bad = [{"db": {}}, {"db": {"settings_files": []}}, {"db": {"settings_files": ["/abs.yml"]}},
               {"db": {"settings_files": ["../x.yml"]}}, {"db": {"settings_files": ["a"], "slot_min": 5, "slot_max": 3}},
               {"db": {"settings_files": ["a"], "pg_port": 0}}, {"db": {"settings_files": ["a"], "pg_port": "5432"}},
               {"db": {"settings_files": ["a"], "slot_min": True}}, {"db": 1}]
        for data in bad:
            with self.assertRaises(sbx.SbxError, msg=str(data)):
                sbx.parse_profile(data)


class DbPlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.dev = self.root / "dev"
        self.dev.mkdir()
        (self.dev / "test.local.yml").write_text(SAMPLE, encoding="utf-8")
        self.wt = self.root / "proj__feat"
        (self.wt / "config" / "settings").mkdir(parents=True)
        (self.wt / "config" / "settings" / "test.local.yml").symlink_to(self.dev / "test.local.yml")
        self.profiles = self.root / "profiles"
        self.profiles.mkdir()
        (self.profiles / "proj.toml").write_text('[db]\nsettings_files = ["config/settings/test.local.yml"]\n', encoding="utf-8")
        self.env = mock.patch.dict(os.environ, {"SBX_PROFILE_DIR": str(self.profiles), "XDG_DATA_HOME": str(self.root / "data")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def _plan(self):
        args = argparse.Namespace(worktrees=[str(self.wt)], profile=None, ro=[], pass_env=[])
        return sbx.build_plan(args, self.home, [])[0]

    def test_plan_has_db_targets_relays_tools_and_slot_dir(self):
        plan = self._plan()
        self.assertEqual(plan.db_targets, [self.dev / "test.local.yml"])
        self.assertEqual(plan.relay_specs, ["18080=/run/sbx/sock/proxy.sock", "5432=/run/sbx/sock/pg.sock", "6379=/run/sbx/sock/redis.sock"])
        self.assertIn((sbx.REPO / "bin" / "pspe", "/run/sbx/bin/pspe"), plan.extra_ro_files)
        self.assertIn((sbx.REPO / "bin" / "sbx", "/run/sbx/bin/sbx"), plan.extra_ro_files)   # sbx show のため、常に
        self.assertIn((sbx.REPO / "bin" / "clipcopy", "/run/sbx/bin/clipcopy"), plan.extra_ro_files)   # ~/.zshrc の pwdcp のため、常に
        self.assertIn((sbx.SHIMS_DIR / "herdr-open-nvim", "/run/sbx/bin/herdr-open-nvim"), plan.extra_ro_files)   # 置き換え
        self.assertIn(self.root / "data" / "sbx" / "slotlock", plan.rw)

    def test_missing_settings_file_is_an_error(self):
        (self.wt / "config" / "settings" / "test.local.yml").unlink()
        with self.assertRaises(sbx.SbxError):
            self._plan()

    def test_bwrap_args_for_db(self):
        plan = self._plan()
        plan.file_overrides.append(("/run/user/1/sbx/x/db0.yml", plan.db_targets[0]))
        args = sbx.bwrap_args(plan.rw, "/run/user/1/sbx/x", ["pspe"], "/h", [], {}, plan=plan)
        i_link = seq_index(args, ["--ro-bind", str(self.dev / "test.local.yml"), str(self.dev / "test.local.yml")])
        i_override = seq_index(args, ["--ro-bind", "/run/user/1/sbx/x/db0.yml", str(self.dev / "test.local.yml")])
        self.assertLess(i_link, i_override)                                   # 差し替えたファイルが、リンク先の上に載る
        self.assertTrue(has_seq(args, ["--ro-bind", str(sbx.REPO / "bin" / "pspe"), "/run/sbx/bin/pspe"]))
        slot = str(self.root / "data" / "sbx" / "slotlock")
        self.assertTrue(has_seq(args, ["--bind", slot, slot]))
        tail = args[args.index("bash", args.index("-c")) :]
        self.assertEqual(tail[1:3], ["3", "/run/sbx/relay.py"])                # 中継の数と、スクリプト
        self.assertEqual(tail[-1], "pspe")

    def test_db_env_and_path_prefix(self):
        plan = self._plan()
        env = sbx.db_env(plan.db, "/data/sbx/slotlock", sbx.slot_key(plan.cwd))
        self.assertEqual(env, {"SLOTLOCK_DB": "/data/sbx/slotlock/slotlock.db", "SLOTLOCK_KEY": "sbx-proj__feat",
                               "PSPE_MIN_SLOT": "91", "PSPE_MAX_SLOTS": "99"})
        full = sbx.sandbox_env({}, "/h", [], extra=env, path_prefix=["/run/sbx/bin"])
        self.assertTrue(full["PATH"].startswith("/run/sbx/bin:"))
        self.assertEqual(full["SLOTLOCK_KEY"], "sbx-proj__feat")

    def test_slot_key_is_sanitized(self):
        self.assertEqual(sbx.slot_key("/w/rx 1/feat:x"), "sbx-feat_x")
        self.assertEqual(sbx.slot_key("/w/a b"), "sbx-a_b")

    def test_find_db_targets_dedupes_and_requires_at_least_one(self):
        wt2 = self.root / "proj__b"
        (wt2 / "config" / "settings").mkdir(parents=True)
        (wt2 / "config" / "settings" / "test.local.yml").symlink_to(self.dev / "test.local.yml")
        found = sbx.find_db_targets([self.wt, wt2], ["config/settings/test.local.yml"])
        self.assertEqual(found, [self.dev / "test.local.yml"])
        with self.assertRaises(sbx.SbxError):
            sbx.find_db_targets([self.wt], ["nope.yml"])


class _FakePg:
    """上流の PostgreSQL の代わり。受け取ったバイト列を記録する。"""

    def __init__(self):
        self.received = []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            data = conn.recv(4096)
            self.received.append(data)
            conn.sendall(b"R-ok")
            conn.close()

    def close(self):
        self.sock.close()


def _startup(user, database="test_db91"):
    body = f"user\0{user}\0database\0{database}\0\0".encode()
    return struct.pack("!II", 8 + len(body), 196608) + body


class OuterProcessesWithDbTest(unittest.TestCase):
    def _talk(self, path, data):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        s.connect(path)
        s.sendall(data)
        try:
            return s.recv(100)
        finally:
            s.close()

    def test_pg_relay_only_lets_the_dedicated_role_through(self):
        pg, redis = _FakePg(), _FakePg()
        try:
            with tempfile.TemporaryDirectory() as d:
                db = sbx.DbConfig(settings_files=["x"], pg_port=pg.port, redis_port=redis.port)
                with sbx.outer_processes(d, "enforce", os.path.join(d, "allow.txt"), "443", os.path.join(d, "log"),
                                         db=db, pg_user="sbx"):
                    self.assertEqual(self._talk(os.path.join(d, "pg.sock"), _startup("sbx")), b"R-ok")
                    self.assertEqual(self._talk(os.path.join(d, "pg.sock"), _startup("postgres")), b"")
                    self.assertEqual(self._talk(os.path.join(d, "pg.sock"), _startup("sbx", "postgres")), b"R-ok")
                    self.assertEqual(self._talk(os.path.join(d, "pg.sock"), _startup("sbx", "development_db")), b"")
                    self.assertEqual(self._talk(os.path.join(d, "redis.sock"), b"PING\r\n"), b"R-ok")
                    for name in ("proxy.sock", "pg.sock", "redis.sock"):
                        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(d, name)).st_mode), 0o600)
                for _ in range(50):                                      # 上流のスレッドが、受信を記録するのを待つ
                    if len(pg.received) >= 2:
                        break
                    time.sleep(0.02)
                time.sleep(0.1)
                self.assertEqual(len(pg.received), 2)                    # 他のロールと、他の DB への接続は、上流に届いていない
                s = socket.socket(socket.AF_UNIX)
                with self.assertRaises(OSError):
                    s.connect(os.path.join(d, "pg.sock"))                # 終了後は、中継も止まっている
                s.close()
        finally:
            pg.close()
            redis.close()


if __name__ == "__main__":
    unittest.main()
