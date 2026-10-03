# Waiver／交易建議寫入資料庫（web spec §3，analysis 端）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 子專案 C 的結果（我隊戰力、waiver、交易、找不到預測的球員）每次執行都新增一組到 `projection.moves_*`；`nba-analysis moves` 與 `nba update` 共用同一個 `analysis.moves.run`。

**Architecture:** migration `0005` 建四張表。`analysis/moves.py` 新增 `Moves`（一次計算的完整結果）、`compute`、`write_moves`（單一 transaction 新增一組）、`run`（讀參數與名單 → 算 → 寫，回傳 `RunResult`；名單檔、`league.json`、`moves` 區塊或該季預測不存在時回傳略過原因）。`nba-analysis moves` 變成薄包裝：呼叫 `run` 後用同一份 `Moves` 產出 markdown 報告。`nba update` 在季中快照（B）之後另呼叫 `run`，兩步各自隔離錯誤。

**Tech Stack:** Python 3.12、pandas、numpy、psycopg 3、Alembic、Typer、pytest（PostgreSQL `nba_test`）。

**Spec:** `/Users/admin/Desktop/workRepo2/nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md`（本計畫只實作 §3 與 §6 的「分析端」列）。相關：本 repo 的 `docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（C）、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`（B）。

## Global Constraints

- 在本 repo 開 branch `feat/moves-persistence` 實作（web spec §6：三個 repo 各開一條 branch，analysis 先做）。
- 一律用 `venv/bin/pytest`、`venv/bin/python`；不新增任何依賴套件（`pyproject.toml` 不動）。
- 測試共用 `nba_test` 資料庫：**同一時間只能有一個 pytest 在跑**。
- 不讀取、不印出 `.env` 的內容。
- 不執行 `nba`／`nba-analysis` 指令、不碰開發用資料庫；dev DB 的 `venv/bin/nba db up`（套用 0005）由使用者在 merge 後自行執行。
- `analysis` 不 import `ingest`；`ingest` 可以 import `analysis`。
- 資料表與欄位名稱照 web spec §3.1：`projection.moves_run`（`id` bigserial、`season`、`run_at` timestamptz、`source` text、`as_of` date 可 NULL（A 來源時為 NULL）、`my_team`、`variance_scale`、`expected_wins`、`category_rates` jsonb（11 類→勝率）、`rosters_dirty` boolean）；`projection.moves_waiver` 主鍵 `(run_id, rank)`：`add_id`、`drop_id`、`delta`、`gain_cat`（可 NULL）、`loss_cat`（可 NULL）；`projection.moves_trade` 主鍵 `(run_id, kind, rank)`：`kind`（`main`／`near_even`）、`team`、`give_ids`（text[]）、`get_ids`（text[]）、`fill_id`、`drop_id`（皆可 NULL）、`delta`、`gain_cat`、`loss_cat`、`dollar_diff`；`projection.moves_missing` 主鍵 `(run_id, player_id)`：`team`。
- `run_id` 參照 `moves_run(id)`，`ON DELETE CASCADE`；每次執行在單一 transaction 內新增一組；不刪除舊資料；`gain_cat`／`loss_cat` 為 NULL 對應報告中的「—」。
- `nba update` 記錄：略過 → 原因寫入 `raw.ingest_run.args.moves`，不算錯誤；失敗 → 寫入 `raw.ingest_run.errors`，狀態 `partial`，不擋備份；成功 → `args.moves` 記錄訊息、`counts.moves_run` ＝ 1。
- `rank` 從 1 起算，依 C 既有排序（ΔE 由大到小）。
- 不留死碼：搬走或取代的函式整段刪除，不留註解掉的 code；沒有用到的 import 一併移除。
- docstring／註解用繁體中文，與既有檔案風格一致。
- 改 code 的同一個 commit 同步更新會因此失真的文件（README、C spec、B spec）。
- 每個 commit 結尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；若實作者所在環境指定了不同的 Co-Authored-By 行，改用環境指定的那一行。

## Review Focus

1. 休季到新季 `project` 之前（7 月起 `season_of` 已是下一季、該季還沒有任何預測）：`nba update` 應記錄略過，而不是每天 `partial`（Task 2 `test_run_skips_season_without_projection`）。
2. 季中快照（B）失敗或略過時：建議仍要重算（退回 A 或用舊快照），且 moves 失敗不能把已 commit 的季中快照回滾（Task 3 `test_update_runs_moves_after_inseason_failure`、`test_update_moves_failure_keeps_inseason_snapshot`）。
3. 寫入到一半失敗：不得留下沒有子表的孤兒 `moves_run`（Task 1 `test_failed_write_leaves_nothing`）。
4. 「—」與 `None`：報告用的「—」必須存成 NULL，不能把字面「—」寫進資料庫；`fill`／`drop` 為 `None` 時存 NULL（Task 1 `test_write_moves_inserts_one_set`）。
5. 沒有任何能提升的 waiver 或交易：仍寫入一筆 `moves_run`（網頁要顯示我隊戰力），子表為空（Task 1 `test_empty_results_still_record_run`）。

---

### Task 1: migration 0005 與 `write_moves`

**Files:**
- Create: `migrations/versions/0005_moves_schema.py`
- Modify: `analysis/moves.py`（`LeagueState.as_of`、`build_state`、`load_state`、`NO_CATEGORY`、`_labels`、新增 `Moves`、`write_moves`）
- Modify: `tests/support.py`（`truncate_projection`）
- Modify: `tests/test_analysis_data.py`（`test_projection_tables_exist`）
- Modify: `tests/test_analysis_moves_state.py`（`test_load_state_prefers_snapshot_else_preseason` 加 `as_of` 斷言）
- Create: `tests/test_analysis_moves_store.py`

**Interfaces:**
- Consumes: 既有 `analysis.moves.LeagueState`、`build_state`、`load_state`、`waiver`、`trades`（回傳欄位 `TRADE_COLUMNS`）。
- Produces:
  - `LeagueState.as_of: date | None = None`（最後一個欄位；B 快照日期，A 來源為 `None`）。
  - `build_state(proj, dollars, weeks, league, on_roster, tau2, variance_scale, source, as_of: date | None = None) -> LeagueState`
  - `NO_CATEGORY = "—"`
  - `@dataclass(frozen=True) class Moves: state: LeagueState; expected_wins: float; category_rates: pd.Series; waiver: pd.DataFrame; trades: pd.DataFrame; near_even: pd.DataFrame; rosters_dirty: bool`
  - `write_moves(conn, season: int, m: Moves) -> int`（回傳新的 `moves_run.id`）
  - `tests.support.truncate_projection(conn)` 一併清空四張 `moves_*` 表。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_moves_store.py`（新檔）：

```python
from datetime import date

import numpy as np
import pandas as pd
import psycopg
import pytest

from analysis import moves
from analysis.categories import CATEGORIES
from tests.support import truncate_projection

C = len(CATEGORIES)


def sample(missing=(("ghost", "B"),), empty: bool = False) -> moves.Moves:
    x = pd.DataFrame({"a1": [0.0] * C, "b1": [1.0] * C}).T
    x.columns = list(CATEGORIES)
    state = moves.LeagueState(x=x, dollars=pd.Series({"a1": 1.0, "b1": 2.0}), teams={"A": ["a1"], "B": ["b1"]}, me="A",
                              free_agents=[], tau2=np.ones(C), variance_scale=2.5, source="B 季中快照 2026-11-03",
                              missing=list(missing), as_of=date(2026, 11, 3))
    waiver = pd.DataFrame({"add": ["f1", "f2"], "drop": ["a1", "a1"], "delta": [0.4, 0.1],
                           "gain_cat": ["pts", "—"], "loss_cat": ["—", "tov"]})
    main = pd.DataFrame({"team": ["B"], "give": [("a1",)], "get": [("b1", "b2")], "fill": [None], "drop": ["a2"],
                         "delta": [0.3], "gain_cat": ["reb"], "loss_cat": ["—"], "dollar_diff": [7.5]})
    near = pd.DataFrame({"team": ["B"], "give": [("a1",)], "get": [("b3",)], "fill": ["f1"], "drop": [None],
                         "delta": [0.2], "gain_cat": ["ast"], "loss_cat": ["stl"], "dollar_diff": [-2.0]})
    if empty:
        waiver, main, near = waiver.iloc[0:0], main.iloc[0:0], near.iloc[0:0]
    return moves.Moves(state, 5.5, pd.Series(0.5, index=list(CATEGORIES)), waiver, main, near, True)


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM projection.{table}").fetchone()[0]


def test_write_moves_inserts_one_set(conn):
    truncate_projection(conn)
    run_id = moves.write_moves(conn, 2027, sample())
    row = conn.execute("SELECT season, source, as_of, my_team, variance_scale, expected_wins, category_rates, "
                       "rosters_dirty, run_at FROM projection.moves_run WHERE id = %s", (run_id,)).fetchone()
    assert row[:6] == (2027, "B 季中快照 2026-11-03", date(2026, 11, 3), "A", 2.5, 5.5)
    assert row[6] == dict.fromkeys(CATEGORIES, 0.5) and row[7] is True and row[8] is not None
    assert conn.execute("SELECT rank, add_id, drop_id, delta, gain_cat, loss_cat FROM projection.moves_waiver "
                        "WHERE run_id = %s ORDER BY rank", (run_id,)).fetchall() == [
        (1, "f1", "a1", 0.4, "pts", None), (2, "f2", "a1", 0.1, None, "tov")]
    assert conn.execute("SELECT kind, rank, team, give_ids, get_ids, fill_id, drop_id, delta, gain_cat, loss_cat, dollar_diff "
                        "FROM projection.moves_trade WHERE run_id = %s ORDER BY kind, rank", (run_id,)).fetchall() == [
        ("main", 1, "B", ["a1"], ["b1", "b2"], None, "a2", 0.3, "reb", None, 7.5),
        ("near_even", 1, "B", ["a1"], ["b3"], "f1", None, 0.2, "ast", "stl", -2.0)]
    assert conn.execute("SELECT player_id, team FROM projection.moves_missing WHERE run_id = %s",
                        (run_id,)).fetchall() == [("ghost", "B")]


def test_runs_coexist(conn):
    truncate_projection(conn)
    first = moves.write_moves(conn, 2027, sample())
    second = moves.write_moves(conn, 2027, sample())
    assert second > first
    assert count(conn, "moves_run") == 2 and count(conn, "moves_waiver") == 4 and count(conn, "moves_trade") == 4


def test_failed_write_leaves_nothing(conn):
    truncate_projection(conn)
    with pytest.raises(psycopg.errors.UniqueViolation):
        moves.write_moves(conn, 2027, sample(missing=(("ghost", "B"), ("ghost", "B"))))
    assert count(conn, "moves_run") == 0 and count(conn, "moves_waiver") == 0 and count(conn, "moves_trade") == 0


def test_empty_results_still_record_run(conn):
    truncate_projection(conn)
    moves.write_moves(conn, 2027, sample(missing=(), empty=True))
    assert count(conn, "moves_run") == 1
    assert count(conn, "moves_waiver") == count(conn, "moves_trade") == count(conn, "moves_missing") == 0


def test_trade_kind_is_checked_and_children_cascade(conn):
    truncate_projection(conn)
    run_id = moves.write_moves(conn, 2027, sample())
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO projection.moves_trade (run_id, kind, rank, team, give_ids, get_ids, delta, dollar_diff) "
                     "VALUES (%s, 'other', 9, 'B', ARRAY['a1'], ARRAY['b1'], 0.1, 0)", (run_id,))
    conn.execute("DELETE FROM projection.moves_run WHERE id = %s", (run_id,))
    assert count(conn, "moves_waiver") == count(conn, "moves_trade") == count(conn, "moves_missing") == 0
```

`tests/test_analysis_data.py` 的 `test_projection_tables_exist`，把斷言改成：

```python
    assert {r[0] for r in rows} == {"player_projection", "player_value", "player_prior", "inseason_projection", "inseason_value",
                                    "moves_run", "moves_waiver", "moves_trade", "moves_missing"}
```

`tests/test_analysis_moves_state.py` 的 `test_load_state_prefers_snapshot_else_preseason`：

把
```python
    assert pre.source == "A 季前預測（2027 季）"
```
改成
```python
    assert pre.source == "A 季前預測（2027 季）" and pre.as_of is None
```
並把
```python
    assert mid.source == "B 季中快照 2026-11-03"
```
改成
```python
    assert mid.source == "B 季中快照 2026-11-03" and mid.as_of == date(2026, 11, 3)
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_store.py tests/test_analysis_data.py::test_projection_tables_exist tests/test_analysis_moves_state.py -v`
Expected: FAIL（`AttributeError: module 'analysis.moves' has no attribute 'Moves'`、`LeagueState.__init__() got an unexpected keyword argument 'as_of'`、`test_projection_tables_exist` 少四張表、`'LeagueState' object has no attribute 'as_of'`）。

- [ ] **Step 3: 實作**

`migrations/versions/0005_moves_schema.py`（新檔）：

```python
"""moves schema

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-03
"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE projection.moves_run (
            id bigserial PRIMARY KEY,
            season int NOT NULL,
            run_at timestamptz NOT NULL DEFAULT now(),
            source text NOT NULL,
            as_of date,
            my_team text NOT NULL,
            variance_scale double precision NOT NULL,
            expected_wins double precision NOT NULL,
            category_rates jsonb NOT NULL,
            rosters_dirty boolean NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.moves_waiver (
            run_id bigint NOT NULL REFERENCES projection.moves_run (id) ON DELETE CASCADE,
            rank int NOT NULL,
            add_id text NOT NULL,
            drop_id text NOT NULL,
            delta double precision NOT NULL,
            gain_cat text,
            loss_cat text,
            PRIMARY KEY (run_id, rank)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.moves_trade (
            run_id bigint NOT NULL REFERENCES projection.moves_run (id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('main', 'near_even')),
            rank int NOT NULL,
            team text NOT NULL,
            give_ids text[] NOT NULL,
            get_ids text[] NOT NULL,
            fill_id text,
            drop_id text,
            delta double precision NOT NULL,
            gain_cat text,
            loss_cat text,
            dollar_diff double precision NOT NULL,
            PRIMARY KEY (run_id, kind, rank)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.moves_missing (
            run_id bigint NOT NULL REFERENCES projection.moves_run (id) ON DELETE CASCADE,
            player_id text NOT NULL,
            team text NOT NULL,
            PRIMARY KEY (run_id, player_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE projection.moves_missing, projection.moves_trade, projection.moves_waiver, projection.moves_run")
```

`tests/support.py` 的 `truncate_projection` 整個換成：

```python
def truncate_projection(conn) -> None:
    conn.execute(
        "TRUNCATE projection.player_projection, projection.player_value, projection.player_prior, "
        "projection.inseason_projection, projection.inseason_value, "
        "projection.moves_run, projection.moves_waiver, projection.moves_trade, projection.moves_missing"
    )
```

`analysis/moves.py`：

1. import 區在 `import pandas as pd` 之後加：

```python
from psycopg.types.json import Jsonb
```

2. `LeagueState` 在 `missing: list[tuple[str, str]]` 之後加最後一個欄位：

```python
    as_of: date | None = None
```

3. `build_state` 的簽名改成

```python
def build_state(proj: pd.DataFrame, dollars: pd.Series, weeks: int, league: League, on_roster: set[str],
                tau2: dict[str, float], variance_scale: float, source: str, as_of: date | None = None) -> LeagueState:
```

並在 `LeagueState(...)` 呼叫的 `missing=...,` 之後加一行 `as_of=as_of,`。

4. `load_state` 最後的 return 改成（A 分支時 `as_of` 本來就是 `read_latest_snapshot` 回傳的 `None`）：

```python
    return build_state(proj, values.set_index("player_id")["dollars"].astype(float), weeks, league, on_roster,
                       weekly_variance(window), variance_scale, source, as_of)
```

5. `_labels` 上方加常數並讓 `_labels` 使用它：

```python
NO_CATEGORY = "—"


def _labels(cats: np.ndarray, base: pd.Series) -> tuple[list[str], list[str]]:
    change = cats - base.to_numpy()
    top, bottom = change.argmax(axis=1), change.argmin(axis=1)
    rows = np.arange(len(change))
    gain = [CATEGORIES[i] if change[r, i] > 0 else NO_CATEGORY for r, i in zip(rows, top)]
    loss = [CATEGORIES[i] if change[r, i] < 0 else NO_CATEGORY for r, i in zip(rows, bottom)]
    return gain, loss
```

6. 在 `trades` 函式之後、`_names` 之前加：

```python
@dataclass(frozen=True)
class Moves:
    """一次計算的完整結果；報告與資料庫共用（web spec §3）。"""
    state: LeagueState
    expected_wins: float
    category_rates: pd.Series
    waiver: pd.DataFrame
    trades: pd.DataFrame
    near_even: pd.DataFrame
    rosters_dirty: bool


def _category(label: str) -> str | None:
    return None if label == NO_CATEGORY else label


def write_moves(conn, season: int, m: Moves) -> int:
    """新增一組 moves_* 紀錄（web spec §3.1）：單一 transaction、不刪舊資料；「—」存為 NULL。回傳 run_id。"""
    s = m.state
    with conn.transaction():
        run_id = conn.execute(
            "INSERT INTO projection.moves_run (season, source, as_of, my_team, variance_scale, expected_wins, "
            "category_rates, rosters_dirty) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (season, s.source, s.as_of, s.me, float(s.variance_scale), float(m.expected_wins),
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

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_store.py tests/test_analysis_data.py tests/test_analysis_moves_state.py tests/test_analysis_moves_search.py tests/test_analysis_moves_report.py tests/test_migrations.py -v`
Expected: 全部 PASS（`test_db` fixture 在 session 開始時 `upgrade head`，0005 會自動套用到 `nba_test`）。

- [ ] **Step 5: Commit**

這個 task 只新增寫入能力，指令與 README 描述都還沒變，不需要改文件。

```bash
git add migrations/versions/0005_moves_schema.py analysis/moves.py tests/support.py tests/test_analysis_data.py \
        tests/test_analysis_moves_state.py tests/test_analysis_moves_store.py
git commit -m "feat(moves): add moves_* tables and write_moves" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: `moves.run` 與 `nba-analysis moves` 薄包裝

**Files:**
- Modify: `analysis/moves.py`（`NoProjectionError`、`load_state`、`compute`、`render_report`、`RunResult`、`load_moves_params`、`rosters_dirty`、`run`）
- Modify: `analysis/cli.py`（`moves_cmd`；刪除 `load_variance_scale`、`_rosters_dirty` 與不再使用的 import）
- Modify: `tests/test_analysis_moves_report.py`（整檔改寫）
- Create: `tests/test_analysis_moves_run.py`
- Modify: `README.md`（`nba-analysis moves` 那一列）
- Modify: `docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（§5.3、§9）

**Interfaces:**
- Consumes: Task 1 的 `Moves`、`write_moves(conn, season, m) -> int`、`LeagueState.as_of`；既有 `load_league(rosters_path, league_path, known_players) -> League`、`LeagueError(ValueError)`、`wh.load_players(conn)`。
- Produces（Task 3 依賴）：
  - `class NoProjectionError(ValueError)`
  - `compute(state: LeagueState, rosters_dirty: bool) -> Moves`
  - `render_report(m: Moves, names: pd.Series, run_date: date) -> str`
  - `@dataclass(frozen=True) class RunResult: written: bool; message: str; moves: Moves | None = None`
  - `load_moves_params(path: Path) -> tuple[str, float | None]`（`(valuation.method, moves.variance_scale 或 None)`；檔案不存在 `FileNotFoundError`，格式錯誤 `ValueError`）
  - `rosters_dirty(rosters_path: Path, league_path: Path) -> bool`
  - `run(conn, season: int, params_path: Path, rosters_path: Path, league_path: Path) -> RunResult`
    - 略過（`written=False`，訊息以 `skipped: ` 開頭）：`rosters_path` 不存在 → `skipped: rosters.csv not found`；`league_path` 不存在 → `skipped: league.json not found`；沒有 `moves` 區塊 → `skipped: params.json has no moves block; run nba-analysis backtest-moves`；該季沒有任何預測 → `skipped: season 2027 沒有預測，請先執行 nba-analysis project --season 2027`。
    - 例外（真正的錯誤）：`params.json` 不存在（`FileNotFoundError`）、格式錯誤（`ValueError`）、名單驗證失敗（`LeagueError`）、資料庫錯誤。
    - 成功：`written=True`，訊息 `wrote moves run {run_id} for season {season} from {source}: E = {expected_wins:.2f}`，`moves` 為計算結果。
  - `analysis.cli` 仍匯出 `PARAMS_PATH`、`ROSTERS_PATH`、`LEAGUE_PATH`（Task 3 的 `ingest/cli.py` 從這裡 import）。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_moves_run.py`（新檔）：

```python
import json
import subprocess
from datetime import date, timedelta

import pandas as pd
import pytest

from analysis import moves
from analysis.categories import CATEGORIES
from analysis.league import LeagueError
from analysis.projection import PROJECTION_COLUMNS
from analysis.store import INSEASON_COLUMNS, write_projection, write_snapshot, write_values
from analysis.valuation import VALUE_COLUMNS
from tests.support import truncate_projection

TAU2 = dict.fromkeys(CATEGORIES, 1.0)
TEAMS = [f"T{i:02d}" for i in range(12)]
ROSTERED = [f"p{i:02d}" for i in range(12)]
IDS = ROSTERED + ["f1", "f2"]
PARAMS = {"valuation": {"method": "g"}, "moves": {"variance_scale": 2.0}}


def proj_rows(ids) -> pd.DataFrame:
    rows = []
    for i, pid in enumerate(ids):
        row = dict.fromkeys(PROJECTION_COLUMNS, 1.0)
        row |= {"player_id": pid, "position": "G", "adjusted": False, "pts": 10.0 + i, "games": 82.0,
                "fga": 10.0, "fgm": 5.0, "fta": 4.0, "ftm": 3.0, "tpa": 4.0, "tpm": 1.5}
        rows.append(row)
    return pd.DataFrame(rows)[PROJECTION_COLUMNS]


def values(ids) -> pd.DataFrame:
    return pd.DataFrame([{c: 1.0 for c in VALUE_COLUMNS} | {"player_id": p, "rank": i + 1, "method": "g", "dollars": 30.0 - i}
                         for i, p in enumerate(ids)])


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM projection.{table}").fetchone()[0]


@pytest.fixture
def env(conn, tmp_path, monkeypatch):
    truncate_projection(conn)
    players = pd.DataFrame({"player_id": IDS + ["ghost"], "display_name": IDS + ["Ghost"], "current_team_id": "1",
                            "position": "G", "on_current_roster": True})
    weeks = pd.DataFrame({"season": [2027] * 4, "week_num": [1, 2, 3, 4],
                          "start_date": [date(2026, 10, 19) + timedelta(days=7 * i) for i in range(4)],
                          "end_date": [date(2026, 10, 25) + timedelta(days=7 * i) for i in range(4)]})
    monkeypatch.setattr(moves.wh, "load_players", lambda c: players)
    monkeypatch.setattr(moves.wh, "load_fantasy_weeks", lambda c: weeks)
    monkeypatch.setattr(moves.wh, "load_week_counts", lambda c: {2027: 20})
    monkeypatch.setattr(moves.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": []}))
    monkeypatch.setattr(moves, "weekly_variance", lambda window: TAU2)
    monkeypatch.setattr(moves, "rosters_dirty", lambda rosters_path, league_path: False)
    rows = [{"team": t, "player_id": p, "name": p, "yahoo_positions": "PG", "slot": "PG"} for t, p in zip(TEAMS, ROSTERED)]
    rows.append({"team": "T01", "player_id": "ghost", "name": "Ghost", "yahoo_positions": "PG", "slot": "BN"})
    rosters, league, params = tmp_path / "rosters.csv", tmp_path / "league.json", tmp_path / "params.json"
    pd.DataFrame(rows).to_csv(rosters, index=False)
    league.write_text(json.dumps({"my_team": "T00"}))
    params.write_text(json.dumps(PARAMS))
    write_projection(conn, 2027, proj_rows(IDS), "h")
    write_values(conn, 2027, values(IDS), "h")
    return conn, params, rosters, league


def test_run_writes_one_set(env):
    conn, params, rosters, league = env
    result = moves.run(conn, 2027, params, rosters, league)
    m = result.moves
    assert result.written and len(m.waiver) > 0 and len(m.trades) > 0
    run_id, source, as_of, my_team, k, e, rates, dirty = conn.execute(
        "SELECT id, source, as_of, my_team, variance_scale, expected_wins, category_rates, rosters_dirty "
        "FROM projection.moves_run").fetchone()
    assert result.message.startswith(f"wrote moves run {run_id} for season 2027 from A 季前預測（2027 季）")
    assert (source, as_of, my_team, k, dirty) == ("A 季前預測（2027 季）", None, "T00", 2.0, False)
    assert e == pytest.approx(m.expected_wins) and rates.keys() == set(CATEGORIES)
    waiver = conn.execute("SELECT rank, add_id FROM projection.moves_waiver WHERE run_id = %s ORDER BY rank", (run_id,)).fetchall()
    assert waiver == list(enumerate(m.waiver["add"], start=1))
    kinds = dict(conn.execute("SELECT kind, count(*) FROM projection.moves_trade WHERE run_id = %s GROUP BY kind",
                              (run_id,)).fetchall())
    assert kinds.get("main", 0) == len(m.trades) and kinds.get("near_even", 0) == len(m.near_even)
    assert conn.execute("SELECT player_id, team FROM projection.moves_missing").fetchall() == [("ghost", "T01")]


def test_runs_coexist_and_record_rosters_dirty(env, monkeypatch):
    conn, params, rosters, league = env
    first = moves.run(conn, 2027, params, rosters, league)
    monkeypatch.setattr(moves, "rosters_dirty", lambda rosters_path, league_path: True)
    moves.run(conn, 2027, params, rosters, league)
    assert conn.execute("SELECT rosters_dirty FROM projection.moves_run ORDER BY id").fetchall() == [(False,), (True,)]
    assert count(conn, "moves_waiver") == 2 * len(first.moves.waiver)


def test_run_records_snapshot_as_of(env):
    conn, params, rosters, league = env
    write_snapshot(conn, 2027, date(2026, 11, 3), proj_rows(IDS).assign(games_played=0)[INSEASON_COLUMNS], values(IDS), "h")
    result = moves.run(conn, 2027, params, rosters, league)
    assert result.moves.state.source == "B 季中快照 2026-11-03"
    assert conn.execute("SELECT as_of FROM projection.moves_run").fetchone() == (date(2026, 11, 3),)


def test_run_skips_without_league_files_or_moves_block(env):
    conn, params, rosters, league = env
    r = moves.run(conn, 2027, params, rosters.parent / "nope.csv", league)
    assert not r.written and r.moves is None and r.message == "skipped: nope.csv not found"
    r = moves.run(conn, 2027, params, rosters, league.parent / "nope.json")
    assert not r.written and r.message == "skipped: nope.json not found"
    params.write_text(json.dumps({"valuation": {"method": "g"}}))
    r = moves.run(conn, 2027, params, rosters, league)
    assert not r.written and r.message == "skipped: params.json has no moves block; run nba-analysis backtest-moves"
    assert count(conn, "moves_run") == 0


def test_run_skips_season_without_projection(env):
    conn, params, rosters, league = env
    truncate_projection(conn)
    r = moves.run(conn, 2027, params, rosters, league)
    assert not r.written and r.message.startswith("skipped: ") and "nba-analysis project --season 2027" in r.message
    assert count(conn, "moves_run") == 0


def test_run_raises_on_invalid_inputs(env):
    conn, params, rosters, league = env
    df = pd.read_csv(rosters, dtype=str)
    df[df["team"] != "T11"].to_csv(rosters, index=False)
    with pytest.raises(LeagueError, match="expected 12 teams, got 11"):
        moves.run(conn, 2027, params, rosters, league)
    with pytest.raises(FileNotFoundError, match="nba-analysis backtest"):
        moves.run(conn, 2027, params.parent / "missing.json", rosters, league)
    assert count(conn, "moves_run") == 0


def test_load_moves_params(tmp_path):
    path = tmp_path / "params.json"
    with pytest.raises(FileNotFoundError, match="nba-analysis backtest"):
        moves.load_moves_params(path)
    path.write_text('{"valuation": {"method": "g"}}')
    assert moves.load_moves_params(path) == ("g", None)
    path.write_text('{"valuation": {"method": "z"}, "moves": {"variance_scale": 3}}')
    assert moves.load_moves_params(path) == ("z", 3.0)
    for bad in ("0", "-1.5", "NaN", "Infinity"):
        path.write_text('{"valuation": {"method": "g"}, "moves": {"variance_scale": %s}}' % bad)
        with pytest.raises(ValueError, match="moves.variance_scale must be a positive number"):
            moves.load_moves_params(path)
    for bad in ('{"valuation": {"method": "g"}, "moves": {"report": "x"}}', '{"moves": {"variance_scale": 3}}', "{"):
        path.write_text(bad)
        with pytest.raises(ValueError, match="params.json is invalid"):
            moves.load_moves_params(path)


def test_rosters_dirty_is_false_when_git_is_missing(monkeypatch, tmp_path):
    def no_git(*a, **kw):
        raise FileNotFoundError("git")

    monkeypatch.setattr(moves.subprocess, "run", no_git)
    assert moves.rosters_dirty(tmp_path / "rosters.csv", tmp_path / "league.json") is False


def test_rosters_dirty_detects_uncommitted_change(tmp_path):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], cwd=tmp_path, check=True)
    folder = tmp_path / "league"
    folder.mkdir()
    rosters, league = folder / "rosters.csv", folder / "league.json"
    rosters.write_text("a\n")
    league.write_text("{}")
    subprocess.run([*git, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], cwd=tmp_path, check=True)
    assert moves.rosters_dirty(rosters, league) is False
    rosters.write_text("b\n")
    assert moves.rosters_dirty(rosters, league) is True
```

`tests/test_analysis_moves_report.py` 整檔改寫為：

```python
from contextlib import nullcontext
from datetime import date

import numpy as np
import pandas as pd
from typer.testing import CliRunner

import analysis.cli as cli
from analysis import moves
from analysis.categories import CATEGORIES
from analysis.league import LeagueError

C = len(CATEGORIES)
runner = CliRunner()


def small_state():
    x = pd.DataFrame({"a1": [0.0] * C, "b1": [3.0] * C, "f": [2.0] * C}).T
    x.columns = list(CATEGORIES)
    return moves.LeagueState(x=x, dollars=pd.Series({"a1": 1.0, "b1": 9.0, "f": 0.0}), teams={"A": ["a1"], "B": ["b1"]},
                             me="A", free_agents=["f"], tau2=np.ones(C), variance_scale=2.5, source="B 季中快照 2026-11-03", missing=[("ghost", "B")])


def test_render_report_sections():
    names = pd.Series({"a1": "Alpha", "b1": "Bravo", "f": "Foxtrot", "ghost": "Ghost"})
    text = moves.render_report(moves.compute(small_state(), True), names, date(2026, 11, 4))
    for expected in ("# 2026-11-04 Waiver 與交易建議", "B 季中快照 2026-11-03", "league/rosters.csv 有未 commit 的修改",
                     "- 波動倍數 k：2.5", "## 我隊目前戰力", "## Waiver 建議", "Foxtrot", "## 交易建議", "Bravo", "## 名單上找不到預測的球員", "Ghost（B，ghost）"):
        assert expected in text
    assert text.index("## 交易建議") < text.index("## 接近等值的交易（金額差 ≤ +$5）") < text.index("## 名單上找不到預測的球員")
    near = text.split("## 接近等值的交易（金額差 ≤ +$5）")[1].split("## 名單上")[0]
    assert "Bravo" not in near and "（沒有能提升的交易）" in near  # b1 金額差 +8 超過門檻


def test_compute_matches_search_functions():
    s = small_state()
    m = moves.compute(s, False)
    e, cats = moves.current(s)
    assert m.state is s and m.expected_wins == e and m.category_rates.equals(cats) and m.rosters_dirty is False
    assert m.waiver.equals(moves.waiver(s)) and m.trades.equals(moves.trades(s))
    assert m.near_even.equals(moves.trades(s, max_dollar_gain=moves.NEAR_EVEN_MAX))


def _cli_env(monkeypatch, tmp_path, run):
    monkeypatch.setattr(cli, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(cli, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(cli.moves, "run", run)
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": ["a1", "b1", "f"],
                                                                         "display_name": ["Alpha", "Bravo", "Foxtrot"]}))
    monkeypatch.setattr(cli, "today_et", lambda: date(2026, 11, 4))


def test_moves_command_writes_db_and_report(monkeypatch, tmp_path):
    m = moves.compute(small_state(), False)
    seen = {}

    def fake_run(conn, season, params_path, rosters_path, league_path):
        seen.update(season=season, paths=(params_path, rosters_path, league_path))
        return moves.RunResult(True, "wrote moves run 7 for season 2027", m)

    _cli_env(monkeypatch, tmp_path, fake_run)
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert seen == {"season": 2027, "paths": (cli.PARAMS_PATH, cli.ROSTERS_PATH, cli.LEAGUE_PATH)}
    assert "Foxtrot" in (tmp_path / "moves_2026-11-04.md").read_text()
    assert "wrote moves run 7" in result.output and "每週預期勝類數" in result.output


def test_moves_command_fails_on_skip_or_error_without_report(monkeypatch, tmp_path):
    _cli_env(monkeypatch, tmp_path, lambda *a: moves.RunResult(False, "skipped: rosters.csv not found"))
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 1 and "rosters.csv not found" in result.output

    def bad(*a):
        raise LeagueError("line 2: unknown player_id x")

    monkeypatch.setattr(cli.moves, "run", bad)
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 1 and "unknown player_id x" in result.output and "Traceback" not in result.output
    assert list(tmp_path.iterdir()) == []
```

（原本的 `test_moves_command_reports_league_errors`、`test_moves_command_requires_moves_block`、`test_load_variance_scale_requires_positive_finite_number`、`test_rosters_dirty_is_false_when_git_is_missing` 由上面的 cli 測試與 `tests/test_analysis_moves_run.py` 取代。）

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_run.py tests/test_analysis_moves_report.py -v`
Expected: FAIL（`AttributeError: module 'analysis.moves' has no attribute 'run'`／`'compute'`／`'load_moves_params'`／`'rosters_dirty'`、`render_report() missing ... arguments`）。

- [ ] **Step 3: 實作**

`analysis/moves.py`：

1. import 區改成（新增 `json`、`math`、`subprocess`、`Path`、`load_league`）：

```python
"""Waiver 與交易建議（C spec §3–§5）：以我隊每週對 11 隊的預期勝類數評估。"""
import json
import math
import subprocess
from dataclasses import dataclass
from datetime import date
from itertools import combinations, product
from pathlib import Path

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from analysis import data as wh
from analysis.categories import CATEGORIES
from analysis.inseason import remaining_weeks
from analysis.league import League, load_league
from analysis.matchup import expected_wins, team_amounts, win_probs
from analysis.projection import TRAIN_SEASONS
from analysis.store import read_latest_snapshot, read_projection, read_values
from analysis.valuation import contributions, weekly_expectation, weekly_variance
```

2. 在 `load_state` 之前加：

```python
class NoProjectionError(ValueError):
    """該季沒有 B 快照也沒有 A 季前預測。"""
```

並把 `load_state` 裡的

```python
            raise ValueError(f"season {season} 沒有預測，請先執行 nba-analysis project --season {season}")
```

改成

```python
            raise NoProjectionError(f"season {season} 沒有預測，請先執行 nba-analysis project --season {season}")
```

（`NoProjectionError` 是 `ValueError` 子類，既有的 `test_load_state_without_any_projection_fails` 不需改。）

3. 在 Task 1 加的 `Moves` 類別之後、`_category` 之前加：

```python
def compute(state: LeagueState, rosters_dirty: bool) -> Moves:
    """算一次：我隊戰力、waiver、全部交易、接近等值交易（C spec §5）。"""
    e, cats = current(state)
    return Moves(state, e, cats, waiver(state), trades(state), trades(state, max_dollar_gain=NEAR_EVEN_MAX), rosters_dirty)
```

4. `render_report` 整個換成（內容與輸出不變，只是改吃 `Moves`）：

```python
def render_report(m: Moves, names: pd.Series, run_date: date) -> str:
    """報告（C spec §5.3）。"""
    state = m.state
    lines = [f"# {run_date} Waiver 與交易建議", "", f"- 資料來源：{state.source}", f"- 我隊：{state.me}",
             f"- 波動倍數 k：{state.variance_scale}"]
    if m.rosters_dirty:
        lines.append("- ⚠️ league/rosters.csv 有未 commit 的修改")
    lines += ["", "## 我隊目前戰力", "", f"每週預期勝類數：{m.expected_wins:.2f} / {len(CATEGORIES)}", "",
              "| 類別 | 對 11 隊平均勝率 |", "|---|---|"]
    lines += [f"| {c} | {m.category_rates[c]:.2f} |" for c in CATEGORIES]
    lines += ["", "## Waiver 建議", "", "| 撿 | 丟 | ΔE | 改善最多 | 變差最多 |", "|---|---|---|---|---|"]
    lines += [f"| {_names([r.add], names)} | {_names([r.drop], names)} | {r.delta:+.3f} | {r.gain_cat} | {r.loss_cat} |"
              for r in m.waiver.itertuples(index=False)] or ["| （沒有能提升的 waiver） | | | | |"]
    for title, df in (("交易建議", m.trades), (f"接近等值的交易（金額差 ≤ +${NEAR_EVEN_MAX:.0f}）", m.near_even)):
        lines += ["", f"## {title}", "", "| 對象 | 給出 | 收到 | 補入 | 丟掉 | ΔE | 改善最多 | 變差最多 | 金額差 |",
                  "|---|---|---|---|---|---|---|---|---|"]
        lines += [f"| {r.team} | {_names(r.give, names)} | {_names(r.get, names)} | {_names([r.fill], names) or '—'} | "
                  f"{_names([r.drop], names) or '—'} | {r.delta:+.3f} | {r.gain_cat} | {r.loss_cat} | {r.dollar_diff:+.1f} |"
                  for r in df.itertuples(index=False)] or ["| （沒有能提升的交易） | | | | | | | | |"]
    lines += ["", "## 名單上找不到預測的球員", ""]
    lines += [f"- {_names([p], names)}（{team}，{p}）" for p, team in state.missing] or ["- （無）"]
    return "\n".join(lines) + "\n"
```

5. 檔案最後加：

```python
@dataclass(frozen=True)
class RunResult:
    written: bool
    message: str
    moves: Moves | None = None


def load_moves_params(path: Path) -> tuple[str, float | None]:
    """讀一次 params.json，回傳 (valuation.method, moves.variance_scale；沒有 moves 區塊時為 None)。"""
    if not path.exists():
        raise FileNotFoundError(f"{path} 不存在，請先執行 nba-analysis backtest")
    try:
        raw = json.loads(path.read_text())
        method = raw["valuation"]["method"]
        if "moves" not in raw:
            return method, None
        scale = float(raw["moves"]["variance_scale"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"params.json is invalid: {type(exc).__name__}: {exc}") from exc
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("params.json is invalid: moves.variance_scale must be a positive number")
    return method, scale


def rosters_dirty(rosters_path: Path, league_path: Path) -> bool:
    """名單檔或 league.json 有未 commit 的修改；git 不存在或不在 repo 內時視為 False。"""
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--", str(rosters_path), str(league_path)],
                             cwd=rosters_path.parent, capture_output=True, text=True)
    except OSError:
        return False
    return bool(out.stdout.strip())


def run(conn, season: int, params_path: Path, rosters_path: Path, league_path: Path) -> RunResult:
    """算 waiver 與交易建議並新增一組 moves_*（web spec §3.2）；`nba-analysis moves` 與 `nba update` 共用。
    名單檔、league.json、params.json 的 moves 區塊或該季預測不存在時回傳略過原因；其他問題直接拋出。"""
    for path in (rosters_path, league_path):
        if not path.exists():
            return RunResult(False, f"skipped: {path.name} not found")
    method, variance_scale = load_moves_params(params_path)
    if variance_scale is None:
        return RunResult(False, "skipped: params.json has no moves block; run nba-analysis backtest-moves")
    league = load_league(rosters_path, league_path, set(wh.load_players(conn)["player_id"]))
    try:
        state = load_state(conn, season, league, method, variance_scale)
    except NoProjectionError as exc:
        return RunResult(False, f"skipped: {exc}")
    m = compute(state, rosters_dirty(rosters_path, league_path))
    run_id = write_moves(conn, season, m)
    return RunResult(True, f"wrote moves run {run_id} for season {season} from {state.source}: E = {m.expected_wins:.2f}", m)
```

`analysis/cli.py`：

1. 刪除 `import math`、`import subprocess`、`from analysis.league import LeagueError, load_league` 三行。
2. 整段刪除 `load_variance_scale` 函式與 `_rosters_dirty` 函式。
3. `moves_cmd` 整個換成：

```python
@app.command("moves")
def moves_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """依聯盟名單產出 waiver 與交易建議：新增一組到 projection.moves_*，並寫 reports/moves_YYYY-MM-DD.md。"""
    with connect() as conn:
        try:
            result = moves.run(conn, season, PARAMS_PATH, ROSTERS_PATH, LEAGUE_PATH)
        except (FileNotFoundError, ValueError) as exc:
            _fail(str(exc))
        if not result.written:
            _fail(result.message)
        names = wh.load_players(conn).set_index("player_id")["display_name"]
    run_date = today_et()
    REPORTS_DIR.mkdir(exist_ok=True)
    out = REPORTS_DIR / f"moves_{run_date}.md"
    out.write_text(moves.render_report(result.moves, names, run_date))
    typer.echo(result.message)
    typer.echo(f"每週預期勝類數 {result.moves.expected_wins:.2f}（{result.moves.state.source}）→ {out}")
```

（`LeagueError` 是 `ValueError` 子類，由 `except (FileNotFoundError, ValueError)` 接住。）

`README.md`，把

```
| `venv/bin/nba-analysis moves --season 2027` | 依 `league/rosters.csv` 產出 waiver 與交易建議，寫到 `reports/moves_YYYY-MM-DD.md`；交易分兩張表：全部交易（每個對象、收到組合只留最佳一筆）與金額差 ≤ +$5 的接近等值交易 |
```

改成

```
| `venv/bin/nba-analysis moves --season 2027` | 依 `league/rosters.csv` 產出 waiver 與交易建議，寫到 `reports/moves_YYYY-MM-DD.md`，同一份結果新增一組到 `projection.moves_run`／`moves_waiver`／`moves_trade`／`moves_missing`（舊結果保留）；交易分兩張表：全部交易（每個對象、收到組合只留最佳一筆）與金額差 ≤ +$5 的接近等值交易 |
```

`docs/superpowers/specs/2026-10-03-waiver-trade-design.md`：

- §5.3，把「指令：`nba-analysis moves --season 2027`。」這一行改成：

```
指令：`nba-analysis moves --season 2027`。同一份結果也新增一組到 `projection.moves_*`（2026-10-03 追加，設計見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md` §3.1）。
```

- §9，把 `- 網頁與 API 顯示` 改成：

```
- 網頁與 API 顯示（2026-10-03 起結果寫入資料庫，API 與網頁見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md`）
```

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_run.py tests/test_analysis_moves_report.py tests/test_analysis_moves_state.py tests/test_analysis_moves_store.py tests/test_analysis_moves_search.py tests/test_analysis_cli.py -v`
Expected: 全部 PASS。

再確認沒有殘留引用：

Run: `grep -rn --include='*.py' "load_variance_scale\|def _rosters_dirty\|cli._rosters_dirty" analysis ingest tests`
Expected: 沒有輸出。

- [ ] **Step 5: Commit**

```bash
git add analysis/moves.py analysis/cli.py tests/test_analysis_moves_run.py tests/test_analysis_moves_report.py \
        README.md docs/superpowers/specs/2026-10-03-waiver-trade-design.md
git commit -m "feat(moves): add moves.run that persists results; nba-analysis moves wraps it" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: `nba update` 在季中快照之後重算建議

**Files:**
- Modify: `ingest/cli.py`（import、`update`、新增 `_after_dbt`、`_update_moves`）
- Modify: `tests/test_cli.py`（`env` fixture、新增測試、兩個既有測試加斷言）
- Modify: `README.md`（`nba update` 列、`raw.ingest_run` 說明、`nba-analysis moves` 列）
- Modify: `docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（§2 執行方式）
- Modify: `docs/superpowers/specs/2026-10-03-inseason-update-design.md`（§8）

**Interfaces:**
- Consumes: Task 2 的 `analysis.moves.run(conn, season, params_path, rosters_path, league_path) -> RunResult`（`written`、`message`）；`analysis.cli.PARAMS_PATH`、`ROSTERS_PATH`、`LEAGUE_PATH`；既有 `_update_inseason(conn, stats, today) -> bool`、`analysis_inseason.season_of(today)`、`RunStats.notes`、`_run(..., after_dbt=...)`。
- Produces: `_after_dbt(conn, stats, today) -> bool`（任一步失敗回傳 True）、`_update_moves(conn, stats, today) -> bool`。

行為（決定）：只在 dbt seed、run、test 都成功時執行（沿用 `after_dbt` 既有的觸發條件）；順序為季中快照 → 建議；**不論季中快照成功、略過或失敗都執行建議**（建議沒有快照時會退回 A，用舊快照也比不更新好）。兩步各自 commit／rollback，建議失敗不會回滾已 commit 的季中快照。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_cli.py`：

1. import 區改成：

```python
import subprocess

import pytest
from typer.testing import CliRunner

import ingest.cli as cli
from analysis.inseason import RunResult
from analysis.league import LeagueError
from analysis.moves import RunResult as MovesResult
from ingest import pipeline
from ingest.pipeline import RunStats
from tests.support import truncate_projection
```

2. `env` fixture 在 `monkeypatch.setattr(cli.analysis_inseason, "run", fake_inseason)` 之後、`return calls` 之前加：

```python
    calls["moves"] = []

    def fake_moves(conn, season, params_path, rosters_path, league_path):
        calls["moves"].append((season, len(calls["inseason"])))
        if calls.get("moves_raise"):
            raise calls["moves_raise"]
        return calls.get("moves_result", MovesResult(False, "skipped: test"))

    monkeypatch.setattr(cli.analysis_moves, "run", fake_moves)
```

3. 既有 `test_update_skips_inseason_when_dbt_test_fails` 最後加一行：

```python
    assert env["moves"] == []
```

既有 `test_backfill_does_not_run_inseason` 最後加一行：

```python
    assert env["moves"] == []
```

4. 檔案最後加：

```python
def test_update_writes_moves_after_inseason(env, conn, monkeypatch):
    env["moves_result"] = MovesResult(True, "wrote moves run 5 for season 2027 from A 季前預測（2027 季）: E = 6.10")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({"espn_news": 1}, []))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0, result.output
    assert len(env["moves"]) == 1 and env["moves"][0][1] == 1  # 季中快照已先執行
    assert last_run(conn)[2:4] == ("success", {"espn_news": 1, "moves_run": 1})
    assert last_run(conn)[1]["moves"].startswith("wrote moves run 5")
    assert "moves: wrote moves run 5" in result.output
    assert env["backup"] == 1


def test_update_skipped_moves_is_success(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0
    assert "moves: skipped: test" in result.output
    assert last_run(conn)[2] == "success"
    assert last_run(conn)[1]["moves"] == "skipped: test"
    assert "moves_run" not in last_run(conn)[3]


def test_update_moves_failure_is_partial_and_still_backs_up(env, conn, monkeypatch):
    env["moves_raise"] = LeagueError("expected 12 teams, got 11")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    args, status, counts, errors = last_run(conn)[1:5]
    assert status == "partial" and "moves_run" not in counts and "moves" not in args
    assert errors[0]["table"] == "moves" and "12 teams" in errors[0]["error"]
    assert args["inseason"] == "skipped: test"
    assert env["backup"] == 1


def test_update_runs_moves_after_inseason_failure(env, conn, monkeypatch):
    env["inseason_raise"] = RuntimeError("boom")
    env["moves_result"] = MovesResult(True, "wrote moves run 6 for season 2027 from A 季前預測（2027 季）: E = 6.10")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    args, status, counts, errors = last_run(conn)[1:5]
    assert status == "partial" and [e["table"] for e in errors] == ["inseason"]
    assert counts == {"moves_run": 1} and args["moves"].startswith("wrote moves run 6")
    assert env["backup"] == 1


def test_update_moves_failure_keeps_inseason_snapshot(env, conn, monkeypatch):
    truncate_projection(conn)

    def writing_inseason(c, season, as_of, params_path, adjustments_path):
        env["inseason"].append((season, as_of))
        c.execute("INSERT INTO projection.player_prior (season, player_id, key, value, params_hash) "
                  "VALUES (2027, 'x', 'minutes', 1, 'h')")
        return RunResult(True, "wrote 1 players", 1)

    monkeypatch.setattr(cli.analysis_inseason, "run", writing_inseason)
    env["moves_raise"] = RuntimeError("moves boom")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    runner.invoke(cli.app, ["update"])
    assert conn.execute("SELECT count(*) FROM projection.player_prior").fetchone() == (1,)
    assert last_run(conn)[2] == "partial"
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_cli.py -v`
Expected: FAIL（`AttributeError: module 'ingest.cli' has no attribute 'analysis_moves'`，所有使用 `env` 的測試都會在 fixture 失敗）。

- [ ] **Step 3: 實作**

`ingest/cli.py`：

1. import 改成：

```python
from analysis import inseason as analysis_inseason
from analysis import moves as analysis_moves
from analysis.cli import INSEASON_ADJUSTMENTS_PATH, LEAGUE_PATH, PARAMS_PATH, ROSTERS_PATH
```

2. `update` 換成：

```python
@app.command()
def update() -> None:
    """每日更新：賽程、summary、名單、傷病、新聞 → dbt → 季中快照 → waiver 與交易建議 → 備份。"""
    today = pipeline.today_et()
    code = _run("update", {"today": today.isoformat()}, lambda conn, client: pipeline.update(conn, client, today),
                backup=True, after_dbt=lambda conn, stats: _after_dbt(conn, stats, today))
    raise typer.Exit(code)
```

3. 在 `_update_inseason` 之前加 `_after_dbt`，之後加 `_update_moves`：

```python
def _after_dbt(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """dbt 後依序產生季中快照與 waiver／交易建議，兩步各自隔離錯誤；季中快照略過或失敗仍會重算建議
    （web spec 2026-10-03-inseason-moves-web-design §3.2）。回傳是否有任一步失敗。"""
    inseason_failed = _update_inseason(conn, stats, today)
    moves_failed = _update_moves(conn, stats, today)
    return inseason_failed or moves_failed
```

```python
def _update_moves(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """重算 waiver 與交易建議並寫入 projection.moves_*（不產 markdown 報告）。回傳是否失敗；失敗不阻擋備份。"""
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
        stats.counts["moves_run"] = 1
    return False
```

`README.md`：

- 把

```
| `venv/bin/nba update` | 每日更新：賽程、summary、名單、傷病、新聞 → dbt → 季中快照（例行賽期間）→ 備份 |
```

改成

```
| `venv/bin/nba update` | 每日更新：賽程、summary、名單、傷病、新聞 → dbt → 季中快照（例行賽期間）→ waiver 與交易建議（寫入資料庫）→ 備份 |
```

- 把

```
每次執行都記錄在 `raw.ingest_run`；結束碼非 0 代表 `partial` 或 `failed`，錯誤明細在該表的 `errors` 欄位。`nba update` 的季中快照結果（寫入或略過的原因）記在 `args.inseason`。
```

改成

```
每次執行都記錄在 `raw.ingest_run`；結束碼非 0 代表 `partial` 或 `failed`，錯誤明細在該表的 `errors` 欄位。`nba update` 的季中快照結果（寫入或略過的原因）記在 `args.inseason`；waiver 與交易建議的結果記在 `args.moves`，寫入時 `counts.moves_run` 為 1。`league/rosters.csv`、`league/league.json`、`params.json` 的 `moves` 區塊或該季預測不存在時略過建議，不算錯誤；季中快照略過或失敗時仍會重算建議（沒有快照就用季前預測）。
```

- `nba-analysis moves` 那一列（Task 2 改過的版本）整列換成：

```
| `venv/bin/nba-analysis moves --season 2027` | 依 `league/rosters.csv` 產出 waiver 與交易建議，寫到 `reports/moves_YYYY-MM-DD.md`，同一份結果新增一組到 `projection.moves_run`／`moves_waiver`／`moves_trade`／`moves_missing`（舊結果保留）；交易分兩張表：全部交易（每個對象、收到組合只留最佳一筆）與金額差 ≤ +$5 的接近等值交易；`nba update` 會自動執行（只寫資料庫，不產報告） |
```

`docs/superpowers/specs/2026-10-03-waiver-trade-design.md` §2，把

```
| 執行方式 | 手動指令，不接進 `nba update` |
```

改成

```
| 執行方式 | 手動指令；2026-10-03 起 `nba update` 也會在季中快照後自動執行（只寫資料庫，見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md` §3.2） |
```

`docs/superpowers/specs/2026-10-03-inseason-update-design.md` §8，在「失敗：錯誤寫入 `raw.ingest_run.errors`，狀態為 `partial`，不阻擋備份。」那一行之後加：

```
- 季中快照之後，`nba update` 另呼叫 `analysis.moves.run`（C 的 waiver 與交易建議，2026-10-03 追加，見 `nba-fantasy-web/docs/superpowers/specs/2026-10-03-inseason-moves-web-design.md` §3.2）；季中快照略過或失敗都不影響這一步，結果記在 `args.moves`。
```

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_cli.py -v`
Expected: 全部 PASS。

接著跑完整測試（一次只跑一個 pytest）：

Run: `venv/bin/pytest`
Expected: 全部 PASS。

- [ ] **Step 5: Commit**

```bash
git add ingest/cli.py tests/test_cli.py README.md docs/superpowers/specs/2026-10-03-waiver-trade-design.md \
        docs/superpowers/specs/2026-10-03-inseason-update-design.md
git commit -m "feat(update): recompute moves after the in-season snapshot" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## 實作後由使用者執行（不屬於任何 task）

- merge 後在 dev DB 套用 migration：`venv/bin/nba db up`。
- 之後可手動 `venv/bin/nba-analysis moves --season 2027` 驗證 `projection.moves_run` 有一筆新紀錄，再交給 API repo 實作 `GET /api/moves`（API 取最新一筆時建議 `ORDER BY run_at DESC, id DESC`）。
