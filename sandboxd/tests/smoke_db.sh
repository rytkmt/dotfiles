#!/bin/bash
# 煙テスト: DB と Redis の中継。
#  1. 疑似の上流（ホスト側の 172.17.0.1 で待ち受ける）に対して、中継が、専用ロールとスロットの DB だけを通すこと、
#     設定ファイルの資格情報が差し替わること（元のファイルは変わらない）、終了後にコンテナが残らないこと。
#  2. SMOKE_REAL_DB=1 のとき（ホストの PostgreSQL と Redis が、docker のゲートウェイで待ち受けている必要がある）、
#     実際の DB へ psql でつなぎ、RX1_WORKTREE があれば、その DB つきの rspec を実行する。
# ダミーの資格情報だけを使う（1 では、実際の資格情報を使わない）。
set -eu
. "$(dirname "$0")/lib.sh"
sbxd_baseline
root="$(cd "$(dirname "$0")/../.." && pwd)"
sbxd="$root/bin/sbxd"
gw="$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}')"

tmp="$(mktemp -d)"
cleanup() {
  sbxd_stop_bg "${pid:-}"                    # 途中で失敗しても、裏の sbxd を止めてから消す
  [ -n "${fake_pid:-}" ] && kill "$fake_pid" 2>/dev/null || true
  rm -rf "$tmp"
}
trap cleanup EXIT
mkdir -p "$tmp/wt/config/settings" "$tmp/conf" "$tmp/state" "$tmp/data" "$tmp/run"
chmod 700 "$tmp/run"
printf 'rubygems.org\n' > "$tmp/conf/allowlist.txt"
printf 'db:\n  host: 127.0.0.1\n  user: postgres\n  password: hostsuper\n' > "$tmp/wt/config/settings/test.local.yml"
printf 'user = "sbx"\npassword = "dummy-db-password"\n' > "$tmp/db.toml"
chmod 600 "$tmp/db.toml"
cat > "$tmp/config.toml" <<TOML
[db]
pg_port = 15432
redis_port = 16379
settings_files = ["config/settings/test.local.yml"]
TOML
export SBXD_CONFIG_DIR="$tmp/conf" SBXD_CONFIG="$tmp/config.toml" SBXD_DB_CREDENTIALS="$tmp/db.toml"
export XDG_STATE_HOME="$tmp/state" XDG_DATA_HOME="$tmp/data" XDG_RUNTIME_DIR="$tmp/run" GIT_CONFIG_GLOBAL=/dev/null

# 疑似の上流: 受け取ったものを記録して、R-ok を返す
cat > "$tmp/fake.py" <<PY
import asyncio, sys
log = open(sys.argv[1], "ab", buffering=0)
async def handle(r, w):
    data = await r.read(4096)
    log.write(data[:64].replace(b"\0", b" ") + b"\n")
    w.write(b"R-ok"); await w.drain(); w.close()
async def main():
    servers = [await asyncio.start_server(handle, "$gw", int(p)) for p in (15432, 16379)]
    await asyncio.gather(*(s.serve_forever() for s in servers))
asyncio.run(main())
PY
python3 "$tmp/fake.py" "$tmp/upstream.log" &
fake_pid=$!
sleep 1

probe='
import socket, struct, sys
def startup(**kw):
    body = b"".join(k.encode() + b"\0" + v.encode() + b"\0" for k, v in kw.items()) + b"\0"
    return struct.pack("!II", 8 + len(body), 196608) + body
def ask(port, data):
    s = socket.create_connection(("127.0.0.1", port), 5)
    s.sendall(data)
    try:
        return s.recv(16)
    finally:
        s.close()
print("allowed-db:", ask(5432, startup(user="sbx", database="test_db91")))
print("slot-9:", ask(5432, startup(user="sbx", database="test_db99")))
print("postgres-db:", ask(5432, startup(user="sbx", database="postgres")))
print("other-role:", ask(5432, startup(user="postgres", database="test_db91")))
print("other-db:", ask(5432, startup(user="sbx", database="development")))
print("slot-0:", ask(5432, startup(user="sbx", database="test_db90")))
print("redis:", ask(6379, b"PING\r\n"))
'
echo "== 中継を通る（ロールと DB の絞り込み）"
out="$("$sbxd" exec -w "$tmp/wt" -- python3 -c "$probe")"
echo "$out"
for ok in "allowed-db: b'R-ok'" "slot-9: b'R-ok'" "postgres-db: b'R-ok'" "redis: b'R-ok'"; do
  echo "$out" | grep -qF "$ok" || { echo "NG: 通るはずのものが通らない: $ok" >&2; exit 1; }
done
for ng in "other-role: b''" "other-db: b''" "slot-0: b''"; do
  echo "$out" | grep -qF "$ng" || { echo "NG: 切られるはずのものが通った: $ng" >&2; exit 1; }
done
[ "$(grep -c 'user sbx' "$tmp/upstream.log")" = 3 ] && [ "$(grep -c PING "$tmp/upstream.log")" = 1 ] \
  && ! grep -q 'user postgres' "$tmp/upstream.log" || { echo "NG: 上流に届いた接続が違う" >&2; cat "$tmp/upstream.log" >&2; exit 1; }

echo "== 設定ファイルの資格情報が差し替わる。元のファイルは変わらない"
inside="$("$sbxd" exec -w "$tmp/wt" -- cat config/settings/test.local.yml)"
echo "$inside" | grep -q 'user: "sbx"' || { echo "NG: user が差し替わっていない" >&2; exit 1; }
echo "$inside" | grep -q 'hostsuper' && { echo "NG: ホストの資格情報が見える" >&2; exit 1; }
grep -q 'hostsuper' "$tmp/wt/config/settings/test.local.yml" || { echo "NG: 元のファイルが変わった" >&2; exit 1; }
if "$sbxd" exec -w "$tmp/wt" -- sh -c 'echo x >> config/settings/test.local.yml' 2>/dev/null; then echo "NG: 差し替えたファイルに書けた" >&2; exit 1; fi

echo "== ホストの PostgreSQL へ、サンドボックスから直接はつなげない（中継を通らない経路がない）"
if "$sbxd" exec -w "$tmp/wt" -- python3 -c "import socket; socket.create_connection(('$gw', 15432), 3)" 2>/dev/null; then
  echo "NG: ゲートウェイへ直接つながった" >&2; exit 1
fi

echo "== docker inspect と ps に、資格情報が出ない"
"$sbxd" exec -w "$tmp/wt" -- sh -c 'sleep 15' &
pid=$!
for _ in $(seq 1 40); do cid="$(sbxd_new_box)"; [ -n "$cid" ] && break; sleep 0.5; done
[ -n "$cid" ] || { echo "NG: コンテナが見つからない" >&2; exit 1; }
session="$(docker inspect -f '{{index .Config.Labels "sbxd.session"}}' "$cid")"
all="$(docker inspect $(docker ps --filter "label=sbxd.session=$session" -q); ps -eo args)"
echo "$all" | grep -q "dummy-db-password" && { echo "NG: 資格情報が出ている" >&2; exit 1; }
wait "$pid"

echo "== 後始末"
sbxd_wait_clean 15 || { echo "NG: コンテナかネットワークが残っている: $(sbxd_leftover) $(sbxd_leftover_nets)" >&2; exit 1; }
[ -z "$(ls -A "$tmp/run/sbxd")" ] || { echo "NG: 一時ディレクトリが残っている" >&2; exit 1; }

if [ "${SMOKE_REAL_DB:-}" = 1 ]; then
  echo "== 実際の DB（ホストの PostgreSQL と Redis）"
  printf '[db]\nsettings_files = ["config/settings/test.local.yml"]\n' > "$tmp/real.toml"
  export SBXD_CONFIG="$tmp/real.toml" SBXD_DB_CREDENTIALS="${REAL_DB_CREDENTIALS:-$HOME/.config/sbxd/db.toml}"
  # 資格情報は、差し替え済みの設定ファイルから、コンテナの中で読む（このスクリプトは、値を扱わない）
  psql_in='u=$(sed -n "s/^  user: \"\(.*\)\"/\1/p" config/settings/test.local.yml); p=$(sed -n "s/^  password: \"\(.*\)\"/\1/p" config/settings/test.local.yml); PGPASSWORD="$p" psql -h 127.0.0.1 -U "$u" -tA'
  out="$("$sbxd" exec -w "$tmp/wt" -- sh -c "$psql_in -d postgres -c 'select 1'")"
  [ "$out" = 1 ] || { echo "NG: 専用ロールで postgres DB につながらない ($out)" >&2; exit 1; }
  echo "専用ロールで postgres DB に接続できた"
  if "$sbxd" exec -w "$tmp/wt" -- sh -c "$psql_in -d template1 -c 'select 1'" >/dev/null 2>&1; then
    echo "NG: スロット外の DB（template1）につながった" >&2; exit 1
  fi
  echo "スロット外の DB（template1）には、つながらない"
  out="$("$sbxd" exec -w "$tmp/wt" -- python3 -c "import socket; s=socket.create_connection(('127.0.0.1',6379),5); s.sendall(b'PING\\r\\n'); print(s.recv(16))")"
  echo "redis: $out"
  case "$out" in *PONG*) ;; *) echo "NG: Redis に PING が通らない" >&2; exit 1 ;; esac
  if [ -n "${RX1_WORKTREE:-}" ]; then
    echo "== rx_1 の DB つき rspec"
    "$sbxd" exec -w "$RX1_WORKTREE" -- sh -c "${RX1_RSPEC_CMD:-pspe spec/models}"
  fi
fi
echo OK
