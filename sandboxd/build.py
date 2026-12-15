"""イメージのビルド。入力（sandboxd/docker/ の中身）のハッシュをタグに含め、変更があるときだけ再ビルドする。"""
import hashlib
import subprocess
from pathlib import Path

from .config import SbxdError

DOCKER_DIR = Path(__file__).resolve().parent / "docker"
REPOSITORY = "sbxd"


def context_hash(directory=DOCKER_DIR):
    """ビルドの入力（ディレクトリ内の全ファイルの、相対パスと中身）のハッシュ（先頭12桁）。"""
    directory = Path(directory)
    h = hashlib.sha256()
    files = sorted(p for p in directory.rglob("*") if p.is_file())
    if not files:
        raise SbxdError(f"{directory}: ビルドの入力がありません")
    for p in files:
        h.update(str(p.relative_to(directory)).encode() + b"\0")
        h.update(p.read_bytes() + b"\0")
    return h.hexdigest()[:12]


def _extra_tag(base_tag, directory):
    """拡張の層のタグ。下の層のタグと、拡張のディレクトリの中身のハッシュから決める（どちらが変わっても、作り直す）。"""
    h = hashlib.sha256(f"{base_tag}\0{context_hash(directory)}".encode()).hexdigest()[:12]
    return f"{REPOSITORY}:ext-{h}"


def check_extras(extras):
    for d in extras:
        if not (Path(d) / "Dockerfile").is_file():
            raise SbxdError(f"[image] extra の {d} に Dockerfile がありません")


def image_tag(directory=DOCKER_DIR, extras=()):
    """使うイメージのタグ（拡張があれば、いちばん上の層のもの）。ビルドはしない。"""
    check_extras(extras)
    tag = f"{REPOSITORY}:{context_hash(directory)}"
    for d in extras:
        tag = _extra_tag(tag, d)
    return tag


def image_exists(tag):
    r = subprocess.run(["docker", "image", "inspect", tag], capture_output=True)
    return r.returncode == 0


def _build(tag, directory, out, build_args=()):
    args = [a for k, v in build_args for a in ("--build-arg", f"{k}={v}")]
    r = subprocess.run(["docker", "build", *args, "--tag", tag, str(directory)], stdout=out, stderr=out)
    if r.returncode != 0:
        raise SbxdError(f"docker build が失敗しました（{directory}。終了コード {r.returncode}）")


def ensure_image(directory=DOCKER_DIR, force=False, out=None, extras=()):
    """基盤のイメージと、拡張の層（[image] extra。書いた順に重ねる）を、なければビルドする。(タグ, ビルドしたか) を返す。

    拡張の Dockerfile は、ARG BASE と FROM ${BASE} で始める（BASE に、下の層のタグを渡す）。
    """
    check_extras(extras)
    tag, built = f"{REPOSITORY}:{context_hash(directory)}", False
    if force or not image_exists(tag):
        _build(tag, directory, out)
        built = True
    for d in extras:
        base, tag = tag, _extra_tag(tag, d)
        if force or built or not image_exists(tag):
            _build(tag, d, out, [("BASE", base)])
            built = True
    return tag, built
