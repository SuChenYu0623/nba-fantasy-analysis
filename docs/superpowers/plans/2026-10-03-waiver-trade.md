# Waiver 與交易建議（子專案 C）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 依聯盟 12 隊實際名單，找出讓我隊「每週對 11 隊預期勝類數」提升最多的 waiver 與交易，並用歷史資料驗證勝率模型的校準。

**Architecture:** `analysis/league.py` 讀取並驗證人工維護的 `league/rosters.csv`；`analysis/matchup.py` 以常態近似算各類勝率（不依賴名單，供 D 重用）；`analysis/moves.py` 讀取最新的 B 快照（沒有則用 A 季前預測）組成聯盟狀態，向量化搜尋 waiver 與 1換1／2換1／1換2 交易並產出報告；`analysis/backtest_moves.py` 隨機組聯盟、以歷史逐週資料檢查勝率校準。

**Tech Stack:** Python 3.12、pandas、numpy、scipy（`scipy.stats.norm`，已是依賴）、psycopg 3、Typer、pytest。

**Spec:** `docs/superpowers/specs/2026-10-03-waiver-trade-design.md`

## Global Constraints

- 一律用 `venv/bin/pytest`、`venv/bin/python`；不新增任何依賴套件。
- 測試共用 `nba_test` 資料庫：同一時間只能有一個 pytest 在跑。
- 不印出、不讀取 `.env` 的內容。
- `analysis` 不 import `ingest`。
- 季別一律為結束年份（2027 = 2026-27）。
- 11 類與順序一律用 `analysis.categories.CATEGORIES`；命中率類線性化用 `analysis.valuation.contributions`（與 A 相同）。
- 聯盟：12 隊；`slot` 只能是 `PG`、`SG`、`G`、`SF`、`PF`、`F`、`C`、`Util`、`BN`、`IL`；`IL` 球員不計入戰力、不可被丟或交易。
- 不留死碼；docstring／註解用繁體中文，與既有檔案風格一致。
- 改 code 的同一個 commit 同步更新會因此失真的文件（README、spec）。
- commit message 結尾加你所在環境提供的 `Co-Authored-By` 行。

## Review Focus

1. 名單上有球員找不到預測（例如不在 B 的球員池）：視為週量 0，列在報告，不可崩潰（Task 3 `test_rostered_player_without_projection_is_zero_and_listed`）。
2. 我隊有 IL 球員：不計入戰力、不出現在 waiver 的丟人選項或交易的給出名單（Task 4 `test_il_player_never_dropped`、Task 5 `test_il_players_are_not_traded`）。
3. 沒有任何自由球員：2 換 1 仍要能算（不補人），waiver 回傳空表（Task 4 `test_no_free_agents`、Task 5 `test_two_for_one_without_free_agents`）。
4. `league.json` 的隊名與 CSV 不一致（例如多了空白）：清楚的錯誤訊息（Task 1 `test_my_team_must_exist`）。
5. 今天沒有快照、但前幾天有：使用最新一天的快照（Task 3 `test_latest_snapshot_is_used`）。

---

### Task 1: 聯盟名單讀取與驗證

**Files:**
- Create: `analysis/league.py`
- Test: `tests/test_analysis_league.py`

**Interfaces:**
- Produces: `ROSTER_COLUMNS = ["team", "player_id", "name", "yahoo_positions", "slot"]`、`SLOTS`、`LEAGUE_TEAMS = 12`
- Produces: `LeagueError(ValueError)`
- Produces: `League(my_team: str, rosters: pd.DataFrame)`（frozen dataclass），方法 `active() -> dict[str, list[str]]`：每隊非 IL 球員 ID，依 CSV 出現順序
- Produces: `load_league(rosters_path: Path, league_path: Path, known_players: set[str]) -> League`

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_league.py`：

```python
import json

import pytest

from analysis.league import LeagueError, load_league

HEADER = "team,player_id,name,yahoo_positions,slot\n"
KNOWN = {f"{t}{i}" for t in range(12) for i in range(3)}


def rows(teams: int = 12) -> str:
    out = []
    for t in range(teams):
        out.append(f"T{t},{t}0,Player {t}0,PG,PG")
        out.append(f"T{t},{t}1,Player {t}1,C,BN")
        out.append(f"T{t},{t}2,Player {t}2,SF,IL")
    return "\n".join(out) + "\n"


def write(tmp_path, body: str, my_team: str = "T0"):
    rosters, league = tmp_path / "rosters.csv", tmp_path / "league.json"
    rosters.write_text(HEADER + body)
    league.write_text(json.dumps({"my_team": my_team}, ensure_ascii=False))
    return rosters, league


def test_loads_league_and_active_excludes_il(tmp_path):
    league = load_league(*write(tmp_path, rows()), KNOWN)
    assert league.my_team == "T0"
    assert list(league.rosters.columns) == ["team", "player_id", "name", "yahoo_positions", "slot"]
    active = league.active()
    assert len(active) == 12 and active["T0"] == ["00", "01"]


def test_reports_every_problem(tmp_path):
    body = rows(11) + "T11,999,Ghost,PG,PG\nT11,00,Dup,PG,BN\nT11,111,,PG,Bench\n"
    with pytest.raises(LeagueError) as exc:
        load_league(*write(tmp_path, body), KNOWN | {"111"})
    msg = str(exc.value)
    for expected in ("line 35: unknown player_id 999", "line 36: player_id 00 duplicates line 2",
                     "line 37: name is required", "line 37: slot must be one of"):
        assert expected in msg


def test_team_count_must_be_twelve(tmp_path):
    with pytest.raises(LeagueError, match="expected 12 teams, got 11"):
        load_league(*write(tmp_path, rows(11)), KNOWN)


def test_my_team_must_exist(tmp_path):
    with pytest.raises(LeagueError, match="my_team 'T0 ' is not a team"):
        load_league(*write(tmp_path, rows(), my_team="T0 "), KNOWN)


def test_missing_files_and_columns(tmp_path):
    with pytest.raises(LeagueError, match="不存在"):
        load_league(tmp_path / "none.csv", tmp_path / "league.json", KNOWN)
    rosters, league = write(tmp_path, rows())
    rosters.write_text("team,player_id\n")
    with pytest.raises(LeagueError, match="missing columns"):
        load_league(rosters, league, KNOWN)
    rosters, league = write(tmp_path, rows())
    league.write_text("{}")
    with pytest.raises(LeagueError, match="league.json is invalid"):
        load_league(rosters, league, KNOWN)
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_league.py -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'analysis.league'`）

- [ ] **Step 3: 實作**

`analysis/league.py`：

```python
"""聯盟名單（C spec §3.1）：人工維護的 league/rosters.csv 與 league/league.json。"""
import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

ROSTER_COLUMNS = ["team", "player_id", "name", "yahoo_positions", "slot"]
SLOTS = ("PG", "SG", "G", "SF", "PF", "F", "C", "Util", "BN", "IL")
LEAGUE_TEAMS = 12


class LeagueError(ValueError):
    pass


@dataclass(frozen=True)
class League:
    my_team: str
    rosters: pd.DataFrame

    def active(self) -> dict[str, list[str]]:
        """每隊非 IL 球員（spec §4 的陣容 R），依 CSV 順序。"""
        active = self.rosters[self.rosters["slot"] != "IL"]
        return {team: list(group["player_id"]) for team, group in active.groupby("team", sort=False)}


def load_league(rosters_path: Path, league_path: Path, known_players: set[str]) -> League:
    if not rosters_path.exists():
        raise LeagueError(f"{rosters_path} 不存在")
    df = pd.read_csv(rosters_path, dtype=str, keep_default_na=False)
    missing = [c for c in ROSTER_COLUMNS if c not in df.columns]
    if missing:
        raise LeagueError(f"{rosters_path}: missing columns {missing}")
    problems = []
    seen: dict[str, int] = {}
    for i, row in enumerate(df.itertuples(index=False), start=2):
        for col in ROSTER_COLUMNS:
            if not getattr(row, col).strip():
                problems.append(f"line {i}: {col} is required")
        if row.player_id and row.player_id not in known_players:
            problems.append(f"line {i}: unknown player_id {row.player_id}")
        if row.player_id in seen:
            problems.append(f"line {i}: player_id {row.player_id} duplicates line {seen[row.player_id]}")
        elif row.player_id:
            seen[row.player_id] = i
        if row.slot and row.slot not in SLOTS:
            problems.append(f"line {i}: slot must be one of {', '.join(SLOTS)}, got {row.slot!r}")
    teams = set(df.loc[df["team"].str.strip() != "", "team"])
    if len(teams) != LEAGUE_TEAMS:
        problems.append(f"expected {LEAGUE_TEAMS} teams, got {len(teams)}")
    if problems:
        raise LeagueError("\n".join(problems))
    if not league_path.exists():
        raise LeagueError(f"{league_path} 不存在")
    try:
        my_team = json.loads(league_path.read_text())["my_team"]
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise LeagueError(f"{league_path.name} is invalid: {type(exc).__name__}: {exc}") from exc
    if my_team not in teams:
        raise LeagueError(f"my_team {my_team!r} is not a team in {rosters_path.name}")
    return League(my_team, df[ROSTER_COLUMNS].reset_index(drop=True))
```

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_league.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/league.py tests/test_analysis_league.py
git commit -m "feat: load and validate league rosters"
```

---

### Task 2: 類別勝率（常態近似）

**Files:**
- Create: `analysis/matchup.py`
- Test: `tests/test_analysis_matchup.py`

**Interfaces:**
- Produces: `team_amounts(x: pd.DataFrame, ids) -> np.ndarray`：陣容各類週量 μ（形狀 `(C,)`，順序 `CATEGORIES`）；`x` 的 index 為 player_id、欄位含 `CATEGORIES`；不在 `x` 的球員視為 0
- Produces: `win_probs(mu_a, n_a, mu_b, n_b, tau2) -> np.ndarray`：A 在各類勝 B 的機率；`mu` 形狀 `(..., C)`、`n` 形狀 `(...)`、`tau2` 形狀 `(C,)`，可 broadcast
- Produces: `expected_wins(probs) -> np.ndarray`：`(..., T, C)` → `(...)`，各對手 11 類加總後對 T 取平均

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_matchup.py`：

```python
import numpy as np
import pandas as pd
import pytest
from scipy.stats import norm

from analysis.categories import CATEGORIES
from analysis.matchup import expected_wins, team_amounts, win_probs

C = len(CATEGORIES)


def test_team_amounts_sums_and_treats_missing_as_zero():
    x = pd.DataFrame([[1.0] * C, [2.0] * C], index=["a", "b"], columns=list(CATEGORIES))
    assert team_amounts(x, ["a", "b", "ghost"]).tolist() == [3.0] * C
    assert team_amounts(x, []).tolist() == [0.0] * C


def test_equal_teams_are_coin_flips():
    mu = np.ones(C)
    assert np.allclose(win_probs(mu, 13, mu, 13, np.ones(C)), 0.5)


def test_hand_calculation_and_direction():
    tau2 = np.full(C, 0.5)
    p = win_probs(np.ones(C), 1, np.zeros(C), 1, tau2)
    assert p[0] == pytest.approx(norm.cdf(1.0))
    assert np.allclose(win_probs(np.zeros(C), 1, np.ones(C), 1, tau2), 1 - norm.cdf(1.0))


def test_zero_variance_is_half():
    assert np.allclose(win_probs(np.ones(C), 0, np.ones(C), 0, np.ones(C)), 0.5)


def test_broadcast_over_candidates_and_opponents():
    mu_me = np.zeros((4, 1, C)) + np.arange(4)[:, None, None]
    mu_opp = np.zeros((1, 3, C))
    p = win_probs(mu_me, np.full((4, 1), 13), mu_opp, np.full((1, 3), 13), np.ones(C))
    assert p.shape == (4, 3, C)
    assert np.all(np.diff(p[:, 0, 0]) > 0)


def test_expected_wins_hand_example():
    probs = np.zeros((1, 2, C))
    probs[0, 0, :2] = [0.8, 0.6]
    probs[0, 1, :2] = [0.4, 0.2]
    assert expected_wins(probs).tolist() == pytest.approx([(1.4 + 0.6) / 2])
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_matchup.py -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'analysis.matchup'`）

- [ ] **Step 3: 實作**

`analysis/matchup.py`：

```python
"""每週對戰的類別勝率（C spec §4）：常態近似。只依賴每類週量與 τ²，不讀名單（D 重用）。"""
import numpy as np
import pandas as pd
from scipy.stats import norm

from analysis.categories import CATEGORIES


def team_amounts(x: pd.DataFrame, ids) -> np.ndarray:
    """陣容各類週量 μ；不在 x 的球員視為 0。"""
    return x.reindex(list(ids)).fillna(0.0)[list(CATEGORIES)].to_numpy(dtype=float).sum(axis=0)


def win_probs(mu_a, n_a, mu_b, n_b, tau2) -> np.ndarray:
    """A 在各類勝 B 的機率 Φ((μ_A − μ_B) / √((n_A + n_B)·τ²))。mu (..., C)、n (...)，可 broadcast。"""
    diff = np.asarray(mu_a, dtype=float) - np.asarray(mu_b, dtype=float)
    var = (np.asarray(n_a, dtype=float) + np.asarray(n_b, dtype=float))[..., None] * np.asarray(tau2, dtype=float)
    diff, var = np.broadcast_arrays(diff, var)
    z = np.divide(diff, np.sqrt(var), out=np.zeros(diff.shape), where=var > 0)
    return norm.cdf(z)


def expected_wins(probs) -> np.ndarray:
    """(..., T, C) 勝率 → 每週預期勝類數：各對手 11 類加總後取平均。"""
    return np.asarray(probs).sum(axis=-1).mean(axis=-1)
```

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_matchup.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/matchup.py tests/test_analysis_matchup.py
git commit -m "feat: add normal-approximation category win probabilities"
```

---

### Task 3: 聯盟狀態（預測來源、自由球員、每類週量）

**Files:**
- Modify: `analysis/store.py`（新增 `read_values`、`read_latest_snapshot`）
- Create: `analysis/moves.py`（本 Task 只放 `LeagueState`、`build_state`、`load_state`）
- Test: `tests/test_analysis_moves_state.py`

**Interfaces:**
- Consumes: Task 1 `League`；`analysis.valuation.weekly_expectation`、`contributions`、`weekly_variance`；`analysis.inseason.remaining_weeks`；`analysis.projection.TRAIN_SEASONS`
- Produces（store）：
  - `read_values(conn, season: int, method: str) -> pd.DataFrame`（欄位 `VALUE_FIELDS`）
  - `read_latest_snapshot(conn, season: int) -> tuple[date | None, pd.DataFrame, pd.DataFrame]`：最新 `as_of` 與該日的 `inseason_projection`（欄位 `INSEASON_COLUMNS`）、`inseason_value`（欄位 `VALUE_FIELDS`）；沒有快照時 `(None, 空表, 空表)`
- Produces（moves）：
  - `LeagueState`（frozen dataclass）：`x: pd.DataFrame`（index player_id、欄位 `CATEGORIES`）、`dollars: pd.Series`、`teams: dict[str, list[str]]`（每隊非 IL）、`me: str`、`free_agents: list[str]`、`tau2: np.ndarray`（`CATEGORIES` 順序）、`source: str`、`missing: list[str]`
  - `build_state(proj, dollars, weeks, league, on_roster, tau2, source) -> LeagueState`
  - `load_state(conn, season, league, method) -> LeagueState`

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_moves_state.py`：

```python
from datetime import date

import numpy as np
import pandas as pd
import pytest

from analysis import moves
from analysis.categories import CATEGORIES
from analysis.league import League
from analysis.projection import PROJECTION_COLUMNS
from analysis.store import INSEASON_COLUMNS, read_latest_snapshot, write_projection, write_snapshot, write_values
from analysis.valuation import VALUE_COLUMNS
from tests.support import truncate_projection

TAU2 = dict.fromkeys(CATEGORIES, 1.0)


def proj_rows(ids, pts=10.0, games=82.0) -> pd.DataFrame:
    rows = []
    for i, pid in enumerate(ids):
        row = dict.fromkeys(PROJECTION_COLUMNS, 1.0)
        row |= {"player_id": pid, "position": "G", "adjusted": False, "pts": pts + i, "games": games,
                "fga": 10.0, "fgm": 5.0, "fta": 4.0, "ftm": 3.0, "tpa": 4.0, "tpm": 1.5}
        rows.append(row)
    return pd.DataFrame(rows)[PROJECTION_COLUMNS]


def league_of(teams: dict[str, list[tuple[str, str]]], me: str = "A") -> League:
    rows = [{"team": t, "player_id": pid, "name": pid, "yahoo_positions": "PG", "slot": slot}
            for t, players in teams.items() for pid, slot in players]
    return League(me, pd.DataFrame(rows))


def test_build_state_weekly_amounts_free_agents_and_missing():
    league = league_of({"A": [("a1", "PG"), ("a2", "IL"), ("ghost", "BN")], "B": [("b1", "PG")]})
    proj = proj_rows(["a1", "a2", "b1", "f1", "f2"])
    dollars = pd.Series({"a1": 30.0, "b1": 10.0, "f1": 2.0})
    state = moves.build_state(proj, dollars, 41, league, {"a1", "b1", "f1"}, TAU2, "src")
    assert list(state.x.columns) == list(CATEGORIES)
    assert state.x.loc["a1", "pts"] == pytest.approx(10.0 * 82 / 41)
    assert state.x.loc["b1", "tov"] == pytest.approx(-1.0 * 82 / 41)
    assert state.teams == {"A": ["a1", "ghost"], "B": ["b1"]}
    assert state.free_agents == ["f1"]
    assert state.missing == ["ghost"]
    assert state.dollars["f2"] == 0.0 and state.dollars["a1"] == 30.0
    assert state.tau2.tolist() == [1.0] * len(CATEGORIES) and state.me == "A" and state.source == "src"


def test_rostered_player_without_projection_is_zero_and_listed():
    league = league_of({"A": [("a1", "PG"), ("ghost", "BN")], "B": [("b1", "PG")]})
    state = moves.build_state(proj_rows(["a1", "b1"]), pd.Series(dtype=float), 41, league, set(), TAU2, "src")
    assert state.missing == ["ghost"]
    assert "ghost" not in state.x.index


def _snapshot(conn, as_of, pts):
    proj = proj_rows(["a1"], pts=pts).assign(games_played=0)[INSEASON_COLUMNS]
    values = pd.DataFrame([{c: 1.0 for c in VALUE_COLUMNS} | {"player_id": "a1", "rank": 1, "method": "g"}])
    write_snapshot(conn, 2027, as_of, proj, values, "h")


def test_latest_snapshot_is_used(conn):
    truncate_projection(conn)
    assert read_latest_snapshot(conn, 2027)[0] is None
    _snapshot(conn, date(2026, 11, 1), 10.0)
    _snapshot(conn, date(2026, 11, 3), 20.0)
    as_of, proj, values = read_latest_snapshot(conn, 2027)
    assert as_of == date(2026, 11, 3)
    assert proj["pts"].tolist() == [20.0] and list(proj.columns) == INSEASON_COLUMNS
    assert values["player_id"].tolist() == ["a1"]


def _load_env(monkeypatch, weeks_left):
    players = pd.DataFrame({"player_id": ["a1", "b1"], "display_name": ["a1", "b1"], "current_team_id": "1",
                            "position": "G", "on_current_roster": True})
    weeks = pd.DataFrame({"season": [2027] * 4, "week_num": [1, 2, 3, 4],
                          "start_date": [date(2026, 10, 19 + 7 * i) for i in range(4)],
                          "end_date": [date(2026, 10, 25 + 7 * i) for i in range(4)]})
    monkeypatch.setattr(moves.wh, "load_players", lambda c: players)
    monkeypatch.setattr(moves.wh, "load_fantasy_weeks", lambda c: weeks.tail(weeks_left))
    monkeypatch.setattr(moves.wh, "load_week_counts", lambda c: {2027: 20})
    monkeypatch.setattr(moves.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": []}))
    monkeypatch.setattr(moves, "weekly_variance", lambda window: TAU2)


def test_load_state_prefers_snapshot_else_preseason(conn, monkeypatch):
    truncate_projection(conn)
    _load_env(monkeypatch, 4)
    league = league_of({"A": [("a1", "PG")], "B": [("b1", "PG")]})
    proj = proj_rows(["a1", "b1"])
    write_projection(conn, 2027, proj, "h")
    write_values(conn, 2027, pd.DataFrame([{c: 1.0 for c in VALUE_COLUMNS} | {"player_id": p, "rank": i + 1, "method": "g"}
                                           for i, p in enumerate(["a1", "b1"])]), "h")
    pre = moves.load_state(conn, 2027, league, "g")
    assert pre.source == "A 季前預測（2027 季）"
    assert pre.x.loc["a1", "pts"] == pytest.approx(10.0 * 82 / 20)
    _snapshot(conn, date(2026, 11, 3), 10.0)
    mid = moves.load_state(conn, 2027, league, "g")
    assert mid.source == "B 季中快照 2026-11-03"
    assert mid.x.loc["a1", "pts"] == pytest.approx(10.0 * 82 / 2)  # end_date >= 11-03：11-08、11-15 兩週


def test_load_state_without_any_projection_fails(conn, monkeypatch):
    truncate_projection(conn)
    _load_env(monkeypatch, 4)
    with pytest.raises(ValueError, match="nba-analysis project --season 2027"):
        moves.load_state(conn, 2027, league_of({"A": [("a1", "PG")]}), "g")
```


- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_state.py -v`
Expected: FAIL（`ImportError: cannot import name 'moves'`）

- [ ] **Step 3: store 讀取函式**

`analysis/store.py` 末尾加：

```python
def read_values(conn, season: int, method: str) -> pd.DataFrame:
    """A 的季前估值（player_value）。"""
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(VALUE_FIELDS)} FROM projection.player_value WHERE season = %s AND method = %s ORDER BY rank",
                    (season, method))
        return pd.DataFrame(cur.fetchall(), columns=VALUE_FIELDS)


def read_latest_snapshot(conn, season: int) -> tuple[date | None, pd.DataFrame, pd.DataFrame]:
    """該季最新一天的季中快照；沒有快照時回傳 (None, 空表, 空表)。"""
    as_of = conn.execute("SELECT max(as_of) FROM projection.inseason_projection WHERE season = %s", (season,)).fetchone()[0]
    if as_of is None:
        return None, pd.DataFrame(columns=INSEASON_COLUMNS), pd.DataFrame(columns=VALUE_FIELDS)
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(INSEASON_COLUMNS)} FROM projection.inseason_projection "
                    "WHERE season = %s AND as_of = %s ORDER BY player_id", (season, as_of))
        proj = pd.DataFrame(cur.fetchall(), columns=INSEASON_COLUMNS)
        cur.execute(f"SELECT {', '.join(VALUE_FIELDS)} FROM projection.inseason_value "
                    "WHERE season = %s AND as_of = %s ORDER BY rank", (season, as_of))
        values = pd.DataFrame(cur.fetchall(), columns=VALUE_FIELDS)
    return as_of, proj, values
```

- [ ] **Step 4: `analysis/moves.py`（狀態部分）**

```python
"""Waiver 與交易建議（C spec §3–§5）：以我隊每週對 11 隊的預期勝類數評估。"""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.categories import CATEGORIES
from analysis.inseason import remaining_weeks
from analysis.league import League
from analysis.projection import TRAIN_SEASONS
from analysis.store import read_latest_snapshot, read_projection, read_values
from analysis.valuation import contributions, weekly_expectation, weekly_variance


@dataclass(frozen=True)
class LeagueState:
    x: pd.DataFrame
    dollars: pd.Series
    teams: dict[str, list[str]]
    me: str
    free_agents: list[str]
    tau2: np.ndarray
    source: str
    missing: list[str]


def build_state(proj: pd.DataFrame, dollars: pd.Series, weeks: int, league: League, on_roster: set[str],
                tau2: dict[str, float], source: str) -> LeagueState:
    """每類週量 x 以聯盟所有非 IL 球員為命中率基準（spec §4）；自由球員見 spec §3.2。"""
    weekly = weekly_expectation(proj, weeks)
    teams = league.active()
    pool = [p for ids in teams.values() for p in ids if p in weekly.index]
    x = contributions(weekly, pool)[list(CATEGORIES)]
    rostered = set(league.rosters["player_id"])
    return LeagueState(
        x=x,
        dollars=dollars.reindex(x.index).fillna(0.0),
        teams=teams,
        me=league.my_team,
        free_agents=sorted((set(proj["player_id"]) & on_roster) - rostered),
        tau2=np.array([tau2[c] for c in CATEGORIES], dtype=float),
        source=source,
        missing=sorted(rostered - set(weekly.index)),
    )


def load_state(conn, season: int, league: League, method: str) -> LeagueState:
    """預測來源：最新的 B 快照；沒有快照時用 A 季前預測（spec §3.2）。"""
    as_of, proj, values = read_latest_snapshot(conn, season)
    if as_of is not None:
        weeks = remaining_weeks(wh.load_fantasy_weeks(conn), season, as_of)
        source = f"B 季中快照 {as_of}"
    else:
        proj, values = read_projection(conn, season), read_values(conn, season, method)
        if proj.empty:
            raise ValueError(f"season {season} 沒有預測，請先執行 nba-analysis project --season {season}")
        weeks = wh.load_week_counts(conn)[season]
        source = f"A 季前預測（{season} 季）"
    players = wh.load_players(conn)
    on_roster = set(players.loc[players["on_current_roster"].astype(bool), "player_id"])
    player_weeks = wh.load_player_weeks(conn)
    window = player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)]
    return build_state(proj, values.set_index("player_id")["dollars"].astype(float), weeks, league, on_roster,
                       weekly_variance(window), source)
```

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_state.py tests/test_analysis_store.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add analysis/store.py analysis/moves.py tests/test_analysis_moves_state.py
git commit -m "feat: build league state from latest projections and rosters"
```

---

### Task 4: 目前戰力與 waiver 搜尋

**Files:**
- Modify: `analysis/moves.py`
- Test: `tests/test_analysis_moves_search.py`

**Interfaces:**
- Consumes: Task 2 `win_probs`、`expected_wins`、`team_amounts`；Task 3 `LeagueState`
- Produces:
  - `current(state) -> tuple[float, pd.Series]`：我隊目前每週預期勝類數 E 與各類（對 11 隊平均）勝率
  - `waiver(state, top: int = 20) -> pd.DataFrame`，欄位 `add, drop, delta, gain_cat, loss_cat`，依 `delta` 由大到小，只含 `delta > 0`

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_moves_search.py`：

```python
import numpy as np
import pandas as pd
import pytest

from analysis import moves
from analysis.categories import CATEGORIES

C = len(CATEGORIES)


def state(x_rows: dict[str, list[float]], teams: dict[str, list[str]], free_agents: list[str],
          dollars: dict[str, float] | None = None) -> moves.LeagueState:
    x = pd.DataFrame.from_dict(x_rows, orient="index", columns=list(CATEGORIES))
    return moves.LeagueState(x=x, dollars=pd.Series(dollars or {}, dtype=float).reindex(x.index).fillna(0.0),
                             teams=teams, me="A", free_agents=free_agents, tau2=np.ones(C), source="t", missing=[])


def flat(v: float) -> list[float]:
    return [v] * C


def test_current_equal_teams_is_half_of_categories():
    s = state({"a": flat(1), "b": flat(1)}, {"A": ["a"], "B": ["b"]}, [])
    e, cats = moves.current(s)
    assert e == pytest.approx(C / 2)
    assert list(cats.index) == list(CATEGORIES) and np.allclose(cats, 0.5)


def test_better_free_agent_ranks_first_and_drops_weakest():
    s = state({"a1": flat(5), "a2": flat(0), "b1": flat(3), "b2": flat(3), "f_good": flat(4), "f_bad": flat(-1)},
              {"A": ["a1", "a2"], "B": ["b1", "b2"]}, ["f_good", "f_bad"])
    out = moves.waiver(s)
    assert list(out.columns) == ["add", "drop", "delta", "gain_cat", "loss_cat"]
    assert out.iloc[0]["add"] == "f_good" and out.iloc[0]["drop"] == "a2"
    assert "f_bad" not in set(out["add"])
    assert (out["delta"] > 0).all()


def test_il_player_never_dropped():
    s = state({"a1": flat(5), "a2": flat(0), "b1": flat(3), "f": flat(4)}, {"A": ["a1", "a2"], "B": ["b1"]}, ["f"])
    out = moves.waiver(s)
    assert set(out["drop"]) <= {"a1", "a2"}


def test_no_free_agents():
    s = state({"a1": flat(1), "b1": flat(1)}, {"A": ["a1"], "B": ["b1"]}, [])
    assert moves.waiver(s).empty


def test_gain_and_loss_categories():
    add = flat(0)
    add[CATEGORIES.index("reb")] = 5.0
    add[CATEGORIES.index("ast")] = -6.0
    s = state({"a1": flat(0), "b1": flat(0), "f": add}, {"A": ["a1"], "B": ["b1"]}, ["f"])
    out = moves.waiver(s)
    assert out.empty  # reb 幾乎必勝、ast 幾乎必輸，淨變化 < 0 → 不列
    add[CATEGORIES.index("ast")] = -1.0
    s2 = state({"a1": flat(0), "b1": flat(0), "f": add}, {"A": ["a1"], "B": ["b1"]}, ["f"])
    row = moves.waiver(s2).iloc[0]
    assert (row["gain_cat"], row["loss_cat"]) == ("reb", "ast")
```

（`test_il_player_never_dropped`：`teams` 只含非 IL 球員——IL 球員由 Task 1 的 `League.active()` 排除，本測試確認 waiver 只會丟 `teams[me]` 裡的人。）

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_search.py -v`
Expected: FAIL（`AttributeError: module 'analysis.moves' has no attribute 'current'`）

- [ ] **Step 3: 實作**

`analysis/moves.py` import 區加 `from analysis.matchup import expected_wins, team_amounts, win_probs`，檔尾加：

```python
WAIVER_TOP = 20


def _opponents(state: LeagueState) -> tuple[list[str], np.ndarray, np.ndarray]:
    names = [t for t in state.teams if t != state.me]
    mu = np.array([team_amounts(state.x, state.teams[t]) for t in names])
    n = np.array([len(state.teams[t]) for t in names], dtype=float)
    return names, mu, n


def _evaluate(state: LeagueState, mu_me: np.ndarray, n_me: np.ndarray, opp_mu: np.ndarray, opp_n: np.ndarray,
              team_idx: int | None = None, team_mu: np.ndarray | None = None,
              team_n: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """k 個候選陣容 → (每週預期勝類數 (k,), 各類對 11 隊平均勝率 (k, C))。team_idx 的對手陣容可逐候選替換。"""
    probs = win_probs(mu_me[:, None, :], n_me[:, None], opp_mu[None, :, :], opp_n[None, :], state.tau2)
    if team_idx is not None:
        probs[:, team_idx, :] = win_probs(mu_me, n_me, team_mu, team_n, state.tau2)
    return expected_wins(probs), probs.mean(axis=1)


def current(state: LeagueState) -> tuple[float, pd.Series]:
    _, opp_mu, opp_n = _opponents(state)
    mine = state.teams[state.me]
    e, cats = _evaluate(state, team_amounts(state.x, mine)[None, :], np.array([len(mine)], dtype=float), opp_mu, opp_n)
    return float(e[0]), pd.Series(cats[0], index=list(CATEGORIES))


def _labels(cats: np.ndarray, base: pd.Series) -> tuple[list[str], list[str]]:
    change = cats - base.to_numpy()
    return [CATEGORIES[i] for i in change.argmax(axis=1)], [CATEGORIES[i] for i in change.argmin(axis=1)]


def waiver(state: LeagueState, top: int = WAIVER_TOP) -> pd.DataFrame:
    """每位自由球員 × 我隊每位非 IL 球員：加入並丟掉後的 ΔE；每位自由球員只留最佳丟人選擇（spec §5.1）。"""
    columns = ["add", "drop", "delta", "gain_cat", "loss_cat"]
    fa = [f for f in state.free_agents if f in state.x.index]
    mine = state.teams[state.me]
    if not fa or not mine:
        return pd.DataFrame(columns=columns)
    base_e, base_cats = current(state)
    _, opp_mu, opp_n = _opponents(state)
    x = state.x.reindex(fa + mine).fillna(0.0).to_numpy(dtype=float)
    add, drop = x[: len(fa)], x[len(fa):]
    mu = (team_amounts(state.x, mine) + add[:, None, :] - drop[None, :, :]).reshape(-1, len(CATEGORIES))
    e, cats = _evaluate(state, mu, np.full(len(mu), float(len(mine))), opp_mu, opp_n)
    e = e.reshape(len(fa), len(mine))
    best = e.argmax(axis=1)
    rows = np.arange(len(fa)) * len(mine) + best
    gain, loss = _labels(cats[rows], base_cats)
    out = pd.DataFrame({"add": fa, "drop": [mine[j] for j in best], "delta": e.max(axis=1) - base_e,
                        "gain_cat": gain, "loss_cat": loss})
    return out[out["delta"] > 0].sort_values("delta", ascending=False, kind="mergesort").head(top).reset_index(drop=True)
```


- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_search.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/moves.py tests/test_analysis_moves_search.py
git commit -m "feat: compute current category outlook and waiver suggestions"
```

---

### Task 5: 交易搜尋（1換1、2換1、1換2）

**Files:**
- Modify: `analysis/moves.py`
- Test: `tests/test_analysis_moves_search.py`

**Interfaces:**
- Consumes: Task 4 `_opponents`、`_evaluate`、`_labels`、`current`
- Produces: `trades(state, top: int = 30) -> pd.DataFrame`，欄位 `team, give, get, fill, drop, delta, gain_cat, loss_cat, dollar_diff`
  - `give`、`get`：player_id 的 tuple；`fill`：2 換 1 補入的自由球員（無則 `None`）；`drop`：1 換 2 丟掉的我隊球員（無則 `None`）
  - `dollar_diff` ＝ Σ dollars[get] − Σ dollars[give]
  - 依 `delta` 由大到小，只含 `delta > 0`

- [ ] **Step 1: 寫失敗的測試**（加到 `tests/test_analysis_moves_search.py` 末尾）

```python
def test_one_for_one_hand_delta_and_opponent_updated():
    s = state({"a1": flat(1), "a2": flat(1), "b1": flat(2), "b2": flat(0)},
              {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [], {"a1": 5.0, "b1": 20.0})
    out = moves.trades(s)
    row = out[(out["give"] == ("a1",)) & (out["get"] == ("b1",))].iloc[0]
    base, _ = moves.current(s)
    after = state({"a2": flat(1), "b1": flat(2), "a1": flat(1), "b2": flat(0)},
                  {"A": ["b1", "a2"], "B": ["a1", "b2"]}, [])
    assert row["delta"] == pytest.approx(moves.current(after)[0] - base)
    assert row["dollar_diff"] == pytest.approx(15.0)
    assert row["fill"] is None and row["drop"] is None and row["team"] == "B"


def test_two_for_one_fills_with_best_free_agent():
    s = state({"a1": flat(1), "a2": flat(1), "b1": flat(3), "b2": flat(0), "f_best": flat(2), "f_ok": flat(1)},
              {"A": ["a1", "a2"], "B": ["b1", "b2"]}, ["f_best", "f_ok"])
    out = moves.trades(s)
    two = out[out["give"].map(len) == 2]
    assert not two.empty and set(two["fill"]) == {"f_best"}


def test_two_for_one_without_free_agents():
    s = state({"a1": flat(0), "a2": flat(0), "b1": flat(5), "b2": flat(0)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [])
    two = moves.trades(s)
    two = two[two["give"].map(len) == 2]
    assert not two.empty and two["fill"].isna().all()


def test_one_for_two_drops_least_costly_player():
    s = state({"a1": flat(1), "a2": flat(3), "a3": flat(-2), "b1": flat(2), "b2": flat(2), "b3": flat(0)},
              {"A": ["a1", "a2", "a3"], "B": ["b1", "b2", "b3"]}, [])
    out = moves.trades(s)
    row = out[(out["give"] == ("a1",)) & (out["get"] == ("b1", "b2"))].iloc[0]
    assert row["drop"] == "a3"


def test_il_players_are_not_traded():
    s = state({"a1": flat(0), "b1": flat(5), "b_il": flat(9)}, {"A": ["a1"], "B": ["b1"]}, [])
    out = moves.trades(s)
    assert all("b_il" not in g for g in out["get"])


def test_only_positive_deltas_sorted():
    s = state({"a1": flat(5), "b1": flat(0)}, {"A": ["a1"], "B": ["b1"]}, [])
    assert moves.trades(s).empty
    s2 = state({"a1": flat(0), "a2": flat(1), "b1": flat(4), "b2": flat(2)}, {"A": ["a1", "a2"], "B": ["b1", "b2"]}, [])
    out = moves.trades(s2)
    assert (out["delta"] > 0).all() and out["delta"].is_monotonic_decreasing
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_search.py -v`
Expected: FAIL（`AttributeError: module 'analysis.moves' has no attribute 'trades'`）

- [ ] **Step 3: 實作**

`analysis/moves.py` import 區加 `from itertools import combinations, product`，檔尾加：

```python
TRADE_TOP = 30
TRADE_COLUMNS = ["team", "give", "get", "fill", "drop", "delta", "gain_cat", "loss_cat", "dollar_diff"]


def _best_free_agent(state: LeagueState, opp_mu: np.ndarray, opp_n: np.ndarray) -> str | None:
    """單獨加入我隊（不丟人）時 ΔE 最大的自由球員（spec §5.2 的 2 換 1 補人）。"""
    fa = [f for f in state.free_agents if f in state.x.index]
    if not fa:
        return None
    mine = state.teams[state.me]
    mu = team_amounts(state.x, mine) + state.x.loc[fa].to_numpy(dtype=float)
    e, _ = _evaluate(state, mu, np.full(len(fa), len(mine) + 1.0), opp_mu, opp_n)
    return fa[int(e.argmax())]


def _candidates(mine: list[str], theirs: list[str], fill: str | None) -> list[dict]:
    """列舉一個對手的所有交易；1 換 2 展開成每個可丟的我隊球員各一筆（之後每筆交易只留最佳丟人）。"""
    out = []
    for g, r in product(mine, theirs):
        out.append({"give": (g,), "get": (r,), "fill": None, "drop": None})
    for gs, r in product(combinations(mine, 2), theirs):
        out.append({"give": gs, "get": (r,), "fill": fill, "drop": None})
    for g, rs in product(mine, combinations(theirs, 2)):
        for d in mine:
            if d != g:
                out.append({"give": (g,), "get": rs, "fill": None, "drop": d})
    return out


def trades(state: LeagueState, top: int = TRADE_TOP) -> pd.DataFrame:
    """對每個對手列舉 1 換 1、2 換 1、1 換 2，依我隊 ΔE 排序（spec §5.2）。對手陣容同步更新、不補不丟。"""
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
    out["dollar_diff"] = [state.dollars.reindex(list(g)).fillna(0.0).sum() - state.dollars.reindex(list(v)).fillna(0.0).sum()
                          for g, v in zip(out["get"], out["give"])]
    out = out[out["delta"] > 0].sort_values("delta", ascending=False, kind="mergesort").head(top)
    return out[TRADE_COLUMNS].reset_index(drop=True)
```

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_search.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/moves.py tests/test_analysis_moves_search.py
git commit -m "feat: search 1-for-1, 2-for-1 and 1-for-2 trades by expected category wins"
```

---

### Task 6: 報告與 `nba-analysis moves`

**Files:**
- Modify: `analysis/moves.py`（`render_report`）
- Modify: `analysis/cli.py`（`moves` 指令、`ROSTERS_PATH`、`LEAGUE_PATH`）
- Modify: `README.md`
- Test: `tests/test_analysis_moves_report.py`

**Interfaces:**
- Consumes: Task 1 `load_league`、`LeagueError`；Task 3 `load_state`；Task 4 `current`、`waiver`；Task 5 `trades`
- Produces: `render_report(state, base_e, base_cats, waiver_df, trades_df, names: pd.Series, run_date: date, rosters_dirty: bool) -> str`
- Produces: `analysis.cli.ROSTERS_PATH = ROOT / "league" / "rosters.csv"`、`analysis.cli.LEAGUE_PATH = ROOT / "league" / "league.json"`

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_moves_report.py`：

```python
from contextlib import nullcontext
from datetime import date

import numpy as np
import pandas as pd
from typer.testing import CliRunner

import analysis.cli as cli
from analysis import moves
from analysis.categories import CATEGORIES

C = len(CATEGORIES)
runner = CliRunner()


def small_state():
    x = pd.DataFrame({"a1": [0.0] * C, "b1": [3.0] * C, "f": [2.0] * C}).T
    x.columns = list(CATEGORIES)
    return moves.LeagueState(x=x, dollars=pd.Series({"a1": 1.0, "b1": 9.0, "f": 0.0}), teams={"A": ["a1"], "B": ["b1"]},
                             me="A", free_agents=["f"], tau2=np.ones(C), source="B 季中快照 2026-11-03", missing=["ghost"])


def test_render_report_sections():
    s = small_state()
    e, cats = moves.current(s)
    names = pd.Series({"a1": "Alpha", "b1": "Bravo", "f": "Foxtrot", "ghost": "Ghost"})
    text = moves.render_report(s, e, cats, moves.waiver(s), moves.trades(s), names, date(2026, 11, 4), True)
    for expected in ("# 2026-11-04 Waiver 與交易建議", "B 季中快照 2026-11-03", "league/rosters.csv 有未 commit 的修改",
                     "## 我隊目前戰力", "## Waiver 建議", "Foxtrot", "## 交易建議", "Bravo", "## 名單上找不到預測的球員", "Ghost"):
        assert expected in text


def test_moves_command_writes_report(monkeypatch, tmp_path):
    s = small_state()
    monkeypatch.setattr(cli, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(cli, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    (tmp_path / "params.json").write_text('{"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season", '
                                          '"age_adjust": false}, "valuation": {"method": "g"}}')
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": ["a1", "b1", "f"],
                                                                         "display_name": ["Alpha", "Bravo", "Foxtrot"]}))
    monkeypatch.setattr(cli, "load_league", lambda r, l, known: object())
    monkeypatch.setattr(cli.moves, "load_state", lambda conn, season, league, method: s)
    monkeypatch.setattr(cli, "today_et", lambda: date(2026, 11, 4))
    monkeypatch.setattr(cli, "_rosters_dirty", lambda: False)
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "moves_2026-11-04.md").exists()
    assert "每週預期勝類數" in result.output


def test_moves_command_reports_league_errors(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "connect", lambda: nullcontext(object()))
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    (tmp_path / "params.json").write_text('{"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season", '
                                          '"age_adjust": false}, "valuation": {"method": "g"}}')
    monkeypatch.setattr(cli.wh, "load_players", lambda c: pd.DataFrame({"player_id": [], "display_name": []}))
    monkeypatch.setattr(cli, "ROSTERS_PATH", tmp_path / "none.csv")
    result = runner.invoke(cli.app, ["moves", "--season", "2027"])
    assert result.exit_code == 1 and "不存在" in result.output and "Traceback" not in result.output
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_moves_report.py -v`
Expected: FAIL（`AttributeError: module 'analysis.moves' has no attribute 'render_report'`）

- [ ] **Step 3: `render_report`**

`analysis/moves.py` import 區加 `from datetime import date`，檔尾加：

```python
def _names(ids, names: pd.Series) -> str:
    return "、".join(str(names.get(i, i)) for i in ids if i is not None)


def render_report(state: LeagueState, base_e: float, base_cats: pd.Series, waiver_df: pd.DataFrame,
                  trades_df: pd.DataFrame, names: pd.Series, run_date: date, rosters_dirty: bool) -> str:
    """報告（spec §5.3）。"""
    lines = [f"# {run_date} Waiver 與交易建議", "", f"- 資料來源：{state.source}", f"- 我隊：{state.me}"]
    if rosters_dirty:
        lines.append("- ⚠️ league/rosters.csv 有未 commit 的修改")
    lines += ["", "## 我隊目前戰力", "", f"每週預期勝類數：{base_e:.2f} / {len(CATEGORIES)}", "",
              "| 類別 | 對 11 隊平均勝率 |", "|---|---|"]
    lines += [f"| {c} | {base_cats[c]:.2f} |" for c in CATEGORIES]
    lines += ["", "## Waiver 建議", "", "| 撿 | 丟 | ΔE | 改善最多 | 變差最多 |", "|---|---|---|---|---|"]
    lines += [f"| {_names([r.add], names)} | {_names([r.drop], names)} | {r.delta:+.3f} | {r.gain_cat} | {r.loss_cat} |"
              for r in waiver_df.itertuples(index=False)] or ["| （沒有能提升的 waiver） | | | | |"]
    lines += ["", "## 交易建議", "", "| 對象 | 給出 | 收到 | 補入 | 丟掉 | ΔE | 改善最多 | 變差最多 | 金額差 |",
              "|---|---|---|---|---|---|---|---|---|"]
    lines += [f"| {r.team} | {_names(r.give, names)} | {_names(r.get, names)} | {_names([r.fill], names) or '—'} | "
              f"{_names([r.drop], names) or '—'} | {r.delta:+.3f} | {r.gain_cat} | {r.loss_cat} | {r.dollar_diff:+.1f} |"
              for r in trades_df.itertuples(index=False)] or ["| （沒有能提升的交易） | | | | | | | | |"]
    lines += ["", "## 名單上找不到預測的球員", ""]
    lines += [f"- {_names([p], names)}（{p}）" for p in state.missing] or ["- （無）"]
    return "\n".join(lines) + "\n"
```

- [ ] **Step 4: CLI 指令**

`analysis/cli.py`：

- import 區加 `import subprocess`、`from analysis import moves`、`from analysis.league import LeagueError, load_league`。
- 路徑常數區加：

```python
ROSTERS_PATH = ROOT / "league" / "rosters.csv"
LEAGUE_PATH = ROOT / "league" / "league.json"
```

- 在 `inseason_cmd` 之後新增：

```python
def _rosters_dirty() -> bool:
    out = subprocess.run(["git", "status", "--porcelain", "--", str(ROSTERS_PATH), str(LEAGUE_PATH)],
                         cwd=ROOT, capture_output=True, text=True)
    return bool(out.stdout.strip())


@app.command("moves")
def moves_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """依聯盟名單產出 waiver 與交易建議，寫到 reports/moves_YYYY-MM-DD.md。"""
    try:
        _, method = load_params(PARAMS_PATH)
    except (FileNotFoundError, ValueError) as exc:
        _fail(str(exc))
    with connect() as conn:
        players = wh.load_players(conn)
        try:
            league = load_league(ROSTERS_PATH, LEAGUE_PATH, set(players["player_id"]))
            state = moves.load_state(conn, season, league, method)
        except (LeagueError, ValueError) as exc:
            _fail(str(exc))
    base_e, base_cats = moves.current(state)
    names = players.set_index("player_id")["display_name"]
    run_date = today_et()
    text = moves.render_report(state, base_e, base_cats, moves.waiver(state), moves.trades(state), names, run_date, _rosters_dirty())
    REPORTS_DIR.mkdir(exist_ok=True)
    out = REPORTS_DIR / f"moves_{run_date}.md"
    out.write_text(text)
    typer.echo(f"每週預期勝類數 {base_e:.2f}（{state.source}）→ {out}")
```


- [ ] **Step 5: README**

README「分析引擎」指令表加：

```
| `venv/bin/nba-analysis moves --season 2027` | 依 `league/rosters.csv` 產出 waiver 與交易建議，寫到 `reports/moves_YYYY-MM-DD.md` |
```

並在指令表後加一段：

```
聯盟名單寫在 `league/rosters.csv`（`team`、`player_id`、`name`、`yahoo_positions`、`slot`），我隊隊名寫在 `league/league.json`。名單有異動時直接修改並 commit；`slot` 為 `IL` 的球員不計入戰力。評估標準是我隊每週對 11 隊的預期勝類數（設計：`docs/superpowers/specs/2026-10-03-waiver-trade-design.md`）。
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_moves_report.py tests/test_analysis_cli.py -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add analysis/moves.py analysis/cli.py README.md tests/test_analysis_moves_report.py
git commit -m "feat: add moves report and nba-analysis moves command"
```

---

### Task 7: 勝率校準驗證

**Files:**
- Create: `analysis/backtest_moves.py`
- Modify: `analysis/cli.py`（`backtest-moves` 指令）
- Modify: `README.md`
- Test: `tests/test_analysis_backtest_moves.py`

**Interfaces:**
- Consumes: Task 2 `win_probs`；`analysis.projection.project`、`ProjectionParams`、`TRAIN_SEASONS`；`analysis.valuation.value_players`、`weekly_expectation`、`contributions`、`weekly_variance`；`analysis.backtest.BACKTEST_TARGETS`、`_table`
- Produces:
  - `outcomes(a: np.ndarray, b: np.ndarray) -> np.ndarray`：週總量 `(..., S)`（`STAT_COLUMNS` 順序）→ A 在各類的實際結果 `(..., C)`（勝 1、負 0、平 0.5）
  - `simulate_league(weekly, tau2, ranked, season_weeks, rng) -> tuple[np.ndarray, np.ndarray]`：一個隨機聯盟的（預測勝率, 實際結果），一維、等長
  - `calibration(pred, actual) -> tuple[pd.DataFrame, float, float, bool]`：（10 分位表, Brier, 基準 Brier, 是否通過）
  - `run_backtest_moves(conn, report_dir, params_path, run_date, targets=BACKTEST_TARGETS, leagues=LEAGUES) -> tuple[dict, bool, Path]`

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_backtest_moves.py`：

```python
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from analysis import backtest_moves as bm
from analysis.categories import CATEGORIES, STAT_COLUMNS

S = len(STAT_COLUMNS)


def totals(**kw) -> np.ndarray:
    v = np.zeros(S)
    for k, val in kw.items():
        v[STAT_COLUMNS.index(k)] = val
    return v


def test_outcomes_pct_turnovers_and_ties():
    a = totals(fgm=5, fga=10, tov=2, pts=30)
    b = totals(fgm=6, fga=10, tov=3, pts=30)
    out = dict(zip(CATEGORIES, bm.outcomes(a, b)))
    assert out["fg_pct"] == 0.0 and out["tov"] == 1.0 and out["pts"] == 0.5
    assert out["ft_pct"] == 0.5  # 雙方都沒出手


def test_calibration_perfect_and_flagged():
    rng = np.random.default_rng(0)
    pred = rng.uniform(0, 1, 20000)
    actual = (rng.uniform(0, 1, 20000) < pred).astype(float)
    table, brier, base, passed = bm.calibration(pred, actual)
    assert len(table) == 10 and brier < base and passed
    _, _, _, bad = bm.calibration(rng.uniform(0.8, 1.0, 20000), (rng.uniform(0, 1, 20000) < 0.5).astype(float))
    assert not bad


def _weekly_and_weeks(n_players=40, weeks=3):
    ids = [f"p{i}" for i in range(n_players)]
    weekly = pd.DataFrame({c: np.linspace(1, 3, n_players) for c in
                           ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd_rate")},
                          index=pd.Index(ids, name="player_id"))
    weekly["fga"] *= 2
    weekly["fta"] *= 2
    weekly["tpa"] *= 3
    rows = []
    for w in range(1, weeks + 1):
        for i, pid in enumerate(ids):
            rows.append({"season": 2026, "week_num": w, "player_id": pid, "games_played": 3,
                         **{c: float(i % 7 + w) for c in STAT_COLUMNS}})
    return weekly, pd.DataFrame(rows)


def test_simulate_league_shapes(monkeypatch):
    monkeypatch.setattr(bm, "TEAMS", 4)
    monkeypatch.setattr(bm, "ROSTER_SIZE", 5)
    weekly, weeks = _weekly_and_weeks()
    pred, actual = bm.simulate_league(weekly, dict.fromkeys(CATEGORIES, 1.0), list(weekly.index), weeks,
                                      np.random.default_rng(1))
    pairs = 4 * 3 // 2
    assert pred.shape == actual.shape == (3 * pairs * len(CATEGORIES),)
    assert ((pred >= 0) & (pred <= 1)).all() and set(np.unique(actual)) <= {0.0, 0.5, 1.0}


def test_run_backtest_moves_writes_report(monkeypatch, tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                 "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"}}))
    weekly, weeks = _weekly_and_weeks(200, 3)
    proj = weekly.reset_index().assign(games=20.0, minutes=30.0, position="G", adjusted=False)
    monkeypatch.setattr(bm, "LEAGUES", 2)
    for name in ("load_games", "load_bios"):
        monkeypatch.setattr(bm.wh, name, lambda c: pd.DataFrame())
    monkeypatch.setattr(bm.wh, "load_openers", lambda c: {2026: date(2025, 10, 21)})
    monkeypatch.setattr(bm.wh, "load_week_counts", lambda c: {2026: 20})
    monkeypatch.setattr(bm.wh, "load_player_weeks", lambda c: weeks)
    monkeypatch.setattr(bm, "project", lambda *a, **k: proj)
    monkeypatch.setattr(bm, "weekly_variance", lambda window: dict.fromkeys(CATEGORIES, 1.0))
    summary, passed, report = bm.run_backtest_moves(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4), (2026,))
    assert report.exists() and "Brier" in report.read_text()
    assert set(summary) >= {"brier", "baseline", "passed"} and summary["passed"] is passed
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_backtest_moves.py -v`
Expected: FAIL（`ImportError: cannot import name 'backtest_moves'`）

- [ ] **Step 3: 實作**

`analysis/backtest_moves.py`：

```python
"""勝率校準驗證（C spec §6）：隨機組聯盟，以歷史逐週資料比對預測勝率與實際勝負。"""
import json
from datetime import date
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.backtest import BACKTEST_TARGETS, _table
from analysis.categories import CATEGORIES, NEGATIVE, PCT, STAT_COLUMNS
from analysis.matchup import win_probs
from analysis.projection import TRAIN_SEASONS, ProjectionParams, project
from analysis.valuation import contributions, value_players, weekly_expectation, weekly_variance

LEAGUES = 50
POOL_TOP = 200
TEAMS = 12
ROSTER_SIZE = 13
SEED = 0
BINS = 10
MIN_BIN = 500
MAX_GAP = 0.10
_IDX = {c: i for i, c in enumerate(STAT_COLUMNS)}


def outcomes(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """週總量 (..., S) → A 在各類的實際結果 (..., C)：勝 1、負 0、平 0.5；命中率以總投進 ÷ 總出手（無出手為 0）。"""
    out = []
    for cat in CATEGORIES:
        if cat in PCT:
            mk, att = PCT[cat]
            va = np.divide(a[..., _IDX[mk]], a[..., _IDX[att]], out=np.zeros(a.shape[:-1]), where=a[..., _IDX[att]] > 0)
            vb = np.divide(b[..., _IDX[mk]], b[..., _IDX[att]], out=np.zeros(b.shape[:-1]), where=b[..., _IDX[att]] > 0)
        else:
            va, vb = a[..., _IDX[cat]], b[..., _IDX[cat]]
        if cat in NEGATIVE:
            va, vb = vb, va
        out.append(np.where(va > vb, 1.0, np.where(va < vb, 0.0, 0.5)))
    return np.stack(out, axis=-1)


def simulate_league(weekly: pd.DataFrame, tau2: dict[str, float], ranked: list[str], season_weeks: pd.DataFrame,
                    rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    """一個隨機聯盟：TEAMS 隊 × ROSTER_SIZE 人，從 ranked 不重複抽。回傳（預測勝率, 實際結果），只計雙方當週都有出賽的週。"""
    picks = rng.choice(np.asarray(ranked), TEAMS * ROSTER_SIZE, replace=False)
    rosters = picks.reshape(TEAMS, ROSTER_SIZE)
    x = contributions(weekly, list(picks))[list(CATEGORIES)]
    mu = np.array([x.reindex(r).fillna(0.0).to_numpy(dtype=float).sum(axis=0) for r in rosters])
    team_of = {pid: t for t, r in enumerate(rosters) for pid in r}
    sw = season_weeks[season_weeks["player_id"].isin(team_of)]
    weeks = sorted(sw["week_num"].unique())
    totals = np.zeros((len(weeks), TEAMS, len(STAT_COLUMNS)))
    played = np.zeros((len(weeks), TEAMS), dtype=bool)
    w_index = {w: i for i, w in enumerate(weeks)}
    stats = sw[list(STAT_COLUMNS)].to_numpy(dtype=float)
    for (w, pid, gp), row in zip(sw[["week_num", "player_id", "games_played"]].itertuples(index=False), stats):
        totals[w_index[w], team_of[pid]] += row
        played[w_index[w], team_of[pid]] |= gp > 0
    tau = np.array([tau2[c] for c in CATEGORIES], dtype=float)
    pairs = np.array(list(combinations(range(TEAMS), 2)))
    pred = win_probs(mu[pairs[:, 0]], ROSTER_SIZE, mu[pairs[:, 1]], ROSTER_SIZE, tau)
    actual = outcomes(totals[:, pairs[:, 0]], totals[:, pairs[:, 1]])
    valid = played[:, pairs[:, 0]] & played[:, pairs[:, 1]]
    pred_all = np.broadcast_to(pred, actual.shape)
    return pred_all[valid].ravel(), actual[valid].ravel()


def calibration(pred: np.ndarray, actual: np.ndarray) -> tuple[pd.DataFrame, float, float, bool]:
    """10 分位校準表、Brier、一律 0.5 的基準 Brier、是否通過（spec §6 的明顯偏差判定）。"""
    pred, actual = np.asarray(pred, dtype=float), np.asarray(actual, dtype=float)
    bins = pd.qcut(pred, BINS, labels=False, duplicates="drop")
    table = pd.DataFrame({"bin": bins, "pred": pred, "actual": actual}).groupby("bin").agg(
        n=("pred", "size"), pred_mean=("pred", "mean"), actual_mean=("actual", "mean")).reset_index()
    table["gap"] = (table["pred_mean"] - table["actual_mean"]).abs()
    brier = float(np.mean((pred - actual) ** 2))
    base = float(np.mean((0.5 - actual) ** 2))
    flagged = ((table["n"] >= MIN_BIN) & (table["gap"] > MAX_GAP)).any()
    return table, brier, base, bool(brier < base and not flagged)


def run_backtest_moves(conn, report_dir: Path, params_path: Path, run_date: date, targets=BACKTEST_TARGETS,
                       leagues: int | None = None) -> tuple[dict, bool, Path]:
    leagues = LEAGUES if leagues is None else leagues
    raw = json.loads(params_path.read_text())
    params = ProjectionParams(**raw["projection"])
    games, bios, openers = wh.load_games(conn), wh.load_bios(conn), wh.load_openers(conn)
    week_counts, player_weeks = wh.load_week_counts(conn), wh.load_player_weeks(conn)
    preds, actuals, per_season = [], [], []
    for t in targets:
        proj = project(games, bios, openers[t], t, params)
        window = player_weeks[(player_weeks["season"] >= t - TRAIN_SEASONS) & (player_weeks["season"] < t)]
        tau2 = weekly_variance(window)
        ranked = value_players(proj, week_counts[t], "g", tau2)["player_id"].head(POOL_TOP).tolist()
        weekly = weekly_expectation(proj, week_counts[t])
        season_weeks = player_weeks[player_weeks["season"] == t]
        rng = np.random.default_rng(SEED + t)
        sp, sa = [], []
        for _ in range(leagues):
            p, a = simulate_league(weekly, tau2, ranked, season_weeks, rng)
            sp.append(p)
            sa.append(a)
        sp, sa = np.concatenate(sp), np.concatenate(sa)
        _, b, base, _ = calibration(sp, sa)
        per_season.append({"季": t, "樣本數": len(sp), "Brier": b, "基準 Brier": base})
        preds.append(sp)
        actuals.append(sa)
    table, brier, base, passed = calibration(np.concatenate(preds), np.concatenate(actuals))
    report_path = report_dir / f"{run_date.isoformat()}-moves-calibration.md"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n\n".join([
        "# 勝率校準報告",
        "依 spec `docs/superpowers/specs/2026-10-03-waiver-trade-design.md` §6 產生。",
        f"- 季別：{list(targets)}；每季 {leagues} 個隨機聯盟（{TEAMS} 隊 × {ROSTER_SIZE} 人，預測金額前 {POOL_TOP} 名）",
        "## Brier（越低越好；基準為一律預測 0.5）",
        _table(pd.DataFrame(per_season + [{"季": "全部", "樣本數": len(np.concatenate(preds)), "Brier": brier, "基準 Brier": base}])),
        "## 10 分位校準（預測平均 vs 實際勝率）",
        _table(table),
        f"## 判定：{'通過' if passed else '明顯偏差'}",
        f"任一分位（樣本 ≥ {MIN_BIN}）差距超過 {MAX_GAP}，或 Brier 不優於基準，即為明顯偏差。",
    ]) + "\n")
    return {"brier": brier, "baseline": base, "max_gap": float(table["gap"].max()), "passed": passed}, passed, report_path
```

注意：`run_backtest_moves` 讀取模組層級的 `LEAGUES`（`leagues=None` 時），測試以 `monkeypatch.setattr(bm, "LEAGUES", 2)` 縮小規模；`_table` 會把 `季` 欄的 `"全部"` 原樣輸出。

- [ ] **Step 4: CLI 與 README**

`analysis/cli.py` import 加 `from analysis.backtest_moves import run_backtest_moves`，在 `backtest-inseason` 之後新增：

```python
@app.command("backtest-moves")
def backtest_moves_cmd() -> None:
    """勝率模型校準：隨機聯盟 × 歷史逐週資料，報告寫到 docs/backtests/。"""
    if not PARAMS_PATH.exists():
        _fail(f"{PARAMS_PATH} 不存在，請先執行 nba-analysis backtest")
    with connect() as conn:
        summary, passed, report = run_backtest_moves(conn, BACKTEST_DIR, PARAMS_PATH, date.today())
    typer.echo(json.dumps(summary, indent=2, ensure_ascii=False))
    if not passed:
        _fail(f"勝率校準明顯偏差；見 {report}")
    typer.echo(f"勝率校準通過；報告 → {report}")
```

README 指令表加：

```
| `venv/bin/nba-analysis backtest-moves` | 勝率模型校準（隨機聯盟 × 歷史逐週資料），報告寫到 `docs/backtests/`（commit） |
```

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_backtest_moves.py tests/test_analysis_cli.py -v`
Expected: PASS

- [ ] **Step 6: 跑全部測試、更新 spec 狀態**

Run: `venv/bin/pytest -q` → 全部 PASS。
spec `docs/superpowers/specs/2026-10-03-waiver-trade-design.md` 第 4 行 `狀態：待審閱` 改為 `狀態：已實作`。

- [ ] **Step 7: Commit**

```bash
git add analysis/backtest_moves.py analysis/cli.py README.md tests/test_analysis_backtest_moves.py docs/superpowers/specs/2026-10-03-waiver-trade-design.md
git commit -m "feat: add category win-probability calibration backtest"
```

---

### Task 8: 名單初稿、實際校準與第一份建議（controller 執行，不派 subagent）

會讀開發資料庫、需要使用者確認名單。

- [ ] **Step 1: 名單初稿**

由使用者提供的 12 張 Yahoo 截圖轉成 `league/rosters.csv`（`team, player_id, name, yahoo_positions, slot`）。`player_id` 以 `mart.dim_player.display_name` 比對（去重音、不分大小寫；`N. Alexander-Walker` 這類縮寫另行搜尋）。比對不到或有多筆的球員列給使用者確認後才寫入。`league/league.json` 為 `{"my_team": "IU 信徒"}`。

- [ ] **Step 2: 驗證名單**

Run: `venv/bin/python -c "from analysis.cli import ROSTERS_PATH, LEAGUE_PATH; from analysis.db import connect; from analysis import data as wh; from analysis.league import load_league; c = connect(); l = load_league(ROSTERS_PATH, LEAGUE_PATH, set(wh.load_players(c)['player_id'])); print(l.my_team, {t: len(v) for t, v in l.active().items()})"` → 無錯誤，12 隊。使用者確認後 commit：`feat: add initial league rosters`。

- [ ] **Step 3: 實際校準**

Run: `venv/bin/nba-analysis backtest-moves`
- 通過：commit 報告（`docs: add moves calibration report`）。
- 明顯偏差：**停下**，把校準表給使用者決定。

- [ ] **Step 4: 第一份建議**

Run: `venv/bin/nba-analysis moves --season 2027` → 開季前使用 A 季前預測；把報告重點（我隊各類強弱、前幾筆 waiver 與交易）給使用者。報告在 `reports/`（已在 `.gitignore`，不 commit）。
