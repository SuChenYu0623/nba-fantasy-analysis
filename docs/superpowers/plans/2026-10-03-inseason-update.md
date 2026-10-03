# 季中每日更新（子專案 B）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 開季後每天把本季實際表現併入 A 的凍結季前預測，產出剩餘賽季的每場預測、剩餘場數與估值，並保留每日快照。

**Architecture:** A 的 `project` 改為同時產出季前預測的組成元件（`player_prior`，開季後凍結）。新模組 `analysis/inseason.py` 以收縮公式合併 prior 與本季逐場、以半衰期加權更新上場時間、以球隊剩餘賽程 × 出賽率推估剩餘場數，再重用 A 的 `value_players` 算剩餘賽季估值，寫入每日快照表。參數由 `analysis/backtest_inseason.py` 回測決定；`nba update` 在 dbt 後自動呼叫。

**Tech Stack:** Python 3.12、pandas、numpy、psycopg 3、Alembic、dbt（PostgreSQL）、Typer、pytest。

**Spec:** `docs/superpowers/specs/2026-10-03-inseason-update-design.md`

## Global Constraints

- 一律用 `venv/bin/pytest`、`venv/bin/python`；不新增任何依賴套件。
- 測試共用 `nba_test` 資料庫：**同一時間只能有一個 pytest 在跑**（不可平行跑兩組測試）。
- 不印出、不讀取 `.env` 的內容。
- `analysis` 只讀 `staging`／`mart`，不 import `ingest`；`ingest` 可以 import `analysis`。
- 季別一律為結束年份（2027 = 2026-27）。`as_of` 為美東日期；已完成＝`game_date < as_of`，剩餘＝`game_date >= as_of`。
- 不留死碼；docstring／註解用繁體中文、與既有檔案風格一致。
- 改 code 的同一個 commit 同步更新會因此失真的文件（README、spec）。
- commit message 結尾加：`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`

## Review Focus

1. 季中被交易的球員：剩餘場數必須跟著新球隊的賽程與「加入新隊後」的已賽場數（Task 5 測試 `test_traded_player_follows_new_team`）。
2. 開幕當天或還沒有任何本季比賽時：輸出應等於季前預測（Task 5 `test_no_season_data_returns_prior`）。
3. 季中才簽約、沒有 prior 的球員：用位置收縮目標與全體平均出賽率，不可崩潰（Task 5 `test_new_player_uses_group_target`）。
4. 有 prior 但目前沒有球隊（被釋出）的球員：剩餘場數為 0，不可崩潰（Task 5 `test_no_team_means_no_remaining`）。
5. `nba update` 同一天跑兩次：快照覆蓋而不是重複（Task 1 `test_snapshot_same_day_overwrites_other_days_kept`）。

---

### Task 1: migration 0004 與快照／prior 的讀寫

**Files:**
- Create: `migrations/versions/0004_inseason_schema.py`
- Modify: `analysis/projection.py`（只新增常數 `PRIOR_COLUMNS`）
- Modify: `analysis/store.py`
- Modify: `tests/support.py:97-98`
- Test: `tests/test_analysis_store.py`

**Interfaces:**
- Produces: `analysis.projection.PRIOR_COLUMNS = ["player_id", "key", "value", "strength"]`
- Produces: `analysis.store.INSEASON_COLUMNS = [*PROJECTION_COLUMNS, "games_played"]`
- Produces: `write_prior(conn, season: int, prior: pd.DataFrame, phash: str) -> None`、`read_prior(conn, season: int) -> pd.DataFrame`（欄位 `PRIOR_COLUMNS`，`strength` 可為 NaN）
- Produces: `write_snapshot(conn, season: int, as_of: date, proj: pd.DataFrame, values: pd.DataFrame, phash: str) -> None`（`proj` 欄位 `INSEASON_COLUMNS`，`values` 欄位 `VALUE_COLUMNS`）

- [ ] **Step 1: 寫失敗的測試**（加到 `tests/test_analysis_store.py` 末尾，並把檔頭 import 改成下列）

```python
from datetime import date

import numpy as np
import pandas as pd

from analysis.projection import PRIOR_COLUMNS, PROJECTION_COLUMNS
from analysis.store import (
    INSEASON_COLUMNS, params_hash, read_prior, read_projection, write_prior, write_projection, write_snapshot,
    write_values,
)
from analysis.valuation import VALUE_COLUMNS
from tests.support import truncate_projection
```

```python
def _prior(value: float) -> pd.DataFrame:
    return pd.DataFrame(
        [{"player_id": "1", "key": "r_pts", "value": value, "strength": 120.0},
         {"player_id": "1", "key": "minutes", "value": 30.0, "strength": np.nan}],
        columns=PRIOR_COLUMNS,
    )


def test_write_and_read_prior_overwrites_season(conn):
    truncate_projection(conn)
    write_prior(conn, 2027, _prior(0.5), "h1")
    write_prior(conn, 2027, _prior(0.7), "h2")
    write_prior(conn, 2026, _prior(0.1), "h0")
    back = read_prior(conn, 2027).set_index("key")
    assert list(read_prior(conn, 2027).columns) == PRIOR_COLUMNS
    assert back.loc["r_pts", "value"] == 0.7 and back.loc["r_pts", "strength"] == 120.0
    assert np.isnan(back.loc["minutes", "strength"])
    assert read_prior(conn, 2028).empty


def _snapshot_rows(minutes: float):
    proj = pd.DataFrame([{c: 1.0 for c in INSEASON_COLUMNS} | {"player_id": "1", "position": "G", "adjusted": False,
                                                                "minutes": minutes, "games_played": 3}])
    values = pd.DataFrame([{c: 0.5 for c in VALUE_COLUMNS} | {"player_id": "1", "rank": 1, "method": "g"}])
    return proj, values


def test_snapshot_same_day_overwrites_other_days_kept(conn):
    truncate_projection(conn)
    write_snapshot(conn, 2027, date(2026, 11, 1), *_snapshot_rows(30.0), "h")
    write_snapshot(conn, 2027, date(2026, 11, 2), *_snapshot_rows(31.0), "h")
    write_snapshot(conn, 2027, date(2026, 11, 2), *_snapshot_rows(32.0), "h")
    rows = conn.execute(
        "SELECT as_of, minutes, games_played FROM projection.inseason_projection ORDER BY as_of"
    ).fetchall()
    assert rows == [(date(2026, 11, 1), 30.0, 3), (date(2026, 11, 2), 32.0, 3)]
    assert conn.execute("SELECT count(*) FROM projection.inseason_value").fetchone() == (2,)
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_store.py -v`
Expected: FAIL（`ImportError: cannot import name 'PRIOR_COLUMNS'`）

- [ ] **Step 3: 建立 migration**

`migrations/versions/0004_inseason_schema.py`：

```python
"""in-season schema

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-03
"""
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

STATS = ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov", "dd_rate")
CATEGORIES = ("fg_pct", "ft_pct", "tpm", "tp_pct", "pts", "reb", "ast", "stl", "blk", "tov", "dd")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE projection.player_prior (
            season int NOT NULL,
            player_id text NOT NULL,
            key text NOT NULL,
            value double precision NOT NULL,
            strength double precision,
            params_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (season, player_id, key)
        )
        """
    )
    stat_cols = ", ".join(f"{c} double precision NOT NULL" for c in STATS)
    op.execute(
        f"""
        CREATE TABLE projection.inseason_projection (
            season int NOT NULL,
            as_of date NOT NULL,
            player_id text NOT NULL,
            position text NOT NULL,
            minutes double precision NOT NULL,
            games double precision NOT NULL,
            adjusted boolean NOT NULL,
            {stat_cols},
            games_played int NOT NULL,
            params_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (season, as_of, player_id)
        )
        """
    )
    cat_cols = ", ".join(f"{c} double precision NOT NULL" for c in CATEGORIES)
    op.execute(
        f"""
        CREATE TABLE projection.inseason_value (
            season int NOT NULL,
            as_of date NOT NULL,
            method text NOT NULL CHECK (method IN ('z', 'g')),
            player_id text NOT NULL,
            {cat_cols},
            total double precision NOT NULL,
            rank int NOT NULL,
            dollars double precision NOT NULL,
            params_hash text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (season, as_of, method, player_id)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE projection.inseason_value, projection.inseason_projection, projection.player_prior")
```

- [ ] **Step 4: `PRIOR_COLUMNS` 與 store 函式**

`analysis/projection.py`，在 `PROJECTION_COLUMNS = ...` 下一行加：

```python
PRIOR_COLUMNS = ["player_id", "key", "value", "strength"]
```

`analysis/store.py`：import 改為

```python
import hashlib
from datetime import date
from pathlib import Path

import pandas as pd

from analysis.categories import CATEGORIES
from analysis.projection import PRIOR_COLUMNS, PROJECTION_COLUMNS

INSEASON_COLUMNS = [*PROJECTION_COLUMNS, "games_played"]
VALUE_FIELDS = ["player_id", *CATEGORIES, "total", "rank", "dollars"]
```

把 `write_values` 內的 `cols = ["player_id", *CATEGORIES, "total", "rank", "dollars"]` 改成 `cols = VALUE_FIELDS`，並在檔尾新增：

```python
def write_prior(conn, season: int, prior: pd.DataFrame, phash: str) -> None:
    with conn.transaction():
        conn.execute("DELETE FROM projection.player_prior WHERE season = %s", (season,))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO projection.player_prior (season, player_id, key, value, strength, params_hash) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [(season, r.player_id, r.key, float(r.value), None if pd.isna(r.strength) else float(r.strength), phash)
                 for r in prior[PRIOR_COLUMNS].itertuples(index=False)],
            )


def read_prior(conn, season: int) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(PRIOR_COLUMNS)} FROM projection.player_prior WHERE season = %s ORDER BY player_id, key", (season,))
        df = pd.DataFrame(cur.fetchall(), columns=PRIOR_COLUMNS)
    return df.astype({"value": float, "strength": float})


def write_snapshot(conn, season: int, as_of: date, proj: pd.DataFrame, values: pd.DataFrame, phash: str) -> None:
    """當日快照（spec §7）：同一 (season, as_of) 先刪後寫，其他日期保留。"""
    method = values["method"].iloc[0]
    with conn.transaction():
        conn.execute("DELETE FROM projection.inseason_projection WHERE season = %s AND as_of = %s", (season, as_of))
        conn.execute("DELETE FROM projection.inseason_value WHERE season = %s AND as_of = %s", (season, as_of))
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO projection.inseason_projection (season, as_of, {', '.join(INSEASON_COLUMNS)}, params_hash) "
                f"VALUES (%s, %s, {', '.join(['%s'] * len(INSEASON_COLUMNS))}, %s)",
                [(season, as_of, *row[:-1], int(row[-1]), phash) for row in proj[INSEASON_COLUMNS].itertuples(index=False)],
            )
            cur.executemany(
                f"INSERT INTO projection.inseason_value (season, as_of, method, {', '.join(VALUE_FIELDS)}, params_hash) "
                f"VALUES (%s, %s, %s, {', '.join(['%s'] * len(VALUE_FIELDS))}, %s)",
                [(season, as_of, method, *row, phash) for row in values[VALUE_FIELDS].itertuples(index=False)],
            )
```

`tests/support.py` 的 `truncate_projection` 改為：

```python
def truncate_projection(conn) -> None:
    conn.execute(
        "TRUNCATE projection.player_projection, projection.player_value, projection.player_prior, "
        "projection.inseason_projection, projection.inseason_value"
    )
```

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_store.py tests/test_analysis_cli.py -v`
Expected: PASS（conftest 會對 `nba_test` 跑 `alembic upgrade head`）

- [ ] **Step 6: Commit**

```bash
git add migrations/versions/0004_inseason_schema.py analysis/projection.py analysis/store.py tests/support.py tests/test_analysis_store.py
git commit -m "feat: add in-season snapshot and player_prior tables with store helpers"
```

---

### Task 2: `project_with_prior` — A 輸出季前預測的組成元件

**Files:**
- Modify: `analysis/projection.py`
- Test: `tests/test_analysis_projection.py`

**Interfaces:**
- Consumes: `PRIOR_COLUMNS`（Task 1）
- Produces: `PRIOR_KEYS: tuple[str, ...]` ＝ `("r_fga", "r_fta", "r_tpa", "r_pts", "r_reb", "r_ast", "r_stl", "r_blk", "r_tov", "p_fg", "p_ft", "p_tp", "dd")`
- Produces: `TARGET_GROUPS = ("G", "F", "C", "league")`、`TARGET_PREFIX = "__target_"`
- Produces: `group_targets(made, exposure, groups, mode: str) -> dict[str, float]`（鍵為 `TARGET_GROUPS`）
- Produces: `project_with_prior(games, bios, as_of, target_season, params, adjustments=None) -> tuple[pd.DataFrame, pd.DataFrame]`；第一個與 `project` 完全相同，第二個為 prior（欄位 `PRIOR_COLUMNS`）
  - 球員列：每位被預測球員都有 `PRIOR_KEYS` ＋ `minutes`、`avail`；`strength` 為 n_eff ＋ k（`minutes`、`avail` 為 NaN）；`dd` 的 `value` 等於輸出的 `dd_rate`；`avail` ＝ 預測場數 ÷ 82
  - 目標列：`player_id = TARGET_PREFIX + group`，有 `PRIOR_KEYS`（`value` ＝ 該組收縮目標、`strength` ＝ k）與 `avail`（`value` ＝ μ、`strength` NaN）
- `project(...)` 保持原簽名，改為 `return project_with_prior(...)[0]`

- [ ] **Step 1: 寫失敗的測試**（加到 `tests/test_analysis_projection.py` 末尾）

```python
PRIOR_PARAMS = pj.ProjectionParams(decay=0.5, shrink_target="position", minutes_basis="season", age_adjust=False)
PRIOR_AS_OF = date(2026, 10, 20)
NO_BIOS = pd.DataFrame(columns=["player_id", "birth_date"])


def _prior_games():
    rows = []
    for i in range(30):
        d = date(2025, 11, 1) + timedelta(days=i)
        rows.append(game("1", d, 2026, minutes=30, position="G", pts=20 + i % 5, fga=15, fgm=7, fta=4, ftm=3,
                         tpa=5, tpm=2, reb=4, ast=6, stl=1, tov=2))
        rows.append(game("2", d, 2026, minutes=32, position="C", pts=14, fga=10, fgm=6, fta=4, ftm=2,
                         reb=11 + i % 3, ast=2, stl=1, blk=2, tov=2, dd=1))
        rows.append(game("3", d, 2026, minutes=10 + i % 10, position="F", pts=6, fga=5, fgm=2, fta=1, ftm=1,
                         tpa=2, tpm=1, reb=3, ast=1, tov=1))
    return frame(rows)


def _prior_with_rookie():
    adj = pd.DataFrame([{"season": 2027, "player_id": "9", "minutes": 20.0, "games": 60.0}])
    return pj.project_with_prior(_prior_games(), NO_BIOS, PRIOR_AS_OF, 2027, PRIOR_PARAMS, adj)


def test_project_with_prior_matches_project():
    games = _prior_games()
    proj, _ = pj.project_with_prior(games, NO_BIOS, PRIOR_AS_OF, 2027, PRIOR_PARAMS)
    pd.testing.assert_frame_equal(proj, pj.project(games, NO_BIOS, PRIOR_AS_OF, 2027, PRIOR_PARAMS))


def test_prior_has_every_key_for_players_and_targets():
    _, prior = _prior_with_rookie()
    assert list(prior.columns) == pj.PRIOR_COLUMNS
    assert not prior.duplicated(["player_id", "key"]).any()
    for pid in ("1", "2", "3", "9"):
        assert set(prior.loc[prior["player_id"] == pid, "key"]) == set(pj.PRIOR_KEYS) | {"minutes", "avail"}
    for group in pj.TARGET_GROUPS:
        keys = prior.loc[prior["player_id"] == pj.TARGET_PREFIX + group, "key"]
        assert set(keys) == set(pj.PRIOR_KEYS) | {"avail"}


def test_player_without_history_gets_league_target_and_k():
    proj, prior = _prior_with_rookie()
    p = prior.set_index(["player_id", "key"])
    league = pj.TARGET_PREFIX + "league"
    for key in pj.PRIOR_KEYS:
        assert p.loc[("9", key), "value"] == pytest.approx(p.loc[(league, key), "value"])
        assert p.loc[("9", key), "strength"] == pytest.approx(p.loc[(league, key), "strength"])
    assert p.loc[("9", "minutes"), "value"] == 20.0
    assert np.isnan(p.loc[("9", "minutes"), "strength"])
    assert p.loc[("9", "avail"), "value"] == pytest.approx(60 / 82)
    dd = proj.set_index("player_id")["dd_rate"]
    assert p.loc[("1", "dd"), "value"] == pytest.approx(dd["1"])


def test_prior_strength_adds_exposure_and_targets_differ_by_group():
    _, prior = _prior_with_rookie()
    p = prior.set_index(["player_id", "key"])
    assert p.loc[("1", "r_pts"), "strength"] > p.loc[(pj.TARGET_PREFIX + "G", "r_pts"), "strength"]
    assert p.loc[(pj.TARGET_PREFIX + "C", "r_reb"), "value"] > p.loc[(pj.TARGET_PREFIX + "G", "r_reb"), "value"]


def test_group_targets_league_mode_is_flat():
    t = pj.group_targets([10, 30], [100, 100], np.array(["G", "C"]), "league")
    assert t == {"G": 0.2, "F": 0.2, "C": 0.2, "league": 0.2}
    with pytest.raises(ValueError, match="unknown shrink target"):
        pj.group_targets([1], [1], np.array(["G"]), "team")
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_projection.py -v`
Expected: FAIL（`AttributeError: module 'analysis.projection' has no attribute 'project_with_prior'`）

- [ ] **Step 3: 實作**

`analysis/projection.py`：

(a) 常數區（`PRIOR_COLUMNS` 下方）加：

```python
PRIOR_KEYS = (*(f"r_{c}" for c in RATE_STATS), *(f"p_{p}" for p in PCT_STATS), "dd")
TARGET_GROUPS = ("G", "F", "C", "league")
TARGET_PREFIX = "__target_"
```

(b) 把 `shrink_targets` 換成下面兩個函式（行為不變）：

```python
def group_targets(made, exposure, groups, mode: str) -> dict[str, float]:
    """各位置組的收縮目標（曝光量加權平均）；mode 為 league 時全部等於全體平均。"""
    made, exposure, groups = np.asarray(made, dtype=float), np.asarray(exposure, dtype=float), np.asarray(groups)
    league = made.sum() / exposure.sum() if exposure.sum() > 0 else 0.0
    out = dict.fromkeys(TARGET_GROUPS, league)
    if mode == "position":
        for group in TARGET_GROUPS[:-1]:
            mask = groups == group
            if exposure[mask].sum() > 0:
                out[group] = made[mask].sum() / exposure[mask].sum()
    elif mode != "league":
        raise ValueError(f"unknown shrink target {mode}")
    return out


def shrink_targets(made, exposure, groups, mode: str) -> np.ndarray:
    targets = group_targets(made, exposure, groups, mode)
    return np.array([targets[g] for g in np.asarray(groups)], dtype=float)
```

(c) 把 `project` 整個換成下面三個函式：

```python
def _prior_frame(values: dict[str, pd.Series], strengths: dict[str, pd.Series],
                 targets: dict[str, tuple[dict[str, float], float]], minutes: pd.Series, games: pd.Series,
                 mu: float) -> pd.DataFrame:
    """季前預測的組成元件（B spec §3.2）：球員列＋各位置組的收縮目標列。"""
    target_ids = [TARGET_PREFIX + g for g in TARGET_GROUPS]
    parts = []
    for key in PRIOR_KEYS:
        v = values[key]
        parts.append(pd.DataFrame({"player_id": v.index, "key": key, "value": v.to_numpy(dtype=float),
                                   "strength": strengths[key].reindex(v.index).to_numpy(dtype=float)}))
        group_values, k = targets[key]
        parts.append(pd.DataFrame({"player_id": target_ids, "key": key,
                                   "value": [group_values[g] for g in TARGET_GROUPS], "strength": k}))
    parts.append(pd.DataFrame({"player_id": minutes.index, "key": "minutes", "value": minutes.to_numpy(dtype=float), "strength": np.nan}))
    parts.append(pd.DataFrame({"player_id": games.index, "key": "avail", "value": (games / SEASON_GAMES).to_numpy(dtype=float), "strength": np.nan}))
    parts.append(pd.DataFrame({"player_id": target_ids, "key": "avail", "value": mu, "strength": np.nan}))
    return pd.concat(parts, ignore_index=True)[PRIOR_COLUMNS]


def project_with_prior(games: pd.DataFrame, bios: pd.DataFrame, as_of: date, target_season: int,
                       params: ProjectionParams, adjustments: pd.DataFrame | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """回傳 (預測, prior)。prior 供季中更新使用（B spec §3.2）。"""
    train = training_window(games, target_season, as_of)
    weights = time_weights(train["game_date"], as_of, params.decay)
    adj = (adjustments[adjustments["season"] == target_season] if adjustments is not None
           else pd.DataFrame(columns=["season", "player_id", "minutes", "games"]))
    index = pd.Index(sorted(set(train["player_id"]) | set(adj["player_id"])), name="player_id")
    positions = primary_positions(train).reindex(index).fillna("")
    groups = positions.map(position_group).to_numpy()

    rates = pd.DataFrame(index=index)
    strengths, targets = {}, {}
    for key, (made, n) in _pools(train, weights, index).items():
        target = shrink_targets(made, n, groups, params.shrink_target)
        k = poisson_k(made, n, target) if key.startswith("r_") else binomial_k(made, n, target)
        rates[key] = shrink(made, n, k, target)
        strengths[key] = n + k
        targets[key] = (group_targets(made, n, groups, params.shrink_target), k)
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

    dd_made, dd_n = _dd_inputs(train, weights, minutes)
    dd_target = shrink_targets(dd_made, dd_n, groups, params.shrink_target)
    dd_k = binomial_k(dd_made, dd_n, dd_target)
    dd_rate = pd.Series(shrink(dd_made, dd_n, dd_k, dd_target), index=index)
    strengths["dd"] = dd_n + dd_k
    targets["dd"] = (group_targets(dd_made, dd_n, groups, params.shrink_target), dd_k)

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

    values = {key: rates[key] for key in PRIOR_KEYS if key != "dd"} | {"dd": out["dd_rate"]}
    prior = _prior_frame(values, strengths, targets, minutes, games_out, mu)
    return out.reset_index()[PROJECTION_COLUMNS], prior


def project(games: pd.DataFrame, bios: pd.DataFrame, as_of: date, target_season: int,
            params: ProjectionParams, adjustments: pd.DataFrame | None = None) -> pd.DataFrame:
    return project_with_prior(games, bios, as_of, target_season, params, adjustments)[0]
```

- [ ] **Step 4: 跑測試確認通過（含 A 的既有測試）**

Run: `venv/bin/pytest tests/test_analysis_projection.py tests/test_analysis_backtest_layer1.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add analysis/projection.py tests/test_analysis_projection.py
git commit -m "feat: expose preseason prior components from project"
```

---

### Task 3: 球隊賽程 mart 模型與讀取函式

**Files:**
- Create: `warehouse/models/mart/fct_team_game.sql`
- Modify: `warehouse/models/mart/fct_team_week_schedule.sql`
- Modify: `warehouse/models/mart/_mart.yml`
- Modify: `analysis/data.py`
- Modify: `tests/test_mart_placeholder_teams.py`、`tests/test_analysis_data.py`
- Modify: `README.md:37`（mart 清單）、`docs/superpowers/specs/2026-10-02-data-warehouse-design.md` §7 表格

**Interfaces:**
- Produces: `mart.fct_team_game(season, event_id, game_date_et, team_id)`：一支球隊 × 一場（含未來賽程），排除佔位球隊
- Produces: `analysis.data.load_schedule(conn) -> pd.DataFrame`，欄位 `season, game_date, team_id`（`game_date` 為 `datetime.date`）
- Produces: `analysis.data.load_fantasy_weeks(conn) -> pd.DataFrame`，欄位 `season, week_num, start_date, end_date`

- [ ] **Step 1: 寫失敗的測試**

`tests/test_mart_placeholder_teams.py` 末尾加：

```python
def test_team_game_includes_future_and_excludes_placeholders(wh):
    rows = wh.execute("SELECT season, event_id, game_date_et, team_id FROM mart.fct_team_game WHERE event_id = '999000001'").fetchall()
    assert rows == [(2027, "999000001", date(2026, 11, 9), wh.home_id)]
```

`tests/test_analysis_data.py` 末尾加：

```python
def test_load_schedule_and_fantasy_weeks(wh):
    schedule = data.load_schedule(wh)
    assert list(schedule.columns) == ["season", "game_date", "team_id"]
    assert len(schedule) == 14  # fixture：7 場例行賽 × 2 隊
    assert set(schedule["game_date"]) == {date(2026, 3, 15)}
    weeks = data.load_fantasy_weeks(wh)
    assert list(weeks.columns) == ["season", "week_num", "start_date", "end_date"]
    week = weeks[(weeks["season"] == 2026) & (weeks["start_date"] == date(2026, 3, 9))]
    assert week["end_date"].tolist() == [date(2026, 3, 15)]
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_mart_placeholder_teams.py tests/test_analysis_data.py -v`
Expected: FAIL（`relation "mart.fct_team_game" does not exist`、`AttributeError: ... load_schedule`）

- [ ] **Step 3: dbt 模型**

`warehouse/models/mart/fct_team_game.sql`（把 `fct_team_week_schedule.sql` 現有的三個 CTE 搬過來）：

```sql
-- 一支球隊 × 一場比賽，含未開打的賽程；比賽類型同 fct_player_game。
with games as (
    select event_id, season, game_date_et, home_team_id, away_team_id
    from {{ ref('stg_games') }}
    where game_type in ('regular', 'cup_group', 'cup_knockout')
      and status not in ('STATUS_POSTPONED', 'STATUS_CANCELED')
),

team_games as (
    select event_id, season, game_date_et, home_team_id as team_id from games
    union all
    select event_id, season, game_date_et, away_team_id from games
)

-- NBA Cup 淘汰賽對手未定時 ESPN 用佔位 team id（-1、-2…），不是真實球隊
select season, event_id, game_date_et, team_id
from team_games
where team_id not like '-%'
```

`warehouse/models/mart/fct_team_week_schedule.sql` 改為：

```sql
-- 含未開打的比賽，用來推算每位球員每週可出賽場數。
select
    tg.season,
    w.week_num,
    tg.team_id,
    count(*) as games_scheduled
from {{ ref('fct_team_game') }} tg
join {{ ref('dim_fantasy_week') }} w
    on w.season = tg.season
   and tg.game_date_et between w.start_date and w.end_date
group by tg.season, w.week_num, tg.team_id
```

`_mart.yml` 在 `fct_team_week_schedule` 區塊前加：

```yaml
  - name: fct_team_game
    data_tests:
      - unique:
          arguments:
            column_name: "event_id || '-' || team_id"
```

- [ ] **Step 4: 讀取函式**

`analysis/data.py` 末尾加：

```python
def load_schedule(conn) -> pd.DataFrame:
    """各隊賽程（含未開打），比賽集合同 mart.fct_team_game。"""
    return _frame(conn, "SELECT season, game_date_et AS game_date, team_id FROM mart.fct_team_game ORDER BY season, game_date_et, team_id")


def load_fantasy_weeks(conn) -> pd.DataFrame:
    return _frame(conn, "SELECT season, week_num, start_date, end_date FROM mart.dim_fantasy_week ORDER BY season, week_num")
```

- [ ] **Step 5: 文件**

- `README.md` 分層表 `mart` 列：在 `fct_team_week_schedule` 前加 `fct_team_game`。
- 倉儲 spec §7 表格，在 `fct_team_week_schedule` 列前加一列：
  `| \`fct_team_game\` | 一支球隊 × 一場（含未來賽程） | \`season\`、\`event_id\`、\`game_date_et\`、\`team_id\`；比賽類型同 \`fct_player_game\`，排除延期／取消與佔位球隊；\`fct_team_week_schedule\` 由此彙總 |`
- §7.1「`fct_team_week_schedule` 排除佔位球隊」一條的開頭改為「**`fct_team_game` 排除佔位球隊**」（`fct_team_week_schedule` 由它彙總，因此同樣排除）。

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_mart_placeholder_teams.py tests/test_analysis_data.py tests/test_mart.py -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add warehouse/models/mart/fct_team_game.sql warehouse/models/mart/fct_team_week_schedule.sql warehouse/models/mart/_mart.yml analysis/data.py tests/test_mart_placeholder_teams.py tests/test_analysis_data.py README.md docs/superpowers/specs/2026-10-02-data-warehouse-design.md
git commit -m "feat: add mart.fct_team_game and schedule/week loaders"
```

---

### Task 4: 季中調整檔

**Files:**
- Create: `analysis/inseason_adjustments.py`
- Test: `tests/test_analysis_inseason_adjustments.py`
- Modify: `docs/superpowers/specs/2026-10-03-inseason-update-design.md` §5（`minutes` 範圍）

**Interfaces:**
- Produces: `InseasonAdjustmentError(ValueError)`
- Produces: `load_inseason_adjustments(path: Path, known_players: set[str]) -> pd.DataFrame`，欄位 `season`（int）、`player_id`、`from_date`（date）、`return_date`（date 或 None）、`minutes`（float，未填為 NaN）；檔案不存在時回傳同欄位的空表
- Produces: `active_adjustments(adj: pd.DataFrame, season: int, as_of: date) -> pd.DataFrame`：每位球員 `from_date <= as_of` 的最新一列，index 為 `player_id`，欄位 `return_date`、`minutes`

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_inseason_adjustments.py`：

```python
from datetime import date

import pandas as pd
import pytest

from analysis.inseason_adjustments import InseasonAdjustmentError, active_adjustments, load_inseason_adjustments

HEADER = "season,player_id,from_date,return_date,minutes,reason,source\n"


def write(tmp_path, body: str):
    path = tmp_path / "inseason_adjustments.csv"
    path.write_text(HEADER + body)
    return path


def test_missing_file_is_empty(tmp_path):
    adj = load_inseason_adjustments(tmp_path / "none.csv", {"1"})
    assert adj.empty and list(adj.columns) == ["season", "player_id", "from_date", "return_date", "minutes"]


def test_parses_optional_fields(tmp_path):
    adj = load_inseason_adjustments(write(tmp_path, "2027,1,2026-11-01,2026-11-20,,ankle,espn\n2027,2,2026-11-03,,24,role,beat\n"), {"1", "2"})
    first, second = adj.iloc[0], adj.iloc[1]
    assert (first["season"], first["from_date"], first["return_date"]) == (2027, date(2026, 11, 1), date(2026, 11, 20))
    assert pd.isna(first["minutes"])
    assert second["return_date"] is None and second["minutes"] == 24.0


def test_reports_every_problem(tmp_path):
    body = (
        "2027,999,2026-11-01,,,r,s\n"           # line 2 unknown player
        "2027,1,11/01/2026,,,r,s\n"            # line 3 bad from_date
        "2027,1,2026-11-05,2026-11-01,,r,s\n"  # line 4 return before from
        "2027,1,2026-11-06,,50,r,s\n"          # line 5 minutes out of range
        "2027,1,2026-11-06,,20,,s\n"           # line 6 duplicate of 5, reason missing
        "x,1,2026-11-07,,,r,\n"                # line 7 bad season, source missing
    )
    with pytest.raises(InseasonAdjustmentError) as exc:
        load_inseason_adjustments(write(tmp_path, body), {"1"})
    msg = str(exc.value)
    for expected in ("line 2: unknown player_id 999", "line 3: from_date is not YYYY-MM-DD", "line 4: return_date is before from_date",
                     "line 5: minutes must be within 0-48", "line 6: duplicate of line 5", "line 6: reason is required",
                     "line 7: season is not an integer", "line 7: source is required"):
        assert expected in msg


def test_missing_columns(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("season,player_id\n")
    with pytest.raises(InseasonAdjustmentError, match="missing columns"):
        load_inseason_adjustments(path, {"1"})


def test_active_takes_latest_effective_row(tmp_path):
    adj = load_inseason_adjustments(write(tmp_path, (
        "2027,1,2026-11-01,2026-11-20,,ankle,espn\n"
        "2027,1,2026-11-10,,18,minutes cap,beat\n"
        "2027,1,2026-12-01,,30,full go,beat\n"
        "2026,2,2025-11-01,,10,old season,beat\n"
    )), {"1", "2"})
    active = active_adjustments(adj, 2027, date(2026, 11, 15))
    assert list(active.index) == ["1"]
    assert active.loc["1", "minutes"] == 18.0 and active.loc["1", "return_date"] is None
    assert active_adjustments(adj, 2027, date(2026, 10, 31)).empty
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_inseason_adjustments.py -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'analysis.inseason_adjustments'`）

- [ ] **Step 3: 實作**

`analysis/inseason_adjustments.py`：

```python
"""季中調整檔（B spec §5）。傷兵填復出日、角色改變填上場時間；每列都要有原因與來源。"""
from datetime import date, datetime
from pathlib import Path

import pandas as pd

INSEASON_ADJUSTMENT_COLUMNS = ["season", "player_id", "from_date", "return_date", "minutes", "reason", "source"]
OUTPUT_COLUMNS = ["season", "player_id", "from_date", "return_date", "minutes"]


class InseasonAdjustmentError(ValueError):
    pass


def _date(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


def load_inseason_adjustments(path: Path, known_players: set[str]) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=OUTPUT_COLUMNS)
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in INSEASON_ADJUSTMENT_COLUMNS if c not in df.columns]
    if missing:
        raise InseasonAdjustmentError(f"{path}: missing columns {missing}")
    problems, rows = [], []
    seen: dict[tuple[int, str, date], int] = {}
    for i, row in enumerate(df.itertuples(index=False), start=2):
        season = from_date = return_date = None
        minutes = float("nan")
        try:
            season = int(row.season)
        except ValueError:
            problems.append(f"line {i}: season is not an integer: {row.season!r}")
        if row.player_id not in known_players:
            problems.append(f"line {i}: unknown player_id {row.player_id}")
        try:
            from_date = _date(row.from_date)
        except ValueError:
            problems.append(f"line {i}: from_date is not YYYY-MM-DD: {row.from_date!r}")
        if row.return_date != "":
            try:
                return_date = _date(row.return_date)
            except ValueError:
                problems.append(f"line {i}: return_date is not YYYY-MM-DD: {row.return_date!r}")
        if from_date and return_date and return_date < from_date:
            problems.append(f"line {i}: return_date is before from_date")
        if row.minutes != "":
            try:
                minutes = float(row.minutes)
            except ValueError:
                problems.append(f"line {i}: minutes is not a number: {row.minutes!r}")
            else:
                if not 0 <= minutes <= 48:
                    problems.append(f"line {i}: minutes must be within 0-48, got {row.minutes}")
        if not row.reason.strip():
            problems.append(f"line {i}: reason is required")
        if not row.source.strip():
            problems.append(f"line {i}: source is required")
        if season is not None and from_date is not None:
            key = (season, row.player_id, from_date)
            if key in seen:
                problems.append(f"line {i}: duplicate of line {seen[key]}")
            else:
                seen[key] = i
        rows.append({"season": season, "player_id": row.player_id, "from_date": from_date,
                     "return_date": return_date, "minutes": minutes})
    if problems:
        raise InseasonAdjustmentError("\n".join(problems))
    out = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    out["return_date"] = out["return_date"].astype(object).where(out["return_date"].notna(), None)
    return out


def active_adjustments(adj: pd.DataFrame, season: int, as_of: date) -> pd.DataFrame:
    """每位球員取 from_date <= as_of 的最新一列（spec §5）。"""
    a = adj[(adj["season"] == season) & adj["from_date"].map(lambda d: d <= as_of)]
    a = a.sort_values(["player_id", "from_date"]).drop_duplicates("player_id", keep="last")
    return a.set_index("player_id")[["return_date", "minutes"]]
```

- [ ] **Step 4: 同步 spec**

`docs/superpowers/specs/2026-10-03-inseason-update-design.md` §5「拒絕執行」一行中的「`minutes` 為負」改為「`minutes` 不在 0–48」（與 A 的調整檔一致）。

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_inseason_adjustments.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add analysis/inseason_adjustments.py tests/test_analysis_inseason_adjustments.py docs/superpowers/specs/2026-10-03-inseason-update-design.md
git commit -m "feat: parse and validate in-season adjustments"
```

---

### Task 5: 更新計算（純函式）

**Files:**
- Create: `analysis/inseason.py`
- Test: `tests/test_analysis_inseason.py`
- Modify: `docs/superpowers/specs/2026-10-03-inseason-update-design.md` §4.3（出賽率分子）

**Interfaces:**
- Consumes: `PRIOR_KEYS`、`TARGET_PREFIX`、`position_group`、`RATE_STATS`、`PCT_STATS`（Task 2）；`INSEASON_COLUMNS`（Task 1）；`active_adjustments` 的輸出格式（Task 4）
- Produces:
  - `InseasonParams(lam: float, minutes_m0: float, minutes_half_life: float, games_g0: float)`（frozen dataclass）
  - `today_et() -> date`、`season_of(day: date) -> int`
  - `in_regular_season(schedule: pd.DataFrame, season: int, as_of: date) -> bool`
  - `remaining_weeks(weeks: pd.DataFrame, season: int, as_of: date) -> int`
  - `blend(start, weight, made, exposure) -> np.ndarray`
  - `update_projection(prior, season_games, positions, schedule, fallback_teams, as_of, params, adjustments=None) -> pd.DataFrame`（欄位 `INSEASON_COLUMNS`；`games` 為剩餘場數）
    - `season_games`：該季逐場（`GAME_COLUMNS`；函式只用 `game_date < as_of` 的列）
    - `positions`：`player_id → position` 字串（`primary_positions` 的輸出）
    - `schedule`：該季 `load_schedule` 的列
    - `fallback_teams`：`player_id → team_id`，本季未出賽者的所屬球隊
    - `adjustments`：`active_adjustments` 的輸出（index `player_id`，欄位 `return_date`、`minutes`）

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_inseason.py`：

```python
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import inseason as ins
from analysis.projection import PRIOR_COLUMNS, PRIOR_KEYS, TARGET_GROUPS, TARGET_PREFIX
from analysis.store import INSEASON_COLUMNS
from tests.analysis_support import frame, game

OPEN = date(2026, 10, 20)
P = ins.InseasonParams(lam=1.0, minutes_m0=5.0, minutes_half_life=10.0, games_g0=20.0)
NO_POS = pd.Series(dtype=str)


def day(n: int) -> date:
    return OPEN + timedelta(days=n)


def prior_frame(*players: str) -> pd.DataFrame:
    rows = [{"player_id": TARGET_PREFIX + g, "key": k, "value": 0.2, "strength": 50.0} for g in TARGET_GROUPS for k in PRIOR_KEYS]
    rows += [{"player_id": TARGET_PREFIX + g, "key": "avail", "value": 0.7, "strength": np.nan} for g in TARGET_GROUPS]
    for pid in players:
        rows += [{"player_id": pid, "key": k, "value": 0.5, "strength": 100.0} for k in PRIOR_KEYS]
        rows += [{"player_id": pid, "key": "minutes", "value": 30.0, "strength": np.nan},
                 {"player_id": pid, "key": "avail", "value": 0.8, "strength": np.nan}]
    return pd.DataFrame(rows, columns=PRIOR_COLUMNS)


def schedule(days: int = 30) -> pd.DataFrame:
    rows = [{"season": 2027, "game_date": day(i), "team_id": "1"} for i in range(days)]
    rows += [{"season": 2027, "game_date": day(i), "team_id": "2"} for i in range(0, days, 2)]
    return pd.DataFrame(rows)


def run(prior, games, as_of, params=P, positions=NO_POS, teams=None, adjustments=None):
    teams = pd.Series({"a": "1"}) if teams is None else teams
    out = ins.update_projection(prior, frame(games), positions, schedule(), teams, as_of, params, adjustments)
    assert list(out.columns) == INSEASON_COLUMNS
    return out.set_index("player_id")


def test_blend_falls_back_to_start_when_no_weight():
    assert ins.blend([0.5], [100.0], [30.0], [60.0]).tolist() == [0.5]
    assert ins.blend([0.5], [0.0], [0.0], [0.0]).tolist() == [0.5]
    assert ins.blend([0.5], [0.0], [30.0], [60.0]).tolist() == [0.5]
    assert ins.blend([0.5], [0.0], [45.0], [60.0]).tolist() == [0.75]


def test_no_season_data_returns_prior():
    a = run(prior_frame("a"), [], OPEN).loc["a"]
    assert a["minutes"] == 30.0
    assert a["fga"] == pytest.approx(15.0) and a["fgm"] == pytest.approx(7.5)
    assert a["pts"] == pytest.approx(15.0) and a["dd_rate"] == pytest.approx(0.5)
    assert a["games"] == pytest.approx(30 * 0.8)
    assert a["games_played"] == 0 and not a["adjusted"]


def test_lots_of_data_moves_to_observed():
    games = [game("a", day(i), 2027, minutes=30, team_id="1", pts=30) for i in range(20)]
    a = run(prior_frame("a"), games, day(20), ins.InseasonParams(0.001, 5.0, 10.0, 20.0)).loc["a"]
    assert a["pts"] == pytest.approx(30.0, rel=1e-3)
    assert a["games_played"] == 20


def test_minutes_half_life_weights_recent_games():
    games = [game("a", day(0), 2027, minutes=20, team_id="1"), game("a", day(1), 2027, minutes=40, team_id="1")]
    a = run(prior_frame("a"), games, day(2), ins.InseasonParams(1.0, 0.0, 1.0, 20.0)).loc["a"]
    assert a["minutes"] == pytest.approx((40 + 0.5 * 20) / 1.5)


def test_availability_and_remaining_games():
    games = [game("a", day(i), 2027, minutes=30, team_id="1") for i in range(5)]
    a = run(prior_frame("a"), games, day(10)).loc["a"]
    avail = (0.8 * 20 + 5) / (20 + 10)
    assert a["games"] == pytest.approx(20 * avail)


def test_traded_player_follows_new_team():
    games = [game("a", day(i), 2027, minutes=30, team_id="1") for i in range(3)]
    games += [game("a", day(i), 2027, minutes=30, team_id="2") for i in (4, 6)]
    a = run(prior_frame("a"), games, day(8)).loc["a"]
    remaining = len(range(8, 30, 2))
    avail = (0.8 * 20 + 2) / (20 + 2)
    assert a["games"] == pytest.approx(remaining * avail)
    assert a["games_played"] == 5


def test_no_team_means_no_remaining():
    z = run(prior_frame("z"), [], day(3), teams=pd.Series({"z": np.nan})).loc["z"]
    assert z["games"] == 0.0 and z["minutes"] == 30.0


def test_new_player_uses_group_target():
    games = [game("n", day(i), 2027, minutes=20, team_id="1", position="C", pts=10) for i in range(2)]
    n = run(prior_frame(), games, day(2), positions=pd.Series({"n": "C"}), teams=pd.Series(dtype=object)).loc["n"]
    rate = (0.2 * 50 + 20) / (50 + 40)
    assert n["minutes"] == pytest.approx(20.0)
    assert n["pts"] == pytest.approx(rate * 20)
    avail = (0.7 * 20 + 2) / (20 + 2)
    assert n["games"] == pytest.approx(28 * avail)
    assert n["position"] == "C"


def test_adjustment_overrides_minutes_and_delays_return():
    adj = pd.DataFrame({"return_date": [day(20)], "minutes": [10.0]}, index=pd.Index(["a"], name="player_id"))
    a = run(prior_frame("a"), [], day(10), adjustments=adj).loc["a"]
    assert a["minutes"] == 10.0 and a["adjusted"]
    assert a["games"] == pytest.approx(10 * 0.8)


def test_zero_minutes_means_zero_dd():
    adj = pd.DataFrame({"return_date": [None], "minutes": [0.0]}, index=pd.Index(["a"], name="player_id"))
    a = run(prior_frame("a"), [], day(1), adjustments=adj).loc["a"]
    assert a["dd_rate"] == 0.0 and a["pts"] == 0.0


def test_adjusted_player_without_prior_or_games_is_projected():
    adj = pd.DataFrame({"return_date": [None], "minutes": [15.0]}, index=pd.Index(["s"], name="player_id"))
    s = run(prior_frame(), [], day(1), teams=pd.Series({"s": "1"}), adjustments=adj).loc["s"]
    assert s["minutes"] == 15.0 and s["pts"] == pytest.approx(0.2 * 15)
    assert s["games"] == pytest.approx(29 * 0.7)


def test_remaining_weeks_and_regular_season():
    weeks = pd.DataFrame({"season": [2027, 2027], "week_num": [1, 2],
                          "start_date": [date(2026, 10, 20), date(2026, 10, 27)],
                          "end_date": [date(2026, 10, 26), date(2026, 11, 2)]})
    assert ins.remaining_weeks(weeks, 2027, date(2026, 10, 26)) == 2
    assert ins.remaining_weeks(weeks, 2027, date(2026, 10, 27)) == 1
    assert ins.remaining_weeks(weeks, 2027, date(2026, 11, 3)) == 0
    sched = schedule()
    assert ins.in_regular_season(sched, 2027, OPEN) and ins.in_regular_season(sched, 2027, day(29))
    assert not ins.in_regular_season(sched, 2027, day(-1)) and not ins.in_regular_season(sched, 2027, day(30))
    assert not ins.in_regular_season(sched, 2028, OPEN)


def test_season_of():
    assert ins.season_of(date(2026, 10, 20)) == 2027
    assert ins.season_of(date(2027, 3, 1)) == 2027
    assert ins.season_of(date(2027, 7, 1)) == 2028
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_inseason.py -v`
Expected: FAIL（`ImportError: cannot import name 'inseason'`）

- [ ] **Step 3: 實作**

`analysis/inseason.py`：

```python
"""子專案 B：季中每日更新（spec docs/superpowers/specs/2026-10-03-inseason-update-design.md §4）。
凍結的季前 prior ＋ 本季逐場 → 剩餘賽季的每場預測與剩餘場數。"""
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from analysis.categories import STAT_COLUMNS
from analysis.projection import PCT_STATS, RATE_STATS, TARGET_PREFIX, position_group
from analysis.store import INSEASON_COLUMNS

ET = ZoneInfo("America/New_York")
SEASON_START_MONTH = 7


@dataclass(frozen=True)
class InseasonParams:
    lam: float
    minutes_m0: float
    minutes_half_life: float
    games_g0: float


def today_et() -> date:
    return datetime.now(ET).date()


def season_of(day: date) -> int:
    """季別為結束年份：7 月起算下一季。"""
    return day.year + (day.month >= SEASON_START_MONTH)


def in_regular_season(schedule: pd.DataFrame, season: int, as_of: date) -> bool:
    dates = schedule.loc[schedule["season"] == season, "game_date"]
    return len(dates) > 0 and dates.min() <= as_of <= dates.max()


def remaining_weeks(weeks: pd.DataFrame, season: int, as_of: date) -> int:
    """end_date >= as_of 的 fantasy 週數；當週沒打完也算一週。"""
    return int(((weeks["season"] == season) & (weeks["end_date"] >= as_of)).sum())


def blend(start, weight, made, exposure) -> np.ndarray:
    """(start·weight + made) / (weight + exposure)；分母為 0 時取 start（spec §4.1）。"""
    start, weight, made, exposure = (np.asarray(x, dtype=float) for x in (start, weight, made, exposure))
    den = weight + exposure
    num = np.where(weight > 0, start * weight, 0.0) + made
    return np.divide(num, den, out=start.copy(), where=den > 0)


def _minutes(played: pd.DataFrame, prior_minutes: pd.Series, m0: float, half_life: float) -> pd.Series:
    """prior 當作 m0 場虛擬比賽，本季每場權重 0.5^(由近到遠序號 / half_life)（spec §4.2）。"""
    p = played.sort_values(["player_id", "game_date", "event_id"], ascending=[True, False, False])
    w = 0.5 ** (p.groupby("player_id").cumcount() / half_life)
    idx = prior_minutes.index
    sw = w.groupby(p["player_id"]).sum().reindex(idx, fill_value=0.0)
    swm = (w * p["minutes"]).groupby(p["player_id"]).sum().reindex(idx, fill_value=0.0)
    weight = np.where(prior_minutes.notna(), m0, 0.0)
    return pd.Series(blend(prior_minutes.fillna(0.0), weight, swm, sw), index=idx)


def _team_games(played: pd.DataFrame, schedule: pd.DataFrame, teams: pd.Series, resume: pd.Series,
                as_of: date) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """每位球員：所屬球隊自 resume 起的剩餘賽程、加入該隊後球隊已賽場數、替該隊出賽場數（spec §4.3）。"""
    by_team = {t: np.sort(pd.to_datetime(g["game_date"]).to_numpy()) for t, g in schedule.groupby("team_id")}
    with_team = played[played["team_id"].to_numpy() == played["player_id"].map(teams).to_numpy()]
    first = pd.to_datetime(with_team.groupby("player_id")["game_date"].min())
    gp_team = with_team.groupby("player_id").size().reindex(teams.index, fill_value=0).to_numpy(dtype=float)
    cut = pd.Timestamp(as_of).to_datetime64()
    remaining, done = np.zeros(len(teams)), np.zeros(len(teams))
    for i, (pid, team) in enumerate(teams.items()):
        dates = by_team.get(team)
        if dates is None:
            continue
        remaining[i] = len(dates) - np.searchsorted(dates, pd.Timestamp(resume[pid]).to_datetime64())
        if pid in first.index:
            done[i] = np.searchsorted(dates, cut) - np.searchsorted(dates, first[pid].to_datetime64())
    return remaining, done, gp_team


def update_projection(prior: pd.DataFrame, season_games: pd.DataFrame, positions: pd.Series, schedule: pd.DataFrame,
                      fallback_teams: pd.Series, as_of: date, params: InseasonParams,
                      adjustments: pd.DataFrame | None = None) -> pd.DataFrame:
    adj = adjustments if adjustments is not None else pd.DataFrame(columns=["return_date", "minutes"])
    played = season_games[(pd.to_datetime(season_games["game_date"]) < pd.Timestamp(as_of)) & (season_games["minutes"] > 0)]
    value = prior.pivot(index="player_id", columns="key", values="value")
    strength = prior.pivot(index="player_id", columns="key", values="strength")
    known = [p for p in value.index if not p.startswith(TARGET_PREFIX)]
    index = pd.Index(sorted(set(known) | set(played["player_id"]) | set(adj.index)), name="player_id")
    pos = positions.reindex(index).fillna("")
    targets = [TARGET_PREFIX + position_group(p) for p in pos]

    def start(key: str) -> tuple[np.ndarray, np.ndarray]:
        own_v, own_s = value[key].reindex(index).to_numpy(), strength[key].reindex(index).to_numpy()
        has = ~np.isnan(own_v)
        return (np.where(has, own_v, value[key].reindex(targets).to_numpy()),
                np.where(has, own_s, strength[key].reindex(targets).to_numpy()))

    totals = played.groupby("player_id")[[*STAT_COLUMNS, "minutes"]].sum().reindex(index, fill_value=0)
    gp = played.groupby("player_id").size().reindex(index, fill_value=0)
    rates = {}
    for c in RATE_STATS:
        v, s = start(f"r_{c}")
        rates[c] = blend(v, params.lam * s, totals[c], totals["minutes"])
    for p, (mk, att) in PCT_STATS.items():
        v, s = start(f"p_{p}")
        rates[p] = blend(v, params.lam * s, totals[mk], totals[att])
    v, s = start("dd")
    dd_rate = blend(v, params.lam * s, totals["dd"], gp)

    prior_minutes = value.get("minutes", pd.Series(dtype=float)).reindex(index)
    minutes = _minutes(played, prior_minutes, params.minutes_m0, params.minutes_half_life)
    adjusted = pd.Series(False, index=index)
    resume = pd.Series([as_of] * len(index), index=index, dtype=object)
    for pid, row in adj.iterrows():
        if pd.notna(row["minutes"]):
            minutes[pid] = float(row["minutes"])
        return_date = row["return_date"]
        if return_date is not None and not pd.isna(return_date) and return_date > as_of:
            resume[pid] = return_date
        adjusted[pid] = True

    last_team = played.sort_values(["game_date", "event_id"]).groupby("player_id")["team_id"].last()
    teams = last_team.reindex(index).fillna(fallback_teams.reindex(index))
    remaining, done, gp_team = _team_games(played, schedule, teams, resume, as_of)
    avail_start, _ = start("avail")
    avail = np.clip(blend(avail_start, params.games_g0, gp_team, done), 0.0, 1.0)

    out = pd.DataFrame(index=index)
    out["position"] = pos
    out["minutes"] = minutes
    out["games"] = remaining * avail
    out["adjusted"] = adjusted
    out["fga"] = rates["fga"] * minutes
    out["fgm"] = out["fga"] * rates["fg"]
    out["fta"] = rates["fta"] * minutes
    out["ftm"] = out["fta"] * rates["ft"]
    out["tpa"] = rates["tpa"] * minutes
    out["tpm"] = out["tpa"] * rates["tp"]
    for c in ("pts", "reb", "ast", "stl", "blk", "tov"):
        out[c] = rates[c] * minutes
    out["dd_rate"] = np.where(minutes > 0, dd_rate, 0.0)
    out["games_played"] = gp
    return out.reset_index()[INSEASON_COLUMNS]
```

說明：
- `blend` 用 `np.where(weight > 0, start * weight, 0.0)` 是為了 λ 或 M₀ 為 0 而 `start` 為 NaN 時不產生 NaN。
- `value.get("minutes", ...)`：prior 只有目標列（沒有任何球員）時 pivot 不會有 `minutes` 欄。

- [ ] **Step 4: 同步 spec**

spec §4.3 第一個公式的分子「本季出賽場數」改為「本季替所屬球隊出賽場數」，並在「球隊已賽場數」一條後加一句：「分子與分母都只計所屬球隊，出賽率因此落在 0–1。」；「**所屬球隊**」一條補上「本季未出賽且沒有球隊者，剩餘場數為 0」。

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_inseason.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add analysis/inseason.py tests/test_analysis_inseason.py docs/superpowers/specs/2026-10-03-inseason-update-design.md
git commit -m "feat: compute in-season projection from frozen prior and season games"
```

---

### Task 6: `inseason.run`、`nba-analysis inseason`、`project` 寫入並凍結 prior

**Files:**
- Modify: `analysis/inseason.py`（新增 `RunResult`、`load_inseason_params`、`run`）
- Modify: `analysis/cli.py`
- Create: `projections/inseason_adjustments.csv`（只有表頭）
- Modify: `README.md`（分析引擎指令表、調整檔說明）
- Test: `tests/test_analysis_inseason_run.py`、`tests/test_analysis_cli.py`

**Interfaces:**
- Consumes: Task 1 `read_prior`、`write_prior`、`write_snapshot`、`params_hash`；Task 2 `project_with_prior`；Task 3 `load_schedule`、`load_fantasy_weeks`；Task 4 `load_inseason_adjustments`、`active_adjustments`；Task 5 全部
- Produces: `RunResult(written: bool, message: str, players: int)`（frozen dataclass）
- Produces: `load_inseason_params(path: Path) -> InseasonParams | None`（沒有 `inseason` 區塊回 None；格式錯誤 raise `ValueError("params.json is invalid: ...")`）
- Produces: `run(conn, season: int, as_of: date, params_path: Path, adjustments_path: Path) -> RunResult`
- Produces: `analysis.cli.INSEASON_ADJUSTMENTS_PATH`、`analysis.cli.PARAMS_PATH`（既有）供 Task 8 使用
- `params.json` 的 `inseason` 區塊鍵：`lambda`、`minutes_m0`、`minutes_half_life`、`games_g0`、`report`

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_inseason_run.py`：

```python
import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import inseason as ins
from analysis.projection import PRIOR_COLUMNS, PRIOR_KEYS, TARGET_GROUPS, TARGET_PREFIX
from analysis.store import write_prior
from tests.analysis_support import frame
from tests.support import truncate_projection

OPEN = date(2026, 10, 20)
N = 160
IDS = [f"{i:03d}" for i in range(N)]
BLOCK = {"lambda": 0.5, "minutes_m0": 5.0, "minutes_half_life": 10.0, "games_g0": 20.0, "report": "r.md"}


def _prior() -> pd.DataFrame:
    rows = [{"player_id": TARGET_PREFIX + g, "key": k, "value": 0.2, "strength": 50.0} for g in TARGET_GROUPS for k in PRIOR_KEYS]
    rows += [{"player_id": TARGET_PREFIX + g, "key": "avail", "value": 0.7, "strength": np.nan} for g in TARGET_GROUPS]
    for i, pid in enumerate(IDS):
        rows += [{"player_id": pid, "key": k, "value": 0.3 + i * 0.001, "strength": 100.0} for k in PRIOR_KEYS]
        rows += [{"player_id": pid, "key": "minutes", "value": 20.0 + i * 0.05, "strength": np.nan},
                 {"player_id": pid, "key": "avail", "value": 0.8, "strength": np.nan}]
    return pd.DataFrame(rows, columns=PRIOR_COLUMNS)


@pytest.fixture
def env(conn, tmp_path, monkeypatch):
    truncate_projection(conn)
    sched = pd.DataFrame([{"season": 2027, "game_date": OPEN + timedelta(days=i), "team_id": "1"} for i in range(60)])
    weeks = pd.DataFrame([{"season": 2027, "week_num": w + 1, "start_date": OPEN + timedelta(days=7 * w),
                           "end_date": OPEN + timedelta(days=7 * w + 6)} for w in range(9)])
    players = pd.DataFrame({"player_id": IDS, "display_name": IDS, "current_team_id": "1", "position": "G",
                            "on_current_roster": [True] * (N - 1) + [False]})
    monkeypatch.setattr(ins.wh, "load_schedule", lambda c: sched)
    monkeypatch.setattr(ins.wh, "load_fantasy_weeks", lambda c: weeks)
    monkeypatch.setattr(ins.wh, "load_games", lambda c: frame([]))
    monkeypatch.setattr(ins.wh, "load_players", lambda c: players)
    monkeypatch.setattr(ins.wh, "load_player_weeks", lambda c: pd.DataFrame(columns=["season"]))
    params = tmp_path / "params.json"
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z"}, "inseason": BLOCK}))
    return conn, params, tmp_path / "inseason_adjustments.csv"


def test_skips_outside_regular_season(env):
    conn, params, adj = env
    result = ins.run(conn, 2027, OPEN - timedelta(days=1), params, adj)
    assert not result.written and "outside the 2027 regular season" in result.message


def test_skips_without_prior(env):
    conn, params, adj = env
    result = ins.run(conn, 2027, OPEN, params, adj)
    assert not result.written and "nba-analysis project --season 2027" in result.message


def test_skips_without_inseason_params(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z"}}))
    result = ins.run(conn, 2027, OPEN, params, adj)
    assert not result.written and "backtest-inseason" in result.message


def test_writes_snapshot_for_roster_pool_and_overwrites_same_day(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    first = ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    assert first.written and first.players == N - 1
    count = conn.execute("SELECT count(*) FROM projection.inseason_projection WHERE as_of = %s", (OPEN + timedelta(days=3),)).fetchone()
    assert count == (N - 1,)
    assert conn.execute("SELECT count(*), sum(dollars) FROM projection.inseason_value").fetchone() == (N - 1, pytest.approx(2400))


def test_adjusted_off_roster_player_joins_pool(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    adj.write_text("season,player_id,from_date,return_date,minutes,reason,source\n2027,159,2026-10-21,,25,signed,news\n")
    result = ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    assert result.players == N
    row = conn.execute("SELECT minutes, adjusted FROM projection.inseason_projection WHERE player_id = '159'").fetchone()
    assert row == (25.0, True)


def test_load_inseason_params(tmp_path):
    path = tmp_path / "params.json"
    path.write_text(json.dumps({"inseason": BLOCK}))
    assert ins.load_inseason_params(path) == ins.InseasonParams(0.5, 5.0, 10.0, 20.0)
    path.write_text(json.dumps({"projection": {}}))
    assert ins.load_inseason_params(path) is None
    path.write_text(json.dumps({"inseason": {"lambda": 1}}))
    with pytest.raises(ValueError, match="params.json is invalid"):
        ins.load_inseason_params(path)
```

`tests/test_analysis_cli.py` 末尾加（檔頭 import 補上 `from datetime import date`、`from analysis.inseason import RunResult`、`from analysis.projection import PROJECTION_COLUMNS`、`from tests.analysis_support import frame`）：

```python
def _project_env(monkeypatch, conn, tmp_path, today):
    use_db(monkeypatch, conn, tmp_path)
    truncate_projection(conn)
    players = pd.DataFrame({"player_id": ["1"], "display_name": ["A"], "current_team_id": ["1"], "position": ["G"],
                            "on_current_roster": [True]})
    proj = pd.DataFrame([{c: 1.0 for c in PROJECTION_COLUMNS} | {"player_id": "1", "position": "G", "adjusted": False}])
    prior = pd.DataFrame([{"player_id": "1", "key": "minutes", "value": 30.0, "strength": None}])
    monkeypatch.setattr(cli.wh, "load_games", lambda c: frame([]))
    monkeypatch.setattr(cli.wh, "load_players", lambda c: players)
    monkeypatch.setattr(cli.wh, "load_openers", lambda c: {2027: date(2026, 10, 20)})
    monkeypatch.setattr(cli.wh, "load_bios", lambda c: pd.DataFrame({"player_id": ["1"], "birth_date": [date(2000, 1, 1)]}))
    monkeypatch.setattr(cli, "project_with_prior", lambda *a, **k: (proj, prior))
    monkeypatch.setattr(cli, "today_et", lambda: today)


def test_project_writes_prior_before_opener(monkeypatch, conn, tmp_path):
    _project_env(monkeypatch, conn, tmp_path, date(2026, 10, 10))
    for _ in range(2):
        result = runner.invoke(cli.app, ["project", "--season", "2027"])
        assert result.exit_code == 0, result.output
    assert conn.execute("SELECT count(*) FROM projection.player_prior WHERE season = 2027").fetchone() == (1,)


def test_project_refuses_to_overwrite_prior_after_opener(monkeypatch, conn, tmp_path):
    _project_env(monkeypatch, conn, tmp_path, date(2026, 10, 10))
    runner.invoke(cli.app, ["project", "--season", "2027"])
    monkeypatch.setattr(cli, "today_et", lambda: date(2026, 10, 20))
    result = runner.invoke(cli.app, ["project", "--season", "2027"])
    assert result.exit_code == 1
    assert "frozen" in result.output and "--force-prior" in result.output
    forced = runner.invoke(cli.app, ["project", "--season", "2027", "--force-prior"])
    assert forced.exit_code == 0, forced.output


def test_project_after_opener_writes_prior_when_none_exists(monkeypatch, conn, tmp_path):
    _project_env(monkeypatch, conn, tmp_path, date(2026, 11, 1))
    result = runner.invoke(cli.app, ["project", "--season", "2027"])
    assert result.exit_code == 0, result.output


def test_inseason_command(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    seen = {}

    def fake_run(c, season, as_of, params_path, adjustments_path):
        seen.update(season=season, as_of=as_of)
        return RunResult(True, "wrote 3 players", 3)

    monkeypatch.setattr(cli.inseason, "run", fake_run)
    result = runner.invoke(cli.app, ["inseason", "--season", "2027", "--as-of", "2026-11-05"])
    assert result.exit_code == 0 and "wrote 3 players" in result.output
    assert seen == {"season": 2027, "as_of": date(2026, 11, 5)}
    bad = runner.invoke(cli.app, ["inseason", "--season", "2027", "--as-of", "11/05"])
    assert bad.exit_code == 1 and "YYYY-MM-DD" in bad.output
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_inseason_run.py tests/test_analysis_cli.py -v`
Expected: FAIL（`AttributeError: module 'analysis.inseason' has no attribute 'run'` 等）

- [ ] **Step 3: `inseason.run`**

`analysis/inseason.py` 的 import 區改為：

```python
import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.categories import STAT_COLUMNS
from analysis.inseason_adjustments import active_adjustments, load_inseason_adjustments
from analysis.projection import PCT_STATS, RATE_STATS, TARGET_PREFIX, TRAIN_SEASONS, position_group, primary_positions
from analysis.store import INSEASON_COLUMNS, params_hash, read_prior, write_snapshot
from analysis.valuation import check_dollars, value_players, weekly_variance
```

檔尾新增：

```python
@dataclass(frozen=True)
class RunResult:
    written: bool
    message: str
    players: int = 0


def load_inseason_params(path: Path) -> InseasonParams | None:
    raw = json.loads(path.read_text())
    if "inseason" not in raw:
        return None
    block = raw["inseason"]
    try:
        return InseasonParams(float(block["lambda"]), float(block["minutes_m0"]),
                              float(block["minutes_half_life"]), float(block["games_g0"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"params.json is invalid: {type(exc).__name__}: {exc}") from exc


def run(conn, season: int, as_of: date, params_path: Path, adjustments_path: Path) -> RunResult:
    """產生 (season, as_of) 的快照（spec §3、§4.4、§7）；不該執行時回傳略過原因。"""
    schedule = wh.load_schedule(conn)
    schedule = schedule[schedule["season"] == season]
    if not in_regular_season(schedule, season, as_of):
        return RunResult(False, f"skipped: {as_of} is outside the {season} regular season")
    prior = read_prior(conn, season)
    if prior.empty:
        return RunResult(False, f"skipped: season {season} has no player_prior; run nba-analysis project --season {season} before the opener")
    params = load_inseason_params(params_path)
    if params is None:
        return RunResult(False, "skipped: params.json has no inseason block; run nba-analysis backtest-inseason")
    method = json.loads(params_path.read_text())["valuation"]["method"]

    games, players = wh.load_games(conn), wh.load_players(conn)
    adjustments = active_adjustments(load_inseason_adjustments(adjustments_path, set(players["player_id"])), season, as_of)
    history = games[pd.to_datetime(games["game_date"]) < pd.Timestamp(as_of)]
    proj = update_projection(prior, history[history["season"] == season], primary_positions(history), schedule,
                             players.set_index("player_id")["current_team_id"], as_of, params, adjustments)
    pool = set(players.loc[players["on_current_roster"].astype(bool), "player_id"]) | set(adjustments.index)
    proj = proj[proj["player_id"].isin(pool)].reset_index(drop=True)

    player_weeks = wh.load_player_weeks(conn)
    window = player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)]
    tau2 = weekly_variance(window) if method == "g" else None
    values = value_players(proj, remaining_weeks(wh.load_fantasy_weeks(conn), season, as_of), method, tau2)
    check_dollars(values)
    write_snapshot(conn, season, as_of, proj, values, params_hash(params_path, adjustments_path))
    return RunResult(True, f"wrote {len(proj)} players for season {season} as of {as_of}", len(proj))
```

- [ ] **Step 4: CLI**

`analysis/cli.py`：

(a) import 區：

```python
from analysis import data as wh
from analysis import inseason
from analysis.adjustments import AdjustmentError, load_adjustments
from analysis.backtest import SEEDS, run_backtest
from analysis.db import connect
from analysis.inseason import today_et
from analysis.inseason_adjustments import InseasonAdjustmentError
from analysis.projection import TRAIN_SEASONS, ProjectionParams, project_with_prior
from analysis.review import current_players, missing_bios, review_list
from analysis.store import params_hash, read_prior, read_projection, write_prior, write_projection, write_values
from analysis.valuation import check_dollars, value_players, weekly_variance
```

並在 `ADJUSTMENTS_PATH = ...` 下一行加 `INSEASON_ADJUSTMENTS_PATH = ROOT / "projections" / "inseason_adjustments.csv"`；`app = typer.Typer(... help=...)` 的 help 改為 `"NBA fantasy 分析引擎：季前初始分數與季中更新"`。

(b) `project_cmd` 改為：

```python
@app.command("project")
def project_cmd(season: int = typer.Option(..., help="目標季（結束年份）"),
                force_prior: bool = typer.Option(False, "--force-prior", help="開季後仍覆寫凍結的季前 prior")) -> None:
    """用 params.json ＋ adjustments.csv 算預測，寫入 projection.player_projection 與 player_prior。"""
    try:
        params, _ = load_params(PARAMS_PATH)
    except (FileNotFoundError, ValueError) as exc:
        _fail(str(exc))
    with connect() as conn:
        games, players = wh.load_games(conn), wh.load_players(conn)
        try:
            adjustments = load_adjustments(ADJUSTMENTS_PATH, set(players["player_id"]))
        except AdjustmentError as exc:
            _fail(str(exc))
        openers, bios = wh.load_openers(conn), wh.load_bios(conn)
        _require_season(openers, season, "regular-season schedule")
        if not force_prior and today_et() >= openers[season] and not read_prior(conn, season).empty:
            _fail(f"season {season} started on {openers[season]}; player_prior is frozen. Use --force-prior to overwrite it")
        everyone, prior = project_with_prior(games, bios, openers[season], season, params, adjustments)
        proj = current_players(everyone, players, adjustments, season)
        phash = params_hash(PARAMS_PATH, ADJUSTMENTS_PATH)
        write_projection(conn, season, proj, phash)
        write_prior(conn, season, prior, phash)
    ...（其餘輸出不變）
```

(c) 新指令（放在 `value` 之後）：

```python
@app.command("inseason")
def inseason_cmd(season: int = typer.Option(..., help="目標季（結束年份）"),
                 as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD；預設今天（美東）")) -> None:
    """產生季中快照：剩餘賽季預測與估值，寫入 projection.inseason_projection／inseason_value。"""
    try:
        day = datetime.strptime(as_of, "%Y-%m-%d").date() if as_of else today_et()
    except ValueError:
        _fail(f"--as-of must be YYYY-MM-DD, got {as_of!r}")
    with connect() as conn:
        try:
            result = inseason.run(conn, season, day, PARAMS_PATH, INSEASON_ADJUSTMENTS_PATH)
        except (InseasonAdjustmentError, ValueError) as exc:
            _fail(str(exc))
    typer.echo(result.message)
```

（`from datetime import date` 改為 `from datetime import date, datetime`。）

- [ ] **Step 5: 調整檔與 README**

`projections/inseason_adjustments.csv`：

```
season,player_id,from_date,return_date,minutes,reason,source
```

README「分析引擎」段落：標題改為「## 分析引擎：季前初始分數與季中更新」，在設計文件那行下加 `、docs/superpowers/specs/2026-10-03-inseason-update-design.md`；指令表 `project` 列改為「用 `params.json` ＋ `projections/adjustments.csv` 算預測，並寫入凍結的季前 prior（開季後需 `--force-prior` 才會覆寫）」，新增一列：

```
| `venv/bin/nba-analysis inseason --season 2027 [--as-of YYYY-MM-DD]` | 產生當日（或指定日）季中快照：剩餘賽季預測與估值。`nba update` 會自動執行 |
```

調整檔說明段落後加：

```
季中調整寫在 `projections/inseason_adjustments.csv`：`from_date` 起生效；傷兵填 `return_date`（復出日前的賽程不計入剩餘場數），角色改變填 `minutes`。每列都要填 `reason` 與 `source`。同一球員以生效日最新的一列為準。
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_inseason_run.py tests/test_analysis_cli.py tests/test_analysis_inseason.py -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add analysis/inseason.py analysis/cli.py projections/inseason_adjustments.csv README.md tests/test_analysis_inseason_run.py tests/test_analysis_cli.py
git commit -m "feat: add in-season snapshot run, inseason command, and prior freezing in project"
```

---

### Task 7: 季中更新回測

**Files:**
- Create: `analysis/backtest_inseason.py`
- Modify: `analysis/backtest.py`（`per_game_errors` 加 `min_minutes` 參數）
- Modify: `analysis/cli.py`（`backtest-inseason` 指令）
- Modify: `README.md`（指令表）
- Test: `tests/test_analysis_backtest_inseason.py`

**Interfaces:**
- Consumes: Task 2 `project_with_prior`；Task 3 loaders；Task 5 `InseasonParams`、`update_projection`；`analysis.backtest.per_game_errors`、`_table`、`BACKTEST_TARGETS`
- Produces:
  - `per_game_errors(proj, games, target_season, min_minutes: float = EVAL_MINUTES)`（既有呼叫不變）
  - `checkpoints(weeks, season) -> list[date]`：第 2 週到倒數第 4 週的週一（`start_date`）
  - `Fold`（dataclass：`season, as_of, prior, season_games, positions, schedule, fallback, ros`）、`build_folds(games, bios, openers, weeks, schedule, params: ProjectionParams, targets) -> list[Fold]`
  - `minutes_error(proj, ros) -> float`、`remaining_games_error(proj, ros) -> float`
  - `evaluate(folds, params: InseasonParams) -> pd.DataFrame`（每個 fold 一列：`season, as_of, rates, minutes, games`）
  - `run_backtest_inseason(conn, report_dir: Path, params_path: Path, run_date: date, targets=BACKTEST_TARGETS) -> tuple[dict, bool, Path]`：回傳 (`inseason` 區塊, 是否通過, 報告路徑)；只有通過時才寫入 `params.json`

選參順序（spec §6「各自以平均誤差最小者勝出」的具體化）：先以上場時間誤差選 (M₀, h)，再固定該組以效率誤差選 λ（每場產出 = 效率 × 上場時間，因此效率誤差依賴上場時間），剩餘場數誤差選 G₀ 與另兩組無關。共 9 + 4 + 3 = 16 次 `evaluate`。基準：只用季前 `InseasonParams(1e9, 1e9, h*, 1e9)`；只用本季 `InseasonParams(0, 0, h*, 0)`。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_backtest_inseason.py`：

```python
import json
from datetime import date, timedelta

import pandas as pd
import pytest

from analysis import backtest_inseason as bi
from analysis.inseason import InseasonParams
from analysis.projection import ProjectionParams
from tests.analysis_support import frame, game

OPEN = date(2025, 10, 21)
PARAMS = ProjectionParams(decay=0.5, shrink_target="league", minutes_basis="season", age_adjust=False)


def weeks(n=6):
    return pd.DataFrame([{"season": 2026, "week_num": w + 1, "start_date": OPEN + timedelta(days=7 * w),
                          "end_date": OPEN + timedelta(days=7 * w + 6)} for w in range(n)])


def test_checkpoints_skip_first_and_last_three_weeks():
    assert bi.checkpoints(weeks(6), 2026) == [OPEN + timedelta(days=7), OPEN + timedelta(days=14)]


def test_minutes_and_games_errors_by_hand():
    ros = frame([game("a", OPEN, 2026, minutes=30)] * 5 + [game("a", OPEN, 2026, minutes=40)] * 5
                + [game("b", OPEN, 2026, minutes=10)])
    proj = pd.DataFrame({"player_id": ["a", "b"], "minutes": [30.0, 10.0], "games": [8.0, 1.0]})
    assert bi.minutes_error(proj, ros) == pytest.approx(5.0)  # a：實際平均 35，b 不足 200 分鐘
    assert bi.remaining_games_error(proj, ros) == pytest.approx(2.0)


def _synthetic():
    rows = []
    for i in range(30):
        d = date(2024, 11, 1) + timedelta(days=i)
        for pid, mins, pts in (("a", 30, 20), ("b", 25, 12), ("c", 15, 6)):
            rows.append(game(pid, d, 2025, minutes=mins, pts=pts, fga=10, fgm=5, fta=4, ftm=3, tpa=3, tpm=1, reb=5, ast=3))
    for i in range(42):
        d = OPEN + timedelta(days=i)
        for pid, mins, pts in (("a", 32, 24), ("b", 20, 8), ("c", 18, 9)):
            rows.append(game(pid, d, 2026, minutes=mins, pts=pts, fga=11, fgm=5, fta=3, ftm=2, tpa=4, tpm=2, reb=6, ast=2))
    sched = pd.DataFrame([{"season": 2026, "game_date": OPEN + timedelta(days=i), "team_id": "1"} for i in range(42)])
    return frame(rows), sched


def test_folds_and_evaluate_run_on_synthetic_season():
    games, sched = _synthetic()
    folds = bi.build_folds(games, pd.DataFrame(columns=["player_id", "birth_date"]), {2026: OPEN}, weeks(), sched, PARAMS, (2026,))
    assert [f.as_of for f in folds] == bi.checkpoints(weeks(), 2026)
    result = bi.evaluate(folds, InseasonParams(0.5, 5.0, 10.0, 20.0))
    assert list(result.columns) == ["season", "as_of", "rates", "minutes", "games"]
    assert len(result) == 2 and result[["rates", "minutes", "games"]].notna().all().all()


def _fake_evaluate(passing: bool):
    def evaluate(folds, p: InseasonParams) -> pd.DataFrame:
        rates = abs(p.lam - 0.25) + 1 if passing else p.lam + 1
        minutes = abs(p.minutes_m0 - 5) + abs(p.minutes_half_life - 10) + 1
        games = abs(p.games_g0 - 20) + 1
        return pd.DataFrame([{"season": 2026, "as_of": OPEN, "rates": rates, "minutes": minutes, "games": games}])
    return evaluate


@pytest.mark.parametrize("passing", [True, False])
def test_run_backtest_writes_params_only_when_passing(monkeypatch, tmp_path, passing):
    params_path = tmp_path / "projections" / "params.json"
    params_path.parent.mkdir()
    params_path.write_text(json.dumps({"projection": {"decay": 0.5, "shrink_target": "league", "minutes_basis": "season",
                                                      "age_adjust": False, "games_k": 41.0}, "valuation": {"method": "g"}}))
    for name in ("load_games", "load_bios", "load_fantasy_weeks", "load_schedule"):
        monkeypatch.setattr(bi.wh, name, lambda c: pd.DataFrame())
    monkeypatch.setattr(bi.wh, "load_openers", lambda c: {2026: OPEN})
    monkeypatch.setattr(bi, "build_folds", lambda *a, **k: [])
    monkeypatch.setattr(bi, "evaluate", _fake_evaluate(passing))
    block, passed, report = bi.run_backtest_inseason(None, tmp_path / "docs" / "backtests", params_path, date(2026, 10, 4), (2026,))
    assert passed is passing
    assert (block["lambda"], block["minutes_m0"], block["minutes_half_life"], block["games_g0"]) == ((0.25 if passing else 0.1), 5.0, 10.0, 20.0)
    assert report.exists() and "只用季前" in report.read_text()
    saved = json.loads(params_path.read_text())
    assert ("inseason" in saved) is passing
    assert saved["valuation"] == {"method": "g"}
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_backtest_inseason.py -v`
Expected: FAIL（`ImportError: cannot import name 'backtest_inseason'`）

- [ ] **Step 3: `per_game_errors` 加參數**

`analysis/backtest.py`：

```python
def per_game_errors(proj: pd.DataFrame, games: pd.DataFrame, target_season: int,
                    min_minutes: float = EVAL_MINUTES) -> dict[str, float]:
```

並把函式內 `(tot["minutes"] >= EVAL_MINUTES)` 改為 `(tot["minutes"] >= min_minutes)`。

- [ ] **Step 4: 實作回測模組**

`analysis/backtest_inseason.py`：

```python
"""季中更新回測（spec docs/superpowers/specs/2026-10-03-inseason-update-design.md §6）。"""
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.backtest import BACKTEST_TARGETS, _table, per_game_errors
from analysis.inseason import InseasonParams, update_projection
from analysis.projection import ProjectionParams, primary_positions, project_with_prior

LAMBDAS = (0.1, 0.25, 0.5, 1.0)
MINUTES_M0S = (2.0, 5.0, 10.0)
HALF_LIVES = (5.0, 10.0, 20.0)
GAMES_G0S = (10.0, 20.0, 41.0)
ROS_MIN_MINUTES = 200
FIRST_WEEK = 2
LAST_WEEKS_EXCLUDED = 3
PRIOR_ONLY = 1e9
FILLER = InseasonParams(0.5, 5.0, 10.0, 20.0)
METRICS = ("rates", "minutes", "games")


@dataclass(frozen=True)
class Fold:
    season: int
    as_of: date
    prior: pd.DataFrame
    season_games: pd.DataFrame
    positions: pd.Series
    schedule: pd.DataFrame
    fallback: pd.Series
    ros: pd.DataFrame


def checkpoints(weeks: pd.DataFrame, season: int) -> list[date]:
    w = weeks[weeks["season"] == season].sort_values("week_num")
    return list(w["start_date"].iloc[FIRST_WEEK - 1 : len(w) - LAST_WEEKS_EXCLUDED])


def build_folds(games, bios, openers, weeks, schedule, params: ProjectionParams, targets) -> list[Fold]:
    folds = []
    dates = pd.to_datetime(games["game_date"])
    for t in targets:
        _, prior = project_with_prior(games, bios, openers[t], t, params)
        prev = games[games["season"] == t - 1].sort_values(["game_date", "event_id"])
        fallback = prev.groupby("player_id")["team_id"].last()
        season_schedule = schedule[schedule["season"] == t]
        for as_of in checkpoints(weeks, t):
            history = games[dates < pd.Timestamp(as_of)]
            folds.append(Fold(t, as_of, prior, history[history["season"] == t], primary_positions(history),
                              season_schedule, fallback, games[(games["season"] == t) & (dates >= pd.Timestamp(as_of))]))
    return folds


def _ros_played(ros: pd.DataFrame) -> pd.DataFrame:
    played = ros[ros["minutes"] > 0]
    stats = played.groupby("player_id")["minutes"].agg(["sum", "size", "mean"])
    return stats[stats["sum"] >= ROS_MIN_MINUTES]


def minutes_error(proj: pd.DataFrame, ros: pd.DataFrame) -> float:
    """預測每場上場時間 vs as_of 之後實際平均，以剩餘出賽場數加權的 RMSE。"""
    stats = _ros_played(ros)
    pred = proj.set_index("player_id")["minutes"].reindex(stats.index)
    ok = pred.notna()
    w = stats.loc[ok, "size"]
    return float(np.sqrt((w * (pred[ok] - stats.loc[ok, "mean"]) ** 2).sum() / w.sum()))


def remaining_games_error(proj: pd.DataFrame, ros: pd.DataFrame) -> float:
    stats = _ros_played(ros)
    pred = proj.set_index("player_id")["games"].reindex(stats.index)
    ok = pred.notna()
    return float(np.sqrt(((pred[ok] - stats.loc[ok, "size"]) ** 2).mean()))


def evaluate(folds: list[Fold], params: InseasonParams) -> pd.DataFrame:
    rows = []
    for f in folds:
        proj = update_projection(f.prior, f.season_games, f.positions, f.schedule, f.fallback, f.as_of, params)
        rows.append({"season": f.season, "as_of": f.as_of,
                     "rates": per_game_errors(proj, f.ros, f.season, ROS_MIN_MINUTES)["mean"],
                     "minutes": minutes_error(proj, f.ros), "games": remaining_games_error(proj, f.ros)})
    return pd.DataFrame(rows, columns=["season", "as_of", *METRICS])


def _search(folds, candidates: list[tuple[dict, InseasonParams]], metric: str) -> tuple[pd.DataFrame, InseasonParams]:
    rows, best, best_score = [], None, np.inf
    for label, params in candidates:
        score = float(evaluate(folds, params)[metric].mean())
        rows.append(label | {metric: score})
        if score < best_score:
            best, best_score = params, score
    return pd.DataFrame(rows), best


def render_report(*, stages: dict[str, pd.DataFrame], summary: pd.DataFrame, detail: pd.DataFrame,
                  verdict: dict[str, bool], block: dict, targets) -> str:
    return "\n\n".join([
        "# 季中更新回測報告",
        "依 spec `docs/superpowers/specs/2026-10-03-inseason-update-design.md` §6 產生。",
        f"- 回測季別：{list(targets)}；時間點：每季第 {FIRST_WEEK} 週到倒數第 {LAST_WEEKS_EXCLUDED + 1} 週的週一",
        f"- 評估對象：時間點之後實際出賽 ≥ {ROS_MIN_MINUTES} 分鐘的球員",
        "## 上場時間（M₀ × 半衰期 h；加權 RMSE，分鐘）",
        _table(stages["minutes"]),
        "## 效率（λ；標準化 RMSE 11 類平均，固定上述最佳上場時間參數）",
        _table(stages["rates"]),
        "## 剩餘場數（G₀；RMSE，場）",
        _table(stages["games"]),
        "## 與基準比較（所有時間點平均，越低越好）",
        _table(summary),
        "## 是否同時優於兩個基準",
        "\n".join(f"- {m}：{'是' if ok else '否'}" for m, ok in verdict.items()),
        "## 各時間點",
        _table(detail),
        "## 參數（通過時寫入 projections/params.json 的 inseason 區塊）",
        "```json\n" + json.dumps(block, indent=2, ensure_ascii=False, sort_keys=True) + "\n```",
    ]) + "\n"


def run_backtest_inseason(conn, report_dir: Path, params_path: Path, run_date: date,
                          targets=BACKTEST_TARGETS) -> tuple[dict, bool, Path]:
    raw = json.loads(params_path.read_text())
    games, bios, openers = wh.load_games(conn), wh.load_bios(conn), wh.load_openers(conn)
    missing = [t for t in targets if t not in openers]
    if missing:
        raise ValueError(f"回測目標季 {missing} 不在 openers 中")
    folds = build_folds(games, bios, openers, wh.load_fantasy_weeks(conn), wh.load_schedule(conn),
                        ProjectionParams(**raw["projection"]), targets)

    minutes_grid, best_m = _search(folds, [
        ({"minutes_m0": m0, "minutes_half_life": h}, InseasonParams(FILLER.lam, m0, h, FILLER.games_g0))
        for m0 in MINUTES_M0S for h in HALF_LIVES], "minutes")
    rates_grid, best_r = _search(folds, [
        ({"lambda": lam}, InseasonParams(lam, best_m.minutes_m0, best_m.minutes_half_life, FILLER.games_g0))
        for lam in LAMBDAS], "rates")
    games_grid, best_g = _search(folds, [
        ({"games_g0": g0}, InseasonParams(FILLER.lam, FILLER.minutes_m0, FILLER.minutes_half_life, g0))
        for g0 in GAMES_G0S], "games")
    chosen = InseasonParams(best_r.lam, best_m.minutes_m0, best_m.minutes_half_life, best_g.games_g0)

    runs = {
        "B（選定）": evaluate(folds, chosen),
        "只用季前": evaluate(folds, InseasonParams(PRIOR_ONLY, PRIOR_ONLY, chosen.minutes_half_life, PRIOR_ONLY)),
        "只用本季": evaluate(folds, InseasonParams(0.0, 0.0, chosen.minutes_half_life, 0.0)),
    }
    means = {name: df[list(METRICS)].mean() for name, df in runs.items()}
    summary = pd.DataFrame([{"方法": name, **{m: float(v[m]) for m in METRICS}} for name, v in means.items()])
    verdict = {m: bool(means["B（選定）"][m] < means["只用季前"][m] and means["B（選定）"][m] < means["只用本季"][m])
               for m in METRICS}
    detail = runs["B（選定）"][["season", "as_of"]].astype(str)
    for name, df in runs.items():
        for m in METRICS:
            detail[f"{m}｜{name}"] = df[m].to_numpy()

    report_path = report_dir / f"{run_date.isoformat()}-inseason-backtest.md"
    block = {"lambda": chosen.lam, "minutes_m0": chosen.minutes_m0, "minutes_half_life": chosen.minutes_half_life,
             "games_g0": chosen.games_g0, "report": str(report_path.relative_to(params_path.parent.parent))}
    passed = all(verdict.values())
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(stages={"minutes": minutes_grid, "rates": rates_grid, "games": games_grid},
                                         summary=summary, detail=detail, verdict=verdict, block=block, targets=targets))
    if passed:
        params_path.write_text(json.dumps(raw | {"inseason": block}, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    return block, passed, report_path
```

注意：`detail` 的 `season`、`as_of` 轉成字串，避免 `_table` 把整數或日期當 float 格式化。

- [ ] **Step 5: CLI 指令與 README**

`analysis/cli.py` import 加 `from analysis.backtest_inseason import run_backtest_inseason`，在 `backtest` 指令後新增：

```python
@app.command("backtest-inseason")
def backtest_inseason_cmd() -> None:
    """季中更新回測：寫 docs/backtests/ 報告；同時優於兩個基準時才更新 params.json 的 inseason 區塊。"""
    if not PARAMS_PATH.exists():
        _fail(f"{PARAMS_PATH} 不存在，請先執行 nba-analysis backtest")
    with connect() as conn:
        block, passed, report = run_backtest_inseason(conn, BACKTEST_DIR, PARAMS_PATH, date.today())
    typer.echo(json.dumps(block, indent=2, ensure_ascii=False))
    if not passed:
        _fail(f"季中更新未同時優於「只用季前」與「只用本季」，params.json 未更新；見 {report}")
    typer.echo(f"params.json 已更新 inseason 區塊；報告 → {report}")
```

README 指令表在 `backtest` 列後加：

```
| `venv/bin/nba-analysis backtest-inseason` | 季中更新回測，寫 `docs/backtests/` 報告；同時優於兩個基準時才寫入 `params.json` 的 `inseason` 區塊（兩者都 commit） |
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_backtest_inseason.py tests/test_analysis_backtest_layer1.py tests/test_analysis_cli.py -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add analysis/backtest_inseason.py analysis/backtest.py analysis/cli.py README.md tests/test_analysis_backtest_inseason.py
git commit -m "feat: add in-season backtest with baselines and params selection"
```

---

### Task 8: `nba update` 自動產生快照

**Files:**
- Modify: `ingest/cli.py`
- Modify: `README.md`（`nba update` 說明）、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`（狀態）
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `analysis.inseason.run`、`RunResult`、`season_of`（Task 5、6）；`analysis.cli.PARAMS_PATH`、`INSEASON_ADJUSTMENTS_PATH`（Task 6）
- Produces: `_run(command, args, job, backup, after_dbt=None)`；`after_dbt(conn, stats) -> bool`（True 表示失敗）只在 dbt seed／run／test 都成功時呼叫

- [ ] **Step 1: 寫失敗的測試**

`tests/test_cli.py`：import 區加 `from analysis.inseason import RunResult`；`env` fixture 在 `return calls` 前加：

```python
    calls["inseason"] = []

    def fake_inseason(conn, season, as_of, params_path, adjustments_path):
        calls["inseason"].append((season, as_of))
        if calls.get("inseason_raise"):
            raise calls["inseason_raise"]
        return calls.get("inseason_result", RunResult(False, "skipped: test", 0))

    monkeypatch.setattr(cli.analysis_inseason, "run", fake_inseason)
```

檔尾加：

```python
def test_update_writes_inseason_snapshot(env, conn, monkeypatch):
    env["inseason_result"] = RunResult(True, "wrote 3 players for season 2027 as of 2026-11-05", 3)
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats({"espn_news": 1}, []))
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0, result.output
    assert last_run(conn)[2:4] == ("success", {"espn_news": 1, "inseason_projection": 3})
    assert "wrote 3 players" in result.output
    assert len(env["inseason"]) == 1


def test_update_skipped_inseason_is_success(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 0
    assert "inseason: skipped: test" in result.output
    assert last_run(conn)[2] == "success"


def test_update_inseason_failure_is_partial_and_still_backs_up(env, conn, monkeypatch):
    env["inseason_raise"] = RuntimeError("boom")
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    result = runner.invoke(cli.app, ["update"])
    assert result.exit_code == 1
    status, errors = last_run(conn)[2], last_run(conn)[4]
    assert status == "partial"
    assert errors[0]["table"] == "inseason" and "boom" in errors[0]["error"]
    assert env["backup"] == 1


def test_update_skips_inseason_when_dbt_test_fails(env, conn, monkeypatch):
    env["dbt_fail"] = {"test": 1}
    monkeypatch.setattr(pipeline, "update", lambda c, client, today: RunStats())
    runner.invoke(cli.app, ["update"])
    assert env["inseason"] == []


def test_backfill_does_not_run_inseason(env, conn, monkeypatch):
    monkeypatch.setattr(pipeline, "backfill", lambda c, client, season: RunStats())
    runner.invoke(cli.app, ["backfill", "--season", "2026"])
    assert env["inseason"] == []
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_cli.py -v`
Expected: FAIL（`AttributeError: module 'ingest.cli' has no attribute 'analysis_inseason'`）

- [ ] **Step 3: 實作**

`ingest/cli.py`：

(a) import 區加：

```python
from datetime import date

from analysis import inseason as analysis_inseason
from analysis.cli import INSEASON_ADJUSTMENTS_PATH, PARAMS_PATH
```

(b) `update` 改為：

```python
@app.command()
def update() -> None:
    """每日更新：賽程、summary、名單、傷病、新聞 → dbt → 季中快照 → 備份。"""
    today = pipeline.today_et()
    code = _run("update", {"today": today.isoformat()}, lambda conn, client: pipeline.update(conn, client, today),
                backup=True, after_dbt=lambda conn, stats: _update_inseason(conn, stats, today))
    raise typer.Exit(code)
```

(c) `_run` 簽名加 `after_dbt: Callable[[psycopg.Connection, RunStats], bool] | None = None`，把

```python
                if _dbt_failed("test", stats):
                    status = "failed"
```

改為

```python
                if _dbt_failed("test", stats):
                    status = "failed"
                elif after_dbt is not None and after_dbt(conn, stats) and status == "success":
                    status = "partial"
```

(d) 新增：

```python
def _update_inseason(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """dbt 後產生季中快照（analysis spec 2026-10-03-inseason-update-design §8）。回傳是否失敗；失敗不阻擋備份。"""
    try:
        result = analysis_inseason.run(conn, analysis_inseason.season_of(today), today, PARAMS_PATH, INSEASON_ADJUSTMENTS_PATH)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        stats.errors.append({"table": "inseason", "key": today.isoformat(), "url": None, "error": repr(exc)})
        return True
    typer.echo(f"inseason: {result.message}")
    if result.written:
        stats.counts["inseason_projection"] = result.players
    return False
```

- [ ] **Step 4: 文件**

- README 指令表 `nba update` 列改為：「每日更新：賽程、summary、名單、傷病、新聞 → dbt → 季中快照（例行賽期間）→ 備份」。
- spec `2026-10-03-inseason-update-design.md` 第 4 行 `狀態：待審閱` 改為 `狀態：已實作`；§8 第一點補上「只在 dbt seed、run、test 都成功時執行」。

- [ ] **Step 5: 跑全部測試**

Run: `venv/bin/pytest -q`
Expected: 全部 PASS

- [ ] **Step 6: Commit**

```bash
git add ingest/cli.py README.md docs/superpowers/specs/2026-10-03-inseason-update-design.md tests/test_cli.py
git commit -m "feat: generate in-season snapshot after dbt in nba update"
```

---

### Task 9: 對開發資料庫實際執行（controller 執行，不派 subagent）

會寫入開發資料庫（新增表、`player_prior`），且回測結果決定能否往下。

- [ ] **Step 1: migration 與 dbt**

Run: `venv/bin/nba db up` → Expected：升到 0004，沒有錯誤。
Run: `cd warehouse && ../venv/bin/dbt build` 依專案既有方式（`ingest/dbt.py` 的 `run_dbt("build")`）→ Expected：`fct_team_game` 建立、所有測試通過。

- [ ] **Step 2: 真實回測**

Run: `venv/bin/nba-analysis backtest-inseason`
Expected：產生 `docs/backtests/2026-10-0X-inseason-backtest.md`。
- 通過：`params.json` 出現 `inseason` 區塊 → commit 報告與 `params.json`（`docs: add in-season backtest report and params`）。
- 未通過：**停下**，把報告的比較表與各時間點結果給使用者，由使用者決定（spec §1.1）。

- [ ] **Step 3: 寫入 2027 季 prior**

Run: `venv/bin/nba-analysis project --season 2027` → Expected：與先前相同的球員數，並寫入 `player_prior`。
檢查：`SELECT count(DISTINCT player_id), count(*) FROM projection.player_prior WHERE season = 2027` → 球員數 ≥ 投影球員數＋4 個目標列。

- [ ] **Step 4: 試跑（季前，應略過）**

Run: `venv/bin/nba-analysis inseason --season 2027` → Expected：`skipped: 2026-10-0X is outside the 2027 regular season`。
