# 每週對戰與先發安排（子專案 D，analysis 端）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `nba-analysis matchup --season 2027` 依聯盟週曆找出本週、依對戰賽程找出對手，對 12 隊各算一次本週 11 類勝率與預期勝類數 E、每日先發（未來日子為我方建議）與 streaming 建議，新增一組 `projection.matchup_*` 並印出我隊摘要；`nba update` 在交易建議之後自動執行；`nba-analysis backtest-matchup` 以歷史資料校準 D 自己的波動倍數 k。

**Architecture:** `analysis/calendar.py` 讀取並驗證人工維護的 `league/weeks.csv`、`league/schedule.csv`，決定目標週與對手。`analysis/lineup.py` 以 `scipy.optimize.linear_sum_assignment` 做位置的最大匹配，提供「依價值排」與「依 ΔE 移除多出的人」兩種排法。`analysis/weekly.py` 把一週整理成 `WeekInputs`（每場預測、每日誰有比賽、已發生的實際數據、傷病復出日），以 STAT_COLUMNS 總量累加先發場次，再線性化成 11 類數量、呼叫既有的 `matchup.win_probs`（n ＝ 剩餘先發場次、τ² ＝ k_D × τ²_game）；12 隊各以自己為我方算一次（對手一律依價值排），並寫入 migration `0007` 的五張表。`analysis/backtest_matchup.py` 重用 C 的校準工具（`calibration`、`_best_k`、`K_GRID`、`outcomes`），在週初與第 4 天開始前兩個檢查點選出 k。

**Tech Stack:** Python 3.12、pandas 3、numpy、scipy（`scipy.optimize.linear_sum_assignment`、`scipy.stats.norm`，皆已是依賴）、psycopg 3、Alembic、Typer、pytest（PostgreSQL `nba_test`）。

**Spec:** `docs/superpowers/specs/2026-10-04-weekly-matchup-design.md`（本計畫實作 §3、§4、§5、§7、§8 與 §9 的 analysis 列；§6 的 API 與網頁在另外兩個 repo）。相關：`docs/superpowers/specs/2026-10-03-waiver-trade-design.md`（C：名單、來源字串、勝率模型、§6 校準）、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`（B：季中快照、季中調整檔、`nba update` 整合）。

## Global Constraints

- 從 `main` 開 branch `feat/weekly-matchup` 實作（spec §9：三個 repo 各開 branch，依序 analysis → API → web）。
- 一律用 `venv/bin/pytest`、`venv/bin/python`；不新增任何依賴套件（`pyproject.toml` 不動）。環境是 pandas 3：字串欄位的 `None` 會變成 `NaN`，判斷缺值一律用 `pd.notna`／`fillna`。
- 測試共用 `nba_test` 資料庫：**同一時間只能有一個 pytest 在跑**。
- 不讀取、不印出 `.env` 的內容。
- 實作者不執行 `nba`／`nba-analysis` 指令、不碰開發用資料庫；實際校準與 dev DB 的 `nba db up` 見文末「交付後」。
- `analysis` 不 import `ingest`；`ingest` 可以 import `analysis`。
- `league/weeks.csv`（22 週）與 `league/schedule.csv`（114 列）已在 `main`，**不重建、不修改**。
- 季別一律為結束年份（2027 ＝ 2026-27）；11 類與順序一律用 `analysis.categories.CATEGORIES`；STAT_COLUMNS 總量的順序用 `analysis.categories.STAT_COLUMNS`。
- 先發格子（spec §2）：`SLOTS = ("PG", "SG", "G", "SF", "PF", "F", "C", "C", "Util", "Util")`，板凳為 `"BN"`；`IL` 球員不上場、不列入陣容表、不可被丟。位置資格：`PG`／`SG` → 加 `G`；`SF`／`PF` → 加 `F`；全部 → 加 `Util`；ESPN 的 `G` ＝ `PG`、`SG`、`G`，`F` ＝ `SF`、`PF`、`F`。
- 資料表（spec §5.1，migration `0007`，最終定案）：
  - `projection.matchup_run`：`id` bigserial PK、`season` int、`week` int、`week_start` date、`week_end` date、`run_at` timestamptz DEFAULT now()、`as_of` date、`source` text、`my_team` text、`variance_scale` double precision、`rosters_dirty` boolean，全部 NOT NULL。
  - `projection.matchup_team`：PK `(run_id, team)`；`opponent` text NULL、`expected_wins` double precision NULL、`games_played` int NOT NULL、`games_remaining` int NOT NULL。
  - `projection.matchup_category`：PK `(run_id, team, category)`；`actual`、`projected`、`win_prob` double precision，皆可 NULL。
  - `projection.matchup_lineup`：PK `(run_id, team, game_date, player_id)`；`slot` text NOT NULL CHECK 為 `PG`、`SG`、`G`、`SF`、`PF`、`F`、`C`、`Util`、`BN` 之一；`recommended` boolean NOT NULL。
  - `projection.matchup_stream`：PK `(run_id, team, rank)`；`add_id` text、`drop_id` text、`add_games` int、`delta` double precision（皆 NOT NULL）、`gain_cat`、`loss_cat` text NULL。
  - 子表 `run_id` 皆 `REFERENCES projection.matchup_run (id) ON DELETE CASCADE`。
- 欄位語意：
  - 每次執行 **一列** `matchup_run`、12 列 `matchup_team`；12 隊結果與 `league.roster` 整表覆寫在同一個 transaction；不刪舊資料。
  - `matchup_run.as_of` ＝ 執行當下的美東日期（`today_et()`），**不是**快照日；`source` 與 C 完全相同：`B 季中快照 YYYY-MM-DD` 或 `A 季前預測（2027 季）`。
  - `matchup_category.actual`／`projected` 為顯示值：計數類為總量（TO 為正數），命中率類為投進 ÷ 出手的比例（0–1，例如 `0.4751`），沒有出手為 NULL；`projected` ＝ 實際 ＋ 未發生的先發預測。`win_prob` 與 `matchup_team.expected_wins` 是**該隊自己的視角**（我方依 §4.3 建議、對手依價值排）；對手未定時為 NULL。
  - `games_played` ＝ 已有實際數據的先發場次；`games_remaining` ＝ 未發生（含 `as_of` 當天尚無實際數據）的先發場次，即 §4.2 的 n。
  - `matchup_lineup` 涵蓋本週每一天、每隊每位當天有比賽（所屬球隊有賽程或已有實際數據）的非 IL 球員；先發給格子名稱、其餘 `BN`。`recommended` ＝ 該隊有對手且 `game_date > as_of`。
  - `matchup_stream`：`rank` 從 1 起；`gain_cat`／`loss_cat` 為 `CATEGORIES` 的名稱或 NULL。
- `RunResult.message` 格式：`wrote matchup for season <季> week <週> (<起> – <訖>) from <來源>: <我隊> vs <對手> E = <x.xx>`；對手未定時結尾為 `: <我隊> has no opponent`。略過訊息一律以 `skipped: ` 開頭。`nba update` 寫入時 `counts.matchup_run` ＝ 1、訊息記在 `args.matchup`、失敗時 `errors[].table` ＝ `"matchup"`。
- k_D 讀自 `params.json` 的 `matchup.variance_scale`；校準通過時寫入 `{"matchup": {"variance_scale": k*, "report": "docs/backtests/YYYY-MM-DD-matchup-calibration.md"}}`，其他區塊保留。
- 技術選擇（不改需求）：
  - 最大匹配用 `scipy.optimize.linear_sum_assignment`（放不進的格子成本 1000、專屬位置 0、`G`／`F` 1、`Util` 2）：一次求出最多可上場人數，人數相同時格子名稱自然（PG 放 PG 而不是 Util）。`scipy.sparse.csgraph.maximum_bipartite_matching` 只給人數、格子名稱任意，所以不用。
  - 聯盟命中率（§4.2「同 C」）：12 隊非 IL 球員的每場預測以預測場數加權，等同 C 以週量加總。
  - 每場預測 ＝ 預測表的 STAT_COLUMNS 欄位（`dd_rate` 當作 `dd`），已是每場數字。
  - 未發生日「當天有比賽」＝ 球員在 `mart.dim_player` 為 `on_current_roster`、且 `current_team_id` 當天在 `mart.fct_team_game` 有比賽。
  - 雙方剩餘場次都是 0 時，用 C 的 `backtest_moves.outcomes`（以真實命中率比較、TO 少者勝、平手 0.5）。
- 效能：合成資料（12 隊 × 13 人、350 名自由球員、14 天週）`compute` 約 1 秒；校準回測每季 50 個聯盟約數秒。
- 不留死碼；沒有用到的 import 一併移除。docstring／註解用繁體中文，與既有檔案風格一致。
- 改 code 的同一個 commit 同步更新會因此失真的文件（README、B spec、D spec）。
- 每個 commit 結尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；若實作者所在環境指定了不同的 Co-Authored-By 行，改用環境指定的那一行。

## Review Focus

1. 名單上的球員找不到預測（例如不在 B 的球員池）：每場貢獻為 0、價值排最後，排得進就上場、排不進坐板凳，不可 `KeyError`（Task 3 `test_player_without_projection_is_zero_and_ranked_last`）。
2. 球員週中被交易：已發生日依實際 box score 計入（不論當時球隊），未發生日依目前球隊的賽程（Task 3 `test_traded_player_counts_past_box_scores_and_current_team_schedule`）。
3. 自由球員沒有 Yahoo 位置；名單球員被 NBA 球隊釋出（`on_current_roster` 為假）：自由球員改用 ESPN 位置推資格，被釋出的球員不算有比賽（Task 3 `test_build_inputs_from_frames`）。
4. 自由球員列在季中調整檔、復出日在本週中：只算復出日起的場次（Task 4 `test_injured_free_agent_counts_only_games_after_return`）。
5. `nba update` 在開季前（10 月初）與季後（7 月起，`weeks.csv` 還沒有新季）每天執行：開季前取第 1 週、全部用預測；沒有新季週曆時略過、不算錯誤（Task 7 `test_preseason_preview_uses_week_one_and_recommends_every_day`、`test_run_skips`）。

## 檔案結構

| 檔案 | 責任 |
|---|---|
| `analysis/calendar.py`（新） | 讀取與驗證 `weeks.csv`、`schedule.csv`；目標週、各隊對手 |
| `analysis/lineup.py`（新） | 位置資格、最大匹配、依價值排、依 ΔE 移除多出的人 |
| `analysis/weekly.py`（新） | 一週的輸入整理、每類數量與勝率、我方建議、streaming、寫入、終端機摘要、`run` |
| `analysis/backtest_matchup.py`（新） | §7 校準回測 |
| `analysis/moves.py`（改） | 抽出 `load_projection` 供 D 共用；`load_moves_params` 可讀 `matchup` 區塊 |
| `analysis/cli.py`（改） | `backtest-matchup`、`matchup` 指令；`WEEKS_PATH`、`SCHEDULE_PATH` |
| `ingest/cli.py`（改） | `nba update` 在交易建議之後執行 D |
| `migrations/versions/0007_matchup_schema.py`（新） | 五張 `projection.matchup_*` 表 |

---

### Task 1: 聯盟週曆與對戰賽程

**Files:**
- Create: `analysis/calendar.py`
- Test: `tests/test_analysis_calendar.py`

**Interfaces:**
- Consumes: 無（`league/rosters.csv` 只在測試裡讀隊名）。
- Produces:
  - `class CalendarError(ValueError)`。
  - `@dataclass(frozen=True) class LeagueWeek: season: int; week: int; start: date; end: date; playoff: bool`，`days` property 回傳 `list[date]`（含起訖，14 天週有 14 天）。
  - `load_weeks(path: Path) -> pd.DataFrame`：欄位 `season`、`week`（int）、`start`、`end`（`datetime.date`）、`playoff`（bool），依季、週排序。
  - `load_matchups(path: Path, weeks: pd.DataFrame, teams: set[str]) -> pd.DataFrame`：欄位 `season`、`week`（int）、`team_a`、`team_b`。
  - `target_week(weeks: pd.DataFrame, season: int, as_of: date) -> LeagueWeek | None`。
  - `opponents(matchups: pd.DataFrame, season: int, week: int) -> dict[str, str]`：雙向；對手未定的隊不在內。

- [ ] **Step 1: 開 branch**

```bash
git checkout main
git checkout -b feat/weekly-matchup
```

- [ ] **Step 2: 寫失敗的測試**

`tests/test_analysis_calendar.py`：

```python
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from analysis.calendar import CalendarError, LeagueWeek, load_matchups, load_weeks, opponents, target_week

LEAGUE_DIR = Path(__file__).resolve().parent.parent / "league"
WEEKS = ["2027,1,2026-10-19,2026-10-25,false", "2027,2,2026-10-26,2026-11-08,false", "2027,3,2026-11-09,2026-11-15,true"]
TEAMS = {"A", "B", "C", "D"}


def weeks_csv(tmp_path, rows=WEEKS) -> Path:
    path = tmp_path / "weeks.csv"
    path.write_text("season,week,start,end,playoff\n" + "\n".join(rows) + "\n")
    return path


def schedule_csv(tmp_path, rows) -> Path:
    path = tmp_path / "schedule.csv"
    path.write_text("season,week,team_a,team_b\n" + "\n".join(rows) + "\n")
    return path


def test_load_weeks_parses_types(tmp_path):
    w = load_weeks(weeks_csv(tmp_path, [WEEKS[1], WEEKS[0], WEEKS[2]]))
    assert w["week"].tolist() == [1, 2, 3]
    assert w.loc[1, "start"] == date(2026, 10, 26) and w.loc[1, "end"] == date(2026, 11, 8)
    assert w["playoff"].tolist() == [False, False, True]


@pytest.mark.parametrize("rows, message", [
    ([WEEKS[0], "2027,3,2026-10-26,2026-11-01,false"], "season 2027: weeks must be numbered 1..2"),
    ([WEEKS[0], "2027,1,2026-10-26,2026-11-01,false"], "season 2027: weeks must be numbered 1..2"),
    ([WEEKS[0], "2027,2,2026-10-25,2026-11-01,false"], "season 2027: week 2 must start the day after week 1 ends"),
    ([WEEKS[0], "2027,2,2026-10-27,2026-11-01,false"], "season 2027: week 2 must start the day after week 1 ends"),
    (["2027,1,2026-10-25,2026-10-19,false"], "line 2: start is after end"),
    (["2027,1,2026-10-19,2026-10-25,yes"], "line 2: playoff must be true or false, got 'yes'"),
    (["2027,1,2026/10/19,2026-10-25,false"], "line 2: start is not YYYY-MM-DD"),
    (["2027,x,2026-10-19,2026-10-25,false"], "line 2: season and week must be integers"),
])
def test_load_weeks_rejects(tmp_path, rows, message):
    with pytest.raises(CalendarError, match=message):
        load_weeks(weeks_csv(tmp_path, rows))


def test_load_weeks_rejects_missing_columns(tmp_path):
    path = tmp_path / "weeks.csv"
    path.write_text("season,week,start,end\n2027,1,2026-10-19,2026-10-25\n")
    with pytest.raises(CalendarError, match=r"missing columns \['playoff'\]"):
        load_weeks(path)


def test_load_matchups_allows_week_without_rows(tmp_path):
    weeks = load_weeks(weeks_csv(tmp_path))
    m = load_matchups(schedule_csv(tmp_path, ["2027,1,A,B", "2027,1,C,D", "2027,2,A,C"]), weeks, TEAMS)
    assert m["week"].tolist() == [1, 1, 2]
    assert opponents(m, 2027, 1) == {"A": "B", "B": "A", "C": "D", "D": "C"}
    assert opponents(m, 2027, 2) == {"A": "C", "C": "A"}
    assert opponents(m, 2027, 3) == {}  # 季後賽對手未定


@pytest.mark.parametrize("rows, message", [
    (["2027,9,A,B"], "line 2: season 2027 week 9 is not in weeks.csv"),
    (["2027,1,A,Z"], "line 2: unknown team 'Z'"),
    (["2027,1,A,A"], "line 2: 'A' cannot play itself"),
    (["2027,1,A,B", "2027,1,C,A"], "line 3: 'A' already plays in week 1 on line 2"),
    (["2027,x,A,B"], "line 2: season and week must be integers"),
])
def test_load_matchups_rejects(tmp_path, rows, message):
    weeks = load_weeks(weeks_csv(tmp_path))
    with pytest.raises(CalendarError, match=message):
        load_matchups(schedule_csv(tmp_path, rows), weeks, TEAMS)


def test_target_week(tmp_path):
    w = load_weeks(weeks_csv(tmp_path))
    assert target_week(w, 2027, date(2026, 10, 1)) == LeagueWeek(2027, 1, date(2026, 10, 19), date(2026, 10, 25), False)
    assert target_week(w, 2027, date(2026, 10, 24)).week == 1  # 週六：明天週日仍在第 1 週
    assert target_week(w, 2027, date(2026, 10, 25)).week == 2  # 週末最後一天：取下一週
    two = target_week(w, 2027, date(2026, 11, 1))
    assert two.week == 2 and len(two.days) == 14 and two.days[0] == date(2026, 10, 26) and two.days[-1] == date(2026, 11, 8)
    assert target_week(w, 2027, date(2026, 11, 15)) is None  # 已過最後一週
    assert target_week(w, 2028, date(2027, 10, 1)) is None  # 週曆沒有該季


def test_repo_calendar_files_are_valid():
    weeks = load_weeks(LEAGUE_DIR / "weeks.csv")
    teams = set(pd.read_csv(LEAGUE_DIR / "rosters.csv", dtype=str)["team"])
    matchups = load_matchups(LEAGUE_DIR / "schedule.csv", weeks, teams)
    assert len(weeks) == 22 and weeks["playoff"].tolist() == [False] * 19 + [True] * 3
    assert [w.week for w in weeks.itertuples() if (w.end - w.start).days == 13] == [7, 17]
    assert len(matchups) == 114 and sorted(matchups["week"].unique()) == list(range(1, 20))
```

- [ ] **Step 3: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_calendar.py -q`
Expected: FAIL——`ModuleNotFoundError: No module named 'analysis.calendar'`。

- [ ] **Step 4: 實作**

`analysis/calendar.py`：

```python
"""聯盟週曆與對戰賽程（D spec §3.1、§3.2）：人工維護的 league/weeks.csv 與 league/schedule.csv。"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

WEEK_COLUMNS = ["season", "week", "start", "end", "playoff"]
MATCHUP_COLUMNS = ["season", "week", "team_a", "team_b"]


class CalendarError(ValueError):
    pass


@dataclass(frozen=True)
class LeagueWeek:
    season: int
    week: int
    start: date
    end: date
    playoff: bool

    @property
    def days(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range((self.end - self.start).days + 1)]


def _read(path: Path, columns: list[str]) -> pd.DataFrame:
    try:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except pd.errors.EmptyDataError as exc:
        raise CalendarError(f"{path.name} is empty") from exc
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise CalendarError(f"{path}: missing columns {missing}")
    return df


def _int(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def _date(text: str) -> date | None:
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def load_weeks(path: Path) -> pd.DataFrame:
    """讀 weeks.csv 並一次回報所有問題；回傳 season、week（int）、start、end（date）、playoff（bool），依季、週排序。"""
    df = _read(path, WEEK_COLUMNS)
    problems, rows = [], []
    for i, r in enumerate(df.itertuples(index=False), start=2):
        season, week, start, end = _int(r.season), _int(r.week), _date(r.start), _date(r.end)
        if season is None or week is None:
            problems.append(f"line {i}: season and week must be integers")
        for name, text, value in (("start", r.start, start), ("end", r.end, end)):
            if value is None:
                problems.append(f"line {i}: {name} is not YYYY-MM-DD: {text!r}")
        if r.playoff not in ("true", "false"):
            problems.append(f"line {i}: playoff must be true or false, got {r.playoff!r}")
        if start and end and start > end:
            problems.append(f"line {i}: start is after end")
        rows.append({"season": season, "week": week, "start": start, "end": end, "playoff": r.playoff == "true"})
    if problems:
        raise CalendarError("\n".join(problems))
    out = pd.DataFrame(rows, columns=WEEK_COLUMNS).sort_values(["season", "week"]).reset_index(drop=True)
    for season, g in out.groupby("season"):
        if g["week"].tolist() != list(range(1, len(g) + 1)):
            problems.append(f"season {season}: weeks must be numbered 1..{len(g)} without gaps or duplicates")
            continue
        for prev, cur in zip(g.itertuples(), g.iloc[1:].itertuples()):
            if cur.start != prev.end + timedelta(days=1):
                problems.append(f"season {season}: week {cur.week} must start the day after week {prev.week} ends")
    if problems:
        raise CalendarError("\n".join(problems))
    return out


def load_matchups(path: Path, weeks: pd.DataFrame, teams: set[str]) -> pd.DataFrame:
    """讀 schedule.csv 並一次回報所有問題；回傳 season、week（int）、team_a、team_b。某週沒有列不算錯（spec §4.6）。"""
    df = _read(path, MATCHUP_COLUMNS)
    known = set(zip(weeks["season"], weeks["week"]))
    problems, rows = [], []
    seen: dict[tuple, int] = {}
    for i, r in enumerate(df.itertuples(index=False), start=2):
        season, week = _int(r.season), _int(r.week)
        if season is None or week is None:
            problems.append(f"line {i}: season and week must be integers")
        elif (season, week) not in known:
            problems.append(f"line {i}: season {season} week {week} is not in weeks.csv")
        for team in (r.team_a, r.team_b):
            if team not in teams:
                problems.append(f"line {i}: unknown team {team!r}")
        if r.team_a == r.team_b:
            problems.append(f"line {i}: {r.team_a!r} cannot play itself")
        else:
            for team in (r.team_a, r.team_b):
                key = (season, week, team)
                if key in seen:
                    problems.append(f"line {i}: {team!r} already plays in week {week} on line {seen[key]}")
                else:
                    seen[key] = i
        rows.append({"season": season, "week": week, "team_a": r.team_a, "team_b": r.team_b})
    if problems:
        raise CalendarError("\n".join(problems))
    return pd.DataFrame(rows, columns=MATCHUP_COLUMNS)


def target_week(weeks: pd.DataFrame, season: int, as_of: date) -> LeagueWeek | None:
    """包含 as_of + 1 天的那一週（spec §4.1）；早於第 1 週取第 1 週；晚於最後一週或該季沒有週曆時回傳 None。"""
    w = weeks[weeks["season"] == season]
    day = as_of + timedelta(days=1)
    hit = w[(w["start"] <= day) & (w["end"] >= day)]
    if hit.empty and len(w) and day < w["start"].iloc[0]:
        hit = w.iloc[:1]
    if hit.empty:
        return None
    r = hit.iloc[0]
    return LeagueWeek(int(r["season"]), int(r["week"]), r["start"], r["end"], bool(r["playoff"]))


def opponents(matchups: pd.DataFrame, season: int, week: int) -> dict[str, str]:
    """該週每隊的對手；沒有對戰列的隊不在結果內（spec §4.6）。"""
    m = matchups[(matchups["season"] == season) & (matchups["week"] == week)]
    return dict(zip(m["team_a"], m["team_b"])) | dict(zip(m["team_b"], m["team_a"]))
```

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_calendar.py -q`
Expected: PASS（`test_repo_calendar_files_are_valid` 也驗證了 `main` 上的 22 週與 114 列）。

- [ ] **Step 6: Commit**

```bash
git add analysis/calendar.py tests/test_analysis_calendar.py
git commit -m "feat(matchup): load and validate league weeks and matchup schedule

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: 先發位置與陣容排法

**Files:**
- Create: `analysis/lineup.py`
- Test: `tests/test_analysis_lineup.py`

**Interfaces:**
- Consumes: 無。
- Produces:
  - `SLOTS: tuple[str, ...]`（10 格，見 Global Constraints）、`BENCH = "BN"`。
  - `eligible(positions: str) -> frozenset[str]`：Yahoo（`"PG,SG"`）或 ESPN（`"G"`、`"G-F"`）位置 → 可放的格子名稱。
  - `assign(players: list[str], eligibility: dict[str, frozenset[str]]) -> dict[str, str]`：最大匹配，回傳上場球員 → 格子；不在 `eligibility` 的球員只能放 `Util`。
  - `by_value(candidates: list[str], rank: dict[str, float], eligibility) -> dict[str, str]`：依每場排名（小者優先；沒有排名排最後，同分依 player_id）放入，放不進坐板凳。
  - `trim(candidates: list[str], eligibility, score: Callable[[list[str]], float]) -> dict[str, str]`：候選人超過可上場上限時，反覆移除「移除後 score 最高」者且不減少可上場人數。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_lineup.py`：

```python
from analysis import lineup as lu

ALL = "PG,SG,SF,PF,C"


def test_eligible_yahoo_and_espn_positions():
    assert lu.eligible("PG,SG") == {"PG", "SG", "G", "Util"}
    assert lu.eligible("PF,C") == {"PF", "F", "C", "Util"}
    assert lu.eligible("G") == {"PG", "SG", "G", "Util"}
    assert lu.eligible("G-F") == {"PG", "SG", "G", "SF", "PF", "F", "Util"}
    assert lu.eligible("") == {"Util"} and lu.eligible("XX") == {"Util"}


def test_assign_maximum_matching_prefers_specific_slots():
    elig = {"pg": lu.eligible("PG")} | {f"c{i}": lu.eligible("C") for i in range(5)}
    placed = lu.assign(list(elig), elig)
    assert len(placed) == 5  # 5 個 C 只放得下 4 個（C、C、Util、Util）
    assert placed["pg"] == "PG"
    assert sorted(s for p, s in placed.items() if p != "pg") == ["C", "C", "Util", "Util"]
    assert lu.assign([], elig) == {}


def test_assign_treats_unknown_player_as_util_only():
    assert lu.assign(["ghost"], {}) == {"ghost": "Util"}


def test_by_value_follows_rank_and_benches_who_cannot_fit():
    elig = {f"c{i}": lu.eligible("C") for i in range(5)}
    rank = {f"c{i}": 5 - i for i in range(5)}  # c4 排名最高、c0 最低
    assert set(lu.by_value(list(elig), rank, elig)) == {"c1", "c2", "c3", "c4"}


def test_by_value_ranks_players_without_rank_last():
    elig = {f"p{i}": lu.eligible(ALL) for i in range(11)}
    rank = {f"p{i}": i for i in range(1, 11)}  # p0 沒有排名
    assert "p0" not in lu.by_value(list(elig), rank, elig)


def test_by_value_reassigns_slots_to_fit_more_players():
    # 依序放入時 x 先占了 PG；最大匹配會把 x 移到 SG，讓 4 位只能打 PG 的球員都上場
    elig = {"x": lu.eligible("PG,SG")} | {p: lu.eligible("PG") for p in ("y", "z", "w", "v")}
    rank = {"x": 1, "y": 2, "z": 3, "w": 4, "v": 5}
    placed = lu.by_value(list(rank), rank, elig)
    assert set(placed) == set(rank) and placed["x"] == "SG"


def test_trim_removes_players_whose_removal_costs_least():
    elig = {f"p{i}": lu.eligible(ALL) for i in range(12)}
    value = {f"p{i}": float(i) for i in range(12)}
    sizes = []
    placed = lu.trim(list(elig), elig, lambda s: sizes.append(len(s)) or sum(value[p] for p in s))
    assert set(placed) == {f"p{i}" for i in range(2, 12)}
    assert sizes[0] == 11  # 每次評分的是移除一人後的名單


def test_trim_never_drops_a_player_needed_to_fill_slots():
    # c0 價值最低，但他是唯一能打 C 的人：移除他會讓可上場人數從 6 降到 5
    elig = {"c0": lu.eligible("C")} | {f"g{i}": lu.eligible("PG,SG") for i in range(10)}
    value = {"c0": 0.0} | {f"g{i}": float(i + 1) for i in range(10)}
    placed = lu.trim(list(elig), elig, lambda s: sum(value[p] for p in s))
    assert set(placed) == {"c0", "g5", "g6", "g7", "g8", "g9"}


def test_trim_without_excess_places_everyone():
    elig = {f"p{i}": lu.eligible(ALL) for i in range(3)}
    assert set(lu.trim(list(elig), elig, lambda s: 0.0)) == set(elig)
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_lineup.py -q`
Expected: FAIL——`ImportError: cannot import name 'lineup' from 'analysis'`。

- [ ] **Step 3: 實作**

`analysis/lineup.py`：

```python
"""每日先發（D spec §4.3）：位置資格、最大匹配、依價值排、依 ΔE 移除多出的人。"""
import math
from collections.abc import Callable

import numpy as np
from scipy.optimize import linear_sum_assignment

SLOTS = ("PG", "SG", "G", "SF", "PF", "F", "C", "C", "Util", "Util")
BENCH = "BN"
_POSITION_SLOTS = {"PG": {"PG", "G"}, "SG": {"SG", "G"}, "SF": {"SF", "F"}, "PF": {"PF", "F"}, "C": {"C"},
                   "G": {"PG", "SG", "G"}, "F": {"SF", "PF", "F"}}
_UTIL_ONLY = frozenset({"Util"})
# 人數相同的匹配中偏好專屬位置、其次 G／F、最後 Util（只影響顯示的格子名稱）；放不進的格子成本遠大於偏好總和。
_PREFERENCE = np.array([0.0 if s in ("PG", "SG", "SF", "PF", "C") else 1.0 if s in ("G", "F") else 2.0 for s in SLOTS])
_BLOCKED = 1000.0


def eligible(positions: str) -> frozenset[str]:
    """位置資格：Yahoo 位置（"PG,SG"）或 ESPN 位置（"G"、"G-F"）加上組合位置與 Util；未知位置只能放 Util。"""
    slots = {"Util"}
    for token in positions.replace("-", ",").split(","):
        slots |= _POSITION_SLOTS.get(token.strip(), set())
    return frozenset(slots)


def assign(players: list[str], eligibility: dict[str, frozenset[str]]) -> dict[str, str]:
    """二分圖最大匹配（scipy linear_sum_assignment）：回傳上場球員 → 格子，上場人數為可上場上限。"""
    if not players:
        return {}
    ok = np.array([[s in eligibility.get(p, _UTIL_ONLY) for s in SLOTS] for p in players])
    rows, cols = linear_sum_assignment(np.where(ok, _PREFERENCE[None, :], _BLOCKED))
    return {players[r]: SLOTS[c] for r, c in zip(rows, cols) if ok[r, c]}


def by_value(candidates: list[str], rank: dict[str, float], eligibility: dict[str, frozenset[str]]) -> dict[str, str]:
    """依每場排名由高到低放入，放不進就坐板凳（同 simulate.daily_lineup，但以最大匹配判定放不放得進）。
    沒有排名的球員排最後。"""
    placed = assign(candidates, eligibility)
    if len(placed) == len(candidates):
        return placed
    kept: list[str] = []
    for p in sorted(candidates, key=lambda q: (rank.get(q, math.inf), q)):
        if len(kept) < len(SLOTS) and len(assign(kept + [p], eligibility)) == len(kept) + 1:
            kept.append(p)
    return assign(kept, eligibility)


def trim(candidates: list[str], eligibility: dict[str, frozenset[str]],
         score: Callable[[list[str]], float]) -> dict[str, str]:
    """候選人超過可上場上限時，在不減少可上場人數的前提下，反覆移除「移除後 score 最高」（E 下降最少）的球員
    （spec §4.3）。score(starters) 為該日以 starters 全部上場時的本週 E；同分時移除排在後面的人。"""
    limit = len(assign(candidates, eligibility))
    kept = list(candidates)
    while len(kept) > limit:
        options = [[q for q in kept if q != p] for p in reversed(kept)]
        kept = max((o for o in options if len(assign(o, eligibility)) == limit), key=score)
    return assign(kept, eligibility)
```

說明：`by_value` 先試一次全部放入（多數日子人數不超過 10，一次 `assign` 就結束）；放不下時才逐一加入，每次以最大匹配判斷「加了他之後所有人還放得下」，因此先放的雙位置球員會被移到別的格子，不會卡住後面的人（`test_by_value_reassigns_slots_to_fit_more_players`）。

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_lineup.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add analysis/lineup.py tests/test_analysis_lineup.py
git commit -m "feat(matchup): add slot eligibility, maximum matching and daily lineup rules

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: 每週對戰計算核心（每類數量、勝率、每日先發）

**Files:**
- Create: `analysis/weekly.py`
- Test: `tests/test_analysis_weekly.py`

**Interfaces:**
- Consumes: Task 1 `LeagueWeek`；Task 2 `BENCH`、`by_value`、`eligible`、`trim`；既有 `analysis.matchup.win_probs(mu_a, n_a, mu_b, n_b, tau2)`、`analysis.backtest_moves.outcomes(a, b)`、`analysis.valuation.weekly_variance`、`MIN_WEEKS`、`analysis.league.League`（`active()`、`rosters`）。
- Produces（`analysis/weekly.py`）：
  - `WeekInputs`（frozen dataclass，欄位見程式碼）與 `available(player, day) -> bool`。
  - `Totals(NamedTuple)`：`actual: np.ndarray`、`future: np.ndarray`（皆為 STAT_COLUMNS 總量）、`played: int`、`remaining: int`。
  - `TeamWeek`（frozen dataclass）：`team`、`opponent: str | None`、`lineup: dict[date, dict[str, str]]`、`recommended: bool`、`actual`、`projected`（np.ndarray，STAT_COLUMNS）、`played: int`、`remaining: int`、`win_probs: np.ndarray | None`（依 CATEGORIES）、`expected_wins: float | None`、`streams: pd.DataFrame`（`STREAM_COLUMNS`）。
  - `STREAM_COLUMNS = ["add", "drop", "add_games", "delta", "gain_cat", "loss_cat"]`、`_no_streams() -> pd.DataFrame`。
  - `linear(totals, pct: dict[str, float]) -> np.ndarray`（`(..., S)` → `(..., C)`）。
  - `league_pct(stats: pd.DataFrame, games: pd.Series, pool) -> dict[str, float]`。
  - `game_variance(player_weeks: pd.DataFrame) -> np.ndarray`（各類 τ²_game，k ＝ 1）。
  - `build_inputs(week, as_of, league, opponents, proj, values, players, schedule, games, adjustments, tau2) -> WeekInputs`。
  - `category_probs(inp, a: Totals, b: Totals) -> np.ndarray`。
  - `compute(inp: WeekInputs) -> list[TeamWeek]`：依 `inp.teams` 順序，每隊一筆。
  - 內部：`_candidates`、`_totals`、`recommend`、`_listing`、`team_week`（Task 4 會改 `team_week` 的最後一個參數）。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_weekly.py`：

```python
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from analysis import weekly
from analysis.calendar import LeagueWeek
from analysis.categories import CATEGORIES, STAT_COLUMNS
from analysis.league import League
from analysis.lineup import eligible
from analysis.projection import PROJECTION_COLUMNS
from tests.analysis_support import frame, game

C, S = len(CATEGORIES), len(STAT_COLUMNS)
DAYS = [date(2026, 11, 2) + timedelta(days=i) for i in range(7)]  # 週一到週日
BEFORE = DAYS[0] - timedelta(days=1)
PCT = {"fg_pct": 0.5, "ft_pct": 0.8, "tp_pct": 0.4}
ANY = "PG,SG,SF,PF,C"


def stats(**kw) -> np.ndarray:
    v = np.zeros(S)
    for k, val in kw.items():
        v[STAT_COLUMNS.index(k)] = val
    return v


def make(teams, per_game, *, as_of=BEFORE, scheduled=None, actual=None, out_until=None, opponents=None,
         free_agents=(), tau2=1.0, rank=None) -> weekly.WeekInputs:
    ids = [p for members in teams.values() for p in members] + list(free_agents)
    return weekly.WeekInputs(
        days=DAYS, as_of=as_of, teams=teams,
        opponents={"A": "B", "B": "A"} if opponents is None else opponents,
        per_game=per_game, rank=rank or {p: float(i) for i, p in enumerate(ids)},
        eligibility={p: eligible(ANY) for p in ids},
        scheduled={d: set(ids) for d in DAYS} if scheduled is None else scheduled,
        out_until=out_until or {}, actual=actual or {}, pct=PCT, tau2=np.full(C, tau2),
        free_agents=list(free_agents))


def team(results, name) -> weekly.TeamWeek:
    return next(t for t in results if t.team == name)


def test_linear_matches_hand_calculation():
    t = stats(fgm=6, fga=10, ftm=3, fta=5, tpm=3, tpa=5, pts=20, reb=4, tov=3, dd=1)
    x = dict(zip(CATEGORIES, weekly.linear(t, PCT)))
    assert x["fg_pct"] == pytest.approx(1.0) and x["ft_pct"] == pytest.approx(-1.0) and x["tp_pct"] == pytest.approx(1.0)
    assert (x["pts"], x["reb"], x["tov"], x["dd"], x["ast"]) == (20.0, 4.0, -3.0, 1.0, 0.0)
    assert weekly.linear(np.stack([t, 2 * t]), PCT).shape == (2, C)


def test_league_pct_weights_by_projected_games():
    df = pd.DataFrame([stats(fgm=5, fga=10), stats(fgm=1, fga=10), stats(fgm=10, fga=10)],
                      index=["p1", "p2", "p3"], columns=list(STAT_COLUMNS))
    pct = weekly.league_pct(df, pd.Series({"p1": 10.0, "p2": 30.0, "p3": 82.0}), ["p1", "p2"])
    assert pct["fg_pct"] == pytest.approx((50 + 30) / (100 + 300)) and pct["ft_pct"] == 0.0


def test_game_variance_divides_weekly_variance_by_games_per_week():
    rows = [{"season": 2026, "week_num": w, "player_id": "a", "games_played": 3 + w % 2,
             **{c: float(w % 3) for c in STAT_COLUMNS}} for w in range(1, 17)]
    rows += [{"season": 2026, "week_num": w, "player_id": "short", "games_played": 10,
              **{c: 9.0 * w for c in STAT_COLUMNS}} for w in range(1, 4)]
    pw = pd.DataFrame(rows)
    tau2 = weekly.game_variance(pw)
    expected = weekly.weekly_variance(pw)
    assert tau2.tolist() == pytest.approx([expected[c] / 3.5 for c in CATEGORIES])


def test_past_days_use_actual_and_future_days_use_projection():
    actual = {DAYS[0]: {"a": stats(pts=30)}, DAYS[1]: {"a": stats(pts=10)}, DAYS[2]: {"a": stats(pts=5)}}
    inp = make({"A": ["a"], "B": ["b"]}, {"a": stats(pts=20), "b": stats(pts=20)}, as_of=DAYS[2], actual=actual)
    a = team(weekly.compute(inp), "A")
    pts = CATEGORIES.index("pts")
    assert (a.played, a.remaining) == (3, 4)  # as_of 當天已有實際紀錄就用實際
    assert a.actual[STAT_COLUMNS.index("pts")] == 45 and a.projected[STAT_COLUMNS.index("pts")] == 45 + 4 * 20
    b = team(weekly.compute(inp), "B")
    assert (b.played, b.remaining) == (0, 5)  # b 前兩天沒有實際數據：沒上場
    assert b.lineup[DAYS[0]] == {"b": "BN"} and b.lineup[DAYS[3]] == {"b": "PG"}
    assert a.win_probs[pts] == pytest.approx(norm.cdf((45 + 80 - 100) / np.sqrt(9)))


def test_traded_player_counts_past_box_scores_and_current_team_schedule():
    # 週中被交易：已發生日依實際 box score（不論當時球隊），未發生日依目前球隊的賽程
    scheduled = {d: ({"t"} if d >= DAYS[3] else set()) | {"b"} for d in DAYS}
    inp = make({"A": ["t"], "B": ["b"]}, {"t": stats(pts=10), "b": stats(pts=10)}, as_of=DAYS[2],
               actual={DAYS[0]: {"t": stats(pts=7)}}, scheduled=scheduled)
    t = team(weekly.compute(inp), "A")
    assert (t.played, t.remaining) == (1, 4)
    assert DAYS[1] not in [d for d, s in t.lineup.items() if s] and t.lineup[DAYS[0]] == {"t": "PG"}


def test_injured_player_sits_until_return_date():
    inp = make({"A": ["a", "x"], "B": ["b"]}, {p: stats(pts=10) for p in ("a", "x", "b")}, out_until={"x": DAYS[3]},
               opponents={})
    a = team(weekly.compute(inp), "A")
    assert all(a.lineup[d]["x"] == "BN" for d in DAYS[:3]) and all(a.lineup[d]["x"] != "BN" for d in DAYS[3:])
    assert a.remaining == 7 + 4


def test_player_without_projection_is_zero_and_ranked_last():
    ids = [f"p{i}" for i in range(10)]
    inp = make({"A": ids + ["ghost"], "B": ["b"]}, {p: stats(pts=10) for p in ids + ["b"]}, opponents={})
    a = team(weekly.compute(inp), "A")
    assert all(a.lineup[d]["ghost"] == "BN" for d in DAYS)
    assert a.projected[STAT_COLUMNS.index("pts")] == 10 * 10 * 7


def test_probs_decided_by_actual_when_no_games_remain():
    inp = make({"A": ["a"], "B": ["b"]}, {})
    a = weekly.Totals(stats(pts=30, fgm=5, fga=10, tov=2), np.zeros(S), 3, 0)
    b = weekly.Totals(stats(pts=20, fgm=6, fga=10, tov=2), np.zeros(S), 3, 0)
    p = dict(zip(CATEGORIES, weekly.category_probs(inp, a, b)))
    assert (p["pts"], p["fg_pct"], p["tov"], p["ft_pct"]) == (1.0, 0.0, 0.5, 0.5)


def test_fewer_remaining_games_is_more_certain():
    inp = make({"A": ["a"], "B": ["b"]}, {})
    lead = stats(pts=10)
    many = weekly.category_probs(inp, weekly.Totals(lead, np.zeros(S), 0, 20), weekly.Totals(np.zeros(S), np.zeros(S), 0, 20))
    few = weekly.category_probs(inp, weekly.Totals(lead, np.zeros(S), 0, 2), weekly.Totals(np.zeros(S), np.zeros(S), 0, 2))
    pts = CATEGORIES.index("pts")
    assert 0.5 < many[pts] < few[pts] < 1.0


def test_recommendation_benches_least_valuable_and_keeps_locked_days():
    mine = [f"a{i}" for i in range(10)] + ["tov"]
    theirs = [f"b{i}" for i in range(10)]
    per_game = {p: stats(pts=10, tov=1) for p in mine + theirs} | {"tov": stats(tov=10)}
    rank = {"tov": 0.0} | {p: float(i + 1) for i, p in enumerate(mine[:-1] + theirs)}  # tov 每場排名最高
    inp = make({"A": mine, "B": theirs}, per_game, as_of=DAYS[0], rank=rank, tau2=4.0)
    a = team(weekly.compute(inp), "A")
    assert a.recommended
    assert a.lineup[DAYS[0]]["tov"] != "BN" and a.lineup[DAYS[0]]["a9"] == "BN"  # as_of 當天已鎖定：依價值
    assert all(a.lineup[d]["tov"] == "BN" for d in DAYS[1:])                      # 之後依 ΔE 坐板凳
    assert all(sum(s != "BN" for s in a.lineup[d].values()) == 10 for d in DAYS)
    b = team(weekly.compute(inp), "B")
    assert b.recommended and b.expected_wins == pytest.approx(float(b.win_probs.sum()))


def test_opponent_lineup_is_by_value_in_my_perspective():
    mine = ["a"]
    theirs = [f"b{i}" for i in range(10)] + ["tov"]
    per_game = {p: stats(pts=10, tov=1) for p in mine + theirs} | {"tov": stats(tov=10)}
    rank = {"tov": 0.0} | {p: float(i + 1) for i, p in enumerate(mine + theirs[:-1])}
    inp = make({"A": mine, "B": theirs}, per_game, rank=rank)
    a = team(weekly.compute(inp), "A")
    tov = CATEGORIES.index("tov")
    # 對手依價值排：tov 每天先發，對手 7 天 TO ＝ 9 × 7 × 1 + 7 × 10
    expected = norm.cdf((-7 - (-(9 * 7 + 70))) / np.sqrt((7 + 70) * 1.0))
    assert a.win_probs[tov] == pytest.approx(expected)


def test_team_without_opponent_only_gets_lineup():
    inp = make({"A": ["a"], "B": ["b"]}, {"a": stats(pts=10), "b": stats(pts=10)}, opponents={}, free_agents=["f"])
    a = team(weekly.compute(inp), "A")
    assert a.opponent is None and a.win_probs is None and a.expected_wins is None and not a.recommended
    assert a.streams.empty and a.remaining == 7


def test_build_inputs_from_frames():
    week = LeagueWeek(2027, 3, DAYS[0], DAYS[-1], False)
    rosters = pd.DataFrame([
        {"team": "A", "player_id": "a", "name": "a", "yahoo_positions": "PG,SG", "slot": "PG"},
        {"team": "A", "player_id": "hurt", "name": "h", "yahoo_positions": "C", "slot": "IL"},
        {"team": "B", "player_id": "b", "name": "b", "yahoo_positions": "C", "slot": "C"},
    ])
    league = League("A", rosters)
    proj = pd.DataFrame([dict.fromkeys(PROJECTION_COLUMNS, 1.0) | {"player_id": p, "position": "G", "adjusted": False,
                                                                   "games": 50.0, "fgm": 4.0, "fga": 10.0, "dd_rate": 0.25}
                         for p in ("a", "hurt", "b", "f", "cut")])
    proj.loc[proj["player_id"] == "hurt", "fgm"] = 10.0
    values = pd.DataFrame({"player_id": ["a", "b", "f", "cut"], "per_game_rank": [2, 1, 3, None]})
    players = pd.DataFrame({"player_id": ["a", "hurt", "b", "f", "cut"], "display_name": list("ahbfc"),
                            "current_team_id": ["1", "1", "2", "2", "1"], "position": ["G", "C", "C", "C", None],
                            "on_current_roster": [True, True, True, True, False]})
    schedule = pd.DataFrame({"season": 2027, "game_date": [DAYS[0], DAYS[1], DAYS[1]], "team_id": ["1", "1", "2"]})
    games = frame([game("a", DAYS[0], 2027, pts=12, dd=1), game("b", DAYS[0], 2027, team_id="9", pts=8),
                   game("b", DAYS[1], 2027, minutes=0), game("a", DAYS[2], 2027, pts=99),
                   game("a", BEFORE, 2027, pts=50)])
    adjustments = pd.DataFrame({"return_date": [DAYS[4], None], "minutes": [None, 20.0]}, index=["f", "b"])
    inp = weekly.build_inputs(week, DAYS[1], league, {"A": "B", "B": "A"}, proj, values, players, schedule, games,
                              adjustments, np.full(C, 2.0))
    assert inp.days == DAYS and inp.teams == {"A": ["a"], "B": ["b"]}
    assert inp.per_game["a"][STAT_COLUMNS.index("dd")] == 0.25
    assert inp.rank == {"a": 2.0, "b": 1.0, "f": 3.0}
    assert inp.eligibility["a"] == eligible("PG,SG") and inp.eligibility["f"] == eligible("C")  # 自由球員用 ESPN 位置
    assert inp.eligibility["cut"] == {"Util"}
    assert inp.scheduled[DAYS[0]] == {"a", "hurt"} and inp.scheduled[DAYS[1]] == {"a", "hurt", "b", "f"}
    assert inp.scheduled[DAYS[2]] == set()  # cut 不在 NBA 名單上
    assert set(inp.actual) == {DAYS[0]} and set(inp.actual[DAYS[0]]) == {"a", "b"}  # 只取本週、as_of 以前、有上場
    assert inp.actual[DAYS[0]]["a"][STAT_COLUMNS.index("pts")] == 12
    assert inp.out_until == {"f": DAYS[4]} and not inp.available("f", DAYS[3]) and inp.available("f", DAYS[4])
    assert inp.pct["fg_pct"] == pytest.approx(0.4)  # IL 的 hurt 不計入聯盟命中率
    assert inp.free_agents == ["f"] and inp.tau2.tolist() == [2.0] * C
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_weekly.py -q`
Expected: FAIL——`ImportError: cannot import name 'weekly' from 'analysis'`。

- [ ] **Step 3: 實作**

`analysis/weekly.py`：

```python
"""每週對戰與先發安排（子專案 D，spec docs/superpowers/specs/2026-10-04-weekly-matchup-design.md §4）。
以本週對單一對手的預期勝類數 E 為目標：已發生日用實際數據，未發生日用每場預測；12 隊各以自己為我方算一次。"""
from dataclasses import dataclass
from datetime import date
from typing import NamedTuple

import numpy as np
import pandas as pd

from analysis.backtest_moves import outcomes
from analysis.calendar import LeagueWeek
from analysis.categories import CATEGORIES, NEGATIVE, PCT, STAT_COLUMNS
from analysis.league import League
from analysis.lineup import BENCH, by_value, eligible, trim
from analysis.matchup import win_probs
from analysis.valuation import MIN_WEEKS, weekly_variance

_IDX = {c: i for i, c in enumerate(STAT_COLUMNS)}
_ZERO = np.zeros(len(STAT_COLUMNS))
STREAM_COLUMNS = ["add", "drop", "add_games", "delta", "gain_cat", "loss_cat"]


@dataclass(frozen=True)
class WeekInputs:
    days: list[date]
    as_of: date
    teams: dict[str, list[str]]                 # 每隊非 IL 球員，名單順序
    opponents: dict[str, str]                   # 對手未定的隊不在內
    per_game: dict[str, np.ndarray]             # 每場預測（STAT_COLUMNS）；沒有預測的球員不在內
    rank: dict[str, float]                      # 每場排名；沒有的球員排最後
    eligibility: dict[str, frozenset[str]]
    scheduled: dict[date, set[str]]             # 當天所屬球隊有比賽的球員（目前在 NBA 名單上）
    out_until: dict[str, date]                  # 傷病調整檔的復出日：該日之前不上場
    actual: dict[date, dict[str, np.ndarray]]   # 已有實際數據（上場時間 > 0）的球員 × 日
    pct: dict[str, float]                       # 聯盟命中率（命中率類線性化用）
    tau2: np.ndarray                            # k_D × τ²_game，各類
    free_agents: list[str]

    def available(self, player: str, day: date) -> bool:
        back = self.out_until.get(player)
        return back is None or day >= back


class Totals(NamedTuple):
    actual: np.ndarray   # 已發生的先發實際總量（STAT_COLUMNS）
    future: np.ndarray   # 未發生的先發預測總量
    played: int          # 已發生的先發場次
    remaining: int       # 未發生的先發場次（n）


@dataclass(frozen=True)
class TeamWeek:
    team: str
    opponent: str | None
    lineup: dict[date, dict[str, str]]   # 每天列在陣容表的球員 → 格子或 BN
    recommended: bool                    # as_of 之後的陣容是否為 §4.3 的建議（有對手的隊為 True）
    actual: np.ndarray                   # 已發生的先發實際總量
    projected: np.ndarray                # 本週預估總量（實際＋未發生的先發預測）
    played: int
    remaining: int
    win_probs: np.ndarray | None         # 各類勝率；對手未定為 None
    expected_wins: float | None
    streams: pd.DataFrame                # STREAM_COLUMNS


def linear(totals, pct: dict[str, float]) -> np.ndarray:
    """STAT_COLUMNS 總量 (..., S) → 各類線性化數量 (..., C)：計數類原值（TO 取負）、命中率類 投進 − 聯盟命中率 × 出手。"""
    t = np.asarray(totals, dtype=float)
    cols = []
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            cols.append(t[..., _IDX[mk]] - pct[cat] * t[..., _IDX[att]])
        else:
            cols.append(-t[..., _IDX[cat]] if cat in NEGATIVE else t[..., _IDX[cat]])
    return np.stack(cols, axis=-1)


def league_pct(stats: pd.DataFrame, games: pd.Series, pool) -> dict[str, float]:
    """聯盟命中率（spec §4.2）：pool 球員的每場預測以預測場數加權，同 C 以週量加總。"""
    pool = list(pool)
    total = stats.loc[pool].mul(games.loc[pool], axis=0).sum()
    return {cat: float(total[mk] / total[att]) if total[att] > 0 else 0.0 for cat, (mk, att) in PCT.items()}


def game_variance(player_weeks: pd.DataFrame) -> np.ndarray:
    """每場 τ²_game,c ＝ τ²_week,c ÷ ḡ（spec §4.2）；ḡ 為同一批球員週（同季出賽 ≥ MIN_WEEKS 週）的平均每週出賽場數。"""
    tau2 = weekly_variance(player_weeks)
    sizes = player_weeks.groupby(["season", "player_id"])["week_num"].transform("size")
    games = player_weeks.loc[sizes >= MIN_WEEKS, "games_played"].astype(float).mean()
    return np.array([tau2[c] for c in CATEGORIES], dtype=float) / games


def build_inputs(week: LeagueWeek, as_of: date, league: League, opponents: dict[str, str], proj: pd.DataFrame,
                 values: pd.DataFrame, players: pd.DataFrame, schedule: pd.DataFrame, games: pd.DataFrame,
                 adjustments: pd.DataFrame, tau2: np.ndarray) -> WeekInputs:
    """整理一週的計算輸入（spec §3.3、§4.1）。schedule 為 mart.fct_team_game（含未開打），games 為 fct_player_game 逐場，
    adjustments 為 active_adjustments 的結果，tau2 為 k_D × τ²_game。"""
    p = proj.set_index("player_id")
    stats = p.rename(columns={"dd_rate": "dd"})[list(STAT_COLUMNS)].astype(float)
    teams = league.active()
    pool = [q for ids in teams.values() for q in ids if q in stats.index]
    roster = players[players["on_current_roster"].astype(bool)]
    team_of = dict(zip(roster["player_id"], roster["current_team_id"]))
    playing: dict[date, set[str]] = {}
    for day, team in zip(schedule["game_date"], schedule["team_id"]):
        playing.setdefault(day, set()).add(team)
    done = games[(games["game_date"] >= week.start) & (games["game_date"] <= min(as_of, week.end)) & (games["minutes"] > 0)]
    actual: dict[date, dict[str, np.ndarray]] = {}
    for pid, day, row in zip(done["player_id"], done["game_date"], done[list(STAT_COLUMNS)].to_numpy(dtype=float)):
        actual.setdefault(day, {})[pid] = row
    eligibility = {pid: eligible(pos) for pid, pos in zip(players["player_id"], players["position"].fillna(""))}
    eligibility |= {r.player_id: eligible(r.yahoo_positions) for r in league.rosters.itertuples(index=False)}
    return WeekInputs(
        days=week.days,
        as_of=as_of,
        teams=teams,
        opponents=opponents,
        per_game=dict(zip(stats.index, stats.to_numpy())),
        rank={pid: float(r) for pid, r in zip(values["player_id"], values["per_game_rank"]) if pd.notna(r)},
        eligibility=eligibility,
        scheduled={d: {pid for pid, t in team_of.items() if t in playing.get(d, ())} for d in week.days},
        out_until={pid: d for pid, d in adjustments["return_date"].items() if d is not None and pd.notna(d)},
        actual=actual,
        pct=league_pct(stats, p["games"].astype(float), pool),
        tau2=np.asarray(tau2, dtype=float),
        free_agents=sorted((set(stats.index) & set(roster["player_id"])) - set(league.rosters["player_id"])),
    )


def _candidates(inp: WeekInputs, ids: list[str], day: date) -> list[str]:
    """當天可上場的人（spec §4.3）：已有實際數據者；as_of 起另加球隊有比賽且不在傷病缺陣期間者。"""
    done = inp.actual.get(day, {})
    if day < inp.as_of:
        return [p for p in ids if p in done]
    return [p for p in ids if p in done or (p in inp.scheduled.get(day, ()) and inp.available(p, day))]


def _totals(inp: WeekInputs, plan: dict[date, dict[str, str]]) -> Totals:
    actual, future = np.zeros(len(STAT_COLUMNS)), np.zeros(len(STAT_COLUMNS))
    played = remaining = 0
    for day, slots in plan.items():
        done = inp.actual.get(day, {})
        for p in slots:
            if p in done:
                actual += done[p]
                played += 1
            else:
                future += inp.per_game.get(p, _ZERO)
                remaining += 1
    return Totals(actual, future, played, remaining)


def category_probs(inp: WeekInputs, a: Totals, b: Totals) -> np.ndarray:
    """A 對 B 各類勝率（spec §4.2）：不確定性只來自未發生的場次；雙方都沒有剩餘場次時依實際數據判定。"""
    if a.remaining + b.remaining == 0:
        return outcomes(a.actual, b.actual)
    return win_probs(linear(a.actual + a.future, inp.pct), a.remaining,
                     linear(b.actual + b.future, inp.pct), b.remaining, inp.tau2)


def recommend(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]], theirs: Totals) -> dict[date, dict[str, str]]:
    """我方建議（spec §4.3）：as_of 之後由早到晚逐日一次，候選人超過可上場上限時以 trim 移除 E 下降最少的球員。"""
    plan = dict(plan)
    for day in inp.days:
        if day <= inp.as_of:
            continue

        def score(starters: list[str]) -> float:
            trial = plan | {day: dict.fromkeys(starters, "")}
            return float(category_probs(inp, _totals(inp, trial), theirs).sum())

        plan[day] = trim(_candidates(inp, ids, day), inp.eligibility, score)
    return plan


def _no_streams() -> pd.DataFrame:
    return pd.DataFrame(columns=STREAM_COLUMNS)


def _listing(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]]) -> dict[date, dict[str, str]]:
    """陣容表（spec §5.1）：每天每位當天有比賽（球隊有賽程或已有實際數據）的非 IL 球員；先發給格子，其餘 BN。"""
    return {day: {p: plan[day].get(p, BENCH) for p in ids
                  if p in plan[day] or p in inp.scheduled.get(day, ()) or p in inp.actual.get(day, {})}
            for day in inp.days}


def team_week(inp: WeekInputs, team: str, base: dict[str, dict[date, dict[str, str]]],
              valued: dict[str, Totals]) -> TeamWeek:
    """一隊的本週結果：對手依價值排；我方 as_of 之後依 §4.3 建議；對手未定時只依價值排（spec §4.6）。"""
    ids, opponent = inp.teams[team], inp.opponents.get(team)
    if opponent is None:
        t = valued[team]
        return TeamWeek(team, None, _listing(inp, ids, base[team]), False, t.actual, t.actual + t.future,
                        t.played, t.remaining, None, None, _no_streams())
    theirs = valued[opponent]
    plan = recommend(inp, ids, base[team], theirs)
    mine = _totals(inp, plan)
    probs = category_probs(inp, mine, theirs)
    return TeamWeek(team, opponent, _listing(inp, ids, plan), True, mine.actual, mine.actual + mine.future,
                    mine.played, mine.remaining, probs, float(probs.sum()), _no_streams())


def compute(inp: WeekInputs) -> list[TeamWeek]:
    """12 隊各以自己為我方算一次（spec §1），依 inp.teams 的順序。"""
    base = {team: {day: by_value(_candidates(inp, ids, day), inp.rank, inp.eligibility) for day in inp.days}
            for team, ids in inp.teams.items()}
    valued = {team: _totals(inp, plan) for team, plan in base.items()}
    return [team_week(inp, team, base, valued) for team in inp.teams]
```

說明：
- 已發生日（`< as_of`）的候選人只有當天有實際數據（上場時間 > 0）的球員；`as_of` 起另加「球隊有比賽、不在傷病缺陣期間」的球員。`as_of` 當天已有實際數據的球員用實際（spec §4.1 表）。
- 陣容在內部以「先發球員 → 格子」的 dict 表示（`plan[day]`），`_listing` 最後才補上坐板凳的人。
- `recommend` 只動 `day > as_of` 的日子，`as_of` 當天與之前一律依價值（已鎖定）。對手陣容一律依價值，因此每隊的 E 都是「自己的建議陣容 vs 對手依價值排」。

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_weekly.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add analysis/weekly.py tests/test_analysis_weekly.py
git commit -m "feat(matchup): compute weekly category odds and daily lineups for every team

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Streaming 建議

**Files:**
- Modify: `analysis/weekly.py`（新增常數與 `streams`；`team_week` 改呼叫 `streams`）
- Test: `tests/test_analysis_weekly.py`

**Interfaces:**
- Consumes: Task 3 的 `WeekInputs`、`Totals`、`_totals`、`_candidates`、`category_probs`、`linear`、`_no_streams`、`STREAM_COLUMNS`；Task 2 `by_value`。
- Produces:
  - `STREAM_SHORTLIST = 30`、`STREAM_TOP = 10`。
  - `streams(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]], theirs: Totals) -> pd.DataFrame`：欄位 `STREAM_COLUMNS`，依 `delta` 由大到小、最多 `STREAM_TOP` 列、`delta > 0`；`add_games` 為 int；`gain_cat`／`loss_cat` 為類別名稱或 `None`。
  - 有對手的隊 `TeamWeek.streams` 為 `streams(...)` 的結果。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_weekly.py` 檔尾新增：

```python
def stream_league(free_agents: dict[str, np.ndarray], **kw) -> weekly.WeekInputs:
    mine, theirs = ["a0", "a1", "weak"], ["b0", "b1", "b2"]
    per_game = {p: stats(pts=10, reb=5) for p in mine + theirs} | {"weak": stats(pts=2, reb=1)} | free_agents
    return make({"A": mine, "B": theirs}, per_game, free_agents=sorted(free_agents), **kw)


def test_streams_rank_clearly_better_free_agent_first():
    inp = stream_league({"star": stats(pts=40, reb=15), "ok": stats(pts=15, reb=6), "bad": stats(pts=1)})
    out = team(weekly.compute(inp), "A").streams
    assert list(out.columns) == weekly.STREAM_COLUMNS
    assert out["add"].tolist() == ["star", "ok"]  # bad 的 ΔE ≤ 0 不列
    first = out.iloc[0]
    assert first["drop"] == "weak" and first["add_games"] == 7 and first["delta"] > out.iloc[1]["delta"] > 0
    assert first["gain_cat"] in ("pts", "reb") and first["loss_cat"] is None


def test_new_signing_cannot_play_on_as_of_day():
    scheduled = {d: {"a0", "a1", "weak", "b0", "b1", "b2"} for d in DAYS}
    scheduled[DAYS[3]].add("star")  # star 只有 as_of 當天有比賽
    inp = stream_league({"star": stats(pts=40, reb=15)}, as_of=DAYS[3], scheduled=scheduled)
    a = team(weekly.compute(inp), "A")
    assert a.streams.empty and "star" not in a.lineup[DAYS[3]]


def test_streams_keep_top_ten_by_delta():
    inp = stream_league({f"f{i:02d}": stats(pts=3 + i, reb=2) for i in range(15)}, tau2=50.0)
    out = team(weekly.compute(inp), "A").streams
    assert len(out) == weekly.STREAM_TOP and out["delta"].is_monotonic_decreasing
    assert out["add"].iloc[0] == "f14" and (out["delta"] > 0).all()


def test_injured_free_agent_counts_only_games_after_return():
    inp = stream_league({"star": stats(pts=40, reb=15)}, out_until={"star": DAYS[5]})
    out = team(weekly.compute(inp), "A").streams
    assert out["add_games"].tolist() == [2]
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_weekly.py -q`
Expected: FAIL——`test_streams_rank_clearly_better_free_agent_first`（`assert [] == ['star', 'ok']`）、`test_streams_keep_top_ten_by_delta`、`test_injured_free_agent_counts_only_games_after_return`；其餘 PASS。

- [ ] **Step 3: 實作**

`analysis/weekly.py`：

在 `_ZERO = np.zeros(len(STAT_COLUMNS))` 之後新增兩行：

```python
STREAM_SHORTLIST = 30
STREAM_TOP = 10
```

在 `_no_streams` 之後（`_listing` 之前）新增：

```python
def streams(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]], theirs: Totals) -> pd.DataFrame:
    """Streaming（spec §4.4）。plan 為我方依價值排的陣容，是 ΔE 的比較基準；新簽球員從 as_of + 1 起才上場。
    第 1 步：自由球員剩餘場次全部先發、被丟球員剩餘先發全部移除，取 ΔE 前 STREAM_SHORTLIST 名自由球員；
    第 2 步：這些人 × 每位可丟球員，受影響的日子依價值重排後重算 ΔE。每位自由球員只留最佳丟人，取 ΔE > 0 的前 STREAM_TOP 名。"""
    future = [d for d in inp.days if d > inp.as_of]
    fa = [f for f in inp.free_agents if f in inp.per_game]
    if not future or not fa or not ids:
        return _no_streams()
    base = _totals(inp, plan)
    base_probs = category_probs(inp, base, theirs)
    open_days = {f: [d for d in future if f in inp.scheduled.get(d, ()) and inp.available(f, d)] for f in fa}
    add_games = np.array([len(open_days[f]) for f in fa], dtype=float)
    drop_games = np.array([sum(p in plan[d] for d in future) for p in ids], dtype=float)
    add = np.array([inp.per_game[f] for f in fa]) * add_games[:, None]
    drop = np.array([inp.per_game.get(p, _ZERO) for p in ids]) * drop_games[:, None]
    total = base.actual + base.future + add[:, None, :] - drop[None, :, :]
    n = base.remaining + add_games[:, None] - drop_games[None, :]
    rough = win_probs(linear(total, inp.pct), n, linear(theirs.actual + theirs.future, inp.pct), theirs.remaining,
                      inp.tau2).sum(axis=-1)
    rows = []
    for i in np.argsort(-rough.max(axis=1), kind="stable")[:STREAM_SHORTLIST]:
        f = fa[i]
        for p in ids:
            roster = [q for q in ids if q != p] + [f]
            trial = dict(plan)
            for d in future:
                if p in plan[d] or d in open_days[f]:
                    trial[d] = by_value(_candidates(inp, roster, d), inp.rank, inp.eligibility)
            probs = category_probs(inp, _totals(inp, trial), theirs)
            rows.append({"add": f, "drop": p, "add_games": len(open_days[f]),
                         "delta": float(probs.sum() - base_probs.sum()), "change": probs - base_probs})
    out = pd.DataFrame(rows).sort_values("delta", ascending=False, kind="mergesort").drop_duplicates("add")
    out = out[out["delta"] > 0].head(STREAM_TOP).reset_index(drop=True)
    out["gain_cat"] = [CATEGORIES[int(c.argmax())] if c.max() > 0 else None for c in out["change"]]
    out["loss_cat"] = [CATEGORIES[int(c.argmin())] if c.min() < 0 else None for c in out["change"]]
    return out[STREAM_COLUMNS]
```

`team_week` 最後一行的 `_no_streams())` 改為 `streams(inp, ids, base[team], theirs))`，即：

```python
    return TeamWeek(team, opponent, _listing(inp, ids, plan), True, mine.actual, mine.actual + mine.future,
                    mine.played, mine.remaining, probs, float(probs.sum()), streams(inp, ids, base[team], theirs))
```

說明：ΔE 的比較基準是「目前名單、未來日子依價值排」（`base[team]`），與第 2 步「換人後依價值重排」同一種排法；第 2 步只重排「被丟的人原本先發」或「新簽球員可上場」的日子，其餘日子的陣容不會變。

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_weekly.py tests/test_analysis_lineup.py -q`
Expected: PASS。

- [ ] **Step 5: Commit**

```bash
git add analysis/weekly.py tests/test_analysis_weekly.py
git commit -m "feat(matchup): suggest free-agent streams by change in weekly expected wins

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: 對戰勝率校準回測與 `nba-analysis backtest-matchup`

**Files:**
- Create: `analysis/backtest_matchup.py`
- Modify: `analysis/cli.py`（import 與 `backtest-matchup` 指令）
- Modify: `README.md`
- Test: `tests/test_analysis_backtest_matchup.py`、`tests/test_analysis_cli.py`

**Interfaces:**
- Consumes: Task 2 `by_value`、`eligible`；Task 3 `linear`、`league_pct`、`game_variance`；既有 `analysis.backtest_moves` 的 `K_GRID`、`LEAGUES`、`MAX_GAP`、`MIN_BIN`、`POOL_TOP`、`ROSTER_SIZE`、`SEED`、`TEAMS`、`_best_k`、`_brier`、`_probs`、`calibration`、`outcomes`；`analysis.backtest` 的 `BACKTEST_TARGETS`、`_table`；`analysis.projection` 的 `project`、`primary_positions`、`ProjectionParams`、`TRAIN_SEASONS`；`analysis.valuation` 的 `value_players`、`add_per_game`、`weekly_variance`；`analysis.data` 的 `load_games`、`load_bios`、`load_openers`、`load_week_counts`、`load_player_weeks`、`load_schedule`、`load_fantasy_weeks`。
- Produces:
  - `CHECKPOINTS = (0, 3)`（第 1 天開始前、第 4 天開始前）、`CHECKPOINT_NAMES`。
  - `SeasonInputs`（frozen dataclass）、`season_inputs(games, bios, opener, season, params, weeks_count, player_weeks, schedule, fantasy_weeks) -> SeasonInputs`。
  - `league_samples(season: SeasonInputs, rng) -> dict[int, tuple[np.ndarray, np.ndarray]]`：每個檢查點的 `(z, 實際結果)`。
  - `run_backtest_matchup(conn, report_dir: Path, params_path: Path, run_date: date, targets=BACKTEST_TARGETS, leagues: int | None = None) -> tuple[dict, bool, Path]`：summary 鍵為 `variance_scale`、`brier`、`baseline`、`max_gap`、`passed`。
  - CLI：`nba-analysis backtest-matchup`，未通過時結束碼 1。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_backtest_matchup.py`：

```python
import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
from scipy.stats import norm

from analysis import backtest_matchup as bmx
from analysis.categories import CATEGORIES, STAT_COLUMNS
from analysis.lineup import eligible
from tests.analysis_support import frame, game

C, S = len(CATEGORIES), len(STAT_COLUMNS)
START = date(2025, 10, 20)


def tiny_season(monkeypatch, projected_scale: float = 1.0) -> bmx.SeasonInputs:
    """4 隊 × 3 人、2 週；每人每天都上場、實際數據固定，每場預測 ＝ 實際 × projected_scale。"""
    monkeypatch.setattr(bmx, "TEAMS", 4)
    monkeypatch.setattr(bmx, "ROSTER_SIZE", 3)
    ids = [f"p{i:02d}" for i in range(12)]
    rows = {}
    for i, p in enumerate(ids):
        v = np.zeros(S)
        for c, val in {"pts": i + 1, "reb": (i * 7) % 12 + 1, "ast": (i * 5) % 12 + 1, "fgm": 4, "fga": 10}.items():
            v[STAT_COLUMNS.index(c)] = val
        rows[p] = v
    stats = pd.DataFrame(rows, index=list(STAT_COLUMNS)).T * projected_scale
    weeks = [[START + timedelta(days=7 * w + d) for d in range(7)] for w in range(2)]
    days = [d for week in weeks for d in week]
    return bmx.SeasonInputs(
        ranked=ids, stats=stats, games=pd.Series(82.0, index=ids), rank={p: float(i) for i, p in enumerate(ids)},
        eligibility={p: eligible("PG,SG,SF,PF,C") for p in ids}, weeks=weeks, playing={d: {"1"} for d in days},
        actual={d: dict(rows) for d in days}, team_at={w[c]: dict.fromkeys(ids, "1") for w in weeks for c in bmx.CHECKPOINTS},
        tau2=np.ones(C))


def test_league_samples_perfect_projection_beats_baseline(monkeypatch):
    out = bmx.league_samples(tiny_season(monkeypatch), np.random.default_rng(0))
    assert set(out) == set(bmx.CHECKPOINTS)
    for z, actual in out.values():
        assert z.shape == actual.shape == (2 * 2 * C,)  # 2 週 × 2 組 × 11 類
        brier, base = np.mean((norm.cdf(z) - actual) ** 2), np.mean((0.5 - actual) ** 2)
        assert brier < base


def test_checkpoint_after_three_days_uses_actual(monkeypatch):
    out = bmx.league_samples(tiny_season(monkeypatch, projected_scale=0.0), np.random.default_rng(0))
    assert (out[0][0] == 0).all()  # 預測全為 0：週初沒有資訊
    assert (out[3][0] != 0).any()  # 前 3 天的實際數據已拉開差距


def test_run_backtest_matchup_end_to_end(monkeypatch, tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                 "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"}}))
    ids = [f"p{i:03d}" for i in range(200)]
    proj = pd.DataFrame({"player_id": ids, "games": 20.0, "minutes": 30.0, "position": "G", "adjusted": False})
    rng = np.random.default_rng(0)
    for c in ("fga", "fta", "tpa", "pts", "reb", "ast", "stl", "blk", "tov"):
        proj[c] = rng.uniform(0.5, 10.0, 200)
    proj["fgm"], proj["ftm"], proj["tpm"] = proj["fga"] * 0.45, proj["fta"] * 0.8, proj["tpa"] * 0.35
    proj["dd_rate"] = rng.uniform(0, 0.5, 200)
    days = [START + timedelta(days=d) for d in range(7)]
    games = frame([game(p, date(2025, 4, 1), 2025, position="F") for p in ids] +
                  [game(p, d, 2026, pts=int(proj.loc[i, "pts"] * 2), reb=i % 9) for i, p in enumerate(ids) for d in days])
    monkeypatch.setattr(bmx, "LEAGUES", 2)
    monkeypatch.setattr(bmx.wh, "load_games", lambda c: games)
    monkeypatch.setattr(bmx.wh, "load_bios", lambda c: pd.DataFrame())
    monkeypatch.setattr(bmx.wh, "load_openers", lambda c: {2026: START})
    monkeypatch.setattr(bmx.wh, "load_week_counts", lambda c: {2026: 20})
    monkeypatch.setattr(bmx.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": [2025]}))
    monkeypatch.setattr(bmx.wh, "load_schedule", lambda c: pd.DataFrame({"season": 2026, "game_date": days, "team_id": "1"}))
    monkeypatch.setattr(bmx.wh, "load_fantasy_weeks", lambda c: pd.DataFrame(
        {"season": [2026], "week_num": [1], "start_date": [days[0]], "end_date": [days[-1]]}))
    monkeypatch.setattr(bmx, "project", lambda *a, **k: proj)
    monkeypatch.setattr(bmx, "weekly_variance", lambda window: dict.fromkeys(CATEGORIES, 1.0))
    monkeypatch.setattr(bmx, "game_variance", lambda window: np.ones(C))
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                                       (2026,))
    text = report.read_text()
    assert report.name == "2026-10-04-matchup-calibration.md" and "週初（全部用預測）" in text and "第 4 天開始前" in text
    assert summary["variance_scale"] in bmx.K_GRID and summary["passed"] is passed
    assert ("matchup" in json.loads(params.read_text())) is passed


def _params(tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                 "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"},
                                  "moves": {"variance_scale": 3.0, "report": "r.md"}}))
    return params


def _stub(monkeypatch, sims):
    """每次呼叫 league_samples 依序回傳 sims 中的 {檢查點: (z, actual)}。"""
    for name in ("load_games", "load_bios", "load_player_weeks", "load_schedule", "load_fantasy_weeks"):
        monkeypatch.setattr(bmx.wh, name, lambda c: None)
    monkeypatch.setattr(bmx.wh, "load_openers", lambda c: {2025: date(2024, 10, 22), 2026: date(2025, 10, 21)})
    monkeypatch.setattr(bmx.wh, "load_week_counts", lambda c: {2025: 25, 2026: 25})
    monkeypatch.setattr(bmx, "season_inputs", lambda *a: None)
    it = iter(sims)
    monkeypatch.setattr(bmx, "league_samples", lambda season, rng: next(it))


def _overconfident(seed: int, n: int = 20000, true_k: float = 3.0):
    """實際勝率 ＝ Φ(z / √true_k)：k = 1 時預測過度極端。"""
    rng = np.random.default_rng(seed)
    z = rng.normal(0, 2.0, n)
    return z, (rng.uniform(size=n) < norm.cdf(z / np.sqrt(true_k))).astype(float)


def test_run_backtest_matchup_picks_k_and_writes_block(monkeypatch, tmp_path):
    params = _params(tmp_path)
    _stub(monkeypatch, [{0: _overconfident(1), 3: _overconfident(2)}, {0: _overconfident(3), 3: _overconfident(4)}])
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                                       (2025, 2026), leagues=1)
    assert passed and summary["variance_scale"] in (2.5, 3.0, 4.0)
    saved = json.loads(params.read_text())
    assert saved["matchup"] == {"variance_scale": summary["variance_scale"],
                                "report": "docs/backtests/2026-10-04-matchup-calibration.md"}
    assert saved["moves"] == {"variance_scale": 3.0, "report": "r.md"} and "projection" in saved
    text = report.read_text()
    assert "跨季檢查" in text and "k ＝ 1" in text and "池化" in text
    assert text.count("## 檢查點：") == 2


def test_run_backtest_matchup_leaves_params_untouched_when_failing(monkeypatch, tmp_path):
    params = _params(tmp_path)
    before = params.read_text()
    rng = np.random.default_rng(5)
    bad = (rng.normal(0, 2.0, 20000), (rng.uniform(size=20000) < 0.5).astype(float))  # z 與結果無關
    _stub(monkeypatch, [{0: bad, 3: bad}, {0: bad, 3: bad}])
    _, passed, _ = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                            (2025, 2026), leagues=1)
    assert not passed and params.read_text() == before
```

`tests/test_analysis_cli.py` 在 `test_backtest_inseason_exit_code_follows_pass` 之後新增：

```python
def test_backtest_matchup_exit_code_follows_pass(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    outcome = {"passed": False}
    monkeypatch.setattr(cli, "run_backtest_matchup",
                        lambda *a: ({"variance_scale": 3.0}, outcome["passed"], tmp_path / "r.md"))
    failed = runner.invoke(cli.app, ["backtest-matchup"])
    assert failed.exit_code == 1 and "對戰勝率校準明顯偏差；params.json 未更新" in failed.output
    outcome["passed"] = True
    ok = runner.invoke(cli.app, ["backtest-matchup"])
    assert ok.exit_code == 0 and "已更新 matchup 區塊（variance_scale = 3.0）" in ok.output
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_backtest_matchup.py tests/test_analysis_cli.py -q`
Expected: FAIL——`ImportError: cannot import name 'backtest_matchup' from 'analysis'`；`test_backtest_matchup_exit_code_follows_pass` 因 `cli` 沒有 `run_backtest_matchup` 而 `AttributeError`。

- [ ] **Step 3: 實作回測**

`analysis/backtest_matchup.py`：

```python
"""每週對戰勝率校準（D spec §7）：隨機聯盟 × 歷史逐日資料，於週初與第 4 天開始前檢查勝率，選 D 的波動倍數 k。"""
import json
from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.backtest import BACKTEST_TARGETS, _table
from analysis.backtest_moves import (K_GRID, LEAGUES, MAX_GAP, MIN_BIN, POOL_TOP, ROSTER_SIZE, SEED, TEAMS, _best_k,
                                     _brier, _probs, calibration, outcomes)
from analysis.categories import STAT_COLUMNS
from analysis.lineup import by_value, eligible
from analysis.projection import TRAIN_SEASONS, ProjectionParams, primary_positions, project
from analysis.valuation import add_per_game, value_players, weekly_variance
from analysis.weekly import game_variance, league_pct, linear

CHECKPOINTS = (0, 3)
CHECKPOINT_NAMES = {0: "週初（全部用預測）", 3: "第 4 天開始前（前 3 天用實際）"}


@dataclass(frozen=True)
class SeasonInputs:
    ranked: list[str]                            # 抽樣池：預測金額前 POOL_TOP 名
    stats: pd.DataFrame                          # 每場預測（STAT_COLUMNS），index player_id
    games: pd.Series                             # 預測場數（聯盟命中率加權用）
    rank: dict[str, float]                       # 每場排名（依價值排先發）
    eligibility: dict[str, frozenset[str]]       # 開季前最常打的 ESPN 位置
    weeks: list[list[date]]                      # mart.dim_fantasy_week 每週的日期
    playing: dict[date, set[str]]                # 每天有比賽的 NBA 球隊
    actual: dict[date, dict[str, np.ndarray]]    # 每天上場（上場時間 > 0）球員的實際數據
    team_at: dict[date, dict[str, str]]          # 檢查點當天開始前，球員最近一場所屬球隊（還沒出賽取本季第一場）
    tau2: np.ndarray                             # τ²_game（k = 1）


def season_inputs(games: pd.DataFrame, bios: pd.DataFrame, opener: date, season: int, params: ProjectionParams,
                  weeks_count: int, player_weeks: pd.DataFrame, schedule: pd.DataFrame,
                  fantasy_weeks: pd.DataFrame) -> SeasonInputs:
    """一季的回測輸入：A 以開幕日為 as_of 的季前預測（同 C §6），τ² 與 ḡ 用該季之前的訓練窗口。"""
    proj = project(games, bios, opener, season, params)
    window = player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)]
    tau2 = weekly_variance(window)
    values = add_per_game(value_players(proj, weeks_count, "g", tau2), proj, weeks_count, "g", tau2)
    p = proj.set_index("player_id")
    positions = primary_positions(games[pd.to_datetime(games["game_date"]) < pd.Timestamp(opener)])
    this = games[games["season"] == season].sort_values(["game_date", "event_id"])
    actual: dict[date, dict[str, np.ndarray]] = {}
    done = this[this["minutes"] > 0]
    for pid, day, row in zip(done["player_id"], done["game_date"], done[list(STAT_COLUMNS)].to_numpy(dtype=float)):
        actual.setdefault(day, {})[pid] = row
    playing: dict[date, set[str]] = {}
    s = schedule[schedule["season"] == season]
    for day, team in zip(s["game_date"], s["team_id"]):
        playing.setdefault(day, set()).add(team)
    w = fantasy_weeks[fantasy_weeks["season"] == season].sort_values("week_num")
    weeks = [[r.start_date + timedelta(days=i) for i in range((r.end_date - r.start_date).days + 1)]
             for r in w.itertuples(index=False)]
    first = this.groupby("player_id")["team_id"].first().to_dict()
    team_at = {days[c]: first | this[this["game_date"] < days[c]].groupby("player_id")["team_id"].last().to_dict()
               for days in weeks for c in CHECKPOINTS if c < len(days)}
    return SeasonInputs(
        ranked=values["player_id"].head(POOL_TOP).tolist(),
        stats=p.rename(columns={"dd_rate": "dd"})[list(STAT_COLUMNS)].astype(float),
        games=p["games"].astype(float),
        rank=dict(zip(values["player_id"], values["per_game_rank"].astype(float))),
        eligibility={pid: eligible(pos) for pid, pos in positions.items()},
        weeks=weeks, playing=playing, actual=actual, team_at=team_at, tau2=game_variance(window),
    )


def league_samples(season: SeasonInputs, rng: np.random.Generator) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """一個隨機聯盟（TEAMS 隊 × ROSTER_SIZE 人，自 ranked 不重複抽）：每週隨機配對，雙方陣容依價值排。
    回傳每個檢查點的 (z, 實際結果)，z ＝ (μ_A − μ_B) / √((n_A + n_B)·τ²_game)（k = 1）。只計雙方當週都有先發場次的配對。"""
    picks = rng.choice(np.asarray(season.ranked), TEAMS * ROSTER_SIZE, replace=False)
    rosters = [list(r) for r in picks.reshape(TEAMS, ROSTER_SIZE)]
    pct = league_pct(season.stats, season.games, [p for p in picks if p in season.stats.index])
    per_game = dict(zip(season.stats.index, season.stats.to_numpy()))
    zero = np.zeros(len(STAT_COLUMNS))

    @lru_cache(maxsize=None)
    def pick(candidates: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(by_value(list(candidates), season.rank, season.eligibility))

    zs: dict[int, list[np.ndarray]] = {c: [] for c in CHECKPOINTS}
    results: dict[int, list[np.ndarray]] = {c: [] for c in CHECKPOINTS}
    for days in season.weeks:
        done = np.zeros((TEAMS, len(days), len(STAT_COLUMNS)))
        starts = np.zeros(TEAMS)
        for i, day in enumerate(days):
            today = season.actual.get(day, {})
            for t, roster in enumerate(rosters):
                for p in pick(tuple(sorted(q for q in roster if q in today))):
                    done[t, i] += today[p]
                    starts[t] += 1
        order = rng.permutation(TEAMS)
        a, b = order[0::2], order[1::2]
        valid = (starts[a] > 0) & (starts[b] > 0)
        week_total = done.sum(axis=1)
        actual = outcomes(week_total[a], week_total[b])
        for c in CHECKPOINTS:
            if c >= len(days):
                continue
            team_of = season.team_at[days[c]]
            mu, n = done[:, :c].sum(axis=1), np.zeros(TEAMS)
            for t, roster in enumerate(rosters):
                for day in days[c:]:
                    playing = season.playing.get(day, set())
                    for p in pick(tuple(sorted(q for q in roster if team_of.get(q) in playing))):
                        mu[t] += per_game.get(p, zero)
                        n[t] += 1
            x = linear(mu, pct)
            diff = x[a] - x[b]
            sd = np.sqrt((n[a] + n[b])[:, None] * season.tau2[None, :])
            z = np.divide(diff, sd, out=np.zeros(diff.shape), where=sd > 0)
            zs[c].append(z[valid].ravel())
            results[c].append(actual[valid].ravel())
    return {c: (np.concatenate(zs[c]), np.concatenate(results[c])) for c in CHECKPOINTS}


def _pool(samples: dict, seasons, checkpoints=CHECKPOINTS) -> tuple[np.ndarray, np.ndarray]:
    return (np.concatenate([samples[t][c][0] for t in seasons for c in checkpoints]),
            np.concatenate([samples[t][c][1] for t in seasons for c in checkpoints]))


def run_backtest_matchup(conn, report_dir: Path, params_path: Path, run_date: date, targets=BACKTEST_TARGETS,
                         leagues: int | None = None) -> tuple[dict, bool, Path]:
    """指標、k 選法、跨季檢查與通過條件同 C §6（K_GRID 相同），兩個檢查點池化選 k，並分檢查點列出 Brier 與 10 分位校準。
    通過時把 matchup 區塊合併寫入 params.json；未通過不動。"""
    leagues = LEAGUES if leagues is None else leagues
    raw = json.loads(params_path.read_text())
    params = ProjectionParams(**raw["projection"])
    games, bios, openers = wh.load_games(conn), wh.load_bios(conn), wh.load_openers(conn)
    week_counts, player_weeks = wh.load_week_counts(conn), wh.load_player_weeks(conn)
    schedule, fantasy_weeks = wh.load_schedule(conn), wh.load_fantasy_weeks(conn)
    samples = {}
    for t in targets:
        season = season_inputs(games, bios, openers[t], t, params, week_counts[t], player_weeks, schedule, fantasy_weeks)
        rng = np.random.default_rng(SEED + t)
        sims = [league_samples(season, rng) for _ in range(leagues)]
        samples[t] = {c: (np.concatenate([s[c][0] for s in sims]), np.concatenate([s[c][1] for s in sims]))
                      for c in CHECKPOINTS}
    z_all, a_all = _pool(samples, targets)
    k_star = _best_k(z_all, a_all)
    table, brier, base, pooled_ok = calibration(_probs(z_all, k_star), a_all)
    table1, brier1, _, ok1 = calibration(_probs(z_all, 1.0), a_all)
    per_season, cross, cross_ok = [], [], True
    for t in targets:
        z, a = _pool(samples, [t])
        _, b, bs, _ = calibration(_probs(z, k_star), a)
        per_season.append({"季": t, "樣本數": len(z), "Brier": b, "基準 Brier": bs})
        others = [s for s in targets if s != t]
        if not others:
            continue
        k_other = _best_k(*_pool(samples, others))
        ct, cb, cbase, cpass = calibration(_probs(z, k_other), a)
        cross.append({"季": t, "由其他季選出的 k": k_other, "Brier": cb, "基準 Brier": cbase,
                      "最大分位差距": float(ct["gap"].max()), "通過": cpass})
        cross_ok &= cpass
    sections = []
    for c in CHECKPOINTS:
        z, a = _pool(samples, targets, [c])
        ct, cb, cbase, _ = calibration(_probs(z, k_star), a)
        sections += [f"## 檢查點：{CHECKPOINT_NAMES[c]}（k* ＝ {k_star}；樣本數 {len(z)}；Brier {cb:.4f}；基準 Brier {cbase:.4f}）",
                     _table(ct)]
    passed = bool(pooled_ok and cross_ok)
    report_path = report_dir / f"{run_date.isoformat()}-matchup-calibration.md"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n\n".join([
        "# 每週對戰勝率校準報告",
        "依 spec `docs/superpowers/specs/2026-10-04-weekly-matchup-design.md` §7 產生。",
        f"- 季別：{list(targets)}；每季 {leagues} 個隨機聯盟（{TEAMS} 隊 × {ROSTER_SIZE} 人，預測金額前 {POOL_TOP} 名），"
        f"每週隨機配對 {TEAMS // 2} 組；週次為 `mart.dim_fantasy_week`",
        "- 雙方陣容依每場排名排先發（最大匹配）；檢查點為週初與第 4 天開始前",
        "- 勝率 ＝ Φ(z / √k)，z ＝ (μ_A − μ_B) / √((n_A + n_B)·τ²_game)；k 由下表池化（兩個檢查點、所有季）Brier 最小者選出。",
        "## 各 k 的池化 Brier（基準為一律預測 0.5）",
        _table(pd.DataFrame({"k": K_GRID, "Brier": [_brier(z_all, a_all, k) for k in K_GRID]})),
        f"選定 k* ＝ {k_star}；基準 Brier ＝ {base:.4f}。",
        f"## 各季 Brier（k* ＝ {k_star}）",
        _table(pd.DataFrame(per_season + [{"季": "全部", "樣本數": len(z_all), "Brier": brier, "基準 Brier": base}])),
        "## 跨季檢查（每季用其他季選 k，再評估該季）",
        _table(pd.DataFrame(cross)) if cross else "（只有一季，無跨季檢查）",
        *sections,
        f"## 10 分位校準（池化，k* ＝ {k_star}；預測平均 vs 實際勝率）",
        _table(table),
        f"## 對照：k ＝ 1 的 10 分位校準（Brier {brier1:.4f}；{'通過' if ok1 else '明顯偏差'}）",
        _table(table1),
        f"## 判定：{'通過' if passed else '明顯偏差'}",
        f"池化資料在 k* 下、且每季在跨季選出的 k 下，皆須無任一分位（樣本 ≥ {MIN_BIN}）差距超過 {MAX_GAP}，且 Brier 優於基準。",
    ]) + "\n")
    if passed:
        block = {"variance_scale": k_star, "report": str(report_path.relative_to(params_path.parent.parent))}
        params_path.write_text(json.dumps(raw | {"matchup": block}, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    summary = {"variance_scale": k_star, "brier": brier, "baseline": base, "max_gap": float(table["gap"].max()),
               "passed": passed}
    return summary, passed, report_path
```

說明：
- 歷史季沒有 Yahoo 週曆，週次用 `mart.dim_fantasy_week`；沒有 Yahoo 位置，位置資格用開季前最常打的 ESPN 位置（`primary_positions`），沒有出賽紀錄的球員只能放 `Util`。
- 實際結果：每天「實際上場的球員」依價值排先發後加總，同 §4.3。預測：未發生日「有比賽」＝ 球員在檢查點前最近一場所屬球隊當天有比賽（還沒出賽的球員取本季第一場的球隊），不知道傷病，等同使用者沒有更新季中調整檔。
- `pick` 以 `lru_cache` 快取同一聯盟內相同候選名單的陣容。
- 測試以 `monkeypatch.setattr(bmx, "TEAMS", 4)` 等縮小規模，所以 `league_samples` 讀模組層級的 `TEAMS`、`ROSTER_SIZE`（從 `backtest_moves` import 後成為本模組的名稱）。

- [ ] **Step 4: 實作 CLI**

`analysis/cli.py`：import 區在 `from analysis.backtest_inseason import run_backtest_inseason` 之後加一行：

```python
from analysis.backtest_matchup import run_backtest_matchup
```

在 `backtest_moves_cmd` 之後（`@app.command("review-list")` 之前）新增：

```python
@app.command("backtest-matchup")
def backtest_matchup_cmd() -> None:
    """每週對戰勝率校準：隨機聯盟 × 歷史逐日資料，於週初與第 4 天開始前選波動倍數 k，報告寫到 docs/backtests/；通過時更新 params.json 的 matchup 區塊。"""
    if not PARAMS_PATH.exists():
        _fail(f"{PARAMS_PATH} 不存在，請先執行 nba-analysis backtest")
    with connect() as conn:
        summary, passed, report = run_backtest_matchup(conn, BACKTEST_DIR, PARAMS_PATH, date.today())
    typer.echo(json.dumps(summary, indent=2, ensure_ascii=False))
    if not passed:
        _fail(f"對戰勝率校準明顯偏差；params.json 未更新；見 {report}")
    typer.echo(f"params.json 已更新 matchup 區塊（variance_scale = {summary['variance_scale']}）；報告 → {report}")
```

- [ ] **Step 5: 文件**

`README.md` 分析引擎指令表，在 `backtest-moves` 那一列之後新增：

```
| `venv/bin/nba-analysis backtest-matchup` | 每週對戰勝率校準（隨機聯盟 × 歷史逐日資料，週初與第 4 天開始前兩個檢查點）並選 D 的波動倍數 k，報告寫到 `docs/backtests/`；通過時把 `matchup.variance_scale` 寫入 `params.json`（兩者都 commit） |
```

「每季開幕前依序執行…」那一段整段改為：

```
每季開幕前依序執行 `nba-analysis backtest` → `nba-analysis backtest-inseason` → `nba-analysis backtest-moves` → `nba-analysis backtest-matchup` → `nba-analysis project --season <季>`；`backtest` 會重寫 `params.json`、移除 `inseason`、`moves` 與 `matchup` 三個區塊，所以之後一定要重跑 `backtest-inseason`、`backtest-moves` 與 `backtest-matchup`（`nba-analysis moves` 需要 `moves` 區塊）。
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_backtest_matchup.py tests/test_analysis_cli.py tests/test_analysis_backtest_moves.py -q`
Expected: PASS。

- [ ] **Step 7: Commit**

```bash
git add analysis/backtest_matchup.py analysis/cli.py README.md tests/test_analysis_backtest_matchup.py tests/test_analysis_cli.py
git commit -m "feat(matchup): add weekly win-probability calibration backtest

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: migration 0007 與寫入 `projection.matchup_*`

**Files:**
- Create: `migrations/versions/0007_matchup_schema.py`
- Modify: `analysis/weekly.py`（檔尾新增 `Matchup`、`display`、`write_matchup`）
- Modify: `tests/support.py`（`truncate_projection`）、`tests/test_migrations.py`、`tests/test_analysis_data.py`（`test_projection_tables_exist`）
- Modify: `README.md`（分層表）
- Test: `tests/test_analysis_weekly_store.py`

**Interfaces:**
- Consumes: Task 1 `LeagueWeek`；Task 3 `TeamWeek`、`_no_streams`；Task 4 的 `streams` 欄位格式。
- Produces:
  - Global Constraints 所列的五張表。
  - `@dataclass(frozen=True) class Matchup: week: LeagueWeek; as_of: date; source: str; my_team: str; variance_scale: float; rosters_dirty: bool; teams: list[TeamWeek]`，`team(name) -> TeamWeek`。
  - `display(totals: np.ndarray) -> list[float | None]`（依 CATEGORIES 的顯示值）。
  - `write_matchup(conn, m: Matchup) -> int`：單一 transaction 新增一組，回傳 `run_id`。
  - `tests.support.truncate_projection(conn)` 一併清空 `matchup_*`。

- [ ] **Step 1: 寫失敗的測試**

`tests/support.py` 的 `truncate_projection` 改為：

```python
def truncate_projection(conn) -> None:
    conn.execute(
        "TRUNCATE projection.player_projection, projection.player_value, projection.player_prior, "
        "projection.inseason_projection, projection.inseason_value, "
        "projection.moves_run, projection.moves_waiver, projection.moves_trade, projection.moves_missing, "
        "projection.matchup_run, projection.matchup_team, projection.matchup_category, projection.matchup_lineup, "
        "projection.matchup_stream, league.roster"
    )
```

`tests/test_analysis_data.py` 的 `test_projection_tables_exist` 斷言改為：

```python
    assert {r[0] for r in rows} == {"player_projection", "player_value", "player_prior", "inseason_projection", "inseason_value",
                                    "moves_run", "moves_waiver", "moves_trade", "moves_missing",
                                    "matchup_run", "matchup_team", "matchup_category", "matchup_lineup", "matchup_stream"}
```

`tests/test_migrations.py` 檔尾新增：

```python
def test_matchup_tables(conn):
    cols = conn.execute(
        "SELECT table_name, column_name, data_type, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'projection' AND table_name LIKE 'matchup%' ORDER BY table_name, ordinal_position"
    ).fetchall()
    assert cols == [
        ("matchup_category", "run_id", "bigint", "NO"), ("matchup_category", "team", "text", "NO"),
        ("matchup_category", "category", "text", "NO"), ("matchup_category", "actual", "double precision", "YES"),
        ("matchup_category", "projected", "double precision", "YES"),
        ("matchup_category", "win_prob", "double precision", "YES"),
        ("matchup_lineup", "run_id", "bigint", "NO"), ("matchup_lineup", "team", "text", "NO"),
        ("matchup_lineup", "game_date", "date", "NO"), ("matchup_lineup", "player_id", "text", "NO"),
        ("matchup_lineup", "slot", "text", "NO"), ("matchup_lineup", "recommended", "boolean", "NO"),
        ("matchup_run", "id", "bigint", "NO"), ("matchup_run", "season", "integer", "NO"),
        ("matchup_run", "week", "integer", "NO"), ("matchup_run", "week_start", "date", "NO"),
        ("matchup_run", "week_end", "date", "NO"), ("matchup_run", "run_at", "timestamp with time zone", "NO"),
        ("matchup_run", "as_of", "date", "NO"), ("matchup_run", "source", "text", "NO"),
        ("matchup_run", "my_team", "text", "NO"), ("matchup_run", "variance_scale", "double precision", "NO"),
        ("matchup_run", "rosters_dirty", "boolean", "NO"),
        ("matchup_stream", "run_id", "bigint", "NO"), ("matchup_stream", "team", "text", "NO"),
        ("matchup_stream", "rank", "integer", "NO"), ("matchup_stream", "add_id", "text", "NO"),
        ("matchup_stream", "drop_id", "text", "NO"), ("matchup_stream", "add_games", "integer", "NO"),
        ("matchup_stream", "delta", "double precision", "NO"), ("matchup_stream", "gain_cat", "text", "YES"),
        ("matchup_stream", "loss_cat", "text", "YES"),
        ("matchup_team", "run_id", "bigint", "NO"), ("matchup_team", "team", "text", "NO"),
        ("matchup_team", "opponent", "text", "YES"), ("matchup_team", "expected_wins", "double precision", "YES"),
        ("matchup_team", "games_played", "integer", "NO"), ("matchup_team", "games_remaining", "integer", "NO"),
    ]
```

`tests/test_analysis_weekly_store.py`：

```python
from datetime import date

import numpy as np
import pandas as pd
import psycopg
import pytest

from analysis import weekly
from analysis.calendar import LeagueWeek
from analysis.categories import CATEGORIES, STAT_COLUMNS
from tests.support import truncate_projection

C, S = len(CATEGORIES), len(STAT_COLUMNS)
MON, TUE = date(2026, 11, 2), date(2026, 11, 3)


def stats(**kw) -> np.ndarray:
    v = np.zeros(S)
    for k, val in kw.items():
        v[STAT_COLUMNS.index(k)] = val
    return v


def sample(teams=("A", "B", "C")) -> weekly.Matchup:
    a_actual = stats(fgm=5, fga=10, pts=30, tov=2)
    stream = pd.DataFrame({"add": ["f1"], "drop": ["a2"], "add_games": [3], "delta": [0.4],
                           "gain_cat": ["pts"], "loss_cat": [None]})
    built = {
        "A": weekly.TeamWeek("A", "B", {MON: {"a1": "PG", "a2": "BN"}, TUE: {"a1": "Util"}}, True, a_actual,
                             a_actual * 2, 1, 1, np.full(C, 0.6), 6.6, stream),
        "B": weekly.TeamWeek("B", "A", {MON: {"b1": "C"}, TUE: {}}, True, np.zeros(S), np.zeros(S), 0, 1,
                             np.full(C, 0.4), 4.4, weekly._no_streams()),
        "C": weekly.TeamWeek("C", None, {MON: {}, TUE: {}}, False, np.zeros(S), np.zeros(S), 0, 0, None, None,
                             weekly._no_streams()),
    }
    week = LeagueWeek(2027, 3, MON, date(2026, 11, 8), False)
    return weekly.Matchup(week, MON, "B 季中快照 2026-11-01", "A", 3.0, True, [built[t] for t in teams])


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM projection.{table}").fetchone()[0]


def test_display_values():
    out = dict(zip(CATEGORIES, weekly.display(stats(fgm=5, fga=10, tpm=0, tpa=0, pts=30, tov=2))))
    assert out["fg_pct"] == 0.5 and out["tp_pct"] is None and out["ft_pct"] is None
    assert out["pts"] == 30.0 and out["tov"] == 2.0 and out["dd"] == 0.0


def test_write_matchup_inserts_one_run(conn):
    truncate_projection(conn)
    run_id = weekly.write_matchup(conn, sample())
    row = conn.execute("SELECT season, week, week_start, week_end, as_of, source, my_team, variance_scale, rosters_dirty, "
                       "run_at FROM projection.matchup_run WHERE id = %s", (run_id,)).fetchone()
    assert row[:9] == (2027, 3, MON, date(2026, 11, 8), MON, "B 季中快照 2026-11-01", "A", 3.0, True) and row[9]
    assert conn.execute("SELECT team, opponent, expected_wins, games_played, games_remaining FROM projection.matchup_team "
                        "WHERE run_id = %s ORDER BY team", (run_id,)).fetchall() == [
        ("A", "B", 6.6, 1, 1), ("B", "A", 4.4, 0, 1), ("C", None, None, 0, 0)]
    cats = {(r[0], r[1]): r[2:] for r in conn.execute(
        "SELECT team, category, actual, projected, win_prob FROM projection.matchup_category WHERE run_id = %s", (run_id,))}
    assert len(cats) == 3 * C
    assert cats[("A", "fg_pct")] == (0.5, 0.5, 0.6) and cats[("A", "pts")] == (30.0, 60.0, 0.6)
    assert cats[("A", "ft_pct")] == (None, None, 0.6) and cats[("A", "tov")] == (2.0, 4.0, 0.6)
    assert cats[("C", "pts")] == (0.0, 0.0, None)
    assert conn.execute("SELECT team, game_date, player_id, slot, recommended FROM projection.matchup_lineup "
                        "WHERE run_id = %s ORDER BY team, game_date, player_id", (run_id,)).fetchall() == [
        ("A", MON, "a1", "PG", False), ("A", MON, "a2", "BN", False), ("A", TUE, "a1", "Util", True),
        ("B", MON, "b1", "C", False)]
    assert conn.execute("SELECT team, rank, add_id, drop_id, add_games, delta, gain_cat, loss_cat "
                        "FROM projection.matchup_stream WHERE run_id = %s", (run_id,)).fetchall() == [
        ("A", 1, "f1", "a2", 3, 0.4, "pts", None)]


def test_runs_coexist(conn):
    truncate_projection(conn)
    first = weekly.write_matchup(conn, sample())
    second = weekly.write_matchup(conn, sample())
    assert second > first and count(conn, "matchup_run") == 2 and count(conn, "matchup_team") == 6


def test_failed_write_leaves_nothing(conn):
    truncate_projection(conn)
    with pytest.raises(psycopg.errors.UniqueViolation):
        weekly.write_matchup(conn, sample(teams=("A", "B", "A")))
    assert count(conn, "matchup_run") == count(conn, "matchup_team") == count(conn, "matchup_category") == 0


def test_slot_is_checked_and_children_cascade(conn):
    truncate_projection(conn)
    run_id = weekly.write_matchup(conn, sample())
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("INSERT INTO projection.matchup_lineup (run_id, team, game_date, player_id, slot, recommended) "
                     "VALUES (%s, 'A', '2026-11-04', 'a1', 'IL', false)", (run_id,))
    conn.execute("DELETE FROM projection.matchup_run WHERE id = %s", (run_id,))
    assert sum(count(conn, t) for t in ("matchup_team", "matchup_category", "matchup_lineup", "matchup_stream")) == 0
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_migrations.py tests/test_analysis_weekly_store.py tests/test_analysis_data.py -q`
Expected: FAIL——`UndefinedTable: relation "projection.matchup_run" does not exist`（`truncate_projection`）、`AttributeError: module 'analysis.weekly' has no attribute 'Matchup'`。

- [ ] **Step 3: 寫 migration**

`migrations/versions/0007_matchup_schema.py`：

```python
"""matchup schema

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-04
"""
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE projection.matchup_run (
            id bigserial PRIMARY KEY,
            season int NOT NULL,
            week int NOT NULL,
            week_start date NOT NULL,
            week_end date NOT NULL,
            run_at timestamptz NOT NULL DEFAULT now(),
            as_of date NOT NULL,
            source text NOT NULL,
            my_team text NOT NULL,
            variance_scale double precision NOT NULL,
            rosters_dirty boolean NOT NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.matchup_team (
            run_id bigint NOT NULL REFERENCES projection.matchup_run (id) ON DELETE CASCADE,
            team text NOT NULL,
            opponent text,
            expected_wins double precision,
            games_played int NOT NULL,
            games_remaining int NOT NULL,
            PRIMARY KEY (run_id, team)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.matchup_category (
            run_id bigint NOT NULL REFERENCES projection.matchup_run (id) ON DELETE CASCADE,
            team text NOT NULL,
            category text NOT NULL,
            actual double precision,
            projected double precision,
            win_prob double precision,
            PRIMARY KEY (run_id, team, category)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.matchup_lineup (
            run_id bigint NOT NULL REFERENCES projection.matchup_run (id) ON DELETE CASCADE,
            team text NOT NULL,
            game_date date NOT NULL,
            player_id text NOT NULL,
            slot text NOT NULL CHECK (slot IN ('PG', 'SG', 'G', 'SF', 'PF', 'F', 'C', 'Util', 'BN')),
            recommended boolean NOT NULL,
            PRIMARY KEY (run_id, team, game_date, player_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE projection.matchup_stream (
            run_id bigint NOT NULL REFERENCES projection.matchup_run (id) ON DELETE CASCADE,
            team text NOT NULL,
            rank int NOT NULL,
            add_id text NOT NULL,
            drop_id text NOT NULL,
            add_games int NOT NULL,
            delta double precision NOT NULL,
            gain_cat text,
            loss_cat text,
            PRIMARY KEY (run_id, team, rank)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE projection.matchup_stream, projection.matchup_lineup, projection.matchup_category, "
               "projection.matchup_team, projection.matchup_run")
```

- [ ] **Step 4: 實作寫入**

`analysis/weekly.py` 檔尾新增：

```python
@dataclass(frozen=True)
class Matchup:
    """一次執行的完整結果；資料庫與終端機摘要共用。"""
    week: LeagueWeek
    as_of: date
    source: str
    my_team: str
    variance_scale: float
    rosters_dirty: bool
    teams: list[TeamWeek]

    def team(self, name: str) -> TeamWeek:
        return next(t for t in self.teams if t.team == name)


def display(totals: np.ndarray) -> list[float | None]:
    """顯示值（spec §5.1），依 CATEGORIES：計數類為總量（TO 為正數），命中率類為投進 ÷ 出手（0–1），沒有出手為 None。"""
    out = []
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            out.append(float(totals[_IDX[mk]] / totals[_IDX[att]]) if totals[_IDX[att]] > 0 else None)
        else:
            out.append(float(totals[_IDX[cat]]))
    return out


def write_matchup(conn, m: Matchup) -> int:
    """新增一組 matchup_* 紀錄（spec §5.1）：12 隊在單一 transaction、不刪舊資料。回傳 run_id。"""
    w = m.week
    with conn.transaction():
        run_id = conn.execute(
            "INSERT INTO projection.matchup_run (season, week, week_start, week_end, as_of, source, my_team, "
            "variance_scale, rosters_dirty) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (w.season, w.week, w.start, w.end, m.as_of, m.source, m.my_team, float(m.variance_scale), m.rosters_dirty),
        ).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO projection.matchup_team (run_id, team, opponent, expected_wins, games_played, games_remaining) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [(run_id, t.team, t.opponent, t.expected_wins, t.played, t.remaining) for t in m.teams],
            )
            cur.executemany(
                "INSERT INTO projection.matchup_category (run_id, team, category, actual, projected, win_prob) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [(run_id, t.team, cat, actual, projected, None if t.win_probs is None else float(t.win_probs[i]))
                 for t in m.teams
                 for i, (cat, actual, projected) in enumerate(zip(CATEGORIES, display(t.actual), display(t.projected)))],
            )
            cur.executemany(
                "INSERT INTO projection.matchup_lineup (run_id, team, game_date, player_id, slot, recommended) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [(run_id, t.team, day, pid, slot, t.recommended and day > m.as_of)
                 for t in m.teams for day, slots in t.lineup.items() for pid, slot in slots.items()],
            )
            cur.executemany(
                "INSERT INTO projection.matchup_stream (run_id, team, rank, add_id, drop_id, add_games, delta, gain_cat, "
                "loss_cat) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [(run_id, t.team, i, r.add, r.drop, int(r.add_games), float(r.delta), r.gain_cat, r.loss_cat)
                 for t in m.teams for i, r in enumerate(t.streams.itertuples(index=False), start=1)],
            )
    return run_id
```

- [ ] **Step 5: 文件**

`README.md` 分層表的 `projection` 列改為：

```
| `projection` | Alembic + analysis | 分析結果：預測、估值、季中快照、交易建議、每週對戰 |
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_migrations.py tests/test_analysis_weekly_store.py tests/test_analysis_data.py -q`
Expected: PASS（`conftest.py` 的 `test_db` 會自動 `upgrade head` 套用 0007；`test_0006_backfills_moves_team_and_downgrades` 會先降到 0005 再升回 head，0007 的 downgrade 也被執行一次）。

再跑全套：`venv/bin/pytest -q`，Expected: 全數 PASS。

- [ ] **Step 7: Commit**

```bash
git add migrations/versions/0007_matchup_schema.py analysis/weekly.py tests/support.py tests/test_migrations.py \
  tests/test_analysis_data.py tests/test_analysis_weekly_store.py README.md
git commit -m "feat(db): add projection.matchup_* tables and write weekly matchup runs

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: `weekly.run`、`nba-analysis matchup` 與終端機摘要

**Files:**
- Modify: `analysis/moves.py`（抽出 `load_projection`；`load_moves_params` 加 `block` 參數）
- Modify: `analysis/weekly.py`（import、常數；檔尾新增 `label`、`_fmt`、`render_summary`、`RunResult`、`run`）
- Modify: `analysis/cli.py`（`weekly` import、`WEEKS_PATH`、`SCHEDULE_PATH`、`matchup` 指令）
- Modify: `README.md`
- Test: `tests/test_analysis_weekly_run.py`（新）、`tests/test_analysis_moves_run.py`、`tests/test_analysis_cli.py`

**Interfaces:**
- Consumes: Task 1 `load_weeks`、`load_matchups`、`target_week`、`opponents`；Task 3 `build_inputs`、`compute`、`game_variance`；Task 6 `Matchup`、`display`、`write_matchup`；既有 `analysis.league.load_league`、`write_roster`、`analysis.inseason_adjustments.load_inseason_adjustments`、`active_adjustments`、`analysis.moves.rosters_dirty`、`NoProjectionError`。
- Produces:
  - `analysis.moves.load_projection(conn, season: int, method: str) -> tuple[date | None, pd.DataFrame, pd.DataFrame, str]`：（快照日或 None、預測、估值、來源字串）；沒有預測時拋 `NoProjectionError`。`load_state` 改用它，行為不變。
  - `analysis.moves.load_moves_params(path: Path, block: str = "moves") -> tuple[str, float | None]`。
  - `analysis.weekly.label(p: float) -> str | None`（`穩贏`／`必輸`／`關鍵`／None）。
  - `analysis.weekly.render_summary(m: Matchup, names: pd.Series) -> str`。
  - `@dataclass(frozen=True) class RunResult: written: bool; message: str; matchup: Matchup | None = None`。
  - `analysis.weekly.run(conn, season: int, as_of: date, params_path: Path, rosters_path: Path, league_path: Path, weeks_path: Path, schedule_path: Path, adjustments_path: Path) -> RunResult`。
  - `analysis.cli.WEEKS_PATH`、`analysis.cli.SCHEDULE_PATH`；指令 `nba-analysis matchup --season <季>`。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_weekly_run.py`：

```python
import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import weekly
from analysis.calendar import CalendarError
from analysis.categories import CATEGORIES
from analysis.projection import PROJECTION_COLUMNS
from analysis.store import write_projection, write_values
from analysis.valuation import VALUE_COLUMNS
from tests.analysis_support import frame, game
from tests.support import truncate_projection

TEAMS = [f"T{i:02d}" for i in range(12)]
ROSTERED = [f"p{i:02d}" for i in range(12)]
IDS = ROSTERED + ["f1", "f2"]
WEEK1 = [date(2026, 10, 19) + timedelta(days=i) for i in range(7)]
WEEKS = ("season,week,start,end,playoff\n2027,1,2026-10-19,2026-10-25,false\n"
         "2027,2,2026-10-26,2026-11-01,true\n")
SCHEDULE = "season,week,team_a,team_b\n" + "".join(f"2027,1,{TEAMS[2 * i]},{TEAMS[2 * i + 1]}\n" for i in range(6))
PARAMS = {"valuation": {"method": "g"}, "matchup": {"variance_scale": 2.0}}
AS_OF = WEEK1[2]  # 第 1 週週三
SOURCE = "A 季前預測（2027 季）"


def proj_rows(ids) -> pd.DataFrame:
    """每場預測；自由球員 f1、f2 的計數類是名單球員的 3、4 倍（streaming 一定划算）。"""
    rows = []
    for i, pid in enumerate(ids):
        scale = {"f1": 3.0, "f2": 4.0}.get(pid, 1.0)
        row = dict.fromkeys(PROJECTION_COLUMNS, scale)
        row |= {"player_id": pid, "position": "G", "adjusted": False, "pts": 10.0 + i, "games": 82.0, "tov": 1.0,
                "fga": 10.0, "fgm": 5.0, "fta": 4.0, "ftm": 3.0, "tpa": 4.0 * scale, "tpm": 1.5 * scale}
        rows.append(row)
    return pd.DataFrame(rows)[PROJECTION_COLUMNS]


def values(ids) -> pd.DataFrame:
    return pd.DataFrame([{c: 1.0 for c in VALUE_COLUMNS} | {"player_id": p, "rank": i + 1, "method": "g",
                                                            "dollars": 30.0 - i, "per_game_total": 1.0,
                                                            "per_game_rank": i + 1}
                         for i, p in enumerate(ids)])


def count(conn, table: str) -> int:
    return conn.execute(f"SELECT count(*) FROM projection.{table}").fetchone()[0]


@pytest.fixture
def env(conn, tmp_path, monkeypatch):
    truncate_projection(conn)
    players = pd.DataFrame({"player_id": IDS + ["ghost"], "display_name": IDS + ["Ghost"], "current_team_id": "1",
                            "position": "G", "on_current_roster": True})
    days = [date(2026, 10, 19) + timedelta(days=i) for i in range(14)]
    monkeypatch.setattr(weekly.wh, "load_players", lambda c: players)
    monkeypatch.setattr(weekly.wh, "load_schedule",
                        lambda c: pd.DataFrame({"season": 2027, "game_date": days, "team_id": "1"}))
    monkeypatch.setattr(weekly.wh, "load_games", lambda c: frame(
        [game("p00", WEEK1[0], 2027, pts=30), game("p00", WEEK1[1], 2027, pts=30)]))
    monkeypatch.setattr(weekly.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": []}))
    monkeypatch.setattr(weekly, "game_variance", lambda window: np.ones(len(CATEGORIES)))
    monkeypatch.setattr(weekly, "rosters_dirty", lambda rosters_path, league_path: False)
    rows = [{"team": t, "player_id": p, "name": p, "yahoo_positions": "PG", "slot": "PG"} for t, p in zip(TEAMS, ROSTERED)]
    rows.append({"team": "T01", "player_id": "ghost", "name": "Ghost", "yahoo_positions": "C", "slot": "BN"})
    paths = {name: tmp_path / name for name in ("params.json", "rosters.csv", "league.json", "weeks.csv",
                                               "schedule.csv", "inseason_adjustments.csv")}
    pd.DataFrame(rows).to_csv(paths["rosters.csv"], index=False)
    paths["league.json"].write_text(json.dumps({"my_team": "T00"}))
    paths["params.json"].write_text(json.dumps(PARAMS))
    paths["weeks.csv"].write_text(WEEKS)
    paths["schedule.csv"].write_text(SCHEDULE)
    write_projection(conn, 2027, proj_rows(IDS), "h")
    write_values(conn, 2027, values(IDS), "h")
    return conn, paths


def run(env, as_of=AS_OF, season=2027):
    conn, p = env
    return weekly.run(conn, season, as_of, p["params.json"], p["rosters.csv"], p["league.json"], p["weeks.csv"],
                      p["schedule.csv"], p["inseason_adjustments.csv"])


def test_run_writes_all_teams(env):
    conn, _ = env
    result = run(env)
    assert result.written and result.matchup.my_team == "T00"
    assert result.message.startswith(f"wrote matchup for season 2027 week 1 (2026-10-19 – 2026-10-25) from {SOURCE}: "
                                     "T00 vs T01 E = ")
    run_id, *row = conn.execute("SELECT id, season, week, week_start, week_end, as_of, source, my_team, variance_scale, "
                                "rosters_dirty FROM projection.matchup_run").fetchone()
    assert row == [2027, 1, WEEK1[0], WEEK1[-1], AS_OF, SOURCE, "T00", 2.0, False]
    teams = {r[0]: r[1:] for r in conn.execute("SELECT team, opponent, expected_wins, games_played, games_remaining "
                                               "FROM projection.matchup_team")}
    assert set(teams) == set(TEAMS) and teams["T01"][0] == "T00" and teams["T00"][1] is not None
    assert teams["T00"][2:] == (2, 5)  # p00 前兩天有實際數據，as_of 起還有 5 場
    assert count(conn, "matchup_category") == 12 * len(CATEGORIES)
    pts = conn.execute("SELECT actual, projected FROM projection.matchup_category WHERE team = 'T00' AND category = 'pts'").fetchone()
    assert pts == (60.0, 60.0 + 5 * 10.0)
    lineup = conn.execute("SELECT game_date, slot, recommended FROM projection.matchup_lineup WHERE team = 'T00' "
                          "ORDER BY game_date").fetchall()
    assert [r[0] for r in lineup] == WEEK1 and [r[2] for r in lineup] == [False] * 3 + [True] * 4
    assert conn.execute("SELECT count(*) FROM projection.matchup_lineup WHERE team = 'T01'").fetchone() == (14,)
    stream = conn.execute("SELECT rank, add_id, drop_id, add_games FROM projection.matchup_stream WHERE team = 'T00' "
                          "ORDER BY rank").fetchall()
    assert stream[0] == (1, "f2", "p00", 4)
    assert conn.execute("SELECT count(*) FROM league.roster").fetchone() == (13,)


def test_preseason_preview_uses_week_one_and_recommends_every_day(env):
    conn, _ = env
    result = run(env, as_of=date(2026, 10, 10))
    assert result.written and result.matchup.week.week == 1
    assert conn.execute("SELECT sum(games_played) FROM projection.matchup_team").fetchone() == (0,)
    assert conn.execute("SELECT bool_and(recommended) FROM projection.matchup_lineup").fetchone() == (True,)


def test_playoff_week_without_matchups_only_has_lineups(env):
    conn, _ = env
    result = run(env, as_of=date(2026, 10, 26))
    assert result.written and result.message.endswith("T00 has no opponent")
    assert conn.execute("SELECT count(*), count(opponent), count(expected_wins) FROM projection.matchup_team").fetchone() == (12, 0, 0)
    assert conn.execute("SELECT count(win_prob) FROM projection.matchup_category").fetchone() == (0,)
    assert count(conn, "matchup_stream") == 0
    assert conn.execute("SELECT count(*), bool_or(recommended) FROM projection.matchup_lineup").fetchone() == (13 * 7, False)


def test_runs_coexist(env):
    conn, _ = env
    run(env)
    run(env)
    assert count(conn, "matchup_run") == 2 and count(conn, "matchup_team") == 24


def test_run_skips(env):
    conn, p = env
    assert run(env, as_of=date(2026, 11, 1)).message == "skipped: 2026-11-02 is after the last week of season 2027"
    assert run(env, season=2028).message == "skipped: weeks.csv has no season 2028"
    params = p["params.json"]
    params.write_text(json.dumps({"valuation": {"method": "g"}}))
    assert run(env).message == "skipped: params.json has no matchup block; run nba-analysis backtest-matchup"
    params.write_text(json.dumps(PARAMS))
    for name in ("weeks.csv", "schedule.csv", "rosters.csv", "league.json"):
        path = p[name]
        path.rename(path.with_suffix(".bak"))
        assert run(env).message == f"skipped: {path} not found"
        path.with_suffix(".bak").rename(path)
    truncate_projection(conn)
    r = run(env)
    assert not r.written and r.message.startswith("skipped: ") and "nba-analysis project --season 2027" in r.message
    assert count(conn, "matchup_run") == 0


def test_run_raises_on_invalid_schedule(env):
    conn, p = env
    p["schedule.csv"].write_text(SCHEDULE + "2027,2,T00,Nobody\n")
    with pytest.raises(CalendarError, match="unknown team 'Nobody'"):
        run(env)
    assert count(conn, "matchup_run") == 0


def test_render_summary(env):
    result = run(env)
    names = pd.Series({"p00": "Player Zero", "f2": "Free Two"})
    text = weekly.render_summary(result.matchup, names)
    assert "第 1 週（2026-10-19 – 2026-10-25）" in text and "T00 vs T01：預期勝類數" in text
    assert "2026-10-22 先發：" in text and "Player Zero" in text
    assert "Streaming（每週簽約上限 5 次）：" in text and "1. 簽 Free Two（剩 4 場）丟 Player Zero" in text
    assert sum(line.startswith(c) for line in text.splitlines() for c in CATEGORIES) == len(CATEGORIES)


def test_label():
    assert [weekly.label(p) for p in (0.95, 0.9, 0.8, 0.7, 0.5, 0.3, 0.2, 0.1, 0.0)] == [
        "穩贏", "穩贏", None, "關鍵", "關鍵", "關鍵", None, "必輸", "必輸"]
```

`tests/test_analysis_moves_run.py` 檔尾新增：

```python
def test_load_moves_params_reads_matchup_block(tmp_path):
    path = tmp_path / "params.json"
    path.write_text('{"valuation": {"method": "g"}, "moves": {"variance_scale": 3}}')
    assert moves.load_moves_params(path, "matchup") == ("g", None)
    path.write_text('{"valuation": {"method": "g"}, "matchup": {"variance_scale": 2.5}}')
    assert moves.load_moves_params(path, "matchup") == ("g", 2.5)
    path.write_text('{"valuation": {"method": "g"}, "matchup": {"variance_scale": 0}}')
    with pytest.raises(ValueError, match="matchup.variance_scale must be a positive number"):
        moves.load_moves_params(path, "matchup")
```

`tests/test_analysis_cli.py`：import 區改為（新增 `weekly` 與 `sample` 兩行）：

```python
import analysis.cli as cli
from analysis import weekly
from analysis.inseason import RunResult
from analysis.projection import PROJECTION_COLUMNS
from analysis.valuation import VALUE_COLUMNS
from tests.analysis_support import frame
from tests.support import truncate_projection
from tests.test_analysis_weekly_store import sample
```

檔尾新增：

```python
def test_matchup_command_prints_summary(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    seen = {}

    def fake_run(c, season, as_of, *paths):
        seen.update(season=season, as_of=as_of, paths=paths)
        return weekly.RunResult(True, "wrote matchup for season 2027 week 3", sample())

    monkeypatch.setattr(cli.weekly, "run", fake_run)
    monkeypatch.setattr(cli, "today_et", lambda: date(2026, 11, 2))
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": ["a1", "f1"],
                                                                        "display_name": ["Alpha", "Free"]}))
    result = runner.invoke(cli.app, ["matchup", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert seen["season"] == 2027 and seen["as_of"] == date(2026, 11, 2)
    assert seen["paths"] == (cli.PARAMS_PATH, cli.ROSTERS_PATH, cli.LEAGUE_PATH, cli.WEEKS_PATH, cli.SCHEDULE_PATH,
                             cli.INSEASON_ADJUSTMENTS_PATH)
    assert "A vs B：預期勝類數 6.60 : 4.40" in result.output and "2026-11-03 先發：Util Alpha" in result.output
    assert "1. 簽 Free（剩 3 場）丟 a2：ΔE +0.400，改善 pts，變差 —" in result.output
    assert result.output.rstrip().endswith("wrote matchup for season 2027 week 3")


def test_matchup_command_fails_on_skip(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    monkeypatch.setattr(cli.weekly, "run", lambda *a: weekly.RunResult(False, "skipped: weeks.csv has no season 2027"))
    result = runner.invoke(cli.app, ["matchup", "--season", "2027"])
    assert result.exit_code == 1 and "skipped: weeks.csv has no season 2027" in result.output
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_weekly_run.py tests/test_analysis_moves_run.py tests/test_analysis_cli.py -q`
Expected: FAIL——`AttributeError: module 'analysis.weekly' has no attribute 'wh'`（fixture 的 monkeypatch）、`load_moves_params() takes 1 positional argument but 2 were given`、`cli` 沒有 `weekly`。

- [ ] **Step 3: 實作 `analysis/moves.py`**

`load_moves_params` 整段換成：

```python
def load_moves_params(path: Path, block: str = "moves") -> tuple[str, float | None]:
    """讀一次 params.json，回傳 (valuation.method, <block>.variance_scale；沒有該區塊時為 None)。
    block 為 moves（C）或 matchup（D）。"""
    if not path.exists():
        raise FileNotFoundError(f"{path} 不存在，請先執行 nba-analysis backtest")
    try:
        raw = json.loads(path.read_text())
        method = raw["valuation"]["method"]
        if block not in raw:
            return method, None
        scale = float(raw[block]["variance_scale"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"params.json is invalid: {type(exc).__name__}: {exc}") from exc
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError(f"params.json is invalid: {block}.variance_scale must be a positive number")
    return method, scale
```

`load_state` 整段換成下面兩個函式（`NoProjectionError` 類別維持在它們之前）：

```python
def load_projection(conn, season: int, method: str) -> tuple[date | None, pd.DataFrame, pd.DataFrame, str]:
    """預測來源（spec §3.2）：最新的 B 快照；沒有快照時用 A 季前預測。回傳 (快照日或 None, 預測, 估值, 來源字串)；D 共用。"""
    as_of, proj, values = read_latest_snapshot(conn, season)
    if as_of is not None:
        return as_of, proj, values, f"B 季中快照 {as_of}"
    proj, values = read_projection(conn, season), read_values(conn, season, method)
    if proj.empty:
        raise NoProjectionError(f"season {season} 沒有預測，請先執行 nba-analysis project --season {season}")
    return None, proj, values, f"A 季前預測（{season} 季）"


def load_state(conn, season: int, league: League, method: str, variance_scale: float,
               players: pd.DataFrame) -> LeagueState:
    """預測來源見 load_projection；τ² 乘以 variance_scale（spec §4）。"""
    as_of, proj, values, source = load_projection(conn, season, method)
    if as_of is not None:
        weeks = remaining_weeks(wh.load_fantasy_weeks(conn), season, as_of)
    else:
        weeks = wh.load_week_counts(conn)[season]
    on_roster = set(players.loc[players["on_current_roster"].astype(bool), "player_id"])
    player_weeks = wh.load_player_weeks(conn)
    window = player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)]
    return build_state(proj, values.set_index("player_id")["dollars"].astype(float), weeks, league, on_roster,
                       weekly_variance(window), variance_scale, source, as_of)
```

- [ ] **Step 4: 實作 `analysis/weekly.py`**

module docstring 之後的 import 區整段換成：

```python
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.backtest_moves import outcomes
from analysis.calendar import LeagueWeek, load_matchups, load_weeks, opponents, target_week
from analysis.categories import CATEGORIES, NEGATIVE, PCT, STAT_COLUMNS
from analysis.inseason_adjustments import active_adjustments, load_inseason_adjustments
from analysis.league import League, load_league, write_roster
from analysis.lineup import BENCH, SLOTS, by_value, eligible, trim
from analysis.matchup import win_probs
from analysis.moves import NoProjectionError, load_moves_params, load_projection, rosters_dirty
from analysis.projection import TRAIN_SEASONS
from analysis.valuation import MIN_WEEKS, weekly_variance
```

`STREAM_COLUMNS = [...]` 那一行之後新增：

```python
WEEKLY_ADDS = 5
SUMMARY_STREAMS = 5
```

檔尾（`write_matchup` 之後）新增：

```python
def label(p: float) -> str | None:
    """類別取捨（spec §4.5），只供顯示。"""
    if p >= 0.9:
        return "穩贏"
    if p <= 0.1:
        return "必輸"
    if 0.3 <= p <= 0.7:
        return "關鍵"
    return None


def _fmt(cat: str, value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.3f}" if cat in PCT else f"{value:.1f}"


def render_summary(m: Matchup, names: pd.Series) -> str:
    """終端機摘要（spec §5.2）：我隊的對手、E、11 類勝率與標籤、明天先發、streaming 前 SUMMARY_STREAMS 名。"""
    t, w = m.team(m.my_team), m.week

    def name(pid: str) -> str:
        return str(names.get(pid, pid))

    lines = [f"第 {w.week} 週（{w.start} – {w.end}）{'季後賽' if w.playoff else ''}",
             f"資料來源：{m.source}；k = {m.variance_scale}；as_of {m.as_of}"]
    if m.rosters_dirty:
        lines.append("⚠️ league/rosters.csv 有未 commit 的修改")
    if t.opponent is None:
        lines.append(f"{t.team}：季後賽對手未定（只依價值排先發）")
    else:
        lines += [f"{t.team} vs {t.opponent}：預期勝類數 {t.expected_wins:.2f} : {len(CATEGORIES) - t.expected_wins:.2f}",
                  "", "類別      目前      預估   勝率  標籤"]
        lines += [f"{c:<7} {_fmt(c, a):>8} {_fmt(c, p):>8} {prob:6.2f}  {label(prob) or ''}".rstrip()
                  for c, a, p, prob in zip(CATEGORIES, display(t.actual), display(t.projected), t.win_probs)]
    tomorrow = next((d for d in w.days if d > m.as_of), None)
    if tomorrow is not None:
        slots = t.lineup[tomorrow]
        starters = sorted(((s, p) for p, s in slots.items() if s != BENCH), key=lambda sp: SLOTS.index(sp[0]))
        lines += ["", f"{tomorrow} 先發：" + ("、".join(f"{s} {name(p)}" for s, p in starters) or "（無）"),
                  f"{tomorrow} 板凳：" + ("、".join(name(p) for p, s in slots.items() if s == BENCH) or "（無）")]
    if t.opponent is not None:
        lines += ["", f"Streaming（每週簽約上限 {WEEKLY_ADDS} 次）："]
        lines += [f"  {i}. 簽 {name(r.add)}（剩 {r.add_games} 場）丟 {name(r.drop)}：ΔE {r.delta:+.3f}，"
                  f"改善 {r.gain_cat or '—'}，變差 {r.loss_cat or '—'}"
                  for i, r in enumerate(t.streams.head(SUMMARY_STREAMS).itertuples(index=False), start=1)] or ["  （沒有建議）"]
    return "\n".join(lines)


@dataclass(frozen=True)
class RunResult:
    written: bool
    message: str
    matchup: Matchup | None = None


def run(conn, season: int, as_of: date, params_path: Path, rosters_path: Path, league_path: Path, weeks_path: Path,
        schedule_path: Path, adjustments_path: Path) -> RunResult:
    """算 12 隊本週的對戰、先發與 streaming，新增一組 projection.matchup_*（spec §5）；`nba-analysis matchup` 與
    `nba update` 共用。名單整表覆寫到 league.roster，與結果在同一個 transaction 寫入。
    週曆、賽程、名單檔、league.json、params.json 的 matchup 區塊或該季預測不存在，或已過最後一週時回傳略過原因；
    其他問題直接拋出。"""
    for path in (weeks_path, schedule_path, rosters_path, league_path):
        if not path.exists():
            return RunResult(False, f"skipped: {path} not found")
    method, variance_scale = load_moves_params(params_path, "matchup")
    if variance_scale is None:
        return RunResult(False, "skipped: params.json has no matchup block; run nba-analysis backtest-matchup")
    weeks = load_weeks(weeks_path)
    if not (weeks["season"] == season).any():
        return RunResult(False, f"skipped: {weeks_path.name} has no season {season}")
    week = target_week(weeks, season, as_of)
    if week is None:
        return RunResult(False, f"skipped: {as_of + timedelta(days=1)} is after the last week of season {season}")
    players = wh.load_players(conn)
    known = set(players["player_id"])
    league = load_league(rosters_path, league_path, known)
    matchups = load_matchups(schedule_path, weeks, set(league.rosters["team"]))
    try:
        _, proj, values, source = load_projection(conn, season, method)
    except NoProjectionError as exc:
        return RunResult(False, f"skipped: {exc}")
    adjustments = active_adjustments(load_inseason_adjustments(adjustments_path, known), season, as_of)
    player_weeks = wh.load_player_weeks(conn)
    window = player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)]
    schedule = wh.load_schedule(conn)
    inp = build_inputs(week, as_of, league, opponents(matchups, season, week.week), proj, values, players,
                       schedule[schedule["season"] == season], wh.load_games(conn), adjustments,
                       variance_scale * game_variance(window))
    m = Matchup(week, as_of, source, league.my_team, variance_scale, rosters_dirty(rosters_path, league_path),
                compute(inp))
    with conn.transaction():
        write_roster(conn, league)
        write_matchup(conn, m)
    mine = m.team(league.my_team)
    tail = (f"{mine.team} vs {mine.opponent} E = {mine.expected_wins:.2f}" if mine.opponent
            else f"{mine.team} has no opponent")
    return RunResult(True, f"wrote matchup for season {season} week {week.week} ({week.start} – {week.end}) "
                           f"from {source}: {tail}", m)
```

- [ ] **Step 5: 實作 CLI**

`analysis/cli.py`：

- `from analysis import inseason, moves` 改為 `from analysis import inseason, moves, weekly`。
- `LEAGUE_PATH = ROOT / "league" / "league.json"` 之後新增：

```python
WEEKS_PATH = ROOT / "league" / "weeks.csv"
SCHEDULE_PATH = ROOT / "league" / "schedule.csv"
```

- 檔尾新增：

```python
@app.command("matchup")
def matchup_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """本週對戰：12 隊的類別勝率、每日先發與 streaming 新增一組到 projection.matchup_*、覆寫 league.roster，並印出我隊摘要。"""
    with connect() as conn:
        try:
            result = weekly.run(conn, season, today_et(), PARAMS_PATH, ROSTERS_PATH, LEAGUE_PATH, WEEKS_PATH,
                                SCHEDULE_PATH, INSEASON_ADJUSTMENTS_PATH)
        except (FileNotFoundError, ValueError) as exc:
            _fail(str(exc))
        if not result.written:
            _fail(result.message)
        names = wh.load_players(conn).set_index("player_id")["display_name"]
    typer.echo(weekly.render_summary(result.matchup, names))
    typer.echo(result.message)
```

（`CalendarError`、`LeagueError`、`InseasonAdjustmentError` 都是 `ValueError`，會被 `_fail` 乾淨地印出。）

- [ ] **Step 6: 文件**

`README.md`：

分層表的 `league` 列改為：

```
| `league` | Alembic + analysis | 聯盟名單，`nba-analysis moves` 與 `nba-analysis matchup` 每次覆寫 |
```

分析引擎指令表，在 `moves` 那一列之後新增：

```
| `venv/bin/nba-analysis matchup --season 2027` | 本週 H2H 對戰（設計：`docs/superpowers/specs/2026-10-04-weekly-matchup-design.md`）：依 `league/weeks.csv` 取包含明天的那一週、依 `league/schedule.csv` 取對手，12 隊各算一次 11 類勝率與預期勝類數、每日先發（明天起為我方建議）與 streaming，新增一組到 `projection.matchup_run`／`matchup_team`／`matchup_category`／`matchup_lineup`／`matchup_stream`（舊結果保留），並覆寫 `league.roster`；終端機印出我隊摘要；需要 `params.json` 的 `matchup` 區塊 |
```

「新版本 migration 後…」那一段改為：

```
新版本 migration 後，執行 `nba update` / `nba-analysis value` / `nba-analysis moves` / `nba-analysis matchup` 前需先執行 `venv/bin/nba db up`；執行順序為：`nba db up` → `nba-analysis value --season <季>` (填充每場估值) → `nba-analysis moves --season <季>` (寫入 league.roster 與 12 隊資料) → `nba-analysis matchup --season <季>`（寫入本週對戰）。
```

在「聯盟名單寫在 `league/rosters.csv`…」那一段之後新增一段：

```
聯盟週曆寫在 `league/weeks.csv`（`season`、`week`、`start`、`end`、`playoff`；美東日期、含起訖；週次從 1 連號，前後週不可重疊或有空隙；第 7、17 週為 14 天），對戰賽程寫在 `league/schedule.csv`（`season`、`week`、`team_a`、`team_b`，隊名寫法同 `rosters.csv`）。兩個檔案只有 `matchup` 使用，A、B、C 仍用 `fantasy_weeks.csv` 的週一到週日；季後賽對手確定後再補列，某週沒有列時該週只排先發、不算勝率與 streaming。
```

「每季開幕前依序執行…」那一段的括號改為 `（`nba-analysis moves` 需要 `moves` 區塊，`nba-analysis matchup` 需要 `matchup` 區塊）`，即整段為：

```
每季開幕前依序執行 `nba-analysis backtest` → `nba-analysis backtest-inseason` → `nba-analysis backtest-moves` → `nba-analysis backtest-matchup` → `nba-analysis project --season <季>`；`backtest` 會重寫 `params.json`、移除 `inseason`、`moves` 與 `matchup` 三個區塊，所以之後一定要重跑 `backtest-inseason`、`backtest-moves` 與 `backtest-matchup`（`nba-analysis moves` 需要 `moves` 區塊，`nba-analysis matchup` 需要 `matchup` 區塊）。
```

- [ ] **Step 7: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_weekly_run.py tests/test_analysis_moves_run.py tests/test_analysis_moves_state.py tests/test_analysis_cli.py -q`
Expected: PASS。

再跑全套：`venv/bin/pytest -q`，Expected: 全數 PASS。

- [ ] **Step 8: Commit**

```bash
git add analysis/moves.py analysis/weekly.py analysis/cli.py README.md tests/test_analysis_weekly_run.py \
  tests/test_analysis_moves_run.py tests/test_analysis_cli.py
git commit -m "feat(matchup): add weekly.run and nba-analysis matchup with terminal summary

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: `nba update` 整合與文件收尾

**Files:**
- Modify: `ingest/cli.py`
- Modify: `tests/test_cli.py`
- Modify: `README.md`、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`（§8）、`docs/superpowers/specs/2026-10-04-weekly-matchup-design.md`（狀態行）

**Interfaces:**
- Consumes: Task 7 `analysis.weekly.run(...)`、`RunResult`；`analysis.cli.WEEKS_PATH`、`SCHEDULE_PATH`。
- Produces: `ingest.cli._update_matchup(conn, stats, today) -> bool`；`nba update` 依序執行季中快照 → 交易建議 → 每週對戰，各步錯誤隔離；`args.matchup`、`counts.matchup_run`、`errors[].table == "matchup"`。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_cli.py`：

import 區在 `from analysis.moves import RunResult as MovesResult` 之後新增：

```python
from analysis.weekly import RunResult as MatchupResult
```

`env` fixture 的 `monkeypatch.setattr(cli.analysis_moves, "run", fake_moves)` 之後、`return calls` 之前新增：

```python
    calls["matchup"] = []

    def fake_matchup(conn, season, as_of, *paths):
        calls["matchup"].append((season, as_of, len(calls["moves"])))
        if calls.get("matchup_raise"):
            raise calls["matchup_raise"]
        return calls.get("matchup_result", MatchupResult(False, "skipped: test"))

    monkeypatch.setattr(cli.analysis_weekly, "run", fake_matchup)
```

`test_update_skips_inseason_when_dbt_test_fails` 與 `test_backfill_does_not_run_inseason` 的最後各加一行：

```python
    assert env["matchup"] == []
```

檔尾新增：

```python
MATCHUP_MESSAGE = ("wrote matchup for season 2027 week 3 (2026-11-02 – 2026-11-08) from A 季前預測（2027 季）: "
                   "IU 信徒 vs Evan E = 6.10")


def test_update_writes_matchup_after_moves(env, conn, monkeypatch):
    env["matchup_result"] = MatchupResult(True, MATCHUP_MESSAGE)
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({"espn_news": 1}, []))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0, result.output
    assert len(env["matchup"]) == 1 and env["matchup"][0][2] == 1  # 交易建議已先執行
    assert env["matchup"][0][0] == cli.analysis_inseason.season_of(env["matchup"][0][1])
    assert last_run(conn)[2:4] == ("success", {"espn_news": 1, "matchup_run": 1})
    assert last_run(conn)[1]["matchup"] == MATCHUP_MESSAGE
    assert f"matchup: {MATCHUP_MESSAGE}" in result.output
    assert env["backup"] == 1


def test_update_skipped_matchup_is_success(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0
    assert "matchup: skipped: test" in result.output
    assert last_run(conn)[1]["matchup"] == "skipped: test" and "matchup_run" not in last_run(conn)[3]


def test_update_matchup_failure_is_partial_and_still_backs_up(env, conn, monkeypatch):
    env["matchup_raise"] = ValueError("weeks.csv: missing columns ['playoff']")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    args, status, counts, errors = last_run(conn)[1:5]
    assert status == "partial" and "matchup_run" not in counts and "matchup" not in args
    assert errors[0]["table"] == "matchup" and "playoff" in errors[0]["error"]
    assert args["moves"] == "skipped: test"
    assert env["backup"] == 1


def test_update_runs_matchup_after_moves_failure(env, conn, monkeypatch):
    env["moves_raise"] = RuntimeError("moves boom")
    env["matchup_result"] = MatchupResult(True, MATCHUP_MESSAGE)
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    args, status, counts, errors = last_run(conn)[1:5]
    assert status == "partial" and [e["table"] for e in errors] == ["moves"]
    assert counts == {"matchup_run": 1} and args["matchup"] == MATCHUP_MESSAGE
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_cli.py -q`
Expected: FAIL——`AttributeError: module 'ingest.cli' has no attribute 'analysis_weekly'`（每個用到 `env` 的測試）。

- [ ] **Step 3: 實作 `ingest/cli.py`**

import 區：`from analysis import moves as analysis_moves` 之後新增一行，並把 `analysis.cli` 的 import 改為多行：

```python
from analysis import weekly as analysis_weekly
from analysis.cli import (INSEASON_ADJUSTMENTS_PATH, LEAGUE_PATH, PARAMS_PATH, ROSTERS_PATH, SCHEDULE_PATH,
                          WEEKS_PATH)
```

`update` 的 docstring 改為：

```python
    """每日更新：賽程、summary、名單、傷病、新聞 → dbt → 季中快照 → waiver 與交易建議 → 每週對戰 → 備份。"""
```

`_after_dbt` 整段換成：

```python
def _after_dbt(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """dbt 後依序產生季中快照、waiver／交易建議與每週對戰，各步各自隔離錯誤；前一步略過或失敗仍會執行後面的步驟
    （web spec 2026-10-03-inseason-moves-web-design §3.2、D spec 2026-10-04-weekly-matchup-design §5.2）。回傳是否有任一步失敗。"""
    inseason_failed = _update_inseason(conn, stats, today)
    moves_failed = _update_moves(conn, stats, today)
    matchup_failed = _update_matchup(conn, stats, today)
    return inseason_failed or moves_failed or matchup_failed
```

在 `_update_moves` 之後（`_dbt_failed` 之前）新增：

```python
def _update_matchup(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """重算本週 12 隊的對戰、先發與 streaming 並寫入 projection.matchup_* 與 league.roster（不印摘要）。回傳是否失敗；失敗不阻擋備份。"""
    try:
        result = analysis_weekly.run(conn, analysis_inseason.season_of(today), today, PARAMS_PATH, ROSTERS_PATH,
                                     LEAGUE_PATH, WEEKS_PATH, SCHEDULE_PATH, INSEASON_ADJUSTMENTS_PATH)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        stats.errors.append({"table": "matchup", "key": today.isoformat(), "url": None, "error": repr(exc)})
        return True
    typer.echo(f"matchup: {result.message}")
    stats.notes["matchup"] = result.message
    if result.written:
        stats.counts["matchup_run"] = 1
    return False
```

- [ ] **Step 4: 文件**

`README.md`：

指令表的 `nba update` 列改為：

```
| `venv/bin/nba update` | 每日更新：賽程、summary、名單、傷病、新聞 → dbt → 季中快照（例行賽期間）→ waiver 與交易建議（寫入資料庫）→ 每週對戰（寫入資料庫）→ 備份 |
```

「每次執行都記錄在 `raw.ingest_run`…」那一段的最後新增一句：

```
本週對戰的結果記在 `args.matchup`，寫入時 `counts.matchup_run` 為 1；`league/weeks.csv`、`league/schedule.csv`、名單檔、`league.json`、`params.json` 的 `matchup` 區塊或該季預測不存在，或已過最後一週時略過，不算錯誤；季中快照或交易建議略過、失敗時仍會執行。
```

分析引擎指令表 `matchup` 列的結尾 `；需要 `params.json` 的 `matchup` 區塊 |` 改為：

```
；需要 `params.json` 的 `matchup` 區塊；`nba update` 會自動執行（只寫資料庫，不印摘要） |
```

`docs/superpowers/specs/2026-10-03-inseason-update-design.md` §8，在「季中快照之後，`nba update` 另呼叫 `analysis.moves.run`…」那一行之後新增：

```
- 交易建議之後，`nba update` 再呼叫 `analysis.weekly.run`（D 的每週對戰；2026-10-04 追加，見 `docs/superpowers/specs/2026-10-04-weekly-matchup-design.md` §5.2）；前面兩步略過或失敗都不影響這一步，結果記在 `args.matchup`，寫入時 `counts.matchup_run` ＝ 1。
```

`docs/superpowers/specs/2026-10-04-weekly-matchup-design.md` 第 4 行 `- 狀態：設計中` 改為：

```
- 狀態：已實作（分析端）
```

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_cli.py -q`
Expected: PASS。

再跑全套：`venv/bin/pytest -q`，Expected: 全數 PASS。最後確認 `analysis` 沒有 import `ingest`：

Run: `grep -rn "ingest" analysis/*.py`
Expected: 沒有任何輸出。

- [ ] **Step 6: Commit**

```bash
git add ingest/cli.py tests/test_cli.py README.md docs/superpowers/specs/2026-10-03-inseason-update-design.md \
  docs/superpowers/specs/2026-10-04-weekly-matchup-design.md
git commit -m "feat(update): run weekly matchup after waiver and trade moves

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## 交付後（controller／使用者執行，不派 subagent）

- [ ] **實際校準（controller，在 `feat/weekly-matchup` 上）**

Run: `venv/bin/nba-analysis backtest-matchup`（只讀 dev DB 的 mart，寫 `docs/backtests/YYYY-MM-DD-matchup-calibration.md` 與 `projections/params.json`）
- 通過：commit 報告與 `params.json`（`docs: add matchup calibration report`，結尾加 Co-Authored-By 行）。
- 明顯偏差（結束碼 1、`params.json` 未動）：**停下**，把報告的校準表給使用者決定（spec §7）。

- [ ] **dev DB 與第一份結果（使用者）**

merge 後執行 `venv/bin/nba db up`（套用 0007），再執行 `venv/bin/nba-analysis matchup --season 2027`；之後 `nba update` 每天自動執行。API 端（`nba-fantasy-api`）此時才有資料可讀。

---

## 待使用者確認

以下是 spec 沒有寫明、或與實際資料有出入的地方。計畫先採用「預設」欄的做法（已寫進上方任務），改成其他選項時只動對應任務。

| # | 問題 | 預設 | 其他選項 |
|---|---|---|---|
| 1 | §4.3「當天有比賽」用在**已發生日**：球隊有賽程但球員沒上場（DNP、未列傷兵）時怎麼算？ | 已發生日只有「當天有實際數據（上場時間 > 0）」的球員是候選人；沒上場的人坐板凳、不佔位置 | 依球隊賽程：DNP 的人仍可能被依價值排進先發、該格貢獻 0（比較接近「事前排好、事後才知道 DNP」，但會讓已發生的累積偏低） |
| 2 | 每隊的 E、類別勝率、`projected` 都從**該隊自己的視角**算（自己依建議、對手依價值），所以 A、B 兩列的 `expected_wins` 相加不一定剛好是 11，對手那一列的 `projected` 也不是我方勝率所用的對手陣容 | 照 spec §5.1 的欄位存（每隊一列、各自視角）；API 的 `opponent_expected_wins` 與對手 `projected` 取對手那一列 | (a) API 以 `11 − E` 顯示對手預期勝類數（頁首 `6.4 : 4.6` 一定相加為 11）；(b) 另加欄位存「我方視角下的對手預估」（要改 §5.1 schema） |
| 3 | §4.4 Streaming 的 ΔE 比較基準 | 目前名單、未來日子「依價值排」的 E（與換人後依價值重排同一種排法） | 用 §4.3 的建議陣容當基準：換人後只依價值重排，ΔE 會系統性偏低、建議變少 |
| 4 | §5.1 命中率類的 `actual`／`projected`「為百分比」的數值格式 | 存比例 0–1（例如 `0.4751`），由網頁格式化 | 存 0–100（例如 `47.51`） |
| 5 | 自由球員沒有 Yahoo 位置（`rosters.csv` 只有已被選的球員） | 用 `mart.dim_player.position`（ESPN 的 `G`／`F`／`C`；`G` 可放 PG、SG、G） | 另維護自由球員的 Yahoo 位置檔（人工成本高） |
| 6 | `weekly.run` 是否也覆寫 `league.roster` | 是，與結果同一個 transaction（API 的 `lineup.players` 依 `league.roster.roster_order` 排序；單獨執行 `matchup` 時名單才不會過時） | 否，只由 `moves` 覆寫 |
| 7 | §4.6 對手未定的隊，未來日子的 `recommended` | `false`（只依價值排，不是 ΔE 建議） | `true`（網頁一律從明天起標示為建議） |
| 8 | §7 校準只選**一個** k 套用兩個檢查點 | 照 spec。controller 規劃時在 dev 資料以本計畫的程式試跑：池化 k* ＝ 2.5、判定通過；但週初檢查點偏過度自信（兩端分位差距約 0.05）、第 4 天檢查點偏保守（約 0.06），單一 k 是折衷 | 依剩餘天數（或檢查點）各選一個 k（要改 spec §4.2、§7 與 `params.json` 格式） |
| 9 | `mart.fct_player_game` 含 NBA Cup 淘汰賽（`game_type = 'cup_knockout'`），Yahoo 不計冠軍戰 | 照原樣全部計入（每季影響 1 天、2 隊） | 排除冠軍戰（需要能分辨冠軍戰與 8 強、4 強的欄位，目前沒有） |
