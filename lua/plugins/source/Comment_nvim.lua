require("Comment").setup({
  mappings = false,
})

local api = require("Comment.api")
local esc = vim.api.nvim_replace_termcodes("<ESC>", true, false, true)

vim.keymap.set("n", ";;", function()
  api.toggle.linewise.count(vim.v.count1)
end, { desc = "Comment toggle (linewise)" })

vim.keymap.set("x", ";;", function()
  vim.api.nvim_feedkeys(esc, "nx", false)
  api.toggle.linewise(vim.fn.visualmode())
end, { desc = "Comment toggle (linewise)" })
