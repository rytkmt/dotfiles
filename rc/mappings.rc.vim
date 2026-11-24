" ++ タブ操作 {{{
" タブを閉じる
nnoremap <Plug>(tab)q :<C-u>tabc<CR>
" 開いているタブ以外を閉じる
nnoremap <Plug>(tab)o :<C-u>tabo<CR>
" 新規タブ
nnoremap <Plug>(tab)n :<C-u>tabnew<CR>
" タブの詳細一覧
nnoremap <Plug>(tab)s :<C-u>tabs<CR>
" タブ移動（左）
nnoremap <Plug>(tab)h gT<CR>
" タブ移動（左端）
nnoremap <Plug>(tab)H :<C-u>tabr<CR>
" タブ移動（右）
nnoremap <Plug>(tab)l gt<CR>
" タブ移動（右端）
nnoremap <Plug>(tab)L :<C-u>tabl<CR>
" タブ移動（番号）
nnoremap <Plug>(tab)1 :<C-u>tabn 1<CR>
nnoremap <Plug>(tab)2 :<C-u>tabn 2<CR>
nnoremap <Plug>(tab)3 :<C-u>tabn 3<CR>
nnoremap <Plug>(tab)4 :<C-u>tabn 4<CR>
nnoremap <Plug>(tab)5 :<C-u>tabn 5<CR>
nnoremap <Plug>(tab)6 :<C-u>tabn 6<CR>
nnoremap <Plug>(tab)7 :<C-u>tabn 7<CR>
nnoremap <Plug>(tab)8 :<C-u>tabn 8<CR>
nnoremap <Plug>(tab)9 :<C-u>tabn 9<CR>
nnoremap <Plug>(tab)m <C-w>T
" ++ }}}
" ++ ウィンドウ操作 {{{

" ウィンドウ分割
nnoremap <Plug>(window)s <C-w>s
nnoremap <Plug>(window)v <C-w>v

" 新規タブに移動
nnoremap <Plug>(window)t <C-w>T

" ウィンドウ遷移
nnoremap <Plug>(window)h <C-w>h
nnoremap <Plug>(window)j <C-w>j
nnoremap <Plug>(window)k <C-w>k
nnoremap <Plug>(window)l <C-w>l
nnoremap <Plug>(window)r <C-w>r
nnoremap <Plug>(window)<S-r> <C-w><S-r>
" ウィンドウ移動
nnoremap <Plug>(window)H <C-w>H
nnoremap <Plug>(window)J <C-w>J
nnoremap <Plug>(window)K <C-w>K
nnoremap <Plug>(window)L <C-w>L
" 高さ変更
nnoremap <Plug>(window)d 10<C-w>-
nnoremap <Plug>(window)u 10<C-w>+
" 高さ最大
nnoremap <Plug>(window)U <C-w>_
" 幅変更
nnoremap <Plug>(window). 12<C-w>>
nnoremap <Plug>(window), 12<C-w><
" 幅最大化
nnoremap <Plug>(window)m <C-w><Bar>
" 幅揃える
nnoremap <Plug>(window)= <C-w>=

" プレビューウインドウを閉じる
nnoremap <Plug>(window)z <C-w>z

"ヤンク文字で検索
cmap <S-Space> <C-r>"
cmap <C-Space> <C-r>*
"挿入モード終了
imap <C-Space> <ESC>
vmap <nowait> <C-Space> <ESC>
nmap <C-Space><C-Space> :<C-u>noh<CR>
" ++ }}}
" ++ ターミナル操作 {{{
nnoremap <expr><A-s> ":sp<CR>:terminal<CR>isource ~/.bash_profile<CR>cd " . GitProjectRootWithCache() . "<CR>clear<CR>"
nnoremap <expr><A-v> ":vs<CR>:terminal<CR>isource ~/.bash_profile<CR>cd " . GitProjectRootWithCache() . "<CR>clear<CR>"
nnoremap <expr><A-t> ":tabnew<CR>:terminal<CR>isource ~/.bash_profile<CR>cd " . GitProjectRootWithCache() . "<CR>clear<CR>"
nnoremap <expr><A-e> ":terminal<CR>isource ~/.bash_profile<CR>cd " . GitProjectRootWithCache() . "<CR>clear<CR>"
tnoremap <A-j> <C-\><C-n>
" ++ }}}
" ++ 記述周り {{{

" 削除
imap <C-h> <BS>
inoremap <C-d> <C-o>"_dd

inoremap <silent><expr> <Tab>
 \ pumvisible() ? "\<C-n>" : "\<Tab>"
inoremap <silent><expr> <S-Tab>
 \ pumvisible() ? "\<C-p>" : "\<S-Tab>"
inoremap <silent><expr> <C-j>
 \ pumvisible() ? "\<C-n>" : "\<C-j>"
inoremap <silent><expr> <C-k>
 \ pumvisible() ? "\<C-p>" : "\<C-k>"
" ++ }}}
" ++ その他 {{{
nnoremap ZZ <Nop>
nnoremap <C-z> <Nop>

vnoremap d "_d
nnoremap d "_d
vnoremap D "_D
nnoremap D "_D
vnoremap x "_x
nnoremap x "_x
vnoremap s "_s
nnoremap s "_s
nnoremap <C-s> viw"_s
nnoremap t d
vnoremap t x
nnoremap tt dd
nnoremap tL d$
nnoremap T D
nnoremap <C-c> viws

nnoremap <ESC><ESC> :<C-u>noh<CR>
cmap <C-j> <Tab>
cmap <C-k> <S-Tab>
cmap <C-c> <C-u><C-r>=expand("%:p:h")<CR>

nnoremap g? ga
inoremap <C-g> <C-v>
inoremap <C-v> <C-r>"
inoremap <C-q> <C-v>

" 逆に普通の行単位で移動したい時のために逆の map も設定しておく
nnoremap gj j
nnoremap gk k

xnoremap <C-p> "0p

" 行を移動
nnoremap <C-Up> "zdd<Up>"zP
nnoremap <C-Down> "zdd"zp
" 複数行を移動
vnoremap <C-Up> "zx<Up>"zP`[V`]
vnoremap <C-Down> "zx"zp`[V`]

" カーソル移動
noremap <S-h>   ^
noremap <S-j>  4gj
" noremap <C-j>   }
noremap <S-k>  4gk
" noremap <C-k>   {
noremap <S-l>   $

" 画面移動
noremap zl zL
noremap zh zH
noremap zj 4<C-e>
noremap zk 4<C-y>

nnoremap W viw

" 省略のため
nnoremap ` @@

" 現在行を前の行の末尾に繋げる
nnoremap <C-l> ^d0dhj

nnoremap <nowait> <tab> >>
nnoremap <nowait> <s-tab> <<

" カーソル位置の単語を置換
nnoremap <expr> <Plug>(map)s ':%s/\<' . expand('<cword>') . '\>/'
vnoremap <expr> <Plug>(map)s ':<C-u>%s/\<' . expand('<cword>') . '\>/'
nnoremap <nowait> <expr> gc '`[' . getregtype()[0] . '`]'

" ruby if endの%移動
" source $VIMRUNTIME/macros/matchit.vim
" augroup matchit
"   au!
"   au FileType ruby let b:match_words = '\<\(module\|class\|def\|begin\|do\|if\|unless\|case\)\>:\<\(elsif\|when\|rescue\)\>:\<\(else\|ensure\)\>:\<end\>'
" augroup END
nmap m %
vmap m %

" マーク
nnoremap M m
nnoremap MM :<C-u>marks<CR>

" 折りたたみ
nmap zm Vmzf

" 前回変更点をVモードで選択
nnoremap <expr> <C-h> ':h ' . expand('<cword>')

vnoremap <C-r> :s/\v\r$//g<CR>

"メタ文字扱いのオプションをvery magicを初期値に
" nnoremap / /\v
" nnoremap ? ?\v
" キーマップ用
let mapleader = "\<Space>"
nmap <Tab> <Plug>(map)
vmap <Tab> <Plug>(map)
nmap <Plug>(map) <Nop>

"=================================
"
"  q  w  e  r  t  y  u  i  o  p
"
"   a  s  d  f  g  h  j  k  l ;
"
"    z  x  c  v  b  n  m  ,  .
"
"=================================
map <Space> <Nop>
"単語ハイライト
nnoremap <silent> <Space><Space> "zyiw:let @/ = '\<' . @z . '\>'<CR>:set hlsearch<CR>

" コピペ
vnoremap <Leader>c "*y
vnoremap <Leader>t "*d
nnoremap <Leader>v "*p
vnoremap <Leader>v "*p
nnoremap <Leader>V "*P
vnoremap <Leader>V "*P

nmap <Leader>d <Plug>(diff)
nmap <Plug>(diff) <Nop>
nmap <Leader>z <Plug>(other)
nmap <Leader>t <Plug>(tab)
nmap <Leader>T <Plug>(table)
nmap <Leader>w <Plug>(window)
nmap <Leader>l <Plug>(lsp)
nmap <Leader>q <Plug>(quick)
nmap <Plug>(quick) <Nop>
nmap <Leader>e <Plug>(edit)
nmap <Plug>(unite) <Nop>

nmap <Leader>u <Plug>(unite)

nmap <Plug>(filer) <Nop>
nmap <Leader>f <Plug>(filer)

nmap <Plug>(search) <Nop>
nmap <Leader>s <Plug>(search)

nmap <Leader>p <Plug>(finder)
nmap <Plug>(finder) <Nop>

nnoremap <Plug>(ft) <Nop>
nmap <Leader>; <Plug>(ft)

" nnoremap <Plug>(ai) <Nop>
" nmap <Leader>i <Plug>(ai)

"=================================
" _
" 1  2  3  4  5  6  7  8  9  0
"  _  _  _     _     _  _     _
"  Q  W  E  R  T  y  U  I  o  P
"   _  _  _  _  _             _
"   A  S  D  F  G  h  j  k  l ;
"    _     _  _
"    Z  x  C  V  b  n  m  ,  .
"
"=================================

" nnoremap <Plug>(other)h :so $VIMRUNTIME/syntax/hitest.vim
nnoremap <Plug>(other)v :<C-u>tabedit $DOT_FILES/vimrc.vim<CR>
nnoremap <Plug>(other)d :<C-u>tabedit $DOT_FILES/dein.toml<CR>
nnoremap <Plug>(other)o :<C-u>tabedit $DOT_FILES/rc/options.rc.vim<CR>
nnoremap <Plug>(other)m :<C-u>tabedit $DOT_FILES/rc/mappings.rc.vim<CR>
nnoremap <Plug>(other)c :<C-u>tabedit $DOT_FILES/rc/command.rc.vim<CR>
nnoremap <Plug>(other)s :<C-u>tabedit $DOT_FILES/plugins/source/switch.vim.rc.vim<CR>
nnoremap <Plug>(edit)s :e ++enc=shift_jis ++ff=dos<CR>
nnoremap <Plug>(edit)u :e ++enc=utf-8 ++ff=unix<CR>
nnoremap <Plug>(edit)e :e ++enc=euc-jp<CR>
nnoremap <expr> <Plug>(edit)cc ':e ' . expand('%:p:h') . '/'
nnoremap <expr> <Plug>(edit)cv ':vs ' . expand('%:p:h') . '/'
nnoremap <expr> <Plug>(edit)cs ':sp ' . expand('%:p:h') . '/'
nnoremap <Plug>(edit)f :<C-u>set ft=

" ++ }}}

" :ssを:%s/にするマッピング
cnoremap <expr> s getcmdtype() == ':' && getcmdline() == 's' ? '<BS>%s/' : 's'
"+ 自作スクリプト

lua require("rc.scripts")

"+ 自作コマンド {{{

source $DOT_FILES/rc/command.rc.vim

nnoremap <expr> Cc ':ToCamelCase ' . expand('<cword>') .'<CR>'
nnoremap <expr> Cp ':ToPascalCase ' . expand('<cword>') .'<CR>'
nnoremap <expr> Cs ':ToSnakeCase ' . expand('<cword>') .'<CR>'

nnoremap Yf :<C-u>YankFileName<CR>
nnoremap Yp :<C-u>YankFilePath<CR>
nnoremap YP :<C-u>YankFilePathUnderRoot<CR>
nnoremap Yd :<C-u>YankFileDir<CR>
nnoremap Yh :<C-u>YankFileDir<CR>
nnoremap Ygf :<C-u>YankGitlabFileUrl<CR>
nnoremap Ygl :<C-u>YankGitlabFileUrlWithLine<CR>
nnoremap Ygb :<C-u>YankGitBranch<CR>

try
  nnoremap <Plug>(other)r :<C-u>SourceCurrentFile<CR>
catch
endtry
"}}}
