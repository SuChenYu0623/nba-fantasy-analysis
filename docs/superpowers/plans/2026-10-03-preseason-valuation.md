# 季前初始分數（子專案 A）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 產出 2026-27 季每位球員的預測、Z／G 分數、排名與拍賣金額，所有加權參數由四季真實數據的回測決定。

**Architecture:**
- 倉儲側先擴充：回填 2022-23、2023-24，補出生日期與歷史位置。
- 新增 `analysis` package（pandas/numpy），只讀 `staging`／`mart`、只寫新的 `projection` schema。
- 第 1 層 `projection.py` 做預測。
- 第 2 層 `valuation.py` 做估價。
- `simulate.py` 是模擬聯盟。
- `backtest.py` 跑候選組合，產出報告與 `params.json`。
- `cli.py` 提供 `nba-analysis` 指令。

**Tech Stack:** Python 3.12、pandas、numpy、psycopg 3、Alembic、dbt、typer、pytest

**Spec:** `docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`（倉儲部分另見 `docs/superpowers/specs/2026-10-02-data-warehouse-design.md`）

## Global Constraints

**聯盟設定與估價**
- 12 隊、每隊 13 人，全聯盟選走 `ROSTER_SPOTS = 156` 人，拍賣總預算 `BUDGET = 2400`。
- 11 類：`fg_pct, ft_pct, tpm, tp_pct, pts, reb, ast, stl, blk, tov, dd`。TO 越少越好。命中率以總投進數 ÷ 總出手數計算。
- 先發位置順序：`("C","C","PG","SG","SF","PF","G","F","UTIL","UTIL")`。ESPN G／F／C 的對應：
  - G → PG／SG／G
  - F → SF／PF／F
  - C → C
  - 每個位置都可以放 UTIL
- 估價不做位置調整，不串 Yahoo API。

**季別與資料範圍**
- `season` 一律用結束年份（2023 = 2022-23）。
- 計入的比賽一律取 `mart.fct_player_game`，也就是 regular、cup_group、cup_knockout 且有上場的場次。
- 訓練窗口固定為目標季的**前兩季**（`TRAIN_SEASONS = 2`），回測與正式預測都一樣。
- 預測只能用目標季開幕日（該季最早的 regular 比賽日）**之前**的資料。

**回測**
- 回測目標季：`(2025, 2026)`。
- 第 2 層模擬：12 個順位 × `SEEDS = 20`。

**邊界與檔案**
- `analysis` 不 import `ingest`。DB 連線由 `analysis/db.py` 自己讀 `.env`。
- 所有連線資訊、URL 都放 `.env`，只 commit `.env.example`。
- `projections/adjustments.csv`、`projections/params.json`、`docs/backtests/*.md` 要 commit。
- `reports/` 不 commit，已在 `.gitignore`。

**程式碼與 commit 規則**
- 不留死碼。測試輸出要乾淨，不能有 pandas FutureWarning／UserWarning。
- 每個 commit message 結尾加：`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。
- 改 code 時，同一個 commit 要更新會因此失真的文件（README、兩份 spec）。

## Review Focus

1. **時間洩漏**：回測時，目標季或開幕日之後的資料都不能進入預測。`training_window` 遇到這種情況要直接報錯。對應測試：Task 5 `test_training_window_rejects_leak`、Task 6 `test_layer1_uses_only_prior_seasons`。
2. **零出手、零分鐘**：命中率出手數為 0、上場時間為 0 的球員，計算結果不能出現除以零、NaN 或 inf。對應測試：Task 5 `test_zero_exposure_players_get_target`、Task 7 `test_zero_attempt_player_has_zero_pct_contribution`。
3. **沒有任何歷史的球員**（只出現在調整檔的新秀）：效率等於收縮目標，上場時間取自調整檔。對應測試：Task 5 `test_rookie_from_adjustment_gets_target_rates`。
4. **同分與可重現**：排名同分時以 `player_id` 決勝，同一個 seed 的結果必須完全相同。對應測試：Task 7 `test_ties_break_by_player_id`、Task 8 `test_run_league_is_deterministic`。
5. **非標準位置寫法**（`G-F`、`F-C`、空字串）：要能對應到正確的可上場位置。對應測試：Task 8 `test_eligible_slots_handles_combo_and_unknown`。

---

## File Structure

| 檔案 | 職責 |
|---|---|
| `ingest/config.py`（改） | 新增 `espn_core_base_url` |
| `ingest/espn.py`（改） | 新增 `athlete(athlete_id)`（ESPN core API） |
| `ingest/load.py`（改） | `KEYED_TABLES` 加 `espn_athlete`；新增 `athletes_missing_bio` |
| `ingest/pipeline.py`（改） | 新增 `fetch_bios` |
| `ingest/cli.py`（改） | 新增 `nba fetch-bios` |
| `migrations/versions/0002_espn_athlete.py` | raw.espn_athlete |
| `migrations/versions/0003_projection_schema.py` | projection schema 兩張表 |
| `warehouse/models/staging/stg_player_bio.sql` | 出生日期 |
| `warehouse/models/staging/stg_player_games.sql`（改） | 加 `position` |
| `warehouse/models/mart/fct_player_game.sql`（改） | 加 `position` |
| `warehouse/seeds/fantasy_weeks.csv`（改） | 加 2023、2024 |
| `analysis/categories.py` | 11 類定義（各模組共用） |
| `analysis/db.py` | 讀 `.env` 開連線 |
| `analysis/data.py` | 從 DB 讀成 DataFrame |
| `analysis/projection.py` | 第 1 層 |
| `analysis/valuation.py` | 第 2 層 |
| `analysis/simulate.py` | 模擬聯盟 |
| `analysis/backtest.py` | 兩層回測、報告、params.json |
| `analysis/adjustments.py` | 調整檔讀取與驗證 |
| `analysis/review.py` | 人工檢查清單 |
| `analysis/store.py` | 寫入 projection schema |
| `analysis/cli.py` | `nba-analysis` |
| `projections/adjustments.csv` | 人工調整（只有表頭） |
| `tests/analysis_support.py` | 人造資料 helper |
| `tests/test_analysis_*.py` | analysis 各模組測試 |

---

### Task 1: 倉儲 ingest 端——ESPN 球員資料（出生日期）

**Files:**
- Modify: `.env.example`, `ingest/config.py`, `ingest/espn.py`, `ingest/load.py`, `ingest/pipeline.py`, `ingest/cli.py`, `tests/support.py`, `tests/test_config.py`, `tests/test_espn.py`, `tests/test_load.py`, `tests/test_pipeline.py`, `README.md`, `docs/superpowers/specs/2026-10-02-data-warehouse-design.md`
- Create: `migrations/versions/0002_espn_athlete.py`

**Interfaces:**
- Produces:
  - `Settings.espn_core_base_url: str`，加在 dataclass **最後**一個欄位；環境變數 `ESPN_CORE_BASE_URL`。
  - `EspnClient(base_url, *, core_base_url: str | None = None, ...)`。
  - `EspnClient.athlete(athlete_id: str) -> Fetched`：GET `{core_base_url}/athletes/{id}`（絕對網址，httpx 會忽略 base_url），必須有 `id`。
  - raw 表 `raw.espn_athlete(athlete_id text)`，共同欄位同其他 keyed raw 表。
  - `ingest.load.KEYED_TABLES["espn_athlete"] = "athlete_id"`。
  - `ingest.load.athletes_missing_bio(conn) -> list[str]`。
  - `ingest.pipeline.fetch_bios(conn, client) -> RunStats`。
  - CLI：`nba fetch-bios`。
  - `tests.support.RAW_TABLES` 加入 `espn_athlete`。
  - `FakeClient.athlete(athlete_id)` 回傳 `{"id": athlete_id, "dateOfBirth": "1990-01-01T08:00Z"}`。

- [ ] **Step 1: 設定**

`.env.example` 最後加一行，並在本機 `.env` 也加上同一行。`.env` 不 commit：

```dotenv
ESPN_CORE_BASE_URL=https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba
```

`ingest/config.py`：在 `Settings` 最後加 `espn_core_base_url: str`，並在 `load_settings()` 的 return 裡加 `espn_core_base_url=env["ESPN_CORE_BASE_URL"],`。

`tests/test_config.py`：`test_load_settings_reads_environment` 加一行 `monkeypatch.setenv("ESPN_CORE_BASE_URL", "https://core.example/nba")`。期望的 `Settings(...)` 最後補上 `"https://core.example/nba"`。

- [ ] **Step 2: 寫失敗的測試**

加到 `tests/test_espn.py` 最後：

```python
def test_athlete_uses_core_base_url():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"id": "3064514", "dateOfBirth": "1994-11-29T08:00Z"})

    client = make_client(handler, core_base_url="https://core.test/nba")
    fetched = client.athlete("3064514")
    assert seen == ["https://core.test/nba/athletes/3064514"]
    assert fetched.payload["dateOfBirth"] == "1994-11-29T08:00Z"


def test_athlete_without_core_base_url_raises():
    client = make_client(lambda r: httpx.Response(200, json={"id": "1"}))
    with pytest.raises(ValueError, match="core_base_url"):
        client.athlete("1")
```

加到 `tests/test_load.py` 最後：

```python
def test_athletes_missing_bio(conn):
    from ingest.load import athletes_missing_bio
    from tests.support import fixture_json

    insert_keyed(conn, "espn_game_summary", "401810831", "u", fixture_json("summary_401810831.json"))
    roster = {"athletes": [{"id": "has-dob", "dateOfBirth": "1990-01-01T08:00Z"}]}
    insert_keyed(conn, "espn_team_roster", "1", "u", roster)
    box_ids = sorted({
        a["athlete"]["id"]
        for t in fixture_json("summary_401810831.json")["boxscore"]["players"]
        for a in t["statistics"][0]["athletes"]
        if a["athlete"].get("id")
    })
    insert_keyed(conn, "espn_athlete", box_ids[0], "u", {"id": box_ids[0], "dateOfBirth": "1991-01-01T08:00Z"})

    assert athletes_missing_bio(conn) == box_ids[1:]
```

加到 `tests/test_pipeline.py` 最後：

```python
def test_fetch_bios_fetches_missing_and_is_idempotent(conn):
    from ingest.pipeline import fetch_bios

    insert_keyed(conn, "espn_game_summary", "401810831", "u", fixture_json("summary_401810831.json"))
    first = FakeClient()
    stats = fetch_bios(conn, first)
    fetched = [c[1] for c in first.calls if c[0] == "athlete"]
    assert len(fetched) > 0
    assert stats.counts == {"espn_athlete": len(fetched)}

    second = FakeClient()
    assert fetch_bios(conn, second).counts == {}
    assert second.calls == []
```

- [ ] **Step 3: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_espn.py tests/test_load.py tests/test_pipeline.py tests/test_config.py -q`
Expected: FAIL。`athlete` 不存在、`athletes_missing_bio` 無法 import、`raw.espn_athlete` 不存在。

- [ ] **Step 4: migration**

`migrations/versions/0002_espn_athlete.py`：

```python
"""raw.espn_athlete

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-03
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE raw.espn_athlete (
            id bigserial PRIMARY KEY,
            athlete_id text NOT NULL,
            fetched_at timestamptz NOT NULL DEFAULT now(),
            source_url text NOT NULL,
            payload jsonb NOT NULL,
            payload_sha256 text NOT NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_espn_athlete_key_fetched ON raw.espn_athlete (athlete_id, fetched_at DESC, id DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE raw.espn_athlete")
```

`tests/support.py`：在 `RAW_TABLES` 的 `"espn_news",` 後面加入 `"espn_athlete",`。

- [ ] **Step 5: ESPN client**

`ingest/espn.py`：

`__init__` 簽名在 `base_url: str, *,` 之後加 `core_base_url: str | None = None,`，並設定 `self._core_base_url = core_base_url`。

再在 `news()` 後加：

```python
    def athlete(self, athlete_id: str) -> Fetched:
        if not self._core_base_url:
            raise ValueError("core_base_url is required for athlete()")
        return self._get(f"{self._core_base_url}/athletes/{athlete_id}", {}, ("id",))
```

`tests/test_espn.py` 的 `make_client` 已經用 `**kwargs` 轉傳，不需要改。

- [ ] **Step 6: load 與 pipeline**

`ingest/load.py`：`KEYED_TABLES` 加 `"espn_athlete": "athlete_id",`，檔案最後加：

```python
def athletes_missing_bio(conn) -> list[str]:
    """出現在 box score、但 raw 裡還沒有出生日期（現役名單或 espn_athlete 皆無）的球員。"""
    rows = conn.execute(
        """
        WITH box AS (
            SELECT DISTINCT a.value->'athlete'->>'id' AS athlete_id
            FROM (
                SELECT DISTINCT ON (event_id) payload
                FROM raw.espn_game_summary
                ORDER BY event_id, fetched_at DESC, id DESC
            ) s
            CROSS JOIN LATERAL jsonb_array_elements(s.payload->'boxscore'->'players') AS t(value)
            CROSS JOIN LATERAL jsonb_array_elements(t.value->'statistics'->0->'athletes') AS a(value)
            WHERE a.value->'athlete'->>'id' IS NOT NULL
        ),
        roster AS (
            SELECT DISTINCT a.value->>'id' AS athlete_id
            FROM (
                SELECT DISTINCT ON (team_id) payload
                FROM raw.espn_team_roster
                ORDER BY team_id, fetched_at DESC, id DESC
            ) r
            CROSS JOIN LATERAL jsonb_array_elements(r.payload->'athletes') AS a(value)
            WHERE a.value->>'dateOfBirth' IS NOT NULL
        )
        SELECT athlete_id FROM box
        WHERE athlete_id NOT IN (SELECT athlete_id FROM roster)
          AND athlete_id NOT IN (SELECT athlete_id FROM raw.espn_athlete)
        ORDER BY athlete_id
        """
    ).fetchall()
    return [r[0] for r in rows]
```

`ingest/pipeline.py`：import 加 `athletes_missing_bio`，檔案最後加：

```python
def fetch_bios(conn, client) -> RunStats:
    stats = RunStats()
    for athlete_id in athletes_missing_bio(conn):
        _store(conn, stats, "espn_athlete", lambda a=athlete_id: client.athlete(a), key=athlete_id)
    return stats
```

`tests/support.py` 的 `FakeClient` 加：

```python
    def athlete(self, athlete_id: str) -> Fetched:
        self.calls.append(("athlete", athlete_id))
        return Fetched(f"fake://athlete/{athlete_id}", {"id": athlete_id, "dateOfBirth": "1990-01-01T08:00Z"})
```

- [ ] **Step 7: CLI**

`ingest/cli.py`：

`_run` 裡的 `EspnClient(settings.espn_base_url)` 改成：

```python
EspnClient(settings.espn_base_url, core_base_url=settings.espn_core_base_url)
```

再在 `update` 指令後加：

```python
@app.command("fetch-bios")
def fetch_bios() -> None:
    """補抓出現在 box score 但沒有出生日期的球員（ESPN core API）→ dbt。"""
    code = _run("fetch-bios", {}, lambda conn, client: pipeline.fetch_bios(conn, client), backup=False)
    raise typer.Exit(code)
```

- [ ] **Step 8: 執行測試確認通過**

Run: `venv/bin/pytest -q`
Expected: 全部通過，數量 = 原本 79 + 4。

- [ ] **Step 9: 文件同步**

`README.md` 的 `## 指令` 表格加一列：

```markdown
| `venv/bin/nba fetch-bios` | 補抓缺出生日期的球員（ESPN core API），供年齡曲線使用 |
```

`docs/superpowers/specs/2026-10-02-data-warehouse-design.md`：
- §5.3 資料表清單加一列：`raw.espn_athlete`，業務 key `athlete_id`，endpoint 為 core API `/athletes/{id}`，由 `nba fetch-bios` 一次性補抓。
- §8.1 CLI 表格加 `nba fetch-bios`。
- §10 的 `.env` 說明加 `ESPN_CORE_BASE_URL`。

- [ ] **Step 10: Commit**

```bash
git add .env.example ingest migrations/versions/0002_espn_athlete.py tests/support.py tests/test_config.py tests/test_espn.py tests/test_load.py tests/test_pipeline.py README.md docs/superpowers/specs/2026-10-02-data-warehouse-design.md
git commit -m "feat: fetch athlete bios from ESPN core API into raw.espn_athlete

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: 倉儲 dbt 端——出生日期、歷史位置、兩季週次

**Files:**
- Create: `warehouse/models/staging/stg_player_bio.sql`, `tests/test_staging_bio.py`
- Modify: `warehouse/models/staging/_sources.yml`, `warehouse/models/staging/_staging.yml`, `warehouse/models/staging/stg_player_games.sql`, `warehouse/models/mart/fct_player_game.sql`, `warehouse/seeds/fantasy_weeks.csv`, `tests/test_mart.py`, `README.md`, `docs/superpowers/specs/2026-10-02-data-warehouse-design.md`

**Interfaces:**
- Consumes：`raw.espn_athlete`（Task 1）
- Produces：
  - `staging.stg_player_bio(player_id text, birth_date date)`，`player_id` 唯一。
  - `staging.stg_player_games.position text`，取 box score `athlete.position.abbreviation`，可為 NULL。
  - `mart.fct_player_game.position text`。
  - `fantasy_weeks` seed 涵蓋 season 2023–2027。

- [ ] **Step 1: 寫失敗的測試 `tests/test_staging_bio.py`**

```python
import psycopg
import pytest

from ingest.dbt import run_dbt
from ingest.load import insert_keyed
from tests.support import fixture_json, load_fixtures, truncate_raw


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=["scoreboard_20260315.json"], summaries=["summary_401810831.json"], rosters=["roster_1.json"])
        insert_keyed(c, "espn_athlete", "box-only", "u", {"id": "box-only", "dateOfBirth": "1994-11-29T08:00Z"})
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]
        yield c


def test_bio_from_roster(wh):
    athlete = next(a for a in fixture_json("roster_1.json")["athletes"] if a.get("dateOfBirth"))
    row = wh.execute("SELECT birth_date::text FROM staging.stg_player_bio WHERE player_id = %s", (athlete["id"],)).fetchone()
    assert row == (athlete["dateOfBirth"][:10],)


def test_bio_from_espn_athlete_uses_utc_date(wh):
    row = wh.execute("SELECT birth_date::text FROM staging.stg_player_bio WHERE player_id = 'box-only'").fetchone()
    assert row == ("1994-11-29",)


def test_player_games_carry_position(wh):
    box = fixture_json("summary_401810831.json")["boxscore"]["players"][0]["statistics"][0]["athletes"]
    played = next(a for a in box if a["stats"] and a["stats"][0].isdigit())
    row = wh.execute(
        "SELECT position FROM mart.fct_player_game WHERE event_id = '401810831' AND player_id = %s",
        (played["athlete"]["id"],),
    ).fetchone()
    assert row == (played["athlete"]["position"]["abbreviation"],)
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_staging_bio.py -v`
Expected: FAIL。`dbt build` 找不到 source `espn_athlete`，或 `stg_player_bio` 不存在。

- [ ] **Step 3: dbt 模型**

`_sources.yml` 的 tables 加 `- name: espn_athlete`。

`warehouse/models/staging/stg_player_bio.sql`：

```sql
-- 出生日期：優先用 ESPN core API（raw.espn_athlete），其次是最新的現役名單。
-- ESPN 的 dateOfBirth 形如 1994-11-29T08:00Z（美西午夜），取 UTC 日期即為正確生日。
with athlete as (
    select distinct on (athlete_id)
        athlete_id as player_id,
        payload->>'dateOfBirth' as dob,
        1 as priority
    from {{ source('raw', 'espn_athlete') }}
    order by athlete_id, fetched_at desc, id desc
),

latest_rosters as (
    select distinct on (team_id) team_id, fetched_at, payload
    from {{ source('raw', 'espn_team_roster') }}
    order by team_id, fetched_at desc, id desc
),

roster as (
    select distinct on (a.value->>'id')
        a.value->>'id' as player_id,
        a.value->>'dateOfBirth' as dob,
        2 as priority
    from latest_rosters r
    cross join lateral jsonb_array_elements(r.payload->'athletes') as a(value)
    order by a.value->>'id', r.fetched_at desc
)

select distinct on (player_id)
    player_id,
    ((dob)::timestamptz at time zone 'UTC')::date as birth_date
from (select * from athlete union all select * from roster) x
where dob is not null
order by player_id, priority
```

`_staging.yml` 加：

```yaml
  - name: stg_player_bio
    columns:
      - name: player_id
        data_tests: [unique, not_null]
      - name: birth_date
        data_tests: [not_null]
```

`stg_player_games.sql`：在 `parsed` 的 `display_name` 下一行加：

```sql
        athlete->'athlete'->'position'->>'abbreviation' as position,
```

`fct_player_game.sql`：在 select 欄位的 `pg.team_id,` 下一行加 `pg.position,`。

- [ ] **Step 4: seed 加兩季**

重新產生整份 seed：

```bash
venv/bin/python - <<'EOF'
from datetime import date, timedelta
seasons = {2023: (date(2022, 10, 18), date(2023, 4, 9)),
           2024: (date(2023, 10, 24), date(2024, 4, 14)),
           2025: (date(2024, 10, 22), date(2025, 4, 13)),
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
git diff --stat warehouse/seeds/fantasy_weeks.csv
```

Expected：只新增 50 列（2023、2024 各 25 週），原有三季的列不變。

`tests/test_mart.py` 的 `test_weeks_are_monday_to_sunday`：在期望清單最前面加兩列：

```python
        (2023, 25, date(2022, 10, 17), date(2023, 4, 9)),
        (2024, 25, date(2023, 10, 23), date(2024, 4, 14)),
```

- [ ] **Step 5: 執行測試確認通過**

Run: `venv/bin/pytest -q`
Expected: 全部通過。

- [ ] **Step 6: 文件同步**

`README.md` 的 `## 分層` 裡，staging 清單加 `stg_player_bio`。

倉儲 spec：
- §6 staging 表格加 `stg_player_bio`（`player_id`、`birth_date`，來源優先序 espn_athlete → roster），`stg_player_games` 欄位加 `position`。
- §7 `fct_player_game` 欄位加 `position`。
- §7.1 fantasy 週次涵蓋季別改為 2023–2027。

- [ ] **Step 7: Commit**

```bash
git add warehouse tests/test_staging_bio.py tests/test_mart.py README.md docs/superpowers/specs/2026-10-02-data-warehouse-design.md
git commit -m "feat: add stg_player_bio, historical positions and 2023-2024 fantasy weeks

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: 回填 2022-23、2023-24 並補出生日期（實際執行）

**Files:**
- 不改 code。只執行指令、檢查結果。

- [ ] **Step 1: migration 與回填**

每季約 30 分鐘、約 1,500 次請求。要在背景執行並寫 log，**一次跑一季，不要同時跑**：

```bash
venv/bin/nba db up
venv/bin/nba backfill --season 2023
venv/bin/nba backfill --season 2024
```

Expected：兩次的結束狀態都是 `status: success`。dbt 會出現 1 個 WARN，就是已知的 Olbrich 比分檢查。如果結果是 `partial`，同一個指令再跑一次。

- [ ] **Step 2: 補出生日期**

```bash
venv/bin/nba fetch-bios
```

Expected：`status: success`，並新增若干筆 `espn_athlete`。

- [ ] **Step 3: 檢查覆蓋率**

```bash
docker compose exec -T db psql -U nba -d nba -c "
SELECT season, count(DISTINCT player_id) AS players,
       count(DISTINCT player_id) FILTER (WHERE b.birth_date IS NULL) AS missing_bio,
       count(DISTINCT player_id) FILTER (WHERE f.position IS NULL) AS missing_position_rows
FROM mart.fct_player_game f LEFT JOIN staging.stg_player_bio b USING (player_id)
GROUP BY season ORDER BY season;"
```

Expected：
- 五季都有資料。
- `missing_bio` 每季應為 0 或接近 0。
- 數字要記進報告。若 `missing_bio` 大於該季球員數的 2%，停下來回報。

- [ ] **Step 4: 交叉驗證**

```bash
venv/bin/python scripts/crosscheck_sdv.py --season 2023
venv/bin/python scripts/crosscheck_sdv.py --season 2024
```

Expected：
- 差異應集中在已知類別（id 缺漏、比賽類型）。
- 如果出現無法解釋的差異，**停下來回報**，不要修改解析邏輯。

- [ ] **Step 5: 回報**

不需要 commit。這一步只產生資料，資料不在 git 裡。把 Step 1–4 的輸出摘要寫進 task 報告。

---

### Task 4: analysis 骨架——依賴、DB 連線、資料讀取、projection schema

**Files:**
- Modify: `pyproject.toml`, `tests/support.py`
- Create: `analysis/__init__.py`, `analysis/categories.py`, `analysis/db.py`, `analysis/data.py`, `migrations/versions/0003_projection_schema.py`, `tests/analysis_support.py`, `tests/test_analysis_data.py`

**Interfaces:**
- Produces:
  - `analysis.categories`：
    - `CATEGORIES = ("fg_pct","ft_pct","tpm","tp_pct","pts","reb","ast","stl","blk","tov","dd")`
    - `PCT = {"fg_pct": ("fgm","fga"), "ft_pct": ("ftm","fta"), "tp_pct": ("tpm","tpa")}`
    - `NEGATIVE = frozenset({"tov"})`
    - `STAT_COLUMNS = ("fgm","fga","ftm","fta","tpm","tpa","pts","reb","ast","stl","blk","tov","dd")`
  - `analysis.db.connect() -> psycopg.Connection`：讀 `.env` 的 `PG_*`。
  - `analysis.data`：
    - `GAME_COLUMNS = ["player_id","event_id","season","week_num","game_date","team_id","position","minutes", *STAT_COLUMNS]`
    - `load_games(conn) -> DataFrame[GAME_COLUMNS]`：`position` 的 NULL 轉成 `""`，`dd` 轉成 0／1 整數。
    - `load_player_weeks(conn) -> DataFrame`：欄位為 season、week_num、player_id、games_played 加上 STAT_COLUMNS。
    - `load_bios(conn) -> DataFrame[player_id, birth_date]`，`birth_date` 是 `datetime.date`。
    - `load_openers(conn) -> dict[int, date]`：每季最早 regular 比賽日。
    - `load_week_counts(conn) -> dict[int, int]`。
    - `load_players(conn) -> DataFrame[player_id, display_name, current_team_id, position, on_current_roster]`。
  - projection schema：`projection.player_projection`、`projection.player_value`（欄位見 Step 4）。
  - `tests.support.truncate_projection(conn)`。
  - `tests.analysis_support.game(player_id, game_date, season, *, minutes=30, position="G", team_id="1", week_num=1, event_id=None, **stats) -> dict` 與 `frame(rows) -> DataFrame[GAME_COLUMNS]`。

- [ ] **Step 1: 依賴**

`pyproject.toml`：
- dependencies 加 `"pandas>=2.2"`、`"numpy>=2.0"`。
- `[project.scripts]` 加 `nba-analysis = "analysis.cli:app"`。
- `[tool.setuptools] packages = ["ingest", "analysis"]`。

```bash
venv/bin/pip install -e '.[dev]'
```

- [ ] **Step 2: 寫失敗的測試**

`tests/analysis_support.py`：

```python
from datetime import date

import pandas as pd

from analysis.categories import STAT_COLUMNS
from analysis.data import GAME_COLUMNS


def game(player_id: str, game_date: date, season: int, *, minutes: int = 30, position: str = "G",
         team_id: str = "1", week_num: int = 1, event_id: str | None = None, **stats) -> dict:
    row = {
        "player_id": player_id, "event_id": event_id or f"{player_id}-{game_date}", "season": season,
        "week_num": week_num, "game_date": game_date, "team_id": team_id, "position": position, "minutes": minutes,
    }
    for col in STAT_COLUMNS:
        row[col] = stats.get(col, 0)
    return row


def frame(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=GAME_COLUMNS)
```

`tests/test_analysis_data.py`：

```python
from datetime import date

import psycopg
import pytest

from analysis import data
from ingest.dbt import run_dbt
from tests.support import load_fixtures, truncate_raw


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=["scoreboard_20260315.json"], summaries=["summary_401810831.json"], rosters=["roster_1.json"])
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]
        yield c


def test_load_games_shape(wh):
    games = data.load_games(wh)
    assert list(games.columns) == data.GAME_COLUMNS
    assert len(games) > 0
    assert set(games["event_id"]) == {"401810831"}
    assert games["dd"].isin([0, 1]).all()
    assert games["position"].notna().all()


def test_load_openers_and_week_counts(wh):
    assert data.load_openers(wh) == {2026: date(2026, 3, 15)}
    counts = data.load_week_counts(wh)
    assert counts[2023] == 25 and counts[2027] == 25


def test_load_players_and_bios(wh):
    players = data.load_players(wh)
    assert {"player_id", "display_name", "current_team_id", "position", "on_current_roster"} <= set(players.columns)
    bios = data.load_bios(wh)
    assert list(bios.columns) == ["player_id", "birth_date"]
    assert all(isinstance(b, date) for b in bios["birth_date"])


def test_projection_tables_exist(wh):
    rows = wh.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'projection'"
    ).fetchall()
    assert {r[0] for r in rows} == {"player_projection", "player_value"}
```

- [ ] **Step 3: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_data.py -v`
Expected: FAIL，`ModuleNotFoundError: No module named 'analysis'`。

- [ ] **Step 4: 實作**

`analysis/__init__.py`：空檔。

`analysis/categories.py`：

```python
"""11 類的共用定義（spec §1.3）。"""

CATEGORIES = ("fg_pct", "ft_pct", "tpm", "tp_pct", "pts", "reb", "ast", "stl", "blk", "tov", "dd")
PCT = {"fg_pct": ("fgm", "fga"), "ft_pct": ("ftm", "fta"), "tp_pct": ("tpm", "tpa")}
NEGATIVE = frozenset({"tov"})
STAT_COLUMNS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd")
```

`analysis/db.py`：

```python
import os

import psycopg
from dotenv import load_dotenv


def connect() -> psycopg.Connection:
    load_dotenv()
    env = os.environ
    return psycopg.connect(
        host=env["PG_HOST"], port=env["PG_PORT"], user=env["PG_USER"],
        password=env["PG_PASSWORD"], dbname=env["PG_DB"],
    )
```

`analysis/data.py`：

```python
"""從 staging／mart 讀資料成 DataFrame。analysis 只讀這兩層。"""
from datetime import date

import pandas as pd

from analysis.categories import STAT_COLUMNS

GAME_COLUMNS = ["player_id", "event_id", "season", "week_num", "game_date", "team_id", "position", "minutes", *STAT_COLUMNS]


def _frame(conn, sql: str) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql)
        rows = cur.fetchall()
        columns = [d.name for d in cur.description]
    return pd.DataFrame(rows, columns=columns)


def load_games(conn) -> pd.DataFrame:
    games = _frame(
        conn,
        """
        SELECT player_id, event_id, season, week_num, game_date_et AS game_date, team_id,
               coalesce(position, '') AS position, minutes, fgm, fga, ftm, fta, tpm, tpa,
               pts, reb, ast, stl, blk, tov, is_double_double::int AS dd
        FROM mart.fct_player_game
        ORDER BY game_date_et, event_id, player_id
        """,
    )
    return games[GAME_COLUMNS]


def load_player_weeks(conn) -> pd.DataFrame:
    return _frame(
        conn,
        f"SELECT season, week_num, player_id, games_played, {', '.join(STAT_COLUMNS)} FROM mart.fct_player_week",
    )


def load_bios(conn) -> pd.DataFrame:
    return _frame(conn, "SELECT player_id, birth_date FROM staging.stg_player_bio ORDER BY player_id")


def load_openers(conn) -> dict[int, date]:
    df = _frame(conn, "SELECT season, min(game_date_et) AS opener FROM staging.stg_games WHERE game_type = 'regular' GROUP BY season")
    return dict(zip(df["season"], df["opener"]))


def load_week_counts(conn) -> dict[int, int]:
    df = _frame(conn, "SELECT season, count(*) AS weeks FROM mart.dim_fantasy_week GROUP BY season")
    return dict(zip(df["season"], df["weeks"]))


def load_players(conn) -> pd.DataFrame:
    return _frame(
        conn,
        "SELECT player_id, display_name, current_team_id, position, on_current_roster FROM mart.dim_player ORDER BY player_id",
    )
```

`migrations/versions/0003_projection_schema.py`：

```python
"""projection schema

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-03
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

STATS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd_rate")
CATEGORIES = ("fg_pct", "ft_pct", "tpm", "tp_pct", "pts", "reb", "ast", "stl", "blk", "tov", "dd")


def upgrade() -> None:
    op.execute("CREATE SCHEMA projection")
    stat_cols = ", ".join(f"{c} double precision NOT NULL" for c in STATS)
    op.execute(
        f"""
        CREATE TABLE projection.player_projection (
            season int NOT NULL,
            player_id text NOT NULL,
            position text NOT NULL,
            minutes double precision NOT NULL,
            games double precision NOT NULL,
            adjusted boolean NOT NULL,
            {stat_cols},
            params_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (season, player_id)
        )
        """
    )
    cat_cols = ", ".join(f"{c} double precision NOT NULL" for c in CATEGORIES)
    op.execute(
        f"""
        CREATE TABLE projection.player_value (
            season int NOT NULL,
            method text NOT NULL CHECK (method IN ('z', 'g')),
            player_id text NOT NULL,
            {cat_cols},
            total double precision NOT NULL,
            rank int NOT NULL,
            dollars double precision NOT NULL,
            params_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (season, method, player_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP SCHEMA projection CASCADE")
```

`tests/support.py` 最後加：

```python
def truncate_projection(conn) -> None:
    conn.execute("TRUNCATE projection.player_projection, projection.player_value")
```

- [ ] **Step 5: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_data.py -v`，然後跑 `venv/bin/pytest -q`
Expected: 4 passed；全部通過。

- [ ] **Step 6: Commit**

```bash
git add pyproject.toml analysis migrations/versions/0003_projection_schema.py tests/support.py tests/analysis_support.py tests/test_analysis_data.py
git commit -m "feat: scaffold analysis package with data loaders and projection schema

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: 第 1 層——預測（`projection.py`）

**Files:**
- Create: `analysis/projection.py`, `tests/test_analysis_projection.py`

**Interfaces:**
- Consumes: `analysis.categories.STAT_COLUMNS`；`tests.analysis_support.game`、`frame`
- Produces（`analysis.projection`）：
  - 常數：`RATE_STATS`、`PCT_STATS`、`DD_CATS`、`OUTPUT_STATS`、`SEASON_GAMES = 82`、`TRAIN_SEASONS = 2`、`ROTATION_MINUTES = 1000`、`AGE_PAIR_MINUTES = 500`、`K_MAX = 1e6`、`DECAYS`、`SHRINK_TARGETS`、`MINUTES_BASES`、`GAMES_KS`、`PROJECTION_COLUMNS`
  - `@dataclass(frozen=True) ProjectionParams(decay, shrink_target, minutes_basis, age_adjust, games_k=41.0)`
  - `projection_grid() -> list[ProjectionParams]`：96 組，`games_k` 都是預設值
  - `training_window(games, target_season, as_of) -> DataFrame`
  - `time_weights(game_dates, as_of, decay) -> np.ndarray`
  - `position_group(position: str) -> str`：回傳 `"G"`、`"F"`、`"C"` 或 `"league"`
  - `primary_positions(games) -> Series`
  - `poisson_k(made, exposure) -> float`、`binomial_k(made, attempts) -> float`
  - `shrink(made, exposure, k, target) -> np.ndarray`
  - `shrink_targets(made, exposure, groups, mode) -> np.ndarray`
  - `age_on(birth: date, season: int) -> int`（以該季 2 月 1 日計算）
  - `age_bin(age) -> str`
  - `age_curve(train, bios) -> dict[str, dict[str, float]]`
  - `base_minutes(train, basis) -> Series`
  - `projected_games(train, target_season, decay, k) -> tuple[Series, float]`
  - `shrinkage_strengths(train, weights) -> dict[str, float]`
  - `project(games, bios, as_of, target_season, params, adjustments=None) -> DataFrame[PROJECTION_COLUMNS]`
  - `PROJECTION_COLUMNS = ["player_id","position","minutes","games","adjusted","fgm","fga","ftm","fta","tpm","tpa","pts","reb","ast","stl","blk","tov","dd_rate"]`
  - `adjustments` 的 DataFrame 欄位為 `season, player_id, minutes, games`，`games` 可以是 NaN

- [ ] **Step 1: 寫失敗的測試 `tests/test_analysis_projection.py`**

```python
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import projection as pj
from tests.analysis_support import frame, game

OPEN = date(2025, 10, 21)
PARAMS = pj.ProjectionParams(decay=1.0, shrink_target="league", minutes_basis="season", age_adjust=False)


def games_for(pid, season, n, start, **kw):
    return [game(pid, start + timedelta(days=i), season, **kw) for i in range(n)]


def test_grid_has_96_combinations():
    grid = pj.projection_grid()
    assert len(grid) == 96
    assert len(set(grid)) == 96


def test_training_window_rejects_leak():
    df = frame(games_for("a", 2025, 3, date(2025, 1, 1)) + [game("a", OPEN, 2025)])
    with pytest.raises(ValueError, match="before as_of"):
        pj.training_window(df, 2026, OPEN)


def test_training_window_keeps_two_prior_seasons():
    df = frame(
        games_for("a", 2023, 2, date(2023, 1, 1)) + games_for("a", 2024, 2, date(2024, 1, 1))
        + games_for("a", 2025, 2, date(2025, 1, 1)) + games_for("a", 2026, 2, date(2026, 1, 1))
    )
    assert sorted(pj.training_window(df, 2026, OPEN)["season"].unique()) == [2024, 2025]


def test_time_weights():
    w = pj.time_weights(pd.Series([OPEN - timedelta(days=365), OPEN - timedelta(days=730)]), OPEN, 0.5)
    np.testing.assert_allclose(w, [0.5, 0.25])


def test_position_group():
    assert [pj.position_group(p) for p in ("G", "PG", "F", "SF", "C", "G-F", "F-C", "")] == ["G", "G", "F", "F", "C", "G", "F", "league"]


def test_primary_position_is_mode():
    df = frame([game("a", date(2025, 1, i), 2025, position=p) for i, p in enumerate(["G", "F", "F", ""], start=1)])
    assert pj.primary_positions(df).to_dict() == {"a": "F"}


def test_poisson_k_matches_hand_calculation():
    # 兩組球員各 2 人，曝光 1000，真實率 0.1 與 0.5 → m=0.3，v=0.04，抽樣項=4*0.3/4000=0.0003
    k = pj.poisson_k([100, 100, 500, 500], [1000, 1000, 1000, 1000])
    assert k == pytest.approx(0.3 / (0.04 - 0.0003))


def test_k_is_max_when_no_true_spread():
    assert pj.poisson_k([100, 100, 100], [1000, 1000, 1000]) == pj.K_MAX
    assert pj.binomial_k([50, 50, 50], [100, 100, 100]) == pj.K_MAX


def test_zero_exposure_players_get_target():
    out = pj.shrink([0.0, 10.0], [0.0, 100.0], k=50.0, target=[0.2, 0.2])
    np.testing.assert_allclose(out, [0.2, (10 + 50 * 0.2) / 150])
    assert np.isfinite(out).all()


def test_shrink_targets_by_position():
    made, exposure = np.array([10.0, 30.0, 50.0]), np.array([100.0, 100.0, 100.0])
    groups = np.array(["G", "G", "C"])
    np.testing.assert_allclose(pj.shrink_targets(made, exposure, groups, "position"), [0.2, 0.2, 0.5])
    np.testing.assert_allclose(pj.shrink_targets(made, exposure, groups, "league"), [0.3, 0.3, 0.3])


def test_age_on_and_bins():
    assert pj.age_on(date(2000, 2, 2), 2026) == 25
    assert pj.age_on(date(2000, 2, 1), 2026) == 26
    assert [pj.age_bin(a) for a in (20, 23, 26, 29, 32, 35)] == ["<=22", "23-24", "25-27", "28-30", "31-33", ">=34"]


def test_age_curve_from_consecutive_seasons():
    rows = games_for("young", 2024, 20, date(2024, 1, 1), minutes=30, pts=10) + games_for("young", 2025, 20, date(2025, 1, 1), minutes=30, pts=13)
    bios = pd.DataFrame({"player_id": ["young"], "birth_date": [date(2003, 1, 1)]})  # 2024-02-01 時 21 歲
    curve = pj.age_curve(frame(rows), bios)
    assert curve["<=22"]["r_pts"] == pytest.approx(3 / 30)


def test_base_minutes_bases():
    rows = games_for("a", 2025, 30, date(2025, 1, 1), minutes=20) + games_for("a", 2025, 20, date(2025, 2, 1), minutes=40)
    df = frame(rows)
    assert pj.base_minutes(df, "season")["a"] == pytest.approx((30 * 20 + 20 * 40) / 50)
    assert pj.base_minutes(df, "last20")["a"] == pytest.approx(40)
    assert pj.base_minutes(df, "last40")["a"] == pytest.approx((10 * 20 + 20 * 40) / 40)
    assert pj.base_minutes(df, "blend20")["a"] == pytest.approx(0.5 * 28 + 0.5 * 40)


def test_projected_games_shrinks_toward_rotation_mean():
    rows = games_for("iron", 2025, 82, date(2024, 10, 22), minutes=30) + games_for("hurt", 2025, 41, date(2024, 10, 22), minutes=30)
    games, mu = pj.projected_games(frame(rows), 2026, decay=1.0, k=82)
    assert mu == pytest.approx((82 + 41) / (2 * 82))
    assert games["iron"] == pytest.approx((82 + 82 * mu) / (82 + 82) * 82)
    assert games["iron"] > games["hurt"]


def _league():
    rows = []
    for i in range(10):
        rows += games_for(f"g{i}", 2025, 40, date(2024, 11, 1), minutes=30, position="G", pts=10 + i, ast=5, fga=10, fgm=4 + i % 3, fta=4, ftm=3)
        rows += games_for(f"c{i}", 2025, 40, date(2024, 11, 1), minutes=30, position="C", pts=8, reb=10 + i % 4, blk=2, fga=8, fgm=5, fta=4, ftm=2)
    return frame(rows)


def test_project_outputs_columns_and_finite_values():
    out = pj.project(_league(), pd.DataFrame(columns=["player_id", "birth_date"]), OPEN, 2026, PARAMS)
    assert list(out.columns) == pj.PROJECTION_COLUMNS
    assert len(out) == 20
    numeric = out.drop(columns=["player_id", "position", "adjusted"])
    assert np.isfinite(numeric.to_numpy(dtype=float)).all()
    g0 = out.set_index("player_id").loc["g0"]
    assert g0["minutes"] == pytest.approx(30)
    assert 0 < g0["fgm"] < g0["fga"]


def test_rookie_from_adjustment_gets_target_rates():
    adj = pd.DataFrame({"season": [2026], "player_id": ["rookie"], "minutes": [20.0], "games": [np.nan]})
    params = pj.ProjectionParams(1.0, "league", "season", False)
    out = pj.project(_league(), pd.DataFrame(columns=["player_id", "birth_date"]), OPEN, 2026, params, adj).set_index("player_id")
    league = _league()
    league_pts_per_min = league["pts"].sum() / league["minutes"].sum()
    assert out.loc["rookie", "adjusted"]
    assert out.loc["rookie", "minutes"] == 20
    assert out.loc["rookie", "pts"] == pytest.approx(league_pts_per_min * 20)


def test_adjustment_overrides_minutes_and_games():
    adj = pd.DataFrame({"season": [2026], "player_id": ["g1"], "minutes": [10.0], "games": [50.0]})
    out = pj.project(_league(), pd.DataFrame(columns=["player_id", "birth_date"]), OPEN, 2026, PARAMS, adj).set_index("player_id")
    assert (out.loc["g1", "minutes"], out.loc["g1", "games"], out.loc["g1", "adjusted"]) == (10.0, 50.0, True)
    assert not out.loc["g2", "adjusted"]


def test_dd_rate_reflects_scaled_games():
    rows = games_for("dd", 2025, 20, date(2024, 11, 1), minutes=30, position="C", pts=12, reb=12)
    rows += games_for("no", 2025, 20, date(2024, 11, 1), minutes=30, position="C", pts=12, reb=4)
    out = pj.project(frame(rows), pd.DataFrame(columns=["player_id", "birth_date"]), OPEN, 2026, PARAMS).set_index("player_id")
    assert out.loc["dd", "dd_rate"] > out.loc["no", "dd_rate"]
    assert 0 <= out.loc["no", "dd_rate"] <= 1


def test_shrinkage_strengths_cover_all_stats():
    train = pj.training_window(_league(), 2026, OPEN)
    k = pj.shrinkage_strengths(train, pj.time_weights(train["game_date"], OPEN, 1.0))
    assert set(k) == {f"r_{s}" for s in pj.RATE_STATS} | {f"p_{p}" for p in pj.PCT_STATS} | {"dd"}
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_projection.py -v`
Expected: FAIL，`ImportError`。

- [ ] **Step 3: 實作 `analysis/projection.py`**

```python
"""第 1 層：預測（spec §4）。每場預期 = 每分鐘效率 × 預期上場時間；整季 = 每場 × 預期出賽場數。"""
import itertools
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

RATE_STATS = ("fga", "fta", "tpa", "pts", "reb", "ast", "stl", "blk", "tov")
PCT_STATS = {"fg": ("fgm", "fga"), "ft": ("ftm", "fta"), "tp": ("tpm", "tpa")}
DD_CATS = ("pts", "reb", "ast", "stl", "blk")
OUTPUT_STATS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov")
PROJECTION_COLUMNS = ["player_id", "position", "minutes", "games", "adjusted", *OUTPUT_STATS, "dd_rate"]
SEASON_GAMES = 82
TRAIN_SEASONS = 2
ROTATION_MINUTES = 1000
AGE_PAIR_MINUTES = 500
K_MAX = 1e6

DECAYS = (0.3, 0.5, 0.7, 1.0)
SHRINK_TARGETS = ("position", "league")
MINUTES_BASES = ("season", "last20", "last40", "blend20")
GAMES_KS = (20.0, 41.0, 82.0)
AGE_BINS = ((None, 22, "<=22"), (23, 24, "23-24"), (25, 27, "25-27"), (28, 30, "28-30"), (31, 33, "31-33"), (34, None, ">=34"))
POSITION_GROUPS = {"PG": "G", "SG": "G", "G": "G", "SF": "F", "PF": "F", "F": "F", "C": "C"}


@dataclass(frozen=True)
class ProjectionParams:
    decay: float
    shrink_target: str
    minutes_basis: str
    age_adjust: bool
    games_k: float = 41.0


def projection_grid() -> list[ProjectionParams]:
    return [
        ProjectionParams(d, t, m, a)
        for d, t, m, a in itertools.product(DECAYS, SHRINK_TARGETS, MINUTES_BASES, (False, True))
    ]


def training_window(games: pd.DataFrame, target_season: int, as_of: date) -> pd.DataFrame:
    train = games[(games["season"] >= target_season - TRAIN_SEASONS) & (games["season"] < target_season)]
    if train.empty:
        raise ValueError(f"no training data for season {target_season}")
    if (pd.to_datetime(train["game_date"]) >= pd.Timestamp(as_of)).any():
        raise ValueError("training data must be strictly before as_of")
    return train


def time_weights(game_dates: pd.Series, as_of: date, decay: float) -> np.ndarray:
    days = (pd.Timestamp(as_of) - pd.to_datetime(game_dates)).dt.days.to_numpy(dtype=float)
    return decay ** (days / 365.0)


def position_group(position: str) -> str:
    token = position.split("-")[0] if position else ""
    return POSITION_GROUPS.get(token, "league")


def primary_positions(games: pd.DataFrame) -> pd.Series:
    known = games[games["position"] != ""]
    counts = known.groupby(["player_id", "position"]).size().reset_index(name="n")
    counts = counts.sort_values(["player_id", "n", "position"], ascending=[True, False, True])
    return counts.drop_duplicates("player_id").set_index("player_id")["position"]


def _observed(made, exposure) -> tuple[np.ndarray, np.ndarray]:
    made, exposure = np.asarray(made, dtype=float), np.asarray(exposure, dtype=float)
    mask = exposure > 0
    return made[mask], exposure[mask]


def poisson_k(made, exposure) -> float:
    """Gamma-Poisson empirical Bayes 收縮強度（method of moments），單位同 exposure。"""
    s, n = _observed(made, exposure)
    if len(n) < 2:
        return K_MAX
    m = s.sum() / n.sum()
    v = (n * (s / n - m) ** 2).sum() / n.sum()
    tau2 = v - len(n) * m / n.sum()
    return K_MAX if tau2 <= 0 else min(m / tau2, K_MAX)


def binomial_k(made, attempts) -> float:
    """Beta-binomial empirical Bayes 收縮強度（method of moments），單位同 attempts。"""
    s, n = _observed(made, attempts)
    if len(n) < 2:
        return K_MAX
    m = s.sum() / n.sum()
    v = (n * (s / n - m) ** 2).sum() / n.sum()
    tau2 = v - len(n) * m * (1 - m) / n.sum()
    return K_MAX if tau2 <= 0 else min(max(m * (1 - m) / tau2 - 1, 0.0), K_MAX)


def shrink(made, exposure, k: float, target) -> np.ndarray:
    return (np.asarray(made, dtype=float) + k * np.asarray(target, dtype=float)) / (np.asarray(exposure, dtype=float) + k)


def shrink_targets(made, exposure, groups, mode: str) -> np.ndarray:
    made, exposure, groups = np.asarray(made, dtype=float), np.asarray(exposure, dtype=float), np.asarray(groups)
    league = made.sum() / exposure.sum() if exposure.sum() > 0 else 0.0
    out = np.full(len(made), league)
    if mode == "position":
        for group in set(groups) - {"league"}:
            mask = groups == group
            if exposure[mask].sum() > 0:
                out[mask] = made[mask].sum() / exposure[mask].sum()
    elif mode != "league":
        raise ValueError(f"unknown shrink target {mode}")
    return out


def age_on(birth: date, season: int) -> int:
    ref = date(season, 2, 1)
    return ref.year - birth.year - ((ref.month, ref.day) < (birth.month, birth.day))


def age_bin(age: int) -> str:
    for lo, hi, label in AGE_BINS:
        if (lo is None or age >= lo) and (hi is None or age <= hi):
            return label
    raise ValueError(age)


def _season_rates(train: pd.DataFrame) -> pd.DataFrame:
    cols = list(RATE_STATS) + ["fgm", "ftm", "tpm", "minutes"]
    s = train.groupby(["player_id", "season"])[cols].sum()
    out = pd.DataFrame(index=s.index)
    out["minutes"] = s["minutes"]
    for c in RATE_STATS:
        out[f"r_{c}"] = s[c] / s["minutes"]
    for p, (mk, att) in PCT_STATS.items():
        out[f"p_{p}"] = (s[mk] / s[att]).where(s[att] > 0)
    return out.reset_index()


def age_curve(train: pd.DataFrame, bios: pd.DataFrame) -> dict[str, dict[str, float]]:
    """delta method：相鄰兩季（各 ≥ AGE_PAIR_MINUTES 分鐘）的效率變化，依前一季年齡分組加權平均。"""
    rates = _season_rates(train)
    rates = rates[rates["minutes"] >= AGE_PAIR_MINUTES]
    nxt = rates.assign(season=rates["season"] - 1)
    pairs = rates.merge(nxt, on=["player_id", "season"], suffixes=("_prev", "_next"))
    births = dict(zip(bios["player_id"], bios["birth_date"]))
    pairs = pairs[pairs["player_id"].isin(births)]
    if pairs.empty:
        return {}
    pairs["bin"] = [age_bin(age_on(births[p], s)) for p, s in zip(pairs["player_id"], pairs["season"])]
    pairs["w"] = 2 / (1 / pairs["minutes_prev"] + 1 / pairs["minutes_next"])
    cols = [c for c in rates.columns if c.startswith(("r_", "p_"))]
    curve: dict[str, dict[str, float]] = {}
    for label, grp in pairs.groupby("bin"):
        deltas = {}
        for c in cols:
            d = grp[f"{c}_next"] - grp[f"{c}_prev"]
            ok = d.notna()
            if ok.any():
                deltas[c] = float((d[ok] * grp.loc[ok, "w"]).sum() / grp.loc[ok, "w"].sum())
        curve[label] = deltas
    return curve


def _apply_age(rates: pd.DataFrame, curve: dict, bios: pd.DataFrame, target_season: int) -> pd.DataFrame:
    births = dict(zip(bios["player_id"], bios["birth_date"]))
    out = rates.copy()
    for pid in out.index:
        birth = births.get(pid)
        if birth is None or pd.isna(birth):
            continue
        for col, delta in curve.get(age_bin(age_on(birth, target_season - 1)), {}).items():
            out.loc[pid, col] += delta
    rate_cols = [c for c in out.columns if c.startswith("r_")]
    pct_cols = [c for c in out.columns if c.startswith("p_")]
    out[rate_cols] = out[rate_cols].clip(lower=0)
    out[pct_cols] = out[pct_cols].clip(lower=0, upper=1)
    return out


def base_minutes(train: pd.DataFrame, basis: str) -> pd.Series:
    t = train.sort_values(["player_id", "game_date"])
    last_season = t.groupby("player_id")["season"].transform("max")
    season_avg = t[t["season"] == last_season].groupby("player_id")["minutes"].mean()

    def tail(n: int) -> pd.Series:
        return t.groupby("player_id").tail(n).groupby("player_id")["minutes"].mean()

    if basis == "season":
        return season_avg
    if basis == "last20":
        return tail(20)
    if basis == "last40":
        return tail(40)
    if basis == "blend20":
        return 0.5 * season_avg + 0.5 * tail(20)
    raise ValueError(f"unknown minutes basis {basis}")


def projected_games(train: pd.DataFrame, target_season: int, decay: float, k: float) -> tuple[pd.Series, float]:
    ps = train.groupby(["player_id", "season"]).agg(gp=("event_id", "count"), minutes=("minutes", "sum")).reset_index()
    rotation = ps[ps["minutes"] >= ROTATION_MINUTES]
    base = rotation if len(rotation) else ps
    mu = base["gp"].sum() / (len(base) * SEASON_GAMES)
    w = decay ** (target_season - 1 - ps["season"])
    num = (w * ps["gp"]).groupby(ps["player_id"]).sum()
    den = (w * SEASON_GAMES).groupby(ps["player_id"]).sum()
    rate = (num + k * mu) / (den + k)
    return rate * SEASON_GAMES, float(mu)


def _weighted_totals(train: pd.DataFrame, weights: np.ndarray, index: pd.Index) -> pd.DataFrame:
    cols = list(RATE_STATS) + ["fgm", "ftm", "tpm", "minutes"]
    weighted = train[cols].mul(weights, axis=0)
    weighted["player_id"] = train["player_id"].to_numpy()
    return weighted.groupby("player_id").sum().reindex(index, fill_value=0.0)


def _dd_inputs(train: pd.DataFrame, weights: np.ndarray, minutes: pd.Series) -> pd.DataFrame:
    t = train.assign(w=weights)
    t = t[t["minutes"] > 0]
    factor = t["player_id"].map(minutes).fillna(0.0) / t["minutes"]
    hits = sum((t[c] * factor >= 10).astype(int) for c in DD_CATS) >= 2
    df = pd.DataFrame({"player_id": t["player_id"], "made": hits.astype(float) * t["w"], "n": t["w"]})
    return df.groupby("player_id")[["made", "n"]].sum().reindex(minutes.index, fill_value=0.0)


def shrinkage_strengths(train: pd.DataFrame, weights: np.ndarray) -> dict[str, float]:
    """各類別的收縮強度（報告用；與 project 內部使用的估計相同）。"""
    index = pd.Index(sorted(train["player_id"].unique()), name="player_id")
    totals = _weighted_totals(train, weights, index)
    k = {f"r_{c}": poisson_k(totals[c], totals["minutes"]) for c in RATE_STATS}
    k |= {f"p_{p}": binomial_k(totals[mk], totals[att]) for p, (mk, att) in PCT_STATS.items()}
    dd = _dd_inputs(train, weights, base_minutes(train, "season").reindex(index).fillna(0.0))
    k["dd"] = binomial_k(dd["made"], dd["n"])
    return k


def project(games: pd.DataFrame, bios: pd.DataFrame, as_of: date, target_season: int,
            params: ProjectionParams, adjustments: pd.DataFrame | None = None) -> pd.DataFrame:
    train = training_window(games, target_season, as_of)
    weights = time_weights(train["game_date"], as_of, params.decay)
    adj = (adjustments[adjustments["season"] == target_season] if adjustments is not None
           else pd.DataFrame(columns=["season", "player_id", "minutes", "games"]))
    index = pd.Index(sorted(set(train["player_id"]) | set(adj["player_id"])), name="player_id")
    positions = primary_positions(train).reindex(index).fillna("")
    groups = positions.map(position_group).to_numpy()

    totals = _weighted_totals(train, weights, index)
    rates = pd.DataFrame(index=index)
    for c in RATE_STATS:
        k = poisson_k(totals[c], totals["minutes"])
        rates[f"r_{c}"] = shrink(totals[c], totals["minutes"], k, shrink_targets(totals[c], totals["minutes"], groups, params.shrink_target))
    for p, (mk, att) in PCT_STATS.items():
        k = binomial_k(totals[mk], totals[att])
        rates[f"p_{p}"] = shrink(totals[mk], totals[att], k, shrink_targets(totals[mk], totals[att], groups, params.shrink_target))
    if params.age_adjust:
        rates = _apply_age(rates, age_curve(train, bios), bios, target_season)

    minutes = base_minutes(train, params.minutes_basis).reindex(index).fillna(0.0)
    games_proj, mu = projected_games(train, target_season, params.decay, params.games_k)
    games_out = games_proj.reindex(index).fillna(mu * SEASON_GAMES)
    adjusted = pd.Series(False, index=index)
    for row in adj.itertuples(index=False):
        minutes[row.player_id] = float(row.minutes)
        if pd.notna(row.games):
            games_out[row.player_id] = float(row.games)
        adjusted[row.player_id] = True

    dd = _dd_inputs(train, weights, minutes)
    dd_k = binomial_k(dd["made"], dd["n"])
    dd_rate = pd.Series(shrink(dd["made"], dd["n"], dd_k, shrink_targets(dd["made"], dd["n"], groups, params.shrink_target)), index=index)

    out = pd.DataFrame(index=index)
    out["position"] = positions
    out["minutes"] = minutes
    out["games"] = games_out
    out["adjusted"] = adjusted
    out["fga"] = rates["r_fga"] * minutes
    out["fgm"] = out["fga"] * rates["p_fg"]
    out["fta"] = rates["r_fta"] * minutes
    out["ftm"] = out["fta"] * rates["p_ft"]
    out["tpa"] = rates["r_tpa"] * minutes
    out["tpm"] = out["tpa"] * rates["p_tp"]
    for c in ("pts", "reb", "ast", "stl", "blk", "tov"):
        out[c] = rates[f"r_{c}"] * minutes
    out["dd_rate"] = dd_rate.where(minutes > 0, 0.0)
    return out.reset_index()[PROJECTION_COLUMNS]
```

- [ ] **Step 4: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_projection.py -v`，然後跑 `venv/bin/pytest -q`
Expected: 19 passed；全部通過，輸出不能有 warning。

如果 pandas 出現 FutureWarning，要修改程式碼消除它，**不要壓掉 warning**。

- [ ] **Step 5: Commit**

```bash
git add analysis/projection.py tests/test_analysis_projection.py
git commit -m "feat: add layer-1 projection with empirical-Bayes shrinkage, minutes, games and age curve

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: 第 1 層回測（`backtest.py` 前半）

**Files:**
- Create: `analysis/backtest.py`, `tests/test_analysis_backtest_layer1.py`
- Modify: `docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`

**Interfaces:**
- Consumes：`analysis.projection.project`、`projection_grid`、`ProjectionParams`、`GAMES_KS`；`analysis.categories`
- Produces（`analysis.backtest`）：
  - `BACKTEST_TARGETS = (2025, 2026)`、`EVAL_MINUTES = 500`
  - `standardized_rmse(pred, actual, weights) -> float`
  - `per_game_errors(proj, games, target_season) -> dict[str, float]`：11 類 ＋ `"mean"`
  - `games_error(proj, games, target_season) -> float`
  - `run_layer1(games, bios, openers, targets=BACKTEST_TARGETS) -> tuple[pd.DataFrame, pd.DataFrame, ProjectionParams]`：
    - `(grid_results, games_results, best)`
    - `grid_results` 依 `score` 升冪排序，欄位為 `decay, shrink_target, minutes_basis, age_adjust`、11 類、`score`
    - `games_results` 欄位為 `games_k, rmse`
    - `best` 已帶入勝出的 `games_k`

- [ ] **Step 1: 寫失敗的測試 `tests/test_analysis_backtest_layer1.py`**

```python
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import backtest as bt
from analysis.projection import ProjectionParams, project
from tests.analysis_support import frame, game

NO_BIOS = pd.DataFrame(columns=["player_id", "birth_date"])


def season_games(pid, season, start, n=40, **kw):
    return [game(pid, start + timedelta(days=2 * i), season, **kw) for i in range(n)]


def league(seasons=(2023, 2024, 2025, 2026)):
    rows = []
    for s in seasons:
        start = date(s - 1, 10, 25)
        for i in range(12):
            rows += season_games(f"p{i}", s, start, minutes=30, position="GFC"[i % 3], pts=8 + i, reb=3 + i % 5,
                                 ast=2 + i % 4, stl=1, blk=i % 2, tov=2, fga=10, fgm=4 + i % 3, fta=4, ftm=3, tpa=4, tpm=1 + i % 2)
    return frame(rows)


OPENERS = {s: date(s - 1, 10, 25) for s in (2023, 2024, 2025, 2026)}


def test_standardized_rmse():
    pred, actual, w = np.array([1.0, 3.0]), np.array([2.0, 4.0]), np.array([1.0, 1.0])
    assert bt.standardized_rmse(pred, actual, w) == pytest.approx(1.0 / 1.0)


def test_perfect_projection_has_zero_error():
    games = league()
    actual = games[games["season"] == 2026]
    tot = actual.groupby("player_id").sum(numeric_only=True)
    gp = actual.groupby("player_id").size()
    proj = pd.DataFrame({"player_id": tot.index, "minutes": 30.0, "games": gp.values.astype(float)})
    for c in ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov"):
        proj[c] = (tot[c] / gp).values
    proj["dd_rate"] = (tot["dd"] / gp).values
    errors = bt.per_game_errors(proj, games, 2026)
    assert set(errors) == set(bt.CATEGORIES) | {"mean"}
    assert errors["mean"] == pytest.approx(0.0, abs=1e-9)


def test_layer1_uses_only_prior_seasons():
    games = league()
    poisoned = games.copy()
    poisoned.loc[poisoned["season"] == 2026, "pts"] = 999
    params = ProjectionParams(1.0, "league", "season", False)
    a = project(games, NO_BIOS, OPENERS[2026], 2026, params)
    b = project(poisoned, NO_BIOS, OPENERS[2026], 2026, params)
    pd.testing.assert_frame_equal(a, b)


def test_run_layer1_returns_ranked_grid_and_best():
    grid, games_results, best = bt.run_layer1(league(), NO_BIOS, OPENERS, targets=(2025, 2026))
    assert len(grid) == 96
    assert grid["score"].is_monotonic_increasing
    assert list(games_results["games_k"]) == [20.0, 41.0, 82.0]
    top = grid.iloc[0]
    assert (best.decay, best.shrink_target, best.minutes_basis, best.age_adjust) == (
        top["decay"], top["shrink_target"], top["minutes_basis"], top["age_adjust"])
    assert best.games_k == games_results.sort_values(["rmse", "games_k"]).iloc[0]["games_k"]
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_backtest_layer1.py -v`
Expected: FAIL，`ImportError`。

- [ ] **Step 3: 實作 `analysis/backtest.py`（第 1 層部分）**

```python
"""兩層回測（spec §4.6、§5.5）、報告與 params.json。"""
from dataclasses import asdict, replace

import numpy as np
import pandas as pd

from analysis.categories import CATEGORIES, PCT
from analysis.projection import GAMES_KS, ProjectionParams, project, projection_grid

BACKTEST_TARGETS = (2025, 2026)
EVAL_MINUTES = 500
COUNT_PRED = {"tpm": "tpm", "pts": "pts", "reb": "reb", "ast": "ast", "stl": "stl", "blk": "blk", "tov": "tov", "dd": "dd_rate"}


def standardized_rmse(pred, actual, weights) -> float:
    pred, actual, w = (np.asarray(x, dtype=float) for x in (pred, actual, weights))
    w = w / w.sum()
    rmse = np.sqrt((w * (pred - actual) ** 2).sum())
    mean = (w * actual).sum()
    sd = np.sqrt((w * (actual - mean) ** 2).sum())
    return float(rmse / sd) if sd > 0 else float(rmse)


def per_game_errors(proj: pd.DataFrame, games: pd.DataFrame, target_season: int) -> dict[str, float]:
    actual = games[games["season"] == target_season]
    tot = actual.groupby("player_id").sum(numeric_only=True)
    gp = actual.groupby("player_id").size()
    p = proj.set_index("player_id")
    ids = tot.index[(tot["minutes"] >= EVAL_MINUTES) & tot.index.isin(p.index)]
    tot, gp, p = tot.loc[ids], gp.loc[ids], p.loc[ids]
    errors = {}
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            mask = (tot[att] > 0) & (p[att] > 0)
            a, pr = tot.loc[mask, mk] / tot.loc[mask, att], p.loc[mask, mk] / p.loc[mask, att]
        else:
            mask = pd.Series(True, index=ids)
            a, pr = tot[cat] / gp, p[COUNT_PRED[cat]]
        errors[cat] = standardized_rmse(pr, a, tot.loc[mask, "minutes"])
    errors["mean"] = float(np.mean([errors[c] for c in CATEGORIES]))
    return errors


def games_error(proj: pd.DataFrame, games: pd.DataFrame, target_season: int) -> float:
    prev = games[games["season"] == target_season - 1].groupby("player_id")["minutes"].sum()
    actual = games[games["season"] == target_season].groupby("player_id").size()
    p = proj.set_index("player_id")["games"]
    ids = prev.index[(prev >= EVAL_MINUTES)].intersection(actual.index).intersection(p.index)
    return float(np.sqrt(((p.loc[ids] - actual.loc[ids]) ** 2).mean()))


def run_layer1(games, bios, openers, targets=BACKTEST_TARGETS):
    rows = []
    for params in projection_grid():
        errs = [per_game_errors(project(games, bios, openers[t], t, params), games, t) for t in targets]
        row = {k: v for k, v in asdict(params).items() if k != "games_k"}
        row |= {cat: float(np.mean([e[cat] for e in errs])) for cat in CATEGORIES}
        row["score"] = float(np.mean([e["mean"] for e in errs]))
        rows.append(row)
    grid = pd.DataFrame(rows).sort_values(
        ["score", "decay", "shrink_target", "minutes_basis", "age_adjust"], kind="mergesort"
    ).reset_index(drop=True)
    top = grid.iloc[0]
    best = ProjectionParams(float(top["decay"]), str(top["shrink_target"]), str(top["minutes_basis"]), bool(top["age_adjust"]))
    games_rows = []
    for k in GAMES_KS:
        candidate = replace(best, games_k=k)
        rmse = np.mean([games_error(project(games, bios, openers[t], t, candidate), games, t) for t in targets])
        games_rows.append({"games_k": k, "rmse": float(rmse)})
    games_results = pd.DataFrame(games_rows)
    best_k = float(games_results.sort_values(["rmse", "games_k"], kind="mergesort").iloc[0]["games_k"])
    return grid, games_results, replace(best, games_k=best_k)
```

- [ ] **Step 4: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_backtest_layer1.py -v`
Expected: 4 passed。`run_layer1` 用人造資料大約跑數十秒，這是可以接受的。

- [ ] **Step 5: spec 同步（實作細節修正）**

`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md` §4.6：

- 「候選組合 … 共 4 × 2 × 4 × 3 × 2 = 192 組，全部跑」改為：

  > 每場效率相關的候選 4 × 2 × 4 × 2 = 96 組，以 11 類標準化 RMSE 選出；`k_g` 只影響出賽場數，與每場 RMSE 無關，因此另以「預測出賽場數 vs 實際出賽場數」的 RMSE（評估對象：前一季 ≥ 500 分鐘、目標季有出賽的球員）在勝出組上從 3 個候選中選出。

- 加一句：

  > 訓練窗口固定為目標季的前兩季，回測與正式預測（2027 用 2025、2026）一致。

- [ ] **Step 6: Commit**

```bash
git add analysis/backtest.py tests/test_analysis_backtest_layer1.py docs/superpowers/specs/2026-10-03-preseason-valuation-design.md
git commit -m "feat: add layer-1 backtest over the 96-candidate grid plus games_k selection

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: 第 2 層——估價（`valuation.py`）

**Files:**
- Create: `analysis/valuation.py`, `tests/test_analysis_valuation.py`
- Modify: `docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`

**Interfaces:**
- Consumes：`analysis.categories`；投影 DataFrame（`PROJECTION_COLUMNS`）
- Produces（`analysis.valuation`）：
  - `ROSTER_SPOTS = 156`、`BUDGET = 2400`、`MIN_WEEKS = 15`、`VALUE_COLUMNS = ["player_id", *CATEGORIES, "total", "rank", "dollars", "method"]`
  - `weekly_expectation(proj, weeks) -> DataFrame`（index 為 player_id）
  - `contributions(wk, pool) -> DataFrame[CATEGORIES]`
  - `category_scores(x, pool, tau2=None) -> DataFrame[CATEGORIES]`
  - `auction_dollars(total_sorted, spots=ROSTER_SPOTS, budget=BUDGET) -> np.ndarray`
  - `check_dollars(values, spots=ROSTER_SPOTS, budget=BUDGET) -> None`：不成立時 raise ValueError
  - `value_players(proj, weeks, method, tau2=None, spots=ROSTER_SPOTS, budget=BUDGET) -> DataFrame[VALUE_COLUMNS]`：依 rank 排序
  - `weekly_variance(player_weeks, min_weeks=MIN_WEEKS) -> dict[str, float]`

- [ ] **Step 1: 寫失敗的測試 `tests/test_analysis_valuation.py`**

```python
import numpy as np
import pandas as pd
import pytest

from analysis import valuation as va
from analysis.categories import CATEGORIES

STATS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd_rate")


def proj(n=200, seed=0):
    rng = np.random.default_rng(seed)
    df = pd.DataFrame({"player_id": [f"p{i:03d}" for i in range(n)], "games": 70.0})
    for c in STATS:
        df[c] = rng.uniform(0.5, 10.0, n)
    df["fgm"] = df["fga"] * rng.uniform(0.4, 0.55, n)
    df["ftm"] = df["fta"] * rng.uniform(0.6, 0.9, n)
    df["tpm"] = df["tpa"] * rng.uniform(0.3, 0.4, n)
    df["dd_rate"] = rng.uniform(0, 0.5, n)
    return df


def test_weekly_expectation_scales_by_games():
    p = proj(3)
    wk = va.weekly_expectation(p, weeks=25)
    assert wk.loc["p000", "pts"] == pytest.approx(p.loc[0, "pts"] * 70 / 25)


def test_zero_attempt_player_has_zero_pct_contribution():
    p = proj(3)
    p.loc[0, ["fta", "ftm"]] = 0.0
    wk = va.weekly_expectation(p, 25)
    x = va.contributions(wk, wk.index)
    assert x.loc["p000", "ft_pct"] == 0.0
    assert np.isfinite(x.to_numpy()).all()


def test_turnovers_are_negative():
    wk = va.weekly_expectation(proj(3), 25)
    x = va.contributions(wk, wk.index)
    assert (x["tov"] < 0).all()


def test_volume_weighted_pct_direction():
    p = proj(3)
    p.loc[0, ["fta", "ftm"]] = [10.0, 6.0]  # 60%、大量
    p.loc[1, ["fta", "ftm"]] = [1.0, 0.6]   # 60%、少量
    p.loc[2, ["fta", "ftm"]] = [5.0, 4.5]   # 90%
    wk = va.weekly_expectation(p, 25)
    x = va.contributions(wk, wk.index)
    assert x.loc["p000", "ft_pct"] < x.loc["p001", "ft_pct"] < 0 < x.loc["p002", "ft_pct"]


def test_g_equals_z_when_tau_zero_and_tau_shrinks_weight():
    wk = va.weekly_expectation(proj(50), 25)
    x = va.contributions(wk, wk.index)
    z = va.category_scores(x, wk.index)
    g0 = va.category_scores(x, wk.index, {c: 0.0 for c in CATEGORIES})
    pd.testing.assert_frame_equal(z, g0)
    big = {c: 0.0 for c in CATEGORIES} | {"stl": 1e6}
    g = va.category_scores(x, wk.index, big)
    assert g["stl"].abs().max() < z["stl"].abs().max()


def test_auction_dollars_integrity():
    values = va.value_players(proj(), 25, "z")
    va.check_dollars(values)
    assert values["dollars"].sum() == pytest.approx(2400)
    assert (values["dollars"] >= 1).sum() == 156
    assert (values.loc[values["rank"] > 156, "dollars"] == 0).all()
    assert values["dollars"].is_monotonic_decreasing
    assert list(values.columns) == va.VALUE_COLUMNS


def test_check_dollars_rejects_bad_totals():
    values = va.value_players(proj(), 25, "z")
    values.loc[0, "dollars"] += 5
    with pytest.raises(ValueError, match="2400"):
        va.check_dollars(values)


def test_ties_break_by_player_id():
    p = proj(200)
    p.loc[1, STATS] = p.loc[0, STATS].to_numpy()
    values = va.value_players(p, 25, "z").set_index("player_id")
    assert values.loc["p000", "rank"] == values.loc["p001", "rank"] - 1


def test_g_requires_tau():
    with pytest.raises(ValueError, match="tau2"):
        va.value_players(proj(), 25, "g")


def test_weekly_variance():
    rows = []
    for w in range(1, 21):
        rows.append({"season": 2025, "week_num": w, "player_id": "a", "games_played": 3,
                     "fgm": 10, "fga": 20, "ftm": 5, "fta": 5, "tpm": 2, "tpa": 6,
                     "pts": 20 if w % 2 else 40, "reb": 10, "ast": 5, "stl": 2, "blk": 1, "tov": 3, "dd": 1})
    rows.append({**rows[0], "player_id": "short", "week_num": 1})
    tau2 = va.weekly_variance(pd.DataFrame(rows))
    assert set(tau2) == set(CATEGORIES)
    assert tau2["pts"] == pytest.approx(pd.Series([20, 40] * 10).var(ddof=1))
    assert tau2["reb"] == 0.0
    assert tau2["fg_pct"] == pytest.approx(0.0)
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_valuation.py -v`
Expected: FAIL，`ImportError`。

- [ ] **Step 3: 實作 `analysis/valuation.py`**

```python
"""第 2 層：估價（spec §5）。Z／G-score、替補等級、拍賣金額。"""
import numpy as np
import pandas as pd

from analysis.categories import CATEGORIES, NEGATIVE, PCT

ROSTER_SPOTS = 156
BUDGET = 2400
MIN_WEEKS = 15
MAX_POOL_ITERATIONS = 50
COUNT_SOURCE = {"tpm": "tpm", "pts": "pts", "reb": "reb", "ast": "ast", "stl": "stl", "blk": "blk", "tov": "tov", "dd": "dd_rate"}
WEEKLY_STATS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd_rate")
VALUE_COLUMNS = ["player_id", *CATEGORIES, "total", "rank", "dollars", "method"]


def weekly_expectation(proj: pd.DataFrame, weeks: int) -> pd.DataFrame:
    p = proj.set_index("player_id")
    return p[list(WEEKLY_STATS)].mul(p["games"] / weeks, axis=0)


def contributions(wk: pd.DataFrame, pool) -> pd.DataFrame:
    x = pd.DataFrame(index=wk.index)
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            attempts = wk.loc[pool, att].sum()
            pool_pct = wk.loc[pool, mk].sum() / attempts if attempts > 0 else 0.0
            x[cat] = wk[mk] - wk[att] * pool_pct
        else:
            x[cat] = -wk[COUNT_SOURCE[cat]] if cat in NEGATIVE else wk[COUNT_SOURCE[cat]]
    return x


def category_scores(x: pd.DataFrame, pool, tau2: dict[str, float] | None = None) -> pd.DataFrame:
    scores = pd.DataFrame(index=x.index)
    for cat in CATEGORIES:
        mu = x.loc[pool, cat].mean()
        var = x.loc[pool, cat].var(ddof=0) + (tau2[cat] if tau2 is not None else 0.0)
        scores[cat] = (x[cat] - mu) / np.sqrt(var) if var > 0 else 0.0
    return scores


def _ranked(total: pd.Series) -> pd.Index:
    order = pd.DataFrame({"total": total.to_numpy(), "player_id": total.index}).sort_values(
        ["total", "player_id"], ascending=[False, True], kind="mergesort")
    return pd.Index(order["player_id"], name="player_id")


def auction_dollars(total_sorted: pd.Series, spots: int = ROSTER_SPOTS, budget: int = BUDGET) -> np.ndarray:
    total = total_sorted.to_numpy(dtype=float)
    var = np.clip(total[:spots] - total[spots - 1], 0, None)
    dollars = np.zeros(len(total))
    extra = budget - spots
    dollars[:spots] = 1 + (var / var.sum() * extra if var.sum() > 0 else extra / spots)
    return dollars


def check_dollars(values: pd.DataFrame, spots: int = ROSTER_SPOTS, budget: int = BUDGET) -> None:
    total = values["dollars"].sum()
    if abs(total - budget) > 1e-6:
        raise ValueError(f"dollars sum to {total:.4f}, expected {budget}")
    paid = int((values["dollars"] >= 1).sum())
    if paid != spots:
        raise ValueError(f"{paid} players have >= $1, expected {spots}")


def value_players(proj: pd.DataFrame, weeks: int, method: str, tau2: dict[str, float] | None = None,
                  spots: int = ROSTER_SPOTS, budget: int = BUDGET) -> pd.DataFrame:
    if method not in ("z", "g"):
        raise ValueError(f"unknown method {method}")
    if method == "g" and tau2 is None:
        raise ValueError("method 'g' requires tau2")
    wk = weekly_expectation(proj, weeks)
    if len(wk) < spots:
        raise ValueError(f"need at least {spots} players, got {len(wk)}")
    pool = wk.index
    for _ in range(MAX_POOL_ITERATIONS):
        scores = category_scores(contributions(wk, pool), pool, tau2 if method == "g" else None)
        total = scores.sum(axis=1)
        new_pool = _ranked(total)[:spots]
        if set(new_pool) == set(pool):
            break
        pool = new_pool
    order = _ranked(total)
    out = scores.loc[order].copy()
    out["total"] = total.loc[order]
    out["rank"] = np.arange(1, len(out) + 1)
    out["dollars"] = auction_dollars(out["total"], spots, budget)
    out["method"] = method
    return out.reset_index()[VALUE_COLUMNS]


def weekly_variance(player_weeks: pd.DataFrame, min_weeks: int = MIN_WEEKS) -> dict[str, float]:
    """每週隨機起伏 τ²：以「同一季出賽 ≥ min_weeks 週」的球員季為代理球員池，取週間變異的平均。"""
    w = player_weeks.copy()
    sizes = w.groupby(["season", "player_id"])["week_num"].transform("size")
    w = w[sizes >= min_weeks]
    keys = [w["season"], w["player_id"]]
    tau2 = {}
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            attempts = w.groupby(keys)[att].transform("sum")
            pct = (w.groupby(keys)[mk].transform("sum") / attempts).where(attempts > 0, 0.0)
            vals = w[mk] - w[att] * pct
        else:
            vals = w[cat]
        tau2[cat] = float(vals.groupby(keys).var(ddof=1).mean())
    return tau2
```

- [ ] **Step 4: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_valuation.py -v`
Expected: 10 passed，沒有 warning。

- [ ] **Step 5: spec 同步**

在 §5.3 的 `τ_c²` 說明後加一句：

> 球員池要估價後才知道，因此 `τ_c²` 以「訓練窗口內同一季出賽 ≥ 15 週」的球員季為代理球員池計算。

- [ ] **Step 6: Commit**

```bash
git add analysis/valuation.py tests/test_analysis_valuation.py docs/superpowers/specs/2026-10-03-preseason-valuation-design.md
git commit -m "feat: add layer-2 valuation with Z/G scores, replacement level and auction dollars

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: 模擬聯盟（`simulate.py`）

**Files:**
- Create: `analysis/simulate.py`, `tests/test_analysis_simulate.py`

**Interfaces:**
- Consumes：`analysis.categories`、`analysis.projection.position_group`
- Produces（`analysis.simulate`）：
  - `SLOTS`、`TEAMS = 12`、`ROUNDS = 13`、`STAT_COLUMNS`（同 `analysis.categories.STAT_COLUMNS`）
  - `eligible_slots(position: str) -> frozenset[str]`
  - `snake_draft(rankings: list[list[str]], rounds=ROUNDS) -> list[list[str]]`
  - `daily_lineup(playing, rank_index, eligibility) -> tuple[list[str], int]`：回傳 `(placed, blocked)`
  - `@dataclass(frozen=True) SeasonData(weeks, days, stats)`；`season_data(games) -> SeasonData`
  - `category_wins(a, b) -> tuple[int, int]`
  - `play_season(totals, weeks, seed) -> np.ndarray`：每隊勝率
  - `run_league(tested, baseline, seat, seed, data, eligibility) -> tuple[float, float]`：`(受測隊勝率, 每隊每週平均 blocked 數)`

- [ ] **Step 1: 寫失敗的測試 `tests/test_analysis_simulate.py`**

```python
from datetime import date, timedelta

import numpy as np

from analysis import simulate as sim
from tests.analysis_support import frame, game


def test_eligible_slots_handles_combo_and_unknown():
    assert sim.eligible_slots("G") == {"PG", "SG", "G", "UTIL"}
    assert sim.eligible_slots("C") == {"C", "UTIL"}
    assert sim.eligible_slots("G-F") == {"PG", "SG", "G", "SF", "PF", "F", "UTIL"}
    assert sim.eligible_slots("") == {"UTIL"}


def test_snake_draft_order():
    ranking = [f"p{i}" for i in range(30)]
    rosters = sim.snake_draft([ranking, ranking, ranking], rounds=2)
    assert rosters == [["p0", "p5"], ["p1", "p4"], ["p2", "p3"]]


def test_snake_draft_uses_each_teams_ranking():
    a = [f"p{i}" for i in range(10)]
    b = list(reversed(a))
    assert sim.snake_draft([a, b], rounds=1) == [["p0"], ["p9"]]


def test_daily_lineup_respects_positions_and_counts_blocked():
    elig = {f"c{i}": sim.eligible_slots("C") for i in range(5)}
    rank = {f"c{i}": i for i in range(5)}
    placed, blocked = sim.daily_lineup(list(rank), rank, elig)
    assert placed == ["c0", "c1", "c2", "c3"]  # 2 C + 2 UTIL
    assert blocked == 1


def test_category_wins_and_negative_tov():
    idx = {c: i for i, c in enumerate(sim.STAT_COLUMNS)}
    a, b = np.zeros(len(sim.STAT_COLUMNS)), np.zeros(len(sim.STAT_COLUMNS))
    a[idx["pts"]], b[idx["pts"]] = 10, 5
    a[idx["tov"]], b[idx["tov"]] = 1, 3
    a[idx["fgm"]], a[idx["fga"]] = 5, 10
    b[idx["fgm"]], b[idx["fga"]] = 4, 10
    assert sim.category_wins(a, b) == (3, 0)


def _season(players, days=14):
    rows = []
    for d in range(days):
        day = date(2025, 10, 20) + timedelta(days=d)
        for pid, (pos, pts) in players.items():
            rows.append(game(pid, day, 2026, position=pos, week_num=d // 7 + 1, pts=pts, reb=pts, ast=pts,
                             stl=pts, blk=pts, tpm=pts, tpa=pts * 2, fgm=pts, fga=pts * 2, ftm=pts, fta=pts * 2, tov=0, dd=1))
    return frame(rows)


def test_stronger_team_always_wins():
    data = sim.season_data(_season({"s": ("G", 10), "w": ("G", 1)}))
    elig = {"s": sim.eligible_slots("G"), "w": sim.eligible_slots("G")}
    totals = [sim.team_weekly_totals(["s"], {"s": 0}, elig, data)[0], sim.team_weekly_totals(["w"], {"w": 0}, elig, data)[0]]
    rates = sim.play_season(totals, data.weeks, seed=0)
    assert list(rates) == [1.0, 0.0]


def test_identical_teams_tie():
    data = sim.season_data(_season({"a": ("G", 5), "b": ("G", 5)}))
    elig = {p: sim.eligible_slots("G") for p in "ab"}
    totals = [sim.team_weekly_totals([p], {p: 0}, elig, data)[0] for p in "ab"]
    assert list(sim.play_season(totals, data.weeks, seed=0)) == [0.5, 0.5]


def test_run_league_is_deterministic():
    players = {f"p{i:03d}": ("GFC"[i % 3], 1 + i % 7) for i in range(200)}
    data = sim.season_data(_season(players))
    elig = {p: sim.eligible_slots(pos) for p, (pos, _) in players.items()}
    tested = sorted(players)
    baseline = sorted(players, reverse=True)
    first = sim.run_league(tested, baseline, seat=3, seed=7, data=data, eligibility=elig)
    second = sim.run_league(tested, baseline, seat=3, seed=7, data=data, eligibility=elig)
    assert first == second
    assert 0.0 <= first[0] <= 1.0
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_simulate.py -v`
Expected: FAIL，`ImportError`。

- [ ] **Step 3: 實作 `analysis/simulate.py`**

```python
"""模擬聯盟（spec §5.5）：蛇形選秀、每日排先發、逐週 H2H Most Categories。"""
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from analysis.categories import CATEGORIES, NEGATIVE, PCT, STAT_COLUMNS
from analysis.projection import position_group

SLOTS = ("C", "C", "PG", "SG", "SF", "PF", "G", "F", "UTIL", "UTIL")
GROUP_SLOTS = {"G": {"PG", "SG", "G"}, "F": {"SF", "PF", "F"}, "C": {"C"}}
TEAMS = 12
ROUNDS = 13
_IDX = {c: i for i, c in enumerate(STAT_COLUMNS)}


def eligible_slots(position: str) -> frozenset[str]:
    slots = {"UTIL"}
    for token in position.split("-") if position else ():
        slots |= GROUP_SLOTS.get(position_group(token), set())
    return frozenset(slots)


def snake_draft(rankings: list[list[str]], rounds: int = ROUNDS) -> list[list[str]]:
    teams = len(rankings)
    taken: set[str] = set()
    rosters: list[list[str]] = [[] for _ in range(teams)]
    cursor = [0] * teams
    for r in range(rounds):
        for t in (range(teams) if r % 2 == 0 else range(teams - 1, -1, -1)):
            ranking, i = rankings[t], cursor[t]
            while ranking[i] in taken:
                i += 1
            taken.add(ranking[i])
            rosters[t].append(ranking[i])
            cursor[t] = i + 1
    return rosters


def daily_lineup(playing: list[str], rank_index: dict[str, int], eligibility: dict[str, frozenset]) -> tuple[list[str], int]:
    open_slots = list(SLOTS)
    placed, blocked = [], 0
    for pid in sorted(playing, key=lambda p: (rank_index[p], p)):
        slot = next((s for s in open_slots if s in eligibility[pid]), None)
        if slot is None:
            blocked += bool(open_slots)
            continue
        open_slots.remove(slot)
        placed.append(pid)
    return placed, blocked


@dataclass(frozen=True)
class SeasonData:
    weeks: tuple[int, ...]
    days: tuple[tuple[int, date], ...]
    stats: dict


def season_data(games: pd.DataFrame) -> SeasonData:
    stats: dict[date, dict[str, np.ndarray]] = {}
    values = games[list(STAT_COLUMNS)].to_numpy(dtype=float)
    for pid, day, row in zip(games["player_id"], games["game_date"], values):
        stats.setdefault(day, {})[pid] = row
    days = tuple(sorted(set(zip(games["week_num"], games["game_date"])), key=lambda wd: wd[1]))
    return SeasonData(weeks=tuple(sorted({w for w, _ in days})), days=days, stats=stats)


def team_weekly_totals(roster, rank_index, eligibility, data: SeasonData) -> tuple[dict[int, np.ndarray], int]:
    totals = {w: np.zeros(len(STAT_COLUMNS)) for w in data.weeks}
    blocked = 0
    for week, day in data.days:
        today = data.stats.get(day, {})
        placed, b = daily_lineup([p for p in roster if p in today], rank_index, eligibility)
        blocked += b
        for pid in placed:
            totals[week] += today[pid]
    return totals, blocked


def _value(totals: np.ndarray, cat: str) -> float:
    if cat in PCT:
        mk, att = PCT[cat]
        return totals[_IDX[mk]] / totals[_IDX[att]] if totals[_IDX[att]] > 0 else 0.0
    return totals[_IDX[cat]]


def category_wins(a: np.ndarray, b: np.ndarray) -> tuple[int, int]:
    wins_a = wins_b = 0
    for cat in CATEGORIES:
        va, vb = _value(a, cat), _value(b, cat)
        if va == vb:
            continue
        a_better = va < vb if cat in NEGATIVE else va > vb
        wins_a += a_better
        wins_b += not a_better
    return wins_a, wins_b


def play_season(totals: list[dict[int, np.ndarray]], weeks: tuple[int, ...], seed: int) -> np.ndarray:
    n = len(totals)
    rng = np.random.default_rng(seed)
    points = np.zeros(n)
    for week in weeks:
        order = rng.permutation(n)
        for a, b in zip(order[0::2], order[1::2]):
            ca, cb = category_wins(totals[a][week], totals[b][week])
            if ca > cb:
                points[a] += 1
            elif cb > ca:
                points[b] += 1
            else:
                points[a] += 0.5
                points[b] += 0.5
    return points / len(weeks)


def run_league(tested: list[str], baseline: list[str], seat: int, seed: int, data: SeasonData,
               eligibility: dict[str, frozenset]) -> tuple[float, float]:
    rankings = [baseline] * TEAMS
    rankings[seat] = tested
    rosters = snake_draft(rankings)
    index_tested = {p: i for i, p in enumerate(tested)}
    index_base = {p: i for i, p in enumerate(baseline)}
    totals, blocked = [], 0
    for t, roster in enumerate(rosters):
        team_totals, b = team_weekly_totals(roster, index_tested if t == seat else index_base, eligibility, data)
        totals.append(team_totals)
        blocked += b
    rates = play_season(totals, data.weeks, seed)
    return float(rates[seat]), blocked / (TEAMS * len(data.weeks))
```

- [ ] **Step 4: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_simulate.py -v`
Expected: 8 passed。

- [ ] **Step 5: Commit**

```bash
git add analysis/simulate.py tests/test_analysis_simulate.py
git commit -m "feat: add league simulator with snake draft, daily lineups and weekly H2H

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: 第 2 層回測、報告與 params.json（`backtest.py` 後半）

**Files:**
- Modify: `analysis/backtest.py`
- Create: `tests/test_analysis_backtest_layer2.py`

**Interfaces:**
- Consumes：Task 5–8 的所有介面；`analysis.data` loaders
- Produces（`analysis.backtest`）：
  - `SEEDS = 20`
  - `summarize(values) -> dict`：`mean`、`ci_low`、`ci_high`、`n`
  - `compare_methods(proj, weeks, tau2, data, seeds=SEEDS) -> dict`：key 為 `"g_vs_z"`、`"z_vs_g"`，各自再含 `summarize` 的結果加上 `blocked_per_team_week`
  - `choose_method(layer2: dict[int, dict]) -> str`：兩季 `g_vs_z` 平均 ≥ `z_vs_g` 平均時回傳 `"g"`
  - `render_report(...) -> str`（markdown）
  - `run_backtest(conn, report_dir: Path, params_path: Path, run_date: date, seeds=SEEDS, targets=BACKTEST_TARGETS) -> dict`：回傳寫入的 params dict
  - `params.json` 格式：

```json
{
  "generated": "YYYY-MM-DD",
  "projection": {"decay": 0.5, "shrink_target": "position", "minutes_basis": "season", "age_adjust": true, "games_k": 41.0},
  "report": "docs/backtests/YYYY-MM-DD-backtest.md",
  "valuation": {"method": "g"}
}
```

- [ ] **Step 1: 寫失敗的測試 `tests/test_analysis_backtest_layer2.py`**

```python
import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import backtest as bt
from analysis.simulate import season_data
from analysis.valuation import weekly_variance
from tests.analysis_support import frame, game


def test_summarize():
    s = bt.summarize([0.4, 0.6])
    assert s["mean"] == pytest.approx(0.5)
    assert s["n"] == 2
    assert s["ci_low"] < 0.5 < s["ci_high"]


def test_choose_method():
    layer2 = {2025: {"g_vs_z": {"mean": 0.6}, "z_vs_g": {"mean": 0.4}},
              2026: {"g_vs_z": {"mean": 0.5}, "z_vs_g": {"mean": 0.5}}}
    assert bt.choose_method(layer2) == "g"
    layer2[2025]["z_vs_g"]["mean"] = 0.9
    assert bt.choose_method(layer2) == "z"


def _synthetic(n=200, days=14):
    rng = np.random.default_rng(1)
    strength = {f"p{i:03d}": rng.uniform(0.5, 3) for i in range(n)}
    rows, weeks = [], []
    for d in range(days):
        day = date(2025, 10, 20) + timedelta(days=d)
        for pid, s in strength.items():
            rows.append(game(pid, day, 2026, position="GFC"[int(pid[1:]) % 3], week_num=d // 7 + 1,
                             pts=round(10 * s), reb=round(4 * s), ast=round(3 * s), stl=1, blk=1, tov=2,
                             tpm=1, tpa=3, fgm=round(4 * s), fga=9, ftm=2, fta=3, dd=int(s > 2.5)))
    games = frame(rows)
    proj = games.groupby("player_id").mean(numeric_only=True).reset_index()
    proj["position"] = ["GFC"[int(p[1:]) % 3] for p in proj["player_id"]]
    proj["games"] = 70.0
    proj["dd_rate"] = proj["dd"]
    pw = games.groupby(["season", "week_num", "player_id"]).sum(numeric_only=True).reset_index()
    pw["games_played"] = 7
    return games, proj, pw


def test_compare_methods_shape():
    games, proj, pw = _synthetic()
    tau2 = weekly_variance(pw, min_weeks=1)
    out = bt.compare_methods(proj, 2, tau2, season_data(games), seeds=2)
    assert set(out) == {"g_vs_z", "z_vs_g"}
    for v in out.values():
        assert v["n"] == 24
        assert 0 <= v["mean"] <= 1
        assert v["blocked_per_team_week"] >= 0


def test_render_report_contains_sections():
    grid = pd.DataFrame([{"decay": 0.5, "shrink_target": "position", "minutes_basis": "season", "age_adjust": True,
                          **{c: 0.5 for c in bt.CATEGORIES}, "score": 0.5}])
    games_results = pd.DataFrame([{"games_k": 41.0, "rmse": 12.0}])
    layer2 = {2025: {"g_vs_z": bt.summarize([0.55, 0.6]) | {"blocked_per_team_week": 0.1},
                     "z_vs_g": bt.summarize([0.45, 0.4]) | {"blocked_per_team_week": 0.2}}}
    text = bt.render_report(grid=grid, games_results=games_results, strengths={2025: {"r_pts": 100.0}},
                            layer2=layer2, params={"projection": {"decay": 0.5}, "valuation": {"method": "g"}},
                            coverage={"seasons": [2023, 2024, 2025, 2026], "seeds": 20})
    for heading in ("# 回測報告", "## 第 1 層", "## 第 2 層", "## 參數", "## 附錄"):
        assert heading in text
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_backtest_layer2.py -v`
Expected: FAIL，`AttributeError`（`summarize` 不存在）。

- [ ] **Step 3: 實作（加到 `analysis/backtest.py`）**

檔案最上方的 import 改為：

```python
import json
from dataclasses import asdict, replace
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.categories import CATEGORIES, PCT
from analysis.projection import (
    GAMES_KS, TRAIN_SEASONS, ProjectionParams, project, projection_grid, shrinkage_strengths,
    time_weights, training_window,
)
from analysis.simulate import TEAMS, eligible_slots, run_league, season_data
from analysis.valuation import value_players, weekly_variance
```

`EVAL_MINUTES` 下面加 `SEEDS = 20`，檔案最後加：

```python
def summarize(values) -> dict:
    arr = np.asarray(values, dtype=float)
    half = 1.96 * arr.std(ddof=1) / np.sqrt(len(arr)) if len(arr) > 1 else 0.0
    return {"mean": float(arr.mean()), "ci_low": float(arr.mean() - half), "ci_high": float(arr.mean() + half), "n": int(len(arr))}


def compare_methods(proj: pd.DataFrame, weeks: int, tau2: dict, data, seeds: int = SEEDS) -> dict:
    rankings = {m: value_players(proj, weeks, m, tau2 if m == "g" else None)["player_id"].tolist() for m in ("z", "g")}
    eligibility = {pid: eligible_slots(pos) for pid, pos in zip(proj["player_id"], proj["position"])}
    out = {}
    for tested, baseline in (("g", "z"), ("z", "g")):
        rates, blocked = [], []
        for seat in range(TEAMS):
            for seed in range(seeds):
                rate, b = run_league(rankings[tested], rankings[baseline], seat, seed, data, eligibility)
                rates.append(rate)
                blocked.append(b)
        out[f"{tested}_vs_{baseline}"] = summarize(rates) | {"blocked_per_team_week": float(np.mean(blocked))}
    return out


def choose_method(layer2: dict[int, dict]) -> str:
    g = np.mean([r["g_vs_z"]["mean"] for r in layer2.values()])
    z = np.mean([r["z_vs_g"]["mean"] for r in layer2.values()])
    return "g" if g >= z else "z"


def _table(df: pd.DataFrame, floatfmt: str = "{:.4f}") -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in df.itertuples(index=False):
        lines.append("| " + " | ".join(floatfmt.format(v) if isinstance(v, float) else str(v) for v in row) + " |")
    return "\n".join(lines)


def render_report(*, grid, games_results, strengths, layer2, params, coverage) -> str:
    param_cols = ["decay", "shrink_target", "minutes_basis", "age_adjust"]
    effects = []
    for col in param_cols:
        means = grid.groupby(col)["score"].mean()
        effects.append(f"- `{col}`：" + "、".join(f"{k} = {v:.4f}" for k, v in means.items()))
    l2_rows = []
    for season, res in sorted(layer2.items()):
        for key, s in res.items():
            l2_rows.append({"季": season, "比較": key, "平均勝率": s["mean"], "95% CI 下限": s["ci_low"],
                            "95% CI 上限": s["ci_high"], "樣本數": s["n"], "每隊每週因位置坐板凳": s["blocked_per_team_week"]})
    k_rows = [{"季": s, **{k: v for k, v in ks.items()}} for s, ks in sorted(strengths.items())]
    return "\n\n".join([
        "# 回測報告",
        "依 spec `docs/superpowers/specs/2026-10-03-preseason-valuation-design.md` §4.6、§5.5 產生。",
        "## 第 1 層：預測（標準化 RMSE，越低越好）",
        "### 前 20 名候選組合",
        _table(grid.head(20)),
        "### 單一參數的平均影響（其他參數取全部組合平均）",
        "\n".join(effects),
        "### 出賽場數收縮強度 `k_g`（RMSE，場）",
        _table(games_results),
        "### 各類收縮強度 `k_c`（勝出參數、訓練窗口）",
        _table(pd.DataFrame(k_rows), "{:.1f}"),
        "## 第 2 層：估價（模擬聯盟，受測隊整季勝率，12 隊平均 = 0.5）",
        _table(pd.DataFrame(l2_rows)),
        "## 參數（寫入 projections/params.json）",
        "```json\n" + json.dumps(params, indent=2, ensure_ascii=False, sort_keys=True) + "\n```",
        "## 附錄",
        f"- 資料季別：{coverage['seasons']}；回測目標季：{list(layer2) or list(BACKTEST_TARGETS)}",
        f"- 訓練窗口：目標季前 {TRAIN_SEASONS} 季，只用開幕日前的資料",
        f"- 模擬：每季 12 個順位 × {coverage['seeds']} 組配對種子（seed 0..{coverage['seeds'] - 1}）",
    ]) + "\n"


def run_backtest(conn, report_dir: Path, params_path: Path, run_date: date, seeds: int = SEEDS,
                 targets=BACKTEST_TARGETS) -> dict:
    games, bios = wh.load_games(conn), wh.load_bios(conn)
    openers, week_counts = wh.load_openers(conn), wh.load_week_counts(conn)
    player_weeks = wh.load_player_weeks(conn)
    grid, games_results, best = run_layer1(games, bios, openers, targets)
    layer2, strengths = {}, {}
    for t in targets:
        train = training_window(games, t, openers[t])
        strengths[t] = shrinkage_strengths(train, time_weights(train["game_date"], openers[t], best.decay))
        proj = project(games, bios, openers[t], t, best)
        window = player_weeks[(player_weeks["season"] >= t - TRAIN_SEASONS) & (player_weeks["season"] < t)]
        layer2[t] = compare_methods(proj, week_counts[t], weekly_variance(window), season_data(games[games["season"] == t]), seeds)
    report_path = report_dir / f"{run_date.isoformat()}-backtest.md"
    params = {
        "generated": run_date.isoformat(),
        "projection": asdict(best),
        "report": str(report_path.relative_to(params_path.parent.parent)),
        "valuation": {"method": choose_method(layer2)},
    }
    report_dir.mkdir(parents=True, exist_ok=True)
    coverage = {"seasons": sorted(games["season"].unique().tolist()), "seeds": seeds}
    report_path.write_text(render_report(grid=grid, games_results=games_results, strengths=strengths,
                                         layer2=layer2, params=params, coverage=coverage))
    params_path.parent.mkdir(parents=True, exist_ok=True)
    params_path.write_text(json.dumps(params, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    return params
```

- [ ] **Step 4: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_backtest_layer2.py tests/test_analysis_backtest_layer1.py -v`，然後跑 `venv/bin/pytest -q`
Expected: 全部通過。

- [ ] **Step 5: Commit**

```bash
git add analysis/backtest.py tests/test_analysis_backtest_layer2.py
git commit -m "feat: add layer-2 method comparison, backtest report and params.json

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: 調整檔、檢查清單、寫入 DB 與 `nba-analysis` CLI

**Files:**
- Create: `analysis/adjustments.py`, `analysis/review.py`, `analysis/store.py`, `analysis/cli.py`, `projections/adjustments.csv`, `tests/test_analysis_adjustments.py`, `tests/test_analysis_review.py`, `tests/test_analysis_store.py`, `tests/test_analysis_cli.py`
- Modify: `README.md`, `docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`

**Interfaces:**
- Produces:
  - `analysis.adjustments`：
    - `ADJUSTMENT_COLUMNS = ["season","player_id","minutes","games","reason","source","updated"]`
    - `class AdjustmentError(ValueError)`
    - `load_adjustments(path, known_players: set[str]) -> DataFrame[season, player_id, minutes, games]`：檔案不存在時回傳空表
  - `analysis.review`：
    - `REVIEW_MIN_GAMES = 20`
    - `review_list(games, players, season) -> DataFrame[player_id, display_name, reasons]`，`reasons` 為 `team_changed`、`rookie`、`low_games` 以 `", "` 連接
  - `analysis.store`：
    - `params_hash(*paths) -> str`（16 hex）
    - `write_projection(conn, season, proj, phash)`
    - `write_values(conn, season, values, phash)`
    - `read_projection(conn, season) -> DataFrame[PROJECTION_COLUMNS]`
  - `analysis.cli.app`：`backtest [--seeds N]`、`review-list --season N`、`project --season N`、`value --season N`
  - `analysis.cli.load_params(path) -> tuple[ProjectionParams, str]`：檔案不存在時 raise `FileNotFoundError("…請先執行 nba-analysis backtest")`

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_adjustments.py`：

```python
import pytest

from analysis.adjustments import AdjustmentError, load_adjustments

HEADER = "season,player_id,minutes,games,reason,source,updated\n"


def write(tmp_path, body):
    p = tmp_path / "adjustments.csv"
    p.write_text(HEADER + body)
    return p


def test_missing_file_is_empty(tmp_path):
    assert load_adjustments(tmp_path / "nope.csv", set()).empty


def test_valid_rows(tmp_path):
    p = write(tmp_path, "2027,1,28,70,traded to X,https://espn.com/a,2026-10-03\n2027,2,15,,rookie,https://espn.com/b,2026-10-03\n")
    df = load_adjustments(p, {"1", "2"})
    assert list(df.columns) == ["season", "player_id", "minutes", "games"]
    assert df["player_id"].tolist() == ["1", "2"]
    assert df["games"].isna().tolist() == [False, True]


def test_invalid_rows_are_all_reported(tmp_path):
    p = write(tmp_path, "2027,999,28,,r,s,2026-10-03\n2027,1,60,,r,s,2026-10-03\n2027,1,20,90,r,s,2026-10-03\n2027,1,20,,,s,2026-10-03\n")
    with pytest.raises(AdjustmentError) as err:
        load_adjustments(p, {"1"})
    msg = str(err.value)
    for expected in ("line 2: unknown player_id 999", "line 3: minutes", "line 4: games", "line 5: reason"):
        assert expected in msg
```

`tests/test_analysis_review.py`：

```python
from datetime import date

import pandas as pd

from analysis.review import review_list
from tests.analysis_support import frame, game


def test_review_reasons():
    games = frame(
        [game("moved", date(2026, 3, i), 2026, team_id="1") for i in range(1, 26)]
        + [game("stay", date(2026, 3, i), 2026, team_id="2") for i in range(1, 26)]
        + [game("hurt", date(2026, 3, i), 2026, team_id="3") for i in range(1, 6)]
    )
    players = pd.DataFrame({
        "player_id": ["moved", "stay", "hurt", "rookie", "gone"],
        "display_name": ["Moved", "Stay", "Hurt", "Rookie", "Gone"],
        "current_team_id": ["9", "2", "3", "4", None],
        "position": ["G", "F", "C", "G", None],
        "on_current_roster": [True, True, True, True, False],
    })
    out = review_list(games, players, 2027).set_index("player_id")["reasons"].to_dict()
    assert out == {"moved": "team_changed", "hurt": "low_games", "rookie": "rookie"}
```

`tests/test_analysis_store.py`：

```python
import numpy as np
import pandas as pd

from analysis.projection import PROJECTION_COLUMNS
from analysis.store import params_hash, read_projection, write_projection, write_values
from analysis.valuation import VALUE_COLUMNS
from tests.support import truncate_projection


def test_params_hash_changes_with_content(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("x")
    h1 = params_hash(a, b)
    b.write_text("y")
    assert len(h1) == 16 and params_hash(a, b) != h1


def test_write_and_read_projection_overwrites_season(conn):
    truncate_projection(conn)
    proj = pd.DataFrame([{c: 1.0 for c in PROJECTION_COLUMNS} | {"player_id": "1", "position": "G", "adjusted": False}])
    write_projection(conn, 2027, proj, "h1")
    write_projection(conn, 2027, proj.assign(minutes=2.0), "h2")
    back = read_projection(conn, 2027)
    assert list(back.columns) == PROJECTION_COLUMNS
    assert back["minutes"].tolist() == [2.0]
    assert conn.execute("SELECT params_hash FROM projection.player_projection").fetchall() == [("h2",)]


def test_write_values(conn):
    truncate_projection(conn)
    values = pd.DataFrame([{c: 0.5 for c in VALUE_COLUMNS} | {"player_id": "1", "rank": 1, "method": "g"}])
    write_values(conn, 2027, values, "h")
    write_values(conn, 2027, values, "h")
    assert conn.execute("SELECT count(*), max(rank) FROM projection.player_value").fetchone() == (1, 1)
```

`tests/test_analysis_cli.py`：

```python
import pytest
from typer.testing import CliRunner

import analysis.cli as cli

runner = CliRunner()


def test_project_without_params_fails_with_hint(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    result = runner.invoke(cli.app, ["project", "--season", "2027"])
    assert result.exit_code != 0
    assert "nba-analysis backtest" in result.output


def test_load_params_roundtrip(tmp_path):
    p = tmp_path / "params.json"
    p.write_text('{"projection": {"decay": 0.5, "shrink_target": "position", "minutes_basis": "season", '
                 '"age_adjust": true, "games_k": 41.0}, "valuation": {"method": "g"}}')
    params, method = cli.load_params(p)
    assert (params.decay, params.age_adjust, params.games_k, method) == (0.5, True, 41.0, "g")
```

- [ ] **Step 2: 執行測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_adjustments.py tests/test_analysis_review.py tests/test_analysis_store.py tests/test_analysis_cli.py -v`
Expected: FAIL，`ImportError`。

- [ ] **Step 3: 實作**

`projections/adjustments.csv`：

```csv
season,player_id,minutes,games,reason,source,updated
```

`analysis/adjustments.py`：

```python
"""人工上場時間調整檔（spec §4.3）。效率不可調整；每列都要有原因與來源。"""
from pathlib import Path

import pandas as pd

ADJUSTMENT_COLUMNS = ["season", "player_id", "minutes", "games", "reason", "source", "updated"]


class AdjustmentError(ValueError):
    pass


def load_adjustments(path: Path, known_players: set[str]) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["season", "player_id", "minutes", "games"])
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in ADJUSTMENT_COLUMNS if c not in df.columns]
    if missing:
        raise AdjustmentError(f"{path}: missing columns {missing}")
    problems = []
    for i, row in enumerate(df.itertuples(index=False), start=2):
        if row.player_id not in known_players:
            problems.append(f"line {i}: unknown player_id {row.player_id}")
        try:
            if not 0 <= float(row.minutes) <= 48:
                problems.append(f"line {i}: minutes must be within 0-48, got {row.minutes}")
        except ValueError:
            problems.append(f"line {i}: minutes is not a number: {row.minutes!r}")
        if row.games != "":
            try:
                if not 0 <= float(row.games) <= 82:
                    problems.append(f"line {i}: games must be within 0-82, got {row.games}")
            except ValueError:
                problems.append(f"line {i}: games is not a number: {row.games!r}")
        if not row.reason.strip():
            problems.append(f"line {i}: reason is required")
        if not row.source.strip():
            problems.append(f"line {i}: source is required")
    if problems:
        raise AdjustmentError("\n".join(problems))
    return pd.DataFrame({
        "season": df["season"].astype(int),
        "player_id": df["player_id"],
        "minutes": df["minutes"].astype(float),
        "games": pd.to_numeric(df["games"].where(df["games"] != ""), errors="coerce"),
    })
```

`analysis/review.py`：

```python
"""需要人工檢查上場時間的球員（spec §4.3）。"""
import pandas as pd

REVIEW_MIN_GAMES = 20


def review_list(games: pd.DataFrame, players: pd.DataFrame, season: int) -> pd.DataFrame:
    last = games[games["season"] == season - 1]
    last_team = last.sort_values(["game_date", "event_id"]).groupby("player_id")["team_id"].last()
    gp = last.groupby("player_id").size()
    seen = set(games["player_id"])
    rows = []
    for p in players[players["on_current_roster"]].itertuples(index=False):
        reasons = []
        if p.player_id not in seen:
            reasons.append("rookie")
        else:
            if p.player_id in last_team.index and last_team[p.player_id] != p.current_team_id:
                reasons.append("team_changed")
            if gp.get(p.player_id, 0) < REVIEW_MIN_GAMES:
                reasons.append("low_games")
        if reasons:
            rows.append({"player_id": p.player_id, "display_name": p.display_name, "reasons": ", ".join(reasons)})
    return pd.DataFrame(rows, columns=["player_id", "display_name", "reasons"])
```

`analysis/store.py`：

```python
"""寫入／讀取 projection schema。每次執行覆寫該季（與方法）的結果，params_hash 記錄產出依據。"""
import hashlib
from pathlib import Path

import pandas as pd

from analysis.categories import CATEGORIES
from analysis.projection import PROJECTION_COLUMNS


def params_hash(*paths: Path) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.read_bytes() if path.exists() else b"")
    return digest.hexdigest()[:16]


def write_projection(conn, season: int, proj: pd.DataFrame, phash: str) -> None:
    cols = PROJECTION_COLUMNS
    with conn.transaction():
        conn.execute("DELETE FROM projection.player_projection WHERE season = %s", (season,))
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO projection.player_projection (season, {', '.join(cols)}, params_hash) "
                f"VALUES (%s, {', '.join(['%s'] * len(cols))}, %s)",
                [(season, *row, phash) for row in proj[cols].itertuples(index=False)],
            )


def write_values(conn, season: int, values: pd.DataFrame, phash: str) -> None:
    cols = ["player_id", *CATEGORIES, "total", "rank", "dollars"]
    method = values["method"].iloc[0]
    with conn.transaction():
        conn.execute("DELETE FROM projection.player_value WHERE season = %s AND method = %s", (season, method))
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO projection.player_value (season, method, {', '.join(cols)}, params_hash) "
                f"VALUES (%s, %s, {', '.join(['%s'] * len(cols))}, %s)",
                [(season, method, *row, phash) for row in values[cols].itertuples(index=False)],
            )


def read_projection(conn, season: int) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(PROJECTION_COLUMNS)} FROM projection.player_projection WHERE season = %s ORDER BY player_id", (season,))
        return pd.DataFrame(cur.fetchall(), columns=PROJECTION_COLUMNS)
```

`itertuples` 會產生 numpy 純量。如果 psycopg 無法 adapt `numpy.float64` 或 `numpy.bool_`，就在 `*row` 外面用 `tuple(x.item() if hasattr(x, "item") else x for x in row)` 轉成 Python 型別。這是已知的可能狀況，可以直接這樣處理。

`analysis/cli.py`：

```python
import json
from datetime import date
from pathlib import Path

import typer

from analysis import data as wh
from analysis.adjustments import load_adjustments
from analysis.backtest import SEEDS, run_backtest
from analysis.db import connect
from analysis.projection import TRAIN_SEASONS, ProjectionParams, project
from analysis.review import review_list
from analysis.store import params_hash, read_projection, write_projection, write_values
from analysis.valuation import check_dollars, value_players, weekly_variance

ROOT = Path(__file__).resolve().parent.parent
PARAMS_PATH = ROOT / "projections" / "params.json"
ADJUSTMENTS_PATH = ROOT / "projections" / "adjustments.csv"
BACKTEST_DIR = ROOT / "docs" / "backtests"
REPORTS_DIR = ROOT / "reports"

app = typer.Typer(no_args_is_help=True, help="NBA fantasy 分析引擎：季前初始分數")


def load_params(path: Path) -> tuple[ProjectionParams, str]:
    if not path.exists():
        raise FileNotFoundError(f"{path} 不存在，請先執行 nba-analysis backtest")
    raw = json.loads(path.read_text())
    return ProjectionParams(**raw["projection"]), raw["valuation"]["method"]


def _fail(message: str) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(1)


@app.command()
def backtest(seeds: int = typer.Option(SEEDS, help="每個順位的配對種子數")) -> None:
    """跑兩層回測，寫 docs/backtests/ 報告與 projections/params.json。"""
    with connect() as conn:
        params = run_backtest(conn, BACKTEST_DIR, PARAMS_PATH, date.today(), seeds)
    typer.echo(json.dumps(params, indent=2, ensure_ascii=False))


@app.command("review-list")
def review_list_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """列出需要人工檢查上場時間的球員。"""
    with connect() as conn:
        out = review_list(wh.load_games(conn), wh.load_players(conn), season)
    typer.echo(out.to_string(index=False) if len(out) else "（沒有需要檢查的球員）")


@app.command("project")
def project_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """用 params.json ＋ adjustments.csv 算預測，寫入 projection.player_projection。"""
    try:
        params, _ = load_params(PARAMS_PATH)
    except FileNotFoundError as exc:
        _fail(str(exc))
    with connect() as conn:
        games, players = wh.load_games(conn), wh.load_players(conn)
        adjustments = load_adjustments(ADJUSTMENTS_PATH, set(players["player_id"]))
        proj = project(games, wh.load_bios(conn), wh.load_openers(conn)[season], season, params, adjustments)
        write_projection(conn, season, proj, params_hash(PARAMS_PATH, ADJUSTMENTS_PATH))
    typer.echo(f"projected {len(proj)} players for season {season} ({int(proj['adjusted'].sum())} adjusted)")


@app.command()
def value(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """算分數、排名、拍賣金額，寫入 projection.player_value 並輸出 reports/values_{season}.md。"""
    try:
        _, method = load_params(PARAMS_PATH)
    except FileNotFoundError as exc:
        _fail(str(exc))
    with connect() as conn:
        proj = read_projection(conn, season)
        if proj.empty:
            _fail(f"season {season} 沒有預測，請先執行 nba-analysis project --season {season}")
        weeks = wh.load_player_weeks(conn)
        window = weeks[(weeks["season"] >= season - TRAIN_SEASONS) & (weeks["season"] < season)]
        tau2 = weekly_variance(window) if method == "g" else None
        values = value_players(proj, wh.load_week_counts(conn)[season], method, tau2)
        check_dollars(values)
        write_values(conn, season, values, params_hash(PARAMS_PATH, ADJUSTMENTS_PATH))
        names = wh.load_players(conn).set_index("player_id")["display_name"]
    REPORTS_DIR.mkdir(exist_ok=True)
    table = values.assign(name=values["player_id"].map(names), dollars=values["dollars"].round().astype(int))
    cols = ["rank", "name", "player_id", "dollars", "total", "fg_pct", "ft_pct", "tpm", "tp_pct", "pts", "reb", "ast", "stl", "blk", "tov", "dd"]
    lines = [f"# {season} 季價值（method = {method}）", "", "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in table[cols].itertuples(index=False):
        lines.append("| " + " | ".join(f"{v:.2f}" if isinstance(v, float) else str(v) for v in row) + " |")
    out = REPORTS_DIR / f"values_{season}.md"
    out.write_text("\n".join(lines) + "\n")
    typer.echo(f"valued {len(values)} players ({int((values['dollars'] >= 1).sum())} at >= $1) → {out}")
```

- [ ] **Step 4: 執行測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_adjustments.py tests/test_analysis_review.py tests/test_analysis_store.py tests/test_analysis_cli.py -v`，然後跑 `venv/bin/pytest -q`
Expected: 全部通過。

- [ ] **Step 5: 文件同步**

`README.md`：在 `## 交叉驗證` 前加入：

````markdown
## 分析引擎：季前初始分數

設計文件：`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`

| 指令 | 作用 |
|---|---|
| `venv/bin/nba-analysis backtest` | 跑兩層回測，寫 `docs/backtests/` 報告與 `projections/params.json`（兩者都 commit） |
| `venv/bin/nba-analysis review-list --season 2027` | 列出需要人工檢查上場時間的球員（換隊、新秀、出賽過少） |
| `venv/bin/nba-analysis project --season 2027` | 用 `params.json` ＋ `projections/adjustments.csv` 算預測 |
| `venv/bin/nba-analysis value --season 2027` | 算分數、排名、拍賣金額，排名表輸出到 `reports/values_2027.md` |

人工調整只能改上場時間與出賽場數，寫在 `projections/adjustments.csv`。每一列都要填 `reason` 與 `source`。
````

spec §6.2 的最後一句改為：

> 每次執行覆寫該季（`player_value` 另依方法）的結果；`params_hash` 為 `params.json` 與 `adjustments.csv` 內容的雜湊，記錄產出依據。

- [ ] **Step 6: Commit**

```bash
git add analysis projections/adjustments.csv tests/test_analysis_adjustments.py tests/test_analysis_review.py tests/test_analysis_store.py tests/test_analysis_cli.py README.md docs/superpowers/specs/2026-10-03-preseason-valuation-design.md
git commit -m "feat: add adjustments, review list, projection store and nba-analysis CLI

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: 實際回測與 2026-27 季估價（驗收）

**Files:**
- Create（由指令產生）：`docs/backtests/YYYY-MM-DD-backtest.md`、`projections/params.json`

- [ ] **Step 1: migration**

Run: `venv/bin/nba db up`
Expected: 升級到 0003。

- [ ] **Step 2: 跑回測**

可能需要數十分鐘，要在背景執行並寫 log：

```bash
venv/bin/nba-analysis backtest
```

Expected：
- 印出 params。
- 產生 `docs/backtests/<今天>-backtest.md` 與 `projections/params.json`。

- [ ] **Step 3: 檢查報告合理性**

逐項確認，任何一項不成立都要**停下來回報**，附上數據，不要調參數去湊結果：

- 第 1 層前 20 名的 `score` 都 < 1。如果 ≥ 1，代表預測比「直接猜平均」還差。
- G vs Z 兩個方向的 95% CI 都有列出。
- 「每隊每週因位置坐板凳」的數值有列出。這是檢驗「不做位置調整」是否可行的證據；如果平均 > 1，要回報。

- [ ] **Step 4: 2026-27 季**

```bash
venv/bin/nba-analysis review-list --season 2027
venv/bin/nba-analysis project --season 2027
venv/bin/nba-analysis value --season 2027
```

Expected：
- `value` 印出 `valued N players (156 at >= $1)`。
- 產生 `reports/values_2027.md`。

- [ ] **Step 5: 完整性查詢**

```bash
docker compose exec -T db psql -U nba -d nba -c "
SELECT method, count(*), round(sum(dollars)::numeric, 4) AS total_dollars,
       count(*) FILTER (WHERE dollars >= 1) AS paid, max(dollars) AS top
FROM projection.player_value WHERE season = 2027 GROUP BY method;"
```

Expected：`total_dollars = 2400.0000`、`paid = 156`。

- [ ] **Step 6: Commit 回測結論**

```bash
git add docs/backtests projections/params.json
git commit -m "docs: add backtest report and chosen projection/valuation params

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

- [ ] **Step 7: 回報**

報告裡要寫進以下內容：
- 回測勝出的參數
- G vs Z 的勝率與 CI
- 前 20 名球員與金額（從 `reports/values_2027.md` 取）
- review-list 的人數與原因分佈
- 任何異常
