"""秘密と git の設定の渡し方。

秘密は、ホストの tmpfs の 0700 のディレクトリに一時ファイルとして置き、コンテナへ読み取り専用でバインドする。
コンテナ内の起動ラッパー（shims/sbxd-init）が、それを環境変数にして本体を exec する。
`docker run -e` と `--env-file` は使わない（`docker inspect` と `ps` に値が出るため）。
"""
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

from .config import SbxdError

CONTAINER_RUN_DIR = "/run/sbxd"
INIT = "/opt/sbxd/shims/sbxd-init"
NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
TOKEN_ENV_NAME = "GITLAB_TOKEN"        # コンテナ内で、credential helper と glab が読む名前


def run_base(environ):
    """秘密の置き場の親。Linux は $XDG_RUNTIME_DIR（tmpfs）、Mac は $TMPDIR。"""
    for key in ("XDG_RUNTIME_DIR", "TMPDIR"):
        d = environ.get(key)
        if d and os.path.isdir(d):
            return Path(d) / "sbxd"
    return Path("/tmp") / f"sbxd-{os.getuid()}"


def run_dir_path(session, environ):
    return run_base(environ) / session


def create_run_dir(session, environ):
    base = run_base(environ)
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(base, 0o700)
    path = base / session
    path.mkdir(mode=0o700)
    from .cleanup import write_owner           # 強制終了のあとの掃除（sbxd clean）が、持ち主を確かめるための印
    write_owner(path)
    (path / "secrets").mkdir(mode=0o700)
    return path


def remove_run_dir(path):
    shutil.rmtree(path, ignore_errors=True)


def write_secret(run_dir, name, value):
    if not NAME_RE.match(name):
        raise SbxdError(f"環境変数の名前が不正です: {name!r}")
    fd = os.open(Path(run_dir) / "secrets" / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value)


def write_file(run_dir, name, text):
    path = Path(run_dir) / name
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    return path


# ---- GitLab のトークン ----

def gitlab_token_path(environ, home):
    return Path(environ.get("SBXD_GITLAB_TOKEN_FILE") or Path(home) / ".config/sbxd/gitlab_token")


def load_gitlab_token(token_env, environ, home):
    """(トークン, 出どころの説明)。なければ (None, 理由)。値は表示しない。

    専用のトークンファイル（権限 600）を優先する。なければ、ホストの環境変数。
    """
    path = gitlab_token_path(environ, home)
    if path.is_file():
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise SbxdError(f"{path} の権限が緩すぎます（600 にしてください）")
        token = path.read_text(encoding="utf-8").strip()
        if not token:
            raise SbxdError(f"{path} が空です")
        return token, f"専用のトークンファイル {path}"
    token = environ.get(token_env, "").strip()
    if token:
        return token, f"ホストの環境変数 {token_env}（専用のトークンファイルがないため）"
    return None, f"トークンがありません（{path} か、環境変数 {token_env}）"


# ---- git の設定 ----

def _host_git_config(*args):
    r = subprocess.run(["git", "config", "--global", "--includes", *args], capture_output=True, text=True)
    return r.stdout.strip() or None


def host_git_identity():
    """ホストの git の user.name と user.email（なければ None）。"""
    return _host_git_config("--get", "user.name"), _host_git_config("--get", "user.email")


def host_global_excludes(environ, home):
    """ホストのグローバルな ignore の内容。コンテナのホームは空なので、渡さないと .envrc や .kiro/ が未追跡に見える。"""
    configured = _host_git_config("--type=path", "--get", "core.excludesfile")
    path = Path(configured).expanduser() if configured else \
        Path(environ.get("XDG_CONFIG_HOME") or Path(home) / ".config") / "git" / "ignore"
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _q(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render_gitconfig(name, email, excludes_path=None, gitlab_host=None):
    lines = []
    if name or email:
        lines.append("[user]")
        if name:
            lines.append(f"\tname = {_q(name)}")
        if email:
            lines.append(f"\temail = {_q(email)}")
    if excludes_path:
        lines += ["[core]", f"\texcludesfile = {_q(excludes_path)}"]
    # .git/config は読み取り専用なので、git push -u の upstream は保存できない。同名のブランチへ push する。
    lines += ["[push]", "\tdefault = current"]
    if gitlab_host:
        # トークンは gitconfig に書かない。環境変数（起動ラッパーが secrets から設定する）を、その場で返す。
        helper = f'!f() {{ test "$1" = get && printf \'username=oauth2\\npassword=%s\\n\' "${TOKEN_ENV_NAME}"; }}; f'
        lines += [f'[credential "https://{gitlab_host}"]', f"\thelper = {_q(helper)}"]
    return "\n".join(lines) + "\n"


# ---- docker run の引数 ----

def run_args(run_dir, gitlab_host=None):
    """秘密と git の設定のための docker run の引数。値そのものは含まない。"""
    args = ["-v", f"{run_dir}:{CONTAINER_RUN_DIR}:ro",
            "--entrypoint", INIT,
            "--env", f"GIT_CONFIG_GLOBAL={CONTAINER_RUN_DIR}/gitconfig"]
    if gitlab_host:
        args += ["--env", f"GITLAB_HOST={gitlab_host}", "--env", "GLAB_NO_PROMPT=1",
                 "--env", "GLAB_CHECK_UPDATE=false"]
    return args


def materialize(run_dir, config, environ, home, warn=lambda msg: None):
    """run ディレクトリに、秘密と git の設定を書く。"""
    for name in config.secret_env:
        value = environ.get(name)
        if value:
            write_secret(run_dir, name, value)
        else:
            warn(f"秘密 {name} が、ホストの環境にありません（渡しません）")
    if config.gitlab_host:
        token, source = load_gitlab_token(config.gitlab_token_env, environ, home)
        if token:
            if TOKEN_ENV_NAME in config.secret_env:
                (Path(run_dir) / "secrets" / TOKEN_ENV_NAME).unlink(missing_ok=True)
            write_secret(run_dir, TOKEN_ENV_NAME, token)
        else:
            warn(f"GitLab: {source}")
    name, email = host_git_identity()
    excludes = host_global_excludes(environ, home)
    excludes_path = None
    if excludes:
        write_file(run_dir, "excludes", excludes)
        excludes_path = f"{CONTAINER_RUN_DIR}/excludes"
    write_file(run_dir, "gitconfig", render_gitconfig(name, email, excludes_path, config.gitlab_host))
