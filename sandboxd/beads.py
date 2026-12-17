"""コンテナの中で bd（beads）を使えるようにする。

- ホストの sbxd が、worktree ごとに beads の DB の場所を調べ、書き込み可で見せる。
  場所は、direnv が .envrc の BEADS_DIR を読み込んだ状態で、`bd where --json` を実行して決める
  （rx_1 系は ~/.beads-by/.beads を共有、そのほかは、メインのチェックアウトの .beads）。
- コンテナの中の bd は、シム（shims/bd）が、direnv を通して本物の bd を実行する
  （コンテナの中のシェルは、direnv のフックを経由しないため）。
"""
import json
import os
import shutil
import subprocess

from .dockerargs import check_bind
from .links import is_under

BLOCKED_HINT = "direnv が .envrc を読み込めませんでした（direnv allow が要るかもしれません）"


def resolve_database(worktree, environ, warn=lambda msg: None, run=subprocess.run):
    """worktree で bd が使う DB のディレクトリ（.beads）。beads を使っていない worktree や、bd がなければ None。"""
    if not shutil.which("bd"):
        return None
    env = {k: v for k, v in environ.items() if k != "BEADS_DIR"}      # ホストのシェルから継承した値で、決まらないように
    cmd = ["bd", "where", "--json"]
    if shutil.which("direnv"):
        cmd = ["direnv", "exec", worktree, *cmd]
    try:
        result = run(cmd, cwd=worktree, env=env, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        warn(f"beads の DB を調べられませんでした（{worktree}）: {e}")
        return None
    if result.returncode != 0:
        if "blocked" in result.stderr:
            warn(f"{worktree}: {BLOCKED_HINT}。beads は、この worktree では使えません")
        return None                                                   # beads の project がない worktree は、黙って飛ばす
    try:
        path = json.loads(result.stdout)["path"]
    except (ValueError, KeyError, TypeError):
        warn(f"beads の DB の場所を読めませんでした（{worktree}）")
        return None
    if not (isinstance(path, str) and os.path.isabs(path) and os.path.isdir(path)):
        return None
    return os.path.realpath(path)


def databases(worktrees, environ, warn=lambda msg: None, run=subprocess.run):
    """worktree 全体の DB（重複なし）。"""
    found = []
    for wt in worktrees:
        db = resolve_database(wt, environ, warn, run)
        if db and db not in found:
            found.append(db)
    return found


def run_args(dbs, worktrees):
    """DB を、ホストと同じパスで、書き込み可で見せる docker run の引数。worktree の中にあるものは、すでに見えている。

    DB のディレクトリの隣の <DB>.gate.lock（同時に使うときの排他。ないと、bd は排他なしで続ける）も見せる。
    """
    args = []
    for db in dbs:
        if any(is_under(db, wt) for wt in worktrees):
            continue
        check_bind(db)
        args += ["-v", f"{db}:{db}:rw"]
    for db in dbs:
        gate = db + ".gate.lock"
        if os.path.isfile(gate) and not any(is_under(gate, wt) for wt in worktrees):
            args += ["-v", f"{gate}:{gate}:rw"]
    return args


def role_args(run=subprocess.run):
    """ホストの git config beads.role を、コンテナの git の設定（環境変数）として渡す（なければ、bd が毎回警告する）。"""
    try:
        result = run(["git", "config", "--get", "beads.role"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return []
    role = result.stdout.strip() if result.returncode == 0 else ""
    if role not in ("maintainer", "contributor"):
        return []
    return ["--env", "GIT_CONFIG_COUNT=1", "--env", "GIT_CONFIG_KEY_0=beads.role", "--env", f"GIT_CONFIG_VALUE_0={role}"]
