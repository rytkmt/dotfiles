"""sbxd の設定ファイル（~/.config/sbxd/config.toml）の読み込み。sbx のコードは import しない。"""
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class SbxdError(Exception):
    pass


@dataclass
class Config:
    pass_env: list = field(default_factory=list)     # 値をそのまま渡す環境変数名
    secret_env: list = field(default_factory=list)   # 秘密の環境変数名（渡し方は別タスク。ここでは名前だけ持つ）
    ro: list = field(default_factory=list)           # 読み取り専用で見せるパス
    rw: list = field(default_factory=list)           # 書き込み可で見せるパス
    bundle_cache: str = "bind"                       # gem の置き場: bind（~/.cache/sbxd/bundle）か volume（named volume。Mac 向け）


def config_path():
    return Path(os.environ.get("SBXD_CONFIG") or Path.home() / ".config/sbxd/config.toml")


def _str_list(table, key, source, section):
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise SbxdError(f"{source}: [{section}] {key} は、文字列のリストにしてください")
    return list(value)


def parse_config(data, source="config"):
    unknown = set(data) - {"env", "mounts", "cache"}
    if unknown:
        raise SbxdError(f"{source}: 知らない項目です: {', '.join(sorted(unknown))}")
    for name in ("env", "mounts", "cache"):
        if not isinstance(data.get(name, {}), dict):
            raise SbxdError(f"{source}: [{name}] はテーブルにしてください")
    env, mounts, cache = data.get("env", {}), data.get("mounts", {}), data.get("cache", {})
    for section, table, keys in (("env", env, {"pass", "secrets"}), ("mounts", mounts, {"ro", "rw"}),
                                 ("cache", cache, {"bundle"})):
        unknown = set(table) - keys
        if unknown:
            raise SbxdError(f"{source}: [{section}] の知らない項目です: {', '.join(sorted(unknown))}")
    bundle_cache = cache.get("bundle", "bind")
    if bundle_cache not in ("bind", "volume"):
        raise SbxdError(f"{source}: [cache] bundle は、bind か volume にしてください")
    return Config(pass_env=_str_list(env, "pass", source, "env"),
                  secret_env=_str_list(env, "secrets", source, "env"),
                  ro=_str_list(mounts, "ro", source, "mounts"),
                  rw=_str_list(mounts, "rw", source, "mounts"),
                  bundle_cache=bundle_cache)


def load_config(path=None):
    """設定ファイルを読む。なければ空の設定。書式が不正なら SbxdError。"""
    path = Path(path or config_path())
    if not path.is_file():
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise SbxdError(f"{path}: TOML の書式が不正です: {e}")
    return parse_config(data, str(path))
