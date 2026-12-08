#!/bin/bash
# 煙テスト: sbxd build でイメージができ、2回目は再ビルドしないこと。中に必要な道具が入っていること。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

echo "== 1回目の build"
"$sbxd" build | tee /tmp/sbxd_smoke_image_1.txt
tag="$(sed 's/.*: //' /tmp/sbxd_smoke_image_1.txt | tail -1)"
echo "== 2回目の build（変更なしなので、再ビルドしない）"
out="$("$sbxd" build)"
echo "$out"
case "$out" in *変更なし*) ;; *) echo "NG: 再ビルドされた" >&2; exit 1 ;; esac

echo "== 道具の確認（tag=$tag）"
run() { docker run --rm --cap-drop ALL --security-opt no-new-privileges --read-only --user "$(id -u):$(id -g)" --tmpfs /tmp --env HOME=/tmp "$tag" "$@"; }
if run sh -c 'command -v ruby' >/dev/null 2>&1; then echo "NG: Ruby 本体が入っている" >&2; exit 1; fi
run sh -c 'for c in zsh tmux git glab nvim fzf jq rg psql python3 node kiro-cli rbenv; do command -v $c >/dev/null || { echo "NG: $c がない" >&2; exit 1; }; done'
run sh -c 'node --version; kiro-cli --version; nvim --version | head -1; glab --version | head -1; fzf --version; ls /usr/share/mime/packages/freedesktop.org.xml'
echo OK
