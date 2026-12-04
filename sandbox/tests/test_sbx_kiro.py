import json
import os
import shlex
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_sbx import has_seq, sbx, seq_index  # noqa: E402


class KiroFixture(unittest.TestCase):
    """仮のホームに、Kiro のデータと設定を用意する。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        data = self.home / ".local/share/kiro-cli"
        data.mkdir(parents=True)
        for name in ("bun", "bun.sha256", "node", "tui.js", "bunfig.toml", "data.sqlite3", "feed.json"):
            (data / name).write_text("x")
        (data / "kas").mkdir()
        (data / "run").mkdir()
        (data / "knowledge_bases").mkdir()
        self.private = self.root / "private" / "kiro"
        (self.private / "agents").mkdir(parents=True)
        (self.private / "agents" / "sandbox.json").write_text("{}")
        (self.private / "steering").mkdir()
        (self.private / "skills").mkdir()
        agents = self.home / ".kiro" / "agents"
        agents.mkdir(parents=True)
        (agents / "sandbox.json").symlink_to(self.private / "agents" / "sandbox.json")
        (self.home / ".kiro" / "steering").symlink_to(self.private / "steering")
        (self.home / ".kiro" / "skills").symlink_to(self.private / "skills")
        self.data = data
        self.state = self.root / "state"

    def tearDown(self):
        self.tmp.cleanup()

    def _plan(self):
        return sbx.plan_kiro(sbx.MountPlan(cwd=Path("/w"), rw=[Path("/w")]), self.home, self.state)


class PlanKiroTest(KiroFixture):
    def test_theme_is_shown_read_only_only_when_present(self):
        dests = [str(d) for _, d in self._plan().extra_ro_files]
        self.assertNotIn(str(self.home / ".kiro/settings/kiro_cli_theme.json"), dests)
        self.assertFalse(any("kiro_cli_theme" in w for w in self._plan().warnings))   # なくても警告しない
        settings = self.home / ".kiro" / "settings"
        settings.mkdir(parents=True)
        (self.private / "settings").mkdir()
        (self.private / "settings" / "kiro_cli_theme.json").write_text('{"promptPreset": "x"}')
        (settings / "kiro_cli_theme.json").symlink_to(self.private / "settings" / "kiro_cli_theme.json")
        (settings / "cli.json").write_text("{}")
        pairs = dict((str(dest), src) for src, dest in self._plan().extra_ro_files)
        self.assertEqual(pairs[str(settings / "kiro_cli_theme.json")], self.private / "settings" / "kiro_cli_theme.json")
        self.assertNotIn(str(settings / "cli.json"), pairs)                             # ほかの設定は見せない

    def test_auth_data_is_shared_but_executables_are_read_only(self):
        plan = self._plan()
        self.assertIn(self.data, plan.rw)
        names = {p.name for p in plan.ro_overlays}
        self.assertEqual(names, {"bun", "bun.sha256", "node", "tui.js", "kas", "run"})
        self.assertNotIn("data.sqlite3", names)          # 認証は、書き込み可のまま
        self.assertNotIn("feed.json", names)
        self.assertNotIn("bunfig.toml", names)            # bunfig.toml は、複製を重ねる

    def test_bunfig_is_replaced_by_a_per_run_copy(self):
        plan = self._plan()
        self.assertEqual(plan.scratch_files, [self.data / "bunfig.toml"])

    def test_agent_steering_and_skills_are_shown_read_only_as_real_paths(self):
        plan = self._plan()
        pairs = dict((str(dest), src) for src, dest in plan.extra_ro_files)
        self.assertEqual(pairs[str(self.home / ".kiro/agents/sandbox.json")], self.private / "agents" / "sandbox.json")
        self.assertEqual(pairs[str(self.home / ".kiro/steering")], self.private / "steering")
        self.assertEqual(pairs[str(self.home / ".kiro/skills")], self.private / "skills")

    def test_mcp_settings_hooks_and_host_sessions_are_not_shown(self):
        plan = self._plan()
        dests = [str(d) for _, d in plan.extra_ro_files] + [str(d) for _, d in plan.rw_pairs]
        for forbidden in ("settings", "mcp.json", "hooks"):
            self.assertFalse(any(forbidden in d for d in dests), forbidden)
        for src, dest in plan.rw_pairs:
            self.assertTrue(str(src).startswith(str(self.state)), "履歴などは、サンドボックス専用のディレクトリに置く")

    def test_state_dirs_are_sandbox_specific_and_created_at_run_time(self):
        plan = self._plan()
        self.assertEqual({d.name for _, d in plan.rw_pairs}, set(sbx.KIRO_STATE_DIRS))
        self.assertEqual({p.name for p in plan.ensure_dirs}, set(sbx.KIRO_STATE_DIRS))
        self.assertFalse(self.state.exists())            # 計画の段階では、何も作らない

    def test_missing_kiro_data_is_an_error(self):
        import shutil
        shutil.rmtree(self.data)
        with self.assertRaises(sbx.SbxError):
            self._plan()

    def test_missing_steering_is_only_a_warning(self):
        (self.home / ".kiro" / "steering").unlink()
        plan = self._plan()
        self.assertTrue(any("steering" in w for w in plan.warnings))
        self.assertTrue(plan.kiro)

    def test_bwrap_order_shared_data_then_pairs_then_read_only_overlays(self):
        plan = self._plan()
        plan.rw_pairs.append(("/run/x/scratch0", self.data / "bunfig.toml"))
        args = sbx.bwrap_args(plan.rw, "/run/x", ["true"], str(self.home), [], {}, plan=plan)
        i_data = seq_index(args, ["--bind", str(self.data), str(self.data)])
        i_pair = seq_index(args, ["--bind", "/run/x/scratch0", str(self.data / "bunfig.toml")])
        i_overlay = seq_index(args, ["--ro-bind", str(self.data / "tui.js"), str(self.data / "tui.js")])
        self.assertTrue(i_data < i_pair and i_data < i_overlay)
        self.assertTrue(has_seq(args, ["--bind", str(self.state / "sessions"), str(self.home / ".kiro/sessions")]))


class TmuxCommandTest(unittest.TestCase):
    def test_without_command_opens_a_single_shell_window(self):
        self.assertEqual(sbx.tmux_command([]),
                         ["tmux", "-S", "/run/sbx/tmux/sock", "-f", "/run/sbx/tmux.conf", "new-session", "-s", "sbx", "-n", "shell"])

    def test_with_command_runs_it_in_the_first_window_and_adds_a_shell_window(self):
        cmd = sbx.tmux_command(["kiro-cli", "chat", "--agent", "sandbox"])
        i = cmd.index("new-session")
        self.assertEqual(cmd[i:i + 5], ["new-session", "-s", "sbx", "-n", "kiro"])
        self.assertEqual(cmd[i + 5:i + 9], ["kiro-cli", "chat", "--agent", "sandbox"])
        self.assertEqual(cmd[-5:], [";", "new-window", "-d", "-n", "shell"])

    def test_kiro_is_always_started_with_the_extra_arguments(self):
        cmd = sbx.kiro_tmux_command(["最初の指示"])
        i = cmd.index("-n")
        self.assertEqual(cmd[i:i + 7], ["-n", "kiro", "kiro-cli", "chat", "--agent", "sandbox", "最初の指示"])
        self.assertEqual(cmd[-5:], [";", "new-window", "-d", "-n", "shell"])
        self.assertEqual(sbx.kiro_tmux_command([])[sbx.kiro_tmux_command([]).index("-n") + 1], "kiro")

    def test_shell_only_when_kiro_is_not_available(self):
        self.assertEqual(sbx.kiro_tmux_command(["x"], kiro_available=False), sbx.tmux_command([]))

    def test_window_name_comes_from_the_command_basename(self):
        cmd = sbx.tmux_command(["/usr/bin/zsh"])
        self.assertEqual(cmd[cmd.index("-n") + 1], "zsh")


class StartTest(KiroFixture):
    def setUp(self):
        super().setUp()
        self.wt = self.root / "proj__feat"
        self.wt.mkdir()
        self.profiles = self.root / "profiles"
        self.profiles.mkdir()
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.home), "SBX_PROFILE_DIR": str(self.profiles),
                                                "XDG_DATA_HOME": str(self.home / ".local/share")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        super().tearDown()

    def test_command_is_optional(self):
        a = sbx.parse_args(["-w", str(self.wt)])
        self.assertEqual((a.worktrees, a.command), ([str(self.wt)], []))
        a = sbx.parse_args(["-w", "-v", str(self.wt), "--", "kiro-cli", "chat"])
        self.assertEqual((a.verbose, a.command), (True, ["kiro-cli", "chat"]))

    def test_command_can_be_required_for_one_shot_runs(self):
        with self.assertRaises(sbx.SbxError):
            sbx.parse_args(["-w", str(self.wt)], command_required=True)

    def test_start_runs_tmux_with_kiro_in_the_first_window(self):
        with mock.patch.object(sbx, "run_sandbox", return_value=0) as m:
            self.assertEqual(sbx.cmd_start(sbx.parse_args(["-w", str(self.wt), "--", "最初の指示"])), 0)
        args, command = m.call_args.args
        self.assertEqual(command[0], "tmux")
        self.assertEqual(command, sbx.kiro_tmux_command(["最初の指示"]))
        self.assertEqual(m.call_args.kwargs, {"tmux": True})

    def test_start_without_kiro_opens_only_a_shell(self):
        import shutil
        shutil.rmtree(self.home / ".local/share/kiro-cli")
        with mock.patch.object(sbx, "run_sandbox", return_value=0) as m:
            sbx.cmd_start(sbx.parse_args(["-w", str(self.wt)]))
        self.assertEqual(m.call_args.args[1], sbx.tmux_command([]))

    def test_dry_run_shows_tmux_inside_bwrap_and_the_socket_dir(self):
        import contextlib
        import io
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(sbx.main(["-w", "--dry-run", str(self.wt)]), 0)
        words = shlex.split(out.getvalue().strip())
        self.assertEqual(words[0], "bwrap")
        self.assertTrue(has_seq(words, ["--bind", "<run-dir>/tmux", "/run/sbx/tmux"]))
        self.assertTrue(has_seq(words, ["--ro-bind", str(sbx.SANDBOX_DIR / "tmux.conf"), "/run/sbx/tmux.conf"]))
        self.assertIn("tmux", words)
        self.assertTrue(has_seq(words, ["--setenv", "SHELL", "/bin/bash"]))

    def test_kiro_missing_is_only_a_warning(self):
        import shutil
        shutil.rmtree(self.home / ".local/share/kiro-cli")
        plan, _ = sbx.build_plan(sbx.parse_args(["-w", str(self.wt)]), self.home, [])
        self.assertFalse(plan.kiro)
        self.assertTrue(any("Kiro は使えません" in w for w in plan.warnings))

    def test_removed_subcommands_give_a_hint(self):
        import contextlib
        import io
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(sbx.main(["run", str(self.wt), "--", "ls"]), 2)
        self.assertIn("廃止", err.getvalue())

    def test_help_prints_usage(self):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sbx.main(["--help"]), 0)
        self.assertIn("sbx -w [オプション] WORKTREE...", out.getvalue())

    def test_without_w_the_worktrees_are_picked_with_fzf(self):
        picked = []
        def fzf(lines, preselect):
            picked.append((lines[0], preselect))
            return [lines[0]]
        a = sbx.parse_args(["--", "最初の指示"], environ={"REPOS": str(self.root)}, cwd=self.wt, fzf=fzf)
        self.assertEqual((a.worktrees, a.command), ([str(self.wt)], ["最初の指示"]))
        self.assertEqual(picked, [(str(self.wt), True)])

    def test_w_requires_worktrees_and_positional_worktrees_require_w(self):
        with self.assertRaises(sbx.SbxError):
            sbx.parse_args(["-w"])
        with self.assertRaises(sbx.SbxError):
            sbx.parse_args([str(self.wt)])

    def test_without_a_terminal_fzf_is_not_attempted(self):
        with mock.patch.object(sbx.sys.stdin, "isatty", return_value=False):
            with self.assertRaises(sbx.SbxError) as cm:
                sbx.parse_args([], environ={"REPOS": str(self.root)}, cwd=self.wt)
        self.assertIn("-w", str(cm.exception))


class PickWorktreesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home"
        self.ws = self.home / "workspace"
        self.git = self.home / "git"
        for d in ("workspace/a__x", "workspace/b__y", "workspace/.hidden", "git/dotfiles"):
            (self.home / d).mkdir(parents=True)
        (self.ws / "file.txt").write_text("x")
        self.env = {"REPOS": f"{self.ws}:{self.git}:{self.root / 'missing'}"}
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def fake(self, chosen):
        def fzf(lines, preselect_first):
            self.calls.append((lines, preselect_first))
            return chosen
        return fzf

    def test_candidates_are_direct_children_in_repos_order_without_hidden_or_files(self):
        self.assertEqual(sbx.list_candidates(self.env["REPOS"], self.home),
                         [self.ws / "a__x", self.ws / "b__y", self.git / "dotfiles"])

    def test_missing_repos_is_an_error(self):
        with self.assertRaises(sbx.SbxError):
            sbx.list_candidates("", self.home)

    def test_current_directory_is_first_and_preselected(self):
        cwd = self.ws / "b__y"
        result = sbx.pick_worktrees(cwd, self.env, self.home, fzf=self.fake([str(self.ws / "a__x"), str(cwd)]))
        lines, preselect = self.calls[0]
        self.assertEqual(lines[0], str(cwd))
        self.assertEqual(lines.count(str(cwd)), 1)
        self.assertTrue(preselect)
        self.assertEqual(result, [str(cwd), str(self.ws / "a__x")])     # カレントが先頭（作業ディレクトリ）

    def test_when_the_current_directory_is_unselected_the_first_listed_one_leads(self):
        cwd = self.ws / "b__y"
        result = sbx.pick_worktrees(cwd, self.env, self.home, fzf=self.fake([str(self.git / "dotfiles"), str(self.ws / "a__x")]))
        self.assertEqual(result, [str(self.git / "dotfiles"), str(self.ws / "a__x")])

    def test_home_as_cwd_is_not_offered_or_preselected(self):
        sbx.pick_worktrees(self.home, self.env, self.home, fzf=self.fake([str(self.ws / "a__x")]))
        lines, preselect = self.calls[0]
        self.assertNotIn(str(self.home), lines)
        self.assertFalse(preselect)

    def test_cancel_is_an_error(self):
        for chosen in (None, []):
            with self.assertRaises(sbx.SbxError):
                sbx.pick_worktrees(self.ws / "a__x", self.env, self.home, fzf=self.fake(chosen))

    def test_the_picker_is_the_default(self):
        a = sbx.parse_args(["--", "指示"], environ=self.env, cwd=self.ws / "a__x",
                           fzf=self.fake([str(self.ws / "a__x"), str(self.ws / "b__y")]))
        self.assertEqual((a.worktrees, a.command), ([str(self.ws / "a__x"), str(self.ws / "b__y")], ["指示"]))


IDLE = """\
• pongxyz
▸ Credits: turn 0.04 • session 0.04 | Time: 1s
────────────────────────────────────────
sandbox · auto · ◔ 2%
›  ask a question or describe a task ↵
"""
WORKING = """\
  › Count from 1 to 50
────────────────────────────────────────
sandbox · auto · ◔ 1%
›  Kiro is working · 1s · Type to steer · Ctrl+S to queue
"""
APPROVAL = """\
↓ Shell git push origin HEAD
────────────────────────────────────────
 shell requires approval
 ❯ Yes, single permission
   Trust, always allow in this session
   No (Tab to edit)
────────────────────────────────────────
 esc to close · ↑↓ to navigate · ↵ to select · Tab to edit
"""
SHELL = """\
user@host:~/workspace/app$ bundle exec rspec
2 examples, 0 failures
user@host:~/workspace/app$
"""


class DetectKiroStateTest(unittest.TestCase):
    def test_real_screens(self):
        self.assertEqual(sbx.detect_kiro_state(IDLE), "idle")
        self.assertEqual(sbx.detect_kiro_state(WORKING), "working")
        self.assertEqual(sbx.detect_kiro_state(APPROVAL), "blocked")
        self.assertIsNone(sbx.detect_kiro_state(SHELL))
        self.assertIsNone(sbx.detect_kiro_state(""))
        self.assertIsNone(sbx.detect_kiro_state(None))

    def test_trailing_blank_lines_are_ignored(self):
        self.assertEqual(sbx.detect_kiro_state(IDLE + "\n\n   \n"), "idle")

    def test_a_shell_printing_allow_or_deny_is_not_blocked(self):
        self.assertIsNone(sbx.detect_kiro_state("$ echo deny\ndeny\n$ echo allow\nallow\n$"))

    def test_old_prompt_far_above_does_not_count_as_idle(self):
        screen = IDLE + "\n".join(f"line {n}" for n in range(10)) + "\n"
        self.assertIsNone(sbx.detect_kiro_state(screen))

    def test_question_panel_is_blocked(self):
        self.assertEqual(sbx.detect_kiro_state("Which one?\n ❯ A\n   B\n ↑↓ to navigate · ↵ to submit · esc to cancel\n"), "blocked")


class CombineStatesTest(unittest.TestCase):
    def test_blocked_wins_then_working_then_idle(self):
        self.assertEqual(sbx.combine_states(["idle", None, "blocked", "working"]), "blocked")
        self.assertEqual(sbx.combine_states(["idle", "working", None]), "working")
        self.assertEqual(sbx.combine_states([None, "idle"]), "idle")
        self.assertIsNone(sbx.combine_states([None, None]))
        self.assertIsNone(sbx.combine_states([]))


class TmuxScreensTest(unittest.TestCase):
    def test_unreachable_tmux_gives_no_screens(self):
        self.assertEqual(sbx.tmux_screens("/nonexistent/sock"), [])
        with mock.patch.object(sbx.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(sbx.tmux_screens("/x"), [])

    def test_each_pane_is_captured(self):
        outputs = {"list-panes": "%0\n%3\n", "%0": "screen0", "%3": "screen3"}

        def fake_run(argv, **kw):
            key = "list-panes" if "list-panes" in argv else argv[-1]
            return mock.Mock(returncode=0, stdout=outputs[key])

        with mock.patch.object(sbx.subprocess, "run", side_effect=fake_run):
            self.assertEqual(sbx.tmux_screens("/s"), ["screen0", "screen3"])


class TmuxStateMirrorTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.frames = []                 # step ごとの、全ペインの画面

        def call(*argv):
            self.calls.append(argv)
            return ""

        def screens(_sock):
            return self.frames.pop(0) if self.frames else []

        self.mirror = sbx.TmuxStateMirror("w1:p2", "/run/x/tmux/sock", call=call, screens=screens, interval=0.01)

    def _reports(self):
        return [c[c.index("--state") + 1] if c[1] == "report-agent" else "release" for c in self.calls]

    def test_reports_only_changes_and_releases_when_kiro_disappears(self):
        for frame in ([SHELL], [IDLE, SHELL], [IDLE, SHELL], [WORKING, SHELL], [APPROVAL, SHELL], [IDLE], [SHELL], [SHELL]):
            self.frames.append(frame)
            self.mirror.step()
        self.assertEqual(self._reports(), ["idle", "working", "blocked", "idle", "release"])
        report = self.calls[0]
        self.assertEqual(report[:3], ("pane", "report-agent", "w1:p2"))
        self.assertEqual(report[report.index("--source") + 1], "herdr:sbx")
        self.assertEqual(report[report.index("--agent") + 1], "kiro")

    def test_split_panes_still_show_the_kiro_state(self):
        self.frames.append([SHELL, APPROVAL])        # Kiro のペインが、画面の上や右にあっても
        self.mirror.step()
        self.assertEqual(self._reports(), ["blocked"])

    def test_nothing_is_reported_before_kiro_appears_and_stop_does_not_release(self):
        self.frames.extend([[], [SHELL]])
        self.mirror.step()
        self.mirror.step()
        self.mirror.stop()
        self.assertEqual(self.calls, [])

    def test_background_loop_and_release_on_stop(self):
        self.frames.extend([[IDLE]] * 3 + [[WORKING]] * 200)
        self.mirror.start()
        import time as _t
        _t.sleep(0.2)
        self.mirror.stop()
        self.assertEqual(self._reports()[:2], ["idle", "working"])
        self.assertEqual(self.calls[-1][:2], ("pane", "release-agent"))


class ShimFilesTest(unittest.TestCase):
    def test_only_executable_files_are_shims(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "b-tool").write_text("#!/bin/sh\n")
            (Path(d) / "b-tool").chmod(0o755)
            (Path(d) / "a-tool").write_text("#!/bin/sh\n")
            (Path(d) / "a-tool").chmod(0o755)
            (Path(d) / "README").write_text("x")
            (Path(d) / "sub").mkdir()
            self.assertEqual([p.name for p in sbx.shim_files(d)], ["a-tool", "b-tool"])
        self.assertEqual(sbx.shim_files("/nonexistent"), [])

    def test_the_repository_ships_the_herdr_open_nvim_shim(self):
        self.assertIn("herdr-open-nvim", [p.name for p in sbx.shim_files()])


class HerdrHelpersTest(unittest.TestCase):
    def test_pane_id_only_inside_herdr(self):
        self.assertEqual(sbx.herdr_pane_id({"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p2"}), "w1:p2")
        self.assertIsNone(sbx.herdr_pane_id({"HERDR_PANE_ID": "w1:p2"}))
        self.assertIsNone(sbx.herdr_pane_id({"HERDR_ENV": "1"}))

    def test_herdr_try_returns_none_on_any_failure(self):
        with mock.patch.object(sbx.subprocess, "run", side_effect=FileNotFoundError):
            self.assertIsNone(sbx.herdr_try("pane", "get", "p"))
        with mock.patch.object(sbx.subprocess, "run", side_effect=sbx.subprocess.TimeoutExpired("herdr", 5)):
            self.assertIsNone(sbx.herdr_try("pane", "get", "p"))
        with mock.patch.object(sbx.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="x")):
            self.assertIsNone(sbx.herdr_try("pane", "get", "p"))


if __name__ == "__main__":
    unittest.main()
