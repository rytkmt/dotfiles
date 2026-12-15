import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd.config import Config, SbxdError, load_config, parse_config  # noqa: E402
from sandboxd.dockerargs import build_run_args, docker_socket_reason  # noqa: E402


def pairs(args, flag):
    return [args[i + 1] for i, a in enumerate(args) if a == flag]


class ConfigTest(unittest.TestCase):
    def test_full(self):
        c = parse_config({"env": {"pass": ["A"], "secrets": ["B_TOKEN"]},
                          "mounts": {"ro": ["~/.zshrc"], "rw": ["~/x"]}})
        self.assertEqual(c, Config(["A"], ["B_TOKEN"], ["~/.zshrc"], ["~/x"]))

    def test_missing_file_is_empty(self):
        self.assertEqual(load_config("/nonexistent/config.toml"), Config())

    def test_invalid(self):
        for data in ({"foo": 1}, {"env": 1}, {"env": {"pass": "A"}}, {"mounts": {"ro": [1]}},
                     {"mounts": {"zzz": []}}):
            with self.subTest(data=data), self.assertRaises(SbxdError):
                parse_config(data)

    def test_bad_toml(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text("[env\n")
            with self.assertRaises(SbxdError):
                load_config(p)

    def test_load(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "c.toml"
            p.write_text('[env]\npass = ["EDITOR"]\n')
            self.assertEqual(load_config(p).pass_env, ["EDITOR"])


class DockerSocketTest(unittest.TestCase):
    def test_rejected(self):
        for p in ("/var/run/docker.sock", "/run/docker.sock", "/run", "/var/run", "/", "/var",
                  "/some/where/docker.sock"):
            with self.subTest(p=p):
                self.assertIsNotNone(docker_socket_reason(p))

    def test_symlink_to_socket_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            link = Path(d) / "innocent"
            os.symlink("/var/run/docker.sock", link)
            self.assertIsNotNone(docker_socket_reason(link))

    def test_allowed(self):
        self.assertIsNone(docker_socket_reason("/home/u/.zshrc"))


class BuildRunArgsTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.wt = os.path.realpath(self._tmp.name)

    def build(self, config=None, **kw):
        return build_run_args([self.wt], config or Config(), Path("/home/u"), kw.pop("environ", {}),
                              1000, 1001, **kw)

    def test_default_hardening(self):
        a = self.build()
        self.assertEqual(pairs(a, "--cap-drop"), ["ALL"])
        self.assertEqual(pairs(a, "--security-opt"), ["no-new-privileges"])
        self.assertIn("--read-only", a)
        self.assertEqual(pairs(a, "--pids-limit"), ["512"])
        self.assertEqual(pairs(a, "--user"), ["1000:1001"])
        self.assertIn("--rm", a)
        self.assertNotIn("--privileged", a)
        self.assertIn("LANG=C.UTF-8", pairs(a, "--env"))

    def test_worktree_bound_rw_and_workdir(self):
        a = self.build()
        self.assertIn(f"{self.wt}:{self.wt}:rw", pairs(a, "-v"))
        self.assertEqual(pairs(a, "--workdir"), [self.wt])

    def test_config_mounts_expand_home_glob_links_missing_and_denied(self):
        home = Path(self._tmp.name) / "home"
        (home / ".zsh").mkdir(parents=True)
        (home / ".zsh/a.zsh").write_text("")
        (home / ".zsh/b.zsh").write_text("")
        (home / "real.conf").write_text("")
        os.symlink(home / "real.conf", home / ".zshrc")
        (home / "out").mkdir()
        (home / ".ssh").mkdir()
        (home / ".kiro/outputs").mkdir(parents=True)
        warnings = []
        a = build_run_args([self.wt], Config(ro=["~/.zshrc", "~/.zsh/*.zsh", "~/none"], rw=["~/out", "~/.kiro/outputs"]),
                           home, {}, 1000, 1001, warn=warnings.append)
        v = pairs(a, "-v")
        self.assertIn(f"{home}/real.conf:{home}/.zshrc:ro", v)          # リンクは実体を見せる
        self.assertIn(f"{home}/.zsh/a.zsh:{home}/.zsh/a.zsh:ro", v)
        self.assertIn(f"{home}/.zsh/b.zsh:{home}/.zsh/b.zsh:ro", v)
        self.assertIn(f"{home}/out:{home}/out:rw", v)
        self.assertIn(f"{home}/.kiro/outputs:{home}/.kiro/outputs:rw", v)  # ~/.kiro の中の例外
        self.assertFalse([x for x in v if "/none" in x])
        self.assertTrue(any("~/none" in w for w in warnings))
        for bad in (Config(ro=["~/.ssh"]), Config(rw=["~/.kiro"]), Config(ro=["~"])):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                build_run_args([self.wt], bad, home, {}, 1, 1)

    def test_terminal_env_is_always_passed_when_set(self):
        a = self.build(environ={"TERM": "xterm-256color", "COLORTERM": "truecolor", "TZ": "Asia/Tokyo", "USER": "u",
                                "LOGNAME": "u", "SECRET_THING": "x", "LANG": "ja_JP.UTF-8"})
        env = pairs(a, "--env")
        for want in ("TERM=xterm-256color", "COLORTERM=truecolor", "TZ=Asia/Tokyo", "USER=u", "LOGNAME=u"):
            self.assertIn(want, env)
        self.assertNotIn("SECRET_THING=x", env)
        self.assertIn("LANG=C.UTF-8", env)                  # ホストの LANG（コンテナにないロケール）は渡さない
        self.assertFalse([e for e in self.build(environ={}) and pairs(self.build(environ={}), "--env") if e.startswith("TERM=")])

    def test_pass_env_only_when_set(self):
        a = self.build(Config(pass_env=["EDITOR", "UNSET"]), environ={"EDITOR": "nvim"})
        self.assertIn("EDITOR=nvim", pairs(a, "--env"))
        self.assertFalse([e for e in pairs(a, "--env") if e.startswith("UNSET")])

    def test_secret_values_not_in_args(self):
        a = self.build(Config(secret_env=["TOKEN"]), environ={"TOKEN": "s3cret"})
        self.assertFalse([x for x in a if "s3cret" in x])

    def test_docker_socket_bind_refused(self):
        for cfg in (Config(rw=["/var/run/docker.sock"]), Config(ro=["/run"])):
            with self.subTest(cfg=cfg), self.assertRaises(SbxdError):
                self.build(cfg)

    def test_no_worktree_or_missing_dir(self):
        with self.assertRaises(SbxdError):
            build_run_args([], Config(), Path("/home/u"), {}, 1, 1)
        with self.assertRaises(SbxdError):
            build_run_args(["/nonexistent/wt"], Config(), Path("/home/u"), {}, 1, 1)

    def test_command_after_image(self):
        a = self.build(command=["echo", "hi"])
        self.assertEqual(a[-3:], ["sbxd:latest", "echo", "hi"][-3:])


class HomeIntermediateTest(unittest.TestCase):
    def tmpfs(self, binds, home="/home/u"):
        from sandboxd.dockerargs import home_intermediate_tmpfs
        args = [x for b in binds for x in ("-v", b)]
        return [a.split(":")[0] for a in pairs(home_intermediate_tmpfs(args, Path(home), 1000, 1001), "--tmpfs")]

    def test_intermediate_dirs_become_user_tmpfs(self):
        got = self.tmpfs(["/s/kiro-cli:/home/u/.local/share/kiro-cli:rw", "/w:/home/u/workspace/rx_1:rw"])
        self.assertEqual(got, ["/home/u/.local", "/home/u/.local/share", "/home/u/workspace"])

    def test_dirs_inside_other_mounts_are_left_alone(self):
        got = self.tmpfs(["/s/kiro:/home/u/.kiro:rw", "/p/steering:/home/u/.kiro/steering:ro",
                          "/t.json:/home/u/.kiro/settings/theme.json:ro"])
        self.assertEqual(got, [])

    def test_outside_home_and_direct_children_ignored(self):
        self.assertEqual(self.tmpfs(["/a:/opt/sbxd/bundle:rw", "/z:/home/u/.zshrc:ro", "vol:/opt/x:rw"]), [])

    def test_mount_flag_destinations_count(self):
        from sandboxd.dockerargs import mount_destinations
        self.assertEqual(mount_destinations(["--mount", "type=tmpfs,destination=/home/u/a/b,readonly", "-v", "/x:/y:ro"]),
                         ["/home/u/a/b", "/y"])

    def test_build_run_args_includes_them(self):
        with tempfile.TemporaryDirectory() as d:
            a = build_run_args([d], Config(), Path("/home/u"), {}, 1000, 1001,
                               extra=["-v", "/s:/home/u/.local/share/kiro-cli:rw"])
        self.assertIn("/home/u/.local:uid=1000,gid=1001,mode=0700", pairs(a, "--tmpfs"))
        self.assertLess(a.index("/home/u/.local:uid=1000,gid=1001,mode=0700"), a.index("--workdir"))


class NestedMountPointTest(unittest.TestCase):
    def test_creates_points_inside_other_binds_as_user(self):
        from sandboxd.dockerargs import prepare_nested_mount_points
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "kiro").mkdir()
            (d / "outputs").mkdir()
            (d / "theme.json").write_text("{}")
            args = ["-v", f"{d}/kiro:/home/u/.kiro:rw", "-v", f"{d}/outputs:/home/u/.kiro/outputs:rw",
                    "-v", f"{d}/theme.json:/home/u/.kiro/settings/theme.json:ro", "-v", f"{d}/outputs:/home/u/other:rw",
                    "-v", "vol:/home/u/.kiro/vol:rw"]
            created = prepare_nested_mount_points(args)
            self.assertEqual(created, [d / "kiro/outputs", d / "kiro/settings/theme.json"])
            self.assertTrue((d / "kiro/outputs").is_dir())
            self.assertTrue((d / "kiro/settings/theme.json").is_file())
            self.assertEqual(prepare_nested_mount_points(args), [])        # 2回目は何もしない


class ExposeTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = Path(os.path.realpath(d.name))
        (self.home / "bin").mkdir()
        for n in ("pspe", "real-tool"):
            (self.home / "bin" / n).write_text("#!/bin/sh\n")
            (self.home / "bin" / n).chmod(0o755)
        os.symlink(self.home / "bin/real-tool", self.home / "bin/linked")
        self.warnings = []

    def args(self, bins, path=None):
        from unittest import mock
        from sandboxd import cli
        with mock.patch.dict(os.environ, {"PATH": str(path or self.home / "bin")}):
            return pairs(cli.expose_args(bins, self.home, self.warnings.append), "-v")

    def test_paths_names_links_and_missing(self):
        v = self.args(["~/bin/pspe", "real-tool", f"{self.home}/bin/linked", "~/bin/none", "no-such-cmd"])
        self.assertEqual(v, [f"{self.home}/bin/pspe:/opt/sbxd/bin/pspe:ro",
                             f"{self.home}/bin/real-tool:/opt/sbxd/bin/real-tool:ro",
                             f"{self.home}/bin/real-tool:/opt/sbxd/bin/linked:ro"])
        self.assertEqual(len(self.warnings), 2)

    def test_same_name_uses_the_first(self):
        v = self.args(["~/bin/pspe", "pspe"])
        self.assertEqual(v, [f"{self.home}/bin/pspe:/opt/sbxd/bin/pspe:ro"])

    def test_files_inside_denied_places_are_refused(self):
        sock = self.home / "docker.sock"                 # 名前が docker.sock のものは、ソケットとして拒否する
        sock.write_text("")
        with self.assertRaises(SbxdError):
            self.args([str(sock)])

    def test_config_and_profile(self):
        from sandboxd import profiles
        c = parse_config({"expose": {"bins": ["~/bin/pspe", "slotlock"]}})
        self.assertEqual(c.expose_bins, ["~/bin/pspe", "slotlock"])
        for bad in ({"expose": {"bins": ["rel/path"]}}, {"expose": {"bins": "x"}}, {"expose": {"x": []}}):
            with self.subTest(bad=bad), self.assertRaises(SbxdError):
                parse_config(bad)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "app.toml").write_text('[expose]\nbins = ["slotlock", "~/bin/app-tool"]\n')
            merged, _, _ = profiles.apply_profiles(c, profiles.resolve_profiles(["/w/app__x"], None, d))
        self.assertEqual(merged.expose_bins, ["~/bin/pspe", "slotlock", "~/bin/app-tool"])


class ExposeShimsTest(unittest.TestCase):
    def test_dirs_are_mounted_and_put_on_path_in_order(self):
        from sandboxd import cli
        with tempfile.TemporaryDirectory() as d:
            home = Path(os.path.realpath(d))
            (home / "a").mkdir()
            (home / "b").mkdir()
            warnings = []
            args, paths = cli.expose_shims_args(["~/a", "~/none", str(home / "b")], home, warnings.append)
        self.assertEqual(pairs(args, "-v"), [f"{home}/a:/opt/sbxd/ext-shims/0:ro", f"{home}/b:/opt/sbxd/ext-shims/2:ro"])
        self.assertEqual(paths, ["/opt/sbxd/ext-shims/0", "/opt/sbxd/ext-shims/2"])
        self.assertEqual(len(warnings), 1)

    def test_config(self):
        self.assertEqual(parse_config({"expose": {"shims": ["~/x"]}}).expose_shims, ["~/x"])
        with self.assertRaises(SbxdError):
            parse_config({"expose": {"shims": ["rel"]}})
        from sandboxd import profiles
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "app.toml").write_text('[expose]\nshims = ["~/x"]\n')       # プロファイルには書けない（全体の設定だけ）
            with self.assertRaises(SbxdError):
                profiles.load_profile("app", d)


class PathEnvTest(unittest.TestCase):
    def test_order(self):
        from sandboxd.dockerargs import path_env
        self.assertTrue(path_env("/x/bin").startswith("/opt/sbxd/shims:/x/bin:/usr/local/sbin:"))
        self.assertTrue(path_env().startswith("/opt/sbxd/shims:/usr/local/sbin:"))


class CliTest(unittest.TestCase):
    def test_dry_run(self):
        import subprocess
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "allowlist.txt").write_text("example.com\n")
            env = {**os.environ, "SBXD_CONFIG": str(Path(d) / "none.toml"), "SBXD_CONFIG_DIR": d}
            r = subprocess.run([sys.executable, str(root / "bin" / "sbxd"), "-w", d, "--dry-run"],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(r.stdout.startswith("docker network create --internal "))
            self.assertEqual(len(r.stdout.strip().splitlines()), 4)     # network create / proxy run / network connect / 本体
            self.assertIn("--cap-drop ALL", r.stdout)
            self.assertIn("docker network create --internal", r.stdout)
            self.assertNotIn("/opt/sbxd/bin/clipcopy", r.stdout)         # 設定に書かなければ、ホストのコマンドは見せない
            self.assertRegex(r.stdout, r"PATH=/opt/sbxd/shims:(?:[^ ]*:)?/opt/sbxd/bin:")

    def test_docker_socket_refused(self):
        import subprocess
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "c.toml"
            cfg.write_text('[mounts]\nrw = ["/var/run/docker.sock"]\n')
            (Path(d) / "allowlist.txt").write_text("example.com\n")
            env = {**os.environ, "SBXD_CONFIG": str(cfg), "SBXD_CONFIG_DIR": d}
            r = subprocess.run([sys.executable, str(root / "bin" / "sbxd"), "-w", d, "--dry-run"],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 2)
            self.assertIn("docker", r.stderr)


if __name__ == "__main__":
    unittest.main()
