#!/bin/bash
# 煙テスト: コンテナの中の clipcopy、clippaste、lemonade の copy と paste が、ホストのクリップボード（ここでは、ファイルに書く偽の
# lemonade）に届く。copy と paste 以外は拒否される。合言葉がない接続は使えない。待ち受けはゲートウェイ IP だけ。
# [clipboard] enabled がなければ、中継は起動しない。
# SMOKE_REAL_CLIPBOARD=1 なら、本来の設定（ホストの本当のクリップボード）で、copy と paste を往復する（元の内容は戻す）。
set -eu
. "$(dirname "$0")/lib.sh"
sbxd_baseline
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/wt"
cat > "$tmp/fake-lemonade" <<SH
#!/bin/sh
case "\$1" in
  copy) cat > "$tmp/clipboard" ;;
  paste) cat "$tmp/clipboard" ;;
  *) exit 9 ;;
esac
SH
chmod +x "$tmp/fake-lemonade"
printf 'host-text' > "$tmp/clipboard"
printf '[clipboard]\nenabled = true\nlemonade = "%s"\n' "$tmp/fake-lemonade" > "$tmp/config.toml"
export SBXD_CONFIG="$tmp/config.toml"
inside() { "$sbxd" exec -w "$tmp/wt" -- sh -c "$1"; }

echo "== paste（ホスト → コンテナ）: clippaste と lemonade paste"
[ "$(inside 'clippaste')" = "host-text" ] || { echo "NG: clippaste" >&2; exit 1; }
[ "$(inside 'lemonade paste')" = "host-text" ] || { echo "NG: lemonade paste" >&2; exit 1; }
echo "== copy（コンテナ → ホスト）: clipcopy と lemonade copy"
inside 'echo -n "コンテナから" | clipcopy'
[ "$(cat "$tmp/clipboard")" = "コンテナから" ] || { echo "NG: clipcopy" >&2; exit 1; }
inside 'lemonade copy "lemonade から"'
[ "$(cat "$tmp/clipboard")" = "lemonade から" ] || { echo "NG: lemonade copy" >&2; exit 1; }
echo "== copy と paste 以外は拒否"
if inside 'lemonade open https://example.com' 2>/dev/null; then echo "NG: open が通った" >&2; exit 1; fi
echo "== 合言葉がない接続は拒否（置き換えのコマンドを使わず、直接つなぐ）"
out="$(inside 'python3 -c "
import socket
h, _, p = open(\"/run/sbxd/clipboard\").read().strip().rpartition(\":\")
s = socket.create_connection((h, int(p)), 5); s.sendall(b\"PASTE\n\"); s.shutdown(socket.SHUT_WR); print(s.recv(100))
"')"
echo "$out" | grep -q "ERR" || { echo "NG: 合言葉なしで通った: $out" >&2; exit 1; }
echo "== 待ち受けは、内部ネットワークのゲートウェイ IP だけ"
addr="$(inside 'cat /run/sbxd/clipboard')"
case "$addr" in 127.*|0.0.0.0*) echo "NG: ループバックか全体で待ち受けている: $addr" >&2; exit 1 ;; esac
echo "待ち受け: $addr"

echo "== [clipboard] enabled がなければ、中継は起動しない（paste でホストの中身が読めないように）"
printf '[clipboard]\nlemonade = "%s"\n' "$tmp/fake-lemonade" > "$tmp/off.toml"
if SBXD_CONFIG="$tmp/off.toml" "$sbxd" exec -w "$tmp/wt" -- clippaste >/dev/null 2>&1; then echo "NG: 無効なのに読めた" >&2; exit 1; fi

if [ "${SMOKE_REAL_CLIPBOARD:-}" = 1 ]; then
  echo "== 本来の設定で、ホストのクリップボードを往復する"
  saved="$(clippaste 2>/dev/null || true)"
  env -u SBXD_CONFIG "$sbxd" exec -w "$tmp/wt" -- sh -c 'clipcopy "sbxd-smoke-$$" && clippaste' | grep -q "sbxd-smoke-" || { echo "NG: 本来のクリップボード" >&2; exit 1; }
  printf '%s' "$saved" | clipcopy 2>/dev/null || true     # 元に戻す
fi
echo OK
