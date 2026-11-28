# sbx — AI エージェントを自走させるための bwrap サンドボックス

`sbx` は、bubblewrap（bwrap）でサンドボックスを作り、その中で tmux を開くコマンドです。
tmux の1つ目のウィンドウで Kiro（`kiro-cli chat --agent sandbox`）が、2つ目のウィンドウで作業用のシェルが開きます。
AI に、編集・テスト・コミットまでを任せ、外へ影響する操作（`git push` など）は、Kiro の承認で止まります。

```
sbx [オプション] [-- KIRO_ARGS...]                  # 手動: fzf で worktree を選ぶ
sbx -w [オプション] WORKTREE... [-- KIRO_ARGS...]    # AI やスクリプト: worktree を引数で渡す

sbx                                                        # fzf で選ぶ（カレントディレクトリは選択済み。Tab で複数選択）
sbx -- "issue 123 を実装して"                               # 選んだうえで、Kiro に最初の指示を渡す（kiro-cli chat への引数）
sbx -w ~/workspace/app__feature                            # 引数で渡す
sbx -w ~/workspace/core__feature ~/workspace/app__feature   # 複数の worktree を、書き込み可で
sbx -v --dry-run -w ~/workspace/app__feature               # 何が見えるかを、実行せずに確認する
```

Kiro が使えないとき（ホストで未ログインなど）は、警告を出して、シェルのウィンドウだけを開きます。

fzf の候補は、環境変数 `REPOS`（`:` 区切りのディレクトリ）の直下のディレクトリです。端末がないとき（AI やスクリプトから）は、fzf を使わず、エラーになるので、`-w` で渡してください。カレントディレクトリは、先頭に選択済みで出ます。
選んだものは、すべて書き込み可になり、カレントディレクトリを選んでいれば、それが作業ディレクトリになります（選んでいなければ、一覧の先頭のもの）。

`sbx --help` に、設定ファイルの書式を含む、全体の説明があります。

## 目次

- [サンドボックスの性質](#サンドボックスの性質)
- [設定ファイル](#設定ファイル)
- [許可リストの運用](#許可リストの運用)
- [tmux の操作](#tmux-の操作)
- [herdr との組み合わせ](#herdr-との組み合わせ)
- [DB（テスト用）](#dbテスト用)
- [限界と、受け入れている割り切り](#限界と受け入れている割り切り)
- [困ったとき](#困ったとき)
- [テスト](#テスト)

## サンドボックスの性質

| 対象 | 扱い |
| --- | --- |
| 渡した WORKTREE | 書き込み可。ホストと同じ絶対パスで見える。最初のものが作業ディレクトリ |
| worktree の `.git` の本体 | 書き込み可（コミットのため）。`hooks/`、`config`、`.git` のポインタは読み取り専用 |
| worktree の中のリンク | リンク先のファイルだけを、読み取り専用で見せる。名前かパスに `production` か `staging` を含むものは、見せない |
| ホーム | 空にして隠す。ツールの置き場（`~/.local/bin`、`~/.pixi`、`~/.rbenv`）と、設定ファイルで指定したものだけを戻す |
| `/run`、`/mnt`、`/tmp` | 空（docker.sock や、Windows のドライブは見えない） |
| それ以外のシステム領域 | 読み取り専用 |
| ネットワーク | なし（`lo` だけ）。外への通信は、許可リスト付きのプロキシだけを通る。名前解決もプロキシ側 |
| 環境変数 | 許可したものだけ。秘密は、`bwrap` の引数に載せず、一時ファイル経由で渡す（`ps` に出ない） |
| 終わり方 | tmux を抜けると、サンドボックスが終わり、外側のプロセスと一時ファイルを後始末する |
| ホストのコマンドの置き換え | herdr を操作するコマンドなど、中では動かないものは、`sandbox/shims/` の同じ名前の置き換えが、PATH の先頭（`/run/sbx/bin`）で使われる。例: `herdr-open-nvim` は、中の tmux を右に分割して nvim で開く。ホストのコマンドは、sbx のことを知らないまま |
| 書き込める場所の確認 | サンドボックスの中で `sbx show`（中身は環境変数 `SBX_WORKSPACES`。書き込み可の worktree を `:` で区切ったもの。最初のものが作業ディレクトリ） |

仕組み: サンドボックスの中の `relay.py` が、`127.0.0.1` のポート（プロキシ、PostgreSQL、Redis）を、外側の unix ソケットへ中継します。
外側では、`egress_proxy.py`（許可リスト）と `relay_out.py`（PostgreSQL と Redis への中継）が動きます。どれも Python の標準ライブラリだけです。

## 設定ファイル

| ファイル | 用途 |
| --- | --- |
| `~/.config/sbx/config.toml` | 全体の設定。環境変数の中継（`[env] pass` / `secrets`）、ホームの設定ファイルの読み取り専用の共有（`[mounts] ro`）、ホストのものの書き込み可の共有（`[mounts] rw`）、サンドボックス専用の領域（`[mounts] state`）、シェル（`[shell] path`） |
| `~/.config/sbx/profiles/NAME.toml` | プロジェクトごとの設定。参照するディレクトリ、GitLab、DB など。WORKTREE ごとに、名前（`app__feature` なら `app`）で選ばれ、合わせて使われる |
| `~/.config/sbx/allowlist.txt` | 外への通信の許可リスト |
| `~/.config/sbx/db.toml` | テスト用 DB の専用ロールの資格情報（ansible の `sandbox_db` ロールが作る。権限 600） |

会社固有の値（ドメイン、プロジェクト名）が入るので、実体は private のリポジトリに置き、ansible（`dotfiles_private` ロール）でリンクしています。

見せてはいけないもの（`~/.ssh`、`~/.aws`、`~/.zprofile.local`、`~/.zsh_history`、private のリポジトリなど）は、`ro` や `rw` に書くと、エラーで止まります。
それらを含むディレクトリや、それらへのリンクも同じです。例外は `~/.kiro/outputs`（Kiro の成果物の置き場）だけです。

## 許可リストの運用

許可リストは、1行に1つ、ホスト名を書きます。`*.example.com` は、配下のホストだけに当たります（`example.com` 自体は含まない）。
`#` 以降はコメントです。リクエストのたびに読み直すので、編集はすぐ効きます（`sbx` を起動し直す必要はない）。

### 1. 通信先を洗い出す（log モード）

新しいプロジェクトやツールを使い始めるときは、`--mode log` で、すべての通信を通して記録します。

```
sbx --mode log ~/workspace/app__feature
# サンドボックスの中で、普段どおりの作業（bundle install、npm install、テスト、Kiro など）をする
```

記録は `~/.local/state/sbx/proxy.log`（JSON Lines）に残ります。

```
# log モードで通った通信先の一覧
jq -r 'select(.decision == "log") | .host' ~/.local/state/sbx/proxy.log | sort | uniq -c | sort -rn
```

### 2. 確認して、許可リストに足す

一覧のうち、必要なものだけを、許可リストに足します。分からないホストは、足さずに調べます。
パッケージのレジストリ（rubygems、npm）を許可すると、パッケージのインストールスクリプトが、サンドボックスの中で動きます。

### 3. enforce モードに戻す

`--mode` を付けなければ、enforce モード（許可リストにないものは拒否）です。拒否も、同じログに残ります。

```
# 拒否された通信先の一覧（足りないものを探すとき）
jq -r 'select(.decision == "deny") | "\(.host):\(.port) \(.note)"' ~/.local/state/sbx/proxy.log | sort | uniq -c
```

`deny` の `note` が `non-CONNECT` のものは、HTTPS 以外の通信（平文の HTTP など）で、許可リストに足しても通りません。
許可するポートは、既定で 443 だけです（`--allow-ports` で変えられます）。

## tmux の操作

設定は `sandbox/tmux.conf` です。外側の herdr と同じ割り当てで、prefix のキーだけが違います。

| 押すキー | 受け取るもの |
| --- | --- |
| `ctrl+b` | 外側の herdr の prefix（tmux には届かない） |
| `ctrl+shift+b` | 内側の tmux の prefix |

herdr は、`ctrl+shift+b` を自分の prefix とは区別したうえで、ペインには従来の `ctrl+b` と同じバイトで渡します。そのため、tmux の設定上の prefix は `C-b` です。

| prefix の後のキー | 動作 |
| --- | --- |
| `h` / `j` / `k` / `l` | ペインの移動 |
| `v` / `s` | 左右に分割 / 上下に分割 |
| `x` | ペインを閉じる |
| `t` / `d` | ウィンドウを作る / 閉じる |
| `n` / `p` | 前 / 次のウィンドウ（tmux の既定と逆） |
| `1`〜`9` | ウィンドウの選択 |
| `m` / `i` | ウィンドウ / ペインの名前を変える |
| `z` | ズーム |
| `r` | サイズ変更のモード（`h`/`j`/`k`/`l` で変え、`Escape` か `Enter` で抜ける） |
| `R` | 設定の読み込み直し |
| `?` | 割り当ての一覧 |

離脱（detach）は、無効にしています。離脱すると、サンドボックスごと終わるためです。

## herdr との組み合わせ

- herdr のペインの中で `sbx` を実行します。herdr の入れ子は作りません（内側は tmux）。
- herdr の状態表示（idle / working / blocked）は、外側の `sbx` が、tmux の各ペインの画面から Kiro の状態を判定して、herdr に報告します。tmux で分割しても効きます。
- herdr のソケットは、サンドボックスに見せません（見せると、他のペインに入力を送れてしまうため）。
- herdr のペインやワークスペースを閉じると、サンドボックスも終わり、後始末されます。

## DB（テスト用）

プロファイルに `[db]` があると、次のようになります。

- ホストの PostgreSQL と Redis に、中継経由で接続します。Rails の設定（`localhost:5432` など）は、変えずに使えます。
- PostgreSQL には、専用ロール（スーパーユーザーではない、`CREATEDB` だけ）でしか入れません。接続できる DB も、サンドボックス専用のスロットの DB と `postgres` だけです。外側の中継が、接続の最初のメッセージを調べて、それ以外を切ります。
- `settings_files` の設定ファイルの、DB の `user` と `password` だけを、専用ロールのものに差し替えて見せます（ホストのファイルは変更しない）。
- `pspe` を、サンドボックス専用のスロット（既定は 91〜99）と、専用の `slotlock` の記録で使います。ホストの `pspe` の DB とは、所有者が違うので、互いに再利用できません。
- 専用ロールは、ansible の `sandbox_db` ロールで作ります（sudo が要る）。

## 限界と、受け入れている割り切り

- **承認の関門は、うっかり防止です。** Kiro の agent `sandbox` は、外へ影響する操作に承認を求めますが、`ruby -e 'system(...)'` のように、インタプリタを経由すると、すり抜けられます。守りの境界は、サンドボックス自体（ファイル、ネットワーク、秘密）です。
- **渡した worktree の `.git` の本体は、書き込み可です。** 同じリポジトリの、他のブランチの参照は書き換えられます（`git push --delete` などは、agent で拒否しています）。
- **書き込みトークンを渡しています。** 許可リストにある GitLab などへの送信は、防げません。
- **Redis は、ホストのものを共有しています。** 認証がなく、`FLUSHALL` も通ります。
- **入れ子の git リポジトリ:** サンドボックスの中で、worktree の中に別のリポジトリを作られると、ホストでその中に入って `git` を実行したときに、その設定が使われます。見慣れない `.git` を見つけたら、ホストで `git` を実行しないでください。
- **Linux 専用です。** bwrap は、Linux のカーネルの機能を使います。

## 困ったとき

| 症状 | 確認すること |
| --- | --- |
| 通信が失敗する | 拒否のログ（上の `jq`）。足りないホストを、許可リストに足す |
| 何が見えているか分からない | `sbx -v --dry-run -w WORKTREE`。プロファイル、書き込み可、読み取り専用、除外したリンク、DB、GitLab の一覧が出る |
| `pspe` が DB に接続できない | `~/.config/sbx/db.toml` があるか（ansible の `sandbox_db` ロール）。プロファイルの `[db] settings_files` のファイルが、worktree にあるか |
| tmux の画面が崩れる | 端末の大きさの変更（SIGWINCH）が届いているか。カーネルで TIOCSTI が有効だと、`--new-session` を付けるため、届かない |
| 強制終了したあと、一時ファイルが残った | 次に `sbx` を起動したとき、持ち主のいないものは消える |

## テスト

```
python3 -m unittest discover -s sandbox/tests   # 単体テスト
bash sandbox/tests/smoke.sh                     # 遮断・git・リンク・後始末（設定ファイルなし）
bash sandbox/tests/smoke_tmux.sh                # tmux の中で、同じサンドボックスを共有するか
bash sandbox/tests/smoke_config.sh              # 全体の設定ファイル（zsh、環境変数の中継、見せないもの）
bash sandbox/tests/smoke_db.sh                  # DB（専用ロール、中継の制限、pspe）。DB を作る
bash sandbox/tests/smoke_gitlab.sh              # GitLab（glab、git の HTTPS）。ネットワークを使う
bash sandbox/tests/smoke_herdr.sh               # herdr のペインで Kiro。Kiro のクレジットを少し使う
```

煙テストは、`sandbox/tests/sbx_exec.py`（`sbx` と同じサンドボックスで、コマンドを1つ実行して終わる。`--tmux` で、tmux の1つ目のウィンドウを任意のコマンドにする。テスト用）を使います。
