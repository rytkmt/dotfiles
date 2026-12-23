# PATH の重複を自動で除く（.zprofile を通らない非ログインの対話シェル向け。.zprofile にも同じ指定がある）
typeset -U PATH path

# sheldon: zsh プラグインの管理（未導入の環境ではスキップ）
if command -v sheldon >/dev/null 2>&1; then
  eval "$(sheldon source)"
fi

# direnv: ディレクトリごとの環境変数を自動適用（rx_1系の BEADS_DIR 共有などで使用）
if command -v direnv >/dev/null 2>&1; then
  eval "$(direnv hook zsh)"
fi

bindkey -e

fpath=(
  $DOT_FILES/zsh/prompts
  $HOME/.zsh
  $fpath
)
autoload -U promptinit
promptinit
prompt rytkmt

# タブ名を更新
function update_tab_title {
  echo -ne "\033]0;$(basename $PWD)\a"
}

zle -N update_tab_title
autoload -Uz add-zle-hook-widget
add-zle-hook-widget line-init update_tab_title

if [ -f ~/.zshrc ]; then
  # gitのブランチ名などの補完
  zstyle ':completion:*:*:git:*' script ~/.zsh/git-completion.bash
fi
autoload -U compinit
compinit -d ~/.zcompdump

# zeno: 略語展開のみ有効化（スペース/エンターで ~/.config/zeno/config.yml のスニペットを展開）
# ^R / ^G / ^X など既存の fzf バインドは変更しない
if [[ -n $ZENO_LOADED ]]; then
  bindkey ' '  zeno-auto-snippet
  bindkey '^m' zeno-auto-snippet-and-accept-line
  # 展開させずに実行したいとき
  bindkey '^x^m' accept-line
fi

# zoxide: 訪問履歴ベースのディレクトリ移動（z <keyword> / zi で fzf 選択）。compinit の後に初期化する
if command -v zoxide >/dev/null 2>&1; then
  eval "$(zoxide init zsh)"
  # zi の fzf 操作感を ^G(fzf-src) に揃える（スコア順は維持）
  # プレビューは bin/zo-preview に任せる（eza / GNU ls / BSD ls の違いはそちらで吸収する）
  export _ZO_FZF_OPTS="--reverse --no-sort --preview 'zo-preview {2..}' --preview-window=down:40%"

  # ^H: 入力が空のときだけ zi を起動、入力があれば通常の backward-delete-char
  function zoxide-interactive-or-backspace() {
    if [[ -z $BUFFER ]]; then
      BUFFER="zi"
      zle accept-line
    else
      zle backward-delete-char
    fi
  }
  zle -N zoxide-interactive-or-backspace
  bindkey '^H' zoxide-interactive-or-backspace
fi

# shift-tabで候補を逆戻り
bindkey "\e[Z" reverse-menu-complete

# <M-e> でコマンドラインを $EDITOR で開いて編集
autoload -Uz edit-command-line
zle -N edit-command-line
bindkey '^[e' edit-command-line

# <M-m> で直前のシェル単語をコピー（クォート文字列は1語扱い）
bindkey '^[m' copy-prev-shell-word

# TODO shift-tabで候補を戻りたい

if [ -f ~/.zshrc.local ]; then
  source ~/.zshrc.local
fi

HISTFILE="$HOME/.zsh_history"
SAVEHIST=100000
HISTSIZE=100000
HISTFILESIZE=100000
# ヒストリに追加されるコマンド行が古いものと同じなら古いものを削除
setopt hist_ignore_all_dups
# 余分な空白は詰めて記録
setopt hist_reduce_blanks
# historyコマンドは履歴に登録しない
setopt hist_no_store
# 履歴検索中、(連続してなくとも)重複を飛ばす
setopt hist_find_no_dups
# コマンド履歴ファイルを共有する
setopt share_history
# 履歴を追加
setopt appendhistory
zstyle ':completion:*:default' menu select
zstyle ':completion:*' matcher-list 'm:{a-zA-Z}={A-Za-z}'

# 補完候補を詰めて表示
setopt list_packed

# コマンドのスペルミスを訂正提案する
setopt correct
# 訂正プロンプトに選択肢の凡例を表示
SPROMPT="correct '%R' to '%r' ? [n]o/[y]es/[a]bort/[e]dit "

export LSCOLORS=exfxcxdxbxegedabagacad
if [[ $(command -v vivid) ]]; then
  export LS_COLORS="$(vivid generate catppuccin-macchiato)"
fi
# lsコマンドの補完候補にも色付き表示
zstyle ':completion:*:default' list-colors ${LS_COLORS}

# C-jを右カーソルに割当
bindkey -s '^J' '^[[C'

if [[ $(command -v fzf) ]]; then
  ## コマンド履歴検索
  function fzf-history-selection() {
    BUFFER=$(history -n -r 1 | awk '!a[$0]++' | fzf --reverse --query "$LBUFFER")
    CURSOR=$#BUFFER
    zle reset-prompt
  }
  zle -N fzf-history-selection
  bindkey '^R' fzf-history-selection

  ## カレントディレクトリ以下のディレクトリ検索・移動
  function fzf-find-cd() {
    local selected_dir=$(find . -type d | fzf --reverse)
    if [ -n "$selected_dir" ]; then
      BUFFER="cd ${selected_dir}"
      zle accept-line
    fi
  }
  zle -N fzf-find-cd
  bindkey '^X' fzf-find-cd

  ## gitリポジトリの候補を、REPOS のルートからの相対パスで出す
  ##   - REPOS の各ルート直下のディレクトリとシンボリックリンク（ghq を使わない従来の配置）
  ##   - ghq list -p のリポジトリ（host/owner/repo の入れ子。host などの中間ディレクトリは出さない）
  ##   - 各リポジトリの .wt/*（git-wt の worktree）
  function fzf-src-candidates () {
    local -a roots repos flat keep wts all
    local r p g w skip out
    roots=("${(s/:/)REPOS}")
    if (( $+commands[ghq] )); then
      repos=("${(@f)$(ghq list -p 2>/dev/null)}")
      repos=(${repos:#})
    fi
    for r in $roots; do
      flat+=($r/*(N/) $r/*(N@))
    done
    for p in $flat; do
      skip=0
      if (( ! ${repos[(Ie)$p]} )); then
        for g in $repos; do
          [[ $g == "$p"/* ]] && { skip=1; break; }
        done
      fi
      (( skip )) || keep+=($p)
    done
    all=($repos $keep)
    for p in $all; do
      for w in $p/.wt/*(N/); do
        wts+=($w)
      done
    done
    all+=($wts)
    for p in $all; do
      out=$p
      for r in $roots; do
        [[ $p == "$r"/* ]] && { out=${p#"$r"/}; break; }
      done
      print -r -- $out
    done | awk '!seen[$0]++'
  }

  ## gitリポジトリ検索・移動
  function fzf-src () {
    local selected=$(fzf-src-candidates | fzf --reverse)
    [ -z "$selected" ] && return
    local dir full
    for dir in "${(s/:/)REPOS}"; do
      if [ -e "${dir}/${selected}" ]; then
        full="${dir}/${selected}"
        break
      fi
    done
    [ -z "$full" ] && [ -e "$selected" ] && full=$selected
    if [ -n "$full" ]; then
      BUFFER="cd ${(q)full}"
      zle accept-line
    fi
  }
  zle -N fzf-src
  bindkey '^G' fzf-src
fi

alias less='less -R'
alias grep='grep --color=auto'
alias fgrep='fgrep --color=auto'
alias egrep='egrep --color=auto'

# ll / l1 は eza があれば eza、なければ ls。eza は、パスなし・標準入力が端末でないと、
# 標準入力からパスを読んで何も出さない（対話シェルでは端末なので問題ない。スクリプトでは `eza .` のようにパスを渡す）
if command -v eza >/dev/null 2>&1; then
  alias ll='eza -la'
  alias l1='eza -1'
else
  alias ll='ls -la'
  alias l1='ls -1'
fi
alias l1r='find . -type f | sed "s|^\./||"'
alias lt='tree -I "node_modules|.git|.cache|vendor|tmp" -a '
alias ltl='lt | less -r'

# xargsをパイプで実行するときに引数にエイリアスを使えるようにする
alias xargs='xargs '
alias vi='/usr/bin/vim'
function vim() {
  for arg in "$@"; do
    [[ "$arg" == -* ]] && continue
    local dir=$(dirname -- "$arg")
    [[ -d "$dir" ]] || mkdir -p -- "$dir"
  done
  command nvim "$@"
}
alias vimo='vim -O'
# alias vimd='echo "DiffviewOpen $@"'
function vimd() {
  eval "vim -c \"DiffviewOpen $@\""; \
}
_vimd() {
  local -a refs
  refs=(${(f)"$(git for-each-ref --format='%(refname:short)' refs/heads refs/remotes refs/tags 2>/dev/null)"})
  _describe 'git ref' refs
}
compdef _vimd vimd

# alias sudo="sudo env PATH=$PATH"
if [[ $(command -v pipgre) ]]; then
  function als() {
    if [ $# -eq 0 ]; then
      alias | sort | sed s/^alias\.// | sed -e 's/=/ /' | awk '{printf "%-10s %s",$1,c="";for(i=2;i<=NF;i++) c=c $i" "; print c}' | sed s/\'// | sed s/\'//
    else
      alias | sort | sed s/^alias\.// | sed -e 's/=/ /' | awk '{printf "%-10s %s",$1,c="";for(i=2;i<=NF;i++) c=c $i" "; print c}' | sed s/\'// | sed s/\'// | pipgre $*
    fi
  }
else
  alias als="alias | sort | sed s/^alias\.// | sed -e 's/=/ /' | awk '{printf \"%-10s %s\",\$1,c=\"\";for(i=2;i<=NF;i++) c=c \$i\" \"; print c}' | sed s/\'// | sed s/\'//"
fi
alias ezr='vim $DOT_FILES/.zshrc'
alias ezp='vim $DOT_FILES/.zprofile'
alias ezrl='vim $HOME/.zshrc.local'
alias ezpl='vim $HOME/.zprofile.local'
alias egc='vim $DOT_FILES/.gitconfig'
alias egcl='vim $HOME/.gitconfig'
alias cdv='cd $DOT_FILES'
alias cdvp='cd $DOT_FILES_PRIVATE'
alias cdh='cd $DOT_FILES/../lighthouse'
alias cdg='cd $HOME/git'
alias szr='source $HOME/.zshrc'

alias ekiroa='vim $HOME/.kiro/agents/default.json'
alias ekirosk='vim $HOME/.kiro/skills/'
alias ekirost='vim $HOME/.kiro/steering/'
# プロジェクトルートの .kiro/prompts/<タイムスタンプ>.md を vim で開く（gitルート、なければカレント）
function ekirop() {
  local root=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
  vim "$root/.kiro/prompts/$(date +%Y%m%d_%H%M%S).md"
}

alias pwdcp='pwd|clipcopy'

function flon() {
  sed -e 's/:.*$//' | grep -v '^D' | sed -E 's/^[[:space:]]?[AMURD?]{1,2}[[:space:]]+//' | sed -e 's/^.* -> //' | uniq
}
function vimtemp() {
  vim -c "Tempe $1"
}
function lvim() {
  if [ $# -eq 0 ]; then \
    line=1; \
  else \
    line=$1
  fi; \
  str='sed -n '$line'p | xargs nvim'; \
  eval "$str"; \
}
alias mdt='vimtemp markdown'
alias xvim='xargs nvim'
alias xvimo='xvim -O'
alias fxvim='flon|xvim'
alias fxvimo='flon|xvimo'
alias flvim='flon|lvim'
alias fxvimd='flon|xargs git mergetool'

if [[ $(command -v csview) ]]; then
  function csviews() {
    command iconv -f shift-jis -t UTF8//TRANSLIT $1 | csview --style grid
  }
  function csviewxs() {
    xargs -l -iREPLACE command iconv -f shift-jis -t UTF8//TRANSLIT REPLACE | csview --style grid
  }
  functions -T csviews
  alias xcsviews='xargs -I% bash -c "csviews %"'
  alias xcsview='xargs -I% bash -c "csview %"'
fi

# if [[ $(command -v exa) ]]; then
#   alias ll='exa --icons -la'
#   alias l1='exa -1'
#   alias lt='exa -Ta --icons -I "node_modules|.git|.cache|vendor|tmp"'
#   alias ltl='lt | less -r'
# fi

if [[ $(command -v bat) ]]; then
  alias cat='bat --style="grid,header"'
  alias batf='bat --style="full"'
  alias xbat='xargs bat'
  alias xbatf='xargs bat'
  alias fxbat='flon|xbat'
  alias fxbatf='flon|xbatf'
fi

# -xvfは細かい拡張子の違いを自動判別してくれるためtarはすべてこれで解凍できる
alias untar='tar -xvf'

# fullpathを表示する
alias fp='readlink -f'

function xrename_paths() {
  if [ $# -eq 2 ]; then
    xargs ruby -e "require\"fileutils\";ARGV.each{|v|new_n=v.gsub(\"$1\",\"$2\"); FileUtils.mkdir_p(File.dirname(new_n));puts \"#{v} => #{new_n}\"; FileUtils.mv(v, new_n)}"
  else
    echo "argument error. please set from_name, to_name"
  fi
}
function xrename_copy_paths() {
  if [ $# -eq 2 ]; then
    xargs ruby -e "require\"fileutils\";ARGV.each{|v|new_n=v.gsub(\"$1\",\"$2\"); FileUtils.mkdir_p(File.dirname(new_n));puts \"#{v} => #{new_n}\"; FileUtils.copy(v, new_n)}"
  else
    echo "argument error. please set from_name, to_name"
  fi
}

# e.g. ルートから見た各ファイルの相対パスを、コピーしたいディレクトリにまるっと階層ごとコピーする
#   `git ls-files --others | cp_with_relative_path ~/git/dev_settings/rx_1/`
#   `cd /home/rytkmt/workspace/rx_1 && find . -type f -name "*.yml" | cp_with_relative_path ~/git/dev_settings/links/rx_1/`
function cp_with_relative_path() {
  if [ $# -eq 1 ]; then
    local save_dir=$1
    shift
    xargs -I {} ruby -e "require\"fileutils\";require\"pathname\"; v1,v2 = ARGV.tap(&method(:p)); to_path = Pathname(v1).join(v2).to_s.tap(&method(:p)); FileUtils.mkdir_p(File.dirname(to_path).tap(&method(:p))); FileUtils.cp_r(v2, to_path)" "$save_dir" {}
    # 引数1: 遷移先ディレクトリ, 引数2: パイプでの遷移したいファイルパスの相対パスを複数行
  else
    echo "argument error. please set from_name, to_name"
  fi
}

# cp_with_relative_pathで特定のディレクトリの全ファイルを相対パス通りにシンボリックリンクを貼る
# パイプで受け取った相対パスのファイル群を、指定ディレクトリに同じ階層構造でシンボリックリンクを作成する
# e.g. find . -name "*.rb" | ln_with_relative_path ~/link_dest/
#   `cd /home/rytkmt/git/dev_settings/links/rx_1 && find . -type f | ln_with_relative_path /home/rytkmt/workspace/rx_1/`
function ln_with_relative_path() {
  if [ $# -eq 1 ]; then
    local target_dir=$1
    shift
    xargs -I {} ruby -e "require\"fileutils\";require\"pathname\"; v1,v2 = ARGV; to_path = Pathname(v1).join(v2).to_s.tap(&method(:p)); unless File.exist?(to_path)||File.symlink?(to_path); FileUtils.mkdir_p(File.dirname(to_path)); FileUtils.ln_s(Pathname(Dir.pwd).join(v2).to_s, to_path); end" "$target_dir" {}
    # 引数1: 遷移先ディレクトリ, 引数2: パイプでの遷移したいファイルパスの相対パスを複数行
  else
    echo "argument error. please set from_name, to_name"
  fi
}

function vimqf() {
  local tempfile=$(mktemp "${TMPDIR:-/tmp}/vimqf.XXXXXX")

  sed -e 's/$/:1:-/' > $tempfile | vim -q $tempfile -c "copen"
}

# rubyプロセスのメモリサイズを計測したほうが良さそう
# function watch_free_memory_to_log() {
#   if [[ $# -ne 2 ]]; then
#     echo "Usage: watch_free_memory_to_log() interval_sec log_path"
#     return 1
#   fi
#   rm $2
#   free -m | head -n 1 >> $2
#   watch -n $1 "free -m | grep Mem | awk '{printf \"%s \", \$0; system(\"date \\\"+%Y-%m-%d %H:%M:%S\\\"\")}' >> $2 && { head -n 1 $2; tail -n +2 $2 | tail -n 10; }"
# }

function md2pdf() {
  local input="$1"
  local target="$2"
  local output

  if [[ -z "$target" ]]; then
    output="$(dirname "$input")/$(basename "${input%.md}.pdf")"
  elif [[ "$target" == */ || -d "$target" ]]; then
    mkdir -p "$target"
    output="${target%/}/$(basename "${input%.md}.pdf")"
  else
    mkdir -p "$(dirname "$target")"
    output="$target"
  fi

  local stderr
  stderr=$(pandoc "$input" -o "$output" -d ~/.config/pandoc/defaults.yaml 2>&1)
  local exit_code=$?

  if [[ $exit_code -eq 0 ]]; then
    echo "$output"
  else
    echo "Error: failed to generate $output" >&2
    echo "$stderr" >&2
    return $exit_code
  fi
}

# Added by codebase-memory-mcp install
export PATH="$HOME/.local/bin:$PATH"

function mkPrompt() {
  if [ $# -eq 1 ]; then
    local filepath=".claude/prompts/$1"
    mkdir -p "$(dirname "$filepath")"
    vim $filepath
  else
    echo "argument error. please set prompt path";
  fi
}

# function herdr-open-nvim() {
#   if [ $# -eq 0 ]; then
#     echo "Usage: herdr-open-nvim <file_path>"
#     return 1
#   fi
#   local pane_id=$(herdr pane split --current --direction right 2>/dev/null | jq -r '.result.pane.pane_id')
#   if [ -z "$pane_id" ]; then
#     echo "Failed to split pane"
#     return 1
#   fi
#   herdr pane run "$pane_id" nvim "$1"
# }

export PATH="$HOME/.pixi/bin:$PATH"

# mise（グローバルのランタイム管理）。pixi/bin より前に来るよう、pixi の PATH 追加より後に置く
if [ -x "$HOME/.local/bin/mise" ]; then
  eval "$($HOME/.local/bin/mise activate zsh)"
fi

alias kiro='kiro-cli'

function gwtab() {
  local wt_path
  wt_path=$(git wtab "$@") && cd "$wt_path"
}
_gwtab() {
  # 第1引数: 新規ブランチ名（補完なし） / 第2引数: base-branch（リモートブランチを候補）
  _arguments \
    '1:new branch name:' \
    '2:base branch:->base'
  case $state in
    base)
      local -a branches
      branches=(${(f)"$(git for-each-ref --format='%(refname:short)' refs/remotes 2>/dev/null | sed 's#^origin/##')"})
      _describe 'base branch' branches
      ;;
  esac
}
compdef _gwtab gwtab

function gwtb() {
  local wt_path
  wt_path=$(git wtb "$@") && cd "$wt_path"
}
_gwtb() {
  local -a branches
  branches=(${(f)"$(git for-each-ref --format='%(refname:short)' refs/heads refs/remotes 2>/dev/null | sed 's#^origin/##' | grep -v '^HEAD$' | sort -u)"})
  _describe 'branch' branches
}
compdef _gwtb gwtb

function gwtr() {
  printf 'Remove this worktree? [y/N] '
  read ans
  case "$ans" in
    [yY]*)
      local main_root branch default_branch
      main_root=$(git worktree list --porcelain | head -1 | sed 's/^worktree //')
      branch=$(git rev-parse --abbrev-ref HEAD)
      # git-wt の -d は、未コミットの変更があれば何も消さず、未マージのブランチは残す（終了コードは 0）
      command git wt -d . || return
      cd "$main_root" || return
      # 残ったブランチは、確認のうえ -D で消す（既定のブランチは、消さない）
      default_branch=$(git symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null | sed 's#^origin/##')
      if [ -n "$branch" ] && [ "$branch" != HEAD ] && [ "$branch" != "${default_branch:-main}" ] && [ "$branch" != master ] \
          && git show-ref --verify --quiet "refs/heads/$branch"; then
        printf "Branch '%s' was kept (not fully merged). Force delete? [y/N] " "$branch"
        read bans
        case "$bans" in
          [yY]*) git branch -D "$branch" ;;
          *) echo "Kept branch '$branch'." ;;
        esac
      fi
      ;;
    *) echo 'Cancelled.' ;;
  esac
}
alias gwtgc='git wtgc'

# git-wt: git wt <branch> で worktree に cd する（補完つき）。git-wt が無い環境（sbxd のコンテナなど）では何もしない
if (( $+commands[git-wt] )); then
  eval "$(git-wt --init zsh)"
  # git wtab / git wtb は git のエイリアス（子プロセス）なので、そのままでは cd できない。
  # git-wt のフックが定義した git() を包んで、作成したパス（出力の最終行）へ cd する。出力は変えない
  functions[_git_wt_hook]=$functions[git]
  git() {
    if [[ "$1" == wtab || "$1" == wtb ]]; then
      local out rc last
      out="$(command git "$@")"
      rc=$?
      [[ -n "$out" ]] && printf '%s\n' "$out"
      last="${out##*$'\n'}"
      [[ $rc -eq 0 && -d "$last" ]] && cd "$last"
      return $rc
    fi
    _git_wt_hook "$@"
  }
fi

# ------------------------------------------------------------
# keyhelp: よく使うキーバインドのチートシート
#   項目は keyhelp_entries に "zsh表現|vim表現|bindkey名|説明" 形式で追記していく
#   表示: [キー表現: zsh / vim]  [処理: bindkey名 + 説明]
# ------------------------------------------------------------
typeset -ga keyhelp_entries=(
  "^A|<C-a>|beginning-of-line|行頭へ移動"
  "^E|<C-e>|end-of-line|行末へ移動"
  "^F|<C-f>|forward-char|1文字右へ移動"
  "^B|<C-b>|backward-char|1文字左へ移動"
  "^P|<C-p>|up-line-or-history|前の履歴（複数行なら上の行）へ"
  "^N|<C-n>|down-line-or-history|次の履歴（複数行なら下の行）へ"

  "^H|<C-h>|backward-delete-char|カーソル直前の1文字を削除"
  "^W|<C-w>|backward-kill-word|カーソル直前の単語を削除"
  "^K|<C-k>|kill-line|カーソルから行末まで削除"
  "^U|<C-u>|kill-whole-line|行全体を削除"
  "^Y|<C-y>|yank|直前にkillしたテキストを貼り付け"
  "^L|<C-l>|clear_screen|画面をクリア"

  "^[F|<M-f>|forward-word|次の単語の末尾へ移動"
  "^[B|<M-b>|backward-word|前の単語の先頭へ移動"
  "^[Q|<M-q>|push-line|入力中の行を退避し次コマンド後に復帰"
  "^[.|<M-.>|insert-last-word|直前コマンドの最後の引数を挿入"
  "^[,|<M-,>|_history-complete-newer|履歴から新しい方向に補完"

  "^_|<C-_>|undo|直前の編集を取り消し"
  "^[e|<M-e>|edit-command-line|コマンドラインを $EDITOR で開いて編集"
  "^[m|<M-m>|copy-prev-shell-word|直前のシェル単語をコピー（クォートは1語扱い）"
)

function zsh_keyhelp {
  print -P "%F{cyan}=== bindkey cheatsheet ===%f"
  local entry zsh vim name desc keys
  for entry in "${keyhelp_entries[@]}"; do
    zsh="${entry%%|*}";   entry="${entry#*|}"
    vim="${entry%%|*}";   entry="${entry#*|}"
    name="${entry%%|*}";  desc="${entry#*|}"
    keys="$(printf '%-5s  %s' "$zsh" "$vim")"
    printf "  %-18s %-24s %s\n" "$keys" "$name" "$desc"
  done
}

# [保留] zsh-autocomplete(入力中ドロップダウン)導入試行 → Ubuntu zsh 5.9 で本体の
#   autoload +X(複数フルパス)が壊れ初期化が完走せず断念(2026-10-19)。zsh更新 or
#   Znap導入で再挑戦の余地あり。要件満たすだけなら fzf-tab が代替候補。

# Bitwarden CLI をアンロックし、セッションキーを現在のシェルの BW_SESSION に設定する
function bwu {
  local session
  session="$(bw unlock --raw)" || return $?
  export BW_SESSION="$session"
}

# OS 固有の対話シェル設定
case "$OSTYPE" in
  linux*) source "${DOT_FILES:-$HOME/git/dotfiles}/zsh/os/linux.zshrc" ;;
esac
