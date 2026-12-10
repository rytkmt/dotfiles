#!/bin/bash
# 煙テスト: 中の ruby -v が worktree の版を示し、bundle install が通ること（gem は版ごとの共有の置き場）。
# 環境変数: SMOKE_RUBY_VERSION（既定 3.4.13）、RX1_WORKTREE（あれば、その bundle install も確かめる）。
# SBXD_CACHE は、既定の ~/.cache/sbxd（作り直せるキャッシュ）。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"
version="${SMOKE_RUBY_VERSION:-3.4.13}"

echo "== sbxd prepare $version"
"$sbxd" prepare "$version"

wt="$(mktemp -d)"
trap 'rm -rf "$wt"' EXIT
echo "$version" > "$wt/.ruby-version"
printf 'source "https://rubygems.org"\ngem "rake"\n' > "$wt/Gemfile"

echo "== ruby -v"
out="$("$sbxd" exec -w "$wt" -- ruby -v)"
echo "$out"
case "$out" in "ruby $version"*) ;; *) echo "NG: 版が違う" >&2; exit 1 ;; esac

echo "== bundle install（簡易）"
"$sbxd" exec -w "$wt" -- sh -c 'bundle install && bundle exec rake --version'

echo "== Ruby は読み取り専用"
if "$sbxd" exec -w "$wt" -- sh -c "touch /opt/rbenv-src/versions/$version/x" 2>/dev/null; then echo "NG: Ruby を書き換えられた" >&2; exit 1; fi

echo "== 同時の bundle install（ロックで壊れない）"
"$sbxd" exec -w "$wt" -- sh -c 'bundle install' &
"$sbxd" exec -w "$wt" -- sh -c 'bundle install' &
wait

if [ -n "${RX1_WORKTREE:-}" ]; then
  echo "== rx_1 の bundle install"
  "$sbxd" exec -w "$RX1_WORKTREE" -- sh -c 'bundle install && bundle exec ruby -e "puts :ok"'
fi
echo OK
