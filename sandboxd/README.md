# sbxd — AI エージェントを自走させるための Docker のサンドボックス

`sbxd` は、Docker のコンテナを作り、その中で tmux を開くコマンドです。
tmux の1つ目のウィンドウで Kiro（`kiro-cli chat --agent sandbox-d`）が、2つ目のウィンドウで作業用のシェルが開きます。
AI に、編集・テスト・コミット・push・MR の作成までを任せ、それ以外の外へ影響する操作は、Kiro の承認で止まります。

bwrap 版の `sbx` と同じことを、Docker で行います。bwrap は Linux 専用なので、Mac でも使えるように作りました。
`sbx` は 2026-12 に廃止し、dotfiles から消しました（必要なコードは、廃止の前に sbxd に複製しています）。

```
sbxd [オプション] [-- AGENT_ARGS...]                   # 手動: fzf で worktree を選ぶ
sbxd -w WORKTREE... [オプション] [-- AGENT_ARGS...]     # AI やスクリプト: worktree を引数で渡す
sbxd exec -w WORKTREE... [オプション] -- COMMAND...     # コマンドを1つ実行して終わる（tmux なし。テストやスクリプト用）

sbxd                                                       # fzf で選ぶ（カレントディレクトリは選択済み。Tab で複数選択）
sbxd -- "issue 123 を実装して"                              # 選んだうえで、Kiro に最初の指示を渡す
sbxd -w ~/workspace/app__feature                           # 引数で渡す
sbxd -w ~/workspace/core__feature -w ~/workspace/app__feature   # 複数の worktree を、書き込み可で
sbxd -v --dry-run -w ~/workspace/app__feature              # 何が見えるかを、実行せずに確認する
sbxd exec -w ~/workspace/app__feature -- pspe spec/models  # テストだけを実行する
```

ほかのサブコマンド:

| コマンド | 動作 |
| --- | --- |
| `sbxd show` | コンテナの中で、書き込み可の worktree を表示する（中身は環境変数 `SBXD_WORKSPACES`） |
| `sbxd clean [--dry-run]` | 強制終了（SIGKILL など）で残った、コンテナ、ネットワーク、秘密の一時ディレクトリを消す。起動時にも自動で行う |
| `sbxd build [--force]` | イメージをビルドする（入力が同じなら、何もしない）。起動時にも、必要なら自動で行う |
| `sbxd prepare VERSION` | Ruby の版を、キャッシュに入れる（外へ自由に通信する、準備の手順） |

オプション: `--mode {enforce,log}`（プロキシ。既定は enforce）、`--profile NAME`、`-v`/`--verbose`、`--dry-run`。`sbxd -h` に一覧があります。

fzf の候補は、環境変数 `REPOS`（`:` 区切りのディレクトリ）の直下のディレクトリです。端末がないとき（AI やスクリプトから）は、`-w` で渡してください。

## 目次

- [コンテナの性質](#コンテナの性質)
- [sbx（廃止）との違い](#sbx廃止との違い)
- [準備](#準備)
- [設定ファイル](#設定ファイル)
- [許可リストの運用](#許可リストの運用)
- [tmux の操作](#tmux-の操作)
- [herdr との組み合わせ](#herdr-との組み合わせ)
- [DB（テスト用）](#dbテスト用)
- [beads（bd）](#beadsbd)
- [Kiro とエージェントの分離](#kiro-とエージェントの分離)
- [限界と、受け入れている割り切り](#限界と受け入れている割り切り)
- [困ったとき](#困ったとき)
- [Mac で確認する項目](#mac-で確認する項目)
- [テスト](#テスト)

## コンテナの性質

| 対象 | 扱い |
| --- | --- |
| 守りの設定 | `--cap-drop ALL`、`no-new-privileges`、読み取り専用のルート、`--pids-limit 512`、ホストの UID/GID。Docker のソケットは見せない（設定でバインドを指定すると、起動を拒否する） |
| 渡した WORKTREE | 書き込み可。ホストと同じ絶対パスで見える。最初のものが作業ディレクトリ |
| worktree の `.git` の本体 | 書き込み可（コミットのため）。`hooks/`、`config`、`.git` のポインタは読み取り専用 |
| worktree の中のリンク | worktree の外を指す、ファイルへのリンクの先だけを、読み取り専用で見せる。`production` か `staging` を含むもの、ディレクトリへのリンク、秘密の置き場（`~/.ssh` など）に当たるものは、見せない |
| ホーム | ホストと同じパスの、空の tmpfs。設定ファイルで指定したものだけを見せる（steering などの `~/...` が、そのまま同じ場所を指す） |
| ネットワーク | セッションごとの内部ネットワーク（`--internal`）だけ。外への通信は、許可リスト付きのプロキシのコンテナだけを通る |
| 環境変数 | 許可したものだけ。秘密は、ホストの tmpfs の一時ファイルを読み取り専用で見せ、中の起動ラッパーが環境変数にする（`docker inspect` と `ps` に出ない） |
| git の作者 | ホストの `user.name` と `user.email` を、生成した gitconfig で渡す。GitLab の HTTPS は、credential helper がトークン（環境変数）を返す |
| Ruby と gem | イメージには Ruby を入れない。`~/.cache/sbxd/rbenv/versions`（入れた版すべて）を、いつも読み取り専用で見せ、版の選択は、コンテナの中の `rbenv` が worktree ごとに行う（`.ruby-version`。なければ、ホストの `~/.rbenv/version` か、設定の `[ruby] default`）。gem は、1つの置き場（`~/.cache/sbxd/bundle`）を共有し、bundler が Ruby の ABI（`3.4.0` など）ごとに分ける |
| beads（bd） | 設定の `[beads] enabled = true` のとき、各 worktree の beads の DB（`.beads`）を、ホストと同じパスで、書き込み可で見せる。コンテナの中の `bd` は、シム（`shims/bd`）が、`-C` を `cd` にして、direnv で `.envrc` の `BEADS_DIR` を読み込んでから、本物の `bd` を実行する。詳しくは「[beads（bd）](#beadsbd)」 |
| 終わり方 | tmux を抜けると、コンテナ、ネットワーク、秘密の一時ディレクトリを後始末する。ペインを閉じたとき（SIGHUP、SIGTERM）も同じ。SIGKILL などで残ったものは、次の起動時か `sbxd clean` で消す |
| ホストのコマンドの置き換え | `sandboxd/shims/` が、PATH の先頭（`/opt/sbxd/shims`）にある。`clipcopy`、`clippaste`、`lemonade`（どれも copy と paste だけ。ホストの sbxd の中継に頼む）、`sbxd show`、`bundle`（同時の install のロック）。環境ごとの置き換えは、設定の `[expose] shims` のディレクトリ（基盤の shims のすぐ後ろに足す）。ホストのコマンドを見せたいときは、`[expose] bins` |

仕組み: コンテナは、内部ネットワークにだけつながります。プロキシ（`egress_proxy.py`）と DB の中継（`relay_out.py`）は、内部ネットワークと外向きの両方につながる、別のコンテナで動きます。
コンテナの中の `127.0.0.1` の 5432 と 6379 は、起動ラッパー（`shims/sbxd-init`）が、中継のコンテナへ転送します（`shims/sbxd-relay`）。どれも Python の標準ライブラリだけです。

## sbx（廃止）との違い

sbx からの移行の記録として残しています。

| 項目 | sbx | sbxd |
| --- | --- | --- |
| 隔離 | bwrap（Linux 専用） | Docker（Linux。Mac は Colima を前提） |
| ツール | ホストの `~/.local/bin`、`~/.rbenv` などを見せる | イメージに入れる（zsh、tmux、git、glab、nvim、fzf、jq、ripgrep、psql、python3、direnv、Node、kiro-cli）。Ruby は別のキャッシュ |
| 外への通信 | ネットワークなし + unix ソケットの中継 | 内部ネットワーク + プロキシのコンテナ |
| DB と Redis | 外側のプロセスが中継 | 中継のコンテナが `host.docker.internal` へ（ホスト側の設定が要る。[DB](#dbテスト用)） |
| Kiro の認証 | ホストのものを共有（書き込み可） | 起動のたびに、ホストの認証の行だけを、sbxd 専用のファイルへコピーする（ホストのファイルには書かない） |
| 会話の記録 | `~/.local/share/sbx/kiro/` | `~/.local/share/sbxd/kiro/`（コンテナの `~/.kiro`） |
| agent | `sandbox` | `sandbox-d`（コマンド置換を含むコマンドは、例外なく自動承認しない） |
| 専用コマンド | `sbx-glab`、`sbx-issue-note`、`sbx-backlog` | `sbxd-glab`、`sbxd-issue-note`、`sbxd-backlog`（環境ごとの拡張。`[expose] shims`） |
| `--` の後ろ | Kiro への引数 | 同じ（任意のコマンドは `sbxd exec`） |
| 設定 | `~/.config/sbx/` | `~/.config/sbxd/` |
| クリップボード | unix ソケットの中継 | 内部ネットワークのゲートウェイ IP の TCP と、セッションごとの合言葉 |

## 準備

1. Docker が使えること（`docker` コマンドと、デーモン）。`docker` グループは、ホストの root と同じ強さの権限です。
2. イメージ: 初回の起動で自動でビルドされます（数分）。この環境で使う道具は、基盤の `Dockerfile` ではなく、拡張に書きます（設定の `[image] extra`）。
   拡張の `Dockerfile` は、`ARG BASE` と `FROM ${BASE}` で始めます（`BASE` に、下の層のタグが渡ります。1行目に `# check=skip=InvalidDefaultArgInFrom` を書くと、既定値がないことの警告が出ません）。
   拡張の層のタグは、下の層のタグと拡張の中身のハッシュで決まるので、どちらかを変えると、次の起動で作り直されます。
   手動なら `sbxd build`。`sandboxd/docker/` の中身を変えると、次の起動で作り直します（タグに入力のハッシュを含む）。kiro-cli と Node などの版は、`sandboxd/docker/Dockerfile` の `ARG` で固定しています。
3. Ruby: 使う版を、`sbxd prepare 3.4.13` のように入れてください（ビルドに数分。外へ自由に通信します）。worktree の `.ruby-version` の版や、既定の版がキャッシュにないときは、起動時に、この案内を警告で出します（起動は止めません。その版の Ruby は、使えません）。
4. Kiro: ホストでログインしていれば、作業は要りません（認証の行をコピーします）。ホストで未ログインなら、中で `kiro-cli login --use-device-flow` を実行します。
5. agent `sandbox-d`: `~/.kiro/agents/sandbox-d.json`（dotfiles-private の生成物へのリンク。ansible の `dotfiles_private` ロールが作る）。

## 設定ファイル

| ファイル | 用途 |
| --- | --- |
| `~/.config/sbxd/config.toml` | 全体の設定（環境変数 `SBXD_CONFIG` で変更）。書式は下の例 |
| `~/.config/sbxd/profiles/NAME.toml` | プロファイル（環境変数 `SBXD_PROFILE_DIR` で変更）。worktree の名前（`app__feature` なら `app`）で選ばれ、複数を合わせて使う |
| `~/.config/sbxd/allowlist.txt` | プロキシの許可リスト。1行1ホスト（`*.example.com` は配下のホストのみ）。`#` 以降はコメント |
| `~/.config/sbxd/db.toml` | DB の専用ロールの資格情報（権限 600）。`user` と `password` |
| `~/.config/sbxd/gitlab_token` | GitLab のトークン（権限 600。任意）。なければ、環境変数 `GITLAB_TOKEN` |

`allowlist.txt` と `db.toml` は、なければ起動を止めます（作り方を案内します）。`config.toml` と `profiles/` は、なくても動きます。
この環境では、`config.toml`、`allowlist.txt`、`profiles/` を dotfiles-private の `sandboxd/` に置き、ansible の `dotfiles_private` ロールがリンクを作ります。`db.toml` は、ansible の `sandbox_db` ロールが作ります。

```toml
[env]
pass = ["EDITOR", "GITLAB_HOST"]         # 値をそのまま渡す（秘密でないもの）
secrets = ["GITLAB_TOKEN"]               # 一時ファイル経由で渡す（秘密）

[mounts]
ro = ["~/.zshrc", "~/.config/nvim"]      # 読み取り専用で見せる（~ と glob。リンクは実体を見せる。ないものは無視）
rw = ["~/.kiro/outputs"]                 # ホストのものを、書き込み可で共有する
state = ["~/.zsh_history", "~/.local/state/nvim/"]   # sbxd 専用の書き込み可の領域（~/.local/share/sbxd/state/ に残る）
deny = ["~/git/private-repo"]             # 見せてはいけないもの（基盤の一覧に足す。中を含む。ro / rw に書いても、リンクの先でも見せない）
deny_exceptions = ["~/git/private-repo/notes"]   # その中でも、ro / rw で見せてよいもの

[shell]
path = "/usr/bin/zsh"                    # tmux で開くシェル（既定は /bin/bash）

[clipboard]
enabled = true                           # ホストのクリップボードの中継（copy と paste だけ）。既定は false（paste で、中からホストの中身が読めるため）
# lemonade = "~/.local/bin/lemonade"     # 任意。PATH にない lemonade の場所。ホストで使うコマンドは、これ → lemonade → pbcopy → wl-copy → xclip → xsel の順

[image]
extra = ["~/my-sbxd/image"]              # 基盤のイメージに重ねる拡張（Dockerfile のあるディレクトリ。書いた順に重ねる）

[expose]
bins = ["~/bin/pspe", "slotlock"]        # コンテナの PATH（/opt/sbxd/bin）に、読み取り専用で見せるホストのコマンド
shims = ["~/my-sbxd/shims"]              # コンテナの PATH に足す、置き換えのコマンドのディレクトリ（全体の設定だけに書ける）
                                         # （/ か ~/ はそのファイル、名前だけなら PATH から探す。見つからないものは、警告して見せない）

[beads]
enabled = true                           # コンテナの中で bd（beads）を使えるようにする。既定は false（DB を書き込み可で見せるため）

[ruby]
default = "3.3.10"                       # .ruby-version がない worktree で使う版（省略時は、ホストの ~/.rbenv/version）

[cache]
bundle = "bind"                          # gem の置き場: bind（~/.cache/sbxd/bundle）か volume（named volume。Mac 向け）

[agent]
name = "kiro"                            # コンテナの中で動かすエージェント
# host_data = "~/Library/Application Support/kiro-cli"   # ホストの kiro-cli のデータ（Mac の場合）
```

プロファイル（`[mounts] ro`、`rw`、`[links] exclude`、`[env]`、`[expose]`、`[gitlab]`、`[db]` が書ける）:

```toml
[mounts]
ro = ["~/workspace"]
[links]
exclude = ["secret"]                     # 見せないリンクの印（production と staging は常に含まれる）
[gitlab]
host = "gitlab.example.com"              # glab と git（HTTPS）で使う GitLab
[db]
settings_files = ["config/settings/test.local.yml"]   # db.user と db.password を、専用ロールに差し替える設定ファイル
database_prefix = "test_app"             # スロットの DB 名は、これに番号を付けたもの（test_app91 など）
# host = "host.docker.internal", pg_port = 5432, redis_port = 6379, slot_min = 91, slot_max = 99（省略時の値）
```

`ro`、`rw`、`links`、`env`、`expose` は和にします。`[gitlab]` と、`[db]` の `settings_files` 以外は、食い違うとエラーです。
`[db]` の `settings_files` は、そのプロファイルの worktree にだけ適用します。`--profile NAME` で、1つのプロファイルをすべての worktree に使えます。
見せてはいけないもの（基盤の一覧の `~/.ssh`、`~/.aws`、`~/.gnupg`、`~/.kiro`、`~/.config/sbxd` などと、設定の `[mounts] deny`）を `ro` や `rw` に書くとエラーです。
ただし `~/.kiro/outputs` と、設定の `[mounts] deny_exceptions` は、例外として見せられます。

## 許可リストの運用

```sh
# 1. 通信先を洗い出す（すべて通して、記録する）
sbxd --mode log -w ~/workspace/app__feature
# 2. 記録を見る（~/.local/state/sbxd/proxy.log。JSON Lines）
jq -r 'select(.decision == "log") | .host' ~/.local/state/sbxd/proxy.log | sort | uniq -c | sort -rn
# 3. 確認して、~/.config/sbxd/allowlist.txt に足し、enforce（既定）に戻す
# 拒否された通信先の一覧（足りないものを探すとき）
jq -r 'select(.decision == "deny") | .host' ~/.local/state/sbxd/proxy.log | sort | uniq -c | sort -rn
```

Kiro に要る通信先（`*.kiro.dev` のほかに、`q`、`cognito-identity`、`client-telemetry`、`oidc` の `us-east-1.amazonaws.com`）は、許可リストに入れてください。
特に `oidc.us-east-1.amazonaws.com` は、アクセストークンの更新に使います。sbxd は、起動時にホストの認証をコピーするので、期限（1時間ほど）が来ると、コンテナの中の Kiro が自分で更新します。ここが拒否されると、会話が `dispatch failure` で止まります。

許可リストは、ファイル単位で読み取り専用のバインドにしているので、`sed -i` などで差し替えると、動いているセッションには反映されません（次のセッションから効きます）。

## tmux の操作

設定は `sandboxd/tmux.conf`（`sandbox/tmux.conf` の複製）です。外側の herdr と同じ割り当てで、prefix のキーだけが違います（`ctrl+b` は外側の herdr、`ctrl+shift+b` は内側の tmux）。
割り当ては、prefix のあとに `?` で一覧できます。離脱（detach）は無効です（離脱すると、コンテナごと終わるため）。
tmux のソケットは、コンテナの中の `/tmp/sbxd-tmux.sock` です。

## herdr との組み合わせ

- herdr のペインの中で `sbxd` を実行します。herdr の入れ子は作りません（内側は tmux）。
- herdr の状態表示（idle / working / blocked）は、ホストの `sbxd` が、`docker exec <コンテナ> tmux capture-pane` で各ペインの画面を読み（1.5 秒ごと）、エージェントの状態を判定して、herdr に報告します。tmux で分割しても効きます。
- herdr のソケットは、コンテナに見せません（見せると、他のペインに入力を送れてしまうため）。
- herdr のペインやワークスペースを閉じると、コンテナも終わり、後始末されます（herdr は、閉じるときに SIGHUP を何度か送り、そのあと SIGTERM を送ります。sbxd は、最初のシグナルで後始末を始め、コンテナの削除は別のプロセスに任せます）。

## DB（テスト用）

プロファイルか全体の設定に `[db]` があると、次のようになります。

- 中継のコンテナが、`host.docker.internal`（ホスト）の PostgreSQL と Redis につなぎます。Rails の設定（`localhost:5432` など）は、変えずに使えます。
- PostgreSQL には、専用ロール（スーパーユーザーではない、`CREATEDB` だけ）でしか入れません。接続できる DB も、スロットの DB（`<database_prefix>91`〜`99`）と `postgres` だけです。中継が、接続の最初のメッセージを調べて、それ以外を切ります。
- `settings_files` の設定ファイルの `db.user` と `db.password` を、専用ロールのものに差し替えた複製を、元のファイルに読み取り専用で重ねます（ホストのファイルは変更しない）。
- `pspe` を、sbxd 専用のスロット（既定は 91〜99）と、専用の `slotlock` の記録（`~/.local/share/sbxd/slotlock/`）で使います。
- 専用ロールは、ansible の `sandbox_db` ロールで作ります（sudo が要る）。

ホスト側に必要な設定（Linux。Docker の bridge のゲートウェイが `172.17.0.1` の場合）:

| 対象 | 設定 |
| --- | --- |
| PostgreSQL | `listen_addresses = 'localhost,172.17.0.1'`（`conf.d/` に置く）。`pg_hba.conf` に `host all <専用ロール> 172.17.0.0/16 scram-sha-256` |
| Redis | 7 以降で `bind 127.0.0.1 -::1 -172.17.0.1`（`-` は、そのアドレスがなくてもエラーにしない。6 では使えない）と `protected-mode no`（パスワードがないとき、7 はループバック以外を拒否するため） |

PostgreSQL と Redis が docker0 より先に起動すると、`172.17.0.1` への bind に失敗し、localhost だけで待ち受けます（サンドボックスから DB へつながらなくなる）。これを避けるため、ansible の `sandbox_db` ロールが、`docker.service` の後に起動する systemd の drop-in（`/etc/systemd/system/{postgresql@.service,redis-server.service}.d/sbxd.conf`）を入れます。既に先に起動してしまった場合は、`sudo systemctl restart postgresql@14-main redis-server` で直ります。

どちらも、Docker（docker0）より先に起動すると、`172.17.0.1` で待ち受けません（Redis は、`-` があるので、何も言わずに飛ばします）。
OS の起動の順番を、systemd の drop-in で、Docker のあとにしてください（`/etc/systemd/system/postgresql@.service.d/` と `redis-server.service.d/` に、
`[Unit]` の `After=docker.service` と `Wants=docker.service`。そのあと `systemctl daemon-reload`）。

コンテナ（サンドボックス）自体は内部ネットワークにしかつながっていないので、`172.17.0.1` には直接届きません。届くのは中継のコンテナだけです。
ただし、Redis は認証がないので、デフォルトの bridge 上の、ほかのコンテナからも届きます。

## beads（bd）

設定に `[beads] enabled = true` を書くと、コンテナの中で `bd` が、ホストと同じ DB を使います。

- ホストの sbxd が、`-w` の worktree ごとに、direnv を通して `bd where --json` を実行し、DB の場所を決めます（rx_1 系は `.envrc` の `BEADS_DIR` で共有の DB、それ以外は、メインのチェックアウトの `.beads`）。direnv が `.envrc` を許可していない worktree は、警告して飛ばします（`direnv allow` が要ります）。
- 決めた DB のディレクトリと、その隣の `<DB>.gate.lock`（同時に使うときの排他）を、ホストと同じパスで、書き込み可で見せます。worktree の中の `.beads` は、すでに見えています。
- 本物の `bd` は、ホストのものを、`/opt/sbxd/bin/bd` に読み取り専用で見せます。コンテナの中のシェルは direnv のフックを経由しないので、`bd` はシム（`shims/bd`）です。シムは、`-C` / `--directory` を `cd` に置き換え（`bd -C` は、先に `.beads` がないと失敗するため）、継承した `BEADS_DIR` を外してから、`direnv exec` で本物の `bd` を実行します。
- direnv の許可の記録（`~/.local/share/direnv`）は、`[mounts] ro` で見せてください。見せないと、`.envrc` が読み込まれません。
- ホストの `git config beads.role` は、環境変数で渡します（渡さないと、`bd` が毎回警告します）。
- `bd` の最初のお知らせ（利用状況の送信について）は、コンテナのホームが空なので、毎回出ます。ホストの `~/.config/bd` を `[mounts] ro` で見せると、ホストの設定（`metrics.disabled` など）が効き、出なくなります。
- 割り切り: エージェントは、DB を書き換えられます（タスクの作成、更新、削除）。壊されたときのために、DB のバックアップを取っておいてください。

## Kiro とエージェントの分離

- Kiro の認証: 起動のたびに、ホストの kiro-cli の `data.sqlite3` を読み取り専用で開き、認証の行（`auth_kv` と、`state` の IdC とプロファイルの行）だけを、`~/.local/share/sbxd/kiro-cli/data.sqlite3` へコピーします。会話の記録はコピーしません。ホストのファイルには書きません。
- コンテナの `~/.kiro` は、sbxd 専用の `~/.local/share/sbxd/kiro` です。その上に、ホストの `steering`、`skills`、`vendor_skills`、`agents/sandbox-d.json`、`settings/kiro_cli_theme.json` の実体を、読み取り専用で重ねます。`settings/cli.json`、`mcp.json`、`hooks` は渡しません。
- エージェントごとの処理は、`sandboxd/agents/` に閉じています。ほかのエージェント（Claude Code など）に対応するときは、次の関数を持つモジュールを足し、`sandboxd/agents/__init__.py` の `AGENTS` に登録して、設定で `[agent] name` を変えます。

| 関数・値 | 役割 |
| --- | --- |
| `check_settings(settings, source)` | 設定の `[agent]`（`name` 以外）の検証 |
| `prepare(environ, home, settings, warn)` | 起動の前に、ホスト側で行う準備（置き場の作成、認証の取り込みなど） |
| `run_args(environ, home, settings, warn)` | コンテナの docker run の引数（バインドなど） |
| `command(extra_args)` | コンテナの中で、エージェントを起動するコマンド |
| `detect_state(screen)` | tmux の1つのペインの画面から、状態（idle / working / blocked / None）を判定する（herdr の状態表示） |
| `HERDR_AGENT` | herdr に報告するときのエージェント名 |

## 限界と、受け入れている割り切り

- **承認の関門は、うっかり防止です。** agent `sandbox-d` は、外へ影響する操作に承認を求めますが、`ruby -e 'system(...)'` のように、インタプリタを経由すると、すり抜けられます。守りの境界は、コンテナ自体（ファイル、ネットワーク、秘密）です。
- **渡した worktree の `.git` の本体は、書き込み可です。** 同じリポジトリの、他のブランチの参照は書き換えられます（`git push --delete` などは、agent で拒否しています）。
- **書き込みトークンを渡しています。** 許可リストにある GitLab などへの送信は、防げません。
- **コンテナの中の同じ UID のプロセスは、秘密の環境変数を読めます**（`/proc/<pid>/environ`）。agent は、その読み取りを拒否しています。
- **Redis は、ホストのものを共有しています。** 認証がなく、`FLUSHALL` も通ります。
- **Docker のデーモンは root で動きます。** `docker` グループのユーザーは、ホストの root と同じ強さです。sbxd は、Docker のソケットをコンテナに見せません。
- **入れ子の git リポジトリ:** コンテナの中で、worktree の中に別のリポジトリを作られると、ホストでその中に入って `git` を実行したときに、その設定が使われます。見慣れない `.git` を見つけたら、ホストで `git` を実行しないでください。

## 困ったとき

| 症状 | 確認すること |
| --- | --- |
| 通信が失敗する | 拒否のログ（上の `jq`）。足りないホストを、許可リストに足す |
| しばらく使うと、Kiro が `dispatch failure` になる | アクセストークンの更新の拒否。許可リストに `oidc.us-east-1.amazonaws.com` を足す（追記なら、動いているセッションにも効く） |
| 何が見えているか分からない | `sbxd -v --dry-run -w WORKTREE`。プロファイル、書き込み可の worktree、除外したリンク、DB、GitLab と、docker の引数が出る |
| Ruby の版がないと言われる（起動時の警告、または中の `rbenv: version ... is not installed`） | `sbxd prepare <版>`。`.ruby-version` がない worktree の既定は、`rbenv version` で確かめる（`~/.rbenv/version` か `[ruby] default`） |
| `pspe` が DB に接続できない（`server closed the connection unexpectedly` など） | ホスト側の PostgreSQL と Redis の待ち受け（`ss -ltn` に `172.17.0.1` があるか。OS の起動の順番は、上の drop-in）。`~/.config/sbxd/db.toml`。プロファイルの `[db] settings_files` のファイルが、worktree にあるか |
| `pspe` が DB がないと言う | 初回の `pspe` が途中で失敗すると、スロットの割り当てだけが残る。`PSPE_REBUILD=1 pspe ...` |
| 日本語を含むファイルで Ruby が失敗する | コンテナは `LANG=C.UTF-8`。`sbxd exec ... -- locale` で確かめる |
| 強制終了したあと、コンテナなどが残った | `sbxd clean --dry-run` で確かめて、`sbxd clean`（次の起動時にも、自動で消える） |

## Mac で確認する項目

移行したあとに確かめます。

- [ ] Colima で `sbxd build` ができ、`docker run` の守りの設定（`--read-only`、`--cap-drop ALL`、`--pids-limit`）が効く
- [ ] 秘密の一時ディレクトリ（`$TMPDIR/sbxd/`）を、Colima のコンテナに読み取り専用で見せられる（tmpfs でない場合の扱いも）
- [ ] 入れ子の読み取り専用のマウント（`.git` の本体の上の `hooks`、`config`）が効く
- [ ] ホームの中の途中のディレクトリ（`~/.local` など）が、ホストのユーザーの所有になる
- [ ] Kiro の認証の取り込み（`[agent] host_data = "~/Library/Application Support/kiro-cli"`）と、ホストの形式との違い
- [ ] bind mount の速さ（`bundle install`、rspec）。遅ければ、`[cache] bundle = "volume"`
- [ ] `host.docker.internal` から、ホスト（か Colima の中）の PostgreSQL と Redis に届く。DB をどこに置くか
- [ ] クリップボード: 内部ネットワークのゲートウェイ IP は Colima の VM の中にあるので、macOS のホストのプロセスでは待ち受けられないはず。別の方法（`pbcopy` の中継など）が要る
- [ ] herdr の状態表示（`docker exec ... capture-pane`）
- [ ] 強制終了の判定（`/proc` がないので、pid の生存だけで判定する）

## テスト

```
python3 -m unittest discover -s sandboxd/tests      # 単体テスト
bash sandboxd/tests/smoke_image.sh                  # イメージ（ビルドの再実行をしない、道具がそろう）
bash sandboxd/tests/smoke_ruby.sh                   # Ruby の版を worktree ごとに選ぶ（.ruby-version、既定の版）、gem（同時の bundle install）。RX1_WORKTREE があれば、その bundle install も
bash sandboxd/tests/smoke_git.sh                    # git commit ができ、hooks と config は書き換えられない
bash sandboxd/tests/smoke_secrets.sh                # 秘密が docker inspect と ps に出ない、後始末
bash sandboxd/tests/smoke_network.sh                # 許可リスト、直接の外向き通信の遮断、log モード
bash sandboxd/tests/smoke_db.sh                     # DB の中継（疑似の上流）。SMOKE_REAL_DB=1 で、ホストの PostgreSQL と Redis も
bash sandboxd/tests/smoke_links.sh                  # リンク先の公開
bash sandboxd/tests/smoke_kiro.sh                   # Kiro の認証と置き場。SMOKE_KIRO_CHAT=1 で、実際に1回チャットする
bash sandboxd/tests/smoke_profiles.sh               # プロファイル、--profile
bash sandboxd/tests/smoke_tmux.sh                   # tmux（Kiro とシェル）、sbxd show、[mounts] state、後始末
bash sandboxd/tests/smoke_herdr.sh                  # herdr のペインで Kiro と状態表示。Kiro のクレジットを少し使う。herdr の中で実行する
bash sandboxd/tests/smoke_clipboard.sh              # クリップボードの中継（clipcopy、clippaste、lemonade）。SMOKE_REAL_CLIPBOARD=1 で、本来のクリップボードも（元に戻す）
bash sandboxd/tests/smoke_cleanup.sh                # SIGKILL のあとの掃除
bash sandboxd/tests/smoke_beads.sh                  # コンテナの中の bd（自分の .beads、.envrc の共有 DB、許可していない .envrc）。bd と direnv がホストに要る
```

実トークンや、実際のクリップボード、Kiro のクレジットを使うものは、環境変数で明示したときだけ動きます。
`smoke_*.sh` は、`tests/lib.sh` で、実行前に動いていた sbxd のセッション（ほかの作業のもの）を控え、増えた分だけを、残りとして数えます。実行中のセッションがあっても、テストできます（止めたり、消したりはしません）。
