"""Ruby と gem のキャッシュ。

- Ruby 本体: ~/.cache/sbxd/rbenv/versions/<版>（読み取り専用でバインド）。sbxd prepare <版> で、イメージの中でビルドして入れる。
- gem: 版ごとに共有（~/.cache/sbxd/bundle/<版>、書き込み可）。Mac では named volume も選べる。
- 同時の bundle install は、コンテナ内の bundle の薄いラッパー（sandboxd/shims/bundle）が flock で防ぐ。
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

from .config import SbxdError

RUBIES_DIR = "/opt/rbenv-src/versions"   # コンテナ内。ビルド時と実行時で同じパスにする（Ruby が接頭辞を覚えているため）。RBENV_ROOT の versions にあたる
BUNDLE_DIR = "/opt/sbxd/bundle"
SHIMS_DIR = "/opt/sbxd/shims"
SHIMS_SRC = Path(__file__).resolve().parent / "shims"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?$")


def cache_root(environ=None):
    environ = os.environ if environ is None else environ
    return Path(environ.get("SBXD_CACHE") or Path.home() / ".cache/sbxd")


def detect_version(worktree):
    """worktree の .ruby-version の版。なければ None。"""
    path = Path(worktree) / ".ruby-version"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip().splitlines()
    version = (text[0].strip() if text else "")
    version = version.removeprefix("ruby-")
    if not VERSION_RE.match(version):
        raise SbxdError(f"{path}: Ruby の版を読み取れません: {version!r}")
    return version


def check_version(version):
    if not VERSION_RE.match(version or ""):
        raise SbxdError(f"Ruby の版が不正です: {version!r}")
    return version


def ruby_installed(version, cache):
    return (Path(cache) / "rbenv/versions" / version / "bin/ruby").is_file()


def ruby_run_args(version, cache, bundle_mode="bind"):
    """実行時の docker run の引数（Ruby の読み取り専用バインド、gem の置き場、PATH など）。"""
    check_version(version)
    cache = Path(cache)
    if not ruby_installed(version, cache):
        raise SbxdError(f"Ruby {version} がありません。sbxd prepare {version} で入れてください")
    if bundle_mode == "volume":
        bundle_src = f"sbxd-bundle-{version}"
    else:
        bundle = cache / "bundle" / version
        bundle.mkdir(parents=True, exist_ok=True)     # docker に作らせると root のものになる
        bundle_src = str(bundle)
    path = f"{SHIMS_DIR}:{RUBIES_DIR}/{version}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    return ["-v", f"{cache / 'rbenv/versions' / version}:{RUBIES_DIR}/{version}:ro",
            "-v", f"{bundle_src}:{BUNDLE_DIR}:rw",
            "-v", f"{SHIMS_SRC}:{SHIMS_DIR}:ro",
            "--env", f"PATH={path}",
            "--env", f"BUNDLE_PATH={BUNDLE_DIR}",
            "--env", "BUNDLE_APP_CONFIG=/tmp/.bundle",
            "--env", "BUNDLE_USER_HOME=/tmp/.bundle-user"]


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
