#!/usr/bin/env bash
# tmux の煙テスト: sbx と同じ tmux の中で（テスト用の sbx_exec.py --tmux で、1つ目のウィンドウを任意のコマンドにして）、ウィンドウどうしが、同じサンドボックスを
# 共有すること、tmux を抜けると後始末されることを検証する。疑似端末（pty）で sbx を動かす。外部への通信は行わない。
#   bash sandbox/tests/smoke_tmux.sh
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SBX="$ROOT/sandbox/tests/sbx_exec.py"
WT=$(mktemp -d "$HOME/.sbx-smoke-tmux.XXXXXX")
WORK=$(mktemp -d)
: > "$WORK/allow.txt"
PASS=0; FAIL=0
trap 'rm -rf "$WT" "$WORK"' EXIT

ok() { echo "  OK   $1"; PASS=$((PASS + 1)); }
ng() { echo "  NG   $1"; FAIL=$((FAIL + 1)); }
check() { local desc=$1; shift; if "$@"; then ok "$desc"; else ng "$desc"; fi; }

# 最初のウィンドウで実行するスクリプト: 2つ目のウィンドウ（shell）と、新しく作ったウィンドウから、名前空間などを書き出し、
# 最後に tmux を終わらせる（すると、sbx が終わる）。
cat > "$WT/first.sh" <<'EOS'
T="tmux -S /run/sbx/tmux/sock"
readlink /proc/self/ns/net > ns1
readlink /proc/self/ns/mnt >> ns1
$T new-window -d -n probe "readlink /proc/self/ns/net > ns2; readlink /proc/self/ns/mnt >> ns2; echo \$SHELL > shell2; [ -e \$HOME/.ssh ] && echo yes > ssh2 || echo no > ssh2"
sleep 2
$T list-windows -F '#{window_name}' > windows
$T show-options -g status-position > status
$T show-options -g prefix > prefix
$T show-options -g prefix2 >> prefix
$T list-keys -T prefix d > key_d 2>&1
$T list-keys -T prefix q > key_q 2>&1
command -v herdr-open-nvim > shim_path
echo hello > opened.txt
herdr-open-nvim opened.txt > shim_out 2>&1; echo $? >> shim_out
sleep 2
$T list-panes -F '#{pane_current_command}' > panes_after_open
echo "$TMUX" > tmux_env
sleep 1
$T kill-server
EOS

# pty で sbx を動かし、終わるまで待って、終了コードを返す
cat > "$WORK/pty_run.py" <<'EOS'
import os, pty, select, sys, time
pid, fd = pty.fork()
if pid == 0:
    os.environ["TERM"] = "xterm-256color"
    os.execvp(sys.argv[1], sys.argv[1:])
end = time.time() + 40
while time.time() < end:
    r, _, _ = select.select([fd], [], [], 0.5)
    if r:
        try:
            os.read(fd, 65536)
        except OSError:
            pass                      # 子が端末を閉じた。終了を待つ
    done, status = os.waitpid(pid, os.WNOHANG)
    if done:
        sys.exit(os.waitstatus_to_exitcode(status))
os.kill(pid, 9)
os.waitpid(pid, 0)
sys.exit(124)
EOS

echo "== tmux の中（pty の中。1つ目のウィンドウでテスト用のスクリプト）"
python3 "$WORK/pty_run.py" python3 "$SBX" --tmux --allow "$WORK/allow.txt" --log "$WORK/proxy.log" "$WT" -- bash "$WT/first.sh"
rc=$?
check "sbx が、tmux を抜けたあとに終わる（タイムアウトしない）" test "$rc" != 124
check "最初のウィンドウ（コマンド）と、shell のウィンドウがある" bash -c "grep -qx bash '$WT/windows' && grep -qx shell '$WT/windows'"
check "  新しく作ったウィンドウも、同じサンドボックスを共有する（ネットワークとマウントの名前空間が同じ）" cmp -s "$WT/ns1" "$WT/ns2"
check "  新しいウィンドウでも、ホームの秘密（~/.ssh）は見えない" test "$(cat "$WT/ssh2" 2>/dev/null)" = no
check "  シェルは、サンドボックス用の設定（SHELL）になっている" test -n "$(cat "$WT/shell2" 2>/dev/null)"
check "tmux の設定ファイル（sandbox/tmux.conf）が読み込まれ、ステータスバーは上" grep -q "top" "$WT/status"
check "  prefix は C-b（押すキーは ctrl+shift+b。herdr が 0x02 として渡す）、prefix2 は S-C-b" bash -c "grep -q 'prefix C-b' '$WT/prefix' && grep -q 'prefix2 S-C-b' '$WT/prefix'"
check "  離脱（prefix d）は、ウィンドウを閉じる操作になり、detach ではない" bash -c "! grep -q detach '$WT/key_d'"
check "  prefix q は、離脱が無効だと表示するだけ" grep -q "display-message" "$WT/key_q"
check "tmux の中である（TMUX が設定されている）" grep -q "/run/sbx/tmux/sock" "$WT/tmux_env"
check "herdr-open-nvim は、sbx の置き換え（/run/sbx/bin）が使われる" grep -qx "/run/sbx/bin/herdr-open-nvim" "$WT/shim_path"
check "  置き換えは、tmux を右に分割して、nvim でファイルを開く" bash -c "grep -qx 0 '$WT/shim_out' && grep -qx nvim '$WT/panes_after_open'"

echo "== 後始末"
sleep 1
check "プロキシのプロセスが残らない" bash -c "! pgrep -f '[e]gress_proxy.py --listen unix' >/dev/null"
check "サンドボックスの tmux のサーバーが残らない" bash -c "! pgrep -f '[t]mux -S /run/sbx/tmux/sock' >/dev/null"
check "run ディレクトリ（tmux のソケットを含む）が残らない" bash -c "[ -z \"\$(ls -A '${XDG_RUNTIME_DIR:-/nonexistent}/sbx' 2>/dev/null)\" ]"

echo
echo "結果: OK=$PASS NG=$FAIL"
[ "$FAIL" -eq 0 ]
