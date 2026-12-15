#!/usr/bin/env python3
"""許可リスト付きの HTTPS(CONNECT) プロキシ。標準ライブラリのみ。

サンドボックス（内部ネットワークだけにつながる）から外へ出る通信は、このプロキシのコンテナだけを通す。
（sbx の sandbox/egress_proxy.py の複製。sbxd は sbx のコードに依存しない。）

- CONNECT だけを扱う。平文 HTTP などは 403 で拒否する。
- --mode log     : すべて通し、通信先を記録する（許可リストの洗い出し用）。
- --mode enforce : 許可リストにないホスト、または許可ポート以外は 403 で拒否し、記録する。
- 許可リストはリクエストのたびに読み直す（編集がすぐ効く）。
- 名前解決はこのプロキシが行う（サンドボックスからは DNS を使えない）。

許可リストの書式（1行1項目。# 以降はコメント）:
    runtime.us-east-1.kiro.dev     # 完全一致
    *.example.com                  # 配下のホストのみ（example.com 自体は含まない）
    203.0.113.5:3012               # host:port 形式は、そのポートだけ許可（ポートなしの行は --allow-ports のみ）

ログは JSON Lines。キー: ts, decision(allow|deny|log|error), host, port, note

使い方:
    egress_proxy.py --listen unix:/run/user/1000/sbx/proxy.sock --mode enforce --allow allow.txt --log proxy.log
    egress_proxy.py --listen tcp:127.0.0.1:18080 --mode log
"""
import argparse
import asyncio
import json
import os
import sys
import time

DEFAULT_PORTS = (443,)
MAX_HEADER_LINES = 100
IO_TIMEOUT = 15


def load_allow(path):
    """許可リストを読む。ファイルがなければ空（enforce では全拒否）。"""
    if not path or not os.path.exists(path):
        return []
    rules = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split("#", 1)[0].strip().lower()
            if line:
                rules.append(line)
    return rules


def host_allowed(host, rules):
    host = host.lower().rstrip(".")
    for rule in rules:
        if rule.startswith("*."):
            if host.endswith(rule[1:]):
                return True
        elif host == rule:
            return True
    return False


def parse_connect(line):
    """'CONNECT host:port HTTP/1.1' を (host, port) にする。CONNECT 以外や不正な形式は None。"""
    parts = line.decode("latin-1").split()
    if len(parts) < 2 or parts[0].upper() != "CONNECT":
        return None
    host, sep, port = parts[1].rpartition(":")
    if not sep or not host:
        return None
    try:
        return host, int(port)
    except ValueError:
        return None


def decide(mode, host, port, rules, allow_ports):
    """(通すか, 記録する判定名) を返す。"""
    if mode == "log":
        return True, "log"
    suffix = f":{port}"
    pinned = [r[:-len(suffix)] for r in rules if r.endswith(suffix)]     # host:port 形式は、そのポートだけ許可する
    unpinned = [r for r in rules if not _has_port(r)]                    # ポートなしは、allow_ports（既定 443）だけ許可する
    if host_allowed(host, pinned) or (port in allow_ports and host_allowed(host, unpinned)):
        return True, "allow"
    return False, "deny"


def _has_port(rule):
    _, sep, tail = rule.rpartition(":")
    return bool(sep) and tail.isdigit()


class Recorder:
    def __init__(self, fileobj):
        self.f = fileobj

    def write(self, decision, host, port, note=""):
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "decision": decision,
               "host": host, "port": port, "note": note}
        self.f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.f.flush()


async def _pipe(reader, writer):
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


async def _reply(writer, status):
    writer.write(status + b"\r\n\r\n")
    await writer.drain()


def build_handler(mode, allow_path, recorder, allow_ports=DEFAULT_PORTS):
    async def handle(creader, cwriter):
        try:
            request_line = await asyncio.wait_for(creader.readline(), IO_TIMEOUT)
            if not request_line:  # 何も送らずに閉じた接続（起動待ちの疎通確認など）は記録しない
                return
            for _ in range(MAX_HEADER_LINES):  # ヘッダを読み捨てる
                header = await asyncio.wait_for(creader.readline(), IO_TIMEOUT)
                if header in (b"\r\n", b"\n", b""):
                    break
            target = parse_connect(request_line)
            if target is None:
                recorder.write("deny", "?", 0, "non-CONNECT")
                await _reply(cwriter, b"HTTP/1.1 403 Forbidden")
                return
            host, port = target
            ok, decision = decide(mode, host, port, load_allow(allow_path), allow_ports)
            if not ok:
                recorder.write(decision, host, port)
                await _reply(cwriter, b"HTTP/1.1 403 Forbidden")
                return
            try:
                rreader, rwriter = await asyncio.wait_for(asyncio.open_connection(host, port), IO_TIMEOUT)
            except Exception as e:
                recorder.write("error", host, port, repr(e))
                await _reply(cwriter, b"HTTP/1.1 502 Bad Gateway")
                return
            recorder.write(decision, host, port)
            await _reply(cwriter, b"HTTP/1.1 200 Connection Established")
            await asyncio.gather(_pipe(creader, rwriter), _pipe(rreader, cwriter))
        except Exception:
            pass
        finally:
            try:
                cwriter.close()
            except Exception:
                pass
    return handle


async def serve(listen, mode, allow_path, log_fileobj, allow_ports=DEFAULT_PORTS):
    """listen は 'tcp:HOST:PORT' か 'unix:/path'。起動済みの asyncio サーバーを返す。"""
    handler = build_handler(mode, allow_path, Recorder(log_fileobj), allow_ports)
    kind, _, addr = listen.partition(":")
    if kind == "tcp":
        host, _, port = addr.rpartition(":")
        return await asyncio.start_server(handler, host, int(port))
    if kind == "unix":
        if os.path.exists(addr):
            os.unlink(addr)
        server = await asyncio.start_unix_server(handler, addr)
        os.chmod(addr, 0o600)
        return server
    raise ValueError(f"--listen は tcp:HOST:PORT か unix:/path: {listen}")


async def _main(args):
    log_fileobj = sys.stderr if args.log == "-" else open(args.log, "a", encoding="utf-8")
    ports = tuple(int(p) for p in args.allow_ports.split(","))
    server = await serve(args.listen, args.mode, args.allow, log_fileobj, ports)
    async with server:
        await server.serve_forever()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--listen", required=True, help="tcp:HOST:PORT または unix:/path")
    ap.add_argument("--mode", choices=["log", "enforce"], default="enforce")
    ap.add_argument("--allow", default="", help="許可リストのファイル")
    ap.add_argument("--allow-ports", default="443", help="enforce で許可する宛先ポート（カンマ区切り）")
    ap.add_argument("--log", default="-", help="ログのファイル（- は標準エラー）")
    try:
        asyncio.run(_main(ap.parse_args()))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
