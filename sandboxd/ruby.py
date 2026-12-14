"""Ruby と gem のキャッシュ。

- Ruby 本体: ~/.cache/sbxd/rbenv/versions（入れた版すべて）を、いつも読み取り専用で、コンテナの RBENV_ROOT/versions に見せる。
  版の選択は、コンテナの中の rbenv に任せる（worktree ごとの .ruby-version、cd したあとも効く）。
  入れるのは sbxd prepare <版>（イメージの中でビルドする）。
- 版が決まらないとき（.ruby-version がない）の既定は、RBENV_ROOT/version（ホストの ~/.rbenv/version か、設定の [ruby] default）。
  RBENV_VERSION は、.ruby-version に優先してしまうので、使わない。
- shims は、書き込み可の tmpfs に、起動ラッパー（shims/sbxd-init）が rbenv rehash で作る（ルートは読み取り専用のため）。
- gem: 1つの置き場（~/.cache/sbxd/bundle、書き込み可）を共有する。bundler が、中に ruby/<X.Y.0> の下位ディレクトリを作るので、
  Ruby の版（ABI）ごとに分かれる（3.4.10 と 3.4.13 は、同じ 3.4.0 を共有する）。Mac では named volume も選べる。
- 同時の bundle install は、コンテナ内の bundle の薄いラッパー（sandboxd/shims/bundle）が flock で防ぐ。
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

from .config import SbxdError

RBENV_ROOT = "/opt/rbenv-src"                 # コンテナ内（イメージの rbenv）。ビルド時と実行時で同じパスにする（Ruby が接頭辞を覚えているため）
RUBIES_DIR = f"{RBENV_ROOT}/versions"
RBENV_SHIMS = f"{RBENV_ROOT}/shims"
RBENV_BIN = f"{RBENV_ROOT}/bin"
BUNDLE_DIR = "/opt/sbxd/bundle"
BUNDLE_VOLUME = "sbxd-bundle"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?$")
VERSION_FILE = "rbenv-version"                # run ディレクトリの中の、既定の版のファイル名


def cache_root(environ=None):
    environ = os.environ if environ is None else environ
    return Path(environ.get("SBXD_CACHE") or Path.home() / ".cache/sbxd")


def read_version_file(path):
    """.ruby-version 形式のファイルの版。なければ None。形式が不正なら SbxdError。"""
    path = Path(path)
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip().splitlines()
    version = (text[0].strip() if text else "")
    version = version.removeprefix("ruby-")
    if not VERSION_RE.match(version):
        raise SbxdError(f"{path}: Ruby の版を読み取れません: {version!r}")
    return version


def detect_version(worktree):
    """worktree の .ruby-version の版。なければ None。"""
    return read_version_file(Path(worktree) / ".ruby-version")


def check_version(version):
    if not VERSION_RE.match(version or ""):
        raise SbxdError(f"Ruby の版が不正です: {version!r}")
    return version


def default_version(config_default, home):
    """.ruby-version がないときの既定の版。設定の [ruby] default、なければ、ホストの rbenv のグローバルの版。なければ None。"""
    if config_default:
        return check_version(config_default)
    try:
        return read_version_file(Path(home) / ".rbenv/version")
    except SbxdError:
        return None


def ruby_installed(version, cache):
    return (Path(cache) / "rbenv/versions" / version / "bin/ruby").is_file()


def missing_warnings(worktrees, default, cache):
    """キャッシュにない Ruby の版についての警告（sbxd prepare を案内する）。起動は止めない。"""
    out, seen = [], set()
    for wt in worktrees:
        try:
            version = detect_version(wt)
        except SbxdError as e:
            out.append(str(e))
            continue
        if version and version not in seen:
            seen.add(version)
            if not ruby_installed(version, cache):
                out.append(f"Ruby {version}（{Path(wt).name} の .ruby-version）がありません。sbxd prepare {version} で入れてください")
    if default and default not in seen and not ruby_installed(default, cache):
        out.append(f"既定の Ruby {default} がありません。.ruby-version がない worktree では、Ruby が使えません。sbxd prepare {default} で入れてください")
    if not default:
        out.append("既定の Ruby の版がありません（.ruby-version がない worktree では、Ruby が使えません）。"
                   "~/.rbenv/version か、設定の [ruby] default を決めてください")
    return out


def migrate_bundle_cache(cache):
    """版ごとの gem の置き場（bundle/<版>/ruby）を、共有の置き場（bundle/ruby）に、一度だけ移す。移したら、その版を返す。

    同じ絶対パス（/opt/sbxd/bundle）の下の ruby/<X.Y.0> なので、ディレクトリごとの移動で、そのまま使える。
    """
    root = Path(cache) / "bundle"
    if (root / "ruby").exists() or not root.is_dir():
        return None
    candidates = sorted((d for d in root.iterdir() if d.is_dir() and VERSION_RE.match(d.name) and (d / "ruby").is_dir()),
                        key=lambda d: [int(x) if x.isdigit() else 0 for x in re.split(r"[.-]", d.name)], reverse=True)
    if not candidates:
        return None
    (candidates[0] / "ruby").rename(root / "ruby")
    return candidates[0].name


def write_default(run_dir, version):
    """rbenv の既定の版のファイルを、run ディレクトリに書く（秘密ではない）。"""
    path = Path(run_dir) / VERSION_FILE
    path.write_text(check_version(version) + "\n", encoding="utf-8")
    return path


def ruby_run_args(cache, bundle_mode="bind", run_dir=None, default=None, uid=None, gid=None):
    """実行時の docker run の引数（Ruby の読み取り専用バインド、shims の tmpfs、gem の置き場、既定の版）。"""
    cache = Path(cache)
    versions = cache / "rbenv/versions"
    versions.mkdir(parents=True, exist_ok=True)           # docker に作らせると root のものになる
    if bundle_mode == "volume":
        bundle_src = BUNDLE_VOLUME
    else:
        migrate_bundle_cache(cache)
        bundle = cache / "bundle"
        bundle.mkdir(parents=True, exist_ok=True)
        bundle_src = str(bundle)
    owner = f",uid={uid},gid={gid}" if uid is not None else ""
    args = ["-v", f"{versions}:{RUBIES_DIR}:ro",
            "--tmpfs", f"{RBENV_SHIMS}:exec,mode=0755{owner}",
            "-v", f"{bundle_src}:{BUNDLE_DIR}:rw",
            "--env", f"RBENV_ROOT={RBENV_ROOT}", "--env", "SBXD_RBENV=1",
            "--env", f"BUNDLE_PATH={BUNDLE_DIR}",
            "--env", "BUNDLE_APP_CONFIG=/tmp/.bundle",
            "--env", "BUNDLE_USER_HOME=/tmp/.bundle-user"]
    if run_dir is not None and default:
        args += ["-v", f"{Path(run_dir) / VERSION_FILE}:{RBENV_ROOT}/version:ro"]
    return args


def prepare_args(version, cache, image, uid, gid):
    """Ruby をビルドして入れる docker run の引数。外へ自由に通信できる（準備の手順）。"""
    check_version(version)
    versions = Path(cache) / "rbenv/versions"
    return ["run", "--rm", "--init", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "--user", f"{uid}:{gid}", "--env", "HOME=/tmp",
            "--tmpfs", "/tmp:exec,size=4g",
            "-v", f"{versions}:{RUBIES_DIR}:rw",
            image, "/opt/rbenv-src/plugins/ruby-build/bin/ruby-build", version, f"{RUBIES_DIR}/{version}"]


def prepare(version, cache, image, uid, gid):
    check_version(version)
    versions = Path(cache) / "rbenv/versions"
    versions.mkdir(parents=True, exist_ok=True)
    if ruby_installed(version, cache):
        return False
    r = subprocess.call(["docker", *prepare_args(version, cache, image, uid, gid)])
    if r != 0:
        shutil.rmtree(versions / version, ignore_errors=True)    # 途中までのものを残さない
        raise SbxdError(f"Ruby {version} のビルドが失敗しました（終了コード {r}）")
    return True
