# macOS 専用の環境変数・PATH。.zprofile から、$OSTYPE が darwin* のときだけ読まれる

# Homebrew（Apple Silicon は /opt/homebrew、Intel は /usr/local）。未導入なら何もしない
for brew_bin in /opt/homebrew/bin/brew /usr/local/bin/brew; do
  if [ -x "$brew_bin" ]; then
    eval "$("$brew_bin" shellenv)"
    break
  fi
done
unset brew_bin
