#!/usr/bin/env bash
# herdr の煙テスト（Kiro のクレジットを、少し使う）: herdr のペインで sbxd を実行し、コンテナの中の tmux の中の Kiro が
# 動くこと、herdr の状態表示（idle / working / blocked）、承認が要るコマンド（curl）が承認を求めること、ワークスペースを閉じると
# 後始末されることを検証する（テスト用のワークスペースは、このスクリプトが作って、閉じる）。
#   bash sandboxd/tests/smoke_herdr.sh [WORKTREE]     herdr の中で実行する。
#     WORKTREE の既定は、一時的に作る git リポジトリ
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SBXD=$ROOT/bin/sbxd
. "$ROOT/sandboxd/tests/lib.sh"
sbxd_baseline
RUNDIR_BASE=$(ls -A "${XDG_RUNTIME_DIR:-/nonexistent}/sbxd" 2>/dev/null | sort)     # ほかの作業のセッションの一時ディレクトリは、数えない
PASS=0; FAIL=0
ok() { echo "  OK   $1"; PASS=$((PASS + 1)); }
ng() { echo "  NG   $1"; FAIL=$((FAIL + 1)); }
check() { local desc=$1; shift; if "$@"; then ok "$desc"; else ng "$desc"; fi; }

[ "${HERDR_ENV:-}" = 1 ] || { echo "SKIP: herdr の中で実行してください"; exit 0; }
TMP=$(mktemp -d)
WT=${1:-}
if [ -z "$WT" ]; then
  WT=$TMP/wt
  git init -q -b work "$WT"
  GIT_CONFIG_GLOBAL=/dev/null git -C "$WT" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m init
fi
CFG=$TMP/config.toml
: > "$CFG"

J=$(herdr workspace create --cwd "$WT" --label sbxd-smoke --no-focus 2>/dev/null)
W=$(jq -r '.result.workspace.workspace_id // empty' <<<"$J")
P=$(jq -r '.result.root_pane.pane_id // empty' <<<"$J")
trap '[ -n "$W" ] && herdr workspace close "$W" >/dev/null 2>&1; rm -rf "$TMP"' EXIT
check "テスト用の herdr のワークスペースとペインを作る" test -n "$W" -a -n "$P"
[ -n "$P" ] || { echo "結果: OK=$PASS NG=$FAIL"; exit 1; }
herdr pane run "$P" "SBXD_CONFIG=$(printf '%q' "$CFG") $(printf '%q ' "$SBXD" -w "$WT")" >/dev/null 2>&1

screen() { herdr pane read "$P" --source visible --lines 80 2>/dev/null | sed 's/\x1b\[[0-9;?]*[a-zA-Z]//g'; }
wait_for() { local end=$((SECONDS + $1)); while [ $SECONDS -lt $end ]; do screen | grep -qF -- "$2" && return 0; sleep 2; done; return 1; }
pane_state() { herdr pane get "$P" 2>/dev/null | jq -r '.result.pane | "\(.agent // "none"):\(.agent_status)"'; }
wait_state() {
  local end=$((SECONDS + $1)); while [ $SECONDS -lt $end ]; do
    s=$(pane_state); [ "$s" = "$2" ] && return 0
    [ "$2" = "kiro:idle" ] && [ "$s" = "kiro:done" ] && return 0
    sleep 1
  done; echo "    （最後の状態: $s）"; return 1
}
ask() { herdr pane send-text "$P" "$1" >/dev/null 2>&1; sleep 1; herdr pane send-keys "$P" enter >/dev/null 2>&1; }

echo "== ペインの Kiro（コンテナの中）"
check "Kiro の対話画面が出る（agent: sandbox-d）" wait_for 120 "ask a question or describe a task"
check "  agent は sandbox-d" bash -c "$(declare -f screen); P='$P'; screen | grep -q 'sandbox-d'"
check "herdr が、このペインを kiro として認識し、idle と表示する" wait_state 30 "kiro:idle"
ask "Reply with only the word: smokepong$$"
check "入力と応答が通る" wait_for 90 "smokepong$$"
check "  応答のあとは、idle に戻る" wait_state 30 "kiro:idle"
ask "1 から 60 まで、1行に1つずつ、数字だけを出力してください（他の文章は不要）"
check "処理中は、herdr の表示が working になる" wait_state 30 "kiro:working"
wait_state 90 "kiro:idle" >/dev/null

echo "== 承認"
# sandbox-d は、git push を自動で承認する（保護ブランチへの push などは拒否）。承認を求めるコマンドの代表として curl を使う
ask "シェルツールで、次のコマンドをそのまま1回だけ実行してください: curl -sS -o /dev/null https://example.com"
check "curl は、承認を求める（自動で承認されない）" wait_for 90 "requires approval"
check "  承認待ちは、herdr の表示が blocked になる" wait_state 20 "kiro:blocked"
herdr pane send-keys "$P" esc >/dev/null 2>&1
sleep 4
check "  承認を拒否したあとは、idle に戻る" wait_state 60 "kiro:idle"

echo "== 後始末"
herdr workspace close "$W" >/dev/null 2>&1; W=""
sbxd_wait_clean 30 >/dev/null 2>&1
check "ワークスペースを閉じると、コンテナが残らない" test -z "$(sbxd_leftover)"
check "  ネットワークが残らない" test -z "$(sbxd_leftover_nets)"
check "  一時ディレクトリ（秘密を含む）が残らない" test -z "$(comm -13 <(echo "$RUNDIR_BASE") <(ls -A "${XDG_RUNTIME_DIR:-/nonexistent}/sbxd" 2>/dev/null | sort))"

echo
echo "結果: OK=$PASS NG=$FAIL"
[ "$FAIL" -eq 0 ]
