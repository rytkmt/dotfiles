"""docker run の引数の組み立て。標準の守りを必ず付け、Docker のソケットのバインドは拒否する。"""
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


def _bind(src, mode):
    return ["-v", f"{src}:{src}:{mode}"]


def build_run_args(worktrees, config, home, environ, uid, gid, image=IMAGE, command=None, extra=(), tty=True):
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
    for name in config.pass_env:
        if name in environ:
            args += ["--env", f"{name}={environ[name]}"]
    for raw in config.ro:
        src = expand(raw, home)
        check_bind(src)
        args += _bind(src, "ro")
    for raw in config.rw:
        src = expand(raw, home)
        check_bind(src)
        args += _bind(src, "rw")
    for wt in worktrees:
        src = os.path.realpath(expand(wt, home))
        if not os.path.isdir(src):
            raise SbxdError(f"{wt}: ディレクトリではありません")
        check_bind(src)
        args += _bind(src, "rw")
    args += git_mount_args([os.path.realpath(expand(wt, home)) for wt in worktrees])
    args += list(extra)
    args += ["--workdir", os.path.realpath(expand(worktrees[0], home)), image]
    args += list(command or ["bash"])
    return args
