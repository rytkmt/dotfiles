"""-w がないときの worktree の選択（環境変数 REPOS の直下のディレクトリから、ホストの fzf で選ぶ）。sbx の複製。"""
import os
import shutil
import subprocess
from pathlib import Path

from .config import SbxdError


def list_candidates(roots_value, home):
    """REPOS（: 区切り）の各ディレクトリの直下にある、隠しでないディレクトリ。並びは、REPOS の順、その中は名前順。"""
    if not roots_value:
        raise SbxdError("環境変数 REPOS がありません（: 区切りで、候補のディレクトリの親を指定します。例: ~/workspace:~/git）")
    out = []
    for root in roots_value.split(":"):
        root = Path(os.path.expanduser(root)) if root else None
        if not root or not root.is_dir():
            continue
        for d in sorted(root.iterdir()):
            if d.is_dir() and not d.name.startswith(".") and d.resolve() not in out:
                out.append(d.resolve())
    return out


def order_selection(selected, cwd):
    """選んだものの並び: カレントディレクトリがあれば先頭（作業ディレクトリになる）、ほかは一覧の順。"""
    selected = list(dict.fromkeys(selected))
    if cwd in selected:
        selected.remove(cwd)
        selected.insert(0, cwd)
    return selected


def run_fzf(lines, preselect_first):
    """fzf で複数選択させて、選んだ行を返す。取り消し（Esc など）なら None。"""
    if not shutil.which("fzf"):
        raise SbxdError("fzf が見つかりません")
    preview = "git -C {} branch --show-current 2>/dev/null; git -C {} status --short 2>/dev/null | head -20"
    argv = ["fzf", "--multi", "--reverse", "--height=60%", "--prompt=worktree> ",
            "--header=Tab で複数選択、Enter で決定（カレントディレクトリは選択済み）",
            "--preview", preview, "--preview-window=right,40%"]
    if preselect_first:
        argv += ["--bind", "load:toggle"]
    r = subprocess.run(argv, input="\n".join(lines) + "\n", stdout=subprocess.PIPE, text=True)
    if r.returncode != 0:
        return None
    return [line for line in r.stdout.splitlines() if line]


def pick_worktrees(cwd, environ, home, fzf=run_fzf):
    """REPOS の直下のディレクトリから選ぶ。カレントディレクトリは、先頭に、選択済みで出す。"""
    cwd = Path(cwd).resolve()
    candidates = list_candidates(environ.get("REPOS"), home)
    show_cwd = cwd != Path(home).resolve() and cwd != Path("/")
    lines = ([str(cwd)] if show_cwd else []) + [str(c) for c in candidates if c != cwd]
    if not lines:
        raise SbxdError("選べるディレクトリがありません（REPOS の直下に、ディレクトリがない）")
    chosen = fzf(lines, show_cwd)
    if not chosen:
        raise SbxdError("選択を取り消しました")
    return [str(p) for p in order_selection([Path(c) for c in chosen], cwd)]
