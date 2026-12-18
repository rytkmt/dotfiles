"""PostgreSQL と Redis の中継と、専用ロールの資格情報（DB の種類や使い方に依らない部分）。

- 中継のコンテナ（relay_out.py）が、ホストの PostgreSQL と Redis へつなぐ。PostgreSQL は、専用ロールと、
  プラグインが指定した DB（pspe なら、スロットの DB と postgres）だけを通す。
- コンテナの中の 127.0.0.1 の 5432 と 6379 は、起動ラッパー（sbxd-init）が中継のコンテナへ転送する。
- スロット、設定ファイルの差し替えなど、DB の使い方は、プラグイン（dbplugins/）が受け持つ。
"""
import re
import stat
import tomllib
from pathlib import Path

from .cleanup import owner_label_args
from .config import SbxdError

RELAY_SRC = Path(__file__).resolve().parent / "relay_out.py"
FORWARD_PG_PORT = 5432            # コンテナ内で、127.0.0.1 に待ち受けるポート（アプリの設定を変えない）
FORWARD_REDIS_PORT = 6379


def credentials_path(environ, home):
    return Path(environ.get("SBXD_DB_CREDENTIALS") or Path(home) / ".config/sbxd/db.toml")


def load_credentials(path):
    """専用ロールの (ユーザー名, パスワード)。権限が緩い、形式が不正なときは失敗する（値は表示しない）。"""
    path = Path(path)
    if not path.is_file():
        raise SbxdError(f"DB の資格情報がありません: {path}（ansible の sandbox_db ロールで作成してください）")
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


def relay_name(session):
    return f"sbxd-relay-{session}"


def relay_run_args(net_name, session, image, db, databases, pg_user, uid, gid):
    """中継のコンテナ（内部ネットワークで起動し、あとで外向きにもつなぐ）の docker run の引数。

    databases: PostgreSQL で通す DB の名前（プラグインが決める）。
    """
    allowed = [a for name in databases for a in ("--pg-database", name)]
    return ["run", "--detach", "--init", "--name", relay_name(session), "--network", net_name,
            "--label", f"sbxd.session={session}", *owner_label_args(),
            "--add-host", f"{db.host}:host-gateway",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "--pids-limit", "256", "--user", f"{uid}:{gid}", "--tmpfs", "/tmp",
            "-v", f"{RELAY_SRC}:/opt/sbxd/relay_out.py:ro",
            image, "python3", "/opt/sbxd/relay_out.py", "--pg-user", pg_user, *allowed,
            f"pg:tcp:0.0.0.0:{FORWARD_PG_PORT}={db.host}:{db.pg_port}",
            f"tcp:0.0.0.0:{FORWARD_REDIS_PORT}={db.host}:{db.redis_port}"]


def forwards_env(session):
    """コンテナ内の起動ラッパーへの指示（127.0.0.1 の待ち受け → 中継のコンテナ）。"""
    name = relay_name(session)
    return f"{FORWARD_PG_PORT}={name}:{FORWARD_PG_PORT},{FORWARD_REDIS_PORT}={name}:{FORWARD_REDIS_PORT}"


def forwards_args(session):
    """サンドボックスの docker run の引数（転送の指示）。"""
    return ["--env", f"SBXD_FORWARDS={forwards_env(session)}"]
