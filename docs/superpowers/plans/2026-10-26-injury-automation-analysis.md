# 傷病自動化（analysis）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ESPN 傷況（復出日）自動進入季中快照與每週對戰；本季沒上場的球員不出現在 FA 推薦和交易收到的球員中。

**Architecture:**
- dbt 把 `details.returnDate`、`details.fantasyStatus` 取進 `stg_injuries`，新增 `mart.fct_player_injury` 存放所有快照。
- analysis 讀 `snapshot_date ≤ as_of` 的最新快照，跟手動檔逐欄合併，取代三個呼叫點原本的 `active_adjustments(...)` 結果；下游的 `resume`、`out_until` 邏輯不變。
- 「本季有上場」集合從 `mart.fct_player_game` 讀出，用來過濾 `free_agents` 和交易的 `get` 候選。

**Tech Stack:** Python 3、pandas、psycopg、dbt-postgres、pytest

**Spec:** `docs/superpowers/specs/2026-10-26-injury-automation-design.md`

## Global Constraints

- 分支：在既有分支 `chore/injury-automation-spec` 上 commit。全部完成後由使用者決定 merge。
- commit message、code comment 用繁體中文（台灣用語），技術術語保持原文。commit 結尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。
- 不新增依賴套件。
- 不改 `projection.*` 任何表的 schema，也不新增 migration。
- `fantasy_status` 的值域為 `OUT`、`GTD`、`OFS`。`accepted_values` 測試設 `severity: warn`。
- 手動檔與 ESPN 逐欄合併：
  - `return_date` 手動檔有填就用手動的，否則用 ESPN 的。
  - `minutes` 只來自手動檔。
- ESPN 帶進來的列不擴大 `inseason.run` 的 `pool`，只聯集手動檔的球員。
- 「本季有上場」＝ 該季 `game_date_et < as_of` 至少一場 `minutes > 0`。集合為空時（季初）不套用過濾。
- 改 code 的同一個 commit 內，同步更新所有描述失真的文件（至少 `README.md` 的季中調整檔說明）。
- 測試指令：`venv/bin/python -m pytest -q`（DB 測試需要 docker compose 的 db 在執行）。

## Review Focus

1. 手動列只填 `minutes`、`return_date` 空白，而 ESPN 有復出日 → 必須用 ESPN 的日期（Task 2 `test_merge_manual_minutes_keeps_espn_return`）。
2. ESPN 的球員不在 `dim_player` → 略過，不報錯（Task 2 `test_merge_drops_unknown_players`）。
3. `as_of` 早於所有快照 → `load_injuries` 回傳空表，run 照常完成（Task 2 `test_load_injuries_before_first_snapshot_is_empty`）。
4. 季初沒有任何已完賽比賽 → FA 不被過濾（Task 4 `test_build_state_without_played_keeps_all_free_agents`）。
5. 交易對象沒上場 → 不能出現在 `get`，但仍能當對方的 `opp_drop`（Task 4 `test_unplayed_opponent_not_in_get_but_droppable`）。

---

### Task 1: dbt 取出復出日與 fantasy 狀態，新增 `mart.fct_player_injury`

**Files:**
- Modify: `warehouse/models/staging/stg_injuries.sql`、`warehouse/models/staging/_staging.yml`
- Create: `warehouse/models/mart/fct_player_injury.sql`
- Modify: `warehouse/models/mart/_mart.yml`
- Test: `tests/test_staging_snapshots.py`、`tests/test_mart.py`
- Docs: `README.md`（資料表說明處加上 `mart.fct_player_injury`）

**Interfaces:**
- Produces:
  - `staging.stg_injuries` 新增欄位 `return_date date`、`fantasy_status text`。
  - `mart.fct_player_injury(snapshot_date date, player_id text, fantasy_status text, return_date date, short_comment text)`，每個 `(snapshot_date, player_id)` 一列。

- [ ] **Step 1: 寫失敗的測試**

  在 `tests/test_staging_snapshots.py` 加 `test_injuries_return_date_and_fantasy_status`：
  - 載入 `injuries.json`，跑 staging。
  - 對第一筆 entry，斷言 `return_date == date(2027, 7, 1)`、`fantasy_status == "OFS"`。這筆 fixture 的 `details` 是 `returnDate: "2027-07-01"`，`fantasyStatus.abbreviation: "OFS"`。
  - 再複製 fixture，把一筆的 `details` 整個刪掉後載入，斷言該球員兩欄皆為 NULL，且 dbt build 成功。

  在 `tests/test_mart.py` 新增 `test_player_injury_keeps_every_snapshot`，用自己的 fixture，不要動 module 共用的 `wh`：
  - 載入兩個不同日期的 injuries 快照。用 `insert_snapshot` 後 `UPDATE raw.espn_injuries SET fetched_at = ...`，讓兩份落在不同的美東日期。
  - 跑 `dbt build --select +fct_player_injury`。
  - 斷言 `SELECT count(DISTINCT snapshot_date) FROM mart.fct_player_injury` = 2，且欄位齊全。

- [ ] **Step 2: 跑測試確認失敗**

  Run: `venv/bin/python -m pytest -q tests/test_staging_snapshots.py tests/test_mart.py -k "injur"`

  Expected: FAIL（欄位或 relation 不存在）

- [ ] **Step 3: 實作**
  - `stg_injuries.sql` 的 `parsed` 加：
    - `(injury->'details'->>'returnDate')::date as return_date`
    - `injury->'details'->'fantasyStatus'->>'abbreviation' as fantasy_status`
  - `fct_player_injury.sql`：從 `stg_injuries` 選出上述五欄。
  - `_mart.yml`：
    - `unique` on `snapshot_date || '-' || player_id`（寫法同 `_staging.yml` 的 `stg_injuries`）
    - `snapshot_date`、`player_id` 為 `not_null`
    - `fantasy_status` 為 `accepted_values: [OUT, GTD, OFS]`，加 `config: {severity: warn}`

- [ ] **Step 4: 跑測試確認通過**

  Run: 同 Step 2，接著跑 `venv/bin/python -m pytest -q`

  Expected: PASS

- [ ] **Step 5: Commit**

  `feat: dbt 取出 ESPN 傷況復出日與 fantasy 狀態，新增 mart.fct_player_injury`

---

### Task 2: 讀取 ESPN 傷況並與手動檔合併

**Files:**
- Modify: `analysis/data.py`、`analysis/inseason_adjustments.py`
- Test: `tests/test_analysis_inseason_adjustments.py`、`tests/test_analysis_data.py`

**Interfaces:**
- Consumes: Task 1 的 `mart.fct_player_injury`
- Produces:
  - `data.load_injuries(conn, as_of: date) -> pd.DataFrame`
    - 欄位：`player_id, fantasy_status, return_date`。
    - 取 `snapshot_date ≤ as_of` 的最新一個 `snapshot_date` 的所有列；沒有就回傳有這三欄的空表。
    - `return_date` 為 `datetime.date` 或 None。
  - `inseason_adjustments.merge_injuries(manual: pd.DataFrame, injuries: pd.DataFrame, known: set[str]) -> pd.DataFrame`
    - `manual` 是 `active_adjustments` 的輸出（index `player_id`，欄位 `return_date`、`minutes`）。
    - 回傳同形狀的表，index 為兩者的聯集，排除不在 `known` 的 ESPN 球員。
    - 每位球員：
      - `return_date` ＝ 手動值（非 None 時）否則 ESPN 值。
      - `minutes` ＝ 手動值，沒有就是 NaN。
    - `return_date` 欄維持 object dtype，值為 date 或 None（同 `load_inseason_adjustments` 的處理）。

- [ ] **Step 1: 寫失敗的測試**

  `tests/test_analysis_inseason_adjustments.py` 用手刻的 DataFrame：
  - `test_merge_espn_only_player_gets_return_date`：ESPN 的 `p1` 復出日 2026-11-09，手動檔空 → `p1` 的 `return_date == date(2026, 11, 9)`，`minutes` 為 NaN。
  - `test_merge_manual_return_date_wins`：兩邊都有 `p1`，手動 2026-11-02、ESPN 2026-11-09 → 2026-11-02。
  - `test_merge_manual_minutes_keeps_espn_return`：手動 `p1` 只有 `minutes=20`、`return_date=None`，ESPN 2026-11-09 → 結果 `return_date == date(2026, 11, 9)`、`minutes == 20`。
  - `test_merge_drops_unknown_players`：ESPN 有 `ghost`，`known` 不含 → 結果不含 `ghost`。
  - `test_merge_null_espn_return_date`：ESPN `p1` 的 `return_date=None` → 結果中 `p1` 的 `return_date is None`。

  `tests/test_analysis_data.py`（沿用該檔連 DB 的寫法；mart 表由 dbt 建好，直接 INSERT 測試列；若該檔沒有 mart 寫入的前例，改在 `tests/test_mart.py` 用 dbt 建好的表測試）：
  - `test_load_injuries_uses_latest_snapshot_not_after_as_of`：快照 10/24、10/26，`as_of=10/25` → 只回 10/24 的列。
  - `test_load_injuries_before_first_snapshot_is_empty`：`as_of` 早於所有快照 → 空表，欄位為三欄。

- [ ] **Step 2: 跑測試確認失敗**

  Run: `venv/bin/python -m pytest -q tests/test_analysis_inseason_adjustments.py tests/test_analysis_data.py -k "merge or injuries"`

  Expected: FAIL（ImportError）

- [ ] **Step 3: 實作 `load_injuries` 與 `merge_injuries`**

  SQL 用 `WHERE snapshot_date = (SELECT max(snapshot_date) FROM mart.fct_player_injury WHERE snapshot_date <= %s)`。`_frame` 目前不收參數，加一個可選的 `params: tuple = ()` 參數。

- [ ] **Step 4: 跑測試確認通過**

  Run: 同 Step 2，再跑完整 `venv/bin/python -m pytest -q`

  Expected: PASS

- [ ] **Step 5: Commit**

  `feat: 讀取 ESPN 傷況並與季中調整檔逐欄合併`

---

### Task 3: 季中快照與每週對戰改用合併後的傷況

**Files:**
- Modify:
  - `analysis/inseason.py`（`run()`，約 199–203 行）
  - `analysis/weekly.py`（`run()`，約 486 行）
- Test: `tests/test_analysis_inseason_run.py`、`tests/test_analysis_weekly_run.py`
- Docs:
  - `README.md` 的季中調整檔段落：說明 ESPN 傷況自動套用、手動檔逐欄優先、怎麼用手動檔推翻 ESPN（`return_date` 填 ≤ 當天）。
  - `analysis/inseason_adjustments.py` 模組 docstring。

**Interfaces:**
- Consumes: Task 2 的 `data.load_injuries`、`inseason_adjustments.merge_injuries`
- Produces: 無新介面。兩個 `run()` 簽名不變。

- [ ] **Step 1: 寫失敗的測試**

  兩個 run 測試的 `env` fixture 都加上 `monkeypatch.setattr(<module>.wh, "load_injuries", ...)`。預設回傳空表；個別測試覆寫。

  - `test_inseason_run.py::test_espn_return_date_reduces_remaining_games`：ESPN 傷兵的復出日晚於 `as_of` → 寫出的快照中，該球員的剩餘場次（`games` 或同義欄）少於沒受傷的版本。
  - `test_inseason_run.py::test_espn_injured_player_not_on_roster_is_not_added`：ESPN 傷兵不在 `on_current_roster` 也不在手動檔 → 不出現在寫出的快照。
  - `test_weekly_run.py::test_espn_out_all_week_free_agent_not_streamed`：一位 FA 的 ESPN 復出日在本週結束之後 → 不出現在 `projection.matchup_stream`。

- [ ] **Step 2: 跑測試確認失敗**

  Run: `venv/bin/python -m pytest -q tests/test_analysis_inseason_run.py tests/test_analysis_weekly_run.py`

  Expected: 新測試 FAIL

- [ ] **Step 3: 實作**
  - 兩個 `run()` 都改成：
    ```
    manual = active_adjustments(load_inseason_adjustments(path, known), season, as_of)
    adjustments = merge_injuries(manual, wh.load_injuries(conn, as_of), known)
    ```
    其中 `known` 為 `set(players["player_id"])`。
  - `inseason.run` 的 `pool` 改為 `set(roster["player_id"]) | set(manual.index)`。

- [ ] **Step 4: 跑測試確認通過**

  Run: `venv/bin/python -m pytest -q`

  Expected: PASS

- [ ] **Step 5: Commit**

  `feat: 季中快照與每週對戰自動套用 ESPN 傷況復出日`

---

### Task 4: 本季沒上場的球員不推薦

**Files:**
- Modify:
  - `analysis/data.py`
  - `analysis/moves.py`（`LeagueState`、`build_state`、`load_state`、`_trade_pool`）
  - `analysis/weekly.py`（`build_inputs`、`run`）
- Test: `tests/test_analysis_data.py`、`tests/test_analysis_moves_state.py`、`tests/test_analysis_moves_search.py`、`tests/test_analysis_weekly.py`
- Docs: `README.md` 中描述 waiver／streaming 候選的段落（若有）。

**Interfaces:**
- Produces:
  - `data.load_played(conn, season: int, before: date) -> set[str]`：該季 `game_date_et < before` 且 `minutes > 0` 的 `player_id`。
  - `moves.LeagueState` 新增欄位 `played: frozenset[str] | None = None`，放在現有預設欄位 `as_of` 之後。None 或空集合表示不過濾。
  - `moves.build_state(..., as_of: date | None = None, played: set[str] | None = None)`：`free_agents` 額外排除不在 `played` 的人（僅在 `played` 非空時）。
  - `weekly.build_inputs(..., played: set[str] | None = None)`，加在最後的關鍵字參數：`free_agents` 同樣過濾。
- 呼叫端：
  - `moves.load_state` 在 `as_of` 不為 None 時，傳 `wh.load_played(conn, season, as_of)`；為 None（A 季前預測）時傳 None。
  - `weekly.run` 傳 `wh.load_played(conn, season, as_of)`。
  - `backtest_moves` 等其他呼叫端不傳，行為不變。

- [ ] **Step 1: 寫失敗的測試**
  - `test_analysis_moves_state.py::test_build_state_drops_unplayed_free_agents`：`f1` 在 played、`f2` 不在 → `free_agents == ["f1"]`。
  - `test_analysis_moves_state.py::test_build_state_without_played_keeps_all_free_agents`：`played=set()` 與 `played=None` 都保留 `f1`、`f2`。
  - `test_analysis_moves_search.py::test_unplayed_opponent_not_in_get_but_droppable`：對手名單只有 `a`（有上場）與 `u`（未上場），我隊至少 2 人。
    - 斷言結果 `get` 欄沒有任何 tuple 含 `u`。
    - 斷言存在 `give` 長度 2、`get == ("a",)` 的列。這種 2 換 1 交易要成立，對方必須能丟 `u`；如果 `opp_drop` 只從過濾後的名單取，就不會有這種列。
  - `test_analysis_moves_search.py::test_my_unplayed_player_can_be_given`：我隊未上場的球員可出現在 `give`。
  - `test_analysis_weekly.py::test_build_inputs_drops_unplayed_free_agents`：同上的 FA 規則，用 `build_inputs`。
  - `test_analysis_data.py::test_load_played_counts_only_minutes_before_date`：
    - 只有 DNP（minutes 0）的人不算。
    - `before` 當天的比賽不算。
    - 其他季的比賽不算。

- [ ] **Step 2: 跑測試確認失敗**

  Run: `venv/bin/python -m pytest -q tests/test_analysis_moves_state.py tests/test_analysis_moves_search.py tests/test_analysis_weekly.py tests/test_analysis_data.py`

  Expected: 新測試 FAIL

- [ ] **Step 3: 實作**
  - `_trade_pool`：保留 `h`（對方完整名單的列號），另建 `g` ＝ `h` 中 `state.played` 為空或包含者（可收到的人）。`g` 為空時跳過該隊。
    - 1 換 1：`get1=g`。
    - 2 換 1：`get1=g`、`opp_drop` 為「完整 `h` 去掉該 get1」。形狀 `(len(pm), len(g), len(h) − 1)`，可用 `np.array([[x for x in h if x != y] for y in g])` 建出 `(len(g), len(h) − 1)` 的丟人表；`_best(two, len(h) − 1, theirs_e)`。
    - 1 換 2：配對改用 `_pairs(len(g))` 對 `g` 取。
  - `weekly.run` 的 run 測試 env 要 monkeypatch `wh.load_played`。`moves.run` 的測試（`test_analysis_moves_run.py`）若因真的查 DB 而失敗，同樣 monkeypatch。

- [ ] **Step 4: 跑測試確認通過**

  Run: `venv/bin/python -m pytest -q`

  Expected: PASS

- [ ] **Step 5: Commit**

  `feat: 本季沒上場的球員不列入 FA 推薦與交易收到的球員`

---

### Task 5: 實際資料驗證（不 commit 程式碼）

- [ ] **Step 1: 在開發 DB 重建 dbt**

  Run: `venv/bin/python -c "from ingest.dbt import run_dbt; import sys; sys.exit(run_dbt('build', '--select', 'stg_injuries+').returncode)"`

  Expected: 成功；`SELECT count(*) FROM mart.fct_player_injury WHERE snapshot_date = (SELECT max(snapshot_date) FROM mart.fct_player_injury)` 約 84。

- [ ] **Step 2: 用 scratch 腳本重算本週 streaming，不寫入 DB**

  確認 Jalen Williams（ESPN 復出 11/2）、DiVincenzo、Julian Reese 不在本週 streaming 前列，VJ Edgecombe 在 10/28 前不排上場。

  寫入 DB 的 `nba-analysis moves`／`matchup` 由使用者自己執行，這裡不跑。
