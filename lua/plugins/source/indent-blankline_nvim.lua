-- 背景ストライプ（奇数レベル→偶数レベルの順）
local highlight = { "IblStripeOdd", "IblStripeEven" }

local hooks = require("ibl.hooks")
hooks.register(hooks.type.HIGHLIGHT_SETUP, function()
  vim.api.nvim_set_hl(0, "IblStripeOdd", { bg = "#232328" })
  vim.api.nvim_set_hl(0, "IblStripeEven", { bg = "#292938" })
end)

require("ibl").setup({
  indent = {
    highlight = highlight,
    char = "",
    -- tsnode-marker が空行に重ねる Normal の空白（priority 201）より上に描く
    priority = 300,
  },
  whitespace = {
    highlight = highlight,
    remove_blankline_trail = false,
  },
  scope = { enabled = false },
  exclude = {
    filetypes = { "help", "dashboard", "dashpreview", "NvimTree", "vista", "sagahover" },
  },
})
