import asyncio
import json
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import egress_proxy  # noqa: E402


class HostAllowedTest(unittest.TestCase):
    def test_exact_match_is_case_insensitive(self):
        rules = ["runtime.us-east-1.kiro.dev"]
        self.assertTrue(egress_proxy.host_allowed("runtime.us-east-1.kiro.dev", rules))
        self.assertTrue(egress_proxy.host_allowed("RUNTIME.us-east-1.kiro.dev", rules))
        self.assertFalse(egress_proxy.host_allowed("other.us-east-1.kiro.dev", rules))

    def test_wildcard_matches_subdomains_only(self):
        rules = ["*.example.com"]
        self.assertTrue(egress_proxy.host_allowed("a.example.com", rules))
        self.assertTrue(egress_proxy.host_allowed("a.b.example.com", rules))
        self.assertFalse(egress_proxy.host_allowed("example.com", rules))
        self.assertFalse(egress_proxy.host_allowed("evilexample.com", rules))
        self.assertFalse(egress_proxy.host_allowed("example.com.evil.net", rules))

    def test_trailing_dot_is_ignored(self):
        self.assertTrue(egress_proxy.host_allowed("a.example.com.", ["*.example.com"]))

    def test_empty_rules_deny_everything(self):
        self.assertFalse(egress_proxy.host_allowed("example.com", []))


class PinnedDecideTest(unittest.TestCase):
    RULES = ["example.com", "203.0.113.5:3012"]

    def test_unpinned_rule_allows_only_allow_ports(self):
        self.assertEqual(egress_proxy.decide("enforce", "example.com", 443, self.RULES, (443,)), (True, "allow"))
        self.assertEqual(egress_proxy.decide("enforce", "example.com", 3012, self.RULES, (443,)), (False, "deny"))

    def test_pinned_rule_allows_only_that_port(self):
        self.assertEqual(egress_proxy.decide("enforce", "203.0.113.5", 3012, self.RULES, (443,)), (True, "allow"))
        self.assertEqual(egress_proxy.decide("enforce", "203.0.113.5", 443, self.RULES, (443,)), (False, "deny"))
        self.assertEqual(egress_proxy.decide("enforce", "203.0.113.6", 3012, self.RULES, (443,)), (False, "deny"))

    def test_http_requires_pinned_rule(self):
        self.assertEqual(egress_proxy.decide_http("enforce", "203.0.113.5", 3012, self.RULES), (True, "allow"))
        self.assertEqual(egress_proxy.decide_http("enforce", "example.com", 80, self.RULES), (False, "deny"))
        self.assertEqual(egress_proxy.decide_http("log", "x.test", 80, []), (True, "log"))


class LoadAllowTest(unittest.TestCase):
    def test_comments_blank_lines_and_case(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "allow.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write("# コメント\n\nExample.COM   # 行末のコメント\n*.Foo.dev\n")
            self.assertEqual(egress_proxy.load_allow(path), ["example.com", "*.foo.dev"])

    def test_missing_file_or_empty_path_is_empty(self):
        self.assertEqual(egress_proxy.load_allow("/nonexistent/allow.txt"), [])
        self.assertEqual(egress_proxy.load_allow(""), [])


class ParseConnectTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(egress_proxy.parse_connect(b"CONNECT example.com:443 HTTP/1.1\r\n"), ("example.com", 443))
        self.assertEqual(egress_proxy.parse_connect(b"connect example.com:8443 HTTP/1.1\r\n"), ("example.com", 8443))

    def test_invalid(self):
        self.assertIsNone(egress_proxy.parse_connect(b"GET http://example.com/ HTTP/1.1\r\n"))
        self.assertIsNone(egress_proxy.parse_connect(b"CONNECT example.com HTTP/1.1\r\n"))
        self.assertIsNone(egress_proxy.parse_connect(b"CONNECT example.com:abc HTTP/1.1\r\n"))
        self.assertIsNone(egress_proxy.parse_connect(b""))


class DecideTest(unittest.TestCase):
    def test_log_mode_passes_everything(self):
        self.assertEqual(egress_proxy.decide("log", "x.test", 80, [], (443,)), (True, "log"))

    def test_enforce_mode(self):
        rules = ["a.test"]
        self.assertEqual(egress_proxy.decide("enforce", "a.test", 443, rules, (443,)), (True, "allow"))
        self.assertEqual(egress_proxy.decide("enforce", "b.test", 443, rules, (443,)), (False, "deny"))
        self.assertEqual(egress_proxy.decide("enforce", "a.test", 80, rules, (443,)), (False, "deny"))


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


class ProxyIntegrationTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.allow = os.path.join(self.tmp.name, "allow.txt")
        self.log_path = os.path.join(self.tmp.name, "proxy.log")
        self.log_file = open(self.log_path, "a", encoding="utf-8")
        self.echo = await _start_echo()
        self.echo_port = _port_of(self.echo)
        self.servers = [self.echo]
        self.proxy_ports = set()

    async def asyncTearDown(self):
        for s in self.servers:
            s.close()
            await s.wait_closed()
        self.log_file.close()
        self.tmp.cleanup()

    async def _start_proxy(self, mode, allow_ports=None, listen="tcp:127.0.0.1:0"):
        server = await egress_proxy.serve(listen, mode, self.allow, self.log_file, allow_ports or (self.echo_port,))
        self.servers.append(server)
        if listen.startswith("tcp:"):
            self.proxy_ports.add(_port_of(server))
        return server

    async def _request(self, port, raw):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.write(raw)
        await writer.drain()
        status = await asyncio.wait_for(reader.readline(), 5)
        await asyncio.wait_for(reader.readline(), 5)  # 空行
        return status, reader, writer

    def _connect(self, port):
        return f"CONNECT 127.0.0.1:{port} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()

    def _records(self):
        """記録のうち、テストが送ったもの。プロキシ自身のポートあての要求は除く（テストの外のプロセスが、OS が選んだ
        空きポートに、たまたまつないでくることがあるため。例: GET / HTTP/1.1 Host: 127.0.0.1:<プロキシのポート>）。"""
        with open(self.log_path, encoding="utf-8") as f:
            recs = [json.loads(line) for line in f if line.strip()]
        return [r for r in recs if not (r.get("host") == "127.0.0.1" and r.get("port") in self.proxy_ports)]

    async def _echo_through(self, reader, writer):
        writer.write(b"ping")
        await writer.drain()
        self.assertEqual(await asyncio.wait_for(reader.readexactly(4), 5), b"ping")
        writer.close()

    async def test_enforce_allows_listed_host(self):
        with open(self.allow, "w", encoding="utf-8") as f:
            f.write("127.0.0.1\n")
        port = _port_of(await self._start_proxy("enforce"))
        status, reader, writer = await self._request(port, self._connect(self.echo_port))
        self.assertTrue(status.startswith(b"HTTP/1.1 200"))
        await self._echo_through(reader, writer)
        self.assertEqual([r["decision"] for r in self._records()], ["allow"])

    async def test_enforce_denies_unlisted_host_and_logs_it(self):
        port = _port_of(await self._start_proxy("enforce"))
        status, _, writer = await self._request(port, self._connect(self.echo_port))
        writer.close()
        self.assertTrue(status.startswith(b"HTTP/1.1 403"))
        rec = self._records()[0]
        self.assertEqual((rec["decision"], rec["host"], rec["port"]), ("deny", "127.0.0.1", self.echo_port))

    async def test_enforce_denies_port_outside_allowed_ports(self):
        with open(self.allow, "w", encoding="utf-8") as f:
            f.write("127.0.0.1\n")
        port = _port_of(await self._start_proxy("enforce", allow_ports=(1,)))
        status, _, writer = await self._request(port, self._connect(self.echo_port))
        writer.close()
        self.assertTrue(status.startswith(b"HTTP/1.1 403"))

    async def test_log_mode_passes_unlisted_host(self):
        port = _port_of(await self._start_proxy("log"))
        status, reader, writer = await self._request(port, self._connect(self.echo_port))
        self.assertTrue(status.startswith(b"HTTP/1.1 200"))
        await self._echo_through(reader, writer)
        self.assertEqual([r["decision"] for r in self._records()], ["log"])

    async def test_non_connect_request_is_rejected(self):
        port = _port_of(await self._start_proxy("enforce"))
        status, _, writer = await self._request(port, b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")
        writer.close()
        self.assertTrue(status.startswith(b"HTTP/1.1 403"))
        self.assertEqual(self._records()[0]["host"], "example.com")

    async def _http_get(self, proxy_port):
        raw = (f"GET http://127.0.0.1:{self.http_port}/a/b?x=1 HTTP/1.1\r\nHost: 127.0.0.1:{self.http_port}\r\n"
               "Proxy-Connection: keep-alive\r\nConnection: keep-alive\r\nX-Test: 1\r\n\r\n").encode()
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        writer.write(raw)
        await writer.drain()
        data = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        return data

    async def _start_http_origin(self):
        async def handle(reader, writer):
            head = b""
            while not head.endswith(b"\r\n\r\n"):
                head += await reader.readline()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % len(head) + head)
            await writer.drain()
            writer.close()
        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        self.servers.append(server)
        self.http_port = _port_of(server)

    async def test_http_forwarded_to_pinned_host_port(self):
        await self._start_http_origin()
        with open(self.allow, "w", encoding="utf-8") as f:
            f.write(f"127.0.0.1:{self.http_port}\n")
        data = await self._http_get(_port_of(await self._start_proxy("enforce")))
        self.assertTrue(data.startswith(b"HTTP/1.1 200"))
        body = data.split(b"\r\n\r\n", 1)[1]
        self.assertTrue(body.startswith(b"GET /a/b?x=1 HTTP/1.1\r\n"))
        self.assertIn(b"X-Test: 1\r\n", body)
        self.assertIn(b"Connection: close\r\n", body)
        self.assertNotIn(b"Proxy-Connection", body)
        self.assertNotIn(b"keep-alive", body)
        self.assertEqual(self._records()[0]["decision"], "allow")

    async def test_http_denied_for_unpinned_host(self):
        await self._start_http_origin()
        with open(self.allow, "w", encoding="utf-8") as f:
            f.write("127.0.0.1\n")
        data = await self._http_get(_port_of(await self._start_proxy("enforce")))
        self.assertTrue(data.startswith(b"HTTP/1.1 403"))
        self.assertEqual(self._records()[0]["decision"], "deny")

    async def test_http_denied_for_other_port(self):
        await self._start_http_origin()
        with open(self.allow, "w", encoding="utf-8") as f:
            f.write(f"127.0.0.1:{self.http_port + 1}\n")
        data = await self._http_get(_port_of(await self._start_proxy("enforce")))
        self.assertTrue(data.startswith(b"HTTP/1.1 403"))

    async def test_connection_closed_without_request_is_not_logged(self):
        port = _port_of(await self._start_proxy("enforce"))
        _, writer = await asyncio.open_connection("127.0.0.1", port)
        writer.close()
        await writer.wait_closed()
        await asyncio.sleep(0.2)
        self.assertEqual(self._records(), [])

    async def test_allow_file_is_reread_on_every_request(self):
        port = _port_of(await self._start_proxy("enforce"))
        status, _, writer = await self._request(port, self._connect(self.echo_port))
        writer.close()
        self.assertTrue(status.startswith(b"HTTP/1.1 403"))
        with open(self.allow, "w", encoding="utf-8") as f:
            f.write("127.0.0.1\n")
        status, reader, writer = await self._request(port, self._connect(self.echo_port))
        self.assertTrue(status.startswith(b"HTTP/1.1 200"))
        await self._echo_through(reader, writer)

    async def test_unreachable_upstream_returns_502(self):
        probe = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
        closed_port = _port_of(probe)
        probe.close()
        await probe.wait_closed()
        with open(self.allow, "w", encoding="utf-8") as f:
            f.write("127.0.0.1\n")
        port = _port_of(await self._start_proxy("enforce", allow_ports=(closed_port,)))
        status, _, writer = await self._request(port, self._connect(closed_port))
        writer.close()
        self.assertTrue(status.startswith(b"HTTP/1.1 502"))
        self.assertEqual(self._records()[0]["decision"], "error")

    async def test_unix_socket_listener_has_owner_only_permissions(self):
        sock = os.path.join(self.tmp.name, "proxy.sock")
        await self._start_proxy("log", listen=f"unix:{sock}")
        self.assertEqual(stat.S_IMODE(os.stat(sock).st_mode), 0o600)
        reader, writer = await asyncio.open_unix_connection(sock)
        writer.write(self._connect(self.echo_port))
        await writer.drain()
        status = await asyncio.wait_for(reader.readline(), 5)
        await asyncio.wait_for(reader.readline(), 5)
        self.assertTrue(status.startswith(b"HTTP/1.1 200"))
        await self._echo_through(reader, writer)

    async def test_invalid_listen_spec_is_rejected(self):
        with self.assertRaises(ValueError):
            await egress_proxy.serve("bogus", "log", self.allow, self.log_file)


if __name__ == "__main__":
    unittest.main()
