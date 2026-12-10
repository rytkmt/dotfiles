-- $NOTES_DIR/<subdir>/YYYYMMDD.md を開く。引数は日付のオフセット（日）
local function define_diary_command(name, subdir, desc)
  vim.api.nvim_create_user_command(name, function(opts)
    local additional_day = tonumber(opts.args) or 0
    local date = os.date("%Y%m%d", os.time() + (additional_day * 24 * 60 * 60))
    local notes_dir = os.getenv("NOTES_DIR")
    if notes_dir then
      vim.cmd('edit ' .. vim.fn.fnameescape(notes_dir .. "/" .. subdir .. "/" .. date .. '.md'))
    else
      print("undefined $NOTES_DIR.")
    end
  end, { nargs = "?", desc = desc })
end
define_diary_command('NewWorkDiary', 'work/diary', 'Open work diary (YYYYMMDD.md)')
define_diary_command('NewPrivateDiary', 'private/diary', 'Open private diary (YYYYMMDD.md)')


-- vsnipがjsonで定義が必要だが、複数行が入力しづらい。文字列をjsonように整形してくれる自作コマンド
vim.api.nvim_create_user_command('VsnipFormat', function()
  -- 選択範囲の開始行と終了行を取得
  local start_line = vim.fn.line("'<")
  local end_line = vim.fn.line("'>")
  local lines = vim.api.nvim_buf_get_lines(0, start_line - 1, end_line, false)

  local formatted = {}
  for i, line in ipairs(lines) do
    -- バックスラッシュとダブルクォーテーションをエスケープ
    local escaped = line:gsub('\\', '\\\\'):gsub('"', '\\"')
    -- 最後の行以外にはカンマをつける
    if i == #lines then
      table.insert(formatted, string.format('"%s"', escaped))
    else
      table.insert(formatted, string.format('"%s",', escaped))
    end
  end

  -- 選択していた部分を置換
  vim.api.nvim_buf_set_lines(0, start_line - 1, end_line, false, formatted)
end, { range = true })
