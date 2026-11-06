#!/bin/bash
# 每日排程（crontab）：確認資料庫在跑 → nba sync-rosters → nba update → 寫 log、刪 30 天前的 log；失敗時跳 macOS 通知。
# 名單同步失敗只通知、不擋 nba update（沿用上一份 rosters.csv）；結束碼只看 nba update（Docker 沒開時為 1）。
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
  osascript -e "display notification \"$1\" with title \"NBA 每日更新\"" >/dev/null 2>&1 || true
}

{
  echo "=== $(date '+%F %T') 每日更新開始 ==="
  if ! docker compose ps --status running --services 2>&1 | grep -qx db; then
    echo "資料庫容器沒有在執行（請開啟 Docker Desktop 並執行 docker compose up -d）"
    code=1
  else
    echo "=== $(date '+%F %T') nba sync-rosters ==="
    venv/bin/nba sync-rosters
    sync_code=$?
    [ "$sync_code" -ne 0 ] && notify "名單同步失敗（結束碼 $sync_code），請看 logs/$(basename "$LOG")"
    echo "=== $(date '+%F %T') nba update ==="
    venv/bin/nba update
    code=$?
  fi
  echo "=== $(date '+%F %T') 結束碼 $code ==="
} >>"$LOG" 2>&1

find "$LOG_DIR" -name 'nba-update-*.log' -mtime +"$KEEP_DAYS" -delete

if [ "${code:-1}" -ne 0 ]; then
  notify "nba update 結束碼 $code，請看 logs/$(basename "$LOG")"
fi
exit "${code:-1}"
