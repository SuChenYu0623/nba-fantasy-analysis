# NBA Fantasy 資料倉儲 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 建立以 ESPN 為單一來源的本機 PostgreSQL 資料倉儲（raw → staging → mart），回填 2024-25、2025-26 兩季並能用 `nba update` 每日更新。

**Architecture:** Python `ingest` 套件抓 ESPN API，原樣寫入 Alembic 管理的 `raw` schema（JSONB，只新增不覆蓋）；dbt 專案 `warehouse/` 把 raw 解析成 `staging`，再彙總成 fantasy 用的 `mart`。`nba` CLI 串起「抓取 → dbt seed/run/test → pg_dump 備份」，每次執行記錄在 `raw.ingest_run`。

**Tech Stack:** Python 3.12、httpx、psycopg 3、Alembic（+ SQLAlchemy 2）、dbt-core + dbt-postgres、typer、python-dotenv、pytest、Docker（postgres:17）

**Spec:** `docs/superpowers/specs/2026-10-02-data-warehouse-design.md`

## Global Constraints

- Python 3.12（`/opt/homebrew/bin/python3.12`），venv 目錄為 `venv/`。
- PostgreSQL：Docker `postgres:17`，host port `55432`，只綁 `127.0.0.1`，具名 volume `nba_pg_data`。
- 連線資訊、ESPN base URL 一律放 `.env`；只 commit `.env.example`。`.env`、`venv/`、`backups/`、`data/`、`reports/`、dbt 產物不進 git。
- ESPN base URL：`https://site.api.espn.com/apis/site/v2/sports/basketball/nba`。
- 限速每秒最多 1 次請求；逾時、5xx、429 指數退避重試 3 次。
- `season` 以結束年份表示：`2025` = 2024-25、`2026` = 2025-26、`2027` = 2026-27。
- 時區：比賽日期與週次一律用 `America/New_York`。
- summary 只保留頂層 `boxscore`、`header`、`gameInfo`。
- 有業務 key 的 raw 表用雜湊去重（排除頂層 `timestamp`）；快照表（傷病、新聞）每次執行都寫入。
- `game_type` 允許值：`preseason`、`regular`、`cup_group`、`cup_knockout`、`cup_final`、`allstar`、`playin`、`playoff`。mart 只計 `regular`、`cup_group`、`cup_knockout`。
- 命中率只存分子／分母，不存百分比。
- 分層邊界：`ingest` 只寫 `raw`；dbt 只讀 `raw`、只寫 `staging`／`mart`。
- 每個 commit message 結尾加：`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。
- 改 code 時同一個 commit 更新會失真的文件（README）。

## Review Focus

1. **西岸晚場比賽**（UTC 已是隔天，例如 2026-03-16T02:00Z 的 UTAH @ SAC）→ `game_date_et` 必須是 2026-03-15，週次歸屬正確。→ Task 6 `test_late_game_uses_et_date`、Task 8 `test_week_assignment`。
2. **ESPN 事後修正數據**：同一場比賽重抓到不同內容 → staging 必須採用最新一筆。→ Task 6 `test_latest_summary_wins`。
3. **同一天重複執行 `nba update`** → 有 key 的表不因 `timestamp` 變動產生重複列；傷病快照同一天只留一筆。→ Task 3 `test_keyed_insert_ignores_timestamp`、Task 7 `test_injuries_one_snapshot_per_day`。
4. **某場 summary 一直失敗** → 其他比賽照常寫入，錯誤記錄下來，下次執行自動補抓。→ Task 5 `test_failed_summary_is_retried_next_run`。
5. **季中被交易的球員**同時出現在兩隊的最新名單 → `stg_players` 只有一筆，採較新抓取的球隊。→ Task 7 `test_traded_player_single_row`。

---

## File Structure

| 檔案 | 職責 |
|---|---|
| `pyproject.toml` | 套件與依賴定義、`nba` 指令進入點、pytest 設定 |
| `docker-compose.yml` | 本機 PostgreSQL |
| `.env.example` / `.gitignore` | 設定範本、忽略清單 |
| `README.md` | 安裝、指令、資料遺失警告、還原、驗證 |
| `alembic.ini`、`migrations/env.py`、`migrations/script.py.mako` | Alembic 設定 |
| `migrations/versions/0001_raw_schema.py` | raw schema 與 6 張表 |
| `ingest/config.py` | 讀 `.env`，產生 DSN／SQLAlchemy URL |
| `ingest/espn.py` | ESPN client：限速、重試、頂層 key 驗證、summary 修剪 |
| `ingest/load.py` | raw 寫入（雜湊去重）、`ingest_run` 紀錄、raw 查詢（哪些比賽要抓） |
| `ingest/pipeline.py` | `backfill`／`update` 抓取流程 |
| `ingest/dbt.py` | 呼叫 venv 裡的 dbt |
| `ingest/backup.py` | `pg_dump` 備份與保留 14 份 |
| `ingest/cli.py` | `nba` 指令 |
| `warehouse/` | dbt 專案（seeds、macros、staging、mart、singular tests） |
| `scripts/record_fixtures.py` | 錄製測試用 ESPN 回傳 |
| `scripts/crosscheck_sdv.py` | 與 sportsdataverse CSV 交叉比對 |
| `tests/` | pytest（`support.py` 放共用 helper 與 FakeClient；`fixtures/` 放錄製的 JSON） |

---

### Task 1: 專案骨架、Python 3.12 venv、Docker PostgreSQL、設定讀取

**Files:**
- Create: `.gitignore`, `.env.example`, `docker-compose.yml`, `pyproject.toml`, `README.md`, `ingest/__init__.py`, `ingest/config.py`, `tests/__init__.py`, `tests/test_config.py`

**Interfaces:**
- Produces: `ingest.config.Settings`（frozen dataclass：`pg_host`, `pg_port: int`, `pg_user`, `pg_password`, `pg_db`, `pg_test_db`, `espn_base_url`；方法 `dsn(db: str | None = None) -> str`、`sqlalchemy_url(db: str | None = None) -> str`）、`ingest.config.load_settings() -> Settings`（先呼叫 `load_dotenv()`，已存在的環境變數優先）。

- [ ] **Step 1: 重建 venv 為 Python 3.12**

現有 `venv/` 是 3.10 且只有 pip，直接重建：

```bash
rm -rf venv
/opt/homebrew/bin/python3.12 -m venv venv
venv/bin/python --version
```

Expected: `Python 3.12.x`

- [ ] **Step 2: 建立 `.gitignore`**

```gitignore
venv/
.env
__pycache__/
*.egg-info/
.pytest_cache/
backups/
data/
reports/
warehouse/target/
warehouse/logs/
warehouse/dbt_packages/
warehouse/.user.yml
```

- [ ] **Step 3: 建立 `.env.example`，並複製成 `.env`**

```dotenv
PG_HOST=127.0.0.1
PG_PORT=55432
PG_USER=nba
PG_PASSWORD=nba_local_dev
PG_DB=nba
PG_TEST_DB=nba_test
ESPN_BASE_URL=https://site.api.espn.com/apis/site/v2/sports/basketball/nba
```

```bash
cp .env.example .env
```

- [ ] **Step 4: 建立 `docker-compose.yml`**

```yaml
services:
  db:
    image: postgres:17
    restart: unless-stopped
    environment:
      POSTGRES_USER: ${PG_USER}
      POSTGRES_PASSWORD: ${PG_PASSWORD}
      POSTGRES_DB: ${PG_DB}
    ports:
      - "127.0.0.1:${PG_PORT}:5432"
    volumes:
      - nba_pg_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${PG_USER} -d ${PG_DB}"]
      interval: 5s
      timeout: 3s
      retries: 10

volumes:
  nba_pg_data:
```

- [ ] **Step 5: 建立 `pyproject.toml` 並安裝**

```toml
[build-system]
requires = ["setuptools>=75"]
build-backend = "setuptools.build_meta"

[project]
name = "nba-fantasy-analysis"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "httpx>=0.28",
    "psycopg[binary]>=3.2",
    "alembic>=1.14",
    "sqlalchemy>=2.0",
    "dbt-core>=1.10,<2",
    "dbt-postgres>=1.9,<2",
    "typer>=0.15",
    "python-dotenv>=1.0",
]

[project.optional-dependencies]
dev = ["pytest>=8"]

[project.scripts]
nba = "ingest.cli:app"

[tool.setuptools]
packages = ["ingest"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
```

```bash
venv/bin/pip install -U pip
venv/bin/pip install -e '.[dev]'
```

Expected: 安裝成功。`ingest/cli.py` 在 Task 9 才會建立，此時還不能執行 `nba`，這是正常的。

- [ ] **Step 6: 啟動資料庫**

```bash
docker compose up -d
docker compose ps
```

Expected: `db` 的狀態為 `healthy`（若還是 `starting`，等幾秒再執行一次 `docker compose ps`）。

- [ ] **Step 7: 寫失敗的測試 `tests/test_config.py`（並建立空的 `tests/__init__.py`、`ingest/__init__.py`）**

```python
import psycopg

from ingest.config import Settings, load_settings


def test_load_settings_reads_environment(monkeypatch):
    monkeypatch.setenv("PG_HOST", "example.host")
    monkeypatch.setenv("PG_PORT", "60000")
    monkeypatch.setenv("PG_USER", "u")
    monkeypatch.setenv("PG_PASSWORD", "p")
    monkeypatch.setenv("PG_DB", "main")
    monkeypatch.setenv("PG_TEST_DB", "main_test")
    monkeypatch.setenv("ESPN_BASE_URL", "https://espn.example/nba")

    s = load_settings()

    assert s == Settings("example.host", 60000, "u", "p", "main", "main_test", "https://espn.example/nba")
    assert s.dsn() == "host=example.host port=60000 user=u password=p dbname=main"
    assert s.dsn("other") == "host=example.host port=60000 user=u password=p dbname=other"
    assert s.sqlalchemy_url("main_test") == "postgresql+psycopg://u:p@example.host:60000/main_test"


def test_can_connect_to_local_database():
    s = load_settings()
    with psycopg.connect(s.dsn()) as conn:
        assert conn.execute("select 1").fetchone() == (1,)
```

- [ ] **Step 8: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_config.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'ingest.config'`

- [ ] **Step 9: 實作 `ingest/config.py`**

```python
import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    pg_host: str
    pg_port: int
    pg_user: str
    pg_password: str
    pg_db: str
    pg_test_db: str
    espn_base_url: str

    def dsn(self, db: str | None = None) -> str:
        return (
            f"host={self.pg_host} port={self.pg_port} user={self.pg_user} "
            f"password={self.pg_password} dbname={db or self.pg_db}"
        )

    def sqlalchemy_url(self, db: str | None = None) -> str:
        return (
            f"postgresql+psycopg://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{db or self.pg_db}"
        )


def load_settings() -> Settings:
    load_dotenv()
    env = os.environ
    return Settings(
        pg_host=env["PG_HOST"],
        pg_port=int(env["PG_PORT"]),
        pg_user=env["PG_USER"],
        pg_password=env["PG_PASSWORD"],
        pg_db=env["PG_DB"],
        pg_test_db=env["PG_TEST_DB"],
        espn_base_url=env["ESPN_BASE_URL"],
    )
```

- [ ] **Step 10: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_config.py -v`
Expected: 2 passed

- [ ] **Step 11: 建立 `README.md`（初版）**

````markdown
# NBA Fantasy 資料倉儲

以 ESPN 為單一來源的本機 PostgreSQL 資料倉儲，支援 H2H 11 類（FG%、FT%、3PTM、3PT%、PTS、REB、AST、ST、BLK、TO、DD）的分析。
設計文件：`docs/superpowers/specs/2026-10-02-data-warehouse-design.md`

## 安裝

```bash
/opt/homebrew/bin/python3.12 -m venv venv
venv/bin/pip install -e '.[dev]'
cp .env.example .env
docker compose up -d
```

PostgreSQL 對外 port 為 `55432`（只綁 127.0.0.1），連線資訊在 `.env`。

## ⚠️ 資料遺失警告

資料只存在 Docker volume `nba_pg_data`，不在 git 裡。

- **不要執行 `docker compose down -v`**：`-v` 會刪除 volume。
- 比賽、賽程、名單可以從 ESPN 重新回填；**傷病與新聞快照無法補回**（ESPN 只提供當下的內容）。
````

- [ ] **Step 12: Commit**

```bash
git add .gitignore .env.example docker-compose.yml pyproject.toml README.md ingest/__init__.py ingest/config.py tests/__init__.py tests/test_config.py
git commit -m "chore: scaffold project with Python 3.12, local Postgres and settings loader

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Alembic 與 raw schema

**Files:**
- Create: `alembic.ini`, `migrations/env.py`, `migrations/script.py.mako`, `migrations/versions/0001_raw_schema.py`, `tests/conftest.py`, `tests/support.py`, `tests/test_migrations.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: `ingest.config.load_settings`, `Settings.dsn`, `Settings.sqlalchemy_url`
- Produces:
  - raw 表：`raw.espn_scoreboard(game_date date)`、`raw.espn_game_summary(event_id text)`、`raw.espn_team_roster(team_id text)`、`raw.espn_injuries`、`raw.espn_news`，共同欄位 `id bigserial PK, fetched_at timestamptz default now(), source_url text, payload jsonb, payload_sha256 text`；`raw.ingest_run(id, command, args jsonb, started_at, finished_at, status, counts jsonb, errors jsonb)`。
  - pytest fixtures（`tests/conftest.py`）：`settings`（session）、`test_db`（session，回傳測試 DB 名稱，已 migrate）、`conn`（function，autocommit 連到測試 DB，raw 已清空）。
  - `tests.support.RAW_TABLES: tuple[str, ...]`、`tests.support.truncate_raw(conn) -> None`。

- [ ] **Step 1: 寫失敗的測試**

`tests/support.py`：

```python
RAW_TABLES = (
    "espn_scoreboard",
    "espn_game_summary",
    "espn_team_roster",
    "espn_injuries",
    "espn_news",
    "ingest_run",
)


def truncate_raw(conn) -> None:
    conn.execute("TRUNCATE " + ", ".join(f"raw.{t}" for t in RAW_TABLES) + " RESTART IDENTITY")
```

`tests/conftest.py`：

```python
import psycopg
import pytest
from alembic import command
from alembic.config import Config

from ingest.config import load_settings
from tests.support import truncate_raw


@pytest.fixture(scope="session")
def settings():
    return load_settings()


@pytest.fixture(scope="session")
def test_db(settings):
    with psycopg.connect(settings.dsn("postgres"), autocommit=True) as admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (settings.pg_test_db,)
        ).fetchone()
        if not exists:
            admin.execute(f'CREATE DATABASE "{settings.pg_test_db}"')
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(settings.pg_test_db))
    command.upgrade(cfg, "head")
    return settings.pg_test_db


@pytest.fixture
def conn(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        yield c
```

`tests/test_migrations.py`：

```python
from tests.support import RAW_TABLES


def test_raw_tables_exist(conn):
    rows = conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'raw'"
    ).fetchall()
    assert {r[0] for r in rows} == set(RAW_TABLES)


def test_keyed_tables_have_business_key(conn):
    rows = conn.execute(
        """
        SELECT table_name, column_name, data_type FROM information_schema.columns
        WHERE table_schema = 'raw' AND column_name IN ('game_date', 'event_id', 'team_id')
        """
    ).fetchall()
    assert set(rows) == {
        ("espn_scoreboard", "game_date", "date"),
        ("espn_game_summary", "event_id", "text"),
        ("espn_team_roster", "team_id", "text"),
    }


def test_ingest_run_rejects_unknown_status(conn):
    import psycopg
    import pytest

    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO raw.ingest_run (command, status) VALUES ('update', 'weird')")
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_migrations.py -v`
Expected: ERROR，`alembic.util.exc.CommandError`（找不到 `alembic.ini` 的 script_location）

- [ ] **Step 3: 建立 Alembic 設定**

`alembic.ini`：

```ini
[alembic]
script_location = migrations
sqlalchemy.url =
```

`migrations/env.py`：

```python
from alembic import context
from sqlalchemy import create_engine

from ingest.config import load_settings

config = context.config
url = config.get_main_option("sqlalchemy.url") or load_settings().sqlalchemy_url()

engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
```

`migrations/script.py.mako`（之後 `alembic revision` 產生新 migration 用）：

```mako
"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}
"""
from alembic import op

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = None
depends_on = None


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
```

- [ ] **Step 4: 建立 `migrations/versions/0001_raw_schema.py`**

```python
"""raw schema

Revision ID: 0001
Revises:
Create Date: 2026-10-02
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

KEYED_TABLES = {
    "espn_scoreboard": ("game_date", "date"),
    "espn_game_summary": ("event_id", "text"),
    "espn_team_roster": ("team_id", "text"),
}
SNAPSHOT_TABLES = ("espn_injuries", "espn_news")
COMMON_COLUMNS = """
    fetched_at timestamptz NOT NULL DEFAULT now(),
    source_url text NOT NULL,
    payload jsonb NOT NULL,
    payload_sha256 text NOT NULL
"""


def upgrade() -> None:
    op.execute("CREATE SCHEMA raw")
    for table, (key, key_type) in KEYED_TABLES.items():
        op.execute(
            f"CREATE TABLE raw.{table} (id bigserial PRIMARY KEY, {key} {key_type} NOT NULL, {COMMON_COLUMNS})"
        )
        op.execute(f"CREATE INDEX ix_{table}_key_fetched ON raw.{table} ({key}, fetched_at DESC, id DESC)")
    for table in SNAPSHOT_TABLES:
        op.execute(f"CREATE TABLE raw.{table} (id bigserial PRIMARY KEY, {COMMON_COLUMNS})")
        op.execute(f"CREATE INDEX ix_{table}_fetched ON raw.{table} (fetched_at DESC, id DESC)")
    op.execute(
        """
        CREATE TABLE raw.ingest_run (
            id bigserial PRIMARY KEY,
            command text NOT NULL,
            args jsonb NOT NULL DEFAULT '{}',
            started_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            status text NOT NULL CHECK (status IN ('running', 'success', 'partial', 'failed')),
            counts jsonb NOT NULL DEFAULT '{}',
            errors jsonb NOT NULL DEFAULT '[]'
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA raw CASCADE")
```

- [ ] **Step 5: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_migrations.py -v`
Expected: 3 passed

- [ ] **Step 6: 對正式 DB 執行 migration**

Run: `venv/bin/alembic upgrade head`
Expected: `Running upgrade  -> 0001, raw schema`

- [ ] **Step 7: README 加上 migration 說明**

在 `## 安裝` 區塊的程式碼區塊最後加一行：

```bash
venv/bin/alembic upgrade head   # 建立 raw schema（Task 9 之後可改用 nba db up）
```

- [ ] **Step 8: Commit**

```bash
git add alembic.ini migrations tests/conftest.py tests/support.py tests/test_migrations.py README.md
git commit -m "feat: add Alembic raw schema with keyed, snapshot and ingest_run tables

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: raw 寫入與 ingest_run 紀錄

**Files:**
- Create: `ingest/load.py`, `tests/test_load.py`

**Interfaces:**
- Consumes: Task 2 的 raw 表、`conn` fixture
- Produces（`ingest.load`）：
  - `KEYED_TABLES: dict[str, str]`（表名 → key 欄位）、`SNAPSHOT_TABLES: tuple[str, ...]`
  - `payload_hash(payload: dict) -> str`（排除頂層 `timestamp`）
  - `insert_keyed(conn, table: str, key, url: str, payload: dict) -> bool`（內容與同 key 最新一筆相同時回傳 False 不寫入）
  - `insert_snapshot(conn, table: str, url: str, payload: dict) -> None`
  - `start_run(conn, command: str, args: dict) -> int`、`finish_run(conn, run_id: int, status: str, counts: dict, errors: list) -> None`
  - 這些函式都**不** commit，由呼叫端決定。

- [ ] **Step 1: 寫失敗的測試 `tests/test_load.py`**

```python
from datetime import date

from ingest.load import finish_run, insert_keyed, insert_snapshot, payload_hash, start_run


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM raw.{table}").fetchone()[0]


def test_payload_hash_ignores_top_level_timestamp_only():
    a = {"timestamp": "2026-10-02T01:00:00Z", "athletes": [{"id": "1"}]}
    b = {"timestamp": "2026-10-03T01:00:00Z", "athletes": [{"id": "1"}]}
    c = {"timestamp": "2026-10-03T01:00:00Z", "athletes": [{"id": "2"}]}
    assert payload_hash(a) == payload_hash(b)
    assert payload_hash(a) != payload_hash(c)


def test_keyed_insert_skips_identical_latest(conn):
    payload = {"events": [{"id": "1"}]}
    assert insert_keyed(conn, "espn_scoreboard", date(2026, 3, 15), "u1", payload) is True
    assert insert_keyed(conn, "espn_scoreboard", date(2026, 3, 15), "u1", payload) is False
    assert count(conn, "espn_scoreboard") == 1


def test_keyed_insert_keeps_new_version(conn):
    insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 1}})
    assert insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 2}}) is True
    assert count(conn, "espn_game_summary") == 2


def test_keyed_insert_compares_against_latest_only(conn):
    insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 1}})
    insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 2}})
    # 回到 v1 的內容：和最新一筆（v2）不同，必須寫入
    assert insert_keyed(conn, "espn_game_summary", "401", "u", {"boxscore": {"v": 1}}) is True


def test_keyed_insert_ignores_timestamp(conn):
    insert_keyed(conn, "espn_team_roster", "1", "u", {"timestamp": "t1", "athletes": []})
    assert insert_keyed(conn, "espn_team_roster", "1", "u", {"timestamp": "t2", "athletes": []}) is False
    assert count(conn, "espn_team_roster") == 1


def test_keys_are_independent(conn):
    insert_keyed(conn, "espn_team_roster", "1", "u", {"athletes": []})
    assert insert_keyed(conn, "espn_team_roster", "2", "u", {"athletes": []}) is True


def test_snapshot_always_inserts(conn):
    insert_snapshot(conn, "espn_injuries", "u", {"injuries": []})
    insert_snapshot(conn, "espn_injuries", "u", {"injuries": []})
    assert count(conn, "espn_injuries") == 2


def test_ingest_run_lifecycle(conn):
    run_id = start_run(conn, "backfill", {"season": 2026})
    row = conn.execute("SELECT status, args FROM raw.ingest_run WHERE id = %s", (run_id,)).fetchone()
    assert row == ("running", {"season": 2026})

    finish_run(conn, run_id, "partial", {"espn_scoreboard": 3}, [{"table": "espn_game_summary", "key": "1"}])
    row = conn.execute(
        "SELECT status, counts, errors, finished_at IS NOT NULL FROM raw.ingest_run WHERE id = %s", (run_id,)
    ).fetchone()
    assert row == ("partial", {"espn_scoreboard": 3}, [{"table": "espn_game_summary", "key": "1"}], True)
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_load.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'ingest.load'`

- [ ] **Step 3: 實作 `ingest/load.py`**

```python
import hashlib
import json

from psycopg.types.json import Jsonb

KEYED_TABLES = {
    "espn_scoreboard": "game_date",
    "espn_game_summary": "event_id",
    "espn_team_roster": "team_id",
}
SNAPSHOT_TABLES = ("espn_injuries", "espn_news")
VOLATILE_KEYS = ("timestamp",)


def payload_hash(payload: dict) -> str:
    stable = {k: v for k, v in payload.items() if k not in VOLATILE_KEYS}
    encoded = json.dumps(stable, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def insert_keyed(conn, table: str, key, url: str, payload: dict) -> bool:
    key_col = KEYED_TABLES[table]
    digest = payload_hash(payload)
    latest = conn.execute(
        f"SELECT payload_sha256 FROM raw.{table} WHERE {key_col} = %s ORDER BY fetched_at DESC, id DESC LIMIT 1",
        (key,),
    ).fetchone()
    if latest and latest[0] == digest:
        return False
    conn.execute(
        f"INSERT INTO raw.{table} ({key_col}, source_url, payload, payload_sha256) VALUES (%s, %s, %s, %s)",
        (key, url, Jsonb(payload), digest),
    )
    return True


def insert_snapshot(conn, table: str, url: str, payload: dict) -> None:
    if table not in SNAPSHOT_TABLES:
        raise ValueError(f"{table} is not a snapshot table")
    conn.execute(
        f"INSERT INTO raw.{table} (source_url, payload, payload_sha256) VALUES (%s, %s, %s)",
        (url, Jsonb(payload), payload_hash(payload)),
    )


def start_run(conn, command: str, args: dict) -> int:
    return conn.execute(
        "INSERT INTO raw.ingest_run (command, args, status) VALUES (%s, %s, 'running') RETURNING id",
        (command, Jsonb(args)),
    ).fetchone()[0]


def finish_run(conn, run_id: int, status: str, counts: dict, errors: list) -> None:
    conn.execute(
        "UPDATE raw.ingest_run SET status = %s, counts = %s, errors = %s, finished_at = now() WHERE id = %s",
        (status, Jsonb(counts), Jsonb(errors), run_id),
    )
```

- [ ] **Step 4: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_load.py -v`
Expected: 8 passed

- [ ] **Step 5: Commit**

```bash
git add ingest/load.py tests/test_load.py
git commit -m "feat: add raw loaders with hash dedupe and ingest_run tracking

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: ESPN client 與測試 fixture

**Files:**
- Create: `ingest/espn.py`, `tests/test_espn.py`, `scripts/record_fixtures.py`, `tests/fixtures/*.json`（由腳本產生）

**Interfaces:**
- Consumes: `ingest.config.load_settings`（只在錄製腳本中使用）
- Produces（`ingest.espn`）：
  - `class EspnError(Exception)`，屬性 `url: str`、`reason: str`；`str(e) == f"{url}: {reason}"`
  - `@dataclass(frozen=True) class Fetched: url: str; payload: dict`
  - `SUMMARY_KEEP = ("boxscore", "header", "gameInfo")`
  - `class EspnClient(base_url: str, *, min_interval=1.0, max_retries=3, timeout=30.0, transport=None, sleep=time.sleep, clock=time.monotonic)`，方法：
    - `scoreboard(day: date) -> Fetched`（必須有 `events`）
    - `summary(event_id: str) -> Fetched`（必須有 `boxscore`、`header`；回傳的 payload 只含 `SUMMARY_KEEP` 中存在的 key）
    - `teams() -> list[str]`（30 隊 team id）
    - `roster(team_id: str) -> Fetched`（必須有 `athletes`）
    - `injuries() -> Fetched`（必須有 `injuries`）
    - `news() -> Fetched`（`limit=50`，必須有 `articles`）
  - 錯誤規則：200 → 驗證頂層 key；429／500／502／503／504 或傳輸錯誤（含逾時）→ 退避 `1, 2, 4` 秒後重試，最多再試 3 次；其他狀態碼立即 `EspnError`；JSON 解析失敗或不是 object → `EspnError`。
  - fixture 檔名：`scoreboard_YYYYMMDD.json`、`summary_{event_id}.json`、`teams.json`、`roster_1.json`、`injuries.json`、`news.json`（payload 本身，不含 url）。

- [ ] **Step 1: 寫失敗的測試 `tests/test_espn.py`**

```python
from datetime import date

import httpx
import pytest

from ingest.espn import SUMMARY_KEEP, EspnClient, EspnError

BASE = "https://espn.test/nba"


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def make_client(handler, fake_time=None, **kwargs):
    fake_time = fake_time or FakeTime()
    return EspnClient(
        BASE,
        transport=httpx.MockTransport(handler),
        sleep=fake_time.sleep,
        clock=fake_time.clock,
        **kwargs,
    )


def test_scoreboard_requests_date_and_returns_payload():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"events": []})

    fetched = make_client(handler).scoreboard(date(2026, 3, 15))
    assert seen == [f"{BASE}/scoreboard?dates=20260315"]
    assert fetched.url == f"{BASE}/scoreboard?dates=20260315"
    assert fetched.payload == {"events": []}


def test_summary_keeps_only_three_blocks():
    body = {k: {"x": 1} for k in SUMMARY_KEEP} | {"plays": [1, 2], "news": {"a": 1}}
    fetched = make_client(lambda r: httpx.Response(200, json=body)).summary("401")
    assert set(fetched.payload) == set(SUMMARY_KEEP)
    assert fetched.payload["boxscore"] == {"x": 1}


def test_missing_required_key_raises():
    client = make_client(lambda r: httpx.Response(200, json={"header": {}}))
    with pytest.raises(EspnError, match="missing keys"):
        client.summary("401")


def test_retries_5xx_with_backoff_then_succeeds():
    responses = iter([httpx.Response(500), httpx.Response(503), httpx.Response(200, json={"events": []})])
    fake_time = FakeTime()
    client = make_client(lambda r: next(responses), fake_time, min_interval=0)
    assert client.scoreboard(date(2026, 3, 15)).payload == {"events": []}
    assert fake_time.sleeps == [1, 2]


def test_gives_up_after_max_retries():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429)

    client = make_client(handler, min_interval=0)
    with pytest.raises(EspnError, match="gave up after 4 attempts: HTTP 429"):
        client.injuries()
    assert len(calls) == 4


def test_timeout_is_retried():
    attempts = []

    def handler(request):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"articles": []})

    assert make_client(handler, min_interval=0).news().payload == {"articles": []}
    assert len(attempts) == 2


def test_404_is_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(404)

    with pytest.raises(EspnError, match="HTTP 404"):
        make_client(handler).roster("99")
    assert len(calls) == 1


def test_invalid_json_raises():
    client = make_client(lambda r: httpx.Response(200, content=b"<html>"))
    with pytest.raises(EspnError, match="invalid JSON"):
        client.injuries()


def test_throttle_spaces_requests_by_min_interval():
    fake_time = FakeTime()
    client = make_client(lambda r: httpx.Response(200, json={"events": []}), fake_time, min_interval=1.0)
    client.scoreboard(date(2026, 3, 15))
    client.scoreboard(date(2026, 3, 16))
    client.scoreboard(date(2026, 3, 17))
    assert fake_time.sleeps == [1.0, 1.0]


def test_teams_returns_ids():
    body = {"sports": [{"leagues": [{"teams": [{"team": {"id": "1"}}, {"team": {"id": "2"}}]}]}]}
    assert make_client(lambda r: httpx.Response(200, json=body)).teams() == ["1", "2"]
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_espn.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'ingest.espn'`

- [ ] **Step 3: 實作 `ingest/espn.py`**

```python
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import httpx

SUMMARY_KEEP = ("boxscore", "header", "gameInfo")
RETRY_STATUS = {429, 500, 502, 503, 504}


class EspnError(Exception):
    def __init__(self, url: str, reason: str):
        super().__init__(f"{url}: {reason}")
        self.url = url
        self.reason = reason


@dataclass(frozen=True)
class Fetched:
    url: str
    payload: dict


class EspnClient:
    def __init__(
        self,
        base_url: str,
        *,
        min_interval: float = 1.0,
        max_retries: int = 3,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._http = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "nba-fantasy-analysis/0.1"},
        )
        self._min_interval = min_interval
        self._max_retries = max_retries
        self._sleep = sleep
        self._clock = clock
        self._last_request: float | None = None

    def scoreboard(self, day: date) -> Fetched:
        return self._get("/scoreboard", {"dates": day.strftime("%Y%m%d")}, ("events",))

    def summary(self, event_id: str) -> Fetched:
        fetched = self._get("/summary", {"event": event_id}, ("boxscore", "header"))
        return Fetched(fetched.url, {k: fetched.payload[k] for k in SUMMARY_KEEP if k in fetched.payload})

    def teams(self) -> list[str]:
        fetched = self._get("/teams", {}, ("sports",))
        return [t["team"]["id"] for t in fetched.payload["sports"][0]["leagues"][0]["teams"]]

    def roster(self, team_id: str) -> Fetched:
        return self._get(f"/teams/{team_id}/roster", {}, ("athletes",))

    def injuries(self) -> Fetched:
        return self._get("/injuries", {}, ("injuries",))

    def news(self) -> Fetched:
        return self._get("/news", {"limit": 50}, ("articles",))

    def _throttle(self) -> None:
        if self._last_request is not None:
            wait = self._min_interval - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _get(self, path: str, params: dict, required: tuple[str, ...]) -> Fetched:
        url = str(self._http.build_request("GET", path, params=params).url)
        reason = ""
        for attempt in range(self._max_retries + 1):
            self._throttle()
            try:
                response = self._http.get(path, params=params)
            except httpx.TransportError as exc:
                reason = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code == 200:
                    return Fetched(url, self._parse(url, response, required))
                if response.status_code not in RETRY_STATUS:
                    raise EspnError(url, f"HTTP {response.status_code}")
                reason = f"HTTP {response.status_code}"
            if attempt < self._max_retries:
                self._sleep(2**attempt)
        raise EspnError(url, f"gave up after {self._max_retries + 1} attempts: {reason}")

    @staticmethod
    def _parse(url: str, response: httpx.Response, required: tuple[str, ...]) -> dict:
        try:
            payload = response.json()
        except ValueError as exc:
            raise EspnError(url, f"invalid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise EspnError(url, "invalid JSON: top level is not an object")
        missing = [k for k in required if k not in payload]
        if missing:
            raise EspnError(url, f"missing keys {missing}")
        return payload
```

- [ ] **Step 4: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_espn.py -v`
Expected: 10 passed

- [ ] **Step 5: 建立 `scripts/record_fixtures.py`**

這些日期與比賽是 2026-10-02 探勘時確認過的代表樣本：熱身賽、盃賽小組賽／八強／冠軍戰、明星賽、一般例行賽（含 UTC 跨日的西岸晚場）、附加賽、季後賽。

```python
"""錄製測試用 ESPN 回傳到 tests/fixtures/（真實資料，只供測試使用）。"""
import json
from datetime import datetime
from pathlib import Path

from ingest.config import load_settings
from ingest.espn import EspnClient

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
SCOREBOARD_DATES = [
    "20251005",  # preseason
    "20251114",  # NBA Cup - Group Play
    "20251209",  # NBA Cup - Quarterfinals
    "20251216",  # NBA Cup Championship
    "20260215",  # All-Star
    "20260315",  # regular season；含 UTAH @ SAC 2026-03-16T02:00Z
    "20260414",  # play-in
    "20260418",  # playoffs
]
SUMMARY_EVENTS = [
    "401810831",  # MIN @ OKC 2026-03-15
    "401810837",  # UTAH @ SAC 2026-03-15（UTC 已跨日）
    "401809839",  # NBA Cup Championship 2025-12-16
]


def write(name: str, payload: dict) -> None:
    (FIXTURES / name).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    print(f"wrote {name}")


def main() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    client = EspnClient(load_settings().espn_base_url)
    for d in SCOREBOARD_DATES:
        write(f"scoreboard_{d}.json", client.scoreboard(datetime.strptime(d, "%Y%m%d").date()).payload)
    for event_id in SUMMARY_EVENTS:
        write(f"summary_{event_id}.json", client.summary(event_id).payload)
    write("teams.json", client._get("/teams", {}, ("sports",)).payload)
    write("roster_1.json", client.roster("1").payload)
    write("injuries.json", client.injuries().payload)
    write("news.json", client.news().payload)


if __name__ == "__main__":
    main()
```

- [ ] **Step 6: 錄製 fixture 並檢查內容**

```bash
venv/bin/python scripts/record_fixtures.py
du -sh tests/fixtures
venv/bin/python -c "
import json
s=json.load(open('tests/fixtures/scoreboard_20260315.json'))
print([(e['id'], e['date']) for e in s['events']])
m=json.load(open('tests/fixtures/summary_401810831.json'))
print(sorted(m))
"
```

Expected: 寫出 15 個檔案；總大小約 1–2 MB；`scoreboard_20260315` 有 7 場，其中 `401810837` 的時間是 `2026-03-16T02:00Z`；summary 的 key 只有 `['boxscore', 'gameInfo', 'header']`。

- [ ] **Step 7: Commit**

```bash
git add ingest/espn.py tests/test_espn.py scripts/record_fixtures.py tests/fixtures
git commit -m "feat: add throttled ESPN client with retries and recorded fixtures

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: 抓取流程（backfill／update）

**Files:**
- Create: `ingest/pipeline.py`, `tests/test_pipeline.py`
- Modify: `ingest/load.py`（加入 raw 查詢函式）, `tests/support.py`（加入 fixture 讀取與 FakeClient）

**Interfaces:**
- Consumes: `ingest.load.insert_keyed`、`insert_snapshot`；`ingest.espn.EspnError`、`Fetched`
- Produces：
  - `ingest.load.scoreboard_settled(conn, start: date, end: date) -> dict[date, bool]`：區間內已抓過的日期 → 最新一筆 scoreboard 是否已結清（沒有未完賽的比賽；沒有比賽也算結清）
  - `ingest.load.completed_events(conn, start: date, end: date) -> list[str]`：依每場比賽最新一筆 scoreboard，`game_date` 在區間內且已完賽的 event id（排序）
  - `ingest.load.events_missing_summary(conn, start: date, end: date) -> list[str]`：`completed_events` 中還沒有「已完賽 summary」的 event id
  - `ingest.pipeline.RunStats`（dataclass：`counts: dict[str, int]`、`errors: list[dict]`，錯誤格式 `{"table", "key", "url", "error"}`）
  - `ingest.pipeline.SCHEDULE_AHEAD_DAYS = 14`、`REFETCH_DAYS = 3`
  - `ingest.pipeline.season_bounds(season: int) -> tuple[date, date]`（`(season-1)-10-01` 至 `season-06-30`）
  - `ingest.pipeline.season_for(day: date) -> int`（7 月以後算下一季）
  - `ingest.pipeline.today_et() -> date`
  - `ingest.pipeline.backfill(conn, client, season: int) -> RunStats`
  - `ingest.pipeline.update(conn, client, today: date) -> RunStats`
  - `client` 只需要有 `scoreboard`、`summary`、`teams`、`roster`、`injuries`、`news` 方法（`EspnClient` 或測試用 `FakeClient`）。每寫入一筆就 `conn.commit()`，中斷時已抓的資料不會遺失。
  - `tests.support.fixture_json(name: str) -> dict`、`tests.support.FakeClient`

- [ ] **Step 1: 在 `tests/support.py` 加入 fixture 工具與 FakeClient**

在檔案最上方加 import，檔案最後加入：

```python
import json
from datetime import date
from pathlib import Path

from ingest.espn import EspnError, Fetched

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_json(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def synthetic_summary(completed: bool = True) -> dict:
    return {
        "boxscore": {"players": []},
        "header": {"competitions": [{"status": {"type": {"completed": completed}}}]},
        "gameInfo": {},
    }


class FakeClient:
    """以 dict 提供回傳內容的 ESPN client 替身；呼叫順序記錄在 calls。"""

    def __init__(self, scoreboards=None, summaries=None, fail_summaries=(), fail_teams=False):
        self.scoreboards = scoreboards or {}
        self.summaries = summaries or {}
        self.fail_summaries = set(fail_summaries)
        self.fail_teams = fail_teams
        self.calls = []

    def scoreboard(self, day: date) -> Fetched:
        self.calls.append(("scoreboard", day))
        return Fetched(f"fake://scoreboard/{day}", self.scoreboards.get(day, {"events": []}))

    def summary(self, event_id: str) -> Fetched:
        self.calls.append(("summary", event_id))
        if event_id in self.fail_summaries:
            raise EspnError(f"fake://summary/{event_id}", "HTTP 500")
        return Fetched(f"fake://summary/{event_id}", self.summaries.get(event_id, synthetic_summary()))

    def teams(self) -> list[str]:
        self.calls.append(("teams",))
        if self.fail_teams:
            raise EspnError("fake://teams", "HTTP 500")
        return ["1"]

    def roster(self, team_id: str) -> Fetched:
        self.calls.append(("roster", team_id))
        return Fetched(f"fake://roster/{team_id}", {"athletes": []})

    def injuries(self) -> Fetched:
        self.calls.append(("injuries",))
        return Fetched("fake://injuries", {"injuries": []})

    def news(self) -> Fetched:
        self.calls.append(("news",))
        return Fetched("fake://news", {"articles": []})
```

- [ ] **Step 2: 寫失敗的測試 `tests/test_pipeline.py`**

```python
from datetime import date

from ingest.load import completed_events, events_missing_summary, insert_keyed, scoreboard_settled
from ingest.pipeline import backfill, season_bounds, season_for, update
from tests.support import FakeClient, fixture_json, synthetic_summary

MAR15 = date(2026, 3, 15)


def event(event_id: str, completed: bool) -> dict:
    return {"id": event_id, "status": {"type": {"completed": completed}}}


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM raw.{table}").fetchone()[0]


def test_season_helpers():
    assert season_bounds(2026) == (date(2025, 10, 1), date(2026, 6, 30))
    assert season_for(date(2026, 10, 2)) == 2027
    assert season_for(date(2026, 3, 15)) == 2026


def test_raw_queries(conn):
    insert_keyed(conn, "espn_scoreboard", MAR15, "u", {"events": [event("a", True), event("b", False)]})
    insert_keyed(conn, "espn_scoreboard", date(2026, 3, 16), "u", {"events": [event("c", True)]})
    insert_keyed(conn, "espn_game_summary", "c", "u", synthetic_summary(completed=True))

    assert scoreboard_settled(conn, MAR15, date(2026, 3, 17)) == {MAR15: False, date(2026, 3, 16): True}
    assert completed_events(conn, MAR15, date(2026, 3, 16)) == ["a", "c"]
    assert events_missing_summary(conn, MAR15, date(2026, 3, 16)) == ["a"]


def test_completed_events_uses_latest_scoreboard(conn):
    insert_keyed(conn, "espn_scoreboard", MAR15, "u", {"events": [event("a", False)]})
    insert_keyed(conn, "espn_scoreboard", MAR15, "u", {"events": [event("a", True)]})
    assert completed_events(conn, MAR15, MAR15) == ["a"]


def test_summary_of_unfinished_game_counts_as_missing(conn):
    insert_keyed(conn, "espn_scoreboard", MAR15, "u", {"events": [event("a", True)]})
    insert_keyed(conn, "espn_game_summary", "a", "u", synthetic_summary(completed=False))
    assert events_missing_summary(conn, MAR15, MAR15) == ["a"]


def test_backfill_fetches_every_day_and_completed_summaries(conn):
    client = FakeClient(scoreboards={MAR15: fixture_json("scoreboard_20260315.json")})
    stats = backfill(conn, client, 2026)

    start, end = season_bounds(2026)
    days = (end - start).days + 1
    assert [c for c in client.calls if c[0] == "scoreboard"][0] == ("scoreboard", start)
    assert sum(1 for c in client.calls if c[0] == "scoreboard") == days
    assert sorted(c[1] for c in client.calls if c[0] == "summary") == [
        "401810831", "401810832", "401810833", "401810834", "401810835", "401810836", "401810837",
    ]
    assert stats.counts == {"espn_scoreboard": days, "espn_game_summary": 7}
    assert stats.errors == []


def test_backfill_resume_skips_settled_work(conn):
    scoreboards = {MAR15: fixture_json("scoreboard_20260315.json")}
    backfill(conn, FakeClient(scoreboards=scoreboards), 2026)

    second = FakeClient(scoreboards=scoreboards)
    stats = backfill(conn, second, 2026)
    assert second.calls == []
    assert stats.counts == {}


def test_backfill_refetches_unsettled_dates(conn):
    future = date(2026, 4, 1)
    first = FakeClient(scoreboards={future: {"events": [event("x", False)]}})
    backfill(conn, first, 2026)

    second = FakeClient(scoreboards={future: {"events": [event("x", True)]}})
    backfill(conn, second, 2026)
    assert second.calls == [("scoreboard", future), ("summary", "x")]


def test_failed_summary_is_retried_next_run(conn):
    scoreboards = {MAR15: fixture_json("scoreboard_20260315.json")}
    first = FakeClient(scoreboards=scoreboards, fail_summaries={"401810837"})
    stats = backfill(conn, first, 2026)

    assert stats.counts["espn_game_summary"] == 6
    assert stats.errors == [
        {
            "table": "espn_game_summary",
            "key": "401810837",
            "url": "fake://summary/401810837",
            "error": "fake://summary/401810837: HTTP 500",
        }
    ]

    second = FakeClient(scoreboards=scoreboards)
    backfill(conn, second, 2026)
    assert [c for c in second.calls if c[0] == "summary"] == [("summary", "401810837")]


def test_update_daily_flow(conn):
    today = date(2026, 3, 16)
    client = FakeClient(scoreboards={MAR15: fixture_json("scoreboard_20260315.json")})
    stats = update(conn, client, today)

    scoreboard_days = [c[1] for c in client.calls if c[0] == "scoreboard"]
    assert scoreboard_days[0] == MAR15
    assert scoreboard_days[-1] == date(2026, 3, 30)
    assert len(scoreboard_days) == 16
    assert len([c for c in client.calls if c[0] == "summary"]) == 7
    assert ("roster", "1") in client.calls
    assert client.calls[-2:] == [("injuries",), ("news",)]
    assert stats.counts["espn_injuries"] == 1
    assert stats.counts["espn_news"] == 1
    assert stats.errors == []


def test_update_refetches_recent_summaries_for_corrections(conn):
    today = date(2026, 3, 16)
    scoreboards = {MAR15: fixture_json("scoreboard_20260315.json")}
    update(conn, FakeClient(scoreboards=scoreboards), today)

    second = FakeClient(scoreboards=scoreboards)
    stats = update(conn, second, today)
    assert len([c for c in second.calls if c[0] == "summary"]) == 7
    assert "espn_game_summary" not in stats.counts  # 內容相同，雜湊去重後沒有新增


def test_update_heals_missed_unsettled_days(conn):
    missed = date(2026, 3, 1)
    insert_keyed(conn, "espn_scoreboard", missed, "u", {"events": [event("m", False)]})
    client = FakeClient(scoreboards={missed: {"events": [event("m", True)]}})
    update(conn, client, date(2026, 3, 16))
    assert ("scoreboard", missed) in client.calls
    assert ("summary", "m") in client.calls


def test_update_records_teams_failure_and_continues(conn):
    client = FakeClient(fail_teams=True)
    stats = update(conn, client, date(2026, 3, 16))
    assert [e["table"] for e in stats.errors] == ["espn_team_roster"]
    assert ("injuries",) in client.calls
```

- [ ] **Step 3: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_pipeline.py -v`
Expected: FAIL，`ImportError: cannot import name 'completed_events' from 'ingest.load'`

- [ ] **Step 4: 在 `ingest/load.py` 最後加入 raw 查詢函式**

檔案最上方加 `from datetime import date`，然後加入：

```python
LATEST_EVENTS_SQL = """
    SELECT DISTINCT ON (e.value->>'id')
        e.value->>'id' AS event_id,
        s.game_date,
        COALESCE((e.value->'status'->'type'->>'completed')::boolean, false) AS completed
    FROM raw.espn_scoreboard s
    CROSS JOIN LATERAL jsonb_array_elements(s.payload->'events') AS e(value)
    ORDER BY e.value->>'id', s.fetched_at DESC, s.id DESC
"""


def scoreboard_settled(conn, start: date, end: date) -> dict[date, bool]:
    rows = conn.execute(
        """
        SELECT game_date, NOT EXISTS (
            SELECT 1 FROM jsonb_array_elements(payload->'events') AS e(value)
            WHERE NOT COALESCE((e.value->'status'->'type'->>'completed')::boolean, false)
        )
        FROM (
            SELECT DISTINCT ON (game_date) game_date, payload
            FROM raw.espn_scoreboard
            WHERE game_date BETWEEN %s AND %s
            ORDER BY game_date, fetched_at DESC, id DESC
        ) latest
        """,
        (start, end),
    ).fetchall()
    return {d: settled for d, settled in rows}


def completed_events(conn, start: date, end: date) -> list[str]:
    rows = conn.execute(
        f"SELECT event_id FROM ({LATEST_EVENTS_SQL}) ev "
        "WHERE completed AND game_date BETWEEN %s AND %s ORDER BY event_id",
        (start, end),
    ).fetchall()
    return [r[0] for r in rows]


def events_missing_summary(conn, start: date, end: date) -> list[str]:
    rows = conn.execute(
        f"""
        SELECT event_id FROM ({LATEST_EVENTS_SQL}) ev
        WHERE completed AND game_date BETWEEN %s AND %s
          AND NOT EXISTS (
            SELECT 1 FROM raw.espn_game_summary g
            WHERE g.event_id = ev.event_id
              AND COALESCE((g.payload->'header'->'competitions'->0->'status'->'type'->>'completed')::boolean, false)
          )
        ORDER BY event_id
        """,
        (start, end),
    ).fetchall()
    return [r[0] for r in rows]
```

- [ ] **Step 5: 實作 `ingest/pipeline.py`**

```python
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ingest.espn import EspnError, Fetched
from ingest.load import (
    completed_events,
    events_missing_summary,
    insert_keyed,
    insert_snapshot,
    scoreboard_settled,
)

SCHEDULE_AHEAD_DAYS = 14
REFETCH_DAYS = 3
ET = ZoneInfo("America/New_York")


@dataclass
class RunStats:
    counts: dict[str, int] = field(default_factory=dict)
    errors: list[dict] = field(default_factory=list)


def season_bounds(season: int) -> tuple[date, date]:
    return date(season - 1, 10, 1), date(season, 6, 30)


def season_for(day: date) -> int:
    return day.year + 1 if day.month >= 7 else day.year


def today_et() -> date:
    return datetime.now(ET).date()


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _store(conn, stats: RunStats, table: str, fetch: Callable[[], Fetched], key=None) -> None:
    try:
        fetched = fetch()
    except EspnError as exc:
        stats.errors.append(
            {"table": table, "key": None if key is None else str(key), "url": exc.url, "error": str(exc)}
        )
        return
    if key is None:
        insert_snapshot(conn, table, fetched.url, fetched.payload)
        inserted = True
    else:
        inserted = insert_keyed(conn, table, key, fetched.url, fetched.payload)
    conn.commit()
    if inserted:
        stats.counts[table] = stats.counts.get(table, 0) + 1


def _fetch_scoreboards(conn, client, stats: RunStats, days: list[date]) -> None:
    for day in days:
        _store(conn, stats, "espn_scoreboard", lambda d=day: client.scoreboard(d), key=day)


def _fetch_summaries(conn, client, stats: RunStats, event_ids: list[str]) -> None:
    for event_id in event_ids:
        _store(conn, stats, "espn_game_summary", lambda e=event_id: client.summary(e), key=event_id)


def backfill(conn, client, season: int) -> RunStats:
    stats = RunStats()
    start, end = season_bounds(season)
    settled = scoreboard_settled(conn, start, end)
    _fetch_scoreboards(conn, client, stats, [d for d in _days(start, end) if not settled.get(d, False)])
    _fetch_summaries(conn, client, stats, events_missing_summary(conn, start, end))
    return stats


def update(conn, client, today: date) -> RunStats:
    stats = RunStats()
    season_start, _ = season_bounds(season_for(today))
    yesterday = today - timedelta(days=1)

    unsettled_past = [d for d, ok in scoreboard_settled(conn, season_start, yesterday - timedelta(days=1)).items() if not ok]
    window = _days(yesterday, today + timedelta(days=SCHEDULE_AHEAD_DAYS))
    _fetch_scoreboards(conn, client, stats, sorted(set(unsettled_past) | set(window)))

    recent = completed_events(conn, today - timedelta(days=REFETCH_DAYS), today)
    missing = events_missing_summary(conn, season_start, today)
    _fetch_summaries(conn, client, stats, sorted(set(recent) | set(missing)))

    try:
        team_ids = client.teams()
    except EspnError as exc:
        stats.errors.append({"table": "espn_team_roster", "key": None, "url": exc.url, "error": str(exc)})
        team_ids = []
    for team_id in team_ids:
        _store(conn, stats, "espn_team_roster", lambda t=team_id: client.roster(t), key=team_id)

    _store(conn, stats, "espn_injuries", client.injuries)
    _store(conn, stats, "espn_news", client.news)
    return stats
```

- [ ] **Step 6: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_pipeline.py -v`
Expected: 13 passed

- [ ] **Step 7: 執行全部測試**

Run: `venv/bin/pytest -v`
Expected: 全部通過

- [ ] **Step 8: Commit**

```bash
git add ingest/pipeline.py ingest/load.py tests/support.py tests/test_pipeline.py
git commit -m "feat: add resumable backfill and daily update fetch pipeline

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: dbt 專案、`stg_games`、`stg_player_games`

**Files:**
- Create: `ingest/dbt.py`, `warehouse/dbt_project.yml`, `warehouse/profiles.yml`, `warehouse/macros/generate_schema_name.sql`, `warehouse/macros/to_int.sql`, `warehouse/models/staging/_sources.yml`, `warehouse/models/staging/_staging.yml`, `warehouse/models/staging/stg_games.sql`, `warehouse/models/staging/stg_player_games.sql`, `warehouse/tests/assert_team_points_match_score.sql`, `warehouse/tests/assert_shooting_sanity.sql`, `tests/test_staging_games.py`
- Modify: `tests/support.py`（加入 `load_fixtures`）

**Interfaces:**
- Consumes: raw 表、`tests.support.fixture_json`、`truncate_raw`、`ingest.load.insert_keyed`、`insert_snapshot`
- Produces：
  - `ingest.dbt.run_dbt(*args: str, target: str = "dev", capture: bool = False) -> subprocess.CompletedProcess`（使用 venv 裡的 `dbt`，`--project-dir`／`--profiles-dir` 指向 `warehouse/`）
  - `staging.stg_games`：`event_id text, season int, start_time_utc timestamptz, game_date_et date, home_team_id text, away_team_id text, home_score int, away_score int, status text, is_completed bool, game_type text`
  - `staging.stg_player_games`：`event_id, player_id, team_id text, starter bool, did_not_play bool, minutes, fgm, fga, ftm, fta, tpm, tpa, pts, reb, ast, stl, blk, tov, oreb, dreb, pf, plus_minus int, is_double_double bool`
  - dbt macro `to_int(expr)`：字串符合 `^[+-]?[0-9]+$` 才轉 int，否則 NULL
  - `tests.support.load_fixtures(conn, scoreboards=(), summaries=(), rosters=(), injuries=(), news=()) -> None`：參數是 fixture 檔名；scoreboard 的 key 由檔名 `scoreboard_YYYYMMDD.json` 取得、summary 由 `summary_{id}.json` 取得、roster 由 `roster_{team}.json` 取得

- [ ] **Step 1: 在 `tests/support.py` 加入 `load_fixtures`**

```python
from datetime import datetime

from ingest.load import insert_keyed, insert_snapshot


def load_fixtures(conn, scoreboards=(), summaries=(), rosters=(), injuries=(), news=()) -> None:
    for name in scoreboards:
        day = datetime.strptime(name.removeprefix("scoreboard_").removesuffix(".json"), "%Y%m%d").date()
        insert_keyed(conn, "espn_scoreboard", day, f"fixture://{name}", fixture_json(name))
    for name in summaries:
        event_id = name.removeprefix("summary_").removesuffix(".json")
        insert_keyed(conn, "espn_game_summary", event_id, f"fixture://{name}", fixture_json(name))
    for name in rosters:
        team_id = name.removeprefix("roster_").removesuffix(".json")
        insert_keyed(conn, "espn_team_roster", team_id, f"fixture://{name}", fixture_json(name))
    for name in injuries:
        insert_snapshot(conn, "espn_injuries", f"fixture://{name}", fixture_json(name))
    for name in news:
        insert_snapshot(conn, "espn_news", f"fixture://{name}", fixture_json(name))
```

- [ ] **Step 2: 寫失敗的測試 `tests/test_staging_games.py`**

這個測試用 Python 直接解析 fixture JSON 當作預期值，獨立於 dbt SQL。

```python
import copy
from datetime import date

import psycopg
import pytest

from ingest.dbt import run_dbt
from ingest.load import insert_keyed
from tests.support import fixture_json, load_fixtures, truncate_raw

SCOREBOARDS = [
    "scoreboard_20251005.json",
    "scoreboard_20251114.json",
    "scoreboard_20251209.json",
    "scoreboard_20251216.json",
    "scoreboard_20260215.json",
    "scoreboard_20260315.json",
    "scoreboard_20260414.json",
    "scoreboard_20260418.json",
]
SUMMARIES = ["summary_401810831.json", "summary_401810837.json", "summary_401809839.json"]


def dbt_build():
    result = run_dbt("build", target="test", capture=True)
    assert result.returncode == 0, result.stdout[-6000:]


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=SCOREBOARDS, summaries=SUMMARIES)
        dbt_build()
        yield c


def one(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()


def test_game_types_by_date(wh):
    rows = wh.execute(
        "SELECT game_date_et, array_agg(DISTINCT game_type ORDER BY game_type) FROM staging.stg_games GROUP BY 1"
    ).fetchall()
    by_date = dict(rows)
    assert by_date[date(2025, 10, 5)] == ["preseason"]
    assert by_date[date(2025, 11, 14)] == ["cup_group"]
    assert by_date[date(2025, 12, 9)] == ["cup_knockout"]
    assert by_date[date(2025, 12, 16)] == ["cup_final"]
    assert by_date[date(2026, 2, 15)] == ["allstar"]
    assert by_date[date(2026, 3, 15)] == ["regular"]
    assert by_date[date(2026, 4, 14)] == ["playin"]
    assert by_date[date(2026, 4, 18)] == ["playoff"]


def test_late_game_uses_et_date(wh):
    row = one(wh, "SELECT start_time_utc::date, game_date_et FROM staging.stg_games WHERE event_id = '401810837'")
    assert row == (date(2026, 3, 16), date(2026, 3, 15))


def test_game_scores_and_teams(wh):
    row = one(
        wh,
        "SELECT season, home_team_id, away_team_id, home_score, away_score, is_completed "
        "FROM staging.stg_games WHERE event_id = '401810831'",
    )
    assert row == (2026, "25", "16", 116, 103, True)


def expected_player(summary_name: str, player_id: str) -> dict:
    box = fixture_json(summary_name)["boxscore"]["players"]
    for team in box:
        block = team["statistics"][0]
        for athlete in block["athletes"]:
            if athlete["athlete"]["id"] == player_id:
                s = dict(zip(block["keys"], athlete["stats"]))
                fgm, fga = s["fieldGoalsMade-fieldGoalsAttempted"].split("-")
                tpm, tpa = s["threePointFieldGoalsMade-threePointFieldGoalsAttempted"].split("-")
                ftm, fta = s["freeThrowsMade-freeThrowsAttempted"].split("-")
                return {
                    "team_id": team["team"]["id"],
                    "fgm": int(fgm), "fga": int(fga), "tpm": int(tpm), "tpa": int(tpa),
                    "ftm": int(ftm), "fta": int(fta), "pts": int(s["points"]),
                    "reb": int(s["rebounds"]), "ast": int(s["assists"]), "stl": int(s["steals"]),
                    "blk": int(s["blocks"]), "tov": int(s["turnovers"]),
                }
    raise AssertionError(f"{player_id} not in {summary_name}")


def first_player(summary_name: str, played: bool) -> str:
    for team in fixture_json(summary_name)["boxscore"]["players"]:
        for athlete in team["statistics"][0]["athletes"]:
            if bool(athlete["stats"]) == played and athlete.get("didNotPlay", False) != played:
                return athlete["athlete"]["id"]
    raise AssertionError("no matching athlete")


def test_player_stat_parsing_matches_fixture(wh):
    player_id = first_player("summary_401810831.json", played=True)
    expected = expected_player("summary_401810831.json", player_id)
    cols = list(expected)
    row = one(
        wh,
        f"SELECT {', '.join(cols)} FROM staging.stg_player_games WHERE event_id = '401810831' AND player_id = %s",
        (player_id,),
    )
    assert dict(zip(cols, row)) == expected


def test_dnp_player_is_flagged_with_null_stats(wh):
    player_id = first_player("summary_401810831.json", played=False)
    row = one(
        wh,
        "SELECT did_not_play, pts, minutes, is_double_double FROM staging.stg_player_games "
        "WHERE event_id = '401810831' AND player_id = %s",
        (player_id,),
    )
    assert row == (True, None, None, False)


def test_double_double_flag(wh):
    rows = wh.execute(
        "SELECT pts, reb, ast, stl, blk, is_double_double FROM staging.stg_player_games WHERE NOT did_not_play"
    ).fetchall()
    for *cats, flag in rows:
        assert flag == (sum(1 for v in cats if (v or 0) >= 10) >= 2)


def test_latest_summary_wins(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=["scoreboard_20260315.json"], summaries=["summary_401810831.json"])
        player_id = first_player("summary_401810831.json", played=True)
        corrected = copy.deepcopy(fixture_json("summary_401810831.json"))
        for team in corrected["boxscore"]["players"]:
            block = team["statistics"][0]
            reb_idx = block["keys"].index("rebounds")
            for athlete in block["athletes"]:
                if athlete["athlete"]["id"] == player_id:
                    athlete["stats"][reb_idx] = str(int(athlete["stats"][reb_idx]) + 1)
        insert_keyed(c, "espn_game_summary", "401810831", "fixture://corrected", corrected)
        result = run_dbt("run", "--select", "stg_player_games", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]

        row = one(c, "SELECT reb FROM staging.stg_player_games WHERE event_id = '401810831' AND player_id = %s", (player_id,))
        assert row[0] == expected_player("summary_401810831.json", player_id)["reb"] + 1
```

- [ ] **Step 3: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_staging_games.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'ingest.dbt'`

- [ ] **Step 4: 實作 `ingest/dbt.py`**

```python
import subprocess
import sys
from pathlib import Path

WAREHOUSE = Path(__file__).resolve().parent.parent / "warehouse"
DBT = Path(sys.executable).parent / "dbt"


def run_dbt(*args: str, target: str = "dev", capture: bool = False) -> subprocess.CompletedProcess:
    cmd = [str(DBT), *args, "--project-dir", str(WAREHOUSE), "--profiles-dir", str(WAREHOUSE), "--target", target]
    return subprocess.run(cmd, capture_output=capture, text=True)
```

- [ ] **Step 5: 建立 dbt 專案設定**

`warehouse/dbt_project.yml`：

```yaml
name: nba_warehouse
version: "1.0.0"
config-version: 2
profile: nba_warehouse

model-paths: ["models"]
seed-paths: ["seeds"]
test-paths: ["tests"]
macro-paths: ["macros"]

models:
  nba_warehouse:
    +materialized: table
    staging:
      +schema: staging
    mart:
      +schema: mart

seeds:
  nba_warehouse:
    +schema: mart
```

`warehouse/profiles.yml`（連線資訊從環境變數讀；`ingest.config.load_settings()` 會先把 `.env` 載入環境）：

```yaml
nba_warehouse:
  target: dev
  outputs:
    dev:
      type: postgres
      host: "{{ env_var('PG_HOST') }}"
      port: "{{ env_var('PG_PORT') | as_number }}"
      user: "{{ env_var('PG_USER') }}"
      password: "{{ env_var('PG_PASSWORD') }}"
      dbname: "{{ env_var('PG_DB') }}"
      schema: public
      threads: 4
    test:
      type: postgres
      host: "{{ env_var('PG_HOST') }}"
      port: "{{ env_var('PG_PORT') | as_number }}"
      user: "{{ env_var('PG_USER') }}"
      password: "{{ env_var('PG_PASSWORD') }}"
      dbname: "{{ env_var('PG_TEST_DB') }}"
      schema: public
      threads: 4
```

`warehouse/macros/generate_schema_name.sql`（讓 schema 直接叫 `staging`／`mart`，不會變成 `public_staging`）：

```sql
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ custom_schema_name if custom_schema_name else target.schema }}
{%- endmacro %}
```

`warehouse/macros/to_int.sql`：

```sql
{% macro to_int(expr) -%}
    case when ({{ expr }}) ~ '^[+-]?[0-9]+$' then ({{ expr }})::int end
{%- endmacro %}
```

`warehouse/models/staging/_sources.yml`：

```yaml
version: 2

sources:
  - name: raw
    schema: raw
    tables:
      - name: espn_scoreboard
      - name: espn_game_summary
      - name: espn_team_roster
      - name: espn_injuries
      - name: espn_news
```

- [ ] **Step 6: 建立 `warehouse/models/staging/stg_games.sql`**

```sql
-- 比賽類型只能從 scoreboard 判斷（summary header 沒有 type／notes）。
-- 同一場比賽出現在多天的 scoreboard 時（延期），取最新抓取的一筆。
with events as (
    select distinct on (e.value->>'id')
        e.value as ev
    from {{ source('raw', 'espn_scoreboard') }} s
    cross join lateral jsonb_array_elements(s.payload->'events') as e(value)
    order by e.value->>'id', s.fetched_at desc, s.id desc
),

parsed as (
    select
        ev->>'id' as event_id,
        (ev->'season'->>'year')::int as season,
        ev->'season'->>'slug' as season_slug,
        ev->'competitions'->0->'type'->>'abbreviation' as competition_type,
        coalesce(ev->'competitions'->0->'notes'->0->>'headline', '') as headline,
        (ev->>'date')::timestamptz as start_time_utc,
        ev->'status'->'type'->>'name' as status,
        coalesce((ev->'status'->'type'->>'completed')::boolean, false) as is_completed,
        jsonb_path_query_first(ev, '$.competitions[0].competitors[*] ? (@.homeAway == "home")') as home,
        jsonb_path_query_first(ev, '$.competitions[0].competitors[*] ? (@.homeAway == "away")') as away
    from events
)

select
    event_id,
    season,
    start_time_utc,
    (start_time_utc at time zone 'America/New_York')::date as game_date_et,
    home->'team'->>'id' as home_team_id,
    away->'team'->>'id' as away_team_id,
    case when is_completed then {{ to_int("home->>'score'") }} end as home_score,
    case when is_completed then {{ to_int("away->>'score'") }} end as away_score,
    status,
    is_completed,
    case
        when season_slug = 'preseason' then 'preseason'
        when season_slug = 'play-in-season' then 'playin'
        when season_slug = 'post-season' then 'playoff'
        when competition_type = 'ALLSTAR' then 'allstar'
        when competition_type = 'CC' then 'cup_final'
        when headline like 'NBA Cup - Group Play%' then 'cup_group'
        when headline like 'NBA Cup - Quarterfinals%' or headline like 'NBA Cup - Semifinals%' then 'cup_knockout'
        when season_slug = 'regular-season' then 'regular'
    end as game_type
from parsed
```

- [ ] **Step 7: 建立 `warehouse/models/staging/stg_player_games.sql`**

```sql
-- 每場比賽取最新抓取的 summary；stats 陣列依 keys 的順序對應欄位。
with latest as (
    select distinct on (event_id)
        event_id,
        payload
    from {{ source('raw', 'espn_game_summary') }}
    order by event_id, fetched_at desc, id desc
),

athletes as (
    select
        l.event_id,
        t.value->'team'->>'id' as team_id,
        t.value->'statistics'->0->'keys' as stat_keys,
        a.value as athlete
    from latest l
    cross join lateral jsonb_array_elements(l.payload->'boxscore'->'players') as t(value)
    cross join lateral jsonb_array_elements(t.value->'statistics'->0->'athletes') as a(value)
),

keyed as (
    select
        event_id,
        team_id,
        athlete,
        (
            select jsonb_object_agg(k.name, athlete->'stats'->>(k.pos::int - 1))
            from jsonb_array_elements_text(stat_keys) with ordinality as k(name, pos)
        ) as s
    from athletes
),

parsed as (
    select
        event_id,
        athlete->'athlete'->>'id' as player_id,
        team_id,
        coalesce((athlete->>'starter')::boolean, false) as starter,
        coalesce((athlete->>'didNotPlay')::boolean, false)
            or jsonb_array_length(coalesce(athlete->'stats', '[]'::jsonb)) = 0 as did_not_play,
        {{ to_int("s->>'minutes'") }} as minutes,
        {{ to_int("split_part(s->>'fieldGoalsMade-fieldGoalsAttempted', '-', 1)") }} as fgm,
        {{ to_int("split_part(s->>'fieldGoalsMade-fieldGoalsAttempted', '-', 2)") }} as fga,
        {{ to_int("split_part(s->>'freeThrowsMade-freeThrowsAttempted', '-', 1)") }} as ftm,
        {{ to_int("split_part(s->>'freeThrowsMade-freeThrowsAttempted', '-', 2)") }} as fta,
        {{ to_int("split_part(s->>'threePointFieldGoalsMade-threePointFieldGoalsAttempted', '-', 1)") }} as tpm,
        {{ to_int("split_part(s->>'threePointFieldGoalsMade-threePointFieldGoalsAttempted', '-', 2)") }} as tpa,
        {{ to_int("s->>'points'") }} as pts,
        {{ to_int("s->>'rebounds'") }} as reb,
        {{ to_int("s->>'assists'") }} as ast,
        {{ to_int("s->>'steals'") }} as stl,
        {{ to_int("s->>'blocks'") }} as blk,
        {{ to_int("s->>'turnovers'") }} as tov,
        {{ to_int("s->>'offensiveRebounds'") }} as oreb,
        {{ to_int("s->>'defensiveRebounds'") }} as dreb,
        {{ to_int("s->>'fouls'") }} as pf,
        {{ to_int("s->>'plusMinus'") }} as plus_minus
    from keyed
)

select
    *,
    (
        (case when coalesce(pts, 0) >= 10 then 1 else 0 end)
        + (case when coalesce(reb, 0) >= 10 then 1 else 0 end)
        + (case when coalesce(ast, 0) >= 10 then 1 else 0 end)
        + (case when coalesce(stl, 0) >= 10 then 1 else 0 end)
        + (case when coalesce(blk, 0) >= 10 then 1 else 0 end)
    ) >= 2 as is_double_double
from parsed
```

- [ ] **Step 8: 建立 schema 測試與 singular 測試**

`warehouse/models/staging/_staging.yml`：

```yaml
version: 2

models:
  - name: stg_games
    columns:
      - name: event_id
        data_tests: [unique, not_null]
      - name: season
        data_tests: [not_null]
      - name: game_date_et
        data_tests: [not_null]
      - name: game_type
        data_tests:
          - not_null
          - accepted_values:
              arguments:
                values: [preseason, regular, cup_group, cup_knockout, cup_final, allstar, playin, playoff]

  - name: stg_player_games
    data_tests:
      - unique:
          arguments:
            column_name: "event_id || '-' || player_id"
    columns:
      - name: event_id
        data_tests:
          - not_null
          - relationships:
              arguments:
                to: ref('stg_games')
                field: event_id
      - name: player_id
        data_tests: [not_null]
      - name: team_id
        data_tests: [not_null]
```

`warehouse/tests/assert_team_points_match_score.sql`：

```sql
-- 每場已完賽比賽：各隊球員得分加總必須等於比分。
with player_points as (
    select event_id, team_id, sum(coalesce(pts, 0)) as pts
    from {{ ref('stg_player_games') }}
    group by event_id, team_id
),

scores as (
    select event_id, home_team_id as team_id, home_score as score from {{ ref('stg_games') }} where is_completed
    union all
    select event_id, away_team_id, away_score from {{ ref('stg_games') }} where is_completed
)

select p.event_id, p.team_id, p.pts, s.score
from player_points p
join scores s using (event_id, team_id)
where p.pts <> s.score
```

`warehouse/tests/assert_shooting_sanity.sql`：

```sql
select event_id, player_id, fgm, fga, tpm, tpa, ftm, fta
from {{ ref('stg_player_games') }}
where fgm > fga or tpm > fgm or tpa > fga or ftm > fta
```

> 註：dbt 1.10 起 generic test 的參數建議寫在 `arguments:` 底下。如果安裝到的 dbt 版本對 `arguments:` 報錯（包含 `unique` 的 `column_name`），改成把參數直接寫在測試名稱底下（例如 `accepted_values: {values: [...]}`、`unique: {column_name: "..."}`），兩種寫法語意相同；Task 7、Task 8 的 yml 也照同樣方式調整。

- [ ] **Step 9: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_staging_games.py -v`
Expected: 7 passed。若 `dbt build` 失敗，斷言訊息會附上 dbt 輸出的最後 6000 字元。

- [ ] **Step 10: Commit**

```bash
git add ingest/dbt.py warehouse tests/support.py tests/test_staging_games.py
git commit -m "feat: add dbt project with stg_games and stg_player_games

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: staging 快照與名單模型（球員、傷病、新聞）

**Files:**
- Create: `warehouse/models/staging/stg_players.sql`, `warehouse/models/staging/stg_injuries.sql`, `warehouse/models/staging/stg_news.sql`, `warehouse/models/staging/stg_news_athletes.sql`, `tests/test_staging_snapshots.py`
- Modify: `warehouse/models/staging/_staging.yml`

**Interfaces:**
- Consumes: `tests.support.load_fixtures`、`fixture_json`、`truncate_raw`、`ingest.dbt.run_dbt`、`ingest.load.insert_keyed`、`insert_snapshot`
- Produces：
  - `staging.stg_players`：`player_id, display_name, team_id, position, jersey`
  - `staging.stg_injuries`：`snapshot_date date, player_id, team_id, status, short_comment, long_comment, espn_updated_at timestamptz`
  - `staging.stg_news`：`article_id, published_at timestamptz, headline, description, article_type`
  - `staging.stg_news_athletes`：`article_id, player_id`

- [ ] **Step 1: 寫失敗的測試 `tests/test_staging_snapshots.py`**

```python
import copy
import re
from datetime import date

import psycopg
import pytest

from ingest.dbt import run_dbt
from ingest.load import insert_keyed, insert_snapshot
from tests.support import fixture_json, load_fixtures, truncate_raw


def dbt_run_staging():
    result = run_dbt("build", "--select", "staging", target="test", capture=True)
    assert result.returncode == 0, result.stdout[-6000:]


@pytest.fixture
def fresh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        yield c


def test_players_from_roster(fresh):
    load_fixtures(fresh, rosters=["roster_1.json"])
    dbt_run_staging()
    athlete = fixture_json("roster_1.json")["athletes"][0]
    row = fresh.execute(
        "SELECT display_name, team_id, position, jersey FROM staging.stg_players WHERE player_id = %s",
        (athlete["id"],),
    ).fetchone()
    assert row == (athlete["displayName"], "1", athlete["position"]["abbreviation"], athlete.get("jersey"))
    total = fresh.execute("SELECT count(*) FROM staging.stg_players").fetchone()[0]
    assert total == len(fixture_json("roster_1.json")["athletes"])


def test_traded_player_single_row(fresh):
    roster = fixture_json("roster_1.json")
    traded = roster["athletes"][0]
    insert_keyed(fresh, "espn_team_roster", "1", "u", roster)
    insert_keyed(fresh, "espn_team_roster", "2", "u", {"athletes": [traded]})  # 較晚抓到：已在 2 號隊
    dbt_run_staging()
    rows = fresh.execute("SELECT team_id FROM staging.stg_players WHERE player_id = %s", (traded["id"],)).fetchall()
    assert rows == [("2",)]


def test_injuries_parse_player_id_from_link(fresh):
    load_fixtures(fresh, injuries=["injuries.json"])
    dbt_run_staging()
    payload = fixture_json("injuries.json")
    team = payload["injuries"][0]
    entry = team["injuries"][0]
    player_id = re.search(r"/id/(\d+)", entry["athlete"]["links"][0]["href"]).group(1)
    row = fresh.execute(
        "SELECT team_id, status, short_comment FROM staging.stg_injuries WHERE player_id = %s", (player_id,)
    ).fetchone()
    assert row == (team["id"], entry["status"], entry["shortComment"])
    nulls = fresh.execute("SELECT count(*) FROM staging.stg_injuries WHERE player_id IS NULL").fetchone()[0]
    assert nulls == 0


def test_injuries_one_snapshot_per_day(fresh):
    morning = fixture_json("injuries.json")
    evening = copy.deepcopy(morning)
    evening["injuries"][0]["injuries"][0]["status"] = "Evening-Status"
    insert_snapshot(fresh, "espn_injuries", "u", morning)
    insert_snapshot(fresh, "espn_injuries", "u", evening)
    fresh.execute("UPDATE raw.espn_injuries SET fetched_at = '2026-10-02 12:00-04' WHERE id = 1")
    fresh.execute("UPDATE raw.espn_injuries SET fetched_at = '2026-10-02 20:00-04' WHERE id = 2")
    dbt_run_staging()

    dates = fresh.execute("SELECT DISTINCT snapshot_date FROM staging.stg_injuries").fetchall()
    assert dates == [(date(2026, 10, 2),)]
    statuses = fresh.execute("SELECT status FROM staging.stg_injuries").fetchall()
    assert ("Evening-Status",) in statuses


def test_news_dedup_and_athletes(fresh):
    news = fixture_json("news.json")
    insert_snapshot(fresh, "espn_news", "u", news)
    insert_snapshot(fresh, "espn_news", "u", news)  # 隔天抓到同一批文章
    dbt_run_staging()

    articles = fresh.execute("SELECT count(*) FROM staging.stg_news").fetchone()[0]
    assert articles == len({a["id"] for a in news["articles"] if a.get("id") is not None})

    expected = {
        (str(a["id"]), str(c["athleteId"]))
        for a in news["articles"]
        for c in a.get("categories", [])
        if c.get("type") == "athlete" and c.get("athleteId") is not None
    }
    rows = set(fresh.execute("SELECT article_id, player_id FROM staging.stg_news_athletes").fetchall())
    assert rows == expected
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_staging_snapshots.py -v`
Expected: FAIL，`relation "staging.stg_players" does not exist`

- [ ] **Step 3: 建立 `warehouse/models/staging/stg_players.sql`**

```sql
-- 每隊取最新名單；同一球員出現在多隊（交易後兩隊名單抓取時間不同）時，取較新抓取的球隊。
with latest as (
    select distinct on (team_id)
        team_id,
        fetched_at,
        payload
    from {{ source('raw', 'espn_team_roster') }}
    order by team_id, fetched_at desc, id desc
),

athletes as (
    select l.team_id, l.fetched_at, a.value as athlete
    from latest l
    cross join lateral jsonb_array_elements(l.payload->'athletes') as a(value)
)

select distinct on (athlete->>'id')
    athlete->>'id' as player_id,
    athlete->>'displayName' as display_name,
    team_id,
    athlete->'position'->>'abbreviation' as position,
    athlete->>'jersey' as jersey
from athletes
order by athlete->>'id', fetched_at desc
```

- [ ] **Step 4: 建立 `warehouse/models/staging/stg_injuries.sql`**

```sql
-- 每個美東日期取最後一次快照；ESPN 傷病資料的 athlete 沒有 id，從球員頁連結解析。
with snapshots as (
    select distinct on ((fetched_at at time zone 'America/New_York')::date)
        (fetched_at at time zone 'America/New_York')::date as snapshot_date,
        payload
    from {{ source('raw', 'espn_injuries') }}
    order by (fetched_at at time zone 'America/New_York')::date, fetched_at desc, id desc
),

entries as (
    select
        s.snapshot_date,
        t.value->>'id' as team_id,
        i.value as injury
    from snapshots s
    cross join lateral jsonb_array_elements(s.payload->'injuries') as t(value)
    cross join lateral jsonb_array_elements(t.value->'injuries') as i(value)
),

parsed as (
    select
        snapshot_date,
        substring(injury->'athlete'->'links'->0->>'href' from '/id/([0-9]+)') as player_id,
        team_id,
        injury->>'status' as status,
        injury->>'shortComment' as short_comment,
        injury->>'longComment' as long_comment,
        (injury->>'date')::timestamptz as espn_updated_at
    from entries
)

select distinct on (snapshot_date, player_id) *
from parsed
where player_id is not null
order by snapshot_date, player_id, espn_updated_at desc
```

- [ ] **Step 5: 建立 `warehouse/models/staging/stg_news.sql`**

```sql
with articles as (
    select distinct on (a.value->>'id')
        a.value as article
    from {{ source('raw', 'espn_news') }} r
    cross join lateral jsonb_array_elements(r.payload->'articles') as a(value)
    where a.value->>'id' is not null
    order by a.value->>'id', r.fetched_at desc, r.id desc
)

select
    article->>'id' as article_id,
    (article->>'published')::timestamptz as published_at,
    article->>'headline' as headline,
    article->>'description' as description,
    article->>'type' as article_type
from articles
```

- [ ] **Step 6: 建立 `warehouse/models/staging/stg_news_athletes.sql`**

```sql
with articles as (
    select distinct on (a.value->>'id')
        a.value as article
    from {{ source('raw', 'espn_news') }} r
    cross join lateral jsonb_array_elements(r.payload->'articles') as a(value)
    where a.value->>'id' is not null
    order by a.value->>'id', r.fetched_at desc, r.id desc
)

select distinct
    article->>'id' as article_id,
    c.value->>'athleteId' as player_id
from articles
cross join lateral jsonb_array_elements(coalesce(article->'categories', '[]'::jsonb)) as c(value)
where c.value->>'type' = 'athlete'
  and c.value->>'athleteId' is not null
```

- [ ] **Step 7: 在 `warehouse/models/staging/_staging.yml` 的 `models:` 底下加入**

```yaml
  - name: stg_players
    columns:
      - name: player_id
        data_tests: [unique, not_null]
      - name: team_id
        data_tests: [not_null]

  - name: stg_injuries
    data_tests:
      - unique:
          arguments:
            column_name: "snapshot_date || '-' || player_id"
    columns:
      - name: snapshot_date
        data_tests: [not_null]
      - name: player_id
        data_tests: [not_null]

  - name: stg_news
    columns:
      - name: article_id
        data_tests: [unique, not_null]

  - name: stg_news_athletes
    data_tests:
      - unique:
          arguments:
            column_name: "article_id || '-' || player_id"
```

- [ ] **Step 8: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_staging_snapshots.py tests/test_staging_games.py -v`
Expected: 12 passed

- [ ] **Step 9: Commit**

```bash
git add warehouse/models/staging tests/test_staging_snapshots.py
git commit -m "feat: add staging models for players, injuries and news

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: fantasy 週 seed 與 mart

**Files:**
- Create: `warehouse/seeds/fantasy_weeks.csv`, `warehouse/seeds/_seeds.yml`, `warehouse/models/mart/dim_fantasy_week.sql`, `warehouse/models/mart/fct_player_game.sql`, `warehouse/models/mart/fct_player_week.sql`, `warehouse/models/mart/fct_team_week_schedule.sql`, `warehouse/models/mart/_mart.yml`, `tests/test_mart.py`

**Interfaces:**
- Consumes: `staging.stg_games`、`staging.stg_player_games`
- Produces：
  - `mart.fantasy_weeks`（seed）／`mart.dim_fantasy_week`：`season int, week_num int, start_date date, end_date date`
  - `mart.fct_player_game`：`event_id, player_id, team_id, season, week_num, game_date_et, game_type, minutes, fgm, fga, ftm, fta, tpm, tpa, pts, reb, ast, stl, blk, tov, is_double_double`
  - `mart.fct_player_week`：`season, week_num, player_id, games_played, fgm, fga, ftm, fta, tpm, tpa, pts, reb, ast, stl, blk, tov, dd`
  - `mart.fct_team_week_schedule`：`season, week_num, team_id, games_scheduled`

- [ ] **Step 1: 產生 seed `warehouse/seeds/fantasy_weeks.csv`**

季別起訖來自 spec 第 3 節（實測）：每季從開幕日所在週的週一，到最後一個例行賽日（都是週日），每季剛好 25 週。只執行這一次，之後要調整合併週就直接改 CSV。

```bash
mkdir -p warehouse/seeds
venv/bin/python - <<'EOF'
from datetime import date, timedelta
seasons = {2025: (date(2024, 10, 22), date(2025, 4, 13)),
           2026: (date(2025, 10, 21), date(2026, 4, 12)),
           2027: (date(2026, 10, 20), date(2027, 4, 11))}
lines = ["season,week_num,start_date,end_date"]
for season, (opening, last) in seasons.items():
    start, week = opening - timedelta(days=opening.weekday()), 1
    while start <= last:
        lines.append(f"{season},{week},{start},{start + timedelta(days=6)}")
        start, week = start + timedelta(days=7), week + 1
open("warehouse/seeds/fantasy_weeks.csv", "w").write("\n".join(lines) + "\n")
EOF
wc -l warehouse/seeds/fantasy_weeks.csv
head -2 warehouse/seeds/fantasy_weeks.csv
tail -1 warehouse/seeds/fantasy_weeks.csv
```

Expected: `76`（表頭 + 75 週）；第一週 `2025,1,2024-10-21,2024-10-27`；最後一行 `2027,25,2027-04-05,2027-04-11`。

`warehouse/seeds/_seeds.yml`：

```yaml
version: 2

seeds:
  - name: fantasy_weeks
    config:
      column_types:
        season: integer
        week_num: integer
        start_date: date
        end_date: date
```

- [ ] **Step 2: 寫失敗的測試 `tests/test_mart.py`**

```python
from datetime import date

import psycopg
import pytest

from ingest.dbt import run_dbt
from tests.support import fixture_json, load_fixtures, truncate_raw

SCOREBOARDS = ["scoreboard_20251216.json", "scoreboard_20260215.json", "scoreboard_20260315.json"]
SUMMARIES = ["summary_401810831.json", "summary_401810837.json", "summary_401809839.json"]


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=SCOREBOARDS, summaries=SUMMARIES)
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]
        yield c


def test_weeks_are_monday_to_sunday(wh):
    rows = wh.execute("SELECT season, count(*), min(start_date), max(end_date) FROM mart.dim_fantasy_week GROUP BY 1 ORDER BY 1").fetchall()
    assert rows == [
        (2025, 25, date(2024, 10, 21), date(2025, 4, 13)),
        (2026, 25, date(2025, 10, 20), date(2026, 4, 12)),
        (2027, 25, date(2026, 10, 19), date(2027, 4, 11)),
    ]
    bad = wh.execute(
        "SELECT count(*) FROM mart.dim_fantasy_week WHERE extract(isodow FROM start_date) <> 1 OR end_date - start_date <> 6"
    ).fetchone()[0]
    assert bad == 0


def test_week_assignment(wh):
    # 2026-03-15（週日）屬於 2026-03-09 開始的那週；UTC 已跨日的 401810837 也要在同一週
    week = wh.execute(
        "SELECT week_num FROM mart.dim_fantasy_week WHERE season = 2026 AND start_date = '2026-03-09'"
    ).fetchone()[0]
    rows = wh.execute(
        "SELECT DISTINCT event_id, week_num FROM mart.fct_player_game WHERE event_id IN ('401810831', '401810837')"
    ).fetchall()
    assert sorted(rows) == [("401810831", week), ("401810837", week)]


def test_cup_final_and_allstar_excluded(wh):
    types = {r[0] for r in wh.execute("SELECT DISTINCT game_type FROM mart.fct_player_game").fetchall()}
    assert types == {"regular"}
    staged = wh.execute("SELECT count(*) FROM staging.stg_player_games WHERE event_id = '401809839'").fetchone()[0]
    assert staged > 0  # 冠軍戰仍保留在 staging


def test_player_week_totals_and_dnp(wh):
    box = fixture_json("summary_401810831.json")["boxscore"]["players"]
    block = box[0]["statistics"][0]
    played = next(a for a in block["athletes"] if a["stats"])
    s = dict(zip(block["keys"], played["stats"]))
    fgm, fga = (int(x) for x in s["fieldGoalsMade-fieldGoalsAttempted"].split("-"))

    row = wh.execute(
        "SELECT games_played, pts, fgm, fga FROM mart.fct_player_week WHERE season = 2026 AND player_id = %s "
        "AND week_num = (SELECT week_num FROM mart.dim_fantasy_week WHERE season = 2026 AND start_date = '2026-03-09')",
        (played["athlete"]["id"],),
    ).fetchone()
    assert row == (1, int(s["points"]), fgm, fga)

    dnp_ids = [a["athlete"]["id"] for t in box for a in t["statistics"][0]["athletes"] if not a["stats"]]
    dnp_rows = wh.execute("SELECT count(*) FROM mart.fct_player_game WHERE player_id = ANY(%s) AND event_id = '401810831'", (dnp_ids,)).fetchone()[0]
    assert dnp_rows == 0


def test_team_week_schedule(wh):
    rows = wh.execute(
        "SELECT team_id, games_scheduled FROM mart.fct_team_week_schedule WHERE season = 2026 "
        "AND week_num = (SELECT week_num FROM mart.dim_fantasy_week WHERE season = 2026 AND start_date = '2026-03-09')"
    ).fetchall()
    # fixture 只有 2026-03-15 這天：7 場例行賽 → 14 支球隊各 1 場
    assert len(rows) == 14
    assert {g for _, g in rows} == {1}
```

- [ ] **Step 3: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_mart.py -v`
Expected: FAIL，`relation "mart.dim_fantasy_week" does not exist`

- [ ] **Step 4: 建立 mart 模型**

`warehouse/models/mart/dim_fantasy_week.sql`：

```sql
select season, week_num, start_date, end_date
from {{ ref('fantasy_weeks') }}
```

`warehouse/models/mart/fct_player_game.sql`：

```sql
-- 只計入 fantasy 認列的比賽：一般例行賽與 NBA 盃小組賽、八強、四強；排除未上場。
select
    pg.event_id,
    pg.player_id,
    pg.team_id,
    g.season,
    w.week_num,
    g.game_date_et,
    g.game_type,
    pg.minutes,
    pg.fgm,
    pg.fga,
    pg.ftm,
    pg.fta,
    pg.tpm,
    pg.tpa,
    pg.pts,
    pg.reb,
    pg.ast,
    pg.stl,
    pg.blk,
    pg.tov,
    pg.is_double_double
from {{ ref('stg_player_games') }} pg
join {{ ref('stg_games') }} g on g.event_id = pg.event_id
left join {{ ref('dim_fantasy_week') }} w
    on w.season = g.season
   and g.game_date_et between w.start_date and w.end_date
where g.game_type in ('regular', 'cup_group', 'cup_knockout')
  and not pg.did_not_play
```

`warehouse/models/mart/fct_player_week.sql`：

```sql
-- 命中率只存分子／分母；H2H 的命中率要用整週總和相除。
select
    season,
    week_num,
    player_id,
    count(*) as games_played,
    sum(fgm) as fgm,
    sum(fga) as fga,
    sum(ftm) as ftm,
    sum(fta) as fta,
    sum(tpm) as tpm,
    sum(tpa) as tpa,
    sum(pts) as pts,
    sum(reb) as reb,
    sum(ast) as ast,
    sum(stl) as stl,
    sum(blk) as blk,
    sum(tov) as tov,
    count(*) filter (where is_double_double) as dd
from {{ ref('fct_player_game') }}
group by season, week_num, player_id
```

`warehouse/models/mart/fct_team_week_schedule.sql`：

```sql
-- 含未開打的比賽，用來推算每位球員每週可出賽場數。
with games as (
    select season, game_date_et, home_team_id, away_team_id
    from {{ ref('stg_games') }}
    where game_type in ('regular', 'cup_group', 'cup_knockout')
      and status not in ('STATUS_POSTPONED', 'STATUS_CANCELED')
),

team_games as (
    select season, game_date_et, home_team_id as team_id from games
    union all
    select season, game_date_et, away_team_id from games
)

select
    tg.season,
    w.week_num,
    tg.team_id,
    count(*) as games_scheduled
from team_games tg
join {{ ref('dim_fantasy_week') }} w
    on w.season = tg.season
   and tg.game_date_et between w.start_date and w.end_date
group by tg.season, w.week_num, tg.team_id
```

`warehouse/models/mart/_mart.yml`：

```yaml
version: 2

models:
  - name: dim_fantasy_week
    data_tests:
      - unique:
          arguments:
            column_name: "season || '-' || week_num"

  - name: fct_player_game
    data_tests:
      - unique:
          arguments:
            column_name: "event_id || '-' || player_id"
    columns:
      - name: week_num
        data_tests: [not_null]

  - name: fct_player_week
    data_tests:
      - unique:
          arguments:
            column_name: "season || '-' || week_num || '-' || player_id"

  - name: fct_team_week_schedule
    data_tests:
      - unique:
          arguments:
            column_name: "season || '-' || week_num || '-' || team_id"
```

- [ ] **Step 5: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_mart.py -v`
Expected: 5 passed

- [ ] **Step 6: 執行全部測試**

Run: `venv/bin/pytest -v`
Expected: 全部通過

- [ ] **Step 7: Commit**

```bash
git add warehouse/seeds warehouse/models/mart tests/test_mart.py
git commit -m "feat: add fantasy week seed and weekly mart models

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: `nba` CLI、備份、執行狀態與結束碼

**Files:**
- Create: `ingest/backup.py`, `ingest/cli.py`, `tests/test_backup.py`, `tests/test_cli.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: `ingest.pipeline.backfill`、`update`、`today_et`、`RunStats`；`ingest.load.start_run`、`finish_run`；`ingest.dbt.run_dbt`；`ingest.espn.EspnClient`；`ingest.config.load_settings`
- Produces：
  - `ingest.backup.BACKUP_DIR: Path`（repo 根目錄下的 `backups/`）、`KEEP = 14`
  - `ingest.backup.backup_db(settings, backup_dir: Path = BACKUP_DIR, now: datetime | None = None) -> Path`（`docker compose exec -T db pg_dump -Fc`，失敗時刪掉不完整的檔案並 raise `subprocess.CalledProcessError`）
  - `ingest.backup.prune(backup_dir: Path, keep: int) -> list[Path]`（回傳被刪掉的檔案）
  - `ingest.cli.app`（typer）：`nba db up`、`nba backfill --season N`、`nba update`、`nba backup`
  - 狀態規則：有抓取錯誤 → `partial`；`dbt seed`／`dbt run` 失敗 → `failed`，不跑 test、不備份；`dbt test` 失敗 → `failed`，照常備份（僅 update）；備份失敗 → `failed`；非預期例外 → `failed` 後再拋出。結束碼：`success` 為 0，其餘為 1。

- [ ] **Step 1: 寫失敗的測試 `tests/test_backup.py`**

```python
from datetime import datetime

from ingest.backup import prune


def test_prune_keeps_newest(tmp_path):
    for day in range(1, 18):
        (tmp_path / f"nba_202610{day:02d}_030000.dump").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("keep me")

    removed = prune(tmp_path, keep=14)

    assert [p.name for p in removed] == [f"nba_202610{d:02d}_030000.dump" for d in (1, 2, 3)]
    remaining = sorted(p.name for p in tmp_path.glob("nba_*.dump"))
    assert remaining[0] == "nba_20261004_030000.dump"
    assert len(remaining) == 14
    assert (tmp_path / "notes.txt").exists()
```

- [ ] **Step 2: 寫失敗的測試 `tests/test_cli.py`**

```python
import subprocess

import pytest
from typer.testing import CliRunner

import ingest.cli as cli
from ingest import pipeline
from ingest.pipeline import RunStats

runner = CliRunner()


@pytest.fixture
def env(monkeypatch, settings, test_db, conn):
    monkeypatch.setenv("PG_DB", test_db)
    monkeypatch.setattr(cli, "EspnClient", lambda *a, **k: object())
    calls = {"dbt": [], "backup": 0}

    def fake_dbt(*args, **kwargs):
        calls["dbt"].append(args[0])
        code = calls.get("dbt_fail", {}).get(args[0], 0)
        return subprocess.CompletedProcess(args, code)

    def fake_backup(settings):
        calls["backup"] += 1
        if calls.get("backup_fail"):
            raise subprocess.CalledProcessError(1, "pg_dump")

    monkeypatch.setattr(cli, "run_dbt", fake_dbt)
    monkeypatch.setattr(cli, "backup_db", fake_backup)
    return calls


def last_run(conn):
    return conn.execute(
        "SELECT command, args, status, counts, errors FROM raw.ingest_run ORDER BY id DESC LIMIT 1"
    ).fetchone()


def test_update_success(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({"espn_news": 1}, []))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0, result.output
    assert env["dbt"] == ["seed", "run", "test"]
    assert env["backup"] == 1
    assert last_run(conn)[2:4] == ("success", {"espn_news": 1})


def test_update_with_fetch_errors_is_partial(env, conn, monkeypatch):
    err = {"table": "espn_game_summary", "key": "1", "url": "u", "error": "u: HTTP 500"}
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({}, [err]))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    assert last_run(conn)[2] == "partial"
    assert last_run(conn)[4] == [err]
    assert "HTTP 500" in result.output
    assert env["dbt"] == ["seed", "run", "test"]


def test_dbt_run_failure_skips_test_and_backup(env, conn, monkeypatch):
    env["dbt_fail"] = {"run": 1}
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    assert env["dbt"] == ["seed", "run"]
    assert env["backup"] == 0
    assert last_run(conn)[2] == "failed"


def test_dbt_test_failure_still_backs_up(env, conn, monkeypatch):
    env["dbt_fail"] = {"test": 1}
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    assert env["backup"] == 1
    assert last_run(conn)[2] == "failed"


def test_backup_failure_marks_failed(env, conn, monkeypatch):
    env["backup_fail"] = True
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    assert last_run(conn)[2] == "failed"
    assert "backup" in last_run(conn)[4][-1]["table"]


def test_backfill_does_not_back_up(env, conn, monkeypatch):
    seen = {}

    def fake_backfill(c, client, season):
        seen["season"] = season
        return RunStats({"espn_scoreboard": 2}, [])

    monkeypatch.setattr(pipeline, "backfill", fake_backfill)
    result = runner.invoke(cli.app, ["backfill", "--season", "2025"])
    assert result.exit_code == 0, result.output
    assert seen == {"season": 2025}
    assert env["backup"] == 0
    assert last_run(conn)[:3] == ("backfill", {"season": 2025}, "success")


def test_unexpected_exception_marks_failed(env, conn, monkeypatch):
    def boom(c, client, today):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(pipeline, "update", boom)
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code != 0
    assert last_run(conn)[2] == "failed"
```

- [ ] **Step 3: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_backup.py tests/test_cli.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'ingest.backup'`

- [ ] **Step 4: 實作 `ingest/backup.py`**

```python
import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUP_DIR = ROOT / "backups"
KEEP = 14


def prune(backup_dir: Path, keep: int) -> list[Path]:
    dumps = sorted(backup_dir.glob("nba_*.dump"))
    removed = dumps[:-keep] if len(dumps) > keep else []
    for path in removed:
        path.unlink()
    return removed


def backup_db(settings, backup_dir: Path = BACKUP_DIR, now: datetime | None = None) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    path = backup_dir / f"nba_{(now or datetime.now()):%Y%m%d_%H%M%S}.dump"
    cmd = ["docker", "compose", "exec", "-T", "db", "pg_dump", "-U", settings.pg_user, "-d", settings.pg_db, "-Fc"]
    try:
        with path.open("wb") as f:
            subprocess.run(cmd, stdout=f, check=True, cwd=ROOT)
    except subprocess.CalledProcessError:
        path.unlink(missing_ok=True)
        raise
    prune(backup_dir, KEEP)
    return path
```

- [ ] **Step 5: 實作 `ingest/cli.py`**

```python
import subprocess
from collections.abc import Callable

import psycopg
import typer
from alembic import command as alembic_command
from alembic.config import Config

from ingest import pipeline
from ingest.backup import backup_db
from ingest.config import load_settings
from ingest.dbt import run_dbt
from ingest.espn import EspnClient
from ingest.load import finish_run, start_run
from ingest.pipeline import RunStats

app = typer.Typer(no_args_is_help=True, help="NBA fantasy 資料倉儲")
db_app = typer.Typer(help="資料庫 migration")
app.add_typer(db_app, name="db")


@db_app.command("up")
def db_up() -> None:
    """執行 alembic upgrade head。"""
    alembic_command.upgrade(Config("alembic.ini"), "head")


@app.command()
def backfill(season: int = typer.Option(..., help="結束年份，例如 2026 代表 2025-26 季")) -> None:
    """回填整季：逐日賽程 → 已完賽比賽 summary → dbt。可中斷後接續執行。"""
    code = _run("backfill", {"season": season}, lambda conn, client: pipeline.backfill(conn, client, season), backup=False)
    raise typer.Exit(code)


@app.command()
def update() -> None:
    """每日更新：賽程、summary、名單、傷病、新聞 → dbt → 備份。"""
    today = pipeline.today_et()
    code = _run("update", {"today": today.isoformat()}, lambda conn, client: pipeline.update(conn, client, today), backup=True)
    raise typer.Exit(code)


@app.command()
def backup() -> None:
    """pg_dump 到 backups/，保留最近 14 份。"""
    typer.echo(backup_db(load_settings()))


def _run(command: str, args: dict, job: Callable[..., RunStats], backup: bool) -> int:
    settings = load_settings()
    with psycopg.connect(settings.dsn()) as conn:
        run_id = start_run(conn, command, args)
        conn.commit()
        stats = RunStats()
        status = "failed"
        try:
            stats = job(conn, EspnClient(settings.espn_base_url))
            status = "partial" if stats.errors else "success"
            if run_dbt("seed").returncode != 0 or run_dbt("run").returncode != 0:
                status = "failed"
            else:
                if run_dbt("test").returncode != 0:
                    status = "failed"
                if backup:
                    try:
                        backup_db(settings)
                    except subprocess.CalledProcessError as exc:
                        stats.errors.append({"table": "backup", "key": None, "url": None, "error": str(exc)})
                        status = "failed"
        finally:
            conn.rollback()
            finish_run(conn, run_id, status, stats.counts, stats.errors)
            conn.commit()
    _print_summary(status, stats)
    return 0 if status == "success" else 1


def _print_summary(status: str, stats: RunStats) -> None:
    typer.echo(f"status: {status}")
    for table, n in sorted(stats.counts.items()):
        typer.echo(f"  {table}: +{n}")
    if stats.errors:
        typer.echo(f"errors ({len(stats.errors)}):")
        for err in stats.errors[:20]:
            typer.echo(f"  [{err['table']}] {err['error']}")
        if len(stats.errors) > 20:
            typer.echo(f"  ... 其餘 {len(stats.errors) - 20} 筆見 raw.ingest_run.errors")
```

- [ ] **Step 6: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_backup.py tests/test_cli.py -v`
Expected: 8 passed

- [ ] **Step 7: 實際確認 `nba` 指令與備份可用**

```bash
venv/bin/nba --help
venv/bin/nba db up
venv/bin/nba backup
ls backups/
```

Expected: help 列出 `db`、`backfill`、`update`、`backup`；`backups/` 出現一個 `nba_YYYYMMDD_HHMMSS.dump`。

- [ ] **Step 8: 更新 `README.md`**

把 `## 安裝` 區塊裡的 `venv/bin/alembic upgrade head ...` 那一行換成 `venv/bin/nba db up`，並在 `## ⚠️ 資料遺失警告` 之前加入：

````markdown
## 指令

| 指令 | 作用 |
|---|---|
| `venv/bin/nba db up` | 執行 migration（建立／升級 raw schema） |
| `venv/bin/nba backfill --season 2026` | 回填整季（`season` 為結束年份：2025 = 2024-25）。可中斷後接續執行 |
| `venv/bin/nba backfill --season 2027` | 開季前抓下 2026-27 整季賽程 |
| `venv/bin/nba update` | 每日更新：賽程、summary、名單、傷病、新聞 → dbt → 備份 |
| `venv/bin/nba backup` | `pg_dump` 到 `backups/`，保留最近 14 份 |

每次執行都記錄在 `raw.ingest_run`；結束碼非 0 代表 `partial` 或 `failed`，錯誤明細在該表的 `errors` 欄位。

## 分層

| schema | 管理 | 內容 |
|---|---|---|
| `raw` | Alembic（`migrations/`） | ESPN 原始回傳（JSONB），只新增不覆蓋 |
| `staging` | dbt（`warehouse/models/staging`） | `stg_games`、`stg_player_games`、`stg_players`、`stg_injuries`、`stg_news`、`stg_news_athletes` |
| `mart` | dbt（`warehouse/models/mart`） | `dim_fantasy_week`、`fct_player_game`、`fct_player_week`、`fct_team_week_schedule` |

fantasy 週定義在 `warehouse/seeds/fantasy_weeks.csv`（美東時間週一至週日）；聯盟有合併週時直接改這個檔案。

## 備份還原

```bash
docker compose exec -T db pg_restore -U nba -d nba --clean --if-exists < backups/nba_YYYYMMDD_HHMMSS.dump
```

## 測試

```bash
venv/bin/pytest
```

測試使用同一個容器裡的 `nba_test` database，第一次執行時會自動建立。
````

- [ ] **Step 9: Commit**

```bash
git add ingest/backup.py ingest/cli.py tests/test_backup.py tests/test_cli.py README.md
git commit -m "feat: add nba CLI with run tracking, dbt orchestration and backups

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: 真實回填與 sportsdataverse 交叉驗證（驗收）

**Files:**
- Create: `scripts/crosscheck_sdv.py`
- Modify: `README.md`

**Interfaces:**
- Consumes: 正式 DB 的 `staging.stg_games`、`staging.stg_player_games`；`ingest.config.load_settings`
- Produces：`scripts/crosscheck_sdv.py --season N`：下載 sportsdataverse 的 `player_box_{N}.csv` 到 `data/cache/`（gitignore），在「球員 × 比賽」層級和倉儲比對，寫出 `reports/crosscheck_{N}.md`（gitignore），並在終端機印出摘要。只做比對，不寫入倉儲。

- [ ] **Step 1: 回填兩季**

每季大約 1,500 次請求（逐日賽程約 270 次 + 約 1,300 場比賽），每秒 1 次，約 25 分鐘。用 `run_in_background` 或另開終端機執行：

```bash
venv/bin/nba backfill --season 2025
venv/bin/nba backfill --season 2026
venv/bin/nba backfill --season 2027
```

Expected: 三次都 `status: success`。若是 `partial`，再執行一次同樣的指令補抓（已完成的部分會跳過）。

- [ ] **Step 2: 執行一次每日更新**

```bash
venv/bin/nba update
```

Expected: `status: success`；`espn_team_roster`、`espn_injuries`、`espn_news` 都有新增；`backups/` 多一個備份檔。

- [ ] **Step 3: 檢查數量是否合理**

```bash
docker compose exec -T db psql -U nba -d nba -c "
SELECT season, game_type, count(*) FROM staging.stg_games GROUP BY 1, 2 ORDER BY 1, 2;"
docker compose exec -T db psql -U nba -d nba -c "
SELECT season, count(DISTINCT week_num) AS weeks, sum(games_played) AS player_games FROM mart.fct_player_week GROUP BY 1 ORDER BY 1;"
docker compose exec -T db psql -U nba -d nba -c "
SELECT season, count(*) FROM mart.fct_team_week_schedule GROUP BY 1 ORDER BY 1;"
```

Expected: 2025、2026 兩季的 `regular + cup_group + cup_knockout` 各約 1,230 場（NBA 盃小組賽與八強、四強本來就算在 82 場例行賽內；冠軍戰是額外的第 83 場），`cup_final` 各 1 場、`allstar` 各數場；`mart.fct_player_week` 兩季各 25 週；2027 的 `fct_team_week_schedule` 約 30 隊 × 25 週。

- [ ] **Step 4: 建立 `scripts/crosscheck_sdv.py`**

```python
"""與 sportsdataverse 的 ESPN player box CSV 交叉比對（僅驗證，不寫入倉儲）。"""
import argparse
import csv
from collections import Counter
from pathlib import Path

import httpx
import psycopg

from ingest.config import load_settings

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
REPORTS = ROOT / "reports"
SDV_URL = (
    "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
    "espn_nba_player_boxscores/player_box_{season}.csv"
)
STATS = {
    "pts": "points",
    "reb": "rebounds",
    "ast": "assists",
    "stl": "steals",
    "blk": "blocks",
    "tov": "turnovers",
    "fgm": "field_goals_made",
    "fga": "field_goals_attempted",
    "tpm": "three_point_field_goals_made",
    "tpa": "three_point_field_goals_attempted",
    "ftm": "free_throws_made",
    "fta": "free_throws_attempted",
}
LIST_LIMIT = 50


def download(season: int) -> Path:
    path = CACHE / f"player_box_{season}.csv"
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with httpx.stream("GET", SDV_URL.format(season=season), follow_redirects=True, timeout=300) as r:
            r.raise_for_status()
            with path.open("wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
    return path


def to_int(value: str) -> int | None:
    try:
        return int(float(value))
    except ValueError:
        return None


def load_sdv(path: Path) -> dict[tuple[str, str], dict]:
    rows = {}
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            if row["season_type"] != "2" or row["did_not_play"].lower() == "true" or not row["minutes"]:
                continue
            rows[(row["game_id"], row["athlete_id"])] = {k: to_int(row[col]) for k, col in STATS.items()}
    return rows


def load_ours(conn, season: int) -> tuple[dict[tuple[str, str], dict], dict[str, str]]:
    cols = ", ".join(f"pg.{k}" for k in STATS)
    rows = conn.execute(
        f"""
        SELECT pg.event_id, pg.player_id, {cols}
        FROM staging.stg_player_games pg
        JOIN staging.stg_games g ON g.event_id = pg.event_id
        WHERE g.season = %s AND g.game_type NOT IN ('preseason', 'playin', 'playoff') AND NOT pg.did_not_play
        """,
        (season,),
    ).fetchall()
    ours = {(r[0], r[1]): dict(zip(STATS, r[2:])) for r in rows}
    game_types = dict(conn.execute("SELECT event_id, game_type FROM staging.stg_games WHERE season = %s", (season,)).fetchall())
    return ours, game_types


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--season", type=int, required=True)
    season = parser.parse_args().season

    sdv = load_sdv(download(season))
    with psycopg.connect(load_settings().dsn()) as conn:
        ours, game_types = load_ours(conn, season)

    only_sdv = sorted(set(sdv) - set(ours))
    only_ours = sorted(set(ours) - set(sdv))
    both = sorted(set(sdv) & set(ours))
    diffs = [
        (key, stat, sdv[key][stat], ours[key][stat])
        for key in both
        for stat in STATS
        if sdv[key][stat] != ours[key][stat]
    ]
    only_sdv_types = Counter(game_types.get(game_id, "not_in_warehouse") for game_id, _ in only_sdv)
    only_ours_types = Counter(game_types.get(game_id, "?") for game_id, _ in only_ours)

    lines = [
        f"# 交叉比對：{season} 季（倉儲 vs. sportsdataverse player_box_{season}.csv）",
        "",
        "比對粒度：球員 × 比賽。sportsdataverse 取 `season_type = 2` 且有上場；倉儲取 preseason／playin／playoff 以外且有上場。",
        "",
        "| 項目 | 筆數 |",
        "|---|---|",
        f"| sportsdataverse 球員場次 | {len(sdv)} |",
        f"| 倉儲球員場次 | {len(ours)} |",
        f"| 兩邊都有 | {len(both)} |",
        f"| 只在 sportsdataverse | {len(only_sdv)} |",
        f"| 只在倉儲 | {len(only_ours)} |",
        f"| 兩邊都有但數值不同（球員場次 × 欄位） | {len(diffs)} |",
        "",
        "## 只在 sportsdataverse，依倉儲比賽類型分類",
        "",
        *[f"- `{t}`：{n}" for t, n in only_sdv_types.most_common()],
        "",
        "## 只在倉儲，依比賽類型分類",
        "",
        *[f"- `{t}`：{n}" for t, n in only_ours_types.most_common()],
        "",
        f"## 數值差異（最多列 {LIST_LIMIT} 筆）",
        "",
        "| game_id | athlete_id | 欄位 | sportsdataverse | 倉儲 |",
        "|---|---|---|---|---|",
        *[f"| {k[0]} | {k[1]} | {stat} | {a} | {b} |" for k, stat, a, b in diffs[:LIST_LIMIT]],
    ]
    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"crosscheck_{season}.md"
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:14]))
    print(f"\nreport: {out}")


if __name__ == "__main__":
    main()
```

- [ ] **Step 5: 執行交叉比對**

```bash
venv/bin/python scripts/crosscheck_sdv.py --season 2025
venv/bin/python scripts/crosscheck_sdv.py --season 2026
```

Expected: 兩份報告都產出。判讀方式（spec 成功標準第 2 條）：
- 「只在 sportsdataverse」或「只在倉儲」的筆數，應該集中在 `cup_final`、`allstar` 這類已知的比賽類型差異。
- 數值差異應該很少，而且每一筆都要能解釋（例如 ESPN 事後修正數據）。
- 如果出現無法解釋的差異，**停下來回報給使用者**，不要自行修改解析邏輯來湊數字。

- [ ] **Step 6: 更新 `README.md`**

在 `## 測試` 之後加入：

````markdown
## 交叉驗證

```bash
venv/bin/python scripts/crosscheck_sdv.py --season 2026
```

下載 sportsdataverse 的 ESPN 逐場 CSV（快取在 `data/cache/`），在「球員 × 比賽」層級和倉儲比對，報告寫到 `reports/crosscheck_{season}.md`。sportsdataverse 只用來驗證，不寫進倉儲。
````

- [ ] **Step 7: Commit**

```bash
git add scripts/crosscheck_sdv.py README.md
git commit -m "feat: add sportsdataverse crosscheck report for acceptance

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 8: 向使用者回報驗收結果**

把兩份報告的摘要表與差異分類貼給使用者，說明每類差異的原因，並列出無法解釋的項目（若有）。
