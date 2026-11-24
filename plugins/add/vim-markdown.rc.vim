let g:vim_markdown_folding_disabled = 1
let g:vim_markdown_conceal = 0

"キーマップ
autocmd MyAutoCmd FileType markdown vmap <buffer> <Plug>(ft)x :HeaderDecrease<CR>
autocmd MyAutoCmd FileType markdown nmap <buffer> <Plug>(ft)x <S-v>:HeaderDecrease<CR>

autocmd MyAutoCmd FileType markdown vmap <buffer> <Plug>(ft)a :HeaderIncrease<CR>
autocmd MyAutoCmd FileType markdown nmap <buffer> <Plug>(ft)a <S-v>:HeaderIncrease<CR>

autocmd MyAutoCmd FileType markdown nmap <buffer> <Plug>(ft)t :TableFormat<CR>
