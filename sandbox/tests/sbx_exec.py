#!/usr/bin/env python3
"""テスト用: sbx と同じ組み立てのサンドボックスで、コマンドを1つ実行して終わる（tmux は使わない）。

煙テストが、遮断・git・リンク・DB などを、出力と終了コードで確かめるためのもの。利用者向けではない
（利用者は、sbx WORKTREE... [-- COMMAND] で tmux を開く）。

使い方: sbx_exec.py [--tmux] [sbx のオプション] WORKTREE... -- COMMAND [ARGS...]
  --tmux  sbx と同じく tmux を開き、その1つ目のウィンドウで COMMAND を実行する（2つ目にシェル）。
          sbx 自体は、1つ目のウィンドウで必ず Kiro を開くので、tmux の中の動きを、任意のコマンドで確かめるためのもの。
"""
import importlib.machinery
import importlib.util
import signal
import sys
from pathlib import Path

sys.dont_write_bytecode = True
_loader = importlib.machinery.SourceFileLoader("sbx", str(Path(__file__).resolve().parents[2] / "bin" / "sbx"))
_spec = importlib.util.spec_from_loader("sbx", _loader)
sbx = importlib.util.module_from_spec(_spec)
_loader.exec_module(sbx)


def main(argv):
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(129))
    try:
        use_tmux = bool(argv) and argv[0] == "--tmux"
        rest = argv[1:] if use_tmux else argv
        args = sbx.parse_args(["-w", *rest] if "-w" not in rest else rest, command_required=True)   # 引数で渡す
        if use_tmux:
            return sbx.run_sandbox(args, sbx.tmux_command(args.command), tmux=True)
        return sbx.run_sandbox(args, args.command)
    except sbx.SbxError as e:
        print(f"sbx_exec: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
