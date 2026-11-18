local targets = {
  ruby = { "method", "singleton_method" },
}

local js_targets = {
  "function_declaration",
  "generator_function_declaration",
  "function_expression",
  "arrow_function",
  "method_definition",
}

for _, ft in ipairs({ "javascript", "javascriptreact", "typescript", "typescriptreact" }) do
  targets[ft] = js_targets
end

local function set_hl()
  vim.api.nvim_set_hl(0, "TsnodeMarkerFunction", { bg = "#242a3c" })
end
set_hl()
vim.api.nvim_create_autocmd("ColorScheme", {
  group = vim.api.nvim_create_augroup("tsnode-marker-hl", {}),
  callback = set_hl,
})

vim.api.nvim_create_autocmd("FileType", {
  group = vim.api.nvim_create_augroup("tsnode-marker-functions", {}),
  pattern = vim.tbl_keys(targets),
  callback = function(ctx)
    require("tsnode-marker").set_automark(ctx.buf, {
      target = targets[ctx.match],
      hl_group = "TsnodeMarkerFunction",
      priority = 200, -- treesitter(100)・LSP semantic tokens(125)より上にしてbgを優先させる
    })
  end,
})
