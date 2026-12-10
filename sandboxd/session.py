"""コンテナの中の tmux（1つ目のウィンドウでエージェント、2つ目でシェル）と、sbxd show。"""
from pathlib import Path

TMUX_CONF_SRC = Path(__file__).resolve().parent / "tmux.conf"
TMUX_CONF = "/opt/sbxd/tmux.conf"
TMUX_SOCKET = "/tmp/sbxd-tmux.sock"      # docker exec で状態を読むときも、同じソケットを指定する（T11）
TMUX_SESSION = "sbxd"
DEFAULT_SHELL = "/bin/bash"


def tmux_command(command, window_name="main"):
    """コンテナの中で実行する tmux。command を1つ目のウィンドウで実行し、2つ目にシェルを開く。"""
    base = ["tmux", "-S", TMUX_SOCKET, "-f", TMUX_CONF]
    if not command:
        return [*base, "new-session", "-s", TMUX_SESSION, "-n", "shell"]
    return [*base, "new-session", "-s", TMUX_SESSION, "-n", window_name, *command, ";", "new-window", "-d", "-n", "shell"]


def run_args(shell=None):
    """tmux の設定とシェルの docker run の引数。"""
    return ["-v", f"{TMUX_CONF_SRC}:{TMUX_CONF}:ro", "--env", f"SHELL={shell or DEFAULT_SHELL}"]


def workspaces_env(worktrees):
    """環境変数 SBXD_WORKSPACES の値: 書き込み可の worktree を、: で区切ったもの（最初のものが作業ディレクトリ）。"""
    return ":".join(str(w) for w in worktrees)


def show_workspaces(environ):
    """sbxd show: コンテナの中で、書き込み可の worktree（SBXD_WORKSPACES）を表示する。外では、その旨を返す。"""
    value = environ.get("SBXD_WORKSPACES")
    if not value:
        return 1, "sbxd: コンテナの外です（SBXD_WORKSPACES がありません）"
    lines = ["書き込み可の worktree（SBXD_WORKSPACES）:"]
    for i, path in enumerate(value.split(":")):
        lines.append(f"  {path}" + ("  ← 作業ディレクトリ" if i == 0 else ""))
    return 0, "\n".join(lines)
