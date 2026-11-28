#!/usr/bin/env bash
# GitLab の煙テスト（ネットワークを使う。書き込みはしない）: サンドボックス内の glab と git（HTTPS）が、
# プロキシ経由で、トークンを使って動くこと、トークンが漏れないことを検証する。
#   bash sandbox/tests/smoke_gitlab.sh [WORKTREE]
#     WORKTREE の既定は、~/.config/sbx/smoke.env（または環境変数）の SMOKE_WORKTREE
# 前提: WORKTREE に [gitlab] つきのプロファイルがあり、トークンがあること（~/.config/sbx/gitlab_token か、環境変数 GITLAB_TOKEN）。
# push は、--dry-run で、書き込み権限の確認だけを行う（何も作られない）。
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SBX="python3 $ROOT/sandbox/tests/sbx_exec.py"   # sbx と同じサンドボックスで、コマンドを1つ実行する（テスト用）
SMOKE_ENV=${SBX_SMOKE_ENV:-$HOME/.config/sbx/smoke.env}     # この環境の値（実在の worktree など）。private に置く
[ -f "$SMOKE_ENV" ] && . "$SMOKE_ENV"
WT=${1:-${SMOKE_WORKTREE:-}}
[ -n "$WT" ] || { echo "SKIP: SMOKE_WORKTREE がありません（$SMOKE_ENV か環境変数で指定）"; exit 0; }
PASS=0; FAIL=0

ok() { echo "  OK   $1"; PASS=$((PASS + 1)); }
ng() { echo "  NG   $1"; FAIL=$((FAIL + 1)); }
check() { local desc=$1; shift; if "$@"; then ok "$desc"; else ng "$desc"; fi; }
contains() { [[ $1 == *"$2"* ]]; }

[ -d "$WT" ] || { echo "SKIP: $WT がありません"; exit 0; }
TOKEN_FILE=${SBX_GITLAB_TOKEN_FILE:-$HOME/.config/sbx/gitlab_token}
if [ -f "$TOKEN_FILE" ]; then TOKEN=$(tr -d '\n' < "$TOKEN_FILE"); else TOKEN=${GITLAB_TOKEN:-}; fi
[ -n "$TOKEN" ] || { echo "SKIP: トークンがありません"; exit 0; }
HOST=$(sed -nE 's/^host = "(.*)"/\1/p' "$HOME/.config/sbx/profiles/$(basename "$WT" | sed 's/__.*//').toml" 2>/dev/null | tail -1)
[ -n "$HOST" ] || HOST=${GITLAB_HOST:-}
PROJECT=$(git -C "$WT" remote get-url origin 2>/dev/null | sed -E 's#^https?://[^/]+/##; s#\.git$##')
LOG=$(mktemp)
trap 'rm -f "$LOG"' EXIT

inner() { $SBX --log "$LOG" "$WT" -- "$@" 2>&1; }

echo "== サンドボックス内の glab と git（$HOST / $PROJECT）"
check "glab で、issue の一覧を取得できる" contains "$(inner glab issue list -R "$PROJECT" -P 1)" "open issue"
check "glab の非推奨の警告が出ない" test -z "$(inner glab issue list -R "$PROJECT" -P 1 | grep -i deprecat)"
check "git の HTTPS で、リモートの参照を取得できる（認証が通る）" test -n "$(inner sh -c "cd '$WT' && git ls-remote origin HEAD" | grep -E '^[0-9a-f]{40}')"
check "git push --dry-run が通る（push の権限がある。何も作られない）" contains "$(inner sh -c "cd '$WT' && git push --dry-run origin HEAD:refs/heads/sbx_smoke_dryrun")" "sbx_smoke_dryrun"
check "  リモートに、そのブランチが作られていない" test -z "$(git -C "$WT" ls-remote --heads origin 'sbx_smoke*' 2>/dev/null)"
check "認証ヘルパーが、GitLab のホストにだけトークンを渡す" bash -c "
  [ \"\$($SBX --log '$LOG' '$WT' -- sh -c 'printf \"protocol=https\\nhost=$HOST\\n\\n\" | git credential fill 2>/dev/null | grep -c ^password=')\" = 1 ] &&
  [ \"\$($SBX --log '$LOG' '$WT' -- sh -c 'printf \"protocol=https\\nhost=evil.example.org\\n\\n\" | git credential fill 2>/dev/null | grep -c ^password=')\" = 0 ]"

echo "== トークンが漏れていないこと"
$SBX --log "$LOG" "$WT" -- sleep 6 & SBX_PID=$!
sleep 3
n=0
for f in /proc/[0-9]*/cmdline; do tr '\0' ' ' < "$f" 2>/dev/null | grep -qF -- "$TOKEN" && n=$((n + 1)); done
wait "$SBX_PID" 2>/dev/null
check "実行中のどのプロセスの引数にも、トークンが含まれない" test "$n" = 0
check "プロキシのログに、トークンが含まれない" test "$(grep -c -F -- "$TOKEN" "$LOG")" = 0
check "プロキシのログに、GitLab のホストへの許可が記録されている" contains "$(cat "$LOG")" "\"allow\", \"host\": \"$HOST\""

echo
echo "結果: OK=$PASS NG=$FAIL"
[ "$FAIL" -eq 0 ]
