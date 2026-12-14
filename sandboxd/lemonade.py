"""クリップボードの中継（copy と paste だけ）。sbx の sandbox/lemonade_broker.py を、TCP で待ち受けるようにしたもの。

コンテナの中では、ホストの lemonade（WSL では Windows の exe）は動かない。中の lemonade（shims/lemonade）は、この中継に
頼み、ホストの sbxd のプロセスの中で、ホストの lemonade を実行する。できるのは copy と paste だけ（open などは受け付けない）。
ホストに lemonade がない（macOS など）ときは、bin/clipcopy と bin/clippaste が、ホストの pbcopy / pbpaste などを選んで実行する。

- 待ち受けは、そのセッションの内部ネットワークのゲートウェイ IP だけ（ほかのネットワークや、外からは届かない）。
- 要求には、セッションごとの合言葉（秘密の一時ファイルで、コンテナに渡す）が要る。同じホストのほかのプロセスが、
  ゲートウェイ IP に接続しても、使えない。
- sbxd のプロセスの中のスレッドで動く（sbxd が終われば、一緒に終わる。別のプロセスとして残らない）。

約束事（1回の接続で1つの操作）:
    要求: 合言葉 + b"\\n" + b"COPY\\n" + 本文（書き終えたら、書き込みを閉じる） / 合言葉 + b"\\n" + b"PASTE\\n"
    応答: b"OK\\n" + 本文（paste のとき） / b"ERR <理由>\\n"
"""
import hmac
import secrets
import socketserver
import subprocess
import threading
from pathlib import Path

MAX_BYTES = 10 * 1024 * 1024
TIMEOUT = 15
TOKEN_ENV = "SBXD_LEMONADE_TOKEN"        # コンテナの中の環境変数（秘密の一時ファイルから、起動ラッパーが設定する）
ADDRESS_FILE = "lemonade"                # run ディレクトリの中の、待ち受けのアドレス（秘密ではない）
REPO_BIN = Path(__file__).resolve().parents[1] / "bin"


def host_argv(lemonade, op):
    """ホストで実行するコマンド。lemonade があればそれ。なければ（macOS など）、bin/clipcopy と bin/clippaste
    （ホストの pbcopy / pbpaste などを選ぶラッパー）。"""
    if lemonade:
        return [lemonade, "copy"] if op == "COPY" else [lemonade, "paste"]
    return [str(REPO_BIN / ("clipcopy" if op == "COPY" else "clippaste"))]


def run_lemonade(lemonade, op, data=b""):
    """ホストのクリップボードで copy か paste をする。戻り値は (成功したか, 本文か理由)。lemonade が None なら、ラッパーを使う。"""
    argv = host_argv(lemonade, op)
    name = "lemonade " if lemonade else "クリップボードのコマンド"     # lemonade の後ろの空白は、既存の文言（「lemonade が…」）を保つため
    try:
        r = subprocess.run(argv, input=data, capture_output=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        hint = "（Windows 側の lemonade のサーバーを確かめてください）" if lemonade else ""
        return False, f"{name}が {TIMEOUT} 秒で応答しませんでした{hint}"
    except OSError as e:
        return False, f"{name}を実行できません: {e}"
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).decode("utf-8", "replace").strip().replace("\n", " ")[:300]
        return False, f"{name}が失敗しました（終了コード {r.returncode}）: {msg}"
    return True, r.stdout if op == "PASTE" else b""


def handle_request(raw, lemonade, token, runner=run_lemonade):
    """要求のバイト列を受け取り、応答のバイト列を返す。"""
    given, sep, rest = raw.partition(b"\n")
    if not sep or not hmac.compare_digest(given, token.encode()):
        return "ERR 合言葉が違います\n".encode()
    head, sep, body = rest.partition(b"\n")
    op = head.strip().decode("ascii", "replace")
    if not sep or op not in ("COPY", "PASTE"):
        return "ERR copy と paste だけを受け付けます\n".encode()
    if op == "PASTE" and body:
        return "ERR paste に本文は付けられません\n".encode()
    ok, out = runner(lemonade, op, body)
    if not ok:
        return b"ERR " + out.encode("utf-8", "replace") + b"\n"
    return b"OK\n" + out


class Broker:
    def __init__(self, host, lemonade, token=None, runner=run_lemonade):
        self.token = token or secrets.token_hex(16)
        broker = self

        class Handler(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(TIMEOUT)
                chunks, size = [], 0
                try:
                    while size <= MAX_BYTES + 64:
                        b = self.request.recv(65536)
                        if not b:
                            break
                        chunks.append(b)
                        size += len(b)
                except OSError:
                    return
                resp = ("ERR 本文が大きすぎます\n".encode() if size > MAX_BYTES + 64
                        else handle_request(b"".join(chunks), lemonade, broker.token, runner))
                try:
                    self.request.sendall(resp)
                except OSError:
                    pass

        class Server(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = True

        self.server = Server((host, 0), Handler)
        self.address = f"{host}:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
