"""sbxd のコマンドライン。"""
import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

from .config import SbxdError, load_config
from .dockerargs import build_run_args


def parse_args(argv):
    p = argparse.ArgumentParser(prog="sbxd", description="Docker で隔離した環境で Kiro を動かす。")
    p.add_argument("-w", "--worktree", action="append", default=[], metavar="WORKTREE",
                   help="見せる worktree（複数可。1つ目が作業ディレクトリ）")
    p.add_argument("--dry-run", action="store_true", help="docker を実行せず、引数を表示する")
    p.add_argument("command", nargs="*", help="コンテナ内で実行するコマンド（-- の後ろ）")
    return p.parse_args(argv)


def run(args, environ=None, home=None):
    environ = os.environ if environ is None else environ
    home = Path(home or Path.home())
    config = load_config()
    docker_args = build_run_args(args.worktree, config, home, environ, os.getuid(), os.getgid(),
                                 command=args.command)
    if args.dry_run:
        print(shlex.join(["docker", *docker_args]))
        return 0
    return subprocess.call(["docker", *docker_args])


def main(argv=None):
    try:
        return run(parse_args(sys.argv[1:] if argv is None else argv))
    except SbxdError as e:
        print(f"sbxd: {e}", file=sys.stderr)
        return 2
