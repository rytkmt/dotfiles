"""プロファイル（~/.config/sbxd/profiles/NAME.toml）と、既存の設定（~/.config/sbx/）の初回コピー。

WORKTREE ごとに、その名前（"app__feature" なら "app"）のプロファイルを読み、合わせて使う（app と core を渡せば、両方が効く）。
- [mounts] ro、rw、[links] exclude、[env] pass、secrets、[expose] bins は和にする（rw は、書き込み可の worktree として足す）
- [gitlab] と、[db] の settings_files 以外は、プロファイルどうし（と全体の設定）で食い違うと、エラー
- [db] の settings_files は、そのプロファイルの WORKTREE にだけ適用する
--profile NAME を指定すると、そのプロファイルだけを、すべての WORKTREE に使う。
"""
import os
import shutil
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from .config import DbConfig, SbxdError, _str_list, parse_db, parse_expose, parse_gitlab_table

PROFILE_SECTIONS = {"mounts": {"ro", "rw"}, "links": {"exclude"}, "env": {"pass", "secrets"},
                    "gitlab": {"host", "token_env"}, "db": None, "expose": {"bins"}}


@dataclass
class Profile:
    ro: list = field(default_factory=list)
    rw: list = field(default_factory=list)
    link_exclude: list = field(default_factory=list)
    pass_env: list = field(default_factory=list)
    secret_env: list = field(default_factory=list)
    expose_bins: list = field(default_factory=list)
    gitlab: tuple = None            # (host, token_env)
    db: DbConfig = None


def profile_dir(environ=None, home=None):
    environ = os.environ if environ is None else environ
    return Path(environ.get("SBXD_PROFILE_DIR") or Path(home or Path.home()) / ".config/sbxd/profiles")


def detect_profile_name(worktree):
    """'app__feature_x' → 'app'"""
    return Path(worktree).name.split("__")[0]


def parse_profile(data, source="profile"):
    unknown = set(data) - set(PROFILE_SECTIONS)
    if unknown:
        raise SbxdError(f"{source}: 知らない項目です: {', '.join(sorted(unknown))}")
    for name, keys in PROFILE_SECTIONS.items():
        table = data.get(name, {})
        if not isinstance(table, dict):
            raise SbxdError(f"{source}: [{name}] はテーブルにしてください")
        if keys is not None and set(table) - keys:
            raise SbxdError(f"{source}: [{name}] の知らない項目です: {', '.join(sorted(set(table) - keys))}")
    mounts, links, env = data.get("mounts", {}), data.get("links", {}), data.get("env", {})
    return Profile(ro=_str_list(mounts, "ro", source, "mounts"), rw=_str_list(mounts, "rw", source, "mounts"),
                   link_exclude=_str_list(links, "exclude", source, "links"),
                   pass_env=_str_list(env, "pass", source, "env"), secret_env=_str_list(env, "secrets", source, "env"),
                   expose_bins=parse_expose(data.get("expose", {}), source),
                   gitlab=parse_gitlab_table(data["gitlab"], source) if "gitlab" in data else None,
                   db=parse_db(data["db"], source) if "db" in data else None)


def load_profile(name, directory):
    """なければ None。書式が不正なら SbxdError。"""
    path = Path(directory) / f"{name}.toml"
    if not path.is_file():
        return None
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise SbxdError(f"{path}: TOML の書式が不正です: {e}")
    return parse_profile(data, str(path))


def resolve_profiles(worktrees, explicit, directory):
    """適用するプロファイルの一覧: [(名前, 対象の worktree か None, Profile)]。"""
    if explicit:
        profile = load_profile(explicit, directory)
        if profile is None:
            raise SbxdError(f"プロファイルが見つかりません: {Path(directory) / (explicit + '.toml')}")
        return [(explicit, None, profile)]
    out, cache = [], {}
    for wt in worktrees:
        name = detect_profile_name(wt)
        if name not in cache:
            cache[name] = load_profile(name, directory)
        if cache[name] is not None:
            out.append((name, Path(wt), cache[name]))
    return out


def _db_key(db):
    return {k: v for k, v in db.__dict__.items() if k != "settings_files"}


def apply_profiles(config, applied):
    """全体の設定に、プロファイルを合わせた設定と、(DB の設定ファイルを探す worktree か None, settings_files) の組を返す。"""
    merged = replace(config, ro=list(config.ro), rw=list(config.rw), link_exclude=list(config.link_exclude),
                     pass_env=list(config.pass_env), secret_env=list(config.secret_env),
                     expose_bins=list(config.expose_bins))
    db_files = [(None, list(config.db.settings_files))] if config.db and config.db.settings_files else []
    extra_rw = []
    for name, wt, p in applied:
        for attr, src in (("ro", p.ro), ("link_exclude", p.link_exclude), ("pass_env", p.pass_env),
                          ("secret_env", p.secret_env), ("expose_bins", p.expose_bins)):
            getattr(merged, attr).extend(v for v in src if v not in getattr(merged, attr))
        extra_rw += [v for v in p.rw if v not in extra_rw]
        if p.gitlab:
            current = (merged.gitlab_host, merged.gitlab_token_env) if merged.gitlab_host else None
            if current and current != p.gitlab:
                raise SbxdError(f"プロファイル {name}: [gitlab] が、ほかの設定と食い違います（{current[0]} と {p.gitlab[0]}）")
            merged.gitlab_host, merged.gitlab_token_env = p.gitlab
        if p.db:
            if merged.db is None:
                merged.db = replace(p.db, settings_files=[])
            elif _db_key(merged.db) != _db_key(p.db):
                raise SbxdError(f"プロファイル {name}: [db] の設定（接続先・スロット・ポート・DB 名）が、ほかの設定と食い違います")
            if p.db.settings_files:
                db_files.append((wt, list(p.db.settings_files)))
    return merged, extra_rw, db_files


def copy_legacy_config(sbxd_dir, sbx_dir):
    """sbxd の設定がなければ、sbx の config.toml と profiles/ を、初回だけコピーする（その後は同期しない）。コピーしたものを返す。"""
    sbxd_dir, sbx_dir = Path(sbxd_dir), Path(sbx_dir)
    copied = []
    if not (sbxd_dir / "config.toml").exists() and (sbx_dir / "config.toml").is_file():
        sbxd_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(os.path.realpath(sbx_dir / "config.toml"), sbxd_dir / "config.toml")
        copied.append(sbxd_dir / "config.toml")
    if not (sbxd_dir / "profiles").exists() and (sbx_dir / "profiles").is_dir():
        sbxd_dir.mkdir(parents=True, exist_ok=True)
        shutil.copytree(os.path.realpath(sbx_dir / "profiles"), sbxd_dir / "profiles")
        copied.append(sbxd_dir / "profiles")
    return copied
