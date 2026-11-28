#!/usr/bin/env python3
"""サンドボックスの内側用の中継。標準ライブラリのみ。

ネットワークを持たないサンドボックスの中で、127.0.0.1 の TCP ポートを待ち受け、
受けた接続を、外側の unix ソケットへそのまま中継する。
（プロキシ、PostgreSQL、Redis など、TCP を話すツールを、設定を変えずに使うため）

使い方:
    relay.py 18080=/run/user/1000/sbx/proxy.sock 5432=/run/user/1000/sbx/pg.sock 6379=/run/user/1000/sbx/redis.sock

外側で unix ソケットを TCP につなぐのは relay_out.py。
"""
import asyncio
import sys


async def _pipe(reader, writer):
    # relay_out.py と同じ。サンドボックス内で単独のファイルとして動かすため、あえて重複させている。
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


def _handler(sock_path):
    async def handle(creader, cwriter):
        try:
            ureader, uwriter = await asyncio.open_unix_connection(sock_path)
        except Exception:
            cwriter.close()
            return
        await asyncio.gather(_pipe(creader, uwriter), _pipe(ureader, cwriter))
    return handle


async def start_relays(specs, host="127.0.0.1"):
    """specs: ['PORT=/path.sock', ...]。起動済みのサーバーのリストを返す。PORT=0 なら空きポート。"""
    servers = []
    for spec in specs:
        port, sep, path = spec.partition("=")
        if not sep or not path:
            raise ValueError(f"PORT=/path/to.sock の形式で指定してください: {spec}")
        servers.append(await asyncio.start_server(_handler(path), host, int(port)))
    return servers


async def _main(specs):
    servers = await start_relays(specs)
    await asyncio.gather(*(s.serve_forever() for s in servers))


def main():
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    try:
        asyncio.run(_main(sys.argv[1:]))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
