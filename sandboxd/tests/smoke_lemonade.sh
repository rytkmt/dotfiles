#!/bin/bash
# 煙テスト: コンテナの中の lemonade の copy と paste が、ホストのクリップボード（ここでは、ファイルに書く偽の lemonade）に届く。
# copy と paste 以外は拒否される。合言葉がない接続、ゲートウェイ以外のアドレスからは使えない。
# SMOKE_REAL_LEMONADE=1 なら、本来の設定の [lemonade]（Windows のクリップボード）で、copy と paste を往復する。
set -eu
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
printf '[lemonade]\npath = "%s"\n' "$tmp/fake-lemonade" > "$tmp/config.toml"
export SBXD_CONFIG="$tmp/config.toml"
inside() { "$sbxd" exec -w "$tmp/wt" -- sh -c "$1"; }

echo "== paste（ホスト → コンテナ）"
[ "$(inside 'lemonade paste')" = "host-text" ] || { echo "NG: paste" >&2; exit 1; }
echo "== copy（コンテナ → ホスト）"
inside 'echo -n "コンテナから" | lemonade copy'
[ "$(cat "$tmp/clipboard")" = "コンテナから" ] || { echo "NG: copy" >&2; exit 1; }
echo "== copy と paste 以外は拒否"
if inside 'lemonade open https://example.com' 2>/dev/null; then echo "NG: open が通った" >&2; exit 1; fi
echo "== 合言葉がない接続は拒否（中の lemonade を使わず、直接つなぐ）"
out="$(inside 'python3 -c "
import socket
h, _, p = open(\"/run/sbxd/lemonade\").read().strip().rpartition(\":\")
s = socket.create_connection((h, int(p)), 5); s.sendall(b\"PASTE\n\"); s.shutdown(socket.SHUT_WR); print(s.recv(100))
"')"
echo "$out" | grep -q "ERR" || { echo "NG: 合言葉なしで通った: $out" >&2; exit 1; }
echo "== 待ち受けは、内部ネットワークのゲートウェイ IP だけ"
addr="$(inside 'cat /run/sbxd/lemonade')"
case "$addr" in 127.*|0.0.0.0*) echo "NG: ループバックか全体で待ち受けている: $addr" >&2; exit 1 ;; esac
echo "待ち受け: $addr"

if [ "${SMOKE_REAL_LEMONADE:-}" = 1 ]; then
  echo "== 本来の設定で、Windows のクリップボードを往復する"
  saved="$("$HOME/.local/bin/lemonade" paste 2>/dev/null || true)"
  env -u SBXD_CONFIG "$sbxd" exec -w "$tmp/wt" -- sh -c 'lemonade copy "sbxd-smoke-$$" && lemonade paste' | grep -q "sbxd-smoke-" || { echo "NG: 本来のクリップボード" >&2; exit 1; }
  printf '%s' "$saved" | "$HOME/.local/bin/lemonade" copy 2>/dev/null || true     # 元に戻す
fi
echo OK
