#!/bin/bash
# 煙テスト: コンテナの中の bd（beads）が、ホストと同じ DB を使える。
#   1. worktree が自分の .beads を持つ: bd create がホストの DB に入る。bd -C でも使える。
#   2. worktree に .envrc の BEADS_DIR（共有 DB）がある: 共有 DB に入る（bd -C は、cd に置き換わる）。
#   3. direnv が許可していない .envrc は、読み込まれない。
# bd と direnv が、ホストに要る。ホストの ~/.local/share/direnv に、一時的な許可の記録を足し、終わりに消す。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"
command -v bd >/dev/null || { echo "SKIP: bd がありません"; exit 0; }
command -v direnv >/dev/null || { echo "SKIP: direnv がありません"; exit 0; }

tmp="$(realpath "$(mktemp -d)")"
trap 'direnv deny "$tmp/app" >/dev/null 2>&1 || true; rm -rf "$tmp"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
unset BEADS_DIR

init_repo() {      # $1: ディレクトリ。beads を初期化する
  mkdir -p "$1" && git -C "$1" init -q && (cd "$1" && bd init --stealth --skip-agents --skip-hooks -p smoke >/dev/null 2>&1)
}
init_repo "$tmp/own"
init_repo "$tmp/shared"
mkdir -p "$tmp/app" && git -C "$tmp/app" init -q
printf 'export BEADS_DIR=%s\n' "$tmp/shared/.beads" > "$tmp/app/.envrc"

printf '[beads]\nenabled = true\n[mounts]\nro = ["~/.local/share/direnv"]\n' > "$tmp/config.toml"
export SBXD_CONFIG="$tmp/config.toml"
host_titles() { (cd "$1" && env -u BEADS_DIR bd list --all --limit 0 2>/dev/null | grep -c "$2" || true); }

echo "== 1. 自分の .beads"
"$sbxd" exec -w "$tmp/own" -- sh -c 'bd create "smoke own" -t chore -p 4 --silent >/dev/null && bd -C '"$tmp"'/own list --limit 0' 2>&1 | grep -q "smoke own" || { echo "NG: 自分の .beads に作れない" >&2; exit 1; }
[ "$(host_titles "$tmp/own" "smoke own")" = 1 ] || { echo "NG: ホストから見えない" >&2; exit 1; }

echo "== 2. .envrc の BEADS_DIR（共有 DB）"
direnv allow "$tmp/app" >/dev/null 2>&1
"$sbxd" exec -w "$tmp/app" -- sh -c 'bd create "smoke shared" -t chore -p 4 --silent >/dev/null && cd / && bd -C '"$tmp"'/app list --limit 0' 2>&1 | grep -q "smoke shared" || { echo "NG: 共有 DB に作れない" >&2; exit 1; }
[ "$(host_titles "$tmp/shared" "smoke shared")" = 1 ] || { echo "NG: 共有 DB に入っていない" >&2; exit 1; }

echo "== 3. 許可していない .envrc は読み込まれない"
direnv deny "$tmp/app" >/dev/null 2>&1
if "$sbxd" exec -w "$tmp/app" -- sh -c 'bd create "smoke denied" -t chore -p 4 --silent' >/dev/null 2>&1; then
  echo "NG: 許可していない .envrc で動いた" >&2; exit 1
fi
echo OK
