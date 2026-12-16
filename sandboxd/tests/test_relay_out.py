import asyncio
import os
import stat
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import relay_out  # noqa: E402


async def _start_echo():
    async def handle(reader, writer):
        try:
            while data := await reader.read(4096):
                writer.write(data)
                await writer.drain()
        finally:
            writer.close()
    return await asyncio.start_server(handle, "127.0.0.1", 0)


def _port_of(server):
    return server.sockets[0].getsockname()[1]




def _stray(data):
    """テストの外のプロセスが、OS が選んだ空きポートに、たまたまつないできたもの（HTTP の要求など）。偽の上流では数えない。"""
    return data.startswith((b"GET ", b"HEAD ", b"POST ", b"PUT ", b"OPTIONS ", b"CONNECT "))


def _startup(**params):
    body = b"".join(k.encode() + b"\0" + v.encode() + b"\0" for k, v in params.items()) + b"\0"
    return struct.pack("!II", 8 + len(body), 196608) + body


def _raw_startup(pairs):
    """キーの重複など、dict では作れない StartupMessage。"""
    body = b"".join(k.encode() + b"\0" + v.encode() + b"\0" for k, v in pairs) + b"\0"
    return struct.pack("!II", 8 + len(body), 196608) + body


class PgFilterTest(unittest.IsolatedAsyncioTestCase):
    """PostgreSQL 用の中継が、許可したロール以外を、上流に接続する前に切ることを検証する。"""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = os.path.join(self.tmp.name, "pg.sock")
        self.connections = 0
        self.received = []

        async def fake_pg(reader, writer):
            data = await reader.read(4096)
            if _stray(data):
                writer.close()
                return
            self.connections += 1
            self.received.append(data)
            writer.write(b"R-ok")
            await writer.drain()
            writer.close()

        self.upstream = await asyncio.start_server(fake_pg, "127.0.0.1", 0)
        self.servers = [self.upstream]
        port = _port_of(self.upstream)
        self.servers += await relay_out.start_relays([f"pg:{self.sock}=127.0.0.1:{port}"], pg_user="sbx")

    async def asyncTearDown(self):
        for s in self.servers:
            s.close()
            await s.wait_closed()
        self.tmp.cleanup()

    async def _send(self, *chunks, read=4):
        reader, writer = await asyncio.open_unix_connection(self.sock)
        for c in chunks:
            writer.write(c)
            await writer.drain()
        data = await asyncio.wait_for(reader.read(read), 5)
        writer.close()
        return data

    async def test_allowed_role_reaches_upstream_with_the_exact_startup_message(self):
        msg = _startup(user="sbx", database="test_db91")
        self.assertEqual(await self._send(msg), b"R-ok")
        self.assertEqual(self.received, [msg])

    async def test_ssl_request_is_declined_and_the_following_startup_is_checked(self):
        ssl_request = struct.pack("!II", 8, 80877103)
        msg = _startup(user="sbx")
        reader, writer = await asyncio.open_unix_connection(self.sock)
        writer.write(ssl_request)
        await writer.drain()
        self.assertEqual(await asyncio.wait_for(reader.readexactly(1), 5), b"N")
        writer.write(msg)
        await writer.drain()
        self.assertEqual(await asyncio.wait_for(reader.read(4), 5), b"R-ok")
        writer.close()
        self.assertEqual(self.received, [msg])          # SSLRequest は上流に渡らない

    async def test_other_roles_are_cut_before_reaching_upstream(self):
        self.assertEqual(await self._send(_startup(user="postgres")), b"")
        self.assertEqual(await self._send(_startup(user="SBX")), b"")
        self.assertEqual(await self._send(_startup(database="x")), b"")       # user なし
        self.assertEqual(self.connections, 0)

    async def test_duplicate_keys_are_rejected(self):
        self.assertEqual(await self._send(_raw_startup([("user", "sbx"), ("user", "postgres")])), b"")
        self.assertEqual(await self._send(_raw_startup([("user", "postgres"), ("user", "sbx")])), b"")
        self.assertEqual(self.connections, 0)

    async def test_other_protocol_versions_and_oversized_messages_are_rejected(self):
        old = struct.pack("!II", 16, 131072) + b"\0" * 8                      # プロトコル 2.0
        huge = struct.pack("!II", 20000, 196608) + b"\0" * 8
        self.assertEqual(await self._send(old), b"")
        self.assertEqual(await self._send(huge), b"")
        self.assertEqual(self.connections, 0)

    async def test_too_many_preludes_are_rejected(self):
        ssl_request = struct.pack("!II", 8, 80877103)
        reader, writer = await asyncio.open_unix_connection(self.sock)
        for _ in range(4):
            writer.write(ssl_request)
        await writer.drain()
        data = await asyncio.wait_for(reader.read(100), 5)
        self.assertEqual(data.count(b"N"), 4)
        self.assertEqual(await asyncio.wait_for(reader.read(100), 5), b"")
        writer.close()
        self.assertEqual(self.connections, 0)

    async def test_connection_closed_before_startup_does_not_reach_upstream(self):
        reader, writer = await asyncio.open_unix_connection(self.sock)
        writer.close()
        await writer.wait_closed()
        await asyncio.sleep(0.2)
        self.assertEqual(self.connections, 0)

    async def test_cancel_request_is_forwarded(self):
        cancel = struct.pack("!IIII", 16, 80877102, 1234, 5678)
        reader, writer = await asyncio.open_unix_connection(self.sock)
        writer.write(cancel)
        await writer.drain()
        await asyncio.sleep(0.3)
        writer.close()
        self.assertEqual(self.received, [cancel])

    async def test_pg_spec_requires_a_role(self):
        with self.assertRaises(ValueError):
            await relay_out.start_relays([f"pg:{self.sock}2=127.0.0.1:5432"])


class PgDatabaseFilterTest(unittest.IsolatedAsyncioTestCase):
    """許可した DB 以外への接続も、上流に届く前に切ることを検証する。"""

    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sock = os.path.join(self.tmp.name, "pg.sock")
        self.received = []

        async def fake_pg(reader, writer):
            data = await reader.read(4096)
            if _stray(data):
                writer.close()
                return
            self.received.append(data)
            writer.write(b"R-ok")
            await writer.drain()
            writer.close()

        self.upstream = await asyncio.start_server(fake_pg, "127.0.0.1", 0)
        self.servers = [self.upstream] + await relay_out.start_relays(
            [f"pg:{self.sock}=127.0.0.1:{_port_of(self.upstream)}"], pg_user="sbx",
            pg_databases=["test_db91", "postgres"])

    async def asyncTearDown(self):
        for s in self.servers:
            s.close()
            await s.wait_closed()
        self.tmp.cleanup()

    async def _send(self, data):
        reader, writer = await asyncio.open_unix_connection(self.sock)
        writer.write(data)
        await writer.drain()
        try:
            return await asyncio.wait_for(reader.read(4), 5)
        finally:
            writer.close()

    async def test_allowed_databases_pass(self):
        for db in ("test_db91", "postgres"):
            self.assertEqual(await self._send(_startup(user="sbx", database=db)), b"R-ok", db)
        self.assertEqual(len(self.received), 2)

    async def test_other_databases_and_missing_database_are_cut(self):
        for params in ({"user": "sbx", "database": "development_db"},
                       {"user": "sbx", "database": "test_db2"},
                       {"user": "sbx", "database": "TEST_DB91"},
                       {"user": "sbx"}):
            self.assertEqual(await self._send(_startup(**params)), b"", params)
        self.assertEqual(self.received, [])


class ParseStartupTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(relay_out.parse_startup(b"user\0sbx\0database\0d\0\0"), {"user": "sbx", "database": "d"})

    def test_invalid(self):
        for body in (b"user\0sbx\0database\0d", b"", b"user\0sbx\0x\0\0", b"\0\0",
                     b"user\0sbx\0user\0sbx\0\0", b"user\0\xff\0\0"):
            self.assertIsNone(relay_out.parse_startup(body), body)


class TcpListenTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.upstream_data = []

        async def fake_pg(reader, writer):
            data = await reader.read(4096)
            if _stray(data):
                writer.close()
                return
            self.upstream_data.append(data)
            writer.write(b"R-ok")
            await writer.drain()
            writer.close()

        self.upstream = await asyncio.start_server(fake_pg, "127.0.0.1", 0)
        port = _port_of(self.upstream)
        self.servers = [self.upstream] + await relay_out.start_relays(
            [f"pg:tcp:127.0.0.1:0=127.0.0.1:{port}", f"tcp:127.0.0.1:0=127.0.0.1:{port}"], pg_user="sbx",
            pg_databases=["test_db91"])

    async def asyncTearDown(self):
        for s in self.servers:
            s.close()
            await s.wait_closed()

    async def _send(self, server, data):
        reader, writer = await asyncio.open_connection("127.0.0.1", _port_of(server))
        writer.write(data)
        await writer.drain()
        try:
            return await asyncio.wait_for(reader.read(4), 5)
        finally:
            writer.close()

    async def test_pg_over_tcp_is_filtered(self):
        pg = self.servers[1]
        self.assertEqual(await self._send(pg, _startup(user="sbx", database="test_db91")), b"R-ok")
        self.assertEqual(await self._send(pg, _startup(user="postgres", database="test_db91")), b"")
        self.assertEqual(await self._send(pg, _startup(user="sbx", database="other")), b"")
        self.assertEqual(len(self.upstream_data), 1)

    async def test_plain_tcp_passes_through(self):
        self.assertEqual(await self._send(self.servers[2], b"hello"), b"R-ok")

    async def test_bad_tcp_spec(self):
        for spec in ("tcp:nohostport=127.0.0.1:1", "tcp::80=127.0.0.1:1"):
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                await relay_out.start_relays([spec])


if __name__ == "__main__":
    unittest.main()
