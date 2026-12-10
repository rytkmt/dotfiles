#!/bin/bash
# 煙テスト: sbxd -w WORKTREE で、コンテナの中の tmux が開く（1つ目のウィンドウにエージェント、2つ目にシェル）。
# tmux を抜けると、コンテナ、ネットワーク、一時ファイルが消える。sbxd show と [mounts] state も確かめる。
# 端末が要るので、script(1) で疑似端末を用意する。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/wt" "$tmp/data" "$tmp/run"
chmod 700 "$tmp/run"
printf '[mounts]\nstate = ["~/.sbxd_smoke_history", "~/.local/state/sbxd_smoke/"]\n[shell]\npath = "/usr/bin/zsh"\n' > "$tmp/config.toml"
export SBXD_CONFIG="$tmp/config.toml" XDG_DATA_HOME="$tmp/data" XDG_RUNTIME_DIR="$tmp/run"
# Kiro の認証の取り込み先（XDG_DATA_HOME の下）を、テスト用にする。ホストの Kiro の認証は読むだけ
mkdir -p "$tmp/data/sbxd"

echo "== tmux が開く"
script -qec "$sbxd -w $tmp/wt" /dev/null > "$tmp/script.log" 2>&1 &
pid=$!
box=""
for _ in $(seq 1 60); do
  box="$(docker ps --filter name=sbxd-box- --format '{{.Names}}' | head -1)"
  [ -n "$box" ] && docker exec "$box" tmux -S /tmp/sbxd-tmux.sock has-session 2>/dev/null && break
  sleep 0.5
done
[ -n "$box" ] || { echo "NG: コンテナが起動しない" >&2; cat "$tmp/script.log" >&2; exit 1; }
t() { docker exec "$box" tmux -S /tmp/sbxd-tmux.sock "$@"; }
windows="$(t list-windows -F '#{window_index}:#{window_name}')"
echo "$windows"
[ "$windows" = "$(printf '1:kiro\n2:shell')" ] || { echo "NG: ウィンドウが違う" >&2; exit 1; }
t list-panes -t sbxd:kiro -F '#{pane_current_command}' | grep -q kiro || { echo "NG: 1つ目のウィンドウで Kiro が動いていない" >&2; exit 1; }
[ "$(t show-environment -g SHELL 2>/dev/null || docker exec "$box" sh -c 'echo SHELL=$SHELL')" = "SHELL=/usr/bin/zsh" ] || { echo "NG: シェルの指定" >&2; exit 1; }

echo "== sbxd show"
docker exec "$box" sbxd show | grep -q "$(realpath "$tmp/wt")  ← 作業ディレクトリ" || { echo "NG: sbxd show" >&2; exit 1; }

echo "== [mounts] state は sbxd 専用の置き場に残る"
docker exec "$box" sh -c 'echo hist >> ~/.sbxd_smoke_history && touch ~/.local/state/sbxd_smoke/x'
grep -qx hist "$tmp/data/sbxd/state/.sbxd_smoke_history" || { echo "NG: state のファイル" >&2; exit 1; }
[ -e "$tmp/data/sbxd/state/.local/state/sbxd_smoke/x" ] || { echo "NG: state のディレクトリ" >&2; exit 1; }
[ ! -e "$HOME/.sbxd_smoke_history" ] || { echo "NG: ホストのホームに残った" >&2; exit 1; }

echo "== tmux を抜けると、コンテナが終わり、後始末される"
t kill-server
for _ in $(seq 1 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
kill -0 "$pid" 2>/dev/null && { echo "NG: sbxd が終わらない" >&2; exit 1; }
docker ps -a --filter label=sbxd.session -q | grep -q . && { echo "NG: コンテナが残っている" >&2; exit 1; }
docker network ls --filter label=sbxd.session -q | grep -q . && { echo "NG: ネットワークが残っている" >&2; exit 1; }
[ -z "$(ls -A "$tmp/run/sbxd" 2>/dev/null)" ] || { echo "NG: 一時ディレクトリが残っている" >&2; exit 1; }
echo OK
