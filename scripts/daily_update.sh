#!/bin/bash
# 每日排程（crontab）：確認資料庫在跑 → nba sync-rosters → nba update → 寫 log、刪 30 天前的 log；失敗時跳 macOS 通知。
# 名單同步失敗（或已寫入但未 commit）只通知、不擋 nba update（沿用上一份 rosters.csv）；結束碼只看 nba update（Docker 沒開時為 1）。
# sync-rosters 的第二行輸出是 Yahoo 對戰比分的結果；內含「比分抓取失敗：」時另發一則通知（同樣不影響結束碼）。
set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="$ROOT/logs"
LOG="$LOG_DIR/nba-update-$(date +%F).log"
KEEP_DAYS=30
# cron 的 PATH 只有 /usr/bin:/bin；備份會呼叫 docker
export PATH="/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin"

mkdir -p "$LOG_DIR"
cd "$ROOT" || exit 1

# 訊息可能含 sync 輸出（球員名、隊名），先刪掉 " 與 \ 以免破壞 AppleScript 字串
notify() {
  local msg=${1//\\/}
  msg=${msg//\"/}
  osascript -e "display notification \"$msg\" with title \"NBA 每日更新\"" >/dev/null 2>&1 || true
}

{
  echo "=== $(date '+%F %T') 每日更新開始 ==="
  if ! docker compose ps --status running --services 2>&1 | grep -qx db; then
    echo "資料庫容器沒有在執行（請開啟 Docker Desktop 並執行 docker compose up -d）"
    code=1
  else
    echo "=== $(date '+%F %T') nba sync-rosters ==="
    sync_out=$(venv/bin/nba sync-rosters 2>&1)
    sync_code=$?
    printf '%s\n' "$sync_out"
    sync_first=${sync_out%%$'\n'*}
    if [ "$sync_code" -ne 0 ]; then
      notify "名單同步失敗：$sync_first"
    elif [ "$sync_first" = "written_not_committed" ]; then
      notify "名單已寫入但未 commit：staging 有其他檔案，請手動處理"
    fi
    # 輸出為「比分：比分抓取失敗：原因」，通知只留可讀的失敗訊息
    score_fail=$(printf '%s\n' "$sync_out" | grep -m1 '比分抓取失敗：' || true)
    if [ -n "$score_fail" ]; then
      notify "${score_fail#比分：}"
    fi
    echo "=== $(date '+%F %T') nba update ==="
    venv/bin/nba update
    code=$?
  fi
  echo "=== $(date '+%F %T') 結束碼 $code ==="
} >>"$LOG" 2>&1

find "$LOG_DIR" -name 'nba-update-*.log' -mtime +"$KEEP_DAYS" -delete

if [ "${code:-1}" -ne 0 ]; then
  notify "nba update 結束碼 ${code}，請看 logs/$(basename "$LOG")"
fi
exit "${code:-1}"
