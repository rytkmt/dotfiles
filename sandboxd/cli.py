"""sbxd のコマンドライン。"""
import argparse
import os
import shlex
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from .build import ensure_image, image_tag
from .config import SbxdError, load_config
from .dockerargs import build_run_args, expand, path_env
from . import agents, credentials, database, links, network
from .ruby import cache_root, detect_version, prepare, ruby_bin_dir, ruby_run_args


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


REPO_BIN = Path(__file__).resolve().parents[1] / "bin"
EXPOSED_DIR = "/opt/sbxd/bin"
EXPOSED_REPO_BINS = ("pspe",)
EXPOSED_HOST_BINS = ("slotlock", "slotlock-herdr")     # pspe が使う（ホストの実行ファイルを、読み取り専用で見せる）


def exposed_bin_args():
    """DB を使うときに、コンテナの PATH に出すコマンド（pspe と、それが使う slotlock）。"""
    args = []
    for name in EXPOSED_REPO_BINS:
        args += ["-v", f"{REPO_BIN / name}:{EXPOSED_DIR}/{name}:ro"]
    for name in EXPOSED_HOST_BINS:
        found = shutil.which(name)
        if found:
            args += ["-v", f"{os.path.realpath(found)}:{EXPOSED_DIR}/{name}:ro"]
    return args


def run(args, environ=None, home=None):
    environ = os.environ if environ is None else environ
    home = Path(home or Path.home())
    config = load_config()
    uid, gid = os.getuid(), os.getgid()
    warn = lambda m: print(f"sbxd: {m}", file=sys.stderr)    # noqa: E731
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
    worktrees = [os.path.realpath(w) for w in args.worktree]

    extra = network.sandbox_args(net) + credentials.run_args(run_dir, config.gitlab_host)
    agent = agents.get(config.agent_name)
    extra += agent.run_args(environ, home, config.agent_settings, warn=warn)
    path_dirs = []
    version = detect_version(worktrees[0]) if worktrees and Path(worktrees[0]).is_dir() else None
    if version:
        extra += ruby_run_args(version, cache_root(environ), config.bundle_cache)
        path_dirs.append(ruby_bin_dir(version))
    db_relay = db_user = db_password = targets = None
    if config.db and worktrees:
        cred_path = database.credentials_path(environ, home)
        try:
            if not args.dry_run:
                cred_path = database.ensure_credentials(cred_path, home / ".config/sbx/db.toml")
            db_user, db_password = database.load_credentials(cred_path)
        except SbxdError:
            if not args.dry_run:
                raise
            db_user = "<専用ロール>"
        targets = database.find_targets(worktrees, config.db.settings_files) if config.db.settings_files else []
        slots = database.slot_dir(environ, home)
        extra += database.sandbox_args(session, config.db, worktrees[0], slots)
        extra += database.override_mount_args(run_dir, targets) + exposed_bin_args()
        path_dirs.append(EXPOSED_DIR)
        db_relay = database.relay_run_args(net.network, session, image, config.db, db_user, uid, gid)
    mounted = [*worktrees, *(os.path.realpath(expand(p, home)) for p in (*config.ro, *config.rw))]
    link_args, _, _ = links.link_mount_args(worktrees, config.link_exclude, mounted, home, skip_targets=targets or [])
    extra += link_args          # 除外・見せなかったリンクの一覧は、sbxd show（T10）で出す
    extra += ["--env", f"PATH={path_env(*path_dirs)}"]
    docker_args = build_run_args(args.worktree, config, home, environ, uid, gid,
                                 image=image, command=args.command, extra=extra,
                                 tty=args.dry_run or sys.stdin.isatty())
    if args.dry_run:
        cmds = [network.network_create_args(net), network.proxy_run_args(net, image, args.mode, allowlist, uid, gid),
                network.proxy_connect_args(net)]
        if db_relay:
            cmds += [db_relay, ["network", "connect", "bridge", database.relay_name(session)]]
        for cmd in (*cmds, docker_args):
            print(shlex.join(["docker", *cmd]))
        return 0
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(129))
    net_started = None
    try:
        agent.prepare(environ, home, config.agent_settings, warn=warn)
        credentials.create_run_dir(session, environ)
        credentials.materialize(run_dir, config, environ, home, warn=warn)
        if db_relay:
            database.slot_dir(environ, home).mkdir(parents=True, exist_ok=True)
            database.write_overrides(run_dir, targets, db_user, db_password)
        net_started = network.start(session, image, args.mode, allowlist, uid, gid, db_relay=db_relay)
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
