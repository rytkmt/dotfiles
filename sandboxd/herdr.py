"""herdr への状態表示。

herdr は、ペインの画面の下の行でエージェントを判定するので、コンテナの中の tmux で分割すると判定できない。そこで、
ホストのこのプロセスが、docker exec でコンテナの中の tmux の各ペインの画面を読み（capture-pane、1〜2 秒ごと）、
エージェントの状態を判定して、herdr に報告する（report-agent）。エージェントが見つからなくなったら、報告をやめる
（release-agent）。herdr のソケットは、コンテナに見せない（見せると、ほかのペインにキー入力を送れてしまう）。
判定の中身は、エージェントごとのモジュール（agents/）の detect_state。
"""
import subprocess
import threading
import time

from .session import TMUX_SOCKET

SOURCE = "herdr:sbxd"
STATE_ORDER = {"blocked": 3, "working": 2, "idle": 1}


def herdr_pane_id(environ):
    """herdr のペインの中で実行されているときだけ、そのペインの ID。"""
    return environ.get("HERDR_PANE_ID") if environ.get("HERDR_ENV") == "1" else None


def herdr_try(*argv, timeout=5):
    """herdr のコマンドを実行して、標準出力を返す。失敗（herdr がない、エラー）は、None（状態表示は、あれば便利な機能）。"""
    try:
        r = subprocess.run(["herdr", *argv], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def container_screens(container, timeout=3):
    """コンテナの中の tmux の、全ペインの画面（見えている部分）。届かなければ、空。"""
    def run(*argv):
        try:
            r = subprocess.run(["docker", "exec", container, "tmux", "-S", TMUX_SOCKET, *argv],
                               capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return r.stdout if r.returncode == 0 else None

    panes = run("list-panes", "-a", "-F", "#{pane_id}")
    if not panes:
        return []
    return [run("capture-pane", "-p", "-t", pane) or "" for pane in panes.split()]


def combine_states(states):
    """tmux の全ペインの状態をまとめる。承認待ちが1つでもあれば blocked、次に working、idle。見つからなければ None。"""
    found = [st for st in states if st]
    return max(found, key=STATE_ORDER.get) if found else None


class StateMirror:
    """コンテナの中のエージェントの状態を、herdr のペインの状態表示に反映する。"""

    def __init__(self, pane_id, container, detect, agent_name, call=herdr_try, screens=container_screens, interval=1.5):
        self.pane_id, self.container, self.detect, self.agent_name = pane_id, container, detect, agent_name
        self.call, self.screens, self.interval = call, screens, interval
        self.last = None
        self._stop = threading.Event()
        self._thread = None

    def step(self):
        state = combine_states(self.detect(screen) for screen in self.screens(self.container))
        if state == self.last:
            return
        if state is None:
            self._release()
        else:
            self.call("pane", "report-agent", self.pane_id, "--source", SOURCE, "--agent", self.agent_name,
                      "--state", state, "--seq", str(time.time_ns()))
        self.last = state

    def _release(self):
        self.call("pane", "release-agent", self.pane_id, "--source", SOURCE, "--agent", self.agent_name)

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop.wait(self.interval):
            self.step()

    def stop(self, release=True):
        """ペインを閉じる途中（SIGHUP のあと、すぐ強制終了されうる）でも、長く待たない。"""
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
        if release and self.last is not None:
            self._release()
