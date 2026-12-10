#!/bin/bash
# 煙テスト: 秘密が docker inspect、ps、ログのどこにも出ない。中では環境変数として使える。
# 終了後に、一時ディレクトリが残らない。コミットの作者と、credential helper が動く。
# ダミーのトークンとホスト名だけを使う（実際のトークンは使わない）。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/wt" "$tmp/conf" "$tmp/state" "$tmp/run"
chmod 700 "$tmp/run"
printf 'rubygems.org\n' > "$tmp/conf/allowlist.txt"
printf '[env]\nsecrets = ["SMOKE_SECRET"]\n[gitlab]\nhost = "gitlab.example.test"\n' > "$tmp/config.toml"
printf '[user]\n\tname = Smoke Tester\n\temail = smoke@example.test\n' > "$tmp/gitconfig_host"
export SBXD_CONFIG_DIR="$tmp/conf" SBXD_CONFIG="$tmp/config.toml" XDG_STATE_HOME="$tmp/state" XDG_RUNTIME_DIR="$tmp/run"
export GIT_CONFIG_GLOBAL="$tmp/gitconfig_host" SBXD_GITLAB_TOKEN_FILE="$tmp/none"
export SMOKE_SECRET="smoke-secret-value-1" GITLAB_TOKEN="smoke-gitlab-token-2"

echo "== 中で環境変数として使える"
out="$("$sbxd" exec -w "$tmp/wt" -- sh -c 'echo "$SMOKE_SECRET $GITLAB_TOKEN $GITLAB_HOST"')"
[ "$out" = "smoke-secret-value-1 smoke-gitlab-token-2 gitlab.example.test" ] || { echo "NG: $out" >&2; exit 1; }

echo "== コミットの作者と credential helper"
out="$("$sbxd" exec -w "$tmp/wt" -- sh -c 'git config user.name; git config user.email; printf "protocol=https\nhost=gitlab.example.test\n\n" | git credential fill')"
echo "$out" | grep -q "Smoke Tester" || { echo "NG: user.name" >&2; exit 1; }
echo "$out" | grep -q "smoke@example.test" || { echo "NG: user.email" >&2; exit 1; }
echo "$out" | grep -q "^password=smoke-gitlab-token-2$" || { echo "NG: credential helper" >&2; exit 1; }
echo "$out" | grep -q "^username=oauth2$" || { echo "NG: credential helper の username" >&2; exit 1; }

echo "== 起動中のコンテナで、docker inspect と ps に秘密が出ない"
"$sbxd" exec -w "$tmp/wt" -- sh -c 'sleep 20' &
pid=$!
for _ in $(seq 1 30); do
  cid="$(docker ps --filter name=sbxd-box- -q | head -1)"
  [ -n "$cid" ] && break
  sleep 0.5
done
[ -n "$cid" ] || { echo "NG: コンテナが見つからない" >&2; exit 1; }
inspect="$(docker inspect "$cid")"
hostps="$(ps -eo args)"
dockerps="$(docker ps --no-trunc)"
for v in smoke-secret-value-1 smoke-gitlab-token-2; do
  for name in inspect hostps dockerps; do
    if printf '%s' "${!name}" | grep -q "$v"; then echo "NG: $name に秘密が出ている" >&2; exit 1; fi
  done
done
echo "出ていない（docker inspect、ps、docker ps）"
echo "== 起動中は、一時ディレクトリがあり、権限は 0700"
dir="$(ls -d "$tmp"/run/sbxd/*/ | head -1)"
[ "$(stat -c %a "$dir")" = "700" ] || { echo "NG: 権限" >&2; exit 1; }
wait "$pid"

echo "== 終了後に、一時ディレクトリが残らない"
left="$(ls -A "$tmp/run/sbxd" | wc -l)"
[ "$left" = 0 ] || { echo "NG: 残っている ($left)" >&2; exit 1; }
echo "== 強制終了（SIGTERM）でも消える"
"$sbxd" exec -w "$tmp/wt" -- sh -c 'sleep 30' &
pid=$!
for _ in $(seq 1 30); do [ -n "$(ls -A "$tmp/run/sbxd" 2>/dev/null)" ] && break; sleep 0.3; done
kill -TERM "$pid"
wait "$pid" || true
[ "$(ls -A "$tmp/run/sbxd" | wc -l)" = 0 ] || { echo "NG: SIGTERM のあとに残っている" >&2; exit 1; }
# シグナルで終わったときのコンテナの後始末は、別のプロセスが続ける（待たない）ので、少し待つ
for _ in $(seq 1 30); do docker ps -a --filter label=sbxd.session -q | grep -q . || break; sleep 0.5; done
docker ps -a --filter label=sbxd.session -q | grep -q . && { echo "NG: コンテナが残っている" >&2; exit 1; }
for _ in $(seq 1 10); do docker network ls --filter label=sbxd.session -q | grep -q . || break; sleep 0.5; done
docker network ls --filter label=sbxd.session -q | grep -q . && { echo "NG: ネットワークが残っている" >&2; exit 1; }
echo OK
