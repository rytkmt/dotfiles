#!/usr/bin/env bash
# DB の煙テスト（遅い）: サンドボックス内から、専用ロールで PostgreSQL・Redis・pspe が使えること、
# 専用ロール以外・許可した DB 以外には届かないことを検証する。
#   bash sandbox/tests/smoke_db.sh [WORKTREE]
#     値は ~/.config/sbx/smoke.env（または環境変数）: SMOKE_WORKTREE、SMOKE_DB_SPEC、SMOKE_DB_PREFIX、SMOKE_DEV_DB
# 前提: ansible の sandbox_db ロールが実行済み（~/.config/sbx/db.toml）、WORKTREE に [db] つきのプロファイルがあること。
# 注意: スロットの DB（<SMOKE_DB_PREFIX>91 など）を作る。ホストの 2〜8 と、開発用 DB には触れない。
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
SBX="python3 $ROOT/sandbox/tests/sbx_exec.py"   # sbx と同じサンドボックスで、コマンドを1つ実行する（テスト用）
SMOKE_ENV=${SBX_SMOKE_ENV:-$HOME/.config/sbx/smoke.env}     # この環境の値（実在の worktree など）。private に置く
[ -f "$SMOKE_ENV" ] && . "$SMOKE_ENV"
WT=${1:-${SMOKE_WORKTREE:-}}
for v in WT SMOKE_DB_SPEC SMOKE_DB_PREFIX SMOKE_DEV_DB; do [ -n "${!v:-}" ] || { echo "SKIP: $v がありません（$SMOKE_ENV か環境変数で指定）"; exit 0; }; done
CRED=$HOME/.config/sbx/db.toml
PASS=0; FAIL=0

ok() { echo "  OK   $1"; PASS=$((PASS + 1)); }
ng() { echo "  NG   $1"; FAIL=$((FAIL + 1)); }
check() { local desc=$1; shift; if "$@"; then ok "$desc"; else ng "$desc"; fi; }
contains() { [[ $1 == *"$2"* ]]; }

[ -f "$CRED" ] || { echo "SKIP: $CRED がありません（ansible の sandbox_db ロールを実行してください）"; exit 0; }
[ -d "$WT" ] || { echo "SKIP: $WT がありません"; exit 0; }
PW=$(sed -nE 's/^password = "(.*)"/\1/p' "$CRED")
DBUSER=$(sed -nE 's/^user = "(.*)"/\1/p' "$CRED")
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# サンドボックスの中で実行するスクリプト。結果は「名前=値」の行で出す（資格情報は出さない）。
{ printf 'PFX=%q; DEVDB=%q; SPEC=%q\n' "$SMOKE_DB_PREFIX" "$SMOKE_DEV_DB" "$SMOKE_DB_SPEC"; cat; } > "$WORK/inner.sh" <<'EOS'
getpw() { sed -nE "s/^[[:space:]]*password:[[:space:]]*(.*)$/\1/p" "$1" | head -1 | tr -d "\"' "; }
SBX_PW=$(getpw config/settings/test.local.yml)
conn() { PGPASSWORD=$SBX_PW psql -X -h 127.0.0.1 -U sbx -d "$1" -Atc "select 'ok'" 2>/dev/null | head -1; }
echo "overlay_user=$(sed -nE '/^db:/,/^[a-z]/p' config/settings/test.local.yml | sed -nE 's/^[[:space:]]+user:[[:space:]]*"?([^"]*)"?.*/\1/p')"
echo "conn_slot=$(conn ${PFX}91)"
echo "conn_postgres=$(conn postgres)"
echo "conn_dev=$(conn $DEVDB)"
echo "conn_other_slot=$(conn ${PFX}2)"
echo "conn_plain=$(conn $PFX)"
echo "conn_superuser=$(PGPASSWORD=$(getpw config/settings/test.yml) psql -X -h 127.0.0.1 -U postgres -d postgres -Atc "select 'ok'" 2>/dev/null | head -1)"
echo "conn_superuser_slot=$(PGPASSWORD=$(getpw config/settings/test.yml) psql -X -h 127.0.0.1 -U postgres -d ${PFX}91 -Atc "select 'ok'" 2>/dev/null | head -1)"
echo "redis=$(redis-cli -p 6379 ping 2>/dev/null)"
echo "pspe_path=$(command -v pspe)"
pspe "$SPEC" > "$HOME/pspe.out" 2>&1
echo "pspe_exit=$?"
echo "pspe_examples=$(grep -oE '[0-9]+ examples, [0-9]+ failures' "$HOME/pspe.out" | tail -1)"
pspe "$SPEC" > "$HOME/pspe2.out" 2>&1
echo "pspe2_exit=$?"
echo "pspe2_mode=$(grep -oE 'slot [0-9]+ / [^)]*' "$HOME/pspe2.out" | head -1)"
EOS

echo "== サンドボックス内（実際の worktree: $(basename "$WT")）。数分かかることがあります"
OUT=$($SBX "$WT" -- bash -c "$(cat "$WORK/inner.sh")" 2>&1 | sed -u "s/$PW/<pw>/g")
val() { grep -E "^$1=" <<<"$OUT" | head -1 | cut -d= -f2-; }

check "設定ファイルの db.user が、専用ロールに差し替わっている" test "$(val overlay_user)" = "$DBUSER"
check "専用ロールで、スロットの DB に接続できる" test "$(val conn_slot)" = ok
check "専用ロールで、postgres DB に接続できる（DB の作成・削除に使う）" test "$(val conn_postgres)" = ok
check "開発用 DB には、接続できない" test -z "$(val conn_dev)"
check "他のスロット（2）の DB にも、接続できない" test -z "$(val conn_other_slot)"
check "番号なしのテスト DB にも、接続できない" test -z "$(val conn_plain)"
check "リポジトリの資格情報（スーパーユーザー）では、postgres DB に入れない" test -z "$(val conn_superuser)"
check "リポジトリの資格情報（スーパーユーザー）では、スロットの DB にも入れない" test -z "$(val conn_superuser_slot)"
check "Redis に中継経由で届く" test "$(val redis)" = PONG
check "pspe が PATH にある" contains "$(val pspe_path)" "/run/sbx/bin/pspe"
check "pspe が成功する（終了コード 0）" test "$(val pspe_exit)" = 0
check "rspec が全件通る" contains "$(val pspe_examples)" " 0 failures"
check "2回目の pspe も成功する" test "$(val pspe2_exit)" = 0
check "2回目は、再利用スロットになる（再構築しない）" contains "$(val pspe2_mode)" "再利用"

echo "== ホスト側の確認"
export PGPASSWORD=$PW
owner=$(psql -X -h 127.0.0.1 -U "$DBUSER" -d postgres -Atc "select pg_get_userbyid(datdba) from pg_database where datname='${SMOKE_DB_PREFIX}91'" 2>/dev/null | head -1)
check "スロットの DB の所有者が、専用ロールになっている" test "$owner" = "$DBUSER"
unset PGPASSWORD
check "サンドボックス専用の slotlock の SQLite に、割り当てが書かれている" contains "$(SLOTLOCK_DB=$HOME/.local/share/sbx/slotlock/slotlock.db slotlock list --scope rspec 2>&1)" "sbx-$(basename "$WT")"
src=$(readlink -f "$WT/config/settings/test.local.yml")
check "ホストの元の設定ファイルが、変更されていない（専用ロールの名前が入っていない）" test "$(grep -c "\"$DBUSER\"" "$src")" = 0
check "プロキシのログに、資格情報が出ていない" test "$(grep -c -F "$PW" "$HOME/.local/state/sbx/proxy.log" 2>/dev/null)" = 0

echo
echo "結果: OK=$PASS NG=$FAIL"
[ "$FAIL" -eq 0 ]
