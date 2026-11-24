require("emj_picker").setup({
  -- J / K move 3 rows at a time inside the picker, matching the global
  -- J -> 3j / K -> 3k mappings.
  scroll_step = 3,
})

-- Open the pickers under the existing <Plug>(finder) submode prefix.
--   <Plug>(finder)e -> emoji grid picker
--   <Plug>(finder)n -> Nerd Font glyph picker
vim.api.nvim_set_keymap(
  "n",
  "<Plug>(finder)e",
  "<cmd>EmjPicker<CR>",
  { noremap = true, silent = true, nowait = true }
)
vim.api.nvim_set_keymap(
  "n",
  "<Plug>(finder)n",
  "<cmd>EmjPickerNerd<CR>",
  { noremap = true, silent = true, nowait = true }
)
