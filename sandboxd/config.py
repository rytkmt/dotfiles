"""sbxd の設定ファイル（~/.config/sbxd/config.toml）の読み込み。sbx のコードは import しない。"""
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class SbxdError(Exception):
    pass


@dataclass
class DbConfig:
    """ホストの PostgreSQL と Redis への接続（専用ロールとスロットの DB だけを通す）。"""
    host: str = "host.docker.internal"     # 中継コンテナから見た、PostgreSQL と Redis の場所
    pg_port: int = 5432
    redis_port: int = 6379
    database_prefix: str = "test_db"       # スロットの DB 名は、これに番号を付けたもの（test_db91 など）
    slot_min: int = 91
    slot_max: int = 99
    settings_files: list = field(default_factory=list)   # db.user と db.password を、専用ロールに差し替える設定ファイル（worktree からの相対）


@dataclass
class Config:
    pass_env: list = field(default_factory=list)     # 値をそのまま渡す環境変数名
    secret_env: list = field(default_factory=list)   # 秘密の環境変数名（渡し方は別タスク。ここでは名前だけ持つ）
    ro: list = field(default_factory=list)           # 読み取り専用で見せるパス
    rw: list = field(default_factory=list)           # 書き込み可で見せるパス
    deny: list = field(default_factory=list)         # 基盤の一覧に足して、見せてはいけないもの（~/ で始まるパス。中を含む）
    deny_exceptions: list = field(default_factory=list)   # 見せてはいけないものの中でも、[mounts] ro / rw で見せてよいもの
    state: list = field(default_factory=list)        # sbxd 専用の書き込み可の領域（~ の下。末尾が / ならディレクトリ）
    shell: str = None                                # tmux で開くシェル（既定は /bin/bash）
    gitlab_host: str = None                          # glab と git（HTTPS）で使う GitLab のホスト名（会社固有の値。設定ファイルにだけ書く）
    gitlab_token_env: str = "GITLAB_TOKEN"           # 専用のトークンファイルがないときに、トークンを取るホストの環境変数名
    db: DbConfig = None
    agent_name: str = None                           # コンテナの中で動かす AI エージェント（既定は kiro）
    agent_settings: dict = field(default_factory=dict)   # [agent] の name 以外（エージェントごとに解釈する）
    link_exclude: list = field(default_factory=list)     # 見せないリンクのキーワード（production と staging は常に除外）
    bundle_cache: str = "bind"
    image_extra: list = field(default_factory=list)  # イメージに重ねる拡張（Dockerfile のあるディレクトリ。/ か ~/ で始まるパス）
    expose_bins: list = field(default_factory=list)  # コンテナの PATH（/opt/sbxd/bin）に、読み取り専用で見せるホストのコマンド
    expose_shims: list = field(default_factory=list)  # コンテナの PATH に足す、置き換えのコマンドのディレクトリ（基盤の shims のすぐ後ろ）
    beads: bool = False                              # [beads] enabled（コンテナの中で bd を使えるようにする。DB を書き込み可で見せるので、既定は無効）
    ruby_default: str = None                         # .ruby-version がない worktree で使う Ruby の版（省略時は、ホストの ~/.rbenv/version）
    clipboard: bool = False                          # クリップボードの中継（[clipboard] enabled。paste でホストの中身が読めるので、既定は無効）
    clipboard_lemonade: str = None                   # [clipboard] lemonade（PATH にないときの lemonade の場所。書けば最初に使う）                             # ホストの lemonade（[lemonade] を書いたとき。使うのは T12）                       # gem の置き場: bind（~/.cache/sbxd/bundle）か volume（named volume。Mac 向け）


def config_path():
    return Path(os.environ.get("SBXD_CONFIG") or Path.home() / ".config/sbxd/config.toml")


def _str_list(table, key, source, section):
    value = table.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise SbxdError(f"{source}: [{section}] {key} は、文字列のリストにしてください")
    return list(value)


def _int(table, key, default, source, low=1, high=65535):
    value = table.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise SbxdError(f"{source}: [db] {key} は、{low}〜{high} の整数にしてください")
    return value


def parse_db(table, source):
    unknown = set(table) - {"host", "pg_port", "redis_port", "database_prefix", "slot_min", "slot_max", "settings_files"}
    if unknown:
        raise SbxdError(f"{source}: [db] の知らない項目です: {', '.join(sorted(unknown))}")
    host = table.get("host", "host.docker.internal")
    if not (isinstance(host, str) and re.fullmatch(r"[A-Za-z0-9.-]+", host)):
        raise SbxdError(f"{source}: [db] host は、ホスト名にしてください")
    prefix = table.get("database_prefix", "test_db")
    if not (isinstance(prefix, str) and re.fullmatch(r"[a-z_][a-z0-9_]*", prefix)):
        raise SbxdError(f"{source}: [db] database_prefix は、小文字・数字・アンダースコアにしてください")
    db = DbConfig(host=host, pg_port=_int(table, "pg_port", 5432, source), redis_port=_int(table, "redis_port", 6379, source),
                  database_prefix=prefix, slot_min=_int(table, "slot_min", 91, source, 1, 9999),
                  slot_max=_int(table, "slot_max", 99, source, 1, 9999),
                  settings_files=_str_list(table, "settings_files", source, "db"))
    if db.slot_min > db.slot_max:
        raise SbxdError(f"{source}: [db] slot_min は slot_max 以下にしてください")
    for rel in db.settings_files:
        if rel.startswith("/") or ".." in Path(rel).parts:
            raise SbxdError(f"{source}: [db] settings_files は、worktree からの相対パスにしてください: {rel}")
    return db


def parse_expose(table, source, keys=("bins",)):
    """[expose] bins: / か ~/ で始まるパス（そのファイル）か、名前（ホストの PATH から探す）。"""
    if set(table) - set(keys):
        raise SbxdError(f"{source}: [expose] の知らない項目です: {', '.join(sorted(set(table) - set(keys)))}")
    bins = _str_list(table, "bins", source, "expose")
    for b in bins:
        if not (b.startswith(("/", "~/")) or re.fullmatch(r"[A-Za-z0-9_.+-]+", b)):
            raise SbxdError(f"{source}: [expose] bins は、/ か ~/ で始まるパスか、コマンドの名前にしてください: {b}")
    return bins


def parse_gitlab_table(table, source):
    """[gitlab] の (host, token_env)。"""
    host, token_env = table.get("host"), table.get("token_env", "GITLAB_TOKEN")
    if not (isinstance(host, str) and re.fullmatch(r"[A-Za-z0-9.-]+(:\d+)?", host)):
        raise SbxdError(f"{source}: [gitlab] host は、ホスト名（gitlab.example.com など）にしてください")
    if not (isinstance(token_env, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token_env)):
        raise SbxdError(f"{source}: [gitlab] token_env は、環境変数の名前にしてください")
    return host, token_env


def parse_config(data, source="config"):
    unknown = set(data) - {"env", "mounts", "cache", "gitlab", "db", "links", "agent", "shell", "clipboard", "ruby", "expose", "image", "beads"}
    if unknown:
        raise SbxdError(f"{source}: 知らない項目です: {', '.join(sorted(unknown))}")
    for name in ("env", "mounts", "cache", "gitlab", "db", "links", "agent", "shell", "clipboard", "ruby", "expose", "image", "beads"):
        if not isinstance(data.get(name, {}), dict):
            raise SbxdError(f"{source}: [{name}] はテーブルにしてください")
    env, mounts, cache = data.get("env", {}), data.get("mounts", {}), data.get("cache", {})
    gitlab = data.get("gitlab", {})
    db_table, links = data.get("db", {}), data.get("links", {})
    for section, table, keys in (("env", env, {"pass", "secrets"}), ("mounts", mounts, {"ro", "rw", "state", "deny", "deny_exceptions"}),
                                 ("cache", cache, {"bundle"}), ("gitlab", gitlab, {"host", "token_env"}),
                                 ("links", links, {"exclude"}), ("shell", data.get("shell", {}), {"path"})):
        unknown = set(table) - keys
        if unknown:
            raise SbxdError(f"{source}: [{section}] の知らない項目です: {', '.join(sorted(unknown))}")
    bundle_cache = cache.get("bundle", "bind")
    if bundle_cache not in ("bind", "volume"):
        raise SbxdError(f"{source}: [cache] bundle は、bind か volume にしてください")
    host, token_env = parse_gitlab_table(gitlab, source) if "host" in gitlab else (None, gitlab.get("token_env", "GITLAB_TOKEN"))
    if not (isinstance(token_env, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token_env)):
        raise SbxdError(f"{source}: [gitlab] token_env は、環境変数の名前にしてください")
    clip = data.get("clipboard", {})
    if set(clip) - {"enabled", "lemonade"}:
        raise SbxdError(f"{source}: [clipboard] の知らない項目です: {', '.join(sorted(set(clip) - {'enabled', 'lemonade'}))}")
    clip_enabled = clip.get("enabled", False)
    if not isinstance(clip_enabled, bool):
        raise SbxdError(f"{source}: [clipboard] enabled は、true か false にしてください")
    clip_lemonade = clip.get("lemonade")
    if clip_lemonade is not None and not (isinstance(clip_lemonade, str) and clip_lemonade.startswith(("/", "~/"))):
        raise SbxdError(f"{source}: [clipboard] lemonade は、/ か ~/ で始まるパスにしてください")
    expose_bins = parse_expose(data.get("expose", {}), source, keys=("bins", "shims"))
    expose_shims = _str_list(data.get("expose", {}), "shims", source, "expose")
    for d in expose_shims:
        if not d.startswith(("/", "~/")):
            raise SbxdError(f"{source}: [expose] shims は、/ か ~/ で始まるディレクトリにしてください: {d}")
    beads = data.get("beads", {})
    if set(beads) - {"enabled"}:
        raise SbxdError(f"{source}: [beads] の知らない項目です: {', '.join(sorted(set(beads) - {'enabled'}))}")
    beads_enabled = beads.get("enabled", False)
    if not isinstance(beads_enabled, bool):
        raise SbxdError(f"{source}: [beads] enabled は、true か false にしてください")
    image = data.get("image", {})
    if set(image) - {"extra"}:
        raise SbxdError(f"{source}: [image] の知らない項目です: {', '.join(sorted(set(image) - {'extra'}))}")
    image_extra = _str_list(image, "extra", source, "image")
    for e in image_extra:
        if not e.startswith(("/", "~/")):
            raise SbxdError(f"{source}: [image] extra は、/ か ~/ で始まるパスにしてください: {e}")
    ruby = data.get("ruby", {})
    if set(ruby) - {"default"}:
        raise SbxdError(f"{source}: [ruby] の知らない項目です: {', '.join(sorted(set(ruby) - {'default'}))}")
    ruby_default = ruby.get("default")
    if ruby_default is not None and not (isinstance(ruby_default, str) and re.fullmatch(r"\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?", ruby_default)):
        raise SbxdError(f"{source}: [ruby] default は、3.4.13 のような版にしてください")
    shell = data.get("shell", {}).get("path")
    if shell is not None and not (isinstance(shell, str) and shell.startswith("/")):
        raise SbxdError(f"{source}: [shell] path は、絶対パスにしてください")
    deny = _str_list(mounts, "deny", source, "mounts")
    deny_exceptions = _str_list(mounts, "deny_exceptions", source, "mounts")
    for name, entries in (("deny", deny), ("deny_exceptions", deny_exceptions)):
        for entry in entries:
            if not entry.startswith("~/") or entry.rstrip("/") == "~" or ".." in Path(entry[2:]).parts:
                raise SbxdError(f"{source}: [mounts] {name} は、~/ で始まる、ホームの中のパスにしてください: {entry}")
    state = _str_list(mounts, "state", source, "mounts")
    for entry in state:
        if not entry.startswith("~/") or entry.rstrip("/") == "~" or ".." in Path(entry[2:]).parts:
            raise SbxdError(f"{source}: [mounts] state は、~/ で始まる、ホームの中のパスにしてください: {entry}")
    agent = dict(data.get("agent", {}))
    agent_name = agent.pop("name", None)
    if agent_name is not None and not (isinstance(agent_name, str) and agent_name):
        raise SbxdError(f"{source}: [agent] name は、文字列にしてください")
    from . import agents                                  # 循環 import を避ける（agents が config を使う）
    agents.get(agent_name).check_settings(agent, source)
    return Config(pass_env=_str_list(env, "pass", source, "env"),
                  secret_env=_str_list(env, "secrets", source, "env"),
                  ro=_str_list(mounts, "ro", source, "mounts"),
                  rw=_str_list(mounts, "rw", source, "mounts"), state=state, shell=shell,
                  deny=deny, deny_exceptions=deny_exceptions,
                  db=parse_db(db_table, source) if "db" in data else None,
                  link_exclude=_str_list(links, "exclude", source, "links"),
                  agent_name=agent_name, agent_settings=agent,
                  gitlab_host=host, gitlab_token_env=token_env, bundle_cache=bundle_cache, clipboard=clip_enabled, clipboard_lemonade=clip_lemonade, ruby_default=ruby_default, beads=beads_enabled,
                  expose_bins=expose_bins, expose_shims=expose_shims, image_extra=image_extra)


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
