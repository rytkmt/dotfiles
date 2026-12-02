#!/usr/bin/env python3
"""sbx の外側で、サンドボックスの中から頼まれたクリップボードの copy と paste を、ホストの lemonade（Windows の exe）で行う。

サンドボックスの中では、Windows の exe は動かない（WSL の相互運用の仕組みを見せると、cmd.exe なども動いて、隔離が素通りされる）。
そのため、中の lemonade（sandbox/shims/lemonade）は、unix ソケットでこの中継に頼み、外側でホストの exe を実行する。
できるのは copy と paste だけ（open などは受け付けない）。

使い方:
    lemonade_broker.py --listen /path/to.sock --lemonade /path/to/lemonade

約束事（1回の接続で1つの操作）:
    要求: b"COPY\\n" + 本文（書き終えたら、書き込みを閉じる） / b"PASTE\\n"
    応答: b"OK\\n" + 本文（paste のとき） / b"ERR <理由>\\n"
"""
import argparse
import asyncio
import os
import subprocess
import sys

MAX_BYTES = 10 * 1024 * 1024
TIMEOUT = 15


def run_lemonade(lemonade, op, data=b""):
    """ホストの lemonade で copy か paste をする。戻り値は (成功したか, 本文か理由)。"""
    argv = [lemonade, "copy"] if op == "COPY" else [lemonade, "paste"]
    try:
        r = subprocess.run(argv, input=data, capture_output=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return False, f"lemonade が {TIMEOUT} 秒で応答しませんでした（Windows 側の lemonade のサーバーを確かめてください）"
    except OSError as e:
        return False, f"lemonade を実行できません: {e}"
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).decode("utf-8", "replace").strip().replace("\n", " ")[:300]
        return False, f"lemonade が失敗しました（終了コード {r.returncode}）: {msg}"
    return True, r.stdout if op == "PASTE" else b""


def handle_request(raw, lemonade, runner=run_lemonade):
    """要求のバイト列を受け取り、応答のバイト列を返す。"""
    head, sep, body = raw.partition(b"\n")
    op = head.strip().decode("ascii", "replace")
    if not sep or op not in ("COPY", "PASTE"):
        return "ERR copy と paste だけを受け付けます\n".encode()
    if op == "PASTE" and body:
        return "ERR paste に本文は付けられません\n".encode()
    ok, out = runner(lemonade, op, body)
    if not ok:
        return b"ERR " + out.encode("utf-8", "replace") + b"\n"
    return b"OK\n" + out


async def _serve(path, lemonade):
    async def on_client(reader, writer):
        try:
            chunks, size = [], 0
            while size <= MAX_BYTES + 16:
                b = await asyncio.wait_for(reader.read(65536), TIMEOUT)
                if not b:
                    break
                chunks.append(b)
                size += len(b)
            raw = b"".join(chunks)
            if size > MAX_BYTES + 16:
                resp = "ERR 本文が大きすぎます\n".encode()
            else:
                resp = await asyncio.get_running_loop().run_in_executor(None, handle_request, raw, lemonade)
            writer.write(resp)
            await writer.drain()
        except (asyncio.TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()

    server = await asyncio.start_unix_server(on_client, path=path)
    os.chmod(path, 0o600)
    async with server:
        await server.serve_forever()


def main(argv=None):
    p = argparse.ArgumentParser(description="sbx のクリップボードの中継（copy と paste だけ）")
    p.add_argument("--listen", required=True)
    p.add_argument("--lemonade", required=True)
    a = p.parse_args(argv)
    try:
        asyncio.run(_serve(a.listen, a.lemonade))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
