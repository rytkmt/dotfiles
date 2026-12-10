import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sandboxd import herdr  # noqa: E402
from sandboxd.agents import kiro  # noqa: E402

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



class DetectStateTest(unittest.TestCase):
    def test_real_screens(self):
        self.assertEqual(kiro.detect_state(IDLE), "idle")
        self.assertEqual(kiro.detect_state(WORKING), "working")
        self.assertEqual(kiro.detect_state(APPROVAL), "blocked")
        self.assertIsNone(kiro.detect_state(SHELL))
        self.assertIsNone(kiro.detect_state(""))
        self.assertIsNone(kiro.detect_state(None))

    def test_trailing_blank_lines_are_ignored(self):
        self.assertEqual(kiro.detect_state(IDLE + "\n\n   \n"), "idle")

    def test_a_shell_printing_allow_or_deny_is_not_blocked(self):
        self.assertIsNone(kiro.detect_state("$ echo deny\ndeny\n$ echo allow\nallow\n$"))

    def test_old_prompt_far_above_does_not_count_as_idle(self):
        self.assertIsNone(kiro.detect_state(IDLE + "\n".join(f"line {n}" for n in range(10)) + "\n"))

    def test_question_panel_is_blocked(self):
        self.assertEqual(kiro.detect_state("Which one?\n ❯ A\n   B\n ↑↓ to navigate · ↵ to submit · esc to cancel\n"), "blocked")


class CombineStatesTest(unittest.TestCase):
    def test_order(self):
        self.assertEqual(herdr.combine_states(["idle", None, "blocked", "working"]), "blocked")
        self.assertEqual(herdr.combine_states(["idle", "working", None]), "working")
        self.assertEqual(herdr.combine_states([None, "idle"]), "idle")
        self.assertIsNone(herdr.combine_states([]))


class ContainerScreensTest(unittest.TestCase):
    def test_unreachable_gives_no_screens(self):
        with mock.patch.object(herdr.subprocess, "run", side_effect=FileNotFoundError):
            self.assertEqual(herdr.container_screens("box"), [])
        with mock.patch.object(herdr.subprocess, "run", return_value=mock.Mock(returncode=1, stdout="")):
            self.assertEqual(herdr.container_screens("box"), [])

    def test_each_pane_is_captured_via_docker_exec(self):
        seen = []

        def fake_run(argv, **kw):
            seen.append(argv)
            key = "list-panes" if "list-panes" in argv else argv[-1]
            return mock.Mock(returncode=0, stdout={"list-panes": "%0\n%3\n", "%0": "s0", "%3": "s3"}[key])

        with mock.patch.object(herdr.subprocess, "run", side_effect=fake_run):
            self.assertEqual(herdr.container_screens("sbxd-box-ab"), ["s0", "s3"])
        self.assertEqual(seen[0][:6], ["docker", "exec", "sbxd-box-ab", "tmux", "-S", "/tmp/sbxd-tmux.sock"])


class StateMirrorTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.frames = [], []

        def call(*argv):
            self.calls.append(argv)
            return ""

        self.mirror = herdr.StateMirror("w1:p2", "box", kiro.detect_state, kiro.HERDR_AGENT, call=call,
                                        screens=lambda _c: self.frames.pop(0) if self.frames else [], interval=0.01)

    def reports(self):
        return [c[c.index("--state") + 1] if c[1] == "report-agent" else "release" for c in self.calls]

    def test_reports_only_changes_and_releases(self):
        for frame in ([SHELL], [IDLE, SHELL], [IDLE, SHELL], [WORKING, SHELL], [APPROVAL, SHELL], [IDLE], [SHELL], [SHELL]):
            self.frames.append(frame)
            self.mirror.step()
        self.assertEqual(self.reports(), ["idle", "working", "blocked", "idle", "release"])
        r = self.calls[0]
        self.assertEqual(r[:3], ("pane", "report-agent", "w1:p2"))
        self.assertEqual(r[r.index("--source") + 1], "herdr:sbxd")
        self.assertEqual(r[r.index("--agent") + 1], "kiro")

    def test_nothing_before_agent_appears(self):
        self.frames.extend([[], [SHELL]])
        self.mirror.step()
        self.mirror.step()
        self.mirror.stop()
        self.assertEqual(self.calls, [])

    def test_loop_and_release_on_stop(self):
        self.frames.extend([[IDLE]] * 3 + [[WORKING]] * 200)
        self.mirror.start()
        time.sleep(0.2)
        self.mirror.stop()
        self.assertEqual(self.reports()[:2], ["idle", "working"])
        self.assertEqual(self.calls[-1][:2], ("pane", "release-agent"))

    def test_stop_without_release(self):
        self.frames.append([IDLE])
        self.mirror.step()
        self.mirror.stop(release=False)
        self.assertEqual(self.reports(), ["idle"])

    def test_pane_id_only_inside_herdr(self):
        self.assertEqual(herdr.herdr_pane_id({"HERDR_ENV": "1", "HERDR_PANE_ID": "w1:p2"}), "w1:p2")
        self.assertIsNone(herdr.herdr_pane_id({"HERDR_PANE_ID": "w1:p2"}))


if __name__ == "__main__":
    unittest.main()
