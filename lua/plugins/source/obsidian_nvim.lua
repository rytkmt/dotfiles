-- $NOTES_DIR (notes リポジトリ) 配下の .md のみで有効化する（plugins.lua 側の cond / event と対）
require('obsidian').setup({
  legacy_commands = false,
  workspaces = {
    { name = "notes", path = vim.env.NOTES_DIR },
  },
  -- Obsidian アプリ・GitLab/GitHub でも読めるよう、相対パスの Markdown リンクにする
  link = { style = "markdown", format = "relative" },
  -- 既存ノートに frontmatter を勝手に付与・更新しない
  frontmatter = { enabled = false },
  -- 日次メモは仕事用 / 私用の2系統のため :NewWorkDiary / :NewPrivateDiary を使う
  daily_notes = { enabled = false },
  attachments = { folder = "attachments" },
  templates = { folder = "templates" },
  -- 描画は render-markdown.nvim に任せる
  ui = { enabled = false },
  footer = { enabled = false },
  statusline = { enabled = false },
  picker = { name = "telescope.nvim" },
})
