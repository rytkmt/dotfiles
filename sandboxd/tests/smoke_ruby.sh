#!/bin/bash
# 煙テスト: Ruby の版を、コンテナの中の rbenv が worktree ごとに選ぶ（.ruby-version、既定の版、複数の worktree）。
# bundle install が通り、同時に実行しても壊れない。Ruby は読み取り専用。
# 環境変数: SMOKE_RUBY_VERSION（既定 3.4.13）、SMOKE_RUBY_OTHER（別の版。既定 3.4.10）、SMOKE_RUBY_DEFAULT（既定の版。既定 3.3.10）、
#           RX1_WORKTREE（あれば、その bundle install も確かめる）。
# SBXD_CACHE は、既定の ~/.cache/sbxd（作り直せるキャッシュ）。
set -eu
. "$(dirname "$0")/lib.sh"
sbxd_baseline
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"
version="${SMOKE_RUBY_VERSION:-3.4.13}"
other="${SMOKE_RUBY_OTHER:-3.4.10}"
default="${SMOKE_RUBY_DEFAULT:-3.3.10}"

for v in "$version" "$other" "$default"; do
  echo "== sbxd prepare $v"
  "$sbxd" prepare "$v"
done

wt="$(mktemp -d)"
p1="" p2=""
trap 'sbxd_stop_bg "$p1" "$p2"; rm -rf "$wt"' EXIT     # 途中で失敗しても、裏の sbxd を止めてから消す
mkdir "$wt/app" "$wt/lib" "$wt/plain"
echo "$version" > "$wt/app/.ruby-version"
echo "$other" > "$wt/lib/.ruby-version"
printf 'source "https://rubygems.org"\ngem "rake"\n' > "$wt/app/Gemfile"
cfg="$wt/config.toml"
printf '[ruby]\ndefault = "%s"\n' "$default" > "$cfg"
export SBXD_CONFIG="$cfg"

echo "== worktree ごとに版が選ばれる（.ruby-version、なければ既定の版）。cd したあとも効く"
out="$("$sbxd" exec -w "$wt/app" -w "$wt/lib" -w "$wt/plain" -- sh -c "
  for d in app lib plain; do cd $wt/\$d; printf '%s: ' \$d; ruby -e 'print RUBY_VERSION'; echo; done")"
echo "$out"
[ "$out" = "$(printf 'app: %s\nlib: %s\nplain: %s' "$version" "$other" "$default")" ] || { echo "NG: 版が違う" >&2; exit 1; }

echo "== .ruby-version のない worktree だけでも、Ruby が使える（ホストの rbenv のグローバルの版か、設定の既定）"
out="$("$sbxd" exec -w "$wt/plain" -- ruby -e 'print RUBY_VERSION')"
[ "$out" = "$default" ] || { echo "NG: 既定の版が違う: $out" >&2; exit 1; }

echo "== rbenv の参照"
"$sbxd" exec -w "$wt/app" -- sh -c 'rbenv version-name && rbenv versions | wc -l'

echo "== bundle install（簡易）"
"$sbxd" exec -w "$wt/app" -- sh -c 'bundle install && bundle exec rake --version'

echo "== Ruby は読み取り専用"
if "$sbxd" exec -w "$wt/app" -- sh -c "touch /opt/rbenv-src/versions/$version/x" 2>/dev/null; then echo "NG: Ruby を書き換えられた" >&2; exit 1; fi

echo "== 同時の bundle install（ロックで壊れない）"
"$sbxd" exec -w "$wt/app" -- sh -c 'bundle install' &
p1=$!
"$sbxd" exec -w "$wt/app" -- sh -c 'bundle install' &
p2=$!
wait "$p1" "$p2"
p1="" p2=""

if [ -n "${RX1_WORKTREE:-}" ]; then
  echo "== rx_1 の bundle install"
  env -u SBXD_CONFIG "$sbxd" exec -w "$RX1_WORKTREE" -- sh -c 'bundle install && bundle exec ruby -e "puts :ok"'
fi
echo OK
