# Linux 専用の対話シェル設定。.zshrc の末尾から、$OSTYPE が linux* のときだけ読まれる（WSL を含む）

# ls: GNU の ls は --color=auto で色を付ける（macOS の BSD の ls はこのオプションを受け付けない）
alias ls='ls --color=auto'
