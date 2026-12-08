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


def image_tag(directory=DOCKER_DIR):
    return f"{REPOSITORY}:{context_hash(directory)}"


def image_exists(tag):
    r = subprocess.run(["docker", "image", "inspect", tag], capture_output=True)
    return r.returncode == 0


def ensure_image(directory=DOCKER_DIR, force=False, out=None):
    """タグのイメージがなければビルドする。タグを返す。"""
    tag = image_tag(directory)
    if not force and image_exists(tag):
        return tag, False
    r = subprocess.run(["docker", "build", "--tag", tag, str(directory)], stdout=out, stderr=out)
    if r.returncode != 0:
        raise SbxdError(f"docker build が失敗しました（終了コード {r.returncode}）")
    return tag, True
