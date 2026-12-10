#!/bin/bash
# 煙テスト: worktree の名前でプロファイルが選ばれ、合わせて使われる（ro、rw、env）。--profile で固定できる。-v で要約が出る。
# RX1_WORKTREE と SMOKE_REAL_DB=1 があれば、本来の設定（~/.config/sbxd）で、rx_1 のプロファイルと DB つきの pspe を確かめる。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/home_ro/ref" "$tmp/ws/app__x" "$tmp/ws/lib__y" "$tmp/extra" "$tmp/profiles"
echo ref > "$tmp/home_ro/ref/r.txt"
printf '[mounts]\nro = ["%s"]\nrw = ["%s"]\n[env]\npass = ["SMOKE_APP"]\n' "$tmp/home_ro" "$tmp/extra" > "$tmp/profiles/app.toml"
printf '[env]\npass = ["SMOKE_LIB"]\n' > "$tmp/profiles/lib.toml"
export SBXD_CONFIG="$tmp/none.toml" SBXD_PROFILE_DIR="$tmp/profiles" SMOKE_APP=a SMOKE_LIB=l GIT_CONFIG_GLOBAL=/dev/null

echo "== worktree の名前で、プロファイルが選ばれ、合わせて使われる"
out="$("$sbxd" exec -v -w "$tmp/ws/app__x" -w "$tmp/ws/lib__y" -- sh -c 'echo "$SMOKE_APP $SMOKE_LIB"; cat '"$tmp"'/home_ro/ref/r.txt; touch '"$tmp"'/extra/w && echo rw-ok; touch '"$tmp"'/home_ro/x 2>/dev/null || echo ro-ok; sbxd show' 2>"$tmp/err")"
echo "$out"
grep -q "プロファイル: app（app__x）, lib（lib__y）" "$tmp/err" || { echo "NG: 要約にプロファイルがない" >&2; cat "$tmp/err" >&2; exit 1; }
for want in "a l" ref rw-ok ro-ok "$(realpath "$tmp/extra")"; do
  echo "$out" | grep -qF "$want" || { echo "NG: $want がない" >&2; exit 1; }
done

echo "== --profile で固定する（lib だけ。app の ro と env は効かない）"
out="$("$sbxd" exec --profile lib -w "$tmp/ws/app__x" -- sh -c 'echo "[$SMOKE_APP][$SMOKE_LIB]"; test -e '"$tmp"'/home_ro/ref/r.txt && echo seen || echo hidden')"
[ "$out" = "$(printf '[][l]\nhidden')" ] || { echo "NG: $out" >&2; exit 1; }

echo "== -w なしで、端末がなければ、エラー（fzf は端末が要る）"
if "$sbxd" exec -- true 2>/dev/null; then echo "NG: -w なしで動いた" >&2; exit 1; fi

if [ -n "${RX1_WORKTREE:-}" ] && [ "${SMOKE_REAL_DB:-}" = 1 ]; then
  echo "== rx_1 のプロファイルと DB つきの pspe（本来の設定）"
  env -u SBXD_CONFIG -u SBXD_PROFILE_DIR -u GIT_CONFIG_GLOBAL "$sbxd" exec -v -w "$RX1_WORKTREE" -- sh -c "${RX1_RSPEC_CMD:-pspe spec/models}"
fi
echo OK
