"""コンテナの中で動かす AI エージェント（Kiro など）ごとの準備。

エージェントの違い（認証の渡し方、設定と記録の置き場、起動コマンド）は、このパッケージの中のモジュールに閉じる。
sbxd の残りの部分（ネットワーク、秘密、git、DB など）は、エージェントに依存しない。
別のエージェント（Claude Code など）に対応するときは、同じ関数を持つモジュールを足し、AGENTS に登録する。

各モジュールが持つ関数:
    prepare(environ, home, settings, warn)    起動の前に、ホスト側で行う準備（置き場の作成、認証の取り込みなど）
    run_args(environ, home, settings, warn)   コンテナの docker run の引数（バインドなど）
    command(extra_args)                       コンテナの中で、エージェントを起動するコマンド
    detect_state(screen)                      tmux の1つのペインの画面から、状態（idle / working / blocked / None）を判定する
    HERDR_AGENT                               herdr に報告するときのエージェント名
settings は、設定ファイルの [agent] の内容（name 以外。モジュールごとに解釈する）。
"""
from ..config import SbxdError
from . import kiro

AGENTS = {"kiro": kiro}
DEFAULT = "kiro"


def get(name=None):
    name = name or DEFAULT
    if name not in AGENTS:
        raise SbxdError(f"[agent] name は、{', '.join(sorted(AGENTS))} のどれかにしてください: {name}")
    return AGENTS[name]
