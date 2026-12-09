"""sbxd のコマンドライン。"""
import argparse
import os
import shlex
import signal
import subprocess
import sys
from pathlib import Path

from .build import ensure_image, image_tag
from .config import SbxdError, load_config
from .dockerargs import build_run_args
from . import credentials, network
from .ruby import cache_root, detect_version, prepare, ruby_run_args


def parse_args(argv):
    p = argparse.ArgumentParser(prog="sbxd", description="Docker で隔離した環境で Kiro を動かす。",
                                epilog="イメージのビルドは sbxd build [--force]、Ruby の準備は sbxd prepare VERSION。")
    p.add_argument("-w", "--worktree", action="append", default=[], metavar="WORKTREE",
                   help="見せる worktree（複数可。1つ目が作業ディレクトリ）")
    p.add_argument("--mode", choices=network.MODES, default="enforce",
                   help="プロキシのモード。enforce: 許可リスト外を拒否（既定）、log: 全て通して記録（許可リストの洗い出し用）")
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
    uid, gid = os.getuid(), os.getgid()
    if args.dry_run:
        image = image_tag()
    else:
        image, built = ensure_image()
        if built:
            print(f"ビルドしました: {image}", file=sys.stderr)
    allowlist = network.ensure_allowlist(network.config_dir(environ, home), home / ".config/sbx/allowlist.txt")
    session = network.new_session()
    net = network.Net(session, *network.names(session))
    run_dir = credentials.run_dir_path(session, environ)
    extra = network.sandbox_args(net) + credentials.run_args(run_dir, config.gitlab_host)
    version = detect_version(args.worktree[0]) if args.worktree and Path(args.worktree[0]).is_dir() else None
    if version:
        extra += ruby_run_args(version, cache_root(environ), config.bundle_cache)
    docker_args = build_run_args(args.worktree, config, home, environ, uid, gid,
                                 image=image, command=args.command, extra=extra,
                                 tty=args.dry_run or sys.stdin.isatty())
    if args.dry_run:
        for cmd in (network.network_create_args(net),
                    network.proxy_run_args(net, image, args.mode, allowlist, uid, gid),
                    network.proxy_connect_args(net), docker_args):
            print(shlex.join(["docker", *cmd]))
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(129))
    net_started = None
    try:
        credentials.create_run_dir(session, environ)
        credentials.materialize(run_dir, config, environ, home,
                                warn=lambda m: print(f"sbxd: {m}", file=sys.stderr))
        net_started = network.start(session, image, args.mode, allowlist, uid, gid)
        return subprocess.call(["docker", *docker_args])
    finally:
        credentials.remove_run_dir(run_dir)      # 秘密の削除を最優先にする
        if net_started:
            network.save_log(net_started, Path(environ.get("XDG_STATE_HOME") or home / ".local/state") / "sbxd/proxy.log")
            network.stop(net_started)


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
