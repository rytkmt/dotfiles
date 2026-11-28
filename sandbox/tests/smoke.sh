#!/usr/bin/env bash
# 煙テスト: 実際に bwrap のサンドボックスを起動して、遮断と後始末を検証する。
#   bash sandbox/tests/smoke.sh
# 前提: bubblewrap が使えること。外部への通信は行わない（許可・拒否の確認はローカルの宛先で行う）。
# 注意: 後始末の検証は、実行中の他の sbx のプロセスと run ディレクトリがない状態を想定している。
set -u
export SBX_CONFIG=/nonexistent/sbx-config.toml   # 仕組みのテストなので、全体の設定ファイル（ホームの設定を見せる）は使わない
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SBX="python3 $ROOT/sandbox/tests/sbx_exec.py"   # sbx と同じサンドボックスで、コマンドを1つ実行する（テスト用）
WT=$(mktemp -d "$HOME/.sbx-smoke.XXXXXX")
WORK=$(mktemp -d)
ALLOW=$WORK/allow.txt; : > "$ALLOW"
LOG=$WORK/proxy.log
PASS=0; FAIL=0
HTTP_PID=""

cleanup() {
  [ -n "$HTTP_PID" ] && kill "$HTTP_PID" 2>/dev/null
  rm -rf "$WT" "$WORK" "$HOME/.sbx-smoke-should-not-exist"
}
trap cleanup EXIT

ok() { echo "  OK   $1"; PASS=$((PASS + 1)); }
ng() { echo "  NG   $1"; FAIL=$((FAIL + 1)); }
check() { local desc=$1; shift; if "$@"; then ok "$desc"; else ng "$desc"; fi; }
fails() { ! "$@" >/dev/null 2>&1; }
contains() { [[ $1 == *"$2"* ]]; }
sb() { $SBX --allow "$ALLOW" --log "$LOG" "$WT" -- "$@"; }
sb2() { $SBX --allow "$WORK/allow2.txt" --allow-ports "$PORT" --log "$WORK/proxy2.log" "$WT" -- "$@"; }
no_run_dirs() { [ -z "$(ls -A "${XDG_RUNTIME_DIR:-/nonexistent}/sbx" 2>/dev/null)" ]; }
no_proxy_proc() { ! pgrep -f "[e]gress_proxy.py --listen unix:" >/dev/null; }
not_visible() { sb sh -c "[ ! -e '$1' ]"; }

echo "== 基本動作"
check "コマンドが実行できる" test "$(sb sh -c 'echo ok')" = ok
check "作業ディレクトリが worktree になる" test "$(sb pwd)" = "$WT"
check "SBX_WORKSPACES に、書き込み可の worktree が入る" test "$(sb sh -c 'echo $SBX_WORKSPACES')" = "$WT"
check "設定ファイルがなくても（素の bash でも）、sbx show が使える" bash -c "[[ \"\$($SBX --allow '$ALLOW' --log '$LOG' '$WT' -- bash -c 'sbx show' 2>&1)\" == *'$WT  ← 作業ディレクトリ'* ]]"
sb sh -c 'exit 7'; check "終了コードが伝わる（7）" test $? -eq 7
sb sh -c 'echo x > written.txt'
check "worktree に書き込める（ホスト側にも反映）" test -f "$WT/written.txt"

echo "== ネットワークの遮断"
check "プロキシを使わない直接の外向き通信が失敗する" fails sb curl -sS -m 5 --noproxy '*' -o /dev/null https://example.com
check "許可リストにないドメインは拒否される" fails sb curl -sS -m 8 -o /dev/null https://example.com
check "拒否がログに残る" grep -q '"decision": "deny", "host": "example.com"' "$LOG"
check "疎通確認の接続は、ログに残らない（non-CONNECT の記録なし）" fails grep -q non-CONNECT "$LOG"

PORT=$(python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1])')
python3 -m http.server "$PORT" --bind 127.0.0.1 >/dev/null 2>&1 & HTTP_PID=$!
sleep 0.5
printf '127.0.0.1\n' > "$WORK/allow2.txt"
CONNECT_TEST='import socket,sys; s=socket.create_connection(("127.0.0.1",18080),5); s.sendall(("CONNECT %s HTTP/1.1\r\nHost: %s\r\n\r\n" % (sys.argv[1], sys.argv[1])).encode()); print(s.recv(100).split(b"\r\n")[0].decode())'
check "許可リストにあるホストは、プロキシ経由で到達できる（200）" contains "$(sb2 python3 -c "$CONNECT_TEST" "127.0.0.1:$PORT" 2>&1)" " 200 "
check "許可ポート以外は拒否される（403）" contains "$(sb2 python3 -c "$CONNECT_TEST" "127.0.0.1:1" 2>&1)" " 403 "

echo "== 見えないもの"
for p in "$HOME/.ssh" "$HOME/.aws" "$HOME/git" "$HOME/workspace" /mnt/c /var/run/docker.sock /run/user; do
  host=$([ -e "$p" ] && echo "ホストには存在" || echo "ホストにも無い")
  check "$p が見えない（$host）" not_visible "$p"
done
check "ホストの環境変数が渡らない" test -z "$(FAKE_SECRET_SMOKE=leak sb env | grep FAKE_SECRET_SMOKE)"

echo "== 書き込みの制限"
check "システム領域に書き込めない" fails sb sh -c 'touch /usr/zz'
sb sh -c 'touch "$HOME/.sbx-smoke-should-not-exist"' >/dev/null 2>&1
check "ホームへの書き込みは、ホスト側に残らない" test ! -e "$HOME/.sbx-smoke-should-not-exist"

echo "== git と秘密情報（使い捨ての repo、worktree、共有の設定のリポジトリ相当のディレクトリ）"
FIX=$(mktemp -d "$HOME/.sbx-smoke-fix.XXXXXX")
trap 'cleanup; rm -rf "$FIX"' EXIT
GIT_ID_NAME=$(git config --global --get user.name 2>/dev/null)
mkdir -p "$FIX/main" "$FIX/dev" "$FIX/ref"
git -C "$FIX/main" init -q -b master && git -C "$FIX/main" -c user.name=t -c user.email=t@t commit -q --allow-empty -m init
git -C "$FIX/main" worktree add -q -b smoke "$FIX/wt"
for f in test.local.yml test.key development.key production.key staging.key; do echo "CONTENT-$f" > "$FIX/dev/$f"; done
mkdir -p "$FIX/wt/config/settings" "$FIX/wt/config/credentials"
ln -s "$FIX/dev/test.local.yml" "$FIX/wt/config/settings/test.local.yml"
for k in test development production staging; do ln -s "$FIX/dev/$k.key" "$FIX/wt/config/credentials/$k.key"; done
echo "reference" > "$FIX/ref/readme"
sbw() { $SBX --allow "$ALLOW" --log "$LOG" "$FIX/wt" -- "$@"; }
sbr() { $SBX --allow "$ALLOW" --log "$LOG" --ro "$FIX/ref" "$FIX/wt" -- "$@"; }

if [ -n "$GIT_ID_NAME" ]; then
  sbw sh -c 'echo hi > a.txt && git add a.txt && git commit -q -m smoke-commit' >/dev/null 2>&1
  check "worktree でコミットできる（ホストの履歴に残る）" contains "$(git -C "$FIX/wt" log --oneline -1)" "smoke-commit"
else
  echo "  SKIP コミットのテスト（ホストの git に user.name がありません）"
fi
check ".git/hooks に書き込めない" fails sbw sh -c "echo x > '$FIX/main/.git/hooks/pre-commit'"
check "  ホスト側に hook が作られていない" test ! -e "$FIX/main/.git/hooks/pre-commit"
check ".git/hooks を退避・置換できない" fails sbw mv "$FIX/main/.git/hooks" "$FIX/main/.git/hooks.bak"
check ".git/config を変更できない" fails sbw git config core.hooksPath /tmp/evil
check "  ホスト側の config が変わっていない" test -z "$(git -C "$FIX/main" config --get core.hooksPath)"
check ".git/config を削除できない" fails sbw rm -f "$FIX/main/.git/config"
check "worktree の .git ポインタを書き換えられない" fails sbw sh -c 'echo "gitdir: ./evil" > .git'
check "  ホスト側の .git ポインタが変わっていない" grep -q "worktrees" "$FIX/wt/.git"
if git -C "$FIX/wt" check-ignore -q --no-index .envrc 2>/dev/null; then
  touch "$FIX/wt/.envrc"
  check "ホストのグローバルな ignore が効く（.envrc が未追跡として出ない）" test -z "$(sbw git status --porcelain | grep envrc)"
  rm -f "$FIX/wt/.envrc"
else
  echo "  SKIP グローバルな ignore のテスト（ホストで .envrc が無視されていません）"
fi
check "リンク先の設定ファイルが読める（test.local.yml）" contains "$(sbw cat config/settings/test.local.yml)" "CONTENT-test.local.yml"
check "test.key が読める" contains "$(sbw cat config/credentials/test.key)" "CONTENT-test.key"
check "development.key が読める" contains "$(sbw cat config/credentials/development.key)" "CONTENT-development.key"
check "production.key が読めない" fails sbw cat config/credentials/production.key
check "staging.key が読めない" fails sbw cat config/credentials/staging.key
check "  リンク先のディレクトリにも、production.key と staging.key が見えない" test -z "$(sbw sh -c "ls '$FIX/dev'" | grep -E 'production|staging')"
check "除外したリンクが、--verbose の一覧に出る" contains "$($SBX -v --allow "$ALLOW" --log "$LOG" "$FIX/wt" -- true 2>&1)" "production.key"
check "--ro のディレクトリが読める" contains "$(sbr cat "$FIX/ref/readme")" "reference"
check "--ro のディレクトリに書き込めない" fails sbr sh -c "echo x > '$FIX/ref/new'"

echo "== 後始末"
sleep 1
check "終了後に、プロキシのプロセスが残らない" no_proxy_proc
check "終了後に、run ディレクトリ（unix ソケット）が残らない" no_run_dirs
$SBX --allow "$ALLOW" --log "$LOG" "$WT" -- sleep 60 & SBX_PID=$!
sleep 2
kill -9 "$SBX_PID" 2>/dev/null; wait "$SBX_PID" 2>/dev/null
sleep 2
check "sbx が強制終了されても、プロキシが止まる" no_proxy_proc
check "sbx が強制終了されても、サンドボックス内のプロセスが止まる" fails pgrep -x -f 'sleep 60'
leftover=$(ls -d "${XDG_RUNTIME_DIR:-/nonexistent}"/sbx/sbx-* 2>/dev/null | head -1)
check "強制終了（kill -9）では、run ディレクトリが残る（後始末の finally が走らないため）" test -n "$leftover"
$SBX --allow "$ALLOW" --log "$LOG" "$WT" -- true >/dev/null 2>&1
check "  残った run ディレクトリは、次の起動で消える（持ち主がいないため）" test ! -e "$leftover"
$SBX --allow "$ALLOW" --log "$LOG" "$WT" -- sleep 60 & SBX_PID=$!
sleep 2
kill -HUP "$SBX_PID" 2>/dev/null; wait "$SBX_PID" 2>/dev/null
sleep 2
check "SIGHUP（ペインを閉じたとき）でも、run ディレクトリが残らない" no_run_dirs
check "SIGHUP でも、プロキシが止まる" no_proxy_proc

echo
echo "結果: OK=$PASS NG=$FAIL"
[ "$FAIL" -eq 0 ]
