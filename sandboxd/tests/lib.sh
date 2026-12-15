# smoke_*.sh の共通の部品。ほかの作業の sbxd のセッション（動いているコンテナ）があっても、
# このテストが作ったものだけを、見分けるために使う（残っているか、の確認で、他人のものを数えない）。
#   . "$(dirname "$0")/lib.sh"; sbxd_baseline        # テストの前に、今あるセッションを控える
sbxd_sessions() { docker ps -a --filter label=sbxd.session --format '{{.Label "sbxd.session"}}' | sort -u; }
sbxd_net_sessions() { docker network ls --filter label=sbxd.session --format '{{.Label "sbxd.session"}}' | sort -u; }
sbxd_baseline() {
  SBXD_BASE_SESSIONS="$(sbxd_sessions)"
  SBXD_BASE_NETS="$(sbxd_net_sessions)"
  SBXD_BASE_BOXES="$(docker ps --filter name=sbxd-box- --format '{{.Names}}' | sort)"
}
# 控えたあとに増えた、残っているコンテナ（のセッション）と、ネットワーク（のセッション）
sbxd_leftover() { comm -13 <(echo "$SBXD_BASE_SESSIONS") <(sbxd_sessions); }
sbxd_leftover_nets() { comm -13 <(echo "$SBXD_BASE_NETS") <(sbxd_net_sessions); }
# 控えたあとに起動した、サンドボックスのコンテナの名前（なければ空）
sbxd_new_box() { comm -13 <(echo "$SBXD_BASE_BOXES") <(docker ps --filter name=sbxd-box- --format '{{.Names}}' | sort) | head -1; }
# 残りがなくなるまで、最大 $1 秒待つ（コンテナの削除は、別のプロセスが続けることがあるため）
sbxd_wait_clean() {
  local end=$((SECONDS + ${1:-15}))
  while [ $SECONDS -lt $end ]; do [ -z "$(sbxd_leftover)$(sbxd_leftover_nets)" ] && return 0; sleep 0.5; done
  [ -z "$(sbxd_leftover)$(sbxd_leftover_nets)" ]
}

# 裏で起動した sbxd（script(1) ごと）を止め、そのコンテナなどの後始末を待つ（テストが途中で失敗したときの trap 用）。
# 後始末を待ってから一時ディレクトリを消す（消したあとに、動いているコンテナのバインドの元を、docker が root で作り直さないように）。
sbxd_stop_bg() {
  local p
  for p in "$@"; do
    [ -n "$p" ] && kill -0 "$p" 2>/dev/null || continue
    pkill -TERM -P "$p" 2>/dev/null || true
    kill -TERM "$p" 2>/dev/null || true
  done
  for p in "$@"; do
    [ -n "$p" ] || continue
    for _ in $(seq 1 40); do kill -0 "$p" 2>/dev/null || break; sleep 0.5; done
  done
  sbxd_wait_clean 30 >/dev/null 2>&1 || true
}
