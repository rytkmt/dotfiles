# dotfiles

個人の開発環境設定。Ansibleでプロビジョニングを自動化。

## 技術スタック

- **Neovim** — Luaベースの設定、LSP、telescope、自作プラグイン等
- **Zsh** — sheldon + pure prompt
- **Ansible** — 環境構築の完全自動化（Ruby, Go, Rust, Node, Deno, Python, Lua ...）

## 設計方針

対象は Linux（WSL を含む）と macOS（Apple Silicon）。変更するときは、次の方針に従う（過去に検討した結果で、同じ検討と同じミスを繰り返さないための記録）。

### ツールの置き場

| 種類 | 置き場 |
|---|---|
| OS のパッケージ、CLI（`gh`、`yq`、`eza`、`glab` など）、シンボリックリンク、clone | **ansible**（`ansible/roles/`）。CLI は `~/.local/bin`、`~/.cargo/bin` などに入る |
| グローバルの言語のバージョン（go / deno / node / python） | **mise**（`mise/config.toml`）。CLI は mise に入れない（`npm:` のパッケージは node に紐づくため、現状は mise に置いている） |
| lua / luarocks / markitdown | pixi（`pixi/pixi-global.toml`）。プロジェクト側の Ruby は rbenv |
| サンドボックス `sbxd` | 別リポジトリ（`~/git/sbxd`。ansible の `sbxd` ロールが clone し、`~/.local/bin/sbxd` にリンクを作る）。環境ごとの設定は dotfiles-private の `sandboxd/` |

CLI を mise に入れない理由: サンドボックス `sbxd` の中では、ホームのツール置き場（mise の置き場を含む）は見えない。使う道具はイメージ（sbxd の `[image] extra` の拡張）に入れ、ホストのコマンドを使うときは、設定の `[expose] bins` で、ファイル単位で明示的に見せる。ファイル単位で見せられる `~/.local/bin` などに置くほうが扱いやすい。

### OS の違いの吸収

- OS 固有の設定は、**専用のファイルに分ける**。共通のファイルに分岐を混ぜない。
  - zsh: `zsh/os/{darwin,linux}.{zprofile,zshrc}`（`.zprofile` と `.zshrc` から `$OSTYPE` で読む）
  - ansible: ロールの `tasks/debian.yml` と `tasks/darwin.yml`（`tasks/main.yml` から `ansible_os_family` で呼ぶ）
- **道具があるかどうか**の違いは、OS ではなく `command -v` で判定し、`bin/` のラッパーにまとめる（`clipcopy`、`clippaste`、`open-url`、`zo-preview`）。`.gitconfig` や nvim は `.zshrc` を読まないので、シェルの設定ファイルでは吸収できない。
- 共通のコードに、GNU 専用のものを書かない。macOS は BSD の `ls` と `sed`、bash 3.2。避けるもの: `ls --color`、`tac`、`sed -i`（引数なし）、`declare -A`、`readarray`。
- ユーザー名やホームのパスを直書きしない（`$HOME` を使う）。

### 採用しなかったもの

- `mise bootstrap`: URL からのファイル取得（フォントなど）、`sandbox_db`（PostgreSQL のロール作成）、kiro-cli の導入、リポジトリごとの git 設定が、宣言では表現できない。
- chezmoi: 配置の層だけで、パッケージや個別の処理は別に要る。リポジトリの再編が必要で、その場で編集する運用や、リポジトリのパスを参照する `sbxd` と合わない。
- Nix（home-manager）: `/nix/store` が `sbxd` の中から見えない。kiro-cli や `sandbox_db` は命令的な処理が残る。Homebrew も Mac では残る。

セットアップの手順は `how_to_setting.md`。

## Note

privateリポジトリから公開用にする際、リポジトリを作り直しています。
