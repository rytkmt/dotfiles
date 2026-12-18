"""DB のプラグイン（アプリ側の、テスト用 DB の使い方）。

コア（database.py）は、ホストの PostgreSQL と Redis への中継のコンテナと、専用ロールの資格情報を受け持つ。
DB の使い方（スロット、設定ファイルの差し替えなど）の違いは、このパッケージの中のモジュールに閉じる。
別の使い方に対応するときは、同じ関数を持つモジュールを足し、PLUGINS に登録して、設定の [db] plugin で選ぶ。

各モジュールが持つ関数・値:
    PER_WORKTREE                                      プロファイルで、その worktree だけに適用する設定の項目名（のタプル）
    check_settings(settings, source)                  [db] の、コアの項目（host、pg_port、redis_port、plugin）以外の検証。既定値を補った辞書を返す
    databases(settings)                               中継が通す PostgreSQL の DB の名前（のリスト）
    setup(settings, worktrees, per_worktree, environ, home)   起動の前に、ホスト側で決めること（書き込まない）。state を返す
    run_args(state, settings, worktrees, run_dir)     サンドボックスの docker run の引数（秘密を含まない）
    skip_targets(state)                               別の仕組みで重ねたファイル（リンクの処理から外す）
    summary(settings, state)                          -v と --dry-run で表示する、1行の説明
    prepare(state, run_dir, user, password)           起動の直前に、ホスト側で行う書き込み（置き場の作成、設定ファイルの複製など）
settings は、設定ファイルの [db] の内容（コアの項目以外）。
"""
from ..config import SbxdError
from . import pspe

PLUGINS = {"pspe": pspe}
DEFAULT = "pspe"


def get(name=None):
    name = name or DEFAULT
    if name not in PLUGINS:
        raise SbxdError(f"[db] plugin は、{', '.join(sorted(PLUGINS))} のどれかにしてください: {name}")
    return PLUGINS[name]
