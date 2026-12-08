"""sbxd のコマンドライン。"""
import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

from .build import ensure_image, image_tag
from .config import SbxdError, load_config
from .dockerargs import build_run_args
from .ruby import cache_root, detect_version, prepare, ruby_run_args


def parse_args(argv):
    p = argparse.ArgumentParser(prog="sbxd", description="Docker で隔離した環境で Kiro を動かす。",
                                epilog="イメージのビルドは sbxd build [--force]、Ruby の準備は sbxd prepare VERSION。")
    p.add_argument("-w", "--worktree", action="append", default=[], metavar="WORKTREE",
                   help="見せる worktree（複数可。1つ目が作業ディレクトリ）")
    p.add_argument("--dry-run", action="store_true", help="docker を実行せず、引数を表示する")
    p.add_argument("command", nargs="*", help="コンテナ内で実行するコマンド（-- の後ろ）")
    return p.parse_args(argv)


def parse_build_args(argv):
    p = argparse.ArgumentParser(prog="sbxd build", description="イメージをビルドする（入力が同じなら、ビルドしない）。")
    p.add_argument("--force", action="store_true", help="同じ入力でも、ビルドし直す")
    return p.parse_args(argv)


def parse_prepare_args(argv):
    p = argparse.ArgumentParser(prog="sbxd prepare", description="Ruby の版を、キャッシュに入れる（外へ自由に通信する）。")
    p.add_argument("version", help="例: 3.4.13")
    return p.parse_args(argv)


def run_prepare(args):
    image, _ = ensure_image()
    done = prepare(args.version, cache_root(), image, os.getuid(), os.getgid())
    print(f"Ruby {args.version} を{'入れました' if done else '入れ済みです'}")
    return 0


def run_build(args):
    tag, built = ensure_image(force=args.force)
    print(f"{'ビルドしました' if built else 'ビルド済みです（変更なし）'}: {tag}")
    return 0


def run(args, environ=None, home=None):
    environ = os.environ if environ is None else environ
    home = Path(home or Path.home())
    config = load_config()
    if args.dry_run:
        image = image_tag()
    else:
        image, built = ensure_image()
        if built:
            print(f"ビルドしました: {image}", file=sys.stderr)
    extra = []
    version = detect_version(args.worktree[0]) if args.worktree and Path(args.worktree[0]).is_dir() else None
    if version:
        extra = ruby_run_args(version, cache_root(environ), config.bundle_cache)
    docker_args = build_run_args(args.worktree, config, home, environ, os.getuid(), os.getgid(),
                                 image=image, command=args.command, extra=extra,
                                 tty=args.dry_run or sys.stdin.isatty())
    if args.dry_run:
        print(shlex.join(["docker", *docker_args]))
        return 0
    return subprocess.call(["docker", *docker_args])


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv and argv[0] == "build":
            return run_build(parse_build_args(argv[1:]))
        if argv and argv[0] == "prepare":
            return run_prepare(parse_prepare_args(argv[1:]))
        return run(parse_args(argv))
    except SbxdError as e:
        print(f"sbxd: {e}", file=sys.stderr)
        return 2
