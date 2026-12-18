"""Kiro（kiro-cli）。

- 認証: ホストの kiro-cli のデータ（data.sqlite3）を読み取り専用で開き、認証に関わる行だけを、sbxd 専用の
  ~/.local/share/sbxd/kiro-cli/data.sqlite3 へ、起動のたびにコピーする（ログインの作業なしで起動するため）。
  ホストのファイルには書き込まない。会話の記録（conversations、conversations_v2、history）はコピーしない。
  sbxd 専用の置き場を、コンテナの ~/.local/share/kiro-cli に書き込み可で見せる（ホストの置き場は見せない）。
- steering、skills、vendor_skills、agent（sandbox-d）、UI のテーマは、ホストの実体を、読み取り専用で見せる。
  ホストの ~/.kiro 全体は見せない（settings/cli.json、mcp.json、hooks などは渡さない）。
- コンテナの ~/.kiro は、sbxd 専用の ~/.local/share/sbxd/kiro を書き込み可で見せる（会話の記録、settings/cli.json
  のロックなど、Kiro が書くものは、ここに残る）。その上に、上の読み取り専用のものを重ねる。

設定（[agent] の中。どれも省略できる。~/.kiro の中の項目は、~/.kiro からの相対パス）:
    host_data = "~/.local/share/kiro-cli"   # ホストの kiro-cli のデータの場所（Mac は ~/Library/Application Support/kiro-cli）
    kiro_agent = "sandbox-d"                # kiro-cli chat --agent に渡す agent の名前
    ro = ["steering", "skills"]             # ~/.kiro の中で、読み取り専用で見せるもの（なければ警告する）
    ro_optional = ["vendor_skills", "agents/<kiro_agent>.json", "settings/kiro_cli_theme.json"]   # 同じく見せる。なくても警告しない（agent の JSON だけ警告する）
"""
import os
import re
import sqlite3
import sys
from pathlib import Path

from ..config import SbxdError

DEFAULT_AGENT = "sandbox-d"
DEFAULT_RO = ("steering", "skills")
DB_NAME = "data.sqlite3"
# コピーする行。auth_kv は全部（トークンとクライアント登録）、state は認証とプロファイルに関わるものだけ。
STATE_KEYS = ("api.codewhisperer.profile", "auth.idc.region", "auth.idc.start-url")
# sbxd 専用のファイルを初めて作るときに、行もコピーする表（スキーマの版の記録。ないと kiro-cli が作り直そうとする）
SCHEMA_TABLES = ("migrations",)
SETTINGS_KEYS = {"host_data", "kiro_agent", "ro", "ro_optional"}


def _check_relative_list(settings, key, source):
    value = settings.get(key)
    if value is None:
        return
    if not (isinstance(value, list) and all(isinstance(v, str) and v for v in value)):
        raise SbxdError(f"{source}: [agent] {key} は、文字列のリストにしてください")
    for v in value:
        if v.startswith("/") or ".." in Path(v).parts:
            raise SbxdError(f"{source}: [agent] {key} は、~/.kiro からの相対パスにしてください: {v}")


def check_settings(settings, source="config"):
    unknown = set(settings) - SETTINGS_KEYS
    if unknown:
        raise SbxdError(f"{source}: [agent] の知らない項目です（kiro）: {', '.join(sorted(unknown))}")
    value = settings.get("host_data")
    if value is not None and not (isinstance(value, str) and value.startswith(("/", "~/"))):
        raise SbxdError(f"{source}: [agent] host_data は、/ か ~/ で始まるパスにしてください")
    name = settings.get("kiro_agent")
    if name is not None and not (isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name)):
        raise SbxdError(f"{source}: [agent] kiro_agent は、英数字と _ . - の名前にしてください")
    _check_relative_list(settings, "ro", source)
    _check_relative_list(settings, "ro_optional", source)


def kiro_agent(settings):
    return settings.get("kiro_agent") or DEFAULT_AGENT


def ro_items(settings):
    """~/.kiro の中で、読み取り専用で見せるもの（なければ警告する）。"""
    return tuple(settings["ro"]) if "ro" in settings else DEFAULT_RO


def ro_optional_items(settings):
    """~/.kiro の中で、読み取り専用で見せるもの（なくても警告しない。agent の JSON だけ警告する）。"""
    if "ro_optional" in settings:
        return tuple(settings["ro_optional"])
    return ("vendor_skills", f"agents/{kiro_agent(settings)}.json", "settings/kiro_cli_theme.json")


def default_host_data(home):
    if sys.platform == "darwin":
        return Path(home) / "Library/Application Support/kiro-cli"
    return Path(home) / ".local/share/kiro-cli"


def host_data_dir(settings, home):
    value = settings.get("host_data")
    if value:
        return Path(home) / value[2:] if value.startswith("~/") else Path(value)
    return default_host_data(home)


def data_root(environ, home):
    """sbxd が持つ、作り直せないデータの置き場（~/.local/share/sbxd）。"""
    return Path(environ.get("XDG_DATA_HOME") or Path(home) / ".local/share") / "sbxd"


def _connect_ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)


def sync_auth(host_db, sbxd_db):
    """ホストの認証の行を、sbxd 専用のファイルへコピーする。コピーしたら True、ホストに認証がなければ False。"""
    host_db, sbxd_db = Path(host_db), Path(sbxd_db)
    if not host_db.is_file():
        return False
    src = _connect_ro(host_db)
    try:
        auth = src.execute("select key, value from auth_kv").fetchall()
        if not auth:
            return False
        marks = ",".join("?" * len(STATE_KEYS))
        state = src.execute(f"select key, value from state where key in ({marks})", STATE_KEYS).fetchall()
        fresh = not sbxd_db.exists()
        if fresh:
            schema = src.execute("select type, name, sql from sqlite_master where sql is not null").fetchall()
            schema_rows = {t: (src.execute(f'select * from "{t}"').fetchall(),
                               [c[1] for c in src.execute(f'pragma table_info("{t}")')])
                           for t in SCHEMA_TABLES if any(n == t for _, n, _ in schema)}
    except sqlite3.Error as e:
        raise SbxdError(f"{host_db}: Kiro のデータを読めません（{e}）")
    finally:
        src.close()

    if fresh:
        sbxd_db.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(sbxd_db, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    dst = sqlite3.connect(sbxd_db, timeout=10)
    try:
        with dst:
            if fresh:
                for kind, _name, sql in sorted(schema, key=lambda r: r[0] != "table"):   # 表を先に、索引を後に
                    dst.execute(sql)
                for table, (rows, cols) in schema_rows.items():
                    names = ",".join(f'"{c}"' for c in cols)
                    dst.executemany(f'insert into "{table}" ({names}) values ({",".join("?" * len(cols))})', rows)
            dst.execute("delete from auth_kv")                 # ホストでログインし直したときに、古い行を残さない
            dst.executemany("insert into auth_kv (key, value) values (?, ?)", auth)
            dst.executemany("insert or replace into state (key, value) values (?, ?)", state)
    except sqlite3.Error as e:
        raise SbxdError(f"{sbxd_db}: Kiro の認証を書き込めません（{e}）")
    finally:
        dst.close()
    os.chmod(sbxd_db, 0o600)
    return True


def prepare(environ, home, settings, warn=lambda msg: None):
    """置き場を作り（docker に作らせると root のものになる）、ホストの認証を取り込む。"""
    root = data_root(environ, home)
    for d in (root / "kiro-cli", root / "kiro"):
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 重ねる先（マウントポイント）を、先に作っておく（docker に作らせると、ホストに root のものが残る）
    for rel in (*ro_items(settings), *ro_optional_items(settings)):
        src = Path(home) / ".kiro" / rel
        if not src.exists():
            continue
        point = root / "kiro" / rel
        point.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if src.is_dir():
            point.mkdir(mode=0o700, exist_ok=True)
        elif not point.exists():
            point.touch(mode=0o600)
    host_db = host_data_dir(settings, home) / DB_NAME
    if not sync_auth(host_db, root / "kiro-cli" / DB_NAME):
        warn(f"ホストの Kiro の認証がありません（{host_db}）。ホストでログインするか、中で kiro-cli login してください")


def run_args(environ, home, settings, warn=lambda msg: None):
    """docker run の引数。ホストの kiro-cli のデータの置き場は含めない。"""
    home = Path(home)
    root = data_root(environ, home)
    args = ["-v", f"{root / 'kiro-cli'}:{home / '.local/share/kiro-cli'}:rw",
            "-v", f"{root / 'kiro'}:{home / '.kiro'}:rw"]
    agent = kiro_agent(settings)
    required = ro_items(settings)
    for rel in (*required, *ro_optional_items(settings)):
        src = home / ".kiro" / rel
        if src.exists():
            args += ["-v", f"{os.path.realpath(src)}:{src}:ro"]      # リンクは、実体を見せる
        elif rel in required:
            warn(f"~/.kiro/{rel} が見つかりません（Kiro に渡しません）")
        elif rel == f"agents/{agent}.json":
            warn(f"~/.kiro/{rel} が見つかりません（{agent} の agent は、dotfiles-private から作ります）")
    return args


def command(settings, extra_args=()):
    return ["kiro-cli", "chat", "--agent", kiro_agent(settings), *extra_args]


# ---- 画面からの状態の判定（herdr への状態表示に使う。sbx の detect_kiro_state の複製） ----
# herdr の Kiro 用の検出ルール（kiro.toml）の、主なものと同じ。
HERDR_AGENT = "kiro"
IDLE_RE = re.compile(r"(?i)^\s*[>›]\s*ask a question or describe a task(?:\s+(?:enter|↵))?\s*$")
APPROVAL_TITLE_RE = re.compile(r"(?i)\brequires\s+approval\b")
APPROVAL_OPTION_RE = re.compile(r"(?i)^\s*(?:[>❯]\s*)?(?:yes, single permission|trust, always allow in this session"
                                r"|no \(tab to edit\)|allow|always allow|deny|always deny)\s*$")
WORKING_WORDS = ("kiro is working", "type to steer", "ctrl+s to queue")


def detect_state(screen):
    """1つのペインの画面から、Kiro の状態（idle / working / blocked）を判定する。Kiro の画面でなければ None。"""
    lines = [line.rstrip() for line in (screen or "").splitlines() if line.strip()]
    if any(IDLE_RE.search(line) for line in lines[-4:]):
        return "idle"
    tail8 = lines[-8:]
    joined8 = "\n".join(tail8).lower()
    has_option = any(APPROVAL_OPTION_RE.search(line) for line in tail8)
    if has_option and (any(APPROVAL_TITLE_RE.search(line) for line in tail8) or "esc to close" in joined8):
        return "blocked"                     # ツールの承認（選択肢と、見出しか「esc to close」）
    if "to navigate" in joined8 and ("to submit" in joined8 or "esc to cancel" in joined8):
        return "blocked"                     # 質問のパネル（選択肢）
    if any(word in "\n".join(lines[-4:]).lower() for word in WORKING_WORDS):
        return "working"
    return None
