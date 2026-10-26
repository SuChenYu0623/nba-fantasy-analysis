# 換人試算（analysis）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每次 matchup 執行時存下試算要用的輸入，並提供 `analysis.swap.swap_options()` 讓 API 即時試算「丟 A、簽每位 FA」的本週結果。

**Architecture:**
- migration `0010` 讓 `matchup_run` 多存三個值，並新增 `matchup_out`；`weekly.run` 在同一個 transaction 寫入。
- 從 `weekly.run` 抽出共用的輸入組裝函式 `load_inputs`，`weekly.run` 和 `swap_options` 都走這條路徑。
- `swap_options` 讀最新一次 matchup 執行，重建 `WeekInputs`，再用 `recommend()` 算基準和每位 FA 換入後的結果。只讀資料庫，不寫入。

**Tech Stack:** Python 3.12、psycopg 3、pandas、numpy、Alembic、pytest

**Spec:** `docs/superpowers/specs/2026-10-26-swap-simulator-design.md`

## Global Constraints

- 分支：`feat/swap-simulator`（已存在，spec 已 commit）。
- commit message、code comment、docstring 用繁體中文（台灣用語），技術術語保持原文。commit 結尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。
- 不新增依賴套件。
- 改 code 的同一個 commit 內同步更新 README 等所有描述失真的文件。
- 不要對開發資料庫執行 migration 或任何會寫入的指令；測試用 `PG_TEST_DB`（`tests/conftest.py` 已處理）。
- 測試指令：`venv/bin/python -m pytest -q`
- 不改 `streams()`、moves 的任何演算法（spec §5.3）。

## Review Focus

1. 簽入的 FA 在 as_of 當天以前（含當天）已有實際數據 → 不計入我方；被丟的人在 as_of 當天以前的數據與 as_of 當天的預測照算（spec §3.3）。`test_swapped_plan_keeps_days_through_as_of`
2. 試算的基準 W 必須等於同一次執行寫入的 `matchup_team.win_prob_week`（資料沒變時）。`test_baseline_matches_stored_run`
3. matchup 執行後 ESPN 傷況或手動檔變了 → 試算仍用 `matchup_out` 存下的復出日。`test_uses_stored_out_until`
4. 0010 之前的舊執行（`week_spread IS NULL`）→ `SwapNotFound`，訊息要求重跑 matchup；`projection_as_of IS NULL` 但 `week_spread` 有值的是 A 季前預測的正常執行，不能誤判為舊執行。`test_old_run_rejected`、`test_preseason_run_is_not_old`
5. 季中快照：試算讀 `projection_as_of` 那一天的快照，之後新增的快照不影響。`test_read_snapshot_reads_given_day`

---

### Task 1: 存下試算輸入（migration 0010、`write_matchup`、`weekly.run`）

**Files:**
- Create: `migrations/versions/0010_matchup_swap_inputs.py`
- Modify: `analysis/weekly.py`（`Matchup`、`write_matchup`、`run`）
- Modify: `tests/support.py`（`truncate_projection` 加 `projection.matchup_out`）
- Test: `tests/test_migrations.py`、`tests/test_analysis_weekly_store.py`、`tests/test_analysis_weekly_run.py`
- Docs: `README.md`（migration 清單與 matchup 結果表說明）

**Interfaces:**
- Produces:
  - DB：`projection.matchup_run` 新增 `week_spread double precision NULL`、`method text NULL`、`projection_as_of date NULL`。
  - DB：新表 `projection.matchup_out (run_id bigint NOT NULL REFERENCES projection.matchup_run(id) ON DELETE CASCADE, player_id text NOT NULL, return_date date NOT NULL, PRIMARY KEY (run_id, player_id))`。
  - `weekly.Matchup` 新增欄位，依序接在 `teams` 之後：`week_spread: float`、`method: str`、`projection_as_of: date | None`、`out_until: dict[str, date]`。
  - `write_matchup` 寫入上述三欄，並把 `out_until` 每一筆寫進 `matchup_out`。
  - `weekly.run`：
    - `week_spread` 取 `load_week_spread`。
    - `method` 取 `load_moves_params`。
    - `projection_as_of` 取 `load_projection` 回傳的快照日，A 季前預測為 None。
    - `out_until` 取 `inp.out_until`。

- [ ] **Step 1: 寫失敗的測試**
  - `test_migrations.py`：
    - 更新既有的 matchup 欄位清單斷言：`matchup_run` 加三欄（皆 `YES`），並加上 `matchup_out` 三欄（皆 `NO`）。
    - 新增 `test_0010_old_runs_have_null_swap_inputs`：降版到 `0009` 後插入一筆 `matchup_run`，再升版，斷言三個新欄位都是 NULL。
  - `test_analysis_weekly_store.py`：
    - `sample()` 的 `Matchup(...)` 補上 `2.5, "g", date(2026, 11, 1), {"a1": date(2026, 11, 5)}`。
    - `test_write_matchup_inserts_one_run` 斷言 `(week_spread, method, projection_as_of) == (2.5, "g", date(2026, 11, 1))`，且 `matchup_out` 有 `[("a1", date(2026, 11, 5))]`。
  - `test_analysis_weekly_run.py`：
    - `test_run_writes_all_teams` 斷言 `(week_spread, method, projection_as_of) == (1.0, "g", None)`，且 `matchup_out` 為空。
    - `test_espn_out_all_week_free_agent_not_streamed` 另外斷言 `matchup_out` 有 f1 及其復出日。

- [ ] **Step 2: 跑測試確認失敗**

  Run: `venv/bin/python -m pytest -q tests/test_migrations.py tests/test_analysis_weekly_store.py tests/test_analysis_weekly_run.py`

  Expected: FAIL

- [ ] **Step 3: 實作**
  - migration 寫法比照 `0009`；`downgrade` 刪表、刪三欄。
  - `write_matchup` 在既有的 transaction 內寫入。
  - README：在 migration 與 matchup 結果表的段落加上 `0010` 的說明。

- [ ] **Step 4: 跑全部測試**

  Run: `venv/bin/python -m pytest -q`

  Expected: PASS

- [ ] **Step 5: Commit**

  `feat: matchup 執行時存下換人試算需要的參數、預測快照日與傷停復出日`

---

### Task 2: 共用輸入組裝與 `swap_options`

**Files:**
- Create: `analysis/swap.py`
- Modify: `analysis/weekly.py`（抽出 `load_inputs`，`run` 改用它）
- Modify: `analysis/store.py`（新增 `read_snapshot`，`read_latest_snapshot` 改用它）
- Modify: `analysis/league.py`（新增 `read_league`）
- Test: `tests/test_analysis_swap.py`（新檔）、`tests/test_analysis_store.py`、`tests/test_analysis_league.py`
- Docs: `README.md`（新增「換人試算」段落：用途、只讀資料庫、以最新 matchup 執行為基準；名單與逐場數據讀當下資料，那次執行之後手動更新過時，基準可能與對戰頁不同，見 spec §3.4）

**Interfaces:**
- Consumes：Task 1 的 DB 欄位與 `matchup_out`。
- Produces：
  - `store.read_snapshot(conn, season: int, as_of: date) -> tuple[pd.DataFrame, pd.DataFrame]`：指定日的 `(inseason_projection, inseason_value)`，沒有資料時兩個空表，欄位與 `read_latest_snapshot` 相同。
  - `league.read_league(conn) -> League`：
    - 從 `league.roster` 依 `roster_order` 讀出。
    - `my_team` 取 `is_mine` 為 true 的隊。
    - 表為空時拋 `LeagueError`。
  - `weekly.load_inputs(conn, season: int, week: LeagueWeek, as_of: date, league: League, opponents: dict[str, str], proj: pd.DataFrame, values: pd.DataFrame, adjustments: pd.DataFrame, variance_scale: float, week_spread: float) -> WeekInputs`：
    - 把 `weekly.run` 裡讀 players、player_weeks、schedule、games、played 並呼叫 `build_inputs` 的那一段原樣搬過來。
    - 一律透過 `weekly.wh` 呼叫，既有測試的 monkeypatch 才會生效。
  - `swap.swapped_plan(inp: WeekInputs, ids: list[str], base: dict[date, dict[str, str]], theirs: Totals, drop: str, add: str) -> dict[date, dict[str, str]]`：
    - as_of 當天以前（含當天）的日子沿用 `base`。
    - as_of 之後的日子以新名單（`ids` 去掉 `drop`、加上 `add`）依價值重排。
    - 最後交給 `recommend(inp, new_ids, start, theirs)`。
  - `swap.SwapOption`（frozen dataclass）：`add: str`、`add_games: int`、`win_prob: float`、`expected_wins: float`、`win_probs: tuple[float, ...]`（依 `CATEGORIES` 順序）。
  - `swap.SwapResult`（frozen dataclass）：
    - `season: int`、`week: int`、`week_start: date`、`week_end: date`、`as_of: date`
    - `team: str`、`opponent: str`、`drop: str`
    - `win_prob: float`、`expected_wins: float`、`win_probs: tuple[float, ...]`
    - `options: list[SwapOption]`：依 `(win_prob, expected_wins)` 由大到小排序。
  - `swap.SwapNotFound(LookupError)`、`swap.SwapInvalid(ValueError)`。
  - `swap.swap_options(conn, drop: str, team: str | None = None, season: int | None = None) -> SwapResult`：
    - `season` 省略時取 `matchup_run` 最新的季。
    - `team` 省略時取該次執行的 `my_team`。

- [ ] **Step 1: 寫失敗的測試**

  `tests/test_analysis_swap.py` 沿用 `tests/test_analysis_weekly_run.py` 的 `env` fixture 和 `run` helper，用 import 引入：
  - `test_baseline_matches_stored_run`：先 `run(env)`，再呼叫 `swap_options(conn, "p00")`。斷言：
    - `team == "T00"`、`opponent == "T01"`；
    - `win_prob == pytest.approx(該 run 的 T00 win_prob_week)`；
    - `[o.add for o in options]` 等於 `["f2", "f1"]`。f1、f2 都是 FA，f2 的數據較好，所以排前面。
  - `test_option_values`：f2 的 `add_games == 4`，`win_prob > result.win_prob`，`len(win_probs) == len(CATEGORIES)`。
  - `test_swapped_plan_keeps_days_through_as_of`：
    - 用 `load_inputs` 建出 `inp`，並讓 f2 在 `WEEK1[0]` 有實際數據（把 games 的 monkeypatch 改成含 f2 的一場）。
    - 呼叫 `swapped_plan(..., drop="p00", add="f2")`。
    - 斷言 `WEEK1[0..2]`（含 as_of）的陣容等於 base，且不含 f2。
    - 斷言 as_of 之後的日子含 f2、不含 p00。
  - `test_uses_stored_out_until`：
    - 先用「f1 OUT 至 2026-11-30」的 ESPN 傷況 `run(env)`。
    - 再把 `load_injuries` monkeypatch 成空表，呼叫 `swap_options`。
    - 斷言 f1 不在 options。
  - `test_unplayed_free_agent_excluded`：`load_played` 回傳 `set(ROSTERED) | {"f1"}` 時，options 只有 f1。
  - `test_old_run_rejected`：`run(env)` 後把 `week_spread` UPDATE 成 NULL，`swap_options` 拋 `SwapNotFound`，訊息含 `nba-analysis matchup --season 2027`。
  - `test_preseason_run_is_not_old`：env 用 A 季前預測，`projection_as_of` 為 NULL，`swap_options` 照常回傳。
  - `test_errors`：各情境拋出的例外如下。
    - 沒有任何執行 → `SwapNotFound`
    - `team="nope"` → `SwapNotFound`
    - 把 T00 的 `matchup_team.opponent` UPDATE 成 NULL → `SwapNotFound`
    - `drop="p01"`（T01 的人）→ `SwapInvalid`
    - 把 `league.roster` 中 p00 的 slot UPDATE 成 `IL` 後 `drop="p00"` → `SwapInvalid`

  `tests/test_analysis_store.py`：
  - `test_read_snapshot_reads_given_day`：寫入兩天的季中快照，讀較早那天，得到較早那天的資料。
  - 讀不存在的日子，得到兩個空表。

  `tests/test_analysis_league.py`：
  - `test_read_league_from_roster_table`：先 `write_roster` 再 `read_league`，`my_team`、`rosters`（`ROSTER_COLUMNS`、順序）都一致。
  - 表為空時拋 `LeagueError`。

- [ ] **Step 2: 跑測試確認失敗**

  Run: `venv/bin/python -m pytest -q tests/test_analysis_swap.py tests/test_analysis_store.py tests/test_analysis_league.py`

  Expected: FAIL

- [ ] **Step 3: 實作**
  - `swap_options` 的流程：
    1. 讀最新的 `matchup_run`。同一季取 `run_at` 最新者，同時間取 `id` 最大，跟 API 的 `latest_matchup_run` 一致。
    2. `week_spread IS NULL` → `SwapNotFound`。
    3. 從 `matchup_team` 讀 opponents，從 `matchup_out` 讀復出日，組成跟 `merge_injuries` 輸出同形狀的 `adjustments`：index 為 `player_id`，欄位 `return_date`。
    4. 預測：
       - `projection_as_of` 不為 NULL → `read_snapshot`；結果為空時拋 `SwapNotFound`，請使用者重跑 matchup。
       - 為 NULL → `read_projection` 加上 `read_values(method)`。
    5. 依序呼叫 `read_league`、`load_inputs`。
    6. 檢查 team、opponent、drop。
    7. 基準為 `recommend(inp, ids, base[team], theirs)`，其中 `base`、`theirs` 的算法跟 `weekly.compute` / `team_week` 相同。
    8. 對每位「as_of 之後有可上場場次」的 FA 呼叫 `swapped_plan`，用 `objective`、`category_probs` 取得 W、E 和各類勝率。
  - 錯誤訊息（英文，跟既有 `RunResult` 一致）：
    - `no matchup for season {s}; run nba-analysis matchup --season {s}`
    - `matchup run {id} has no swap inputs; run nba-analysis matchup --season {s}`
    - `team {t} not found`
    - `team {t} has no opponent in week {w}`
    - `{drop} is not an active (non-IL) player of team {t}`
  - `_candidates`、`_totals` 可以直接從 `weekly` import。不要因此改名，也不要另外複製一份。

- [ ] **Step 4: 跑全部測試**

  Run: `venv/bin/python -m pytest -q`

  Expected: PASS，既有的 `weekly.run` 測試全數不變。

- [ ] **Step 5: Commit**

  `feat: 新增 swap_options，以最新 matchup 執行為基準即時試算換人後的本週勝率`

---

### 完成後（controller 處理，不交給 implementer）

在開發 DB 上驗證「基準 W ＝ 對戰頁的本週勝率」，需要先跑 migration 和 matchup，這兩件都會寫入開發 DB，必須請使用者自己執行：

```
venv/bin/nba db up
venv/bin/nba-analysis matchup --season 2027
```

使用者跑完後，controller 用唯讀腳本呼叫 `swap_options(conn, drop=<IU 信徒某位球員>)`，確認 `win_prob` 等於對戰頁的本週勝率，並記錄耗時。
