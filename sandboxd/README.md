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

- [最短手順](#最短手順)
- [脅威モデル](#脅威モデル)
- [構成図](#構成図)
- [見えるもの・見えないもの](#見えるもの見えないもの)
- [エージェントの設定の推奨](#エージェントの設定の推奨)
- [sandbox-d の承認方針](#sandbox-d-の承認方針)
- [セッションの時系列](#セッションの時系列)
- [コンテナの性質](#コンテナの性質)
- [sbx（廃止）との違い](#sbx廃止との違い)
- [設計判断の記録](#設計判断の記録)
- [準備](#準備)
- [設定ファイル](#設定ファイル)
- [許可リストの運用](#許可リストの運用)
- [運用手順](#運用手順)
- [tmux の操作](#tmux-の操作)
- [herdr との組み合わせ](#herdr-との組み合わせ)
- [DB（テスト用）](#dbテスト用)
- [beads（bd）](#beadsbd)
- [Kiro とエージェントの分離](#kiro-とエージェントの分離)
- [限界と、受け入れている割り切り](#限界と受け入れている割り切り)
- [困ったとき](#困ったとき)
- [Mac で確認する項目](#mac-で確認する項目)
- [テスト](#テスト)

## 最短手順

初回から、Kiro が動いて MR が出せるところまでの順番です。各項目の詳細は、リンク先の節にあります。

1. Docker が使えることを確かめる（`docker info`）。
2. 設定ファイルを置く。`~/.config/sbxd/allowlist.txt` と `~/.config/sbxd/db.toml` は必須で、なければ起動が止まり、作り方が案内されます（[設定ファイル](#設定ファイル)）。`config.toml` と `profiles/` は任意です。
3. 何が見えるかを、実行せずに確認する: `sbxd -v --dry-run -w ~/workspace/app__feature`
4. Ruby の版を入れる: `sbxd prepare 3.4.13`（ビルドに数分。外へ自由に通信する、準備の手順）
5. 起動する: `sbxd -w ~/workspace/app__feature`。初回は、イメージのビルドが自動で走ります（数分）。ホストで Kiro にログイン済みなら、認証は引き継がれます。未ログインなら、コンテナの中で `kiro-cli login --use-device-flow` を実行します。
6. 通信が拒否されたら、拒否のログから足りないホストを探して、`allowlist.txt` に足す（[許可リストの運用](#許可リストの運用)）。最初の洗い出しには `sbxd --mode log` が使えます。
7. 終わるときは、tmux を抜ける。コンテナ、ネットワーク、秘密の一時ディレクトリが、自動で後始末されます。

うまくいかないときは、[困ったとき](#困ったとき)を見てください。

## 脅威モデル

何から守り、何は守らないかを先に決めておくと、ほかの節（コンテナの性質、agent の承認、限界）が、何のための手段かが分かります。

**想定する脅威**

- AI の誤操作（ホストのファイルを壊す、読む）
- AI が読み込んだ外部の文書（Backlog、MR、issue の本文）に混ざった、指示のなりすまし（プロンプトインジェクション）
- 上の結果として、秘密が外へ送られること、本番や staging のデータに触れること

**信頼するもの**

- ホストの OS と Docker デーモン（デーモンは root で動く。`docker` グループのユーザーは、ホストの root と同じ強さ）
- 許可リストに載せた通信先
- ホストから読み取り専用で見せる、自分の steering、skills、agent の設定

**守りの手段と、残るリスク**

| 脅威 | 守りの手段 | 残るリスク |
| --- | --- | --- |
| ホストのファイルの破壊、読み取り | 空の tmpfs のホーム。書き込み可は、渡した worktree と、設定で指定したものだけ。見せてはいけないものの一覧 | 渡した worktree の中は壊せる（git で戻せる） |
| 秘密の持ち出し | 秘密は、tmpfs の一時ファイルから環境変数にする（`docker inspect` と `ps` に出ない）。ファイルの秘密は、見せない。外への通信は、許可リストのプロキシだけ | 許可リストの先（GitLab など）へは送れる。コンテナの中の同じ UID のプロセスは、環境変数を読める（agent は、その読み取りを拒否している） |
| 外部の文書による、危険な操作の誘導 | 上の手段に加えて、agent が、強制 push、保護ブランチへの push、MR のマージを拒否する | 承認の関門は、うっかり防止。`ruby -e` のように、インタプリタを経由すると、すり抜けられる |
| 権限の昇格、コンテナからの脱出 | `--cap-drop ALL`、`no-new-privileges`、読み取り専用のルート、`--pids-limit`、ホストの UID/GID。Docker のソケットは見せない | カーネルはホストと共有。Docker デーモンは root |
| 本番、staging のデータへの接続 | `production` か `staging` を含むリンクは見せない。DB は、専用ロール（`CREATEDB` だけ）とスロットの DB だけ | Redis は、ホストのものを共有していて、認証がなく、`FLUSHALL` も通る |
| ホスト側での、意図しないコードの実行 | `.git` の `hooks/`、`config`、ポインタを読み取り専用にする | 入れ子の git リポジトリ（コンテナで作られた `.git` の設定が、ホストの `git` で使われる） |

**守らないもの**

- 許可リストにある GitLab などへ、書き込みトークンを使って行う操作
- 共有している Redis の内容
- 同じ UID のプロセス同士の秘密の読み取り（agent の拒否に頼っている）

## 構成図

コンテナは、内部ネットワーク（`--internal`）にだけつながります。外へ出る通信は、プロキシのコンテナと、DB の中継のコンテナを通ります。この2つが、内部と外向きの両方につながる、唯一の出口です。

```
作業コンテナ ─→ 内部ネットワーク ──┬─→ プロキシ (許可リスト) ─→ 外部 (GitLab, kiro.dev)
                                   └─→ DB 中継 ─→ ホストの PostgreSQL / Redis
```

- 作業コンテナの中には、tmux があり、1つ目のウィンドウで Kiro、2つ目で作業用のシェルが動きます。
- 作業コンテナから、外のホストへ直接の通信はできません（内部ネットワークだけのため）。
- 作業コンテナの `127.0.0.1` の 5432 と 6379 は、起動ラッパー（`shims/sbxd-init`）が、DB の中継へ転送します。
- Docker のソケットと herdr のソケットは、作業コンテナに見せません。

## 見えるもの・見えないもの

コンテナの中から見えるものの早見表です。実際の結果は、`sbxd -v --dry-run -w WORKTREE` で確かめられます。

| 対象 | 見え方 |
| --- | --- |
| 渡した worktree | 書き込み可。ホストと同じ絶対パス。最初のものが作業ディレクトリ |
| その `.git` の本体 | 書き込み可（コミットのため）。ただし `hooks/`、`config`、`.git` のポインタは、読み取り専用 |
| 渡していない、ほかのリポジトリ | 見えない（設定の `[mounts] ro` と `rw` で指定したものだけ） |
| worktree の中のリンクの先 | worktree の外を指す、ファイルへのリンクの先だけを、読み取り専用で見せる。`production` か `staging` を含むもの、ディレクトリへのリンク、秘密の置き場に当たるものは、見せない |
| ホーム | ホストと同じパスの、空の tmpfs。設定の `ro`、`rw`、`state` で指定したものだけが見える |
| `~/.ssh`、`~/.aws`、`~/.gnupg`、`~/.netrc`、`~/.git-credentials`、`~/.docker`、`~/.kube`、`~/.config/gh`、`~/.config/glab-cli`、`~/.zprofile.local`、各種の履歴ファイル | 見せない。`ro` や `rw` に書くとエラー |
| `~/.kiro` | 見せない（ただし `~/.kiro/outputs` は、例外として書き込み可で見せられる）。コンテナの中の `~/.kiro` は、sbxd 専用の領域（`~/.local/share/sbxd/kiro`） |
| steering、skills、vendor_skills、`agents/sandbox-d.json`、テーマ | ホストの実体を、読み取り専用で重ねる。`settings/cli.json`、`mcp.json`、`hooks` は、渡さない |
| ホストの Kiro の認証 | 起動のたびに、認証の行だけを、sbxd 専用のファイルへコピーする（ホストのファイルには書かない）。会話の記録はコピーしない |
| `~/.local/share/kiro-cli`、`~/.local/share/sbxd`、`~/.config/sbxd` | 見せない |
| Ruby の版（`~/.cache/sbxd/rbenv/versions`） | 読み取り専用 |
| gem の置き場（`~/.cache/sbxd/bundle`） | 書き込み可。1つを、すべてのセッションで共有 |
| Docker のソケット、herdr のソケット | 見せない（Docker のソケットのバインドを設定で指定すると、起動を拒否する） |
| 環境変数 | 許可したものだけ。秘密は、一時ファイルを経由して、起動ラッパーが環境変数にする |
| ネットワーク | 許可リスト付きのプロキシだけ |
| DB | スロットの DB と `postgres` だけ。専用ロール |

## エージェントの設定の推奨

守りの境界は、コンテナ自体（ファイル、ネットワーク、秘密）です。エージェントの承認の設定は、その内側の、うっかり防止です（[限界](#限界と受け入れている割り切り)）。
ただし sbxd の設計は、次の項目を、エージェント側の設定が担うことを前提にしています。Kiro なら、agent（`[agent] kiro_agent`）の設定に、必ず書いてください。

| 項目 | 理由 |
| --- | --- |
| `/run/sbxd/**` と `/proc/*/environ` の読み取りを拒否する | 秘密は、`/run/sbxd` の一時ファイルと、起動ラッパーの環境変数に置かれる。同じ UID のプロセスは、読めてしまう |
| `printenv`、`env`、`export`、`set` の単独実行を拒否する | 環境変数の一覧に、秘密の値が出る |
| `$GITLAB_TOKEN`、`*SECRET*`、`*PASSWORD*`、`*TOKEN*` などの参照を拒否する | 秘密の値が、応答や記録に出る |
| `tmux` を拒否する | コンテナの tmux のソケットから、承認待ちの画面を操作したり、ほかのペインの画面を読んだりできてしまう |
| `git push` の強制、削除、保護ブランチへの push と、`git config` の変更、`filter-branch` などの履歴の書き換えを拒否する | `.git` の本体は書き込み可で、他のブランチの参照を壊せる。push 先の GitLab へは、書き込みトークンで届く |
| 書き込み先を、作業用の場所に限り、`.env*`、`*.pem`、`credentials*` などを除く | 秘密のファイルや、作業の外のファイルを書き換えさせない |
| コマンド置換（`$(...)`、バッククォート）と、`bash -c` などで包んだコマンドは、承認を求める | 許可したコマンドの名前の陰に、別のコマンドを隠せてしまう |

例の設定は、`examples/agent/sandbox-d.json` です（`~/.kiro/agents/` の下に、`[agent] kiro_agent` の名前の `.json` として写して使う）。
上の項目のうち、拒否（`deniedPaths`、`deniedCommands`）と、書き込み先（`write.allowedPaths`。`~/workspace/**` は、環境に合わせて直す）を含みます。
自動で承認するコマンド（`allowedCommands`）は、書いていません。読み取り系のコマンド（Kiro の `autoAllowReadonly`）以外は、すべて承認を求められます。

自動で承認するコマンドを足すときは、次の点に注意してください。

- 前方一致や `^git commit` のような、短い正規表現は、`git commit && curl ...`、`;`、パイプ、コマンド置換を含むコマンドもすり抜けます。引数に使える文字を限り（`;`、`&`、`|`、`` ` ``、`$`、`(`、`)`、`<`、`>`、引用符、改行を除く）、末尾まで一致させてください。
- 足すたびに、連結やコマンド置換を含む実際のコマンドで、承認が求められることを確かめてください。
- 外へ書き込むコマンド（`git push`、`glab`）を自動で承認するときは、上の拒否（強制、削除、保護ブランチ）を、必ず併せて書いてください。

次の節は、この環境の実例（長い正規表現を、生成器で作った結果）です。他の環境では、この節の表と、例の設定から始めてください。

## sandbox-d の承認方針

この環境で使っている agent の、承認方針の実例です。他の環境では、上の「エージェントの設定の推奨」から始めてください。

agent `sandbox-d`（`~/.kiro/agents/sandbox-d.json`。元は dotfiles-private の `kiro/agents/sandbox_d_agent_gen.py` の生成物）が、どの操作を、承認なし・承認要求・拒否にするかの一覧です。
規則の正本は JSON で、ここは要点の写しです。食い違ったら、JSON が正です。

**承認なしで実行する**

- ツール: `read`、`grep`、`glob`、`code`。`write` は、`~/workspace/**`、`/tmp/**`、`~/.kiro/outputs/**` の下だけ（`.env*`、`secrets/**`、`*.pem`、`*.key`、`credentials*`、`id_rsa*` は除く）
- シェル（読み取り系）: `ls`、`cat`、`head`、`grep`、`rg`、`find`、`jq`、`diff` など。`git status`、`diff`、`log`、`show` など
- シェル（ローカルの変更）: `mkdir`、`touch`、`cp`、`mv`、`rm`（`tmp/`、`log/`、`coverage/` の下か、単純なファイル名）、`git add`、`commit`、`merge`、`switch`、`checkout -b`、`stash`、`fetch`、`pull`、`cherry-pick`、`revert`、`git rm`、`git mv`
- 開発の道具: `bundle`（`install`、`exec`、`list`、`show`、`info`、`check`、`outdated`、`update --conservative`）、`gem` の参照系、`rbenv` の参照系、`pspe`、`rubocop`、`rake`、`ruby`、`bin/rails`、`bin/rspec`、`npm run`、`npm test`、`node`、`slotlock list` と `get`、`sbxd show`
- 外部サービス: `git push`（次の拒否を除く）、`glab mr create` と `update`、`glab issue create` と `update`（`sbxd-glab` 経由も同じ）、`sbxd-issue-note add` と `append`、`sbxd-backlog`（GET だけ）、`glab` の参照系（`issue view`、`mr view`、`mr diff`、`ci trace`、`api` の GET など）

**拒否する**

- `git push` の、強制（`-f`、`--force*`）、削除（`-d`、`--delete`、`:ref`）、`--mirror`、`--prune`。`develop`、`main`、`master`、`staging`、`production` への push
- `git filter-branch`、`filter-repo`、`reflog expire`、`update-ref -d`、`remote add` などの変更、`git config` の `--global`、`--system`、ファイル指定、値の設定
- `glab mr merge`、`delete`、`approve`、`revoke`、`rebase`。`glab variable`、`ssh-key`、`deploy-key`、`runner`、`token`、`user`、`repo delete`、`archive`、`transfer`。`glab api` の書き込み（`-X`、`--method`、`-f`、`-F`、`--field`、`--raw-field`、`--input`）。`glab mr update --ready`
- `find -exec`、`rm -rf /` や `~`、`sudo`
- 秘密の読み取り: `printenv`、`env`、`export`、`set` の単独実行、`GITLAB_TOKEN`、`PGPASSWORD`、`*SECRET*`、`*PASSWORD*`、`*TOKEN*` の環境変数の参照、`/run/sbxd`、`/proc/*/environ`、`tmux`

**承認を求める（上のどちらにも当たらないもの）**

- コマンド置換（`$(...)`、バッククォート）を含むコマンド。`bash -c` などで包んだコマンド。`curl` など、外へ通信するコマンド
- 承認を求められるのも、拒否されるのも、正しい動きです。承認を避けるために、別のコマンドで同じことをしないでください。

**できない操作**

- Backlog への書き込み（課題の作成、更新、コメント）。読み取りは `sbxd-backlog`
- herdr のワークスペースやペインを作るスキル（`bd-herdr-dispatch`、`sbxd-dispatch`、`checkpoint-dispatch` など）。herdr に届かないため、外側で行う

承認の関門は、うっかり防止です。`pspe`、`ruby`、`node` などは、任意のコードを動かせるので、すり抜けは防げません。守りの境界は、コンテナ自体（ファイル、ネットワーク、秘密）です（[限界](#限界と受け入れている割り切り)）。

## セッションの時系列

`sbxd` を1回実行してから終わるまでの流れです。何が作られ、何が消え、何が残るかを示します。`--dry-run` のときは、手順2で docker の引数を表示して終わり、何も作りません。

**起動**

1. 設定を読み、worktree を確かめ、worktree の名前からプロファイルを選ぶ。
2. イメージを確かめる。入力のハッシュが同じなら何もせず、変わっていれば自動でビルドする。
3. 前に強制終了したセッションの残骸を掃除する（下の「強制終了のあと」）。
4. エージェントの準備をする。Kiro の場合は、ホストの認証の行を、sbxd 専用のファイルへコピーする。
5. 秘密の置き場（run ディレクトリ）を、tmpfs に作る（Linux は `$XDG_RUNTIME_DIR/sbxd`、Mac は `$TMPDIR/sbxd`。権限 0700）。持ち主の印（pid と起動時刻）、秘密の一時ファイル、DB の設定ファイルの差し替えた複製を、ここに書く。
6. セッションごとの内部ネットワークと、プロキシのコンテナ（DB を使うときは、中継のコンテナも）を作る。
7. クリップボードの中継（有効なとき）と、herdr の状態表示（herdr のペインの中のとき）を始める。
8. 作業コンテナを起動する。コンテナの中で、tmux が Kiro とシェルを開く。

**終了（tmux を抜けたとき）**

1. 秘密の置き場を、最優先で削除する。
2. クリップボードの中継を止める。
3. プロキシの記録を、`~/.local/state/sbxd/proxy.log` に追記する。
4. 作業コンテナ、プロキシ、DB の中継のコンテナと、内部ネットワークを削除する。
5. herdr の状態表示を止める。

**何が消え、何が残るか**

| 対象 | 終了後 |
| --- | --- |
| 秘密の置き場（run ディレクトリ） | 消える |
| 作業、プロキシ、DB の中継のコンテナ、内部ネットワーク | 消える |
| コンテナの中の `/tmp` と、空の tmpfs のホーム | 消える（コンテナと一緒） |
| worktree のファイルとコミット | 残る（ホストの worktree に、直接書いているため） |
| `~/.local/state/sbxd/proxy.log` | 残る（追記される） |
| `~/.local/share/sbxd/`（Kiro の会話の記録、認証のコピー、`[mounts] state`、slotlock） | 残る |
| `~/.cache/sbxd/`（Ruby の版、gem） | 残る |

**ペインを閉じたとき（SIGHUP、SIGTERM）**

最初のシグナルで、後始末を始めます。コンテナとネットワークの削除は、別のプロセスに任せます（herdr がペインを閉じるときに、プロセスグループごと終わらせても、削除を続けるため）。このとき、プロキシの記録の追記は省きます。

**強制終了のあと（SIGKILL、電源断など）**

後始末が走らないので、次のものが残ります。

- 秘密の置き場（秘密を含む。Linux では tmpfs なので、再起動すれば消える）
- 作業、プロキシ、DB の中継のコンテナと、内部ネットワーク

残骸は、次の `sbxd` の起動時に自動で消えます。すぐ消したいときは、`sbxd clean` を実行します（`--dry-run` で、消すものを先に確かめられる）。

- 見分け方: 秘密の置き場の持ち主の印（pid と起動時刻）のプロセスが動いていなければ、残骸とみなします。動いている別のセッションのものは、消しません。
- 消す順番: 秘密の置き場（最優先）、コンテナ、ネットワーク。
- Mac には `/proc` がないので、pid が生きているかだけで判定します。
- 強制終了したセッションのプロキシの記録は、コンテナと一緒に消えるので、`proxy.log` には残りません。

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
| ツール | ホストの `~/.local/bin`、`~/.rbenv` などを見せる | イメージに入れる。基盤は tmux、git、direnv、python3、kiro-cli、rbenv（zsh、psql も）。nvim、fzf、glab、jq、ripgrep、Node は、拡張の層（`[image] extra`。例は `examples/image/`）。Ruby は別のキャッシュ |
| 外への通信 | ネットワークなし + unix ソケットの中継 | 内部ネットワーク + プロキシのコンテナ |
| DB と Redis | 外側のプロセスが中継 | 中継のコンテナが `host.docker.internal` へ（ホスト側の設定が要る。[DB](#dbテスト用)） |
| Kiro の認証 | ホストのものを共有（書き込み可） | 起動のたびに、ホストの認証の行だけを、sbxd 専用のファイルへコピーする（ホストのファイルには書かない） |
| 会話の記録 | `~/.local/share/sbx/kiro/` | `~/.local/share/sbxd/kiro/`（コンテナの `~/.kiro`） |
| agent | `sandbox` | `sandbox-d`（コマンド置換を含むコマンドは、例外なく自動承認しない） |
| 専用コマンド | `sbx-glab`、`sbx-issue-note`、`sbx-backlog` | `sbxd-glab`、`sbxd-issue-note`、`sbxd-backlog`（環境ごとの拡張。`[expose] shims`） |
| `--` の後ろ | Kiro への引数 | 同じ（任意のコマンドは `sbxd exec`） |
| 設定 | `~/.config/sbx/` | `~/.config/sbxd/` |
| クリップボード | unix ソケットの中継 | 内部ネットワークのゲートウェイ IP の TCP と、セッションごとの合言葉 |

## 設計判断の記録

主な判断と、その理由です。理由が資料から明らかなものだけを書いています。

| 判断 | 採った方法 | 理由 |
| --- | --- | --- |
| 隔離の方式 | bwrap をやめ、Docker にした | 将来 Mac に乗り換えても、AI を隔離した環境で自走させられるようにするため。bwrap は Linux 専用 |
| 外への通信 | 内部ネットワークだけにつなぎ、許可リスト付きのプロキシのコンテナを経由する | 直接の外向き通信を、構造として遮断するため。プロキシを別のコンテナに置くと、Linux と Mac の経路の違いを、コンテナの中に閉じ込められる |
| DB と Redis の中継 | 別のコンテナ。接続先（ホストかコンテナか）は設定の1項目 | 同上。Mac で DB をどこに置くかの決定を、先送りにできる |
| 秘密の渡し方 | tmpfs の一時ファイルを読み取り専用で見せ、起動ラッパーが環境変数にする | `docker run -e` では、`docker inspect` で値が見えるため |
| ホームと worktree のパス | ホストと同じパスで見せる | steering などの `~/...` が、そのまま同じ場所を指すため |
| Ruby の置き場 | イメージに入れず、`~/.cache/sbxd/` から読み取り専用で見せる | プロジェクトの Ruby の版がばらばらで、版を足すたびにイメージを作り直したくないため。ホストの rbenv は、Mac では Mac 用のプログラムで、Linux のコンテナでは動かない |
| gem の置き場 | 1つを共有し、bundler が Ruby の ABI ごとに分ける | 2回目以降が速く、容量も少ない。同じ版のセッション同士の影響は、許容する |
| herdr の状態表示 | ホストから `docker exec ... tmux capture-pane` で画面を読む | 仮想マシンの境界をまたぐソケットは、Mac で使いにくいため |
| クリップボードの中継 | 内部ネットワークのゲートウェイ IP の TCP | unix ソケットは、Mac の仮想マシンの境界をまたげない可能性があるため |
| Mac の実行環境 | Colima を前提にする | 無料の OSS のため。OrbStack は商用で有料、Docker Desktop は規模により有料 |
| sbx との関係 | 設定、agent、コマンド、コードを全部分けた | sbx を消しても、sbxd が欠けないようにするため。並行期間中の更新が二重になることは、許容した |

## 準備

1. Docker が使えること（`docker` コマンドと、デーモン）。`docker` グループは、ホストの root と同じ強さの権限です。
2. イメージ: 初回の起動で自動でビルドされます（数分）。基盤の `Dockerfile`（`sandboxd/docker/`）に入るのは、sbxd が前提にするものだけです（tmux、git、direnv、python3、kiro-cli、rbenv と ruby-build と、そのビルド依存。煙テストが使う zsh と postgresql-client も残してあります）。
   nvim、Node、glab、fzf、jq、ripgrep、Rails の gem のビルド依存（libpq-dev など）といった、この環境で使う道具は、基盤ではなく拡張に書きます（設定の `[image] extra`）。そのまま使える例が、`sandboxd/examples/image/Dockerfile` です。ディレクトリごと写して、道具を足し引きして、`extra` にそのパスを書きます（例: `extra = ["~/my-sbxd/image"]`）。
   拡張の `Dockerfile` は、`ARG BASE` と `FROM ${BASE}` で始めます（`BASE` に、下の層のタグが渡ります。1行目に `# check=skip=InvalidDefaultArgInFrom` を書くと、既定値がないことの警告が出ません）。
   拡張の層のタグは、下の層のタグと拡張の中身のハッシュで決まるので、どちらかを変えると、次の起動で作り直されます。
   手動なら `sbxd build`。`sandboxd/docker/` の中身を変えると、次の起動で作り直します（タグに入力のハッシュを含む）。kiro-cli の版は、`sandboxd/docker/Dockerfile` の `ARG` で固定しています（Node などの版は、拡張の `ARG`）。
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
# kiro_agent = "sandbox-d"                               # kiro-cli chat --agent に渡す agent の名前（省略時の値）
# ro = ["steering", "skills"]                            # ~/.kiro の中で、読み取り専用で見せるもの。なければ警告（省略時の値）
# ro_optional = ["vendor_skills", "agents/sandbox-d.json", "settings/kiro_cli_theme.json"]   # 同じく見せる。なくても警告しない（省略時の値。agent の JSON は kiro_agent に従う。agent の JSON だけ、なければ警告）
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
# plugin = "pspe"（省略時の値。DB の使い方のプラグイン。settings_files、database_prefix、slot_min、slot_max は、pspe の項目）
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

## 運用手順

日常で手を動かす作業です。許可リストの更新は[許可リストの運用](#許可リストの運用)、強制終了の後始末は[セッションの時系列](#セッションの時系列)を見てください。

### イメージを更新する

`sandboxd/docker/` の中身（`Dockerfile` を含む）を変えると、次の `sbxd` の起動で、自動で作り直されます（タグに、入力のハッシュを含むため）。手動なら `sbxd build` です。拡張の層（`[image] extra`）は、下の層か拡張の中身が変わると、作り直されます。

- `sbxd build --force` は、必ずビルドし直しますが、docker のビルドのキャッシュは、無効にしません（コードに `--no-cache` はありません）。apt のパッケージを最新にしたいときは、`Dockerfile` の `apt-get update` の層が、キャッシュで再利用されないようにする必要があります。
- 動いているセッションは、古いイメージのまま動き続けます。新しいイメージは、次のセッションから使われます。

### kiro-cli の版を上げる

1. `sandboxd/docker/Dockerfile` の `ARG KIRO_CLI_VERSION`（今は `2.33.1`）を、新しい版に書き換える。Node などの版は、拡張の `Dockerfile` の `ARG`（例は `sandboxd/examples/image/Dockerfile` の `ARG NODE_VERSION`）です。
2. 次の `sbxd` の起動で、イメージが自動で作り直される（数分）。先に確かめたいときは、`sbxd build`。

### Ruby の版を足す

`sbxd prepare 3.4.13` のように、版を指定して実行します（ビルドに数分。外へ自由に通信する、準備の手順です）。入れた版は、`~/.cache/sbxd/rbenv/versions` に残り、すべてのセッションが、読み取り専用で見ます。イメージの作り直しは、要りません。

どの版が入っているかは、`ls ~/.cache/sbxd/rbenv/versions` で分かります。worktree の `.ruby-version` の版が入っていないと、起動時に警告が出ます（起動は止まらず、その版の Ruby は使えません）。

### トークンを交換する

交換した値は、次のセッションから効きます。動いているセッションには、反映されません（起動時に、一時ファイルへ書くため）。

- **GitLab のトークン**: `~/.config/sbxd/gitlab_token`（権限 600）を書き換える。このファイルがなければ、ホストの環境変数 `GITLAB_TOKEN` が使われます。権限が緩い（group か other に権限がある）と、起動が止まります。
- **DB の専用ロールのパスワード**: `~/.config/sbxd/db.toml` を消してから、`~/git/dotfiles/ansible` で `ansible-playbook -i inventory/localhost site.yml --ask-become-pass -e sandbox_db_reset_password=true` を実行します。`db.toml` が再生成され、PostgreSQL のロールのパスワードも、それに合わせて更新されます（sudo が要ります。Linux のみ）。`site.yml` は、`sandbox_db` 以外のロールも実行します。

### ファイルとログの場所

| 場所 | 中身 |
| --- | --- |
| `~/.config/sbxd/` | 設定（`config.toml`、`allowlist.txt`、`profiles/`、`db.toml`、`gitlab_token`） |
| `~/.local/state/sbxd/proxy.log` | プロキシの記録（JSON Lines）。セッションの終了時に追記される。**自動では削除も圧縮もされない**（コードにその処理はない）。大きくなったら、手で消すか、切り詰める |
| `~/.local/share/sbxd/kiro/` | コンテナの `~/.kiro`（Kiro の会話の記録など） |
| `~/.local/share/sbxd/kiro-cli/` | Kiro の認証のコピー（起動のたびに、ホストの認証の行から作り直す） |
| `~/.local/share/sbxd/state/` | 設定の `[mounts] state` の領域（シェルの履歴など） |
| `~/.local/share/sbxd/slotlock/` | `pspe` のスロットの記録 |
| `~/.cache/sbxd/rbenv/`、`~/.cache/sbxd/bundle/` | Ruby の版、gem |
| `$XDG_RUNTIME_DIR/sbxd/`（Mac は `$TMPDIR/sbxd/`） | 秘密の置き場。セッションの間だけ存在する |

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

DB の使い方（スロット、設定ファイルの差し替え）は、プラグインが受け持ちます。`[db]` の `plugin` で選びます（省略すると `pspe`）。

| 受け持ち | 置き場 | 内容 |
| --- | --- | --- |
| コア | `sandboxd/database.py` | 中継のコンテナ、コンテナ内の 5432 と 6379 の転送、専用ロールの資格情報（`db.toml`）の読み込み。`[db]` の `host`、`pg_port`、`redis_port`、`plugin` |
| プラグイン `pspe`（既定） | `sandboxd/dbplugins/pspe.py` | `pspe` と `slotlock` のスロット（`database_prefix`、`slot_min`、`slot_max`）、設定ファイル（`settings_files`）の `db.user` と `db.password` の差し替え。中継が通す DB（スロットの DB と `postgres`）の決定 |

`pspe` が受け持つ `[db]` の項目:

- `database_prefix`、`slot_min`、`slot_max`: スロットの DB 名（`<database_prefix>91`〜`99`）と範囲。
- `settings_files`: `db.user` と `db.password` を、専用ロールのものに差し替えた複製を、元のファイルに読み取り専用で重ねます（ホストのファイルは変更しない）。プロファイルに書くと、そのプロファイルの worktree だけに適用します。
- `pspe` を、sbxd 専用のスロット（既定は 91〜99）と、専用の `slotlock` の記録（`~/.local/share/sbxd/slotlock/`）で使います。

別の使い方（Rails 以外のアプリなど）に対応するときは、次の関数と値を持つモジュールを `sandboxd/dbplugins/` に足し、`sandboxd/dbplugins/__init__.py` の `PLUGINS` に登録して、`[db] plugin` を変えます。`[db]` のコアの項目以外は、すべてプラグインが検証して解釈します。

| 関数・値 | 役割 |
| --- | --- |
| `PER_WORKTREE` | プロファイルで、その worktree だけに適用する項目名のタプル（プロファイルどうしの食い違いの検査から外す。`pspe` は `("settings_files",)`） |
| `check_settings(settings, source)` | `[db]` の、コアの項目以外の検証。既定値を補った辞書を返す |
| `databases(settings)` | 中継が通す PostgreSQL の DB の名前（のリスト） |
| `setup(settings, worktrees, per_worktree, environ, home)` | 起動の前に、ホスト側で決めること（書き込まない）。`state` を返す。`per_worktree` は、`[(worktree か None, {PER_WORKTREE の項目: 値})]` |
| `run_args(state, settings, worktrees, run_dir)` | サンドボックスの docker run の引数（秘密を含まない） |
| `skip_targets(state)` | 別の仕組みで重ねたファイル（worktree のリンクの処理から外す） |
| `summary(settings, state)` | `-v` と `--dry-run` で表示する、1行の説明 |
| `prepare(state, run_dir, user, password)` | 起動の直前に、ホスト側で行う書き込み（置き場の作成、設定ファイルの複製など） |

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
- Kiro 用の `[agent]` の項目（どれも省略できる。省略時は、上に書いた値）: `host_data`（ホストの kiro-cli のデータの場所）、`kiro_agent`（`kiro-cli chat --agent` に渡す名前。既定は `sandbox-d`）、`ro`（`~/.kiro` の中で、読み取り専用で見せるもの。なければ警告。既定は `steering`、`skills`）、`ro_optional`（同じく見せる。なくても警告しない。既定は `vendor_skills`、`agents/<kiro_agent>.json`、`settings/kiro_cli_theme.json`。ただし agent の JSON だけは、なければ警告する）。`ro` と `ro_optional` は、`~/.kiro` からの相対パスで、`/` で始めることも `..` を含めることもできません。書くと、既定の一覧を置き換えます。
- エージェントごとの処理は、`sandboxd/agents/` に閉じています。ほかのエージェント（Claude Code など）に対応するときは、次の関数を持つモジュールを足し、`sandboxd/agents/__init__.py` の `AGENTS` に登録して、設定で `[agent] name` を変えます。

| 関数・値 | 役割 |
| --- | --- |
| `check_settings(settings, source)` | 設定の `[agent]`（`name` 以外）の検証 |
| `prepare(environ, home, settings, warn)` | 起動の前に、ホスト側で行う準備（置き場の作成、認証の取り込みなど） |
| `run_args(environ, home, settings, warn)` | コンテナの docker run の引数（バインドなど） |
| `command(settings, extra_args)` | コンテナの中で、エージェントを起動するコマンド |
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

変更したときに、何を壊すとどのテストが落ちるかの対応です。単体テストは、速く、docker なしで動きます。煙テスト（`smoke_*.sh`）は、実際にコンテナを起動して、境界の性質を確かめます。

### 煙テストが保証する性質

| スクリプト | 保証する性質 |
| --- | --- |
| `smoke_image.sh` | `sbxd build` でイメージができ、2回目は再ビルドしない。必要な道具が中に入っている |
| `smoke_network.sh` | `enforce` で、許可リスト外へ出られず、許可したホストへは出られる。プロキシを通さない直接の外向き通信はできない。終了後に、コンテナとネットワークが残らない |
| `smoke_secrets.sh` | 秘密が `docker inspect`、`ps`、ログのどこにも出ない。中では環境変数として使える。終了後に、一時ディレクトリが残らない。コミットの作者と credential helper が動く（ダミーのトークンだけを使う） |
| `smoke_git.sh` | 中で `git commit` できる。`hooks`、`config`、`.git` のポインタは書き換えられない |
| `smoke_links.sh` | worktree の外を指すリンクの先が、読み取り専用で読める。`production` と `staging` は見えない |
| `smoke_profiles.sh` | worktree の名前でプロファイルが選ばれ、合わせて使われる（`ro`、`rw`、`env`）。`--profile` で固定できる。`-v` で要約が出る |
| `smoke_ruby.sh` | Ruby の版を、中の rbenv が worktree ごとに選ぶ（`.ruby-version`、既定の版、複数の worktree）。`bundle install` が通り、同時に実行しても壊れない。Ruby は読み取り専用 |
| `smoke_db.sh` | DB の中継が、専用ロールとスロットの DB だけを通す。設定ファイルの資格情報が差し替わり、元のファイルは変わらない。終了後にコンテナが残らない（疑似の上流を使う） |
| `smoke_kiro.sh` | 中で kiro-cli が動き、ホストの認証データには触れない。steering と skills は読み取り専用で見える。会話の記録は sbxd 専用の置き場に残る |
| `smoke_tmux.sh` | コンテナの中の tmux が開く（1つ目に Kiro、2つ目にシェル）。tmux を抜けると、コンテナ、ネットワーク、一時ファイルが消える。`sbxd show` と `[mounts] state` が動く |
| `smoke_cleanup.sh` | SIGKILL で残ったコンテナ、ネットワーク、秘密の一時ディレクトリが、`sbxd clean` と、次の起動時の自動の掃除で消える。動いているセッションは消さない |
| `smoke_clipboard.sh` | `clipcopy`、`clippaste`、`lemonade` の copy と paste が、ホストのクリップボード（ここでは偽の `lemonade`）に届く。それ以外の操作と、合言葉のない接続は拒否される。待ち受けはゲートウェイ IP だけ |
| `smoke_herdr.sh` | herdr のペインで、Kiro が動き、状態表示（idle / working / blocked）が出る。承認が要るコマンドが承認を求める。ワークスペースを閉じると、後始末される（Kiro のクレジットを少し使う。herdr の中で実行する） |

実トークン、本物のクリップボード、実際の DB、Kiro のクレジットを使う確認は、`SMOKE_REAL_DB=1`、`SMOKE_REAL_CLIPBOARD=1`、`SMOKE_KIRO_CHAT=1` などの環境変数を付けたときだけ動きます。

### 単体テストの対象

テストのファイルごとに、対象のモジュールと性質を示します。個別のテストは、テストのファイルが正本です。

| テスト | 対象 |
| --- | --- |
| `test_sbxd.py` | `config.toml` の読み込みと検証、Docker のソケットのバインドの拒否、`docker run` の引数 |
| `test_build.py` | イメージのタグ（入力のハッシュ）、拡張の層のタグ、再ビルドの要否 |
| `test_network.py` | 内部ネットワークとラベル、プロキシのコンテナの引数、モードの検査、セッションの一意性 |
| `test_egress_proxy.py` | 許可リストの照合（大文字小文字、`*.suffix` は配下だけ、末尾のドット、空なら全拒否） |
| `test_credentials.py` | 秘密の置き場の場所と権限、削除、上書きの禁止、秘密の名前の検査 |
| `test_database.py`、`test_relay_out.py` | `[db]` の設定、専用ロールの資格情報の権限、DB の中継（専用ロール以外は、上流に届く前に切る。重複したキー、ほかのプロトコルの版、大きすぎるメッセージは拒否） |
| `test_gitprotect.py` | `.git` の保護のマウント（通常の worktree、リンクされた worktree、`hooks` や `config` がないとき） |
| `test_kiro.py` | Kiro の認証の取り込みと、ホストの認証を隠すこと、専用の `~/.kiro`、steering と skills の読み取り専用の重ね方 |
| `test_links.py` | worktree の外へのリンクの公開と除外 |
| `test_profiles.py` | プロファイルの選択と、合成 |
| `test_ruby.py` | Ruby の版の選択、版がないときの警告、マウントの引数 |
| `test_cleanup.py` | 強制終了の残骸の判定（持ち主の生死） |
| `test_session.py` | tmux のコマンド、`sbxd show` |
| `test_clipboard.py` | クリップボードの中継 |
| `test_herdr.py` | herdr の状態表示 |

### 実行方法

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
