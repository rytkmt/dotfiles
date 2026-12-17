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
from .dockerargs import build_run_args, check_bind, expand, path_env, prepare_nested_mount_points
from . import agents, beads, cleanup, clipboard, credentials, database, herdr, links, network, pick, profiles
from . import session as tmux_session
from . import ruby
from .ruby import cache_root, prepare


def _common_args(p):
    p.add_argument("-w", "--worktree", action="append", default=[], metavar="WORKTREE",
                   help="見せる worktree（複数可。1つ目が作業ディレクトリ）")
    p.add_argument("--mode", choices=network.MODES, default="enforce",
                   help="プロキシのモード。enforce: 許可リスト外を拒否（既定）、log: 全て通して記録（許可リストの洗い出し用）")
    p.add_argument("--profile", metavar="NAME", help="このプロファイルだけを、すべての worktree に使う（既定は worktree の名前で選ぶ）")
    p.add_argument("-v", "--verbose", action="store_true", help="見せるもの・見せないものの要約を表示する")
    p.add_argument("--dry-run", action="store_true", help="docker を実行せず、引数を表示する")


def parse_args(argv):
    p = argparse.ArgumentParser(prog="sbxd", usage="%(prog)s [オプション] -w WORKTREE... [-- AGENT_ARGS...]",
                                description="Docker で隔離した環境で、AI エージェント（Kiro）を動かす。コンテナの中で tmux を"
                                            "開き、1つ目のウィンドウでエージェントを、2つ目でシェルを開く。tmux を抜けると、コンテナは終わる。",
                                epilog="ほかのサブコマンド: sbxd exec -w WORKTREE -- COMMAND（コマンドを1つ実行する）、"
                                       "sbxd show（コンテナの中で、書き込み可の worktree を表示する）、sbxd clean（強制終了の残骸を消す）、sbxd build [--force]、"
                                       "sbxd prepare VERSION。")
    _common_args(p)
    p.add_argument("agent_args", nargs="*", metavar="AGENT_ARGS", help="エージェントに渡す引数（-- の後ろ。最初の指示など）")
    args = p.parse_args(argv)
    args.exec = False
    return args


def parse_exec_args(argv):
    p = argparse.ArgumentParser(prog="sbxd exec", usage="%(prog)s [オプション] -w WORKTREE... -- COMMAND [ARGS...]",
                                description="コンテナの中で、コマンドを1つ実行して終わる（tmux は使わない。テストやスクリプト用）。")
    _common_args(p)
    p.add_argument("command", nargs="+", help="コンテナの中で実行するコマンド（-- の後ろ）")
    args = p.parse_args(argv)
    args.exec = True
    return args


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


def parse_clean_args(argv):
    p = argparse.ArgumentParser(prog="sbxd clean", description="強制終了などで残った、コンテナ、ネットワーク、秘密の一時"
                                "ディレクトリを消す（動いているセッションのものは消さない）。sbxd の起動時にも、自動で行う。")
    p.add_argument("--dry-run", action="store_true", help="消さずに、消すものを表示する")
    return p.parse_args(argv)


def run_clean(args):
    removed = cleanup.clean(os.environ, dry_run=args.dry_run)
    for item in removed:
        print(("消します: " if args.dry_run else "消しました: ") + item)
    if not removed:
        print("残骸はありません")
    return 0


def image_extras(config, home):
    """設定の [image] extra を、絶対パスにする。"""
    return [expand(e, home) for e in config.image_extra]


def run_build(args):
    tag, built = ensure_image(force=args.force, extras=image_extras(load_config(), Path.home()))
    print(f"{'ビルドしました' if built else 'ビルド済みです（変更なし）'}: {tag}")
    return 0


EXPOSED_DIR = "/opt/sbxd/bin"


EXT_SHIMS_DIR = "/opt/sbxd/ext-shims"


def expose_shims_args(dirs, home, warn=lambda msg: None):
    """設定の [expose] shims のディレクトリを、読み取り専用で見せる引数と、PATH に足すコンテナ内のディレクトリ。"""
    args, paths = [], []
    for i, entry in enumerate(dirs):
        src = expand(entry, home)
        if not os.path.isdir(src):
            warn(f"[expose] shims の {entry} が見つかりません（コンテナに見せません）")
            continue
        check_bind(os.path.realpath(src))
        dest = f"{EXT_SHIMS_DIR}/{i}"
        args += ["-v", f"{os.path.realpath(src)}:{dest}:ro"]
        paths.append(dest)
    return args, paths


def expose_args(bins, home, warn=lambda msg: None):
    """設定の [expose] bins を、コンテナの PATH（/opt/sbxd/bin）に、読み取り専用で見せる引数。

    / か ~/ で始まるものはそのファイルを、名前だけのものはホストの PATH から探す。リンクは、実体を見せる。
    見つからないものは、警告して見せない。同じ名前のものは、先に書いたものを使う。
    """
    args, seen = [], set()
    for entry in bins:
        found = expand(entry, home) if entry.startswith(("/", "~/")) else shutil.which(entry)
        if not found or not os.path.isfile(found):
            warn(f"[expose] bins の {entry} が見つかりません（コンテナに見せません）")
            continue
        name = Path(found).name
        if name in seen:
            continue
        seen.add(name)
        check_bind(os.path.realpath(found))
        args += ["-v", f"{os.path.realpath(found)}:{EXPOSED_DIR}/{name}:ro"]
    return args


def agents_window_name(name):
    return name or agents.DEFAULT


def state_mounts(entries, home, root):
    """[mounts] state の各項目を、(sbxd 専用の実体, コンテナ内のパス, ディレクトリか) にする。"""
    out = []
    for entry in entries:
        rel = entry[2:].rstrip("/")
        out.append((Path(root) / rel, Path(home) / rel, entry.endswith("/")))
    return out


def prepare_state(pairs):
    """state の実体を、なければ作る（ディレクトリか、空のファイル）。docker に作らせると root のものになる。"""
    for src, _, is_dir in pairs:
        if is_dir:
            src.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            src.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not src.exists():
                src.touch(mode=0o600)


EXIT_SIGNALS = {signal.SIGHUP: 129, signal.SIGTERM: 143}


def install_exit_signals():
    """端末やペインを閉じたとき（SIGHUP）と、終了の要求（SIGTERM）でも、後始末（finally）を走らせる。

    herdr はワークスペースを閉じるとき、SIGHUP を何度か送り、そのあと SIGTERM を送る（2026-12 に確認）。2つ目以降の
    シグナルで、後始末の途中に SystemExit が起きないよう、最初のシグナルで、以後のシグナルを無視する。
    """
    def handler(signum, _frame):
        for s in EXIT_SIGNALS:
            signal.signal(s, signal.SIG_IGN)
        sys.exit(EXIT_SIGNALS[signum])

    for s in EXIT_SIGNALS:
        signal.signal(s, handler)


def run(args, environ=None, home=None):
    environ = os.environ if environ is None else environ
    home = Path(home or Path.home())
    uid, gid = os.getuid(), os.getgid()
    warn = lambda m: print(f"sbxd: {m}", file=sys.stderr)    # noqa: E731
    config = load_config()
    tty = sys.stdin.isatty()
    if not args.worktree:
        if args.exec or not tty:
            raise SbxdError("-w で worktree を指定してください（端末があれば、-w なしで fzf から選べます）")
        args.worktree = pick.pick_worktrees(Path.cwd(), environ, home)
    for wt in args.worktree:
        if not Path(os.path.expanduser(wt)).is_dir():
            raise SbxdError(f"{wt}: ディレクトリではありません")
    applied = profiles.resolve_profiles([os.path.realpath(os.path.expanduser(w)) for w in args.worktree], args.profile,
                                        profiles.profile_dir(environ, home))
    config, extra_rw, db_files = profiles.apply_profiles(config, applied)
    if args.dry_run:
        image = image_tag(extras=image_extras(config, home))
    else:
        image, built = ensure_image(extras=image_extras(config, home))
        if built:
            print(f"ビルドしました: {image}", file=sys.stderr)
    allowlist = network.allowlist_path(network.config_dir(environ, home))
    session = network.new_session()
    net = network.Net(session, *network.names(session))
    run_dir = credentials.run_dir_path(session, environ)
    worktrees = list(dict.fromkeys(os.path.realpath(os.path.expanduser(w)) for w in args.worktree))
    for rw in extra_rw:                          # プロファイルの [mounts] rw（書き込み可の worktree として足す）
        path = os.path.realpath(expand(rw, home))
        if not os.path.isdir(path):
            warn(f"見つからないため無視します: プロファイルの [mounts] rw の {rw}")
        elif path not in worktrees:
            worktrees.append(path)

    extra = network.sandbox_args(net) + credentials.run_args(run_dir, config.gitlab_host)
    agent = agents.get(config.agent_name)
    extra += agent.run_args(environ, home, config.agent_settings, warn=warn)
    extra += tmux_session.run_args(config.shell) + ["--env", f"SBXD_WORKSPACES={tmux_session.workspaces_env(worktrees)}"]
    state_pairs = state_mounts(config.state, home, agents.kiro.data_root(environ, home) / "state")
    for src, dest, _ in state_pairs:
        extra += ["-v", f"{src}:{dest}:rw"]
    cache = cache_root(environ)
    ruby_default = ruby.default_version(config.ruby_default, home)
    for message in ruby.missing_warnings(worktrees, ruby_default, cache):
        warn(message)
    extra += ruby.ruby_run_args(cache, config.bundle_cache, run_dir, ruby_default, uid, gid)
    shim_args, shim_paths = expose_shims_args(config.expose_shims, home, warn)
    extra += shim_args
    path_dirs = [*shim_paths, ruby.RBENV_SHIMS, ruby.RBENV_BIN]   # 拡張の shims を先に。版の選択は、コンテナの中の rbenv に任せる
    bins = list(config.expose_bins)
    beads_dbs = []
    if config.beads:                             # コンテナの中の bd（shims/bd が、direnv を通して実行する）と、その DB
        if not any(Path(b).name == "bd" for b in bins):
            bins.append("bd")
        beads_dbs = beads.databases(worktrees, environ, warn)
        extra += beads.run_args(beads_dbs, worktrees) + beads.role_args()
    extra += expose_args(bins, home, warn)
    path_dirs.append(EXPOSED_DIR)
    db_relay = db_user = db_password = targets = None
    if config.db and worktrees:
        cred_path = database.credentials_path(environ, home)
        try:
            db_user, db_password = database.load_credentials(cred_path)
        except SbxdError:
            if not args.dry_run:
                raise
            db_user = "<専用ロール>"
        targets = []
        for wt, files in db_files:               # プロファイルの settings_files は、その worktree にだけ
            for t in database.find_targets([wt] if wt else worktrees, files):
                if t not in targets:
                    targets.append(t)
        slots = database.slot_dir(environ, home)
        extra += database.sandbox_args(session, config.db, worktrees[0], slots)
        extra += database.override_mount_args(run_dir, targets)
        db_relay = database.relay_run_args(net.network, session, image, config.db, db_user, uid, gid)
    mounted = [*worktrees, *(os.path.realpath(expand(p, home)) for p in (*config.ro, *config.rw))]
    link_args, excluded_links, skipped_links = links.link_mount_args(worktrees, config.link_exclude, mounted, home,
                                                                     extra_denied=links.home_relative(config.deny),
                                                                     skip_targets=targets or [])
    extra += link_args
    if args.verbose or args.dry_run:
        summary = [f"プロファイル: {', '.join(f'{n}（{wt.name if wt else 'すべて'}）' for n, wt, _ in applied) or '(なし)'}",
                   f"書き込み可の worktree: {', '.join(worktrees)}",
                   f"見せるリンク先: {len(link_args) // 2} 件 / 除外したリンク: {', '.join(excluded_links) or '(なし)'}"]
        if config.db:
            summary.append(f"DB: 専用ロール、{config.db.database_prefix}{config.db.slot_min}〜{config.db.slot_max} と postgres、"
                           f"差し替える設定ファイル: {len(targets or [])} 件")
        if config.beads:
            summary.append(f"beads: {', '.join(beads_dbs) or '(DB なし)'}")
        if config.gitlab_host:
            summary.append(f"GitLab: {config.gitlab_host}")
        summary += [f"見せなかったリンク: {x}" for x in skipped_links]
        for line in summary:
            print(f"[sbxd] {line}", file=sys.stderr)
    extra += ["--env", f"PATH={path_env(*path_dirs)}"]
    if args.exec:
        command = args.command
    else:
        if not tty and not args.dry_run:
            raise SbxdError("端末がありません（tmux を開けません）。コマンドを実行するだけなら、sbxd exec を使ってください")
        command = tmux_session.tmux_command(agent.command(args.agent_args), window_name=agents_window_name(config.agent_name))
    docker_args = build_run_args(worktrees, config, home, environ, uid, gid,
                                 image=image, command=command, extra=extra, tty=args.dry_run or tty, warn=warn)
    if args.dry_run:
        cmds = [network.network_create_args(net), network.proxy_run_args(net, image, args.mode, allowlist, uid, gid),
                network.proxy_connect_args(net)]
        if db_relay:
            cmds += [db_relay, ["network", "connect", "bridge", database.relay_name(session)]]
        for cmd in (*cmds, docker_args):
            print(shlex.join(["docker", *cmd]))
        return 0
    install_exit_signals()
    net_started = mirror = broker = None
    try:
        removed = cleanup.clean(environ)         # 前に強制終了したセッションの残骸を、先に掃除する
        if removed:
            warn(f"前のセッションの残骸を掃除しました: {len(removed)} 件")
        agent.prepare(environ, home, config.agent_settings, warn=warn)
        prepare_state(state_pairs)
        credentials.create_run_dir(session, environ)
        credentials.materialize(run_dir, config, environ, home, warn=warn)
        if ruby_default:
            ruby.write_default(run_dir, ruby_default)
        if db_relay:
            database.slot_dir(environ, home).mkdir(parents=True, exist_ok=True)
            database.write_overrides(run_dir, targets, db_user, db_password)
        prepare_nested_mount_points(docker_args)
        net_started = network.start(session, image, args.mode, allowlist, uid, gid, db_relay=db_relay)
        if config.clipboard:                     # クリップボードの中継（内部ネットワークのゲートウェイ IP だけで待ち受ける）
            given = expand(config.clipboard_lemonade, home) if config.clipboard_lemonade else None
            if given and not os.access(given, os.X_OK):
                warn(f"[clipboard] lemonade の {config.clipboard_lemonade} が実行できません（PATH から探します）")
            backend = clipboard.find_backend(given)
            if backend is None:
                warn("ホストのクリップボードのコマンドが見つかりません（lemonade / pbcopy / wl-copy / xclip / xsel）。"
                     "クリップボードは使えません")
            else:
                broker = clipboard.Broker(network.gateway(net_started), backend).start()
                credentials.write_secret(run_dir, clipboard.TOKEN_ENV, broker.token)
                credentials.write_file(run_dir, clipboard.ADDRESS_FILE, broker.address + "\n")
        pane = None if args.exec else herdr.herdr_pane_id(environ)
        if pane:                                 # herdr のペインの中なら、エージェントの状態を herdr に表示する
            mirror = herdr.StateMirror(pane, network.box_name(session), agent.detect_state, agent.HERDR_AGENT)
            mirror.start()
        return subprocess.call(["docker", *docker_args])
    finally:
        credentials.remove_run_dir(run_dir)      # 秘密の削除を最優先にする（シグナルで終わるときも、最初に）
        if broker:
            broker.stop()
        by_signal = signal.getsignal(signal.SIGHUP) == signal.SIG_IGN    # install_exit_signals が、最初のシグナルで無視にする
        if net_started:
            if not by_signal:
                network.save_log(net_started, Path(environ.get("XDG_STATE_HOME") or home / ".local/state") / "sbxd/proxy.log")
            network.stop(net_started, detach=by_signal)
        if mirror:
            mirror.stop(release=not by_signal)   # ペインが閉じる途中なら、herdr への報告は省く


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv and argv[0] == "build":
            return run_build(parse_build_args(argv[1:]))
        if argv and argv[0] == "prepare":
            return run_prepare(parse_prepare_args(argv[1:]))
        if argv and argv[0] == "clean":
            return run_clean(parse_clean_args(argv[1:]))
        if argv and argv[0] == "exec":
            return run(parse_exec_args(argv[1:]))
        if argv and argv[0] == "show":
            code, text = tmux_session.show_workspaces(os.environ)
            print(text, file=sys.stdout if code == 0 else sys.stderr)
            return code
        return run(parse_args(argv))
    except SbxdError as e:
        print(f"sbxd: {e}", file=sys.stderr)
        return 2
