"""worktree の git に必要なマウント。

.git 本体（worktree の .git ファイルが指す先）は書き込み可にし、コミットできるようにする。
ただし hooks、config、.git のポインタファイルは読み取り専用で重ねる
（コンテナの中から、ホストで実行されるコードや設定を書き換えられないようにする）。
"""
import os
from pathlib import Path


def is_under(path, parent):
    path, parent = Path(path), Path(parent)
    return path == parent or parent in path.parents


def _git_dirs(worktree):
    """(.git のポインタファイルか None, この worktree の gitdir か None, 共通の .git 本体か None)"""
    dotgit = Path(worktree) / ".git"
    if dotgit.is_dir():
        return None, None, dotgit
    if not dotgit.is_file():
        return None, None, None
    first = dotgit.read_text(encoding="utf-8", errors="replace").strip().splitlines()[:1]
    if not first or not first[0].startswith("gitdir:"):
        return None, None, None
    gitdir = Path(first[0][len("gitdir:"):].strip())
    gitdir = (gitdir if gitdir.is_absolute() else Path(worktree) / gitdir).resolve()
    common = gitdir
    commondir = gitdir / "commondir"
    if commondir.is_file():
        common = (gitdir / commondir.read_text(encoding="utf-8").strip()).resolve()
    return dotgit, gitdir, common


def git_protection(worktree):
    """worktree の git に必要なマウントを返す。

    戻り値: (書き込み可にする .git 本体など, 読み取り専用で重ねるもの, 空ディレクトリで塞ぐもの, 空ファイルで塞ぐもの)
    """
    pointer, gitdir, common = _git_dirs(worktree)
    rw, ro, empty_dirs, nulls = [], [], [], []
    if common is None or not common.is_dir():
        return rw, ro, empty_dirs, nulls
    if pointer is not None:
        ro.append(pointer)
        rw.append(common)
        if gitdir is not None and not is_under(gitdir, common):
            rw.append(gitdir)
    config = common / "config"
    if config.is_file():
        ro.append(config)
    worktree_config_enabled = config.is_file() and "worktreeconfig" in config.read_text(
        encoding="utf-8", errors="replace").lower()
    hooks = common / "hooks"
    (ro if hooks.is_dir() else empty_dirs).append(hooks)
    # 共通の config.worktree と、各 worktree の config.worktree（有効なときだけ作られうるので、無ければ空ファイルで塞ぐ）
    candidates = [common / "config.worktree"]
    wt_root = common / "worktrees"
    if wt_root.is_dir():
        candidates += [d / "config.worktree" for d in sorted(wt_root.iterdir()) if d.is_dir()]
    if gitdir is not None and is_under(gitdir, common):
        candidates.append(gitdir / "config.worktree")
    for c in dict.fromkeys(candidates):
        if c.is_file():
            ro.append(c)
        elif worktree_config_enabled and c.parent.is_dir():
            nulls.append(c)
    # サブモジュールの hooks と config
    modules = common / "modules"
    if modules.is_dir():
        for root, dirs, files in os.walk(modules):
            if len(Path(root).relative_to(modules).parts) > 8:
                dirs[:] = []
            if "hooks" in dirs:
                ro.append(Path(root) / "hooks")
            for name in ("config", "config.worktree"):
                if name in files:
                    ro.append(Path(root) / name)
    return rw, ro, empty_dirs, nulls


def git_mount_args(worktrees):
    """docker run の引数（-v / --mount）。書き込み可のバインドを先に、読み取り専用の重ねを後に並べる。"""
    rw_all, ro_all, empty_all, null_all = [], [], [], []
    for wt in worktrees:
        rw, ro, empty_dirs, nulls = git_protection(wt)
        rw_all += rw
        ro_all += ro
        empty_all += empty_dirs
        null_all += nulls
    args = []
    for p in dict.fromkeys(rw_all):
        args += ["-v", f"{p}:{p}:rw"]
    for p in dict.fromkeys(ro_all):
        args += ["-v", f"{p}:{p}:ro"]
    for p in dict.fromkeys(empty_all):       # 存在しない hooks を、空の読み取り専用 tmpfs で塞ぐ
        args += ["--mount", f"type=tmpfs,destination={p},readonly"]
    for p in dict.fromkeys(null_all):        # 存在しない config.worktree を、空ファイルで塞ぐ
        args += ["-v", f"/dev/null:{p}:ro"]
    return args
