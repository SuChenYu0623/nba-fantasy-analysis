#!/bin/bash
# 每日排程（crontab）：確認資料庫在跑 → nba update → 寫 log、刪 30 天前的 log；失敗時跳 macOS 通知。
# 結束碼沿用 nba update（Docker 沒開時為 1）。
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$ROOT/logs"
LOG="$LOG_DIR/nba-update-$(date +%F).log"
KEEP_DAYS=30
# cron 的 PATH 只有 /usr/bin:/bin；備份會呼叫 docker
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin"

mkdir -p "$LOG_DIR"
cd "$ROOT" || exit 1

notify() {
  osascript -e "display notification \"$1\" with title \"NBA 每日更新失敗\"" >/dev/null 2>&1 || true
}

{
  echo "=== $(date '+%F %T') nba update ==="
  if ! docker compose ps --status running --services 2>&1 | grep -qx db; then
    echo "資料庫容器沒有在執行（請開啟 Docker Desktop 並執行 docker compose up -d）"
    code=1
  else
    venv/bin/nba update
    code=$?
  fi
  echo "=== $(date '+%F %T') 結束碼 $code ==="
} >>"$LOG" 2>&1

find "$LOG_DIR" -name 'nba-update-*.log' -mtime +"$KEEP_DAYS" -delete

if [ "${code:-1}" -ne 0 ]; then
  notify "結束碼 $code，請看 logs/$(basename "$LOG")"
fi
exit "${code:-1}"
