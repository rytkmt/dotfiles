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
| `ghq`、`git-wt`（リポジトリと worktree の管理） | ansible の `pixi` ロールが、mise の go で `go install` し、`~/.local/bin` に入れる（`mmv` と同じ） |
| サンドボックス `sbxd` | 別リポジトリ（`~/git/sbxd`。ansible の `sbxd` ロールが clone し、`~/.local/bin/sbxd` にリンクを作る）。環境ごとの設定は dotfiles-private の `sandboxd/` |
| `bundle-share`（worktree 間の gem の共有） | 別リポジトリ（`~/git/bundle-share`。ansible の `bundle_share` ロールが clone し、`~/.local/bin/bundle-share` にリンクを作る）。`bundle install` / `bundle update` を自動で置き換える `bundle` ラッパーも、同じリポジトリにあり、`~/.local/bin/bundle` にリンクする。使い方と仕組みは、そのリポジトリの README |

CLI を mise に入れない理由: サンドボックス `sbxd` の中では、ホームのツール置き場（mise の置き場を含む）は見えない。使う道具はイメージ（sbxd の `[image] extra` の拡張）に入れ、ホストのコマンドを使うときは、設定の `[expose] bins` で、ファイル単位で明示的に見せる。ファイル単位で見せられる `~/.local/bin` などに置くほうが扱いやすい。

### OS の違いの吸収

- OS 固有の設定は、**専用のファイルに分ける**。共通のファイルに分岐を混ぜない。
  - zsh: `zsh/os/{darwin,linux}.{zprofile,zshrc}`（`.zprofile` と `.zshrc` から `$OSTYPE` で読む）
  - ansible: ロールの `tasks/debian.yml` と `tasks/darwin.yml`（`tasks/main.yml` から `ansible_os_family` で呼ぶ）
- **道具があるかどうか**の違いは、OS ではなく `command -v` で判定し、`bin/` のラッパーにまとめる（`clipcopy`、`clippaste`、`open-url`、`zo-preview`）。`.gitconfig` や nvim は `.zshrc` を読まないので、シェルの設定ファイルでは吸収できない。
- 共通のコードに、GNU 専用のものを書かない。macOS は BSD の `ls` と `sed`、bash 3.2。避けるもの: `ls --color`、`tac`、`sed -i`（引数なし）、`declare -A`、`readarray`。
- ユーザー名やホームのパスを直書きしない（`$HOME` を使う）。

### リポジトリと worktree の置き場

- **clone は ghq**。私用は `~/git`（`github.com` など。プライマリのルート）、仕事用は `~/workspace` に、`<root>/<host>/<owner>/<repo>` の入れ子で作られる。私用のルートは `.gitconfig` の `[ghq] root`。仕事用のルート（URL ごとの `root`。HTTPS と SSH は URL が別なので、両方に書く）は、公開リポジトリに社内の情報を置かないよう、`~/.gitconfig.local`（マシンのローカル）から include する別のファイルに書く。`~/.gitconfig` に `[ghq] root` を書かない（先に書いたものがプライマリになる）。
- 既存の clone は、移行前のフラットな配置のまま動かさない。`^G`（`fzf-src`）は、フラットな配置、ghq の入れ子、各リポジトリの `.wt/*` を、まとめて候補にする。
- **worktree は git-wt**。`<repo>/.wt/<branch>` に作る（`.wt` は ghq の一覧に出ない）。`git wtab` / `git wtb` は、git-wt の薄いラッパー（作成したパスを標準出力の最終行に出す）。作成後の、gitignore 済みの設定ファイルのコピー（`[wt] copy`）と `direnv allow`（`[wt] hook`）は、`.gitconfig` に宣言する。共通のものは `.gitconfig`、プロジェクト固有のものは、`~/.gitconfig.local` から include する別のファイルに、`includeIf "gitdir:**/<repo>/"` で書く（`wt.copy` は、すべての層の値が足し合わされる）。自作の `init-worktree` と `.worktreeinclude` は、廃止した。
- gem は、`bundle-share` が、リポジトリ単位のキャッシュ（`~/.cache/bundle-cache/<repo>-<チェックサム>`）とハードリンクで共有する。worktree の作成時に、`[wt] hook` が `bundle-share seed` を呼ぶ。`bundle install` / `bundle update` は、`bundle-share install` / `bundle-share update ...` で行う（実行後に、新しい gem をキャッシュへ反映する）。
- worktree にコピーする設定ファイルは、main に**実体**（シンボリックリンクではない）で置く。リンクだと、Linux の git-wt は、リンク先の中身をコピーし、macOS は、リンクのまま複製する可能性があって、OS で結果が変わる。
- 機密（`production` / `staging` を含むもの）の保護は、置き方（リンクかコピーか）に頼らず、`sbxd` が worktree の中の実ファイルを隠すことで行う（`~/git/sbxd/README.md`）。`sbxd` のプロファイルは、worktree の属するリポジトリの名前で選ばれる。

### 採用しなかったもの

- `mise bootstrap`: URL からのファイル取得（フォントなど）、`sandbox_db`（PostgreSQL のロール作成）、kiro-cli の導入、リポジトリごとの git 設定が、宣言では表現できない。
- chezmoi: 配置の層だけで、パッケージや個別の処理は別に要る。リポジトリの再編が必要で、その場で編集する運用や、リポジトリのパスを参照する `sbxd` と合わない。
- Nix（home-manager）: `/nix/store` が `sbxd` の中から見えない。kiro-cli や `sandbox_db` は命令的な処理が残る。Homebrew も Mac では残る。

セットアップの手順は `how_to_setting.md`。

## Note

privateリポジトリから公開用にする際、リポジトリを作り直しています。
