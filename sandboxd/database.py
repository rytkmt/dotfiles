"""PostgreSQL と Redis の中継、専用ロールの資格情報、設定ファイルの差し替え、スロット。

- 中継のコンテナ（relay_out.py）が、ホストの PostgreSQL と Redis へつなぐ。PostgreSQL は、専用ロールと、
  スロットの DB（<database_prefix>91〜99）と postgres だけを通す。
- コンテナの中の 127.0.0.1 の 5432 と 6379 は、起動ラッパー（sbxd-init）が中継のコンテナへ転送する。
- 設定ファイル（config/settings/test.local.yml など）の db.user と db.password は、専用ロールに差し替えた複製を
  run ディレクトリ（秘密の置き場）に作り、元のファイルの上に読み取り専用で重ねる（元のファイルは変えない）。
"""
import json
import os
import re
import stat
import tomllib
from pathlib import Path

from .cleanup import owner_label_args
from .config import SbxdError

RELAY_SRC = Path(__file__).resolve().parent / "relay_out.py"
FORWARD_PG_PORT = 5432            # コンテナ内で、127.0.0.1 に待ち受けるポート（アプリの設定を変えない）
FORWARD_REDIS_PORT = 6379
SLOT_KEY_PREFIX = "sbxd-"


def credentials_path(environ, home):
    return Path(environ.get("SBXD_DB_CREDENTIALS") or Path(home) / ".config/sbxd/db.toml")


def ensure_credentials(path, legacy):
    """資格情報のパス。なければ、sbx のものを、初回だけ（権限 600 で）コピーする。どちらもなければ SbxdError。"""
    path = Path(path)
    if path.is_file():
        return path
    if Path(legacy).is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Path(legacy).read_bytes())
        return path
    raise SbxdError(f"DB の資格情報がありません: {path}（ansible の sandbox_db ロールで作成してください）")


def load_credentials(path):
    """専用ロールの (ユーザー名, パスワード)。権限が緩い、形式が不正なときは失敗する（値は表示しない）。"""
    path = Path(path)
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise SbxdError(f"{path} の権限が緩すぎます（600 にしてください）")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise SbxdError(f"{path}: TOML の書式が不正です（{e}）")
    user, password = data.get("user"), data.get("password")
    if not isinstance(user, str) or not isinstance(password, str) or not user or not password:
        raise SbxdError(f"{path}: user と password（文字列）が必要です")
    if not re.fullmatch(r"[a-z_][a-z0-9_]*", user):
        raise SbxdError(f"{path}: user は、小文字・数字・アンダースコアにしてください")
    return user, password


def allowed_databases(db):
    return [*(f"{db.database_prefix}{n}" for n in range(db.slot_min, db.slot_max + 1)), "postgres"]


def patch_settings_yaml(text, user, password):
    """設定ファイルの db: ブロックの user と password を差し替える。

    YAML のライブラリを使わず、行を直接書き換える（標準ライブラリだけにするため）。
    トップレベルの db: の下に、同じ字下げで user / password がある形を想定し、そうでなければ失敗する。
    値は JSON の文字列（YAML でも同じ意味）で書く。
    """
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if re.match(r"^db:\s*(#.*)?$", line)), None)
    if start is None:
        raise SbxdError("設定ファイルに、トップレベルの db: ブロックがありません")
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][0] in " \t#"):
        end += 1
    body = [i for i in range(start + 1, end) if lines[i].strip() and not lines[i].lstrip().startswith("#")]
    if not body:
        raise SbxdError("設定ファイルの db: ブロックが空です")
    indent = re.match(r"^(\s+)", lines[body[0]]).group(1)
    values = {"user": user, "password": password}
    seen = set()
    for i in body:
        m = re.match(rf"^{re.escape(indent)}(user|password):", lines[i])
        if m:
            eol = "\r\n" if lines[i].endswith("\r\n") else "\n"
            lines[i] = f"{indent}{m.group(1)}: {json.dumps(values[m.group(1)])}{eol}"
            seen.add(m.group(1))
    missing = [k for k in ("user", "password") if k not in seen]
    if missing:
        last = body[-1]
        if not lines[last].endswith("\n"):
            lines[last] += "\n"
        lines[last + 1:last + 1] = [f"{indent}{k}: {json.dumps(values[k])}\n" for k in missing]
    return "".join(lines)


def find_targets(worktrees, settings_files):
    """差し替える設定ファイルの実体（リンクならリンク先）。どの worktree にもなければ失敗する。"""
    targets = []
    for wt in worktrees:
        for rel in settings_files:
            path = Path(wt) / rel
            if path.is_file():
                real = Path(os.path.realpath(path))
                if real not in targets:
                    targets.append(real)
    if not targets:
        raise SbxdError(f"[db] の settings_files が、どの worktree にも見つかりません: {', '.join(settings_files)}")
    return targets


def slot_dir(environ, home):
    """サンドボックス専用の slotlock の SQLite を置くディレクトリ（ホストの pspe のものとは別）。"""
    return Path(environ.get("XDG_DATA_HOME") or Path(home) / ".local/share") / "sbxd" / "slotlock"


def slot_key(worktree):
    return re.sub(r"[^A-Za-z0-9_.-]", "_", SLOT_KEY_PREFIX + Path(worktree).name)


def relay_name(session):
    return f"sbxd-relay-{session}"


def relay_run_args(net_name, session, image, db, pg_user, uid, gid):
    """中継のコンテナ（内部ネットワークで起動し、あとで外向きにもつなぐ）の docker run の引数。"""
    databases = [a for name in allowed_databases(db) for a in ("--pg-database", name)]
    return ["run", "--detach", "--init", "--name", relay_name(session), "--network", net_name,
            "--label", f"sbxd.session={session}", *owner_label_args(),
            "--add-host", f"{db.host}:host-gateway",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "--pids-limit", "256", "--user", f"{uid}:{gid}", "--tmpfs", "/tmp",
            "-v", f"{RELAY_SRC}:/opt/sbxd/relay_out.py:ro",
            image, "python3", "/opt/sbxd/relay_out.py", "--pg-user", pg_user, *databases,
            f"pg:tcp:0.0.0.0:{FORWARD_PG_PORT}={db.host}:{db.pg_port}",
            f"tcp:0.0.0.0:{FORWARD_REDIS_PORT}={db.host}:{db.redis_port}"]


def forwards_env(session):
    """コンテナ内の起動ラッパーへの指示（127.0.0.1 の待ち受け → 中継のコンテナ）。"""
    name = relay_name(session)
    return f"{FORWARD_PG_PORT}={name}:{FORWARD_PG_PORT},{FORWARD_REDIS_PORT}={name}:{FORWARD_REDIS_PORT}"


def sandbox_args(session, db, worktree, directory):
    """サンドボックスの docker run の引数（転送の指示、スロットの環境変数と置き場）。秘密は含まない。"""
    return ["--env", f"SBXD_FORWARDS={forwards_env(session)}",
            "--env", f"SLOTLOCK_DB={directory}/slotlock.db",
            "--env", f"SLOTLOCK_KEY={slot_key(worktree)}",
            "--env", f"PSPE_MIN_SLOT={db.slot_min}", "--env", f"PSPE_MAX_SLOTS={db.slot_max}",
            "-v", f"{directory}:{directory}:rw"]


def override_mount_args(run_dir, targets):
    """差し替えた設定ファイル（run ディレクトリ内）を、元のファイルに重ねる docker run の引数。"""
    args = []
    for i, target in enumerate(targets):
        args += ["-v", f"{Path(run_dir) / f'db{i}.yml'}:{target}:ro"]
    return args


def write_overrides(run_dir, targets, user, password):
    """db.user と db.password を専用ロールに差し替えた設定ファイルの複製を、run ディレクトリに作る（権限 600）。"""
    for i, target in enumerate(targets):
        fd = os.open(Path(run_dir) / f"db{i}.yml", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(patch_settings_yaml(Path(target).read_text(encoding="utf-8"), user, password))
