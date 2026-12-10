#!/bin/bash
# 煙テスト: 中で kiro-cli が動き、ホストの認証データに触れない。steering と skills は読み取り専用で見える。
# 会話の記録などは sbxd 専用の置き場に残る。ホストでログイン済みなら、認証が取り込まれ、kiro-cli whoami が通る。
# SMOKE_KIRO_CHAT=1 なら、実際に1回チャットする（許可リストの通信先で足りるか）。
set -eu
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/wt"
export SBXD_CONFIG="$tmp/none.toml"
inside() { "$sbxd" exec -w "$tmp/wt" -- sh -c "$1"; }

echo "== kiro-cli が動く"
inside 'kiro-cli --version'

echo "== ホストの認証データに触れない（中の ~/.local/share/kiro-cli は、sbxd 専用のもの）"
marker="sbxd-smoke-$$"
touch "$HOME/.local/share/sbxd/kiro-cli/$marker"
trap 'rm -f "$HOME/.local/share/sbxd/kiro-cli/$marker"; rm -rf "$tmp"' EXIT
inside "test -e ~/.local/share/kiro-cli/$marker" || { echo "NG: sbxd 専用の置き場が見えていない" >&2; exit 1; }
# ホストの置き場にだけあるファイル（ホストの Kiro の実行用ファイル）が、中では見えないこと
for f in bun tui.js node; do
  if [ -e "$HOME/.local/share/kiro-cli/$f" ] && [ ! -e "$HOME/.local/share/sbxd/kiro-cli/$f" ]; then
    if inside "test -e ~/.local/share/kiro-cli/$f"; then echo "NG: ホストの認証データの置き場が見えている ($f)" >&2; exit 1; fi
  fi
done
# コンテナのバインドに、ホストの置き場が含まれないこと
if SBXD_CONFIG="$SBXD_CONFIG" "$sbxd" -w "$tmp/wt" --dry-run 2>/dev/null | grep -q -- "-v $HOME/.local/share/kiro-cli:"; then
  echo "NG: ホストの認証データの置き場をバインドしている" >&2; exit 1
fi

echo "== steering と skills は、読み取り専用で見える"
inside 'ls ~/.kiro/steering | head -1 >/dev/null && ls ~/.kiro/skills | head -1 >/dev/null'
if inside 'touch ~/.kiro/steering/x' 2>/dev/null; then echo "NG: steering に書けた" >&2; exit 1; fi
echo "== ホストの ~/.kiro のほかのもの（settings/cli.json、mcp.json、hooks）と、~/.kiro 全体は、バインドしない"
args="$("$sbxd" -w "$tmp/wt" --dry-run 2>/dev/null | tail -1)"
for p in .kiro/settings/cli.json .kiro/settings/mcp.json .kiro/hooks .kiro; do
  if printf '%s' "$args" | grep -qE -- "-v $HOME/$p:"; then echo "NG: ホストの ~/$p をバインドしている" >&2; exit 1; fi
done
# 中に見える settings/cli.json は、sbxd 専用のもの（ホストのものとは別のファイル）
if [ -e "$HOME/.kiro/settings/cli.json" ] && inside 'test -e ~/.kiro/settings/cli.json'; then
  [ -e "$HOME/.local/share/sbxd/kiro/settings/cli.json" ] || { echo "NG: 中の cli.json の出どころが不明" >&2; exit 1; }
fi

echo "== ~/.kiro は sbxd 専用の置き場（Kiro が書くものは、ホストの ~/.kiro に残らない）"
inside 'touch ~/.kiro/'"$marker"
[ -e "$HOME/.local/share/sbxd/kiro/$marker" ] || { echo "NG: sbxd の置き場に残っていない" >&2; exit 1; }
[ ! -e "$HOME/.kiro/$marker" ] || { echo "NG: ホストの ~/.kiro に残った" >&2; exit 1; }
rm -f "$HOME/.local/share/sbxd/kiro/$marker"
[ -z "$(find "$HOME/.local/share/sbxd" -user root 2>/dev/null)" ] || { echo "NG: root のものが、ホストに残った" >&2; exit 1; }

echo "== HOME の中の途中のディレクトリ（~/.local など）は、ホストのユーザーのもので、書ける"
inside 'test -O ~/.local && test -O ~/.local/share && mkdir -p ~/.local/state/x ~/.cache/x' || { echo "NG: 途中のディレクトリが書けない" >&2; exit 1; }

if [ -s "$HOME/.local/share/kiro-cli/data.sqlite3" ]; then
  echo "== ホストの認証が取り込まれ、ログインの作業なしで使える"
  inside 'kiro-cli whoami' | head -1
  if [ "${SMOKE_KIRO_CHAT:-}" = 1 ]; then
    out="$(inside 'timeout 180 kiro-cli chat --no-interactive --trust-tools= "Reply with exactly: SBXD_OK"' 2>&1 | tail -3)"
    echo "$out" | grep -q SBXD_OK || { echo "NG: チャットが通らない: $out" >&2; exit 1; }
    echo "チャットが通った"
  fi
fi
echo OK
