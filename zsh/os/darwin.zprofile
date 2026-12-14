# macOS 専用の環境変数・PATH。.zprofile から、$OSTYPE が darwin* のときだけ読まれる

# Homebrew（Apple Silicon は /opt/homebrew、Intel は /usr/local）。未導入なら何もしない
for brew_bin in /opt/homebrew/bin/brew /usr/local/bin/brew; do
  if [ -x "$brew_bin" ]; then
    eval "$("$brew_bin" shellenv)"
    break
  fi
done
unset brew_bin

# libpq（psql）は keg-only のため、brew shellenv では PATH に入らない。opt の固定のパスを足す
if [ -n "${HOMEBREW_PREFIX:-}" ] && [ -d "$HOMEBREW_PREFIX/opt/libpq/bin" ]; then
  PATH="$HOMEBREW_PREFIX/opt/libpq/bin:$PATH"
fi

# ls の色: BSD の ls は --color を受け付けず、環境変数 CLICOLOR で色を付ける（端末のときだけ有効）
export CLICOLOR=1
