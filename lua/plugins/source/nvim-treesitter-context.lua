-- nvim-navic のパンくず（winbar）を出す filetype は内容が重複するため無効化
local navic_filetypes = {
  "lua", "yaml", "json",
  "html", "css", "scss", "less", "markdown",
}

require('treesitter-context').setup({
  separator = '─',
  max_lines = 3,
  on_attach = function(buf)
    return not vim.list_contains(navic_filetypes, vim.bo[buf].filetype)
  end,
})
