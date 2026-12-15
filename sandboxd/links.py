"""worktree の外を指すリンクの先を、同じパスで読み取り専用で見せる（sbx の scan_links の複製）。

worktree だけをバインドすると、worktree の外を指すリンク（config/credentials/test.key → ~/git/dev_settings/... など）は、
コンテナの中で先がなくなる。リンクの先のファイルを、同じ絶対パスで読み取り専用でバインドして、リンクをそのまま使えるようにする。

見せないもの:
- 名前かリンク先に、除外のキーワード（常に production と staging。設定の [links] exclude で足せる）を含むもの
- ディレクトリへのリンク、worktree の中へのリンク、先がないリンク、すでに見えるパスへのリンク
- 秘密の置き場（~/.ssh など）に当たるもの
"""
import os
from pathlib import Path

DEFAULT_EXCLUDE = ("production", "staging")    # 常に有効。設定は追加だけできる
MAX_DEPTH = 6
SKIP_DIRS = {".git", "vendor", "node_modules", "tmp", "log", "coverage"}
# リンク先でも見せないもの（ホームからの相対パス）。中にこれらを含むディレクトリも、見せない。
DENIED_HOME_PATHS = (".ssh", ".aws", ".gnupg", ".netrc", ".git-credentials", ".docker", ".kube", ".config/gh",
                     ".config/glab-cli", ".zprofile.local", ".zsh_history", ".bash_history", ".kiro",
                     ".local/share/kiro-cli", ".local/share/sbxd", ".config/sbxd")
# 環境ごとに足すものは、設定の [mounts] deny と deny_exceptions に書く（~/ で始まるパス）。


def is_under(path, parent):
    path, parent = Path(path), Path(parent)
    return path == parent or parent in path.parents


# 見せてはいけないものの中でも、設定ファイルの [mounts] で、例外として見せてよいもの（ホームからの相対パス）
DENIED_EXCEPTIONS = (".kiro/outputs",)   # Kiro の成果物


def home_relative(entries):
    """設定の [mounts] deny / deny_exceptions（~/ で始まるパス）を、ホームからの相対パスにする。"""
    return tuple(e[2:].rstrip("/") for e in entries)


def mount_denied_reason(path, home, extra_denied=(), extra_exceptions=()):
    """設定ファイルの [mounts] ro / rw に書いたものが、見せてはいけないものなら、その理由（例外は許す）。"""
    home = Path(os.path.realpath(home))
    exceptions = (*DENIED_EXCEPTIONS, *extra_exceptions)
    for c in {Path(os.path.abspath(path)), Path(os.path.realpath(path))}:
        if any(is_under(c, Path(os.path.realpath(home / e))) or is_under(c, home / e) for e in exceptions):
            continue
        reason = denied_reason(c, home, extra_denied)
        if reason:
            return reason
    return None


def denied_reason(path, home, extra_denied=()):
    """path が、秘密の置き場（基盤の一覧と、設定の [mounts] deny）に当たるか、それを含むなら、その理由。問題なければ None。"""
    home = Path(os.path.realpath(home))
    real = Path(os.path.realpath(path))
    for rel in (*DENIED_HOME_PATHS, *extra_denied):
        denied = Path(os.path.realpath(home / rel))
        if is_under(real, denied) or is_under(denied, real):
            return f"~/{rel} に当たるため、見せません"
    if real == home or real in home.parents:
        return "ホーム全体か、その親は、見せません"
    return None


def scan_links(worktree, exclude, mounted, home, extra_denied=()):
    """worktree 内のシンボリックリンクを調べ、見せるリンク先を返す。

    戻り値: (見せるリンク先のリスト, 除外したリンク, 見せなかったリンクとその理由)
    """
    worktree = Path(worktree)
    keywords = [k.lower() for k in (*DEFAULT_EXCLUDE, *exclude)]
    included, excluded, skipped = [], [], []
    for root, dirs, files in os.walk(worktree):
        depth = len(Path(root).relative_to(worktree).parts)
        for name in sorted(dirs + files):
            link = Path(root) / name
            if not link.is_symlink():
                continue
            rel = link.relative_to(worktree)
            target = Path(os.path.realpath(link))
            if not target.exists():
                skipped.append(f"{rel}: リンク先がありません")
            elif is_under(target, worktree):
                skipped.append(f"{rel}: worktree 内へのリンク")
            elif any(k in f"{rel} {target}".lower() for k in keywords):
                excluded.append(str(rel))
            elif target.is_dir():
                skipped.append(f"{rel}: ディレクトリへのリンクは見せません")
            elif any(is_under(target, m) for m in mounted):
                skipped.append(f"{rel}: すでに見えるパス")
            elif denied_reason(target, home, extra_denied):
                skipped.append(f"{rel}: {denied_reason(target, home, extra_denied)}")
            elif target not in included:
                included.append(target)
        dirs[:] = [] if depth >= MAX_DEPTH else [
            d for d in dirs if d not in SKIP_DIRS and not (Path(root) / d).is_symlink()]
    return included, excluded, skipped


def link_mount_args(worktrees, exclude, mounted, home, skip_targets=(), extra_denied=()):
    """見せるリンク先の docker run の引数と、(除外したリンク, 見せなかったリンク)。

    skip_targets: 別の仕組みで重ねるファイル（DB の資格情報を差し替えた設定ファイルなど）。同じパスに2回バインドしない。
    """
    args, all_excluded, all_skipped, seen = [], [], [], set(map(Path, skip_targets))
    for wt in worktrees:
        included, excluded, skipped = scan_links(wt, exclude, mounted, home, extra_denied)
        for target in included:
            if target not in seen:
                seen.add(target)
                args += ["-v", f"{target}:{target}:ro"]
        all_excluded += [f"{Path(wt).name}/{e}" for e in excluded]
        all_skipped += [f"{Path(wt).name}/{s}" for s in skipped]
    return args, all_excluded, all_skipped
