"""強制終了（SIGKILL、電源断など）のあとに残ったものの掃除（sbxd clean と、起動時の自動の掃除）。

sbxd は、セッションごとに、秘密の置き場（run ディレクトリ）に、自分のプロセスの印（owner: pid と起動時刻）を書く。
印のプロセスが動いていないセッションは、残骸とみなし、次の順で消す:
  1. run ディレクトリ（秘密を含む。最優先）
  2. sbxd.session のラベルを持つコンテナ（サンドボックス、プロキシ、DB の中継）
  3. 同じラベルのネットワーク
run ディレクトリがない（すでに消えた）セッションのコンテナとネットワークも、動いているセッションのものでなければ消す。
"""
import os
import shutil
import subprocess
from pathlib import Path

from .credentials import run_base

OWNER_FILE = "owner"
LABEL = "sbxd.session"
OWNER_LABEL = "sbxd.owner"       # コンテナとネットワークの持ち主（pid:起動時刻）。run ディレクトリの場所に依存せずに見分ける


def process_start_time(pid):
    """プロセスの起動時刻（Linux の /proc の値）。分からなければ None（Mac など）。"""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return fields[19]                        # starttime（22 番目の項目。comm の後ろから数えて 20 番目）
    except (OSError, IndexError):
        return None


def owner_value(pid=None):
    pid = pid or os.getpid()
    return f"{pid}:{process_start_time(pid) or '-'}"


def owner_label_args():
    return ["--label", f"{OWNER_LABEL}={owner_value()}"]


def write_owner(run_dir, pid=None):
    (Path(run_dir) / OWNER_FILE).write_text(owner_value(pid).replace(":", " ") + "\n", encoding="utf-8")


def alive(value):
    """持ち主（"pid:起動時刻" か "pid 起動時刻"）の sbxd が、まだ動いているか。"""
    try:
        pid_text, start = value.replace(":", " ").split()[:2]
        pid = int(pid_text)
    except ValueError:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass                                     # 別のユーザーのプロセス（pid の再利用）。下の起動時刻で見分ける
    now = process_start_time(pid)
    return start == "-" or now is None or now == start


def owner_alive(run_dir):
    """run ディレクトリの持ち主の sbxd が、まだ動いているか。印がない（作りかけ）なら、動いているとみなす。"""
    try:
        return alive((Path(run_dir) / OWNER_FILE).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True)


def labeled(kind):
    """ラベルを持つコンテナかネットワークの {名前: (セッション, 持ち主か "")}。"""
    fmt = f'{{{{.Label "{LABEL}"}}}} {{{{.Label "{OWNER_LABEL}"}}}}'
    if kind == "container":
        r = _docker("ps", "-a", "--filter", f"label={LABEL}", "--format", "{{.Names}} " + fmt)
    else:
        r = _docker("network", "ls", "--filter", f"label={LABEL}", "--format", "{{.Name}} " + fmt)
    out = {}
    for line in (r.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            out[parts[0]] = (parts[1], parts[2] if len(parts) > 2 else "")
    return out


def _stale(session, owner, active):
    """持ち主のラベルがあれば、その生死で決める。なければ、run ディレクトリの持ち主が動いているセッションか、で決める。"""
    return not alive(owner) if owner else session not in active


def plan(environ):
    """(消す run ディレクトリ, 消すコンテナ, 消すネットワーク, 動いているセッション)。"""
    base = run_base(environ)
    active, stale_dirs = set(), []
    if base.is_dir():
        for d in sorted(base.iterdir()):
            if d.is_dir():
                (active.add(d.name) if owner_alive(d) else stale_dirs.append(d))
    containers = sorted(n for n, (s, o) in labeled("container").items() if _stale(s, o, active))
    networks = sorted(n for n, (s, o) in labeled("network").items() if _stale(s, o, active))
    return stale_dirs, containers, networks, active


def clean(environ, dry_run=False):
    """残骸を消す。消したもの（消すもの）の一覧を返す。"""
    stale_dirs, containers, networks, _ = plan(environ)
    if not dry_run:
        for d in stale_dirs:                     # 秘密を含むので、最初に
            shutil.rmtree(d, ignore_errors=True)
        if containers:
            _docker("rm", "--force", *containers)
        for n in networks:
            _docker("network", "rm", n)
    return [*(str(d) for d in stale_dirs), *containers, *networks]
