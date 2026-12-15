#!/bin/bash
# 煙テスト: sbxd が強制終了（SIGKILL）されて残った、コンテナ、ネットワーク、秘密の一時ディレクトリを、sbxd clean と、
# 次の起動時の自動の掃除で消す。動いているセッション（別の run ディレクトリのものも）は消さない。
set -eu
. "$(dirname "$0")/lib.sh"
sbxd_baseline
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

tmp="$(mktemp -d)"
cleanup_tmp() {
  # 途中で失敗しても、裏の sbxd を止め、強制終了したセッションの残骸も消してから、一時ディレクトリを消す
  for d in run_a run_b; do XDG_RUNTIME_DIR="$tmp/$d" "$sbxd" clean >/dev/null 2>&1 || true; done   # 強制終了した A の残骸（持ち主がいないものだけ）
  sbxd_stop_bg "${pid_a:-}" "${pid_b:-}"
  rm -rf "$tmp"
}
trap cleanup_tmp EXIT
mkdir -p "$tmp/wt" "$tmp/run_a" "$tmp/run_b"
chmod 700 "$tmp/run_a" "$tmp/run_b"
export SBXD_CONFIG="$tmp/none.toml" SMOKE_SECRET=s3
printf '[env]\nsecrets = ["SMOKE_SECRET"]\n' > "$tmp/none.toml"
sessions() { docker ps -a --filter label=sbxd.session --format '{{.Label "sbxd.session"}}' | sort -u; }
wait_box() { # 前からあったセッション以外の、新しいセッション名を出す
  local before="$1" s; for _ in $(seq 1 60); do
    s="$(comm -13 <(echo "$before") <(docker ps --filter name=sbxd-box- --format '{{.Label "sbxd.session"}}' | sort -u) | head -1)"
    [ -n "$s" ] && { echo "$s"; return 0; }; sleep 0.5; done; return 1; }

echo "== セッション B（別の run ディレクトリ。動いたまま）"
before="$(sessions)"
XDG_RUNTIME_DIR="$tmp/run_b" "$sbxd" exec -w "$tmp/wt" -- sleep 120 >/dev/null 2>&1 &
pid_b=$!
b="$(wait_box "$before")" || { echo "NG: B が起動しない" >&2; exit 1; }

echo "== セッション A を強制終了（SIGKILL）する"
before="$(sessions)"
XDG_RUNTIME_DIR="$tmp/run_a" "$sbxd" exec -w "$tmp/wt" -- sleep 120 >/dev/null 2>&1 &
pid_a=$!
a="$(wait_box "$before")" || { echo "NG: A が起動しない" >&2; exit 1; }
kill -KILL "$pid_a"; wait "$pid_a" 2>/dev/null || true
[ -d "$tmp/run_a/sbxd/$a" ] || { echo "NG: 前提: A の run ディレクトリが残っていない" >&2; exit 1; }
docker ps -a --filter "label=sbxd.session=$a" -q | grep -q . || { echo "NG: 前提: A のコンテナが残っていない" >&2; exit 1; }
echo "残った: run ディレクトリ、コンテナ $(docker ps -a --filter "label=sbxd.session=$a" -q | wc -l) 個、ネットワーク"

echo "== sbxd clean --dry-run は、消さない"
XDG_RUNTIME_DIR="$tmp/run_a" "$sbxd" clean --dry-run | grep -q "sbxd-box-$a" || { echo "NG: dry-run に A がない" >&2; exit 1; }
[ -d "$tmp/run_a/sbxd/$a" ] || { echo "NG: dry-run で消えた" >&2; exit 1; }

echo "== sbxd clean で、A の残骸だけが消える"
XDG_RUNTIME_DIR="$tmp/run_a" "$sbxd" clean
[ ! -e "$tmp/run_a/sbxd/$a" ] || { echo "NG: A の run ディレクトリ（秘密）が残っている" >&2; exit 1; }
docker ps -a --filter "label=sbxd.session=$a" -q | grep -q . && { echo "NG: A のコンテナが残っている" >&2; exit 1; }
docker network ls --filter "label=sbxd.session=$a" -q | grep -q . && { echo "NG: A のネットワークが残っている" >&2; exit 1; }
docker ps --filter "label=sbxd.session=$b" -q | grep -q . || { echo "NG: 動いている B のコンテナが消えた" >&2; exit 1; }
[ -d "$tmp/run_b/sbxd/$b" ] || { echo "NG: B の run ディレクトリが消えた" >&2; exit 1; }

echo "== 次の起動時に、自動で掃除される"
before="$(sessions)"
XDG_RUNTIME_DIR="$tmp/run_a" "$sbxd" exec -w "$tmp/wt" -- sleep 120 >/dev/null 2>&1 &
pid_a=$!
a="$(wait_box "$before")" || { echo "NG: A2 が起動しない" >&2; exit 1; }
kill -KILL "$pid_a"; wait "$pid_a" 2>/dev/null || true
out="$(XDG_RUNTIME_DIR="$tmp/run_a" "$sbxd" exec -w "$tmp/wt" -- true 2>&1)"
echo "$out" | grep -q "残骸を掃除しました" || { echo "NG: 起動時に掃除されない: $out" >&2; exit 1; }
docker ps -a --filter "label=sbxd.session=$a" -q | grep -q . && { echo "NG: A2 のコンテナが残っている" >&2; exit 1; }
docker ps --filter "label=sbxd.session=$b" -q | grep -q . || { echo "NG: 動いている B のコンテナが消えた" >&2; exit 1; }

echo "== B を終えると、B も後始末される"
kill -TERM "$pid_b"; wait "$pid_b" 2>/dev/null || true; pid_b=""
for _ in $(seq 1 30); do docker ps -a --filter "label=sbxd.session=$b" -q | grep -q . || break; sleep 0.5; done
docker ps -a --filter "label=sbxd.session=$b" -q | grep -q . && { echo "NG: B のコンテナが残っている" >&2; exit 1; }
echo OK
