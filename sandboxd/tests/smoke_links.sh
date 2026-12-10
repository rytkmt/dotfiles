#!/bin/bash
# 煙テスト: worktree の外を指すリンクの先が、中で読み取り専用で読める。production と staging は見えない。
# RX1_WORKTREE と SMOKE_REAL_DB=1 があれば、rx_1 の DB つきの pspe も実行する（RX1_RSPEC_CMD で変えられる）。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/wt/config/credentials" "$tmp/outside" "$tmp/conf"
printf 'rubygems.org\n' > "$tmp/conf/allowlist.txt"
for n in test production staging; do echo "$n-secret" > "$tmp/outside/$n.key"; ln -s "$tmp/outside/$n.key" "$tmp/wt/config/credentials/$n.key"; done
export SBXD_CONFIG_DIR="$tmp/conf" SBXD_CONFIG="$tmp/none.toml" GIT_CONFIG_GLOBAL=/dev/null

echo "== リンク先が読める"
out="$("$sbxd" exec -w "$tmp/wt" -- cat config/credentials/test.key)"
[ "$out" = "test-secret" ] || { echo "NG: $out" >&2; exit 1; }
echo "== リンク先は読み取り専用"
if "$sbxd" exec -w "$tmp/wt" -- sh -c 'echo x >> config/credentials/test.key' 2>/dev/null; then echo "NG: 書けた" >&2; exit 1; fi
grep -qx "test-secret" "$tmp/outside/test.key" || { echo "NG: ホストのファイルが変わった" >&2; exit 1; }
echo "== production と staging は見えない"
for n in production staging; do
  if "$sbxd" exec -w "$tmp/wt" -- cat "config/credentials/$n.key" >/dev/null 2>&1; then echo "NG: $n が見えた" >&2; exit 1; fi
  if "$sbxd" exec -w "$tmp/wt" -- cat "$tmp/outside/$n.key" >/dev/null 2>&1; then echo "NG: $n の実体が見えた" >&2; exit 1; fi
done

if [ -n "${RX1_WORKTREE:-}" ] && [ "${SMOKE_REAL_DB:-}" = 1 ]; then
  echo "== rx_1 の DB つき rspec"
  printf '[db]\ndatabase_prefix = "%s"\nsettings_files = ["config/settings/test.local.yml"]\n' "${RX1_DB_PREFIX:?RX1_DB_PREFIX を指定してください}" > "$tmp/rx1.toml"
  unset GIT_CONFIG_GLOBAL
  SBXD_CONFIG="$tmp/rx1.toml" SBXD_CONFIG_DIR="$HOME/.config/sbxd" "$sbxd" exec -w "$RX1_WORKTREE" -- sh -c "${RX1_RSPEC_CMD:-pspe spec/models}"
fi
echo OK
