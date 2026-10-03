# 隊伍視角、名單入庫與每場價值（teams spec §3，analysis 端）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每次 `moves.run` 把 `league/rosters.csv` 現況整表覆寫到 `league.roster`、對 12 隊各算一次 waiver／交易建議並各存一組 `projection.moves_*`（`team` 為視角隊伍）；A 的 `value` 與 B 的季中快照另存每場價值 `per_game_total`／`per_game_rank`。

**Architecture:** migration `0006` 建 `league.roster`、替 `projection.moves_run` 加 `team`（以 `my_team` 回填）、替 `player_value`／`inseason_value` 加兩個可 NULL 的每場價值欄位。`valuation.add_per_game` 把每位球員 `games` 設為估值週數再跑一次 `value_players`。`moves.run` 只建一次 `LeagueState`（球員週量 x、自由球員、τ² 對 12 隊相同），以 `dataclasses.replace(state, me=team)` 換視角呼叫 `compute`；`compute` 的交易搜尋從每隊兩次減為一次（主表與接近等值表由同一份搜尋結果切出）。名單與 12 組結果在同一個 transaction 寫入，`run_at`／`updated_at` 都是 `DEFAULT now()`，因此相同。

**Tech Stack:** Python 3.12、pandas、numpy、psycopg 3、Alembic、Typer、pytest（PostgreSQL `nba_test`）。

**Spec:** `/Users/admin/Desktop/workRepo2/nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md`（本計畫只實作 §3 與 §6 的「分析端」列）。相關：本 repo 的 `docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（C）、`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`（A）、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`（B）、`nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md`（`moves_*` 原設計）。

## Global Constraints

- 在本 repo 開 branch `feat/teams-perspective` 實作（teams spec §6：三個 repo 各開 branch，依序 analysis → API → web）。
- 一律用 `venv/bin/pytest`、`venv/bin/python`；不新增任何依賴套件（`pyproject.toml` 不動）。
- 測試共用 `nba_test` 資料庫：**同一時間只能有一個 pytest 在跑**。
- 不讀取、不印出 `.env` 的內容。
- 不執行 `nba`／`nba-analysis` 指令、不碰開發用資料庫；dev DB 的 `venv/bin/nba db up`（套用 0006）由使用者在 merge 後自行執行。
- `analysis` 不 import `ingest`；`ingest` 可以 import `analysis`。
- 資料表與欄位（teams spec §3.1，最終定案）：
  - `league.roster`：`team` text NOT NULL、`player_id` text PRIMARY KEY、`name` text NOT NULL、`yahoo_positions` text NOT NULL、`slot` text NOT NULL（CHECK 為 `PG`、`SG`、`G`、`SF`、`PF`、`F`、`C`、`Util`、`BN`、`IL` 之一）、`is_mine` boolean NOT NULL、`roster_order` int NOT NULL（名單檔的列序，從 1 起；每次整表覆寫重新編號；API 依它排序）、`updated_at` timestamptz NOT NULL DEFAULT now()。
  - `projection.moves_run.team` text NOT NULL：這組建議的視角隊伍；既有資料以 `my_team` 回填；`my_team` 維持原意（使用者的隊伍）。
  - `projection.player_value`、`projection.inseason_value` 加 `per_game_total` double precision、`per_game_rank` int，可為 NULL（舊資料）；`value` 與季中快照寫入時一律填值。
- 每次 `moves.run`：`league.roster` 以 `DELETE` 整表刪除後重寫；12 組 `moves_run`（含子表）與名單在**同一個 transaction**，共用相同 `run_at`。自由球員、k、資料來源、`rosters_dirty`、找不到預測的球員對 12 隊相同，每組照存。
- 每場價值：同一份預測、每位球員 `games` ＝ 該次估值使用的週數（每週 1 場），同方法、同 τ² 再跑一次 `value_players`，取 `total`、`rank`；不算金額。
- `nba-analysis moves` 的 markdown 報告只寫使用者的隊伍；`RunResult.moves` 仍是使用者隊伍的 `Moves`。
- `RunResult.message` 格式：`wrote moves for 12 teams for season <季> from <資料來源>: <我隊> E = <x.xx>`；`nba update` 成功寫入時 `counts.moves_run` ＝ 12（取自 `RunResult.runs`）。
- 既有 API 契約不變：`moves_*` 既有欄位意義不變、`my_team` 不變，報告格式不變。
- 效能：真實資料（12 隊 × 約 13 人、數百名自由球員）12 隊合計計算 ≤ 約 30 秒。做法：`LeagueState` 只建一次（x、自由球員、τ²、dollars 共用）；每隊交易搜尋只跑一次（原本主表與接近等值表各跑一次）。對手陣容週量（`_opponents`）每次只是 11 次 `reindex` 加總、合成資料量測 < 5 ms，不另外快取。
- 不留死碼：被取代的函式整段刪除，不留註解掉的 code；沒有用到的 import 一併移除。
- docstring／註解用繁體中文，與既有檔案風格一致。
- 改 code 的同一個 commit 同步更新會因此失真的文件（README、C spec、A spec、B spec）。
- 每個 commit 結尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；若實作者所在環境指定了不同的 Co-Authored-By 行，改用環境指定的那一行。

## Review Focus

1. 名單有球員被移除、換隊或換 slot 後重跑：`league.roster` 不得殘留舊列，`is_mine`、`roster_order` 依新檔（Task 4 `test_write_roster_replaces_whole_table`、Task 5 `test_run_rewrites_league_roster`）。
2. 寫到第 k 隊時失敗：`league.roster` 與任何一組 `moves_run` 都不得部分寫入，舊名單與舊結果保留（Task 5 `test_failed_run_keeps_previous_roster_and_runs`）。
3. 某隊非 IL 球員為 0（全在 IL）：仍要有該隊的一組建議（共 12 組），不得 `KeyError` 或少一組（Task 4 `test_active_keeps_team_with_only_il_players`、Task 5 `test_run_covers_team_with_only_il_players`）。
4. migration 前的舊估值列 `per_game_*` 為 NULL：`read_values`／`read_latest_snapshot` 照常可讀，moves 取金額不受影響（Task 2 `test_read_values_accepts_rows_without_per_game`）。
5. 剩餘場數為 0 的球星（本季報銷或傷癒日在季後）：整季排名墊底、$0，但每場排名仍依場均數據（Task 2 `test_zero_games_star_keeps_per_game_rank`）。

---

### Task 1: migration 0006 與 `write_moves` 記錄視角隊伍

**Files:**
- Create: `migrations/versions/0006_teams_perspective.py`
- Modify: `analysis/moves.py:244-273`（`write_moves`）、`analysis/moves.py:355`（`run` 呼叫處）
- Modify: `tests/support.py:97-102`（`truncate_projection`）
- Modify: `tests/test_migrations.py`
- Modify: `tests/test_analysis_moves_store.py`
- Modify: `docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`（§6.2 表）、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`（§7 表）

**Interfaces:**
- Consumes: 既有 `analysis.moves.Moves`、`LeagueState`（`me` 為視角隊伍）。
- Produces:
  - `write_moves(conn, season: int, m: Moves, my_team: str) -> int`：`moves_run.team` ＝ `m.state.me`，`moves_run.my_team` ＝ `my_team`；回傳新 `moves_run.id`。
  - `tests.support.truncate_projection(conn)` 一併清空 `league.roster`。
  - 上方 Global Constraints 所列的 schema。

- [ ] **Step 1: 開 branch**

```bash
git checkout main
git checkout -b feat/teams-perspective
```

- [ ] **Step 2: 寫失敗的測試**

`tests/support.py` 的 `truncate_projection` 改為：

```python
def truncate_projection(conn) -> None:
    conn.execute(
        "TRUNCATE projection.player_projection, projection.player_value, projection.player_prior, "
        "projection.inseason_projection, projection.inseason_value, "
        "projection.moves_run, projection.moves_waiver, projection.moves_trade, projection.moves_missing, "
        "league.roster"
    )
```

`tests/test_migrations.py` 整檔改為：

```python
import psycopg
import pytest
from alembic import command
from alembic.config import Config

from ingest.cli import ALEMBIC_INI
from tests.support import RAW_TABLES, truncate_projection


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
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO raw.ingest_run (command, status) VALUES ('update', 'weird')")


def test_league_roster_and_teams_perspective_columns(conn):
    roster = conn.execute(
        "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'league' AND table_name = 'roster' ORDER BY ordinal_position"
    ).fetchall()
    assert roster == [("team", "text", "NO"), ("player_id", "text", "NO"), ("name", "text", "NO"),
                      ("yahoo_positions", "text", "NO"), ("slot", "text", "NO"), ("is_mine", "boolean", "NO"),
                      ("roster_order", "integer", "NO"), ("updated_at", "timestamp with time zone", "NO")]
    added = conn.execute(
        "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'projection' AND table_name IN ('moves_run', 'player_value', 'inseason_value') "
        "AND column_name IN ('team', 'per_game_total', 'per_game_rank') ORDER BY table_name, column_name"
    ).fetchall()
    assert added == [("inseason_value", "per_game_rank", "integer", "YES"),
                     ("inseason_value", "per_game_total", "double precision", "YES"),
                     ("moves_run", "team", "text", "NO"),
                     ("player_value", "per_game_rank", "integer", "YES"),
                     ("player_value", "per_game_total", "double precision", "YES")]


def test_league_roster_rejects_unknown_slot(conn):
    truncate_projection(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO league.roster (team, player_id, name, yahoo_positions, slot, is_mine, roster_order) "
                     "VALUES ('A', '1', 'x', 'PG', 'Bench', false, 1)")


def test_0006_backfills_moves_team_and_downgrades(conn, settings, test_db):
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(test_db))
    truncate_projection(conn)
    command.downgrade(cfg, "0005")
    try:
        assert conn.execute("SELECT to_regclass('league.roster')").fetchone() == (None,)
        conn.execute("INSERT INTO projection.moves_run (season, source, my_team, variance_scale, expected_wins, "
                     "category_rates, rosters_dirty) VALUES (2027, 's', 'IU 信徒', 2.0, 6.0, '{}', false)")
    finally:
        command.upgrade(cfg, "head")
    assert conn.execute("SELECT team, my_team FROM projection.moves_run").fetchall() == [("IU 信徒", "IU 信徒")]
```

`tests/test_analysis_moves_store.py`：最上方 import 加 `from dataclasses import replace`；所有 `moves.write_moves(conn, 2027, X)` 改為 `moves.write_moves(conn, 2027, X, "A")`（`test_write_moves_inserts_one_set`、`test_runs_coexist`、`test_failed_write_leaves_nothing`、`test_empty_results_still_record_run`、`test_trade_kind_is_checked_and_children_cascade` 共 6 處）。`test_write_moves_inserts_one_set` 的前四行改為：

```python
def test_write_moves_inserts_one_set(conn):
    truncate_projection(conn)
    run_id = moves.write_moves(conn, 2027, sample(), "A")
    row = conn.execute("SELECT season, source, as_of, team, my_team, variance_scale, expected_wins, category_rates, "
                       "rosters_dirty, run_at FROM projection.moves_run WHERE id = %s", (run_id,)).fetchone()
    assert row[:7] == (2027, "B 季中快照 2026-11-03", date(2026, 11, 3), "A", "A", 2.5, 5.5)
    assert row[7] == dict.fromkeys(CATEGORIES, 0.5) and row[8] is True and row[9] is not None
```

（其後檢查 `moves_waiver`、`moves_trade`、`moves_missing` 的斷言不變。）檔尾新增：

```python
def test_write_moves_records_perspective_team(conn):
    truncate_projection(conn)
    m = sample()
    run_id = moves.write_moves(conn, 2027, replace(m, state=replace(m.state, me="B")), "A")
    assert conn.execute("SELECT team, my_team FROM projection.moves_run WHERE id = %s", (run_id,)).fetchone() == ("B", "A")
```

- [ ] **Step 3: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_migrations.py tests/test_analysis_moves_store.py -q`
Expected: FAIL——`league.roster` 不存在（`UndefinedTable`）、`write_moves() takes 3 positional arguments but 4 were given`。

- [ ] **Step 4: 寫 migration**

`migrations/versions/0006_teams_perspective.py`：

```python
"""teams perspective: league roster, moves team, per-game value

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-03
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

VALUE_TABLES = ("projection.player_value", "projection.inseason_value")


def upgrade() -> None:
    op.execute("CREATE SCHEMA league")
    op.execute(
        """
        CREATE TABLE league.roster (
            team text NOT NULL,
            player_id text PRIMARY KEY,
            name text NOT NULL,
            yahoo_positions text NOT NULL,
            slot text NOT NULL CHECK (slot IN ('PG', 'SG', 'G', 'SF', 'PF', 'F', 'C', 'Util', 'BN', 'IL')),
            is_mine boolean NOT NULL,
            roster_order int NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("ALTER TABLE projection.moves_run ADD COLUMN team text")
    op.execute("UPDATE projection.moves_run SET team = my_team")
    op.execute("ALTER TABLE projection.moves_run ALTER COLUMN team SET NOT NULL")
    for table in VALUE_TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN per_game_total double precision, ADD COLUMN per_game_rank int")


def downgrade() -> None:
    for table in VALUE_TABLES:
        op.execute(f"ALTER TABLE {table} DROP COLUMN per_game_rank, DROP COLUMN per_game_total")
    op.execute("ALTER TABLE projection.moves_run DROP COLUMN team")
    op.execute("DROP SCHEMA league CASCADE")
```

- [ ] **Step 5: `write_moves` 寫入 `team`**

`analysis/moves.py` 的 `write_moves` 整段換成：

```python
def write_moves(conn, season: int, m: Moves, my_team: str) -> int:
    """新增一組 moves_* 紀錄（web spec §3.1）：單一 transaction、不刪舊資料；「—」存為 NULL。
    team 為這組建議的視角隊伍（m.state.me），my_team 為使用者的隊伍（teams spec §3.1）。回傳 run_id。"""
    s = m.state
    with conn.transaction():
        run_id = conn.execute(
            "INSERT INTO projection.moves_run (season, source, as_of, team, my_team, variance_scale, expected_wins, "
            "category_rates, rosters_dirty) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (season, s.source, s.as_of, s.me, my_team, float(s.variance_scale), float(m.expected_wins),
             Jsonb({c: float(v) for c, v in m.category_rates.items()}), m.rosters_dirty),
        ).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO projection.moves_waiver (run_id, rank, add_id, drop_id, delta, gain_cat, loss_cat) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [(run_id, i, r.add, r.drop, float(r.delta), _category(r.gain_cat), _category(r.loss_cat))
                 for i, r in enumerate(m.waiver.itertuples(index=False), start=1)],
            )
            cur.executemany(
                "INSERT INTO projection.moves_trade (run_id, kind, rank, team, give_ids, get_ids, fill_id, drop_id, "
                "delta, gain_cat, loss_cat, dollar_diff) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [(run_id, kind, i, r.team, list(r.give), list(r.get), r.fill, r.drop, float(r.delta),
                  _category(r.gain_cat), _category(r.loss_cat), float(r.dollar_diff))
                 for kind, df in (("main", m.trades), ("near_even", m.near_even))
                 for i, r in enumerate(df.itertuples(index=False), start=1)],
            )
            cur.executemany(
                "INSERT INTO projection.moves_missing (run_id, player_id, team) VALUES (%s, %s, %s)",
                [(run_id, p, team) for p, team in s.missing],
            )
    return run_id
```

`run` 內的 `run_id = write_moves(conn, season, m)` 改為 `run_id = write_moves(conn, season, m, league.my_team)`（其餘不動；Task 5 才改成 12 隊）。

- [ ] **Step 6: 文件（schema）**

`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md` §6.2 表的 `player_value` 列改為：

```
| `projection.player_value` | 季 × 方法 × 球員 | `season`、`method`（`z`／`g`）、`player_id`、11 類分數、`total`、`rank`、`dollars`、`per_game_total`、`per_game_rank`（每場價值；migration `0006` 加入，可為 NULL）、`params_hash`、`created_at` |
```

`docs/superpowers/specs/2026-10-03-inseason-update-design.md` §7 表的 `inseason_value` 列改為：

```
| `projection.inseason_value` | `(season, as_of, method, player_id)` | `player_value` 的欄位（含 migration `0006` 加入的 `per_game_total`、`per_game_rank`） |
```

- [ ] **Step 7: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_migrations.py tests/test_analysis_moves_store.py tests/test_analysis_moves_run.py -q`
Expected: PASS（`conftest.py` 的 `test_db` 會自動 `upgrade head` 套用 0006；`test_analysis_moves_run.py` 驗證 `run` 仍可寫入）。

再跑全套：`venv/bin/pytest -q`，Expected: 全數 PASS。

- [ ] **Step 8: Commit**

```bash
git add migrations/versions/0006_teams_perspective.py analysis/moves.py tests/support.py tests/test_migrations.py \
  tests/test_analysis_moves_store.py docs/superpowers/specs/2026-10-03-preseason-valuation-design.md \
  docs/superpowers/specs/2026-10-03-inseason-update-design.md
git commit -m "feat(db): add league.roster, moves_run.team and per-game value columns

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: 每場價值（A 的 `value` 與 B 的季中快照）

**Files:**
- Modify: `analysis/valuation.py`（新增 `add_per_game`）
- Modify: `analysis/store.py:12`（`VALUE_FIELDS`）
- Modify: `analysis/cli.py:19`、`analysis/cli.py:133-164`（`value`）
- Modify: `analysis/inseason.py:17`、`analysis/inseason.py:204-210`（`run`）
- Modify: `tests/test_analysis_valuation.py`、`tests/test_analysis_store.py`、`tests/test_analysis_cli.py`、`tests/test_analysis_inseason_run.py`、`tests/test_analysis_moves_run.py`、`tests/test_analysis_moves_state.py`
- Modify: `README.md`、`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`（§6.2、§6.3）、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`（§4.4）

**Interfaces:**
- Consumes: `value_players(proj, weeks, method, tau2=None, ...) -> DataFrame[VALUE_COLUMNS]`（既有）；Task 1 的 `per_game_total`／`per_game_rank` 欄位。
- Produces:
  - `analysis.valuation.add_per_game(values: pd.DataFrame, proj: pd.DataFrame, weeks: int, method: str, tau2: dict[str, float] | None = None) -> pd.DataFrame`：回傳 `values` 加上 `per_game_total`（float）、`per_game_rank`（int）兩欄，列順序不變。
  - `analysis.store.VALUE_FIELDS = ["player_id", *CATEGORIES, "total", "rank", "dollars", "per_game_total", "per_game_rank"]`：`write_values`／`write_snapshot` 要求 `values` 有這兩欄；`read_values`／`read_latest_snapshot` 也回傳這兩欄（舊資料為 `None`）。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_valuation.py` 檔尾新增：

```python
def test_per_game_value_ignores_games():
    p = proj(200)
    p.loc[1, list(STATS)] = p.loc[0, list(STATS)].to_numpy()
    p.loc[1, "games"] = 35.0
    values = va.add_per_game(va.value_players(p, 25, "z"), p, 25, "z").set_index("player_id")
    assert values.loc["p000", "per_game_total"] == values.loc["p001", "per_game_total"]
    assert values.loc["p001", "per_game_rank"] == values.loc["p000", "per_game_rank"] + 1
    assert values.loc["p000", "rank"] != values.loc["p001", "rank"]


def test_per_game_value_is_one_game_per_week():
    p = proj(200)
    p["games"] = np.linspace(0, 82, 200)
    values = va.add_per_game(va.value_players(p, 25, "z"), p, 25, "z")
    assert list(values.columns) == [*va.VALUE_COLUMNS, "per_game_total", "per_game_rank"]
    one = va.value_players(p.assign(games=1.0), 1, "z").set_index("player_id")
    by_id = values.set_index("player_id")
    pd.testing.assert_series_equal(by_id["per_game_total"], one["total"].reindex(by_id.index), check_names=False)
    assert sorted(values["per_game_rank"]) == list(range(1, 201))


def test_zero_games_star_keeps_per_game_rank():
    p = proj(200)
    p.loc[0, ["pts", "reb", "ast", "stl", "blk"]] = 30.0
    p.loc[0, "games"] = 0.0
    tau2 = dict.fromkeys(CATEGORIES, 1.0)
    values = va.add_per_game(va.value_players(p, 25, "g", tau2), p, 25, "g", tau2).set_index("player_id")
    assert values.loc["p000", "rank"] > 156 and values.loc["p000", "dollars"] == 0
    assert values.loc["p000", "per_game_rank"] == 1
```

`tests/test_analysis_store.py`：import 改為

```python
from analysis.categories import CATEGORIES
from analysis.projection import PRIOR_COLUMNS, PROJECTION_COLUMNS
from analysis.store import (
    INSEASON_COLUMNS, params_hash, read_prior, read_projection, read_values, write_prior, write_projection,
    write_snapshot, write_values,
)
```

`test_write_values` 改為：

```python
def test_write_values(conn):
    truncate_projection(conn)
    values = pd.DataFrame([{c: 0.5 for c in VALUE_COLUMNS} | {"player_id": "1", "rank": 1, "method": "g",
                                                              "per_game_total": 0.25, "per_game_rank": 3}])
    write_values(conn, 2027, values, "h")
    write_values(conn, 2027, values, "h")
    assert conn.execute("SELECT count(*), max(rank) FROM projection.player_value").fetchone() == (1, 1)
    back = read_values(conn, 2027, "g")
    assert back[["per_game_total", "per_game_rank"]].values.tolist() == [[0.25, 3]]


def test_read_values_accepts_rows_without_per_game(conn):
    truncate_projection(conn)
    zeros = ", ".join(["0"] * len(CATEGORIES))
    conn.execute(f"INSERT INTO projection.player_value (season, method, player_id, {', '.join(CATEGORIES)}, total, rank, "
                 f"dollars, params_hash) VALUES (2027, 'g', '1', {zeros}, 0.5, 1, 30, 'h')")
    back = read_values(conn, 2027, "g")
    assert back["dollars"].tolist() == [30.0] and back["per_game_rank"].isna().all()
```

`_snapshot_rows` 的 `values` 改為：

```python
    values = pd.DataFrame([{c: 0.5 for c in VALUE_COLUMNS} | {"player_id": "1", "rank": 1, "method": "g",
                                                              "per_game_total": 0.5, "per_game_rank": 1}])
```

`test_snapshot_same_day_overwrites_other_days_kept` 最後一行改為：

```python
    assert conn.execute("SELECT count(*), count(per_game_rank) FROM projection.inseason_value").fetchone() == (2, 2)
```

`tests/test_analysis_cli.py`：import 加 `import numpy as np`；在 `test_value_writes_nothing_when_dollar_check_fails` 之後新增：

```python
def test_value_writes_per_game_columns(monkeypatch, conn, tmp_path):
    truncate_projection(conn)
    use_db(monkeypatch, conn, tmp_path)
    rng = np.random.default_rng(0)
    ids = [f"p{i:03d}" for i in range(200)]
    proj = pd.DataFrame({"player_id": ids, "games": np.linspace(0, 82, 200)})
    for c in ("fga", "fta", "tpa", "pts", "reb", "ast", "stl", "blk", "tov"):
        proj[c] = rng.uniform(0.5, 10.0, 200)
    proj["fgm"] = proj["fga"] * rng.uniform(0.4, 0.55, 200)
    proj["ftm"] = proj["fta"] * rng.uniform(0.6, 0.9, 200)
    proj["tpm"] = proj["tpa"] * rng.uniform(0.3, 0.4, 200)
    proj["dd_rate"] = rng.uniform(0, 0.5, 200)  # 命中率與雙十率要有個別差異，否則估值球員池不收斂
    monkeypatch.setattr(cli, "read_projection", lambda c, s: proj)
    monkeypatch.setattr(cli.wh, "load_week_counts", lambda c: {2027: 20})
    monkeypatch.setattr(cli.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": [2026]}))
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": ids, "display_name": ids}))
    monkeypatch.setattr(cli, "REPORTS_DIR", tmp_path)
    result = runner.invoke(cli.app, ["value", "--season", "2027"])
    assert result.exit_code == 0, result.output
    ranks = conn.execute("SELECT per_game_rank FROM projection.player_value WHERE season = 2027 "
                         "AND per_game_total IS NOT NULL ORDER BY per_game_rank").fetchall()
    assert [r[0] for r in ranks] == list(range(1, 201))
```

`tests/test_analysis_inseason_run.py` 的 `test_writes_snapshot_for_roster_pool_and_overwrites_same_day` 檔尾加：

```python
    assert conn.execute("SELECT count(per_game_total), min(per_game_rank), max(per_game_rank) "
                        "FROM projection.inseason_value").fetchone() == (N - 1, 1, N - 1)
```

既有寫入估值的測試補上兩欄（否則 `write_values`／`write_snapshot` 取欄位時 `KeyError`）：

- `tests/test_analysis_moves_run.py` 的 `values`：

```python
def values(ids) -> pd.DataFrame:
    return pd.DataFrame([{c: 1.0 for c in VALUE_COLUMNS} | {"player_id": p, "rank": i + 1, "method": "g", "dollars": 30.0 - i,
                                                            "per_game_total": 1.0, "per_game_rank": i + 1}
                         for i, p in enumerate(ids)])
```

- `tests/test_analysis_moves_state.py`：新增 helper，並把 `_snapshot` 與兩處 `write_values(...)` 的估值改用它：

```python
def value_rows(ids) -> pd.DataFrame:
    return pd.DataFrame([{c: 1.0 for c in VALUE_COLUMNS} | {"player_id": p, "rank": i + 1, "method": "g",
                                                            "per_game_total": 1.0, "per_game_rank": i + 1}
                         for i, p in enumerate(ids)])


def _snapshot(conn, as_of, pts):
    proj = proj_rows(["a1"], pts=pts).assign(games_played=0)[INSEASON_COLUMNS]
    write_snapshot(conn, 2027, as_of, proj, value_rows(["a1"]), "h")
```

`test_load_state_scales_tau2` 與 `test_load_state_prefers_snapshot_else_preseason` 內的 `write_values(conn, 2027, pd.DataFrame([...]), "h")` 都改為 `write_values(conn, 2027, value_rows(["a1", "b1"]), "h")`。

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_valuation.py tests/test_analysis_store.py tests/test_analysis_cli.py tests/test_analysis_inseason_run.py -q`
Expected: FAIL——`module 'analysis.valuation' has no attribute 'add_per_game'`、`read_values` 結果沒有 `per_game_rank` 欄、`value` 與季中快照寫入的 `per_game_*` 為 NULL。

- [ ] **Step 3: 實作**

`analysis/valuation.py`，在 `value_players` 之後新增：

```python
def add_per_game(values: pd.DataFrame, proj: pd.DataFrame, weeks: int, method: str,
                 tau2: dict[str, float] | None = None) -> pd.DataFrame:
    """每場價值（teams spec §3.3）：同一份預測、每位球員 games 設為 weeks（每週 1 場），同方法同 τ² 再估一次，
    total、rank 存為 per_game_total、per_game_rank；不算金額。"""
    per_game = value_players(proj.assign(games=float(weeks)), weeks, method, tau2).set_index("player_id")
    return values.assign(per_game_total=values["player_id"].map(per_game["total"]),
                         per_game_rank=values["player_id"].map(per_game["rank"]))
```

`analysis/store.py`：

```python
VALUE_FIELDS = ["player_id", *CATEGORIES, "total", "rank", "dollars", "per_game_total", "per_game_rank"]
```

`analysis/cli.py`：import 改為 `from analysis.valuation import add_per_game, check_dollars, value_players, weekly_variance`；`value` 指令內 `check_dollars` 之後、`write_values` 之前插入一行：

```python
        values = value_players(proj, week_counts[season], method, tau2)
        try:
            check_dollars(values)
        except ValueError as exc:
            _fail(f"dollar check failed, nothing written: {exc}")
        values = add_per_game(values, proj, week_counts[season], method, tau2)
        write_values(conn, season, values, params_hash(PARAMS_PATH, ADJUSTMENTS_PATH))
```

`value` 的 docstring 改為：

```python
    """算分數、整季排名、每場排名、拍賣金額，寫入 projection.player_value 並輸出 reports/values_{season}.md。"""
```

`analysis/inseason.py`：import 改為 `from analysis.valuation import add_per_game, check_dollars, value_players, weekly_variance`；`run` 的最後幾行改為：

```python
    tau2 = weekly_variance(window) if method == "g" else None
    weeks = remaining_weeks(wh.load_fantasy_weeks(conn), season, as_of)
    values = value_players(proj, weeks, method, tau2)
    check_dollars(values)
    values = add_per_game(values, proj, weeks, method, tau2)
    write_snapshot(conn, season, as_of, proj, values, params_hash(params_path, adjustments_path))
    return RunResult(True, f"wrote {len(proj)} players for season {season} as of {as_of}", len(proj))
```

- [ ] **Step 4: 文件**

`README.md` 指令表兩列改為：

```
| `venv/bin/nba-analysis value --season 2027` | 算分數、整季排名、每場排名（所有球員出賽場數視為相同，不算金額）、拍賣金額，寫入 `projection.player_value`，排名表輸出到 `reports/values_2027.md` |
| `venv/bin/nba-analysis inseason --season 2027 [--as-of YYYY-MM-DD]` | 產生當日（或指定日）季中快照：剩餘賽季預測與估值（含每場排名）。`nba update` 會自動執行 |
```

`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`：§6.2 表下方「每次執行覆寫該季…記錄產出依據。」之後空一行新增：

```
每場價值（2026-10-03 追加，見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3.3）：估值後以同一份預測、每位球員 `games` 設為該季週數（每週 1 場），同方法、同 τ² 再跑一次估值，`total`、`rank` 存為 `per_game_total`、`per_game_rank`，不算金額；用來避免場數不確定的球員只看整季排名被誤判。`value` 寫入時一律填值；只有 migration `0006` 之前的舊資料為 NULL。
```

§6.3 的 `value` 列改為：

```
| `nba-analysis value --season N` | 算分數、整季排名、每場排名（§6.2）、金額，寫 `player_value`，並輸出排名表到 `reports/values_{N}.md`（gitignore） |
```

`docs/superpowers/specs/2026-10-03-inseason-update-design.md` §4.4 的「估值」那一行之後新增一行：

```
- 每場價值：同一份預測、每位球員 `games` 設為剩餘週數（每週 1 場）再估一次，存 `per_game_total`、`per_game_rank`（同 A §6.2；2026-10-03 追加，見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3.3）。
```

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_valuation.py tests/test_analysis_store.py tests/test_analysis_cli.py tests/test_analysis_inseason_run.py tests/test_analysis_moves_run.py tests/test_analysis_moves_state.py -q`
Expected: PASS。再跑全套 `venv/bin/pytest -q`，Expected: 全數 PASS。

- [ ] **Step 6: Commit**

```bash
git add analysis/valuation.py analysis/store.py analysis/cli.py analysis/inseason.py tests/test_analysis_valuation.py \
  tests/test_analysis_store.py tests/test_analysis_cli.py tests/test_analysis_inseason_run.py \
  tests/test_analysis_moves_run.py tests/test_analysis_moves_state.py README.md \
  docs/superpowers/specs/2026-10-03-preseason-valuation-design.md docs/superpowers/specs/2026-10-03-inseason-update-design.md
git commit -m "feat(valuation): store per-game total and rank for value and in-season snapshots

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: 每隊交易搜尋只跑一次

12 隊各算一次時，合成資料（12 隊 × 13 人、350 名自由球員）量測：`current` 0.004 s、`waiver` 0.02 s、`trades` 1.5 s；`compute` 因主表與接近等值表各搜尋一次而為 3.1 s，12 隊約 38 s，超過預算。改成搜尋一次、切兩次後 12 隊約 17 s，結果逐列相同。

**Files:**
- Modify: `analysis/moves.py:176-237`（`trades` 拆成 `_trade_pool`、`_top_trades`；`compute`）
- Modify: `tests/test_analysis_moves_report.py`

**Interfaces:**
- Consumes: 既有 `_opponents`、`current`、`_best_free_agent`、`_candidates`、`_evaluate`、`_labels`、`TRADE_COLUMNS`。
- Produces:
  - `_trade_pool(state: LeagueState) -> pd.DataFrame`：全部 ΔE > 0 的交易，每個（對象, 收到）只留 ΔE 最大的一筆，含 `dollar_diff`，依 ΔE 由大到小，欄位 `TRADE_COLUMNS`，未截斷。
  - `_top_trades(pool: pd.DataFrame, top: int, max_dollar_gain: float | None) -> pd.DataFrame`
  - `trades(state, top=TRADE_TOP, max_dollar_gain=None)` 簽章與輸出不變。
  - `compute(state, rosters_dirty) -> Moves` 簽章與輸出不變；每次呼叫 `_trade_pool` 恰一次。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_moves_report.py`，在 `test_compute_matches_search_functions` 之後新增：

```python
def test_compute_searches_trades_once(monkeypatch):
    calls, pool = [], moves._trade_pool
    monkeypatch.setattr(moves, "_trade_pool", lambda state: calls.append(state.me) or pool(state))
    moves.compute(small_state(), False)
    assert calls == ["A"]
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_report.py::test_compute_searches_trades_once -v`
Expected: FAIL with `AttributeError: <module 'analysis.moves' ...> has no attribute '_trade_pool'`

- [ ] **Step 3: 實作**

`analysis/moves.py` 的 `trades` 整段換成下面三個函式，`compute` 換成新版：

```python
def _trade_pool(state: LeagueState) -> pd.DataFrame:
    """對每個對手列舉 1 換 1、2 換 1、1 換 2，依我隊 ΔE 排序（spec §5.2）。對手陣容同步更新、不補不丟。
    只留 ΔE > 0、每個（對象, 收到）ΔE 最大的一筆，附金額差（收到 − 給出）；不截斷，供主表與接近等值表共用。"""
    names, opp_mu, opp_n = _opponents(state)
    mine = state.teams[state.me]
    base_e, base_cats = current(state)
    fill = _best_free_agent(state, opp_mu, opp_n)
    mu_me, n_me = team_amounts(state.x, mine), float(len(mine))

    rows = dict(zip(state.x.index, state.x.to_numpy(dtype=float)))
    zero = np.zeros(len(CATEGORIES))

    def amount(ids) -> np.ndarray:
        return sum((rows.get(i, zero) for i in ids if i is not None), zero)

    frames = []
    for t, team in enumerate(names):
        cands = _candidates(mine, state.teams[team], fill)
        if not cands:
            continue
        my_in = [c["get"] + (c["fill"],) for c in cands]
        my_out = [c["give"] + (c["drop"],) for c in cands]
        mu = np.array([mu_me + amount(i) - amount(o) for i, o in zip(my_in, my_out)])
        n = np.array([n_me + sum(p is not None for p in i) - sum(p is not None for p in o) for i, o in zip(my_in, my_out)])
        team_mu = np.array([opp_mu[t] + amount(c["give"]) - amount(c["get"]) for c in cands])
        team_n = np.array([opp_n[t] + len(c["give"]) - len(c["get"]) for c in cands], dtype=float)
        e, cats = _evaluate(state, mu, n, opp_mu, opp_n, t, team_mu, team_n)
        gain, loss = _labels(cats, base_cats)
        df = pd.DataFrame(cands).assign(team=team, delta=e - base_e, gain_cat=gain, loss_cat=loss)
        df["key"] = list(zip(df["give"], df["get"]))
        df = df.sort_values("delta", ascending=False, kind="mergesort").drop_duplicates("key")
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=TRADE_COLUMNS)
    out = pd.concat(frames, ignore_index=True)
    out = out[out["delta"] > 0].sort_values("delta", ascending=False, kind="mergesort").drop_duplicates(["team", "get"]).copy()
    out["dollar_diff"] = [state.dollars.reindex(list(g)).fillna(0.0).sum() - state.dollars.reindex(list(v)).fillna(0.0).sum()
                          for g, v in zip(out["get"], out["give"])]
    return out[TRADE_COLUMNS]


def _top_trades(pool: pd.DataFrame, top: int, max_dollar_gain: float | None) -> pd.DataFrame:
    """max_dollar_gain 不為 None 時只留金額差不超過它的交易；取前 top 筆，fill／drop 的缺值為 None。"""
    out = pool if max_dollar_gain is None else pool[pool["dollar_diff"] <= max_dollar_gain]
    out = out.head(top).reset_index(drop=True)
    for col in ("fill", "drop"):
        out[col] = out[col].astype(object).where(out[col].notna(), None)
    return out


def trades(state: LeagueState, top: int = TRADE_TOP, max_dollar_gain: float | None = None) -> pd.DataFrame:
    """交易建議（spec §5.2）：_trade_pool 的前 top 筆；max_dollar_gain 見 _top_trades。"""
    return _top_trades(_trade_pool(state), top, max_dollar_gain)
```

```python
def compute(state: LeagueState, rosters_dirty: bool) -> Moves:
    """算一次：該隊戰力、waiver、全部交易、接近等值交易（C spec §5）；交易只搜尋一次，兩張表由同一份結果切出。"""
    e, cats = current(state)
    pool = _trade_pool(state)
    return Moves(state, e, cats, waiver(state), _top_trades(pool, TRADE_TOP, None),
                 _top_trades(pool, TRADE_TOP, NEAR_EVEN_MAX), rosters_dirty)
```

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_report.py tests/test_analysis_moves_search.py -q`
Expected: PASS（`test_compute_matches_search_functions` 確認 `compute` 與 `trades(...)` 結果相同；搜尋測試確認排序、去重、金額差門檻不變）。

- [ ] **Step 5: 量測 12 隊耗時（不 commit 任何檔案）**

Run:

```bash
venv/bin/python - <<'EOF'
import time
from dataclasses import replace
import numpy as np, pandas as pd
from analysis import moves
from analysis.categories import CATEGORIES
rng = np.random.default_rng(0)
teams = {f"T{t}": [f"p{t}_{i}" for i in range(13 + (t == 0))] for t in range(12)}
fa = [f"f{i}" for i in range(350)]
ids = [p for v in teams.values() for p in v] + fa
x = pd.DataFrame(rng.normal(0, 3, (len(ids), len(CATEGORIES))), index=ids, columns=list(CATEGORIES))
s = moves.LeagueState(x=x, dollars=pd.Series(rng.uniform(0, 40, len(ids)), index=ids), teams=teams, me="T0",
                      free_agents=fa, tau2=np.ones(len(CATEGORIES)) * 20, variance_scale=2.0, source="t", missing=[])
t = time.perf_counter()
for team in teams:
    moves.compute(replace(s, me=team), False)
print(f"12 teams: {time.perf_counter() - t:.1f} s")
EOF
```

Expected: `12 teams:` 約 15–20 s（開發機量測 17 s），必須 < 30 s；超過時停下回報，不要自行改演算法。

- [ ] **Step 6: Commit**

```bash
git add analysis/moves.py tests/test_analysis_moves_report.py
git commit -m "perf(moves): search trades once per team and cut both tables from it

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: `league.roster` 寫入與 12 隊陣容

**Files:**
- Modify: `analysis/league.py`（`League.active`、新增 `write_roster`）
- Modify: `tests/test_analysis_league.py`
- Modify: `docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（§7 `league.py` 那一行）、`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`（§6.1 邊界）

**Interfaces:**
- Consumes: Task 1 的 `league.roster` 表；既有 `League(my_team: str, rosters: DataFrame[ROSTER_COLUMNS])`。
- Produces:
  - `League.active() -> dict[str, list[str]]`：12 隊都在（名單檔首次出現順序），全隊在 IL 的隊為 `[]`。
  - `write_roster(conn, league: League) -> None`：在一個 transaction（巢狀時為 savepoint）內 `DELETE FROM league.roster` 後依名單檔順序寫入，`is_mine` ＝ `team == league.my_team`，`roster_order` 從 1 起，`updated_at` 用 `DEFAULT now()`。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_league.py`：import 改為

```python
import json

import pytest

from analysis.league import LeagueError, load_league, write_roster
from tests.support import truncate_projection
```

檔尾新增：

```python
def test_active_keeps_team_with_only_il_players(tmp_path):
    body = rows(11) + "T11,110,Player 110,PG,IL\nT11,111,Player 111,C,IL\n"
    active = load_league(*write(tmp_path, body), KNOWN).active()
    assert len(active) == 12 and active["T11"] == [] and list(active)[:2] == ["T0", "T1"]


def test_write_roster_replaces_whole_table(conn, tmp_path):
    truncate_projection(conn)
    write_roster(conn, load_league(*write(tmp_path, rows()), KNOWN))
    body = rows().replace("T0,02,Player 02,SF,IL\n", "").replace("T1,11,Player 11,C,BN", "T1,11,Player 11,C,IL")
    write_roster(conn, load_league(*write(tmp_path, body, my_team="T1"), KNOWN))
    db = conn.execute("SELECT team, player_id, name, yahoo_positions, slot, is_mine, roster_order FROM league.roster ORDER BY roster_order").fetchall()
    assert len(db) == 35 and "02" not in {r[1] for r in db}
    assert db[:4] == [("T0", "00", "Player 00", "PG", "PG", False, 1), ("T0", "01", "Player 01", "C", "BN", False, 2),
                      ("T1", "10", "Player 10", "PG", "PG", True, 3), ("T1", "11", "Player 11", "C", "IL", True, 4)]
    assert {r[0] for r in db if r[5]} == {"T1"} and [r[6] for r in db] == list(range(1, 36))
    assert conn.execute("SELECT count(DISTINCT updated_at) FROM league.roster").fetchone() == (1,)
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_league.py -q`
Expected: FAIL——`ImportError: cannot import name 'write_roster'`。

- [ ] **Step 3: 實作**

`analysis/league.py` 的 `League` 改為：

```python
@dataclass(frozen=True)
class League:
    my_team: str
    rosters: pd.DataFrame

    def active(self) -> dict[str, list[str]]:
        """每隊非 IL 球員（spec §4 的陣容 R），依 CSV 順序；12 隊都列出，全隊在 IL 的隊為空清單。"""
        return {team: list(group.loc[group["slot"] != "IL", "player_id"])
                for team, group in self.rosters.groupby("team", sort=False)}
```

檔尾新增：

```python
def write_roster(conn, league: League) -> None:
    """整表覆寫 league.roster 成名單檔現況（teams spec §3.1）；roster_order 為名單檔順序（從 1 起），updated_at 為 transaction 時間。"""
    with conn.transaction():
        conn.execute("DELETE FROM league.roster")
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO league.roster (team, player_id, name, yahoo_positions, slot, is_mine, roster_order) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [(r.team, r.player_id, r.name, r.yahoo_positions, r.slot, r.team == league.my_team, i)
                 for i, r in enumerate(league.rosters.itertuples(index=False), start=1)],
            )
```

- [ ] **Step 4: 文件**

`docs/superpowers/specs/2026-10-03-waiver-trade-design.md` §7 的 `league.py` 那一行改為：

```
├── league.py            # 新：讀取與驗證名單，整表覆寫到 league.roster（write_roster；roster_order 為名單檔列序）
```

`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md` §6.1 的邊界那一行改為：

```
- **邊界**：`analysis` 只讀 `staging`、`mart`，只寫 `projection` 與 `league`（`league.roster`，2026-10-03 追加，見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3.1）；不 import `ingest`。
```

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_league.py tests/test_analysis_moves_state.py tests/test_analysis_moves_search.py tests/test_analysis_moves_run.py -q`
Expected: PASS（`test_build_state_weekly_amounts_free_agents_and_missing` 確認有非 IL 球員的隊伍結果不變）。

- [ ] **Step 6: Commit**

```bash
git add analysis/league.py tests/test_analysis_league.py docs/superpowers/specs/2026-10-03-waiver-trade-design.md \
  docs/superpowers/specs/2026-10-03-preseason-valuation-design.md
git commit -m "feat(league): write league.roster and keep every team in active lineups

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: `moves.run` 12 隊各算一次，`nba update` 記 12 組

**Files:**
- Modify: `analysis/moves.py`（module docstring、imports、`RunResult`、`run`）
- Modify: `analysis/cli.py:183-185`（`moves_cmd` docstring）
- Modify: `ingest/cli.py:124-137`（`_update_moves`）
- Modify: `tests/test_analysis_moves_run.py`、`tests/test_analysis_moves_report.py`、`tests/test_cli.py`
- Modify: `README.md`、`docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（§2、§5.3、§7）、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`（§8）

**Interfaces:**
- Consumes: Task 1 `write_moves(conn, season, m, my_team) -> int`；Task 3 `compute(state, rosters_dirty) -> Moves`、`_trade_pool`；Task 4 `write_roster(conn, league)`、`League.active()`（12 隊）；既有 `load_state(conn, season, league, method, variance_scale, players) -> LeagueState`、`rosters_dirty(rosters_path, league_path) -> bool`。
- Produces:
  - `@dataclass(frozen=True) class RunResult: written: bool; message: str; moves: Moves | None = None; runs: int = 0`——`moves` 為使用者隊伍的結果，`runs` 為寫入的 `moves_run` 組數。
  - `run(conn, season, params_path, rosters_path, league_path) -> RunResult`（簽章不變）。
  - `nba update`：`stats.counts["moves_run"] = result.runs`。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_moves_run.py`：在 `count` 之後新增 helper，並把 `test_run_writes_one_set`、`test_runs_coexist_and_record_rosters_dirty`、`test_run_records_snapshot_as_of` 三個測試換成下面版本，再新增其後四個測試：

```python
def roster_count(conn) -> int:
    return conn.execute("SELECT count(*) FROM league.roster").fetchone()[0]


def test_run_writes_a_set_per_team(env):
    conn, params, rosters, league = env
    result = moves.run(conn, 2027, params, rosters, league)
    m = result.moves
    assert result.written and result.runs == 12 and m.state.me == "T00"
    assert len(m.waiver) > 0 and len(m.trades) > 0
    assert result.message.startswith("wrote moves for 12 teams for season 2027 from A 季前預測（2027 季）: T00 E = ")
    rows = conn.execute("SELECT id, team, my_team, source, as_of, variance_scale, expected_wins, category_rates, "
                        "rosters_dirty, run_at FROM projection.moves_run ORDER BY id").fetchall()
    assert [r[1] for r in rows] == TEAMS
    assert {r[2:6] for r in rows} == {("T00", "A 季前預測（2027 季）", None, 2.0)}
    assert {r[8] for r in rows} == {False} and len({r[9] for r in rows}) == 1
    by_team = {r[1]: r for r in rows}
    run_id, mine_e, rates = by_team["T00"][0], by_team["T00"][6], by_team["T00"][7]
    assert mine_e == pytest.approx(m.expected_wins) and rates.keys() == set(CATEGORIES)
    assert by_team["T11"][6] > mine_e  # 視角換成 pts 最高的 T11
    waiver = conn.execute("SELECT rank, add_id FROM projection.moves_waiver WHERE run_id = %s ORDER BY rank", (run_id,)).fetchall()
    assert waiver == list(enumerate(m.waiver["add"], start=1))
    kinds = dict(conn.execute("SELECT kind, count(*) FROM projection.moves_trade WHERE run_id = %s GROUP BY kind",
                              (run_id,)).fetchall())
    assert kinds.get("main", 0) == len(m.trades) and kinds.get("near_even", 0) == len(m.near_even)
    assert conn.execute("SELECT count(*) FROM projection.moves_trade t JOIN projection.moves_run r ON r.id = t.run_id "
                        "WHERE t.team = r.team").fetchone() == (0,)  # 不會跟自己交易
    assert count(conn, "moves_missing") == 12
    assert conn.execute("SELECT DISTINCT player_id, team FROM projection.moves_missing").fetchall() == [("ghost", "T01")]
    assert roster_count(conn) == 13


def test_runs_coexist_and_record_rosters_dirty(env, monkeypatch):
    conn, params, rosters, league = env
    moves.run(conn, 2027, params, rosters, league)
    monkeypatch.setattr(moves, "rosters_dirty", lambda rosters_path, league_path: True)
    moves.run(conn, 2027, params, rosters, league)
    assert conn.execute("SELECT rosters_dirty, count(*), count(DISTINCT run_at) FROM projection.moves_run "
                        "GROUP BY rosters_dirty ORDER BY rosters_dirty").fetchall() == [(False, 12, 1), (True, 12, 1)]
    assert roster_count(conn) == 13


def test_run_records_snapshot_as_of(env):
    conn, params, rosters, league = env
    write_snapshot(conn, 2027, date(2026, 11, 3), proj_rows(IDS).assign(games_played=0)[INSEASON_COLUMNS], values(IDS), "h")
    result = moves.run(conn, 2027, params, rosters, league)
    assert result.moves.state.source == "B 季中快照 2026-11-03"
    assert conn.execute("SELECT DISTINCT as_of, source FROM projection.moves_run").fetchall() == [
        (date(2026, 11, 3), "B 季中快照 2026-11-03")]


def test_run_rewrites_league_roster(env):
    conn, params, rosters, league = env
    moves.run(conn, 2027, params, rosters, league)
    df = pd.read_csv(rosters, dtype=str)
    df = df[df["player_id"] != "ghost"]
    df.loc[df["player_id"] == "p00", "slot"] = "BN"
    df.to_csv(rosters, index=False)
    moves.run(conn, 2027, params, rosters, league)
    rows = conn.execute("SELECT team, player_id, slot, is_mine, roster_order, updated_at FROM league.roster ORDER BY roster_order").fetchall()
    assert [(r[0], r[1], r[4]) for r in rows] == [(t, p, i) for i, (t, p) in enumerate(zip(TEAMS, ROSTERED), start=1)]
    assert rows[0][2] == "BN" and [r[3] for r in rows] == [True] + [False] * 11
    latest = conn.execute("SELECT max(run_at) FROM projection.moves_run").fetchone()[0]
    assert {r[5] for r in rows} == {latest}


def test_failed_run_keeps_previous_roster_and_runs(env, monkeypatch):
    conn, params, rosters, league = env
    moves.run(conn, 2027, params, rosters, league)
    df = pd.read_csv(rosters, dtype=str)
    df[df["player_id"] != "ghost"].to_csv(rosters, index=False)
    original, calls = moves.write_moves, []

    def flaky(c, season, m, my_team):
        calls.append(m.state.me)
        if len(calls) == 5:
            raise RuntimeError("boom")
        return original(c, season, m, my_team)

    monkeypatch.setattr(moves, "write_moves", flaky)
    with pytest.raises(RuntimeError, match="boom"):
        moves.run(conn, 2027, params, rosters, league)
    assert count(conn, "moves_run") == 12 and roster_count(conn) == 13
    assert conn.execute("SELECT count(*) FROM league.roster WHERE player_id = 'ghost'").fetchone() == (1,)


def test_run_covers_team_with_only_il_players(env):
    conn, params, rosters, league = env
    df = pd.read_csv(rosters, dtype=str)
    df.loc[df["player_id"] == "p05", "slot"] = "IL"
    df.to_csv(rosters, index=False)
    result = moves.run(conn, 2027, params, rosters, league)
    assert result.runs == 12
    run_id = conn.execute("SELECT id FROM projection.moves_run WHERE team = 'T05'").fetchone()[0]
    assert conn.execute("SELECT count(*) FROM projection.moves_trade WHERE run_id = %s", (run_id,)).fetchone() == (0,)
    assert conn.execute("SELECT count(*) FROM projection.moves_waiver WHERE run_id = %s", (run_id,)).fetchone() == (0,)


def test_run_loads_state_once_and_searches_trades_per_team(env, monkeypatch):
    conn, params, rosters, league = env
    calls = {"state": 0, "pool": []}
    load, pool = moves.load_state, moves._trade_pool

    def counting_load(*args):
        calls["state"] += 1
        return load(*args)

    monkeypatch.setattr(moves, "load_state", counting_load)
    monkeypatch.setattr(moves, "_trade_pool", lambda state: calls["pool"].append(state.me) or pool(state))
    moves.run(conn, 2027, params, rosters, league)
    assert calls["state"] == 1 and calls["pool"] == TEAMS
```

同檔既有的略過／錯誤測試，在各自最後一行的 `assert count(conn, "moves_run") == 0` 後加上 `and roster_count(conn) == 0`（`test_run_skips_without_league_files_or_moves_block`、`test_run_skips_season_without_projection`、`test_run_raises_on_invalid_inputs`）。

`tests/test_analysis_moves_report.py` 的 `test_moves_command_writes_db_and_report` 改為：

```python
def test_moves_command_writes_db_and_report(monkeypatch, tmp_path):
    m = moves.compute(small_state(), False)
    seen = {}

    def fake_run(conn, season, params_path, rosters_path, league_path):
        seen.update(season=season, paths=(params_path, rosters_path, league_path))
        return moves.RunResult(True, "wrote moves for 12 teams for season 2027 from B 季中快照 2026-11-03: A E = 5.50", m, 12)

    _cli_env(monkeypatch, tmp_path, fake_run)
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert seen == {"season": 2027, "paths": (cli.PARAMS_PATH, cli.ROSTERS_PATH, cli.LEAGUE_PATH)}
    report = (tmp_path / "moves_2026-11-04.md").read_text()
    assert "Foxtrot" in report and "- 我隊：A" in report
    assert "wrote moves for 12 teams" in result.output and "每週預期勝類數" in result.output
```

`tests/test_cli.py`：

- `test_update_writes_moves_after_inseason` 改為：

```python
def test_update_writes_moves_after_inseason(env, conn, monkeypatch):
    env["moves_result"] = MovesResult(True, "wrote moves for 12 teams for season 2027 from A 季前預測（2027 季）: IU 信徒 E = 6.10",
                                      None, 12)
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({"espn_news": 1}, []))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0, result.output
    assert len(env["moves"]) == 1 and env["moves"][0][1] == 1  # 季中快照已先執行
    assert last_run(conn)[2:4] == ("success", {"espn_news": 1, "moves_run": 12})
    assert last_run(conn)[1]["moves"].startswith("wrote moves for 12 teams")
    assert "moves: wrote moves for 12 teams" in result.output
    assert env["backup"] == 1
```

- `test_update_runs_moves_after_inseason_failure` 的 `env["moves_result"]` 改為 `MovesResult(True, "wrote moves for 12 teams for season 2027 from A 季前預測（2027 季）: IU 信徒 E = 6.10", None, 12)`，最後的斷言改為 `assert counts == {"moves_run": 12} and args["moves"].startswith("wrote moves for 12 teams")`。

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_run.py tests/test_analysis_moves_report.py -q`
Expected: FAIL——`RunResult.__init__() takes from 3 to 4 positional arguments but 5 were given`、`result.runs` 不存在、`moves_run` 只有 1 列。

再跑：`venv/bin/pytest tests/test_cli.py -q`
Expected: FAIL（同樣的 `RunResult` 參數錯誤）。

- [ ] **Step 3: 實作 `analysis/moves.py`**

module docstring 改為：

```python
"""Waiver 與交易建議（C spec §3–§5）：以某隊每週對 11 隊的預期勝類數評估；每次執行 12 隊各算一次（teams spec §3.2）。"""
```

import 改為：

```python
from dataclasses import dataclass, replace
```

```python
from analysis.league import League, load_league, write_roster
```

`RunResult` 與 `run` 換成：

```python
@dataclass(frozen=True)
class RunResult:
    """moves 為使用者隊伍的結果（報告用）；runs 為寫入的 moves_run 組數。"""
    written: bool
    message: str
    moves: Moves | None = None
    runs: int = 0
```

```python
def run(conn, season: int, params_path: Path, rosters_path: Path, league_path: Path) -> RunResult:
    """算 12 隊的 waiver 與交易建議並各新增一組 moves_*（teams spec §3.2）；`nba-analysis moves` 與 `nba update` 共用。
    LeagueState 只建一次（球員週量、自由球員、τ² 各隊共用），每隊換視角各算一次；名單整表覆寫到 league.roster，
    與 12 組結果在同一個 transaction 寫入（共用 run_at）。
    名單檔、league.json、params.json 的 moves 區塊或該季預測不存在時回傳略過原因；其他問題直接拋出。"""
    for path in (rosters_path, league_path):
        if not path.exists():
            return RunResult(False, f"skipped: {path} not found")
    method, variance_scale = load_moves_params(params_path)
    if variance_scale is None:
        return RunResult(False, "skipped: params.json has no moves block; run nba-analysis backtest-moves")
    players = wh.load_players(conn)
    league = load_league(rosters_path, league_path, set(players["player_id"]))
    try:
        state = load_state(conn, season, league, method, variance_scale, players)
    except NoProjectionError as exc:
        return RunResult(False, f"skipped: {exc}")
    dirty = rosters_dirty(rosters_path, league_path)
    results = [compute(replace(state, me=team), dirty) for team in state.teams]
    with conn.transaction():
        write_roster(conn, league)
        for m in results:
            write_moves(conn, season, m, league.my_team)
    mine = next(m for m in results if m.state.me == league.my_team)
    return RunResult(True, f"wrote moves for {len(results)} teams for season {season} from {state.source}: "
                           f"{league.my_team} E = {mine.expected_wins:.2f}", mine, len(results))
```

（`League` 仍被 `build_state`、`load_state` 的型別註記使用，保留 import。）

- [ ] **Step 4: 實作 CLI 與 `nba update`**

`analysis/cli.py` 的 `moves_cmd` docstring 改為：

```python
    """依聯盟名單產出 12 隊的 waiver 與交易建議：每隊新增一組到 projection.moves_*、覆寫 league.roster，並寫我隊的 reports/moves_YYYY-MM-DD.md。"""
```

`ingest/cli.py` 的 `_update_moves` 改為：

```python
def _update_moves(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """重算 12 隊的 waiver 與交易建議並寫入 projection.moves_* 與 league.roster（不產 markdown 報告）。回傳是否失敗；失敗不阻擋備份。"""
    try:
        result = analysis_moves.run(conn, analysis_inseason.season_of(today), PARAMS_PATH, ROSTERS_PATH, LEAGUE_PATH)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        stats.errors.append({"table": "moves", "key": today.isoformat(), "url": None, "error": repr(exc)})
        return True
    typer.echo(f"moves: {result.message}")
    stats.notes["moves"] = result.message
    if result.written:
        stats.counts["moves_run"] = result.runs
    return False
```

- [ ] **Step 5: 文件**

`README.md`：

「每次執行都記錄在 `raw.ingest_run`…」那一段中，把

```
寫入時 `counts.moves_run` 為 1。
```

改為

```
寫入時 `counts.moves_run` 為 12（每隊一組）。
```

指令表的 `moves` 列改為：

```
| `venv/bin/nba-analysis moves --season 2027` | 依 `league/rosters.csv` 對 12 隊各算一次 waiver 與交易建議：每隊新增一組到 `projection.moves_run`／`moves_waiver`／`moves_trade`／`moves_missing`（`team` 為該組的視角隊伍，12 組共用同一個 `run_at`，舊結果保留），並把名單現況整表覆寫到 `league.roster`；我隊的結果寫到 `reports/moves_YYYY-MM-DD.md`；交易分兩張表：全部交易（每個對象、收到組合只留最佳一筆）與金額差 ≤ +$5 的接近等值交易；`nba update` 會自動執行（只寫資料庫，不產報告） |
```

名單說明段落改為：

```
聯盟名單寫在 `league/rosters.csv`（`team`、`player_id`、`name`、`yahoo_positions`、`slot`），我隊隊名寫在 `league/league.json`。名單有異動時直接修改並 commit；`slot` 為 `IL` 的球員不計入戰力。每次執行 `moves` 都會把名單現況整表覆寫到 `league.roster`（`roster_order` 為名單檔的列序，從 1 起；API 讀這張表並依它排序）。評估標準是該隊每週對 11 隊的預期勝類數（設計：`docs/superpowers/specs/2026-10-03-waiver-trade-design.md`）。
```

`docs/superpowers/specs/2026-10-03-waiver-trade-design.md`：

- §2 表在「執行方式」列之後新增一列：

```
| 視角 | 2026-10-03 起每次執行 12 隊各算一次並全部存入資料庫（`moves_run.team` 為視角隊伍）；報告只寫我隊（見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3.2） |
```

- §5.3 最後一段改為：

```
指令：`nba-analysis moves --season 2027`。報告只寫我隊。資料庫方面，12 隊各新增一組到 `projection.moves_*`（`team` 為視角隊伍，12 組在同一個 transaction 寫入、共用 `run_at`），並把 `rosters.csv` 現況整表覆寫到 `league.roster`（`roster_order` 為名單檔列序；2026-10-03 追加，設計見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md` §3.1 與 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3）。
```

- §7 的 `moves.py` 那一行改為：

```
├── moves.py             # 新：§5 waiver／交易搜尋與報告；12 隊各算一次並寫入 projection.moves_*（run、write_moves）
```

`docs/superpowers/specs/2026-10-03-inseason-update-design.md` §8 的 moves 那一行改為：

```
- 季中快照之後，`nba update` 另呼叫 `analysis.moves.run`（C 的 waiver 與交易建議，12 隊各一組並覆寫 `league.roster`；2026-10-03 追加，見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md` §3.2 與 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-teams-perspective-design.md` §3.2）；季中快照略過或失敗都不影響這一步，結果記在 `args.moves`，寫入時 `counts.moves_run` ＝ 12。
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_run.py tests/test_analysis_moves_report.py -q`
Expected: PASS。

Run: `venv/bin/pytest tests/test_cli.py -q`
Expected: PASS。

再跑全套：`venv/bin/pytest -q`，Expected: 全數 PASS。最後確認 `analysis` 沒有 import `ingest`：

Run: `grep -rn "ingest" analysis/*.py`
Expected: 沒有任何輸出。

- [ ] **Step 7: Commit**

```bash
git add analysis/moves.py analysis/cli.py ingest/cli.py tests/test_analysis_moves_run.py tests/test_analysis_moves_report.py \
  tests/test_cli.py README.md docs/superpowers/specs/2026-10-03-waiver-trade-design.md \
  docs/superpowers/specs/2026-10-03-inseason-update-design.md
git commit -m "feat(moves): compute and store waiver and trade moves for all 12 teams per run

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## 交付後（使用者執行，不在任務內）

- merge 後執行 `venv/bin/nba db up` 套用 0006，再依序 `venv/bin/nba-analysis value --season 2027`（補每場價值）、`venv/bin/nba-analysis moves --season 2027`（寫 `league.roster` 與 12 組建議），API 端才有資料可讀。
