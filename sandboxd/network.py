"""内部ネットワークと、許可リスト付きプロキシのコンテナ。

サンドボックスは `--internal` のネットワークにだけつなぐ（直接の外向き通信はできない）。
外へ出る通信は、同じネットワークと外向きのネットワークの両方につながるプロキシのコンテナだけが通す。
"""
import secrets
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from .config import SbxdError
from .cleanup import owner_label_args
from .database import relay_name

PROXY_PORT = 3128
PROXY_SRC = Path(__file__).resolve().parent / "egress_proxy.py"
LABEL = "sbxd.session"
MODES = ("log", "enforce")


@dataclass
class Net:
    session: str
    network: str
    proxy: str


def new_session():
    return secrets.token_hex(4)


def names(session):
    return f"sbxd-{session}", f"sbxd-proxy-{session}"


def box_name(session):
    return f"sbxd-box-{session}"


def config_dir(environ=None, home=None):
    import os
    environ = os.environ if environ is None else environ
    return Path(environ.get("SBXD_CONFIG_DIR") or Path(home or Path.home()) / ".config/sbxd")


def ensure_allowlist(directory, legacy):
    """許可リストのパス。なければ、sbx の許可リスト（legacy）を、初回だけコピーする。どちらもなければ SbxdError。"""
    path = Path(directory) / "allowlist.txt"
    if path.is_file():
        return path
    if Path(legacy).is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(legacy, path)
        return path
    raise SbxdError(f"{path}: 許可リストがありません。作ってください（1行1ホスト。書式は sandboxd/egress_proxy.py の説明）")


def network_create_args(net):
    return ["network", "create", "--internal", "--label", f"{LABEL}={net.session}", *owner_label_args(), net.network]


def proxy_run_args(net, image, mode, allowlist, uid, gid):
    if mode not in MODES:
        raise SbxdError(f"--mode は {' か '.join(MODES)} にしてください")
    return ["run", "--detach", "--init", "--name", net.proxy, "--network", net.network,
            "--label", f"{LABEL}={net.session}", *owner_label_args(),
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only",
            "--pids-limit", "256", "--user", f"{uid}:{gid}", "--tmpfs", "/tmp",
            "-v", f"{PROXY_SRC}:/opt/sbxd/egress_proxy.py:ro",
            "-v", f"{allowlist}:/etc/sbxd/allowlist.txt:ro",
            image, "python3", "/opt/sbxd/egress_proxy.py", "--listen", f"tcp:0.0.0.0:{PROXY_PORT}",
            "--mode", mode, "--allow", "/etc/sbxd/allowlist.txt", "--log", "-"]


def proxy_connect_args(net):
    return ["network", "connect", "bridge", net.proxy]      # 外向きの経路（内部ネットワークには、外向きがない）


def sandbox_args(net):
    """サンドボックスの docker run の引数（ネットワークとプロキシの環境変数）。"""
    url = f"http://{net.proxy}:{PROXY_PORT}"
    return ["--network", net.network, "--name", box_name(net.session), "--label", f"{LABEL}={net.session}",
            *owner_label_args(),
            "--env", f"HTTPS_PROXY={url}", "--env", f"https_proxy={url}",
            "--env", f"HTTP_PROXY={url}", "--env", f"http_proxy={url}",
            "--env", "NO_PROXY=localhost,127.0.0.1", "--env", "no_proxy=localhost,127.0.0.1"]


def _docker(*args, check=True):
    r = subprocess.run(["docker", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise SbxdError(f"docker {' '.join(args[:2])} が失敗しました: {r.stderr.strip()}")
    return r


def wait_ready(net, timeout=15):
    probe = f"import socket;socket.create_connection(('127.0.0.1',{PROXY_PORT}),2)"
    end = time.time() + timeout
    while time.time() < end:
        if _docker("exec", net.proxy, "python3", "-c", probe, check=False).returncode == 0:
            return
        time.sleep(0.3)
    raise SbxdError("プロキシのコンテナが起動しませんでした")


def wait_relay_ready(session, port, timeout=15):
    probe = f"import socket;socket.create_connection(('127.0.0.1',{port}),2)"
    end = time.time() + timeout
    while time.time() < end:
        if _docker("exec", relay_name(session), "python3", "-c", probe, check=False).returncode == 0:
            return
        time.sleep(0.3)
    raise SbxdError("DB の中継のコンテナが起動しませんでした")


def start(session, image, mode, allowlist, uid, gid, db_relay=None, relay_port=5432):
    """内部ネットワークとプロキシ（と、db_relay があれば DB の中継）のコンテナを起動する。"""
    net = Net(session, *names(session))
    try:
        _docker(*network_create_args(net))
        _docker(*proxy_run_args(net, image, mode, allowlist, uid, gid))
        _docker(*proxy_connect_args(net))
        wait_ready(net)
        if db_relay:
            _docker(*db_relay)
            _docker("network", "connect", "bridge", relay_name(session))     # ホストへの経路
            wait_relay_ready(session, relay_port)
    except BaseException:
        stop(net)
        raise
    return net


def gateway(net):
    """内部ネットワークのゲートウェイ IP（ホストの側。コンテナから、ホストのプロセスに届く唯一のアドレス）。"""
    r = _docker("network", "inspect", net.network, "--format", "{{(index .IPAM.Config 0).Gateway}}")
    ip = r.stdout.strip()
    if not ip:
        raise SbxdError(f"{net.network}: ゲートウェイの IP が分かりません")
    return ip


def save_log(net, path):
    """プロキシの記録（許可リストの洗い出しなどに使う）を、ファイルへ追記する。"""
    r = _docker("logs", net.proxy, check=False)
    text = (r.stdout or "") + (r.stderr or "")
    if text.strip():
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def stop_commands(net):
    """後始末の docker のコマンド（サンドボックス、プロキシ、DB の中継のコンテナと、ネットワーク）。"""
    return [["docker", "rm", "--force", box_name(net.session), net.proxy, relay_name(net.session)],
            ["docker", "network", "rm", net.network]]


def stop(net, detach=False):
    """コンテナとネットワークを消す（なくてもエラーにしない）。

    detach: シグナルで終わるとき。herdr などは、ペインを閉じるときに、プロセスグループごと終わらせるので、
    後始末を、別のセッションのプロセスに任せて、待たない（このプロセスが途中で終わらされても、後始末は続く）。
    """
    commands = stop_commands(net)
    if detach:
        script = " ; ".join(" ".join(c) for c in commands)
        subprocess.Popen(["sh", "-c", script], start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return
    for c in commands:
        subprocess.run(c, capture_output=True)
