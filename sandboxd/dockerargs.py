"""docker run の引数の組み立て。標準の守りを必ず付け、Docker のソケットのバインドは拒否する。"""
import glob
import os
from pathlib import Path

from .config import SbxdError
from .gitprotect import git_mount_args

SHIMS_SRC = Path(__file__).resolve().parent / "shims"
SHIMS_DIR = "/opt/sbxd/shims"

IMAGE = "sbxd:latest"          # ハッシュ付きのタグは、sbxd build（別タスク）で決める
PIDS_LIMIT = 512

# Docker のソケットの場所。これ自体と、これを含むディレクトリのバインドを拒否する。
DOCKER_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock")


# ホストの環境から、常に渡す環境変数（秘密ではない、端末と時刻と利用者の情報）。TERM と COLORTERM がないと、tmux と nvim が
# 8 色の端末として動き、カラースキームが崩れる（docker run の --tty は、TERM を xterm にする）。LANG は、C.UTF-8 に固定する
BASE_PASS_ENV = ("TERM", "COLORTERM", "TZ", "USER", "LOGNAME")
BASE_PATH = ("/usr/local/sbin", "/usr/local/bin", "/usr/sbin", "/usr/bin", "/sbin", "/bin")


def path_env(*prefix_dirs):
    """コンテナの PATH（shims を先頭に、指定のディレクトリ、標準のディレクトリの順）。"""
    return ":".join([SHIMS_DIR, *prefix_dirs, *BASE_PATH])


def expand(path, home):
    p = str(path)
    if p == "~":
        return str(home)
    if p.startswith("~/"):
        return str(Path(home) / p[2:])
    return p


def docker_socket_reason(path):
    """path（と、リンクの実体）が、Docker のソケットを見せるものなら、その理由。問題なければ None。"""
    candidates = {os.path.normpath(str(path))}
    candidates.add(os.path.realpath(str(path)))
    sockets = set(DOCKER_SOCKETS) | {os.path.realpath(s) for s in DOCKER_SOCKETS}
    for c in candidates:
        if os.path.basename(c) == "docker.sock":
            return f"{path}: Docker のソケットは見せられません"
        for s in sockets:
            if s == c or s.startswith(c.rstrip("/") + "/"):
                return f"{path}: Docker のソケット（{s}）を含むため、見せられません"
    return None


def check_bind(path):
    reason = docker_socket_reason(path)
    if reason:
        raise SbxdError(reason)


def home_mounts(entries, home, mode, label, extra_denied=(), extra_exceptions=()):
    """[mounts] ro（rw）の各項目の docker run の引数と、警告。~ と glob を展開し、リンクは実体を見せる。

    ないものは無視する（docker に作らせると、ホストに root のものができる）。見せてはいけないもの（~/.ssh など）はエラー。
    """
    from .links import mount_denied_reason
    args, warnings = [], []
    for entry in entries:
        pattern = expand(entry, home)
        matches = sorted(glob.glob(pattern)) if any(ch in pattern for ch in "*?[") else [pattern]
        matches = [m for m in matches if os.path.exists(m)]
        if not matches:
            warnings.append(f"見つからないため無視します: [mounts] {label} の {entry}")
            continue
        for m in matches:
            reason = mount_denied_reason(m, home, extra_denied, extra_exceptions)
            if reason:
                raise SbxdError(f"[mounts] {label} の {entry}（{m}）: {reason}")
            check_bind(m)
            args += ["-v", f"{os.path.realpath(m)}:{os.path.abspath(m)}:{mode}"]
    return args, warnings


def _bind(src, mode):
    return ["-v", f"{src}:{src}:{mode}"]


def mount_destinations(args):
    """引数の -v と --mount の、コンテナ内のマウント先（named volume も含む）。"""
    dests = []
    for flag, value in zip(args, args[1:]):
        if flag == "-v":
            parts = value.split(":")
            if len(parts) >= 2:
                dests.append(parts[1])
        elif flag == "--mount":
            for item in value.split(","):
                key, _, v = item.partition("=")
                if key in ("destination", "dst", "target"):
                    dests.append(v)
    return dests


def bind_pairs(args):
    """引数の -v のうち、ホストのパスをバインドするものの (ホストのパス, コンテナ内のパス)。"""
    out = []
    for flag, value in zip(args, args[1:]):
        if flag == "-v":
            parts = value.split(":")
            if len(parts) >= 2 and parts[0].startswith("/"):
                out.append((Path(parts[0]), Path(parts[1])))
    return out


def prepare_nested_mount_points(args):
    """ほかのバインドの中にあるマウント先を、ホスト側に、先に作っておく（ディレクトリか空のファイル）。

    docker は、バインドの中のマウント先がなければ、ホスト側に root の所有で作る（~/.kiro のバインドの中の
    ~/.kiro/outputs など）。作ったもの（ホストのパス）を返す。
    """
    pairs = bind_pairs(args)
    created = []
    for src, dest in pairs:
        parents = [(s, d) for s, d in pairs if d != dest and d in dest.parents]
        if not parents:
            continue
        outer_src, outer_dest = max(parents, key=lambda p: len(p[1].parts))     # いちばん内側のバインド
        if not outer_src.is_dir():
            continue
        point = outer_src / dest.relative_to(outer_dest)
        if point.exists() or point.is_symlink():
            continue
        point.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if src.is_dir():
            point.mkdir(mode=0o700)
        else:
            point.touch(mode=0o600)
        created.append(point)
    return created


def home_intermediate_tmpfs(args, home, uid, gid):
    """HOME の下のマウント先の、途中のディレクトリを、ホストの UID/GID の空の tmpfs にする引数。

    docker は、マウント先の途中のディレクトリがなければ、root の所有で作る（~/.local/share/kiro-cli のバインドで
    ~/.local と ~/.local/share が root のものになり、~/.local/state などを作れなくなる）。途中のディレクトリを
    先に tmpfs にしておけば、所有者はホストのユーザーになる（docker は、浅いパスから順にマウントする）。
    ほかのマウントの中にある途中のディレクトリ（~/.kiro/settings など）は、中身を隠さないよう、対象にしない。
    """
    home = Path(home)
    dests = [Path(d) for d in mount_destinations(args)]
    targets = []
    for dest in dests:
        if home not in dest.parents:
            continue
        for ancestor in reversed(dest.parents):
            if ancestor == home or home not in ancestor.parents:
                continue
            if any(ancestor == d or d in ancestor.parents for d in dests):
                break                    # ほかのマウントの中（その先も、中なので見ない）
            if ancestor not in targets:
                targets.append(ancestor)
    return [a for t in targets for a in ("--tmpfs", f"{t}:uid={uid},gid={gid},mode=0700")]


def build_run_args(worktrees, config, home, environ, uid, gid, image=IMAGE, command=None, extra=(), tty=True,
                   warn=lambda msg: None):
    """docker run の引数（"docker" は含まない）。worktrees の1つ目が作業ディレクトリ。"""
    if not worktrees:
        raise SbxdError("-w に、worktree を1つ以上指定してください")
    args = ["run", "--rm", "--init", *(["--interactive", "--tty"] if tty else []),
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--read-only",
            "--pids-limit", str(PIDS_LIMIT),
            "--user", f"{uid}:{gid}",
            "--tmpfs", "/tmp",
            "--env", f"HOME={home}",       # ホストと同じパス（steering や設定の ~/... が、同じ場所を指す）。中身は空の tmpfs
            "--env", "LANG=C.UTF-8",       # ロケールがないと、Ruby などが US-ASCII で読む（日本語を含むファイルで失敗する）
            "--tmpfs", f"{home}:uid={uid},gid={gid},mode=0700",
            "-v", f"{SHIMS_SRC}:{SHIMS_DIR}:ro"]
    for name in (*BASE_PASS_ENV, *(n for n in config.pass_env if n not in BASE_PASS_ENV)):
        if name in environ:
            args += ["--env", f"{name}={environ[name]}"]
    for entries, mode, label in ((config.ro, "ro", "ro"), (config.rw, "rw", "rw")):
        from .links import home_relative          # links は dockerargs を使わないが、循環を避けて関数の中で読む
        mount_args, warnings = home_mounts(entries, home, mode, label, home_relative(config.deny),
                                           home_relative(config.deny_exceptions))
        args += mount_args
        for w in warnings:
            warn(w)
    for wt in worktrees:
        src = os.path.realpath(expand(wt, home))
        if not os.path.isdir(src):
            raise SbxdError(f"{wt}: ディレクトリではありません")
        check_bind(src)
        args += _bind(src, "rw")
    args += git_mount_args([os.path.realpath(expand(wt, home)) for wt in worktrees])
    args += list(extra)
    args += home_intermediate_tmpfs(args, home, uid, gid)
    args += ["--workdir", os.path.realpath(expand(worktrees[0], home)), image]
    args += list(command or ["bash"])
    return args
