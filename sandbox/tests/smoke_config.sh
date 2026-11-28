#!/usr/bin/env bash
# 全体の設定ファイル（config.toml）の煙テスト: 実際の ~/.config/sbx/config.toml で、サンドボックス内の zsh が使えること、
# 環境変数の中継（秘密は ps に出ない）、見せてはいけないものが見えないこと、サンドボックス専用の領域が残ることを検証する。
#   bash sandbox/tests/smoke_config.sh [WORKTREE]
# 外部への通信は行わない。サンドボックス専用の履歴（~/.local/share/sbx/state/.zsh_history）に、テスト用の1行を足して消す。
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SBX="python3 $ROOT/sandbox/tests/sbx_exec.py"
SMOKE_ENV=${SBX_SMOKE_ENV:-$HOME/.config/sbx/smoke.env}     # この環境の値（実在の worktree など）。private に置く
[ -f "$SMOKE_ENV" ] && . "$SMOKE_ENV"
WT=${1:-${SMOKE_WORKTREE:-}}
[ -n "$WT" ] || { echo "SKIP: SMOKE_WORKTREE がありません（$SMOKE_ENV か環境変数で指定）"; exit 0; }
CONFIG=${SBX_CONFIG:-$HOME/.config/sbx/config.toml}
PASS=0; FAIL=0
WORK=$(mktemp -d)
LOG=$WORK/proxy.log
trap 'rm -rf "$WORK"' EXIT

ok() { echo "  OK   $1"; PASS=$((PASS + 1)); }
ng() { echo "  NG   $1"; FAIL=$((FAIL + 1)); }
check() { local desc=$1; shift; if "$@"; then ok "$desc"; else ng "$desc"; fi; }
contains() { [[ $1 == *"$2"* ]]; }

[ -f "$CONFIG" ] || { echo "SKIP: $CONFIG がありません"; exit 0; }
[ -d "$WT" ] || { echo "SKIP: $WT がありません"; exit 0; }
SH=$(sed -nE 's/^path = "(.*)"/\1/p' "$CONFIG" | head -1)
SH=${SH:-/bin/bash}

zsh_in() { $SBX --log "$LOG" "$WT" -- "$SH" -l -i -c "$1" 2>"$WORK/stderr"; }

echo "== シェル（$SH）"
OUT=$(zsh_in 'echo "SHELL=$SHELL"; whence -p sheldon zoxide fzf >/dev/null && echo tools=ok; echo "zeno=${ZENO_LOADED:-}"')
check "ログインシェルが起動する" contains "$OUT" "SHELL=$SH"
check "  起動時に、エラーや初回設定の画面が出ない（標準エラーが空）" test ! -s "$WORK/stderr"
[ -s "$WORK/stderr" ] && head -5 "$WORK/stderr" | sed 's/^/       /'
check "  sheldon、zoxide、fzf が使える" contains "$OUT" "tools=ok"
check "  zeno のプラグインが読み込まれる" contains "$OUT" "zeno=1"
OUT=$(zsh_in 'echo "dotfiles=${DOT_FILES:-} editor=${EDITOR:-}"; alias szr >/dev/null && echo alias=ok; [[ $(bindkey "^R") == *fzf-history-selection* ]] && echo bind=ok; [[ -o login ]] && echo login=yes')
check "  .zprofile が読み込まれる（DOT_FILES と EDITOR が、.zprofile の値）" contains "$OUT" "dotfiles=$HOME/git/dotfiles editor=nvim"
check "  .zshrc が読み込まれる（alias szr と、ctrl+r の割り当て）" bash -c "grep -qx alias=ok <<<\"$OUT\" && grep -qx bind=ok <<<\"$OUT\""
check "  ログインシェルとして起動している（tmux も、ログインシェルを開く）" grep -qx login=yes <<<"$OUT"
check "  起動時に、外へ通信しない" test ! -s "$LOG"

echo "== 環境変数の中継"
ENV_PASS=$(python3 -c 'import sys,tomllib; print(" ".join(tomllib.load(open(sys.argv[1],"rb")).get("env",{}).get("pass",[])))' "$CONFIG")
ENV_SECRETS=$(python3 -c 'import sys,tomllib; print(" ".join(tomllib.load(open(sys.argv[1],"rb")).get("env",{}).get("secrets",[])))' "$CONFIG")
OUT=$(zsh_in "for n in $ENV_PASS $ENV_SECRETS GITHUB_TOKEN; do echo \"\$n=\${(P)n:+set}\"; done")
for n in $ENV_PASS $ENV_SECRETS; do
  if [ -n "${!n:-}" ]; then check "$n が渡る" contains "$OUT" "$n=set"; else echo "  SKIP $n（ホストのシェルに、ありません）"; fi
done
check "GITHUB_TOKEN（設定にないもの）は、渡らない" grep -qx "GITHUB_TOKEN=" <<<"$OUT"
$SBX --log "$LOG" "$WT" -- sleep 5 & PID=$!
sleep 3
leak=0
for n in $ENV_SECRETS; do
  v=${!n:-}; [ -n "$v" ] || continue
  for f in /proc/[0-9]*/cmdline; do tr '\0' ' ' < "$f" 2>/dev/null | grep -qF -- "$v" && leak=$((leak + 1)); done
done
wait "$PID" 2>/dev/null
check "秘密の値が、どのプロセスの引数にも出ない" test "$leak" = 0

echo "== 見せてはいけないもの"
OUT=$(zsh_in 'for p in ~/.zprofile.local ~/git/dotfiles-private/sandbox ~/git/dotfiles-private/kiro/agents ~/git/dotfiles-private/kiro/steering ~/.ssh ~/.aws ~/.config/glab-cli ~/.git-credentials; do [ -e "$p" ] && echo "visible:$p"; done; echo done')
check ".zprofile.local、dotfiles-private（references 以外）、~/.ssh、~/.aws、glab と git の認証情報が見えない" test "$OUT" = "done"
if grep -q 'dotfiles-private/kiro/references' "$CONFIG"; then
  check "  dotfiles-private の kiro/references は、読める（steering が読むよう指示するため）" test -n "$($SBX --log "$LOG" "$WT" -- sh -c 'ls $HOME/git/dotfiles-private/kiro/references' 2>/dev/null)"
  check "  kiro/references には、書き込めない" bash -c "! $SBX --log '$LOG' '$WT' -- sh -c 'touch \$HOME/git/dotfiles-private/kiro/references/x' 2>/dev/null"
fi
OUT=$($SBX --log "$LOG" "$WT" -- bash -c 'command -v rbenv; git config --get push.default' 2>/dev/null)
check "素の bash でも rbenv が使える（git のフックの rbenv exec のため）" contains "$OUT" "/.rbenv/bin/rbenv"
check "git の push.default が current（upstream がなくても push できる）" contains "$OUT" "current"
check "ホストの履歴は見えない（サンドボックス専用の履歴は、ホストのものと別）" bash -c "[ \"\$($SBX --log '$LOG' '$WT' -- sh -c 'wc -l < \$HOME/.zsh_history')\" != \"$(wc -l < "$HOME/.zsh_history")\" ] || [ \"$(wc -l < "$HOME/.zsh_history")\" = 0 ]"
printf '[mounts]\nro = ["~/.ssh"]\n' > "$WORK/bad.toml"
check "設定ファイルに ~/.ssh を書くと、エラーで止まる" bash -c "! SBX_CONFIG='$WORK/bad.toml' $SBX --log '$LOG' '$WT' -- true 2>/dev/null"
printf '[mounts]\nro = ["~/.config"]\n' > "$WORK/bad2.toml"
check "  見せてはいけないものを含むディレクトリ（~/.config）も、エラー" bash -c "! SBX_CONFIG='$WORK/bad2.toml' $SBX --log '$LOG' '$WT' -- true 2>/dev/null"

OUT=$(zsh_in 'sbx show')
check "サンドボックスの中で sbx show が、書き込み可の worktree を表示する" contains "$OUT" "$WT  ← 作業ディレクトリ"
check "  サンドボックスの外では、外だと表示する" bash -c "! env -u SBX_WORKSPACES $ROOT/bin/sbx show 2>&1 | grep -q 作業ディレクトリ"

echo "== ホストと共有する、書き込み可の領域（rw）"
if grep -q '"~/.kiro/outputs"' "$CONFIG"; then
  F=".sbx-smoke-outputs-$$.md"
  $SBX --log "$LOG" "$WT" -- sh -c "echo ok > \$HOME/.kiro/outputs/$F" >/dev/null 2>&1
  check "~/.kiro/outputs に書いたファイルが、ホストに残る" test -f "$HOME/.kiro/outputs/$F"
  rm -f "$HOME/.kiro/outputs/$F"
  check "  ホストの ~/.kiro/outputs の既存のファイルが読める" test -n "$($SBX --log "$LOG" "$WT" -- sh -c 'ls $HOME/.kiro/outputs | head -1' 2>/dev/null)"
  HOSTSESS=$(cd "$HOME/.kiro/sessions" 2>/dev/null && find . -type f | head -1)
  if [ -n "$HOSTSESS" ]; then
    check "  ~/.kiro のほかの場所は、ホストのものが見えない（ホストのセッションのファイルがない）" test -z "$($SBX --log "$LOG" "$WT" -- sh -c "[ -e \$HOME/.kiro/sessions/$HOSTSESS ] && echo visible" 2>/dev/null)"
  fi
else
  echo "  SKIP（設定ファイルに ~/.kiro/outputs の rw がありません）"
fi

echo "== サンドボックス専用の領域（state）"
MARK="sbx-smoke-history-$$"
HOST_BEFORE=$(md5sum "$HOME/.zsh_history" | cut -d' ' -f1)
$SBX --log "$LOG" "$WT" -- sh -c "echo '$MARK' >> \$HOME/.zsh_history" >/dev/null 2>&1
check "書いた内容が、次の起動でも残る" contains "$($SBX --log "$LOG" "$WT" -- cat "$HOME/.zsh_history" 2>/dev/null)" "$MARK"
check "  ホストの履歴は、変わらない" test "$(md5sum "$HOME/.zsh_history" | cut -d' ' -f1)" = "$HOST_BEFORE"
STATE=${XDG_DATA_HOME:-$HOME/.local/share}/sbx/state/.zsh_history
sed -i "/$MARK/d" "$STATE" 2>/dev/null

echo
echo "結果: OK=$PASS NG=$FAIL"
[ "$FAIL" -eq 0 ]
