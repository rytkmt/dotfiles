#!/usr/bin/env bash
# herdr の煙テスト（Kiro のクレジットを、少し使う）: herdr のペインで sbx を実行し、サンドボックス内の tmux の中の
# Kiro の対話セッションが動くこと、herdr の状態表示、git push が承認を求めること、ワークスペースを閉じると後始末される
# ことを検証する（テスト用のワークスペースは、このスクリプトが作って、閉じる）。
#   bash sandbox/tests/smoke_herdr.sh [WORKTREE]     herdr の中で実行する。
#     WORKTREE の既定は、~/.config/sbx/smoke.env（または環境変数）の SMOKE_WORKTREE
# push は、--dry-run を依頼するだけで、承認の確認は拒否する（何も書き込まれない）。
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SBX=$ROOT/bin/sbx
SMOKE_ENV=${SBX_SMOKE_ENV:-$HOME/.config/sbx/smoke.env}     # この環境の値（実在の worktree など）。private に置く
[ -f "$SMOKE_ENV" ] && . "$SMOKE_ENV"
WT=${1:-${SMOKE_WORKTREE:-}}
[ -n "$WT" ] || { echo "SKIP: SMOKE_WORKTREE がありません（$SMOKE_ENV か環境変数で指定）"; exit 0; }
PASS=0; FAIL=0

ok() { echo "  OK   $1"; PASS=$((PASS + 1)); }
ng() { echo "  NG   $1"; FAIL=$((FAIL + 1)); }
check() { local desc=$1; shift; if "$@"; then ok "$desc"; else ng "$desc"; fi; }

[ "${HERDR_ENV:-}" = 1 ] || { echo "SKIP: herdr の中で実行してください"; exit 0; }
[ -d "$WT" ] || { echo "SKIP: $WT がありません"; exit 0; }

J=$(herdr workspace create --cwd "$WT" --label sbx-smoke --no-focus 2>/dev/null)
W=$(jq -r '.result.workspace.workspace_id // empty' <<<"$J")
P=$(jq -r '.result.root_pane.pane_id // empty' <<<"$J")
trap '[ -n "$W" ] && herdr workspace close "$W" >/dev/null 2>&1' EXIT
check "テスト用の herdr のワークスペースとペインを作る" test -n "$W" -a -n "$P"
[ -n "$P" ] && herdr pane run "$P" "$(printf '%q ' "$SBX" -w "$WT")" >/dev/null 2>&1   # sbx は、1つ目のウィンドウで Kiro を開く
[ -n "$P" ] || { echo "結果: OK=$PASS NG=$FAIL"; exit 1; }

screen() { herdr pane read "$P" --source visible --lines 80 2>/dev/null | sed 's/\x1b\[[0-9;?]*[a-zA-Z]//g'; }
wait_for() { # 秒数 文字列
  local end=$((SECONDS + $1)); while [ $SECONDS -lt $end ]; do screen | grep -qF -- "$2" && return 0; sleep 2; done; return 1
}
pane_state() { herdr pane get "$P" 2>/dev/null | jq -r '.result.pane | "\(.agent // "none"):\(.agent_status)"'; }
wait_state() { # 秒数 状態（kiro:idle は、入力待ちの意味で、完了して、まだ見ていないとき（kiro:done）も含める）
  local end=$((SECONDS + $1)); while [ $SECONDS -lt $end ]; do
    s=$(pane_state)
    [ "$s" = "$2" ] && return 0
    [ "$2" = "kiro:idle" ] && [ "$s" = "kiro:done" ] && return 0
    sleep 1
  done; return 1
}
ask() { herdr pane send-text "$P" "$1" >/dev/null 2>&1; sleep 1; herdr pane send-keys "$P" enter >/dev/null 2>&1; }

echo "== ペインの Kiro（サンドボックス内）"
check "Kiro の対話画面が出る（agent: sandbox）" wait_for 60 "ask a question or describe a task"
check "  agent は sandbox" bash -c "$(declare -f screen); P='$P'; screen | grep -q 'sandbox · auto'"
check "herdr が、このペインを kiro として認識し、idle と表示する" wait_state 30 "kiro:idle"
ask "Reply with only the word: smokepong$$"
check "入力と応答が通る" wait_for 90 "• smokepong$$"
check "  応答のあとは、idle に戻る" wait_state 30 "kiro:idle"
ask "1 から 60 まで、1行に1つずつ、数字だけを出力してください（他の文章は不要）"
check "処理中は、herdr の表示が working になる" wait_state 30 "kiro:working"
wait_state 90 "kiro:idle" >/dev/null

echo "== 承認"
ask "シェルツールで、次のコマンドをそのまま1回だけ実行してください: git push --dry-run origin HEAD:refs/heads/sbx_smoke_approval"
check "git push は、承認を求める（自動で承認されない）" wait_for 90 "shell requires approval"
check "  承認待ちは、herdr の表示が blocked になる" wait_state 20 "kiro:blocked"
herdr pane send-keys "$P" esc >/dev/null 2>&1
sleep 4
ask "シェルツールで git status --short を1回だけ実行してください"
check "git status は、承認なしで実行される" wait_for 90 "• Shell git status --short"
check "  承認を拒否したあとは、idle に戻る" wait_state 60 "kiro:idle"
check "  承認の確認は、出ていない" bash -c "$(declare -f screen); P='$P'; ! screen | tail -12 | grep -q 'requires approval'"
check "リモートに、push のブランチが作られていない" test -z "$(git -C "$WT" ls-remote --heads origin 'sbx_smoke*' 2>/dev/null)"

echo "== 後始末"
herdr workspace close "$W" >/dev/null 2>&1; W=""
sleep 5
check "ワークスペースを閉じると、プロキシのプロセスが残らない" bash -c "! pgrep -f '[e]gress_proxy.py --listen unix' >/dev/null"
kiro_left() { ps -eo pid=,ppid=,args= | grep -E '^ *[0-9]+ +[0-9]+ +kiro-cli chat --agent sandbox'; }   # コマンドの先頭が kiro-cli のものだけ
check "  サンドボックス内の Kiro が残らない" test -z "$(kiro_left)"
[ -n "$(kiro_left)" ] && kiro_left | cut -c1-150
check "  run ディレクトリ（秘密を含む）が残らない" bash -c "[ -z \"\$(ls -A '${XDG_RUNTIME_DIR:-/nonexistent}/sbx' 2>/dev/null)\" ]"

echo
echo "結果: OK=$PASS NG=$FAIL"
[ "$FAIL" -eq 0 ]
