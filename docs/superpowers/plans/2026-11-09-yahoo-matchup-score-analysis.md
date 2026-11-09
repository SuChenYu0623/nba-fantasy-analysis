# 當週真實比分與坐板凳建議（analysis）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每日排程抓 Yahoo 對戰頁的當週累計比分，讓我隊這場的「已發生」改用真實數字；模型在 as_of 當天未鎖定時也給建議，並在本週勝率能提高 ≥ 1% 時建議坐板凳。

**Architecture:** 抓取接在 `ingest/yahoo_rosters.py` 同一個 Playwright session 之後，證據（ESPN scoreboard 當下狀態）在抓取當下取得，比分存進新表 `raw.yahoo_matchup_score`。`analysis/weekly.py` 的 `WeekInputs` 多帶「哪些隊用 Yahoo 比分」「哪些隊無建議」「從哪天開始給建議」；`_totals` 對有 Yahoo 比分的隊伍以比分取代 as_of 之前的實際值。坐板凳是 `analysis/lineup.py` 的新函式，由 `recommend` 在 trim 之後呼叫。API 與 web 另寫計畫（本計畫完成、介面定案後）。

**Tech Stack:** Python 3.12、psycopg、alembic、Playwright（系統 Chrome）、pandas／numpy、pytest、`zoneinfo`

**Spec:** `docs/superpowers/specs/2026-11-09-yahoo-matchup-score-design.md`

## Global Constraints

- 坐板凳門檻：當天「允許坐人」的最佳陣容比「能上盡上」的本週勝率高 **≥ 0.01** 才採用（`BENCH_MIN_GAIN = 0.01`）。
- 陣容鎖定：美國 X 日在 `America/Los_Angeles` 的 X 日 00:00 鎖定；不可寫死台北 16:00。
- Yahoo 比分與坐板凳只用在我隊這場（我隊與對手兩個視角）；其他 10 隊照舊。
- 抓不到可用比分 → 我隊這場「不出建議」：不產生本週勝率、類別勝率、先發建議、streaming；換人試算停用。**不可**退回推估值。
- 週的起始日 ≥ as_of 時不需要 Yahoo 比分。
- 比分抓取失敗不擋名單同步、不擋 `nba update`、不改 `daily_update.sh` 的結束碼；錯誤訊息第一行要能單獨看懂。
- 自動 commit 仍只能 `git add league/rosters.csv` + `git commit -m "chore: update rosters.csv (...)"`；比分只寫 DB。
- 不新增依賴套件。新的 URL／設定放 `.env`。
- streaming（`weekly.streams`）的計算口徑不變，不套坐板凳；新簽球員仍從 as_of + 1 起上場。
- code comment、commit message 用繁體中文（台灣用語）；同一個 commit 內更新被改動影響的文件。

## Review Focus

1. **抓取時 as_of 當天已開打、或 as_of − 1 還沒打完** → 必須判失敗，不存比分（Task 4 測試 `test_coverage_rejects_*`）。
2. **晚上手動執行（已過鎖定）** → as_of 當天不給建議、目標週是 as_of + 1 所在的週；週日晚上跑時目標週是下一週且不需要比分（Task 2、Task 7 測試）。
3. **週日 14:30（未鎖定）** → 目標週仍是本週、週日當天要給建議（Task 2 `test_open_from_before_lock_is_as_of`、Task 7 `test_run_targets_week_of_open_day`）。
4. **存了比分但涵蓋日不等於 as_of − 1（舊資料）** → 視為找不到，不出建議（Task 7 `test_stale_score_is_unavailable`）。
5. **換人試算在「無建議」的那天被呼叫** → 拒絕並帶原因，不可用推估值算（Task 8 `test_unavailable_run_rejected`）。

---

## File Structure

| 檔案 | 責任 |
|---|---|
| `analysis/calendar.py` | 新增 `LOCK_TZ`、`open_from(now, as_of)`：第一個還能改陣容的美國日期 |
| `migrations/versions/0011_yahoo_matchup_score.py` | 新表 `raw.yahoo_matchup_score`；`matchup_run.open_from`、`matchup_team.score_run_id`／`unavailable_reason`、`matchup_lineup.bench_gain` |
| `ingest/yahoo_matchup.js` | 在對戰頁解析兩隊名稱、週次與 13 個原始數字 |
| `ingest/yahoo_matchup.py` | 解析結果轉 `ScoreRow`、驗隊名、ESPN 涵蓋檢查、寫 DB、記 `raw.ingest_run` |
| `ingest/yahoo_rosters.py` | `fetch_rosters` 改為同一 session 再開對戰頁；回傳名單、名單頁日期與對戰頁結果 |
| `ingest/cli.py` | `sync-rosters` 多印一行比分結果；`_after_dbt` 傳 `now` 給 `weekly.run` |
| `scripts/daily_update.sh` | 比分失敗行另發通知 |
| `analysis/lineup.py` | 新增 `bench(...)` |
| `analysis/weekly.py` | `WeekInputs` 新欄位、`_totals`／`recommend`／`team_week`／`run`／`write_matchup` 改動 |
| `analysis/data.py` | `load_matchup_score`、`load_score_failure`、`load_roster_date` |
| `analysis/swap.py` | 依存下的 open_from／比分／無建議原因重建輸入；`SwapUnavailable` |
| `README.md`、`docs/superpowers/specs/2026-10-04-weekly-matchup-design.md` | 文件同步 |

---

### Task 1: 實地確認 Yahoo 頁面並存成 fixture

這一步沒有產品 code，產出的是後面解析器要用的 fixture 和事實。

**Files:**
- Create: `tests/fixtures/yahoo_matchup.html`、`tests/fixtures/yahoo_startingrosters_date.html`（只留需要的 DOM 片段即可，移除個人資訊以外照留）

- [ ] **Step 1: 用現有 profile 開頁面**

在 scratchpad 寫一次性腳本：`launch_persistent_context(PROFILE_DIR, channel="chrome", headless=False)`，開 `YAHOO_ROSTERS_URL`，再從名單頁的我隊連結找到對戰頁（Yahoo 的 `.../nba/<league>/matchup?week=<n>&mid1=<teamId>` 或我隊頁面上的 Matchup 連結，以實際為準），`page.content()` 存檔。Yahoo 跳登入就先 `venv/bin/nba sync-rosters --login`。

- [ ] **Step 2: 記錄四個事實，寫在 `ingest/yahoo_matchup.js` 檔頭註解（Task 3 建立）**

1. 對戰頁 URL 的組法，以及要帶哪個 teamId（`yahoo_rosters.js` 回傳的 `teamId`）。
2. 頁面上的週次顯示位置，以及它是否與 `league/weeks.csv` 的 `week` 相同（不同就停下來回報）。
3. 統計表的結構：兩隊名稱、`FGM/A`、`FTM/A`、`3PTM`、`3PTA`、`PTS`、`REB`、`AST`、`ST`、`BLK`、`TO`、`DD` 的欄位位置。
4. Starting Rosters 頁顯示的是哪一天的陣容，日期在 DOM 的哪裡；台北 14:30 與 19:00 開頁各看一次。

- [ ] **Step 3: Commit**

```bash
git add tests/fixtures/yahoo_matchup.html tests/fixtures/yahoo_startingrosters_date.html
git commit -m "test: 新增 Yahoo 對戰頁與名單頁日期的 fixture"
```

---

### Task 2: 鎖定時間與 migration

**Files:**
- Modify: `analysis/calendar.py`
- Create: `migrations/versions/0011_yahoo_matchup_score.py`
- Test: `tests/test_analysis_calendar.py`、`tests/test_migrations.py`（沿用現有寫法）

**Interfaces:**
- Produces: `calendar.LOCK_TZ: ZoneInfo`、`calendar.open_from(now: datetime, as_of: date) -> date`
- Produces（DB）：
  - `raw.yahoo_matchup_score(run_id bigint REFERENCES raw.ingest_run(id) ON DELETE CASCADE, season int, week int, team text, coverage_through date, fgm, fga, ftm, fta, tpm, tpa, pts, reb, ast, stl, blk, tov, dd double precision, PRIMARY KEY (run_id, team))`，全部 NOT NULL
  - `projection.matchup_run.open_from date`（NULL＝舊執行，視同 as_of + 1）
  - `projection.matchup_team.score_run_id bigint`、`unavailable_reason text`
  - `projection.matchup_lineup.bench_gain double precision`（建議坐板凳的列才有值＝當天本週勝率增量）

- [ ] **Step 1: 寫測試**

```python
TPE = ZoneInfo("Asia/Taipei")

def test_open_from_before_lock_is_as_of():
    # 台北 11/9 14:30 ＝ 美東 11/9 01:30，美國 11/9 的陣容在台北 11/9 16:00 才鎖
    assert open_from(datetime(2026, 11, 9, 14, 30, tzinfo=TPE), date(2026, 11, 9)) == date(2026, 11, 9)

def test_open_from_after_lock_is_next_day():
    assert open_from(datetime(2026, 11, 9, 19, 0, tzinfo=TPE), date(2026, 11, 9)) == date(2026, 11, 10)

def test_open_from_follows_daylight_saving():
    # 夏令時間太平洋午夜 ＝ 台北 15:00
    assert open_from(datetime(2026, 10, 28, 14, 59, tzinfo=TPE), date(2026, 10, 28)) == date(2026, 10, 28)
    assert open_from(datetime(2026, 10, 28, 15, 0, tzinfo=TPE), date(2026, 10, 28)) == date(2026, 10, 29)
```

migration 測試：upgrade 後四個欄位與新表存在、downgrade 後消失。

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_calendar.py -k open_from -v`
Expected: FAIL（`open_from` 不存在）

- [ ] **Step 3: 實作 `open_from` 與 migration `0011`**

`open_from`：`now` 必須帶時區（naive 就 `ValueError`）；`now < datetime.combine(as_of, time(0), LOCK_TZ)` 回傳 `as_of`，否則 `as_of + 1`。migration 照 `0010` 的寫法，`down_revision = "0010"`。

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_calendar.py tests/test_migrations.py -v && venv/bin/nba db up`
Expected: PASS；`nba db up` 無錯誤

- [ ] **Step 5: Commit**

```bash
git add analysis/calendar.py migrations/versions/0011_yahoo_matchup_score.py tests/
git commit -m "feat: 陣容鎖定時間 open_from 與 Yahoo 比分相關 schema（migration 0011）"
```

---

### Task 3: 對戰頁解析器

**Files:**
- Create: `ingest/yahoo_matchup.js`、`ingest/yahoo_matchup.py`
- Test: `tests/test_ingest_yahoo_matchup.py`

**Interfaces:**
- Consumes: `tests/fixtures/yahoo_matchup.html`（Task 1）
- Produces:
  - `yahoo_matchup.js`：在頁面 evaluate，回傳 `{week: int, teams: [{teamName: str, stats: {fgm, fga, ftm, fta, tpm, tpa, pts, reb, ast, stl, blk, tov, dd}}]}`（兩隊）
  - `class ScoreError(Exception)`：訊息第一行可讀
  - `@dataclass(frozen=True) class ScoreRow: team: str; stats: tuple[float, ...]`（順序＝`analysis.categories.STAT_COLUMNS`）
  - `to_scores(page: dict, week: int, my_team: str, opponent: str) -> list[ScoreRow]`

- [ ] **Step 1: 寫測試**

JS 用 Playwright 對 fixture 跑一次（`page.set_content(fixture)` 後 `page.evaluate(SCRIPT)`），斷言兩隊名稱與 2026-11-08 截圖對得上的那組數字（若 fixture 是別天，就用 fixture 上的實際數字）：

```python
def test_parse_fixture_page(browser_page):
    data = browser_page.evaluate(MATCHUP_SCRIPT)
    assert {t["teamName"] for t in data["teams"]} == {"IU 信徒", "<fixture 上的對手>"}
    assert set(data["teams"][0]["stats"]) == set(STAT_COLUMNS)

def test_to_scores_orders_stat_columns():
    rows = to_scores(page(), 3, "IU 信徒", "Phil Jackson")
    assert rows[0] == ScoreRow("IU 信徒", (216, 449, 93, 116, 92, 214, 617, 237, 140, 33, 16, 73, 5))

@pytest.mark.parametrize("kw, first_line", [
    ({"week": 4}, "Yahoo 對戰頁週次不符：頁面第 3 週，預期第 4 週"),
    ({"opponent": "玉蘭花"}, "Yahoo 對戰頁隊名不符：Phil Jackson"),
])
def test_to_scores_rejects(kw, first_line): ...
```

（JS 測試照 `tests/test_ingest_yahoo_parse.py` 的寫法：fixture 或系統 Chrome 不存在就 skip、`java_script_enabled=False`、只放行 `file:` 請求，再 `page.goto(FIXTURE.as_uri())` 後 evaluate。）

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_ingest_yahoo_matchup.py -v`
Expected: FAIL（模組不存在）

- [ ] **Step 3: 實作 JS 與 `to_scores`**

JS 照 `yahoo_rosters.js` 的寫法，`FGM/A` 拆成兩個數字；`to_scores` 驗週次與兩個隊名（集合必須等於 `{my_team, opponent}`），回傳我隊在前。

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_ingest_yahoo_matchup.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add ingest/yahoo_matchup.js ingest/yahoo_matchup.py tests/test_ingest_yahoo_matchup.py
git commit -m "feat: 解析 Yahoo 對戰頁的當週累計比分"
```

---

### Task 4: 抓取、涵蓋檢查與寫入

**Files:**
- Modify: `ingest/yahoo_matchup.py`、`ingest/yahoo_rosters.py`、`ingest/cli.py`、`ingest/yahoo_rosters.js`（回傳名單頁日期）
- Test: `tests/test_ingest_yahoo_matchup.py`、`tests/test_ingest_yahoo_sync.py`

**Interfaces:**
- Consumes: `open_from`（Task 2）、`to_scores`／`ScoreError`（Task 3）、`EspnClient.scoreboard(day)`
- Produces:
  - `coverage_error(prev_states: list[str], today_states: list[str], prev_day: date, today: date) -> str | None`：ESPN `events[].status.type.state`；`prev_day` 全部 `"post"`、`today` 全部 `"pre"` 回傳 None，否則回傳第一行訊息，例如 `"Yahoo 對戰比分不可用：2026-11-08 還有比賽沒打完"`、`"Yahoo 對戰比分不可用：2026-11-09 的比賽已開打"`
  - `@dataclass class ScoreResult: status: str  # success / skipped / failed; message: str`
  - `sync_score(conn, page: dict | None, page_error: str | None, espn: EspnClient, root: Path, now: datetime) -> ScoreResult`：自己開一筆 `raw.ingest_run`（`command = "sync-matchup-score"`，args 含 `week`、`as_of`、`coverage_through`、ESPN 兩天的 state 列表），成功時寫兩列 `raw.yahoo_matchup_score`
  - `fetch_rosters(settings) -> YahooFetch`，`@dataclass class YahooFetch: teams: list[dict]; roster_date: date | None; matchup: dict | None; matchup_error: str | None`
  - `sync(...)` 的 `fetch` 參數型別改為 `Callable[[Settings], YahooFetch]`，`args.rosters` 多存 `roster_date`
  - `sync-rosters` 輸出：第一行照舊是名單結果；第二行 `比分：<ScoreResult.message>`，失敗時訊息以 `比分抓取失敗：` 開頭。結束碼只看名單。

- [ ] **Step 1: 寫測試**

```python
def test_coverage_accepts_finished_yesterday_and_unstarted_today():
    assert coverage_error(["post", "post"], ["pre"], D8, D9) is None

def test_coverage_rejects_unfinished_yesterday():
    assert coverage_error(["post", "in"], ["pre"], D8, D9).startswith("Yahoo 對戰比分不可用：2026-11-08 還有比賽沒打完")

def test_coverage_rejects_started_today():
    assert coverage_error(["post"], ["in", "pre"], D8, D9).startswith("Yahoo 對戰比分不可用：2026-11-09 的比賽已開打")

def test_sync_score_skips_on_first_day_of_week(conn, ...):
    # now ＝ 台北 11/9 14:30（open_from ＝ 11/9 ＝ 第 4 週首日）
    assert sync_score(...).status == "skipped"  # 不需要比分，不開瀏覽器結果也不算失敗

def test_sync_score_success_writes_two_rows_with_coverage(conn, ...):
    # now ＝ 台北 11/8 14:30：第 3 週、coverage_through ＝ 11/7
    ...  # raw.yahoo_matchup_score 兩列，coverage_through == date(2026, 11, 7)，run 的 status == "success"

def test_sync_score_page_error_records_failed_run(conn, ...):
    # page=None, page_error="需要人工登入：請執行 nba sync-rosters --login"
    ...  # status == "failed"，message 以 "比分抓取失敗：需要人工登入" 開頭，沒有寫入比分

def test_roster_failure_does_not_block_score(...)  # fetch 回傳名單會驗證失敗的資料，比分照寫
def test_cli_prints_score_line_and_exit_code_follows_rosters(...)
```

ESPN 用假的 client（只實作 `scoreboard`，回傳 fixture 形狀的 `events`）。

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_ingest_yahoo_matchup.py tests/test_ingest_yahoo_sync.py -v`
Expected: FAIL

- [ ] **Step 3: 實作**

- `fetch_rosters`：名單頁 evaluate 完，在同一個 context 依 Task 1 記錄的方式開我隊對戰頁、evaluate `yahoo_matchup.js`；對戰頁的錯誤只寫進 `matchup_error`（用既有 `_browser_error` 的第一行格式），不 raise。名單頁本身失敗照舊 raise `RosterSyncError`（兩者都抓不到）。這時 CLI 仍要呼叫 `sync_score(page=None, page_error=<名單錯誤第一行>)`，讓比分失敗也有自己的紀錄。
- `sync_score`：`as_of = today_et()`（以 `now` 換算）、`first = open_from(now, as_of)`、`week = target_week(weeks, season, first - 1 天)`；`week.start >= as_of` → `skipped`。其餘依序：頁面錯誤 → ESPN 查 `as_of - 1` 與 `as_of` 的 scoreboard → `coverage_error` → `to_scores` → 寫入。`ScoreError`／涵蓋錯誤記 `failed`，其他例外照 `sync` 的寫法記下 repr 後往外拋。
- 名單頁日期：`yahoo_rosters.js` 依 Task 1 的位置多回傳 `date`（`YYYY-MM-DD`）；拿不到就 `None`。

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_ingest_yahoo_matchup.py tests/test_ingest_yahoo_sync.py tests/test_ingest_yahoo_rosters.py -v`
Expected: PASS

- [ ] **Step 5: 實機跑一次**

Run: `venv/bin/nba sync-rosters`
Expected: 第一行是名單結果；第二行是 `比分：` 開頭，成功或可讀的失敗原因；`SELECT * FROM raw.yahoo_matchup_score ORDER BY run_id DESC LIMIT 2` 的數字與 Yahoo 頁面一致。

- [ ] **Step 6: Commit**

```bash
git add ingest/ tests/
git commit -m "feat: sync-rosters 同時抓 Yahoo 對戰比分，以 ESPN 當下狀態驗證涵蓋範圍"
```

---

### Task 5: 每日排程通知

**Files:**
- Modify: `scripts/daily_update.sh`、`README.md`（`sync-rosters` 列與排程段落）
- Test: 新增 `tests/test_daily_update.py`：在 tmp 目錄放假的 `venv/bin/nba`、`docker`、`osascript`（把參數寫到檔案），以 `subprocess` 執行腳本後檢查通知內容與結束碼

- [ ] **Step 1: 寫測試**：假 `nba sync-rosters` 輸出 `unchanged\n比分抓取失敗：需要人工登入` → `notify` 收到 `比分抓取失敗：需要人工登入`；輸出 `比分：ok` 時不通知；結束碼只跟 `nba update`。
- [ ] **Step 2: 跑測試確認失敗**
- [ ] **Step 3: 實作**：從 `sync_out` 抓以 `比分抓取失敗：` 開頭的那一行，存在就 `notify` 該行。更新檔頭註解與 README 的 `sync-rosters` 說明（第二行輸出、`raw.yahoo_matchup_score`、`command = sync-matchup-score`、失敗不影響結束碼）。
- [ ] **Step 4: 跑測試確認通過**
- [ ] **Step 5: Commit**

```bash
git add scripts/daily_update.sh README.md tests/
git commit -m "feat: 每日排程在 Yahoo 比分抓取失敗時另發通知"
```

---

### Task 6: 坐板凳搜尋

**Files:**
- Modify: `analysis/lineup.py`
- Test: `tests/test_analysis_lineup.py`

**Interfaces:**
- Produces: `bench(slots: dict[str, str], eligibility: dict[str, frozenset[str]], score: Callable[[list[str]], tuple[float, float]], min_gain: float) -> tuple[dict[str, str], float]`
  - `slots`：trim 的結果（先發 → 格子）。回傳（新的先發 → 格子，W 增量）；增量 < `min_gain` 時回傳原 `slots` 與 `0.0`。

- [ ] **Step 1: 寫測試**

```python
def test_bench_removes_player_when_gain_reaches_threshold():
    score = lambda s: (0.62 if "bad" not in s else 0.60, 0.0)
    kept, gain = bench({"good": "PG", "bad": "SG"}, ELIG, score, 0.01)
    assert set(kept) == {"good"} and gain == pytest.approx(0.02)

def test_bench_keeps_everyone_below_threshold():
    score = lambda s: (0.605 if "bad" not in s else 0.60, 0.0)
    assert bench({"good": "PG", "bad": "SG"}, ELIG, score, 0.01) == ({"good": "PG", "bad": "SG"}, 0.0)

def test_bench_is_greedy_and_stops_when_no_removal_helps(): ...
def test_bench_ties_on_w_compare_e(): ...
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_lineup.py -k bench -v`
Expected: FAIL

- [ ] **Step 3: 實作**：每輪試拿掉每一位先發，取 `score` 最高者；比目前高才拿掉，否則停止。最後比較總增量（W）與 `min_gain`。剩下的人用 `assign` 重新給格子。
- [ ] **Step 4: 跑測試確認通過**
- [ ] **Step 5: Commit**

```bash
git add analysis/lineup.py tests/test_analysis_lineup.py
git commit -m "feat: lineup.bench 在本週勝率提升達門檻時建議坐板凳"
```

---

### Task 7: 對戰計算接上比分、as_of 當天建議與坐板凳

**Files:**
- Modify: `analysis/weekly.py`、`analysis/data.py`、`ingest/cli.py`（`_after_dbt`）、`analysis/cli.py`（`matchup` 指令）
- Test: `tests/test_analysis_weekly.py`、`tests/test_analysis_weekly_run.py`、`tests/test_analysis_weekly_store.py`

**Interfaces:**
- Consumes: `open_from`（Task 2）、`bench`（Task 6）、`raw.yahoo_matchup_score`（Task 4）
- Produces:
  - `WeekInputs` 新欄位：`open_from: date`、`my_team: str`、`scores: dict[str, np.ndarray]`（隊 → STAT_COLUMNS 向量）、`unavailable: dict[str, str]`（隊 → 原因）、`locked_slots: dict[str, dict[str, str]]`（隊 → as_of 當天 Yahoo 格位；只有已鎖定且名單頁日期 ＝ as_of 時才有）
  - `_totals(inp, plan, team: str | None = None) -> Totals`：`team in inp.scores` 時，`actual` ＝ 比分 ＋ as_of 起已有實際紀錄的部分，as_of 之前的日子只用來數 `played`
  - `recommend(inp, ids, plan, theirs, team) -> tuple[dict[date, dict[str, str]], dict[date, float]]`：建議從 `inp.open_from` 起；`team == inp.my_team` 時每天 trim 後呼叫 `bench(..., BENCH_MIN_GAIN)`，第二個回傳值是各天的增量（只含 > 0 的天）
  - `BENCH_MIN_GAIN = 0.01`
  - `TeamWeek` 新欄位：`bench_gain: dict[date, float]`、`unavailable_reason: str | None`、`score_run_id: int | None`
  - `data.load_matchup_score(conn, season: int, week: int, coverage_through: date) -> tuple[int, dict[str, np.ndarray]] | None`：最新一次（`run_id` 最大）涵蓋日相符的比分
  - `data.load_score_failure(conn, since: datetime) -> str | None`：`since` 之後最新一筆 `sync-matchup-score` 為 `failed` 時，回傳其錯誤第一行
  - `data.load_roster_date(conn) -> date | None`：最新一筆成功 `sync-rosters` 的 `args.rosters.roster_date`
  - `run(conn, season, as_of, now: datetime, ...)`：多一個 `now` 參數；`week = target_week(weeks, season, open_from(now, as_of) - 1 天)`

- [ ] **Step 1: 寫測試（`test_analysis_weekly.py`，用現有 `make` 加參數）**

```python
def test_score_replaces_actual_before_as_of():
    # A 前幾天的 ESPN 實際 pts 合計 10，Yahoo 比分 pts 50 → A 的 actual pts ＝ 50 ＋ as_of 當天已打的部分
def test_open_day_gets_recommendation_before_lock():
    # open_from ＝ as_of：as_of 當天的格子由 recommend 決定（recommended 為真）
def test_locked_as_of_uses_yahoo_slots_when_available():
    # open_from ＝ as_of + 1，locked_slots 讓 P 坐 BN → as_of 當天 P 不算先發
def test_bench_only_for_my_team(): ...
def test_bench_gain_recorded_per_day(): ...
def test_unavailable_team_has_no_win_prob_lineup_recommendation_or_streams():
    # win_prob_week、win_probs、expected_wins 為 None，streams 為空，recommended 為假，unavailable_reason 原樣帶出；對手視角同樣
```

`test_analysis_weekly_run.py`：

```python
def test_run_targets_week_of_open_day(...)          # 週日台北 14:30 → 本週；週日台北 19:00 → 下一週
def test_run_uses_matching_score(...)               # coverage_through ＝ as_of − 1 → score_run_id 寫入、不是 unavailable
def test_stale_score_is_unavailable(...)            # 只有 coverage_through ＝ as_of − 2 的比分 → unavailable_reason ＝ "找不到涵蓋到 2026-11-07 的 Yahoo 比分"
def test_failed_scrape_reason_is_shown(...)         # 今天有 failed 的 sync-matchup-score → unavailable_reason ＝ 該錯誤第一行
def test_first_day_of_week_needs_no_score(...)      # week.start ≥ as_of → 正常出建議、score_run_id 為 NULL
def test_other_teams_unchanged(...)                 # 其他 10 隊的 W 與舊行為相同
```

`test_analysis_weekly_store.py`：`open_from`、`score_run_id`、`unavailable_reason`、`bench_gain` 寫入正確；`recommended` 改為 `t.recommended and day >= open_from`。

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_weekly.py tests/test_analysis_weekly_run.py tests/test_analysis_weekly_store.py -v`
Expected: FAIL

- [ ] **Step 3: 實作**

- `run`：需要比分 ⇔ 我隊有對手且 `week.start < as_of`。找 `load_matchup_score(conn, season, week.week, as_of - 1)`；找不到時原因取 `load_score_failure(conn, since=as_of 當天美東 00:00)`，沒有就用 `f"找不到涵蓋到 {as_of - 1} 的 Yahoo 比分"`。比分或原因同時套用我隊與對手。`locked_slots`：`open_from > as_of` 且 `load_roster_date(conn) == as_of` 時，從 `league.rosters` 取各隊 as_of 當天的格位。
- `compute`／`team_week`：`base` 的 as_of 當天有 `locked_slots` 時用它（只留 `_candidates` 裡、格位不是 BN／IL 的人）。`unavailable` 的隊：照價值排陣容、`recommended=False`、W／機率／E 為 None、streams 為空。
- 所有 `_totals` 呼叫帶 `team`；`streams` 內部的 `_totals` 也帶 `team`（口徑不變，只是比分要對）。
- `write_matchup` 寫新欄位；`render_summary` 遇到 unavailable 印 `"<我隊> 今日無建議：<原因>"`。
- `ingest/cli.py::_after_dbt` 與 `analysis/cli.py::matchup_cmd` 傳 `datetime.now(timezone.utc)`。

- [ ] **Step 4: 跑全部測試**

Run: `venv/bin/pytest -q`
Expected: 全數 PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/ ingest/cli.py tests/
git commit -m "feat: 對戰計算改用 Yahoo 比分，as_of 當天未鎖定時給建議，並加入坐板凳建議"
```

---

### Task 8: 換人試算沿用同一份輸入

**Files:**
- Modify: `analysis/swap.py`
- Test: `tests/test_analysis_swap.py`

**Interfaces:**
- Consumes: Task 7 的 `WeekInputs` 欄位、`recommend` 新簽名、`matchup_run.open_from`、`matchup_team.score_run_id`／`unavailable_reason`
- Produces: `class SwapUnavailable(SwapNotFound)`；`swapped_plan` 的「沿用 base」改為 `d < inp.open_from`

- [ ] **Step 1: 寫測試**

```python
def test_unavailable_run_rejected(env):
    # 最新 run 的我隊 unavailable_reason 非 NULL → SwapUnavailable，訊息 ＝ 該原因
def test_rebuild_uses_stored_score(env):
    # 基準 W 與 matchup_team.win_prob_week 相同（有 score_run_id 的情況）
def test_swapped_plan_recommends_open_day(env):
    # open_from ＝ as_of 時，as_of 當天也重排
def test_old_run_without_open_from_treated_as_next_day(env): ...
```

- [ ] **Step 2: 跑測試確認失敗**
- [ ] **Step 3: 實作**：`_latest_run` 多讀 `open_from`（NULL → `as_of + 1`）；讀 `team`／`opponent` 的 `score_run_id`、`unavailable_reason`，有原因就 raise `SwapUnavailable(reason)`；有 `score_run_id` 就用 `raw.yahoo_matchup_score` 的該次比分組 `scores`。`team == my_team` 才開坐板凳（與 weekly 一致，由 `WeekInputs.my_team` 決定）。
- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_swap.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/swap.py tests/test_analysis_swap.py
git commit -m "feat: 換人試算沿用 Yahoo 比分、open_from 與無建議狀態"
```

---

### Task 9: 文件與實機驗證

**Files:**
- Modify: `README.md`（`matchup` 指令列）、`docs/superpowers/specs/2026-10-04-weekly-matchup-design.md`（§表格 `= as_of` 那列加註「2026-11-09 起依 open_from，見新 spec」）、`docs/superpowers/specs/2026-11-09-yahoo-matchup-score-design.md`（狀態改「analysis 已實作」）

- [ ] **Step 1: 更新文件**：README `matchup` 說明加上「已發生比分取自 Yahoo（我隊這場）」「open_from 與鎖定時間」「坐板凳門檻 1%」「無建議時的行為」。
- [ ] **Step 2: 實機跑**

Run: `venv/bin/nba sync-rosters && venv/bin/nba update`
Expected: 我隊這場的 `matchup_team.score_run_id` 非 NULL，`matchup_category.actual` 與 Yahoo 頁面一致；或 `unavailable_reason` 寫明原因。

- [ ] **Step 3: 跑全部測試**

Run: `venv/bin/pytest -q`
Expected: 全數 PASS

- [ ] **Step 4: Commit**

```bash
git add README.md docs/superpowers/specs/
git commit -m "docs: 更新 matchup 說明與 D spec，標記 Yahoo 比分 analysis 已實作"
```

---

## 後續（不在本計畫）

API 與 web 的計畫在本計畫完成後另寫：API 回傳 `bench_gain`、`unavailable_reason`、`open_from`，`SwapUnavailable` 的錯誤碼；web 的「建議坐板凳 +x%」與「今日無建議」顯示，並同步 `src/api/schema.d.ts`。
