#!/bin/bash
# 煙テスト: 内部ネットワークとプロキシ。enforce で許可リスト外へ出られず、許可したホストへは出られる。
# コンテナから、プロキシを通さない直接の外向き通信はできない。終了後に、コンテナとネットワークが残らない。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/wt" "$tmp/conf" "$tmp/state"
printf 'rubygems.org\n' > "$tmp/conf/allowlist.txt"
export SBXD_CONFIG_DIR="$tmp/conf" SBXD_CONFIG="$tmp/none.toml" XDG_STATE_HOME="$tmp/state"
inside() { "$sbxd" exec -w "$tmp/wt" "$@"; }
code() { echo "curl -sS -o /dev/null -m 15 -w '%{http_code}' $1"; }

echo "== enforce: 許可したホストへは出られる"
out="$(inside -- sh -c "$(code https://rubygems.org)")"
case "$out" in 200|301|302) echo "rubygems.org -> $out" ;; *) echo "NG: $out" >&2; exit 1 ;; esac

echo "== enforce: 許可リスト外へは出られない"
if inside -- sh -c "$(code https://example.com)" >/dev/null 2>&1; then echo "NG: example.com に出られた" >&2; exit 1; fi
echo "example.com -> 拒否"

echo "== プロキシを通さない直接の外向き通信はできない"
for url in https://rubygems.org https://1.1.1.1; do
  if inside -- sh -c "curl -sS -o /dev/null -m 8 --noproxy '*' $url" >/dev/null 2>&1; then echo "NG: 直接出られた: $url" >&2; exit 1; fi
  echo "直接 $url -> 失敗"
done

echo "== log モード: 許可リスト外も通り、記録される"
out="$(inside --mode log -- sh -c "$(code https://example.com)")"
case "$out" in 200|301|302|403|404) echo "example.com -> $out" ;; *) echo "NG: $out" >&2; exit 1 ;; esac
grep -q '"decision": "log".*example.com' "$tmp/state/sbxd/proxy.log" || { echo "NG: 記録がない" >&2; exit 1; }
grep -q '"decision": "deny".*example.com' "$tmp/state/sbxd/proxy.log" || { echo "NG: deny の記録がない" >&2; exit 1; }

echo "== 後始末: コンテナとネットワークが残らない"
left="$(docker ps -a --filter label=sbxd.session -q | wc -l)$(docker network ls --filter label=sbxd.session -q | wc -l)"
[ "$left" = "00" ] || { echo "NG: 残っている ($left)" >&2; exit 1; }
echo OK
