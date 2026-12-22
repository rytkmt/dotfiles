# ローカル開発環境構築手順

ansibleで自動化できるものは `[ansible]`、手動対応が必要なものは `[手動]` と記載。

対象は Linux（Debian / Ubuntu 系。WSL を含む）と macOS（Apple Silicon）。設計方針は `README.md` の「設計方針」を参照。macOS のみの手順には「macOS のみ」と記載。

---

## 事前準備（ansible実行前）

### [手動] macOS のみ: Xcode のコマンドラインツールと Homebrew

```shell
xcode-select --install
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

コマンドラインツールに git が含まれる。Homebrew の PATH は、dotfiles の配置後は `zsh/os/darwin.zprofile` が通す（それまでは、インストーラーの案内に従って `brew shellenv` を有効にする）。

### [手動] dotfilesのclone前の準備

```shell
mkdir ~/git ~/workspace ~/temporary
```

### [手動] .git-credentialsを用意

gitプロジェクトとの疎通時にユーザーIDとパスワードを聞かれるものを `.git-credentials` に保存するようにしているが、パスワードなどを平文で保持することになるので権限は絞っておく

```shell
touch ~/.git-credentials && chmod 600 ~/.git-credentials
```

以下の形式でリポジトリへのアクセス情報を記載する：

```
https://${ユーザー名}:${トークン}@github.com
```

GitLabなど複数ホストがある場合は行を追加する：

```
https://${ユーザー名}:${トークン}@gitlab.example.com
```

### [手動] リポジトリのclone

```shell
cd ~/git
git clone https://github.com/rytkmt/dotfiles.git
git clone git@github.com:rytkmt/dotfiles-private.git
```

dotfilesはHTTPS（Username: rytkmt, Password: <TOKEN>）、dotfiles-privateはSSHで認証。

### [手動] 本gitプロジェクト(dotfiles)の.git/config

https://qiita.com/shiro01/items/e886aa1e4beb404f9038 を参考に

```
[remote "origin"]
	url = https://rytkmt:${token}@github.com/rytkmt/dotfiles.git
[user]
  name = rytkmt
  email = r12tkmt@gmail.com
```

### [手動] .zprofile.localの作成

```shell
touch ~/.zprofile.local
```

以下を設定する：

```shell
export REPOS=$HOME/workspace:$HOME/git
```

`REPOS` は、`^G`（リポジトリの検索と移動）と `sbxd` の worktree の選択が使う（ghq の入れ子のリポジトリと、各リポジトリの `.wt/*` も候補に出る）。

元の `.profile` がある場合は必要な内容を転記する。

> **注意:** `XDG_CONFIG_HOME` は設定しない（デフォルトの `~/.config` を使用）。dotfiles内の設定は ansible の symlink で `~/.config/` 配下に配置される。

### [手動] ~/.gitconfigの設定

ローカルのconfigなどもありえるのでincludeでgitの内容を読み込む

```
[include]
  path = ~/git/dotfiles/.gitconfig
```

ghq の私用のルート（`~/git`。プライマリ）と、git-wt の共通の設定（`.wt` に worktree を作る、共通の設定ファイルのコピー、`direnv allow`）は、dotfiles の `.gitconfig` に書いてある。`~/.gitconfig` には、`[ghq] root` を書かない（書くと、プライマリのルートが変わる）。

### [手動] ~/.gitconfig.local の作成（仕事用の設定）

仕事用の ghq のルートと、プロジェクトごとの git-wt の設定（`wt.copy`）は、公開リポジトリに社内の情報を置かないよう、dev_settings に置いてある。dotfiles の `.gitconfig` が `~/.gitconfig.local` を include するので、そこから、さらに dev_settings のファイルを include する（include は入れ子にできる。ファイルがなければ、git は黙って無視する）。

```
[include]
  path = ~/git/dev_settings/git/work.gitconfig
```

仕事などで同じアカウントで色々なgitプロジェクトを扱う場合：

```
[user]
  email = ${仕事メールアドレス}
  name = ${仕事メールアドレスの名前部分}
```

---

## ansibleのインストール

`community.general`（Homebrew のモジュール）を含む、フルパッケージの ansible を入れる（`ansible-core` だけでは足りない）。

Debian / Ubuntu（WSL を含む）:

```shell
sudo apt update && sudo apt install -y ansible
```

macOS のみ:

```shell
brew install ansible
```

## ansible実行

```shell
cd ~/git/dotfiles/ansible
ansible-playbook -i inventory/localhost site.yml --ask-become-pass
```

`--ask-become-pass` で聞かれるのは sudo のパスワード（apt のパッケージ、ログインシェルの変更などに使う）。OS ごとの処理は、ロールの `tasks/debian.yml` と `tasks/darwin.yml`（`ansible_os_family` で切り替え）に分かれている。

ansibleが自動化する内容（`site.yml` のロールごと）：

- **[ansible] common** - OS のパッケージ。Debian は apt、macOS は Homebrew（cask のフォントを含む）。Debian は fzf を公式のバイナリで最低バージョン以上にする
- **[ansible] betterleaks / marksman** - OS とアーキテクチャに合うリリースのバイナリを `~/.local/bin` に取得（betterleaks は sha256 で検証）
- **[ansible] dotfiles / dotfiles_private / notes** - シンボリックリンクと、リポジトリの clone（private は SSH 鍵が要る。clone に失敗しても他のロールは止まらない）
- **[ansible] sbxd** - サンドボックス sbxd のリポジトリ（`~/git/sbxd`）の clone と、`~/.local/bin/sbxd` のリンク（private のため SSH 鍵が要る。clone に失敗しても他のロールは止まらない）
- **[ansible] sandbox_db** - sbxd のテスト用の PostgreSQL ロール（**Linux のみ**）
- **[ansible] mise** - mise 本体と `mise/config.toml`（グローバルの言語のバージョン: go / deno / node / python と、npm のグローバルパッケージ）
- **[ansible] pixi** - pixi 本体と `pixi-global.toml`（lua / luarocks / markitdown）、neovim 用の Python の仮想環境、`mmv`、`ghq`、`git-wt`、luarocks のパッケージ
- **[ansible] herdr** - herdr 本体。WSL のときだけ、`wsl-notify` のプラグインをリンク
- **[ansible] ai_tools** - gh / jq / graphviz / yq / glab、Claude Code、Kiro CLI、codebase-memory-mcp、beads（bd）、slotlock（v0.5.0）、pipgre、Kiro のスキル（vendored）
- **[ansible] neovim** - Debian は master をソースからビルドして `/usr/local` に、macOS は Homebrew の stable
- **[ansible] rust** - rustup と、`cargo install`（sheldon / csview / zoxide / vivid / eza / silicon）
- **[ansible] zsh** - ログインシェルを zsh に変更（Debian は `/usr/bin/zsh`、macOS は `/bin/zsh`）、git の補完ファイルの取得
- **[ansible] ruby** - rbenv + ruby-build
- **[ansible] pandoc** - HackGen フォント（Debian のみ。macOS は common の cask で入れる）

---

## ansible実行後

### [手動] クリップボードの設定

クリップボードとブラウザを開く操作は、`bin/clipcopy`、`bin/clippaste`、`bin/open-url` が、使えるコマンドを自動で選ぶ（`lemonade` → macOS の `pbcopy` / `open` → `wl-copy` / `xclip` / `xdg-open` の順）。macOS と、通常の Linux では、追加の設定は要らない。

#### wslの場合

1. windows側でlemonadeを入れ、サーバー起動する
2. wsl側で1のexeファイルを、PATHが通っているディレクトリ（`$HOME/.local/bin/` など）に `lemonade` という名前でシンボリックリンクを貼る

#### 仮想環境の場合

- windowsと仮想環境間でlemonadeのサーバー・クライアントで疎通して同期

### [手動] ruby本体のインストール

rbenvのインストール後、rubyバージョンを指定してインストール：

```shell
rbenv install <version>
rbenv global <version>
gem install neovim
```

macOS のみ: ruby-build のビルドに、Homebrew のパッケージ（`openssl@3`、`libyaml` など）が要る。詳細は ruby-build の wiki（Suggested build environment）を参照。

ターミナルへの適用: https://qiita.com/park-jh/items/4358d2d33a78ec0a2b5c

### [手動] macOS のみ: ターミナルのフォント

ターミナルのフォントに、`HackGen Console NF`（common の cask の `font-hackgen-nerd`）などを指定する。

### [手動] macOS のみ: Colima（sbxd を使うとき）

`colima` と `docker` の CLI は、ansible（common）が Homebrew で入れる。Colima の VM は、自動では起動しないので、手動で起動する。

```shell
colima start
docker info    # 接続できることを確かめる
```

VM のリソース（CPU、メモリ、ディスク）の既定値では、sbxd のイメージのビルドや rspec の実行に足りない可能性がある。足りなければ、`colima start --cpu 4 --memory 8 --disk 60` のように指定する（`--vm-type vz --mount-type virtiofs` が、Apple Silicon では、速い）。設定は `~/.colima/default/colima.yaml` に残る。

sbxd を Mac で動かすために、確認が済んでいない項目は、`~/git/sbxd/README.md` の「Mac で確認する項目」を参照（DB の中継とクリップボードの中継など）。Linux の Docker は、ansible では入れていない（apt の docker-ce などを、手動で入れる）。

### ghq と git-wt の使い方

```shell
ghq get <URL>                                            # 私用（github.com など）は ~/git、仕事用は ~/workspace に、<host>/<owner>/<repo> の入れ子で clone
ghq list -p                                              # clone 済みのリポジトリのパス
git wtab <branch> [<base>]                               # 新規ブランチと worktree（<repo>/.wt/<branch>）を作る。<base> は origin のブランチ
git wtb <branch>                                         # 既存ブランチの worktree を作る
git wt <branch>                                          # worktree に移動する（なければ作る）
git wt -d <branch>                                       # worktree とブランチを消す（未コミットの変更があれば消さない）
git wtgc                                                 # マージ済みで origin から消えたものの掃除（-A で実行）
```

`^G` で、リポジトリと worktree を検索して移動する。worktree にコピーする設定ファイルは、main に実体で置く（`README.md` の「リポジトリと worktree の置き場」を参照）。

---

## 参考

### pandocの使い方

```shell
pandoc input.md -o output.pdf -d ~/.config/pandoc/defaults.yaml --metadata title="タイトル"
```
