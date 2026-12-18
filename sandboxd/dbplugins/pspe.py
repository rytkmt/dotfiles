"""DB のプラグイン（Rails の pspe と slotlock のスロット、設定ファイルの差し替え）。

コア（database.py）は、ホストの PostgreSQL と Redis への中継のコンテナと、専用ロールの資格情報を受け持つ。
このモジュールは、その上に載る、アプリ側の使い方を受け持つ。

- スロット: pspe が使うテスト用の DB（<database_prefix>91〜99）。中継は、専用ロールと、この DB と postgres だけを通す。
  サンドボックス専用の slotlock の SQLite（ホストの pspe のものとは別）と、環境変数（SLOTLOCK_*、PSPE_*）を渡す。
- 設定ファイル（config/settings/test.local.yml など）の db.user と db.password は、専用ロールに差し替えた複製を
  run ディレクトリ（秘密の置き場）に作り、元のファイルの上に読み取り専用で重ねる（元のファイルは変えない）。

設定（[db] の中。コアの host、pg_port、redis_port、plugin 以外。どれも省略できる）:
    database_prefix = "test_db"              # スロットの DB 名は、これに番号を付けたもの
    slot_min = 91, slot_max = 99             # スロットの範囲
    settings_files = ["config/settings/test.local.yml"]   # 差し替える設定ファイル（worktree からの相対。プロファイルでは、その worktree だけ）
"""
import json
import os
import re
from pathlib import Path

from ..config import SbxdError, _int, _str_list

SLOT_KEY_PREFIX = "sbxd-"
DEFAULTS = {"database_prefix": "test_db", "slot_min": 91, "slot_max": 99, "settings_files": []}
PER_WORKTREE = ("settings_files",)       # プロファイルで、その worktree だけに適用する項目（プロファイルどうしの食い違いの検査から外す）


def check_settings(settings, source="config"):
    """設定の検証。既定値を補った辞書を返す。"""
    unknown = set(settings) - set(DEFAULTS)
    if unknown:
        raise SbxdError(f"{source}: [db] の知らない項目です: {', '.join(sorted(unknown))}")
    prefix = settings.get("database_prefix", DEFAULTS["database_prefix"])
    if not (isinstance(prefix, str) and re.fullmatch(r"[a-z_][a-z0-9_]*", prefix)):
        raise SbxdError(f"{source}: [db] database_prefix は、小文字・数字・アンダースコアにしてください")
    out = {"database_prefix": prefix,
           "slot_min": _int(settings, "slot_min", DEFAULTS["slot_min"], source, 1, 9999),
           "slot_max": _int(settings, "slot_max", DEFAULTS["slot_max"], source, 1, 9999),
           "settings_files": _str_list(settings, "settings_files", source, "db")}
    if out["slot_min"] > out["slot_max"]:
        raise SbxdError(f"{source}: [db] slot_min は slot_max 以下にしてください")
    for rel in out["settings_files"]:
        if rel.startswith("/") or ".." in Path(rel).parts:
            raise SbxdError(f"{source}: [db] settings_files は、worktree からの相対パスにしてください: {rel}")
    return out


def _merged(settings):
    return {**DEFAULTS, **settings}


def databases(settings):
    """中継が通す、PostgreSQL の DB（スロットの DB と postgres）。"""
    s = _merged(settings)
    return [*(f"{s['database_prefix']}{n}" for n in range(s["slot_min"], s["slot_max"] + 1)), "postgres"]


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


# ---- コアから呼ばれる口 ----

def setup(settings, worktrees, per_worktree, environ, home):
    """差し替える設定ファイルと、スロットの置き場を決める（書き込みはしない）。state を返す。

    per_worktree: [(worktree か None, {PER_WORKTREE の項目: 値})]。None は、すべての worktree が対象。
    """
    targets = []
    for wt, values in per_worktree:
        for t in find_targets([wt] if wt else worktrees, values.get("settings_files", [])):
            if t not in targets:
                targets.append(t)
    return {"targets": targets, "slots": slot_dir(environ, home)}


def run_args(state, settings, worktrees, run_dir):
    """サンドボックスの docker run の引数（スロットの環境変数と置き場、設定ファイルの重ね）。秘密は含まない。"""
    s, directory = _merged(settings), state["slots"]
    return ["--env", f"SLOTLOCK_DB={directory}/slotlock.db",
            "--env", f"SLOTLOCK_KEY={slot_key(worktrees[0])}",
            "--env", f"PSPE_MIN_SLOT={s['slot_min']}", "--env", f"PSPE_MAX_SLOTS={s['slot_max']}",
            "-v", f"{directory}:{directory}:rw",
            *override_mount_args(run_dir, state["targets"])]


def skip_targets(state):
    """別の仕組みで重ねるファイル（同じパスに2回バインドしないように、リンクの処理から外す）。"""
    return state["targets"]


def summary(settings, state):
    s = _merged(settings)
    return f"{s['database_prefix']}{s['slot_min']}〜{s['slot_max']} と postgres、差し替える設定ファイル: {len(state['targets'])} 件"


def prepare(state, run_dir, user, password):
    """起動の直前に、置き場を作り、差し替えた設定ファイルの複製を書く。"""
    state["slots"].mkdir(parents=True, exist_ok=True)
    write_overrides(run_dir, state["targets"], user, password)
