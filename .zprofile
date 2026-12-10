# PATH の重複を自動で除く（先に出た位置を残す）。PATH と path の両方に付けないと、
# `export PATH="...:$PATH"` の代入では除かれない
typeset -U PATH path

# ようこそメッセージのクリア
# clear

function parse_git_branch {
  git branch --no-color 2> /dev/null | sed -e '/^[^*]/d' -e 's/* \(.*\)/ \1/'
}

export DOT_FILES=$HOME/git/dotfiles
export DOT_FILES_PRIVATE=$HOME/git/dotfiles-private

# OS 固有の設定（今は macOS のみ）。他の PATH 追加より前に読み、Homebrew の優先度を OS 標準より上にする
case "$OSTYPE" in
  darwin*) source "$DOT_FILES/zsh/os/darwin.zprofile" ;;
esac

if [ -f ~/.zprofile.local ]; then
  source ~/.zprofile.local
fi

if [ -d "$HOME/.local/bin" ] ; then
  PATH="$HOME/.local/bin:$PATH"
fi
if [ -d "$DOT_FILES/bin" ] ; then
  PATH="$DOT_FILES/bin:$PATH"
fi
if [ -d "$DOT_FILES_PRIVATE/bin" ] ; then
  PATH="$DOT_FILES_PRIVATE/bin:$PATH"
fi
if [ -d "$HOME/.cargo/bin" ] ; then
  PATH="$HOME/.cargo/bin:$PATH"
fi
# mise shims（非対話シェル向け。対話シェルは .zshrc の mise activate が担う）
if [ -d "$HOME/.local/share/mise/shims" ] ; then
  PATH="$HOME/.local/share/mise/shims:$PATH"
fi
# luarocks
if [ -d "$HOME/.luarocks/bin" ] ; then
  PATH="$HOME/.luarocks/bin:$PATH"
fi
# rbenv
if [ -d "$HOME/.rbenv/bin" ] ; then
  eval "$($HOME/.rbenv/bin/rbenv init - --no-rehash zsh)"
fi
# go
export GOBIN=$HOME/.local/bin
export GOTELEMETRYDIR="$HOME/.local/state/go/telemetry"

export XDG_DATA_HOME=$HOME/.local/share
export PRIVATE_DOTFILES_DIR=$HOME/git/dotfiles-private
export NOTES_DIR=$HOME/git/notes
export MYVIMRC=$DOT_FILES/vimrc.vim
export TERM=xterm-256color
export RI="-f markdown"
export RI_PAGER="nvim -RM -c 'set ft=markdown cocu=nc cole=2' -c 'nn q :q<cr>' -"
export EDITOR="nvim"

# デフォルトパスを定義してあればshellを開いたときにそこをhomeディレクトリとして遷移させる
if ! [ -z "$DEFAULT_CD_PATH" ]; then
  if [ -d $DEFAULT_CD_PATH ]; then
    cd $DEFAULT_CD_PATH
  fi
fi
# vim
export FILER_DEFAULT=$HOME/workspace
# ruby
RUBYOPT='-W:deprecated'
