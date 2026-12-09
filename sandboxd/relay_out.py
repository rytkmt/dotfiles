#!/usr/bin/env python3
"""サンドボックスの外側用の中継。標準ライブラリのみ。

unix ソケットで待ち受け、受けた接続を、ホストの TCP（既定は 127.0.0.1）へそのまま中継する。
サンドボックスから、ホストの PostgreSQL や Redis へ届かせるために使う。
ソケットのパーミッションは 0600（起動したユーザーだけが接続できる）。

PostgreSQL 用には、ログインできるロールを絞る中継もある（spec の先頭に pg: を付け、--pg-user で許可するロールを指定する）。
サンドボックス内からは、リポジトリに置かれた設定ファイル（config/settings/test.yml など）から、ホストの
PostgreSQL のスーパーユーザーの資格情報が読める。ロールを絞らないと、中継を通ってスーパーユーザーで接続でき、
専用ロールを作った意味がなくなる。接続の最初のメッセージ（StartupMessage）の user と database を調べ、許可した
ロール以外、許可した DB 以外は、PostgreSQL に接続する前に切る。DB を絞るのは、専用ロールが、接続できる全 DB の
public スキーマに（PostgreSQL 14 の既定で）オブジェクトを作れるため。ホストの開発用 DB などに関数を仕込まれると、
ホスト側のスーパーユーザーのセッションが、それを実行してしまうおそれがある。
TLS（SSLRequest）は、中継が拒否して、平文のまま進める（user と database を調べるため）。

使い方:
    relay_out.py [--pg-user ROLE] [--pg-database DB]... SPEC...
      SPEC: /path/to.sock=HOST:PORT            そのまま中継
            pg:/path/to.sock=HOST:PORT         PostgreSQL。--pg-user のロールだけ、--pg-database の DB だけ通す
      /path/to.sock の代わりに tcp:LISTEN_HOST:PORT と書くと、unix ソケットでなく TCP で待ち受ける（sbxd 用。sbx の複製に足した）

サンドボックスの内側で、unix ソケットを TCP につなぐのは relay.py。
"""
import asyncio
import os
import struct
import sys

PG_PROTOCOL_V3 = 196608
PG_SSL_REQUEST = 80877103
PG_GSSENC_REQUEST = 80877104
PG_CANCEL_REQUEST = 80877102
PG_MAX_STARTUP = 10000     # PostgreSQL 本体の上限
PG_MAX_PRELUDE = 3         # SSLRequest などの前置きを許す回数
PG_TIMEOUT = 10


async def _pipe(reader, writer):
    # relay.py と同じ。単独のファイルとして動かすため、あえて重複させている。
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


def _handler(host, port):
    async def handle(creader, cwriter):
        try:
            treader, twriter = await asyncio.open_connection(host, port)
        except Exception:
            cwriter.close()
            return
        await asyncio.gather(_pipe(creader, twriter), _pipe(treader, cwriter))
    return handle


def parse_startup(body):
    """StartupMessage の本体（長さとプロトコル番号の後）を、dict にする。不正なもの、キーの重複は None。"""
    if not body.endswith(b"\0"):
        return None
    data = body[:-1]                      # 末尾の終端の NUL を除く
    if data:
        if not data.endswith(b"\0"):
            return None
        items = data.split(b"\0")[:-1]    # key\0value\0 の並び
    else:
        items = []
    if len(items) % 2 != 0:
        return None
    params = {}
    try:
        for i in range(0, len(items), 2):
            key, value = items[i].decode("utf-8"), items[i + 1].decode("utf-8")
            if not key or key in params:
                return None
            params[key] = value
    except UnicodeDecodeError:
        return None
    return params


def _pg_handler(host, port, allowed_user, allowed_databases=None):
    async def handle(creader, cwriter):
        try:
            for _ in range(PG_MAX_PRELUDE + 1):
                head = await asyncio.wait_for(creader.readexactly(8), PG_TIMEOUT)
                length, code = struct.unpack("!II", head)
                if length < 8 or length > PG_MAX_STARTUP:
                    return
                body = await asyncio.wait_for(creader.readexactly(length - 8), PG_TIMEOUT)
                if code in (PG_SSL_REQUEST, PG_GSSENC_REQUEST):
                    cwriter.write(b"N")          # 暗号化は使わない（user を調べるため）
                    await cwriter.drain()
                    continue
                if code == PG_CANCEL_REQUEST:    # 認証なしの問い合わせ中止要求。そのまま転送して閉じる
                    treader, twriter = await asyncio.open_connection(host, port)
                    twriter.write(head + body)
                    await twriter.drain()
                    twriter.close()
                    return
                if code != PG_PROTOCOL_V3:
                    return
                params = parse_startup(body)
                if params is None or params.get("user") != allowed_user:
                    return
                if allowed_databases is not None and params.get("database") not in allowed_databases:
                    return
                break
            else:
                return
            treader, twriter = await asyncio.open_connection(host, port)
            twriter.write(head + body)
            await twriter.drain()
            await asyncio.gather(_pipe(creader, twriter), _pipe(treader, cwriter))
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, OSError):
            pass
        finally:
            try:
                cwriter.close()
            except Exception:
                pass
    return handle


async def start_relays(specs, pg_user=None, pg_databases=None):
    """specs: ['/path.sock=HOST:PORT', 'pg:/path.sock=HOST:PORT', ...]。起動済みのサーバーのリストを返す。

    pg_databases が None でなければ、pg: の中継は、その DB（database の指定があるもの）だけ通す。
    """
    allowed_dbs = None if pg_databases is None else frozenset(pg_databases)
    servers = []
    for spec in specs:
        is_pg = spec.startswith("pg:")
        path, sep, target = (spec[3:] if is_pg else spec).partition("=")
        host, colon, port = target.rpartition(":")
        if not sep or not path or not colon or not host:
            raise ValueError(f"[pg:]/path/to.sock=HOST:PORT の形式で指定してください: {spec}")
        if is_pg and not pg_user:
            raise ValueError(f"pg: の spec には --pg-user が必要です: {spec}")
        handler = _pg_handler(host, int(port), pg_user, allowed_dbs) if is_pg else _handler(host, int(port))
        if path.startswith("tcp:"):      # sbxd: 内部ネットワークの中の TCP で待ち受ける（unix ソケットはコンテナの間で共有しにくい）
            listen_host, _, listen_port = path[4:].rpartition(":")
            if not listen_host or not listen_port.isdigit():
                raise ValueError(f"tcp:HOST:PORT の形式で指定してください: {spec}")
            servers.append(await asyncio.start_server(handler, listen_host, int(listen_port)))
            continue
        if os.path.exists(path):
            os.unlink(path)
        server = await asyncio.start_unix_server(handler, path)
        os.chmod(path, 0o600)
        servers.append(server)
    return servers


async def _main(specs, pg_user, pg_databases):
    servers = await start_relays(specs, pg_user, pg_databases)
    await asyncio.gather(*(s.serve_forever() for s in servers))


def main():
    argv = sys.argv[1:]
    pg_user, pg_databases = None, None
    while len(argv) >= 2 and argv[0] in ("--pg-user", "--pg-database"):
        if argv[0] == "--pg-user":
            pg_user = argv[1]
        else:
            pg_databases = [*(pg_databases or []), argv[1]]
        argv = argv[2:]
    if not argv:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    try:
        asyncio.run(_main(argv, pg_user, pg_databases))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
