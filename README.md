# NBA Fantasy 資料倉儲

以 ESPN 為單一來源的本機 PostgreSQL 資料倉儲，支援 H2H 11 類（FG%、FT%、3PTM、3PT%、PTS、REB、AST、ST、BLK、TO、DD）的分析。
設計文件：`docs/superpowers/specs/2026-10-02-data-warehouse-design.md`

## 安裝

```bash
/opt/homebrew/bin/python3.12 -m venv venv
venv/bin/pip install -e '.[dev]'
cp .env.example .env
docker compose up -d
venv/bin/alembic upgrade head   # 建立 raw schema（Task 9 之後可改用 nba db up）
```

PostgreSQL 對外 port 為 `55432`（只綁 127.0.0.1），連線資訊在 `.env`。

## ⚠️ 資料遺失警告

資料只存在 Docker volume `nba_pg_data`，不在 git 裡。

- **不要執行 `docker compose down -v`**：`-v` 會刪除 volume。
- 比賽、賽程、名單可以從 ESPN 重新回填；**傷病與新聞快照無法補回**（ESPN 只提供當下的內容）。
