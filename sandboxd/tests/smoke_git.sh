#!/bin/bash
# 煙テスト: 中で git commit できる。hooks と config と .git ポインタは書き換えられない。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null
g() { git -C "$tmp/main" "$@"; }
mkdir "$tmp/main"
g init -q -b main
GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com g commit -q --allow-empty -m init
g worktree add -q -b feat "$tmp/wt"

# コミットの作者は、設定の [env] pass で渡す（sbxd は、ホストの git の設定を見せない）
cfg="$tmp/config.toml"
printf '[env]\npass = ["GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"]\n' > "$cfg"
export SBXD_CONFIG="$cfg" GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
inside() { "$sbxd" exec -w "$tmp/wt" -- sh -c "$1"; }

echo "== git commit（linked worktree）"
inside 'echo x > f && git add f && git commit -q -m inside && git log --oneline | head -1'
git -C "$tmp/wt" log --oneline | head -1 | grep -q inside || { echo "NG: コミットがホストに残っていない" >&2; exit 1; }

echo "== 書き換えられないもの"
for cmd in "echo x >> $tmp/main/.git/config" \
           "git config user.name hacked" \
           "echo x > $tmp/main/.git/hooks/pre-commit" \
           "echo x > $tmp/wt/.git" \
           "rm $tmp/main/.git/config"; do
  if inside "$cmd" >/dev/null 2>&1; then echo "NG: 成功してしまった: $cmd" >&2; exit 1; fi
  echo "拒否された: $cmd"
done
grep -q hacked "$tmp/main/.git/config" && { echo "NG: config が書き換わった" >&2; exit 1; }
[ ! -e "$tmp/main/.git/hooks/pre-commit" ] || { echo "NG: hooks に書けた" >&2; exit 1; }
echo OK
