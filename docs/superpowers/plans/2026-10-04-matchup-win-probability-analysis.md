# 對戰頁改以「本週勝率」呈現（analysis 端）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `nba-analysis matchup` 改以本週勝率 W（贏下本週對戰的機率）為每日先發與 streaming 的目標，W 寫入新欄位 `projection.matchup_team.win_prob_week`、`matchup_stream.delta` 改存 ΔW，終端機摘要改顯示「本週勝率 xx%（領先 a · 拉鋸 b · 落後 c）」；`nba-analysis backtest-matchup` 加一節本週勝率校準，明顯偏差時結束碼 1、`params.json` 不動。

**Architecture:** `analysis/matchup.py` 新增 `week_win_prob`：把 11 類勝率當作獨立 Bernoulli，以 Poisson-binomial 逐類卷積精確算 P(贏的類別數 ≥ 6)。`analysis/weekly.py` 新增 `objective(probs) -> (W, E)`，以 tuple 比較實現「W 優先、W 相同時比 E」，`recommend`（經 `lineup.trim`）與 `streams`（p*、基準 B、粗篩）全部改用它；ΔW ＝ W(簽 f 丟 p*) − B，B 的結構（不動 vs 只丟任一人）與現行 option (c) 相同。migration `0008` 只加一欄。`analysis/backtest_matchup.py` 讓 `league_samples` 保留「每組配對 × 11 類」的形狀，k 照舊以類別層級選出，另以 k* 算每組配對的 W 與該週實際勝負比對。

**Tech Stack:** Python 3.12、pandas 3、numpy、scipy（`scipy.stats.norm`，已是依賴）、psycopg 3、Alembic、Typer、pytest（PostgreSQL `nba_test`）。

**Spec:** `docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md`（本計畫實作 §3 與 §6 的「本週勝率」「先發」「Streaming」「校準」四列；§4 API、§5 網頁在另外兩個 repo）。它修訂 `docs/superpowers/specs/2026-10-04-weekly-matchup-design.md`（D；現行程式依 `docs/superpowers/plans/2026-10-04-weekly-matchup-analysis.md` 實作）。

## Global Constraints

- 從 `main` 開 branch `feat/matchup-win-probability` 實作（spec 範圍：依序 analysis → API → web）。
- 一律用 `venv/bin/pytest`、`venv/bin/python`；不新增任何依賴套件（`pyproject.toml` 不動）。環境是 pandas 3：字串欄位的 `None` 會變成 `NaN`，判斷缺值一律用 `pd.notna`。
- 測試共用 `nba_test` 資料庫：**同一時間只能有一個 pytest 在跑**。
- 不讀取、不印出 `.env` 的內容。
- 實作者不執行 `nba`／`nba-analysis` 指令、不碰開發用資料庫；實際重跑校準與 dev DB 的 `nba db up` 見文末「交付後」。
- `analysis` 不 import `ingest`。
- 本週勝率（spec §3.1）：W ＝ P(贏的類別數 ≥ 6)，11 類勝率 p₁…p₁₁ 視為獨立 Bernoulli（勝率 0.5 的已定平手類別也照此處理），Poisson-binomial 逐類卷積精確計算；對手的本週勝率 ＝ 1 − W（API 端處理，analysis 不另存）。
- 目標函數（spec §3.2）：一律比較 `(W, E)` tuple——W 較高者勝，W 相同時 E 較高者勝；E ＝ 11 類勝率總和（照舊）。
- Streaming（spec §3.2）：p* ＝ 使 `(W, E)` 最大的可丟球員；B ＝ max(W 不動, max_p W(只丟 p))（達成 B 的陣容同樣以 `(W, E)` 選出）；ΔW ＝ W(簽 f 丟 p*) − B；只列 ΔW > 0 的前 10 名（已決定：ΔW ≥ 0.001，使用者 2026-10-04），依 ΔW 由大到小；粗篩前 30 名改依簽 f 後的最佳 `(W, E)`；剩 0 場的自由球員排除規則不變；改善／變差最多的類別 ＝ 簽人後陣容與達成 B 的陣容之間各類勝率的變化（定義同 D）。
- 類別分組（spec §2）：勝率 > 0.55「領先」；0.45 ≤ 勝率 ≤ 0.55「拉鋸」（含兩端）；< 0.45「落後」。取代「穩贏／必輸／關鍵」，舊的 `weekly.label` 刪除。
- 資料表（spec §3.3，migration `0008`，最終定案）：
  - `projection.matchup_team` 新增 `win_prob_week double precision`，可為 NULL：對手未定時為 NULL；`0008` 之前寫入的舊列也是 NULL。
  - `projection.matchup_stream.delta` 改存 ΔW（0–1 的機率差，例如 `0.032`），欄位名稱與型別不變。
  - `projection.matchup_team.expected_wins` 照舊寫入。其他欄位、表、約束都不變。
- 終端機（spec §3.5）：我隊摘要第一行 `<我隊> vs <對手>：本週勝率 57%（領先 5 · 拉鋸 4 · 落後 2）`（W 取整數百分比）；類別表最後一欄改為「分組」；streaming 每列 `本週勝率 +3.2%`（ΔW × 100，一位小數）。
- `RunResult.message` 格式改為：`wrote matchup for season <季> week <週> (<起> – <訖>) from <來源>: <我隊> vs <對手> W = <xx%>`；對手未定時結尾仍為 `: <我隊> has no opponent`。
- 校準（spec §3.4）：k 只依類別層級選出（不變）。本週勝率的「明顯偏差」：任一檢查點（所有季池化、k ＝ k*）的 10 分位表中有分位樣本 ≥ 500 且差距 > 0.10，或 Brier 不優於一律 0.5 的基準。**類別層級與本週勝率都通過時才寫 `params.json`**；任一未通過：報告寫明、`params.json` 不動、指令結束碼 1。
- 本週勝率的放寬係數（spec §3.1a、§3.4，Task 6）：W 的各類勝率改用 Φ(z / √k_W)，k_W ＝ k* × (1 + a × f²)；f ＝ 本週尚未發生的天數 ÷ 本週天數（週初 1、最後一天開始前 1/本週天數）；a ＝ `params.json` 的 `matchup.week_spread`，由 `backtest-matchup` 在每一天開始前各一個檢查點（7 天週共 7 個）、自 `WEEK_SPREAD_GRID` ＝ (0, 0.25, 0.5, 1, 1.5, 2, 3, 4) 取池化本週勝率 Brier 最小者（同分取較小的 a），選出的 a 下每個檢查點都不得明顯偏差才算通過，通過時與 `variance_scale`、`report` 一起寫入；k_W 只用於 W（本週勝率、先發與 streaming 的目標），各類勝率、分組、類別表與 E 仍用 k*，k* 仍只由類別層級（週初與第 4 天開始前）選出。
- 技術選擇（不改需求）：
  - `week_win_prob` 回傳值四捨五入到 1e-12（`WEEK_DECIMALS = 12`）。逐類卷積在穩贏週會有約 1e-16 的浮點誤差（實測 6 類勝率 1、其餘隨機時約 4 成結果不是精確的 1.0），會讓「W 相同時比 E」被誤差左右、讓穩贏週出現 ΔW ＝ 1e-16 的假建議。
  - `lineup.trim` 不改邏輯，`max(..., key=score)` 本來就能比較 tuple；只改型別標註與 docstring。
  - 本週勝率的校準不做跨季檢查（spec 只要求逐檢查點列出 Brier 與分位表；k 不由它選出，跨季檢查沒有對象）。
- 不留死碼；沒有用到的 import 一併移除。docstring／註解用繁體中文，與既有檔案風格一致。
- 改 code 的同一個 commit 同步更新會因此失真的文件（README、兩份 spec）。
- 每個 commit 結尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；若實作者所在環境指定了不同的 Co-Authored-By 行，改用環境指定的那一行。

## Review Focus

1. 穩贏（或必輸）週：W 理論上對每個陣容都是 1（或 0），浮點誤差不可決定誰坐板凳、也不可產生 ΔW ≈ 1e-16 的建議；應退回依 E 排先發、streaming 顯示「沒有建議」（Task 1 `test_week_win_prob_is_exact_when_six_categories_are_decided`；Task 2 `test_recommendation_falls_back_to_expected_wins_when_week_is_locked`、`test_locked_week_has_no_streams`）。
2. 週末雙方都沒有剩餘場次、某類實際平手（勝率 0.5）：W 照常計算，5 勝 5 負 1 平時 W ＝ 0.5（Task 1 `test_week_win_prob_hand_examples`）。
3. 季後賽對手未定：`win_prob_week` 為 NULL、摘要照舊顯示「季後賽對手未定」、不拋例外（Task 2 `test_team_without_opponent_only_gets_lineup`、Task 3 `test_playoff_week_without_matchups_only_has_lineups`）。
4. `0008` 之前寫入的舊執行：升級後 `win_prob_week` 為 NULL、其他欄位保留，可以降版再升版（Task 3 `test_0008_adds_nullable_win_prob_week_and_downgrades`）。
5. 勝率剛好落在 0.45、0.55：歸「拉鋸」；0.56 歸「領先」、0.44 歸「落後」（Task 4 `test_group_thresholds_include_both_ends_in_tossup`）。

Task 6 追加：

6. `params.json` 的 `matchup` 區塊是 Task 6 之前的版本（沒有 `week_spread`）：`nba-analysis matchup` 與 `nba update` 略過並提示重跑 `backtest-matchup`，不拋例外、不寫資料；`week_spread` 為負數、字串、null 或 NaN 時明確報錯（Task 6 `test_run_skips`、`test_run_rejects_invalid_week_spread`）。
7. 晚上比賽結束後才執行（`as_of` 當天已有逐場紀錄）與隔天早上執行：兩者的 f 必須相同，且與回測檢查點一致（Task 6 `test_remaining_fraction_counts_days_not_yet_played`、`test_build_inputs_from_frames`）。
8. `mart.dim_fantasy_week` 出現不是 7 天的週：回測不可默默用錯的 f，應明確報錯（Task 6 `test_season_inputs_rejects_weeks_that_are_not_seven_days`）。

## 檔案結構

| 檔案 | 責任 |
|---|---|
| `analysis/matchup.py`（改） | 新增 `WEEK_DECIMALS`、`week_win_prob`（Poisson-binomial） |
| `analysis/lineup.py`（改） | `trim` 的 score 改為 `(W, E)` tuple（型別標註、docstring） |
| `analysis/weekly.py`（改） | `objective`；`recommend`、`streams`、`team_week` 改用 `(W, E)`；`TeamWeek.win_prob_week`；寫入 `win_prob_week`；`group` 取代 `label`；終端機摘要與 `run` 訊息 |
| `migrations/versions/0008_matchup_win_prob.py`（新） | `matchup_team.win_prob_week` |
| `analysis/backtest_matchup.py`（改） | `league_samples` 保留配對 × 類別形狀；`week_outcomes`；本週勝率一節與判定 |
| `analysis/cli.py`（改） | `backtest-matchup` 依兩項判定給出不同錯誤訊息 |

Task 6 再修改：`analysis/matchup.py`（`week_scale`）、`analysis/weekly.py`（`WeekInputs.week_tau2`、`remaining_fraction`、`objective(inp, a, b)`、`load_week_spread`）、`analysis/backtest_matchup.py`（7 個檢查點、`WEEK_SPREAD_GRID`、選 a）、`analysis/cli.py`（訊息含 a）。

---

### Task 1: 本週勝率 `week_win_prob`

**Files:**
- Modify: `analysis/matchup.py`
- Test: `tests/test_analysis_matchup.py`

**Interfaces:**
- Consumes: 無。
- Produces:
  - `analysis.matchup.WEEK_DECIMALS: int = 12`。
  - `analysis.matchup.week_win_prob(probs) -> np.ndarray`：輸入形狀 `(..., C)` 的各類勝率，回傳形狀 `(...)` 的 W（1 維輸入回傳 0 維 `np.ndarray`，可直接 `float(...)`）；W ＝ P(贏的類別數 ≥ C // 2 + 1)，四捨五入到 `WEEK_DECIMALS` 位。

- [ ] **Step 1: 開 branch**

```bash
git checkout main
git checkout -b feat/matchup-win-probability
```

- [ ] **Step 2: 寫失敗的測試**

`tests/test_analysis_matchup.py` 的 import 改為：

```python
from analysis.matchup import expected_wins, team_amounts, week_win_prob, win_probs
```

檔尾新增：

```python


def test_week_win_prob_coin_flips_and_sure_things():
    assert week_win_prob(np.full(C, 0.5)) == pytest.approx(0.5)
    assert week_win_prob(np.ones(C)) == 1.0 and week_win_prob(np.zeros(C)) == 0.0


def test_week_win_prob_hand_examples():
    five = np.array([1.0] * 5 + [0.0] * 5)
    assert week_win_prob(np.append(five, 0.3)) == pytest.approx(0.3)  # 第 6 勝只看最後一類
    assert week_win_prob(np.append(five, 0.5)) == pytest.approx(0.5)  # 已定平手的類別視為勝率 0.5
    two_tossups = np.array([1.0] * 5 + [0.0] * 4 + [0.5, 0.5])
    assert week_win_prob(two_tossups) == pytest.approx(0.75)  # 兩類至少贏一類
    # 6 類各 0.55、5 類各 0.45：與窮舉 2^11 種結果加總一致
    p = np.array([0.55] * 6 + [0.45] * 5)
    exact = sum(np.prod(np.where(np.array(bits), p, 1 - p))
                for bits in np.ndindex(*(2,) * C) if sum(bits) >= 6)
    assert week_win_prob(p) == pytest.approx(exact)


def test_week_win_prob_broadcasts_and_is_monotone():
    probs = np.full((3, 2, C), 0.5)
    probs[1] = 0.6
    probs[2] = 0.7
    w = week_win_prob(probs)
    assert w.shape == (3, 2) and np.all(np.diff(w[:, 0]) > 0)


def test_week_win_prob_is_exact_when_six_categories_are_decided():
    # 浮點誤差不可讓穩贏週的 W 變成 0.9999999999999999（否則「W 相同時比 E」會被誤差左右）
    rng = np.random.default_rng(0)
    rest = rng.uniform(size=(200, 5))
    assert (week_win_prob(np.concatenate([np.ones((200, 6)), rest], axis=1)) == 1.0).all()
    assert (week_win_prob(np.concatenate([np.zeros((200, 6)), rest], axis=1)) == 0.0).all()
```

- [ ] **Step 3: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_matchup.py -v`
Expected: FAIL（collection error：`ImportError: cannot import name 'week_win_prob'`）。

- [ ] **Step 4: 實作**

`analysis/matchup.py` 的模組 docstring 改為：

```python
"""每週對戰的類別勝率（C spec §4）：常態近似；以及由各類勝率算出的本週勝率（amendment spec §3.1）。
只依賴每類週量與 τ²，不讀名單（D 重用）。"""
```

在 `from analysis.categories import CATEGORIES` 之後新增：

```python

# 本週勝率四捨五入到 1e-12：同一週的不同陣容在穩贏（或必輸）時 W 應完全相同，逐類卷積的浮點誤差（約 1e-16）
# 不可影響「W 相同時比 E」與「只列 ΔW > 0」。
WEEK_DECIMALS = 12
```

檔尾（`expected_wins` 之後）新增：

```python


def week_win_prob(probs) -> np.ndarray:
    """(..., C) 各類勝率 → 贏下本週的機率 W ＝ P(贏的類別數 ≥ C // 2 + 1)，11 類即 ≥ 6（amendment spec §3.1）：
    各類視為獨立的 Bernoulli（勝率 0.5 的已定平手類別也一樣），以 Poisson-binomial 分布逐類卷積精確計算。"""
    p = np.asarray(probs, dtype=float)
    dist = np.zeros(p.shape[:-1] + (p.shape[-1] + 1,))  # dist[..., k] ＝ P(目前為止贏 k 類)
    dist[..., 0] = 1.0
    for i in range(p.shape[-1]):
        q = p[..., i, None]
        shifted = np.concatenate([np.zeros_like(dist[..., :1]), dist[..., :-1]], axis=-1)
        dist = dist * (1 - q) + shifted * q
    return np.round(dist[..., p.shape[-1] // 2 + 1:].sum(axis=-1), WEEK_DECIMALS)
```

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_matchup.py -v`
Expected: PASS（11 passed）。

- [ ] **Step 6: Commit**

```bash
git add analysis/matchup.py tests/test_analysis_matchup.py
git commit -m "feat(matchup): add weekly win probability via Poisson-binomial

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: 每日先發與 streaming 改以本週勝率為目標

**Files:**
- Modify: `analysis/lineup.py`、`analysis/weekly.py`、`README.md`
- Test: `tests/test_analysis_lineup.py`、`tests/test_analysis_weekly.py`、`tests/test_analysis_weekly_store.py`（只改 `sample()` 的建構參數）

**Interfaces:**
- Consumes: `analysis.matchup.week_win_prob`（Task 1）。
- Produces:
  - `analysis.weekly.objective(probs: np.ndarray) -> tuple[float, float]`：`(W, E)`。
  - `analysis.weekly.TeamWeek` 新欄位 `win_prob_week: float | None`，位置在 `win_probs` 與 `expected_wins` 之間（建構順序：`team, opponent, lineup, recommended, actual, projected, played, remaining, win_probs, win_prob_week, expected_wins, streams`）；對手未定為 `None`。
  - `TeamWeek.streams` 的 `delta` 欄改為 ΔW（0–1），欄位與 `STREAM_COLUMNS` 不變。
  - `analysis.lineup.trim(candidates, eligibility, score: Callable[[list[str]], tuple[float, float]]) -> dict[str, str]`。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_lineup.py`：三處 `trim` 的 score 改回傳 tuple，並在檔尾新增一個測試。

`test_trim_removes_players_whose_removal_costs_least` 中：

```python
    placed = lu.trim(list(elig), elig, lambda s: sizes.append(len(s)) or (sum(value[p] for p in s), 0.0))
```

`test_trim_never_drops_a_player_needed_to_fill_slots` 中：

```python
    placed = lu.trim(list(elig), elig, lambda s: (sum(value[p] for p in s), 0.0))
```

`test_trim_without_excess_places_everyone` 中：

```python
    assert set(lu.trim(list(elig), elig, lambda s: (0.0, 0.0))) == set(elig)
```

檔尾新增：

```python


def test_trim_compares_first_score_then_second():
    # 第一個分數（W）優先；W 相同時才看第二個分數（E）
    elig = {p: lu.eligible(ALL) for p in ("w", "e", *(f"p{i}" for i in range(9)))}
    first = {"w": 1.0, "e": 0.0} | {f"p{i}": 0.0 for i in range(9)}
    second = {"w": 0.0, "e": 5.0} | {f"p{i}": 1.0 for i in range(9)}
    placed = lu.trim(list(elig), elig, lambda s: (sum(first[p] for p in s), sum(second[p] for p in s)))
    assert "w" in placed and "e" in placed and len(placed) == 10
    tie = lu.trim(list(elig), elig, lambda s: (0.0, sum(second[p] for p in s)))
    assert "w" not in tie and "e" in tie
```

`tests/test_analysis_weekly_store.py` 的 `sample()`：三個 `TeamWeek` 在 `win_probs` 之後插入 `win_prob_week`（A 0.75、B 0.25、C `None`）：

```python
    built = {
        "A": weekly.TeamWeek("A", "B", {MON: {"a1": "PG", "a2": "BN"}, TUE: {"a1": "Util"}}, True, a_actual,
                             a_actual * 2, 1, 1, np.full(C, 0.6), 0.75, 6.6, stream),
        "B": weekly.TeamWeek("B", "A", {MON: {"b1": "C"}, TUE: {}}, True, np.zeros(S), np.zeros(S), 0, 1,
                             np.full(C, 0.4), 0.25, 4.4, weekly._no_streams()),
        "C": weekly.TeamWeek("C", None, {MON: {}, TUE: {}}, False, np.zeros(S), np.zeros(S), 0, 0, None, None, None,
                             weekly._no_streams()),
    }
```

`tests/test_analysis_weekly.py`：

import 區改為（新增 `replace` 與 `week_win_prob`）：

```python
from dataclasses import replace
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
from analysis.matchup import week_win_prob
from analysis.projection import PROJECTION_COLUMNS
from tests.analysis_support import frame, game
```

`test_recommendation_benches_least_valuable_and_keeps_locked_days` 改為（只改註解與最後一行之後的斷言），並在它之後新增三個測試：

```python
def test_recommendation_benches_least_valuable_and_keeps_locked_days():
    mine = [f"a{i}" for i in range(10)] + ["tov"]
    theirs = [f"b{i}" for i in range(10)]
    per_game = {p: stats(pts=10, tov=1) for p in mine + theirs} | {"tov": stats(tov=10)}
    rank = {"tov": 0.0} | {p: float(i + 1) for i, p in enumerate(mine[:-1] + theirs)}  # tov 每場排名最高
    inp = make({"A": mine, "B": theirs}, per_game, as_of=DAYS[0], rank=rank, tau2=4.0)
    a = team(weekly.compute(inp), "A")
    assert a.recommended
    assert a.lineup[DAYS[0]]["tov"] != "BN" and a.lineup[DAYS[0]]["a9"] == "BN"  # as_of 當天已鎖定：依價值
    assert all(a.lineup[d]["tov"] == "BN" for d in DAYS[1:])                      # 之後依目標函數坐板凳
    assert all(sum(s != "BN" for s in a.lineup[d].values()) == 10 for d in DAYS)
    b = team(weekly.compute(inp), "B")
    assert b.recommended and b.expected_wins == pytest.approx(float(b.win_probs.sum()))
    assert b.win_prob_week == week_win_prob(b.win_probs)


def pivot_league() -> weekly.WeekInputs:
    """只有最後一天有比賽、我方 3 人搶 2 個 Util：z 穩贏 ast、stl、blk、dd、tpm，穩輸 fg_pct、ft_pct、tp_pct、tov；
    pts 原本 50%、reb 原本必輸。x 上場時 pts 勝率約 0.70；y 上場時 reb 勝率約 0.30。"""
    per_game = {"z": stats(ast=20, stl=20, blk=20, dd=20, tpm=20, tpa=100, tov=20, pts=10),
                "x": stats(pts=0.9), "y": stats(reb=5.1),
                "b": stats(pts=10, reb=6, fgm=20, fga=20, ftm=50, fta=50)}
    scheduled = {d: set() for d in DAYS} | {DAYS[6]: {"z", "x", "y", "b"}}
    inp = make({"A": ["z", "x", "y"], "B": ["b"]}, per_game, as_of=DAYS[5], scheduled=scheduled,
               rank={"z": 0.0, "y": 1.0, "x": 2.0, "b": 3.0})
    return replace(inp, eligibility={"z": eligible(""), "x": eligible(""), "y": eligible(""), "b": eligible(ANY)})


def test_recommendation_maximises_week_win_prob_not_expected_wins():
    inp = pivot_league()
    theirs = weekly.Totals(np.zeros(S), inp.per_game["b"], 0, 1)

    def objective(starters):
        return weekly.objective(weekly.category_probs(
            inp, weekly.Totals(np.zeros(S), sum(inp.per_game[p] for p in starters), 0, len(starters)), theirs))

    (w_x, e_x), (w_y, e_y) = objective(["z", "x"]), objective(["z", "y"])
    assert w_x > w_y and e_x < e_y  # 讓 x 上場 W 較高、讓 y 上場 E 較高
    a = team(weekly.compute(inp), "A")
    assert a.lineup[DAYS[6]] == {"z": "Util", "x": "Util", "y": "BN"}
    assert a.win_prob_week == pytest.approx(w_x) and a.expected_wins == pytest.approx(e_x)


def test_recommendation_falls_back_to_expected_wins_when_week_is_locked():
    # 我方穩贏 6 類（W ＝ 1，不論誰上場）：W 同分時依 E，排名最高但只會增加失誤的 tov 坐板凳
    mine = [f"a{i}" for i in range(10)] + ["tov"]
    per_game = {p: stats(pts=20, reb=20, ast=20, stl=20, blk=20, dd=20) for p in mine[:-1]} | {"tov": stats(tov=10),
                                                                                               "b": stats()}
    rank = {"tov": 0.0} | {p: float(i + 1) for i, p in enumerate(mine[:-1] + ["b"])}
    a = team(weekly.compute(make({"A": mine, "B": ["b"]}, per_game, rank=rank)), "A")
    assert a.win_prob_week == 1.0
    assert all(a.lineup[d]["tov"] == "BN" for d in DAYS)
```

`test_team_without_opponent_only_gets_lineup` 改為：

```python
def test_team_without_opponent_only_gets_lineup():
    inp = make({"A": ["a"], "B": ["b"]}, {"a": stats(pts=10), "b": stats(pts=10)}, opponents={}, free_agents=["f"])
    a = team(weekly.compute(inp), "A")
    assert a.opponent is None and a.win_probs is None and a.win_prob_week is None and a.expected_wins is None
    assert not a.recommended
    assert a.streams.empty and a.remaining == 7
```

`test_streams_rank_clearly_better_free_agent_first` 中的註解 `# bad 的 ΔE ≤ 0 不列` 改為 `# bad 的 ΔW ≤ 0 不列`。

`test_delta_is_best_signing_minus_best_move_without_signing` 整段換成：

```python
def test_delta_is_best_signing_minus_best_move_without_signing():
    # ΔW ＝ W(簽 f 丟 p*) − max(W 不動, max_p W(只丟 p))；p* 使簽 f 後 W 最大（W 相同時 E 較高）
    inp = drop_league({"star": stats(pts=40, reb=15)}, tau2=30.0)
    out = team(weekly.compute(inp), "A").streams
    assert out["add"].tolist() == ["star"]
    row = out.iloc[0]
    mine = inp.teams["A"]
    theirs = weekly.Totals(np.zeros(S), 7 * sum(inp.per_game[p] for p in inp.teams["B"]), 0, 28)

    def probs(starters):  # 不到 10 人：每天全部先發
        return weekly.category_probs(inp, weekly.Totals(np.zeros(S), 7 * sum(inp.per_game[p] for p in starters), 0,
                                                        7 * len(starters)), theirs)

    def key(v):
        return week_win_prob(v), v.sum()

    signed = {p: probs([q for q in mine if q != p] + ["star"]) for p in mine}
    best = max(mine, key=lambda p: key(signed[p]))
    without = [probs(mine)] + [probs([q for q in mine if q != p]) for p in mine]
    baseline = max(without, key=key)
    assert week_win_prob(baseline) > week_win_prob(without[0])  # 只丟 bad 就比不動好
    change = signed[best] - baseline
    assert row["drop"] == best
    assert row["delta"] == pytest.approx(week_win_prob(signed[best]) - week_win_prob(baseline))
    assert row["gain_cat"] == CATEGORIES[int(change.argmax())]
    assert row["loss_cat"] == (CATEGORIES[int(change.argmin())] if change.min() < 0 else None)
```

檔尾新增：

```python


def test_locked_week_has_no_streams():
    # 我方穩贏 6 類、W ＝ 1：shooter 能把 tpm 從 50% 拉高（E 上升），但 W 不會再變高，不列
    mine = ["a0", "a1", "a2"]
    per_game = {p: stats(pts=20, reb=20, ast=20, stl=20, blk=20, dd=20) for p in mine} | {
        "b0": stats(), "shooter": stats(tpm=5, tpa=10)}
    inp = make({"A": mine, "B": ["b0"]}, per_game, free_agents=["shooter"])
    a = team(weekly.compute(inp), "A")
    assert a.win_prob_week == 1.0 and a.streams.empty
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_weekly.py tests/test_analysis_lineup.py -q`
Expected: FAIL——`TeamWeek` 尚無 `win_prob_week`（`AttributeError`／建構參數個數不符的 `TypeError`）、`weekly.objective` 不存在；`test_trim_compares_first_score_then_second` 已能通過（`trim` 邏輯不需改）。

- [ ] **Step 3: 實作 `lineup.trim` 的型別與說明**

`analysis/lineup.py` 的模組 docstring 改為：

```python
"""每日先發（D spec §4.3；目標依 amendment spec §3.2）：位置資格、最大匹配、依價值排、依目標函數移除多出的人。"""
```

`trim` 的簽名與 docstring 改為（函式本體不變）：

```python
def trim(candidates: list[str], eligibility: dict[str, frozenset[str]],
         score: Callable[[list[str]], tuple[float, float]]) -> dict[str, str]:
    """候選人超過可上場上限時，在不減少可上場人數的前提下，反覆移除「移除後 score 最高」的球員（amendment spec §3.2）。
    score(starters) 為該日以 starters 全部上場時的 (本週勝率 W, 預期勝類數 E)，以 tuple 比較（W 相同時比 E）；
    完全同分時移除排在後面的人。"""
```

- [ ] **Step 4: 實作 `weekly.py` 的目標函數**

模組 docstring 改為：

```python
"""每週對戰與先發安排（子專案 D，spec docs/superpowers/specs/2026-10-04-weekly-matchup-design.md §4；
目標函數依 docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md §3）。
以本週勝率 W（贏下本週對戰的機率）為目標、W 相同時取預期勝類數 E 較高者：已發生日用實際數據，未發生日用每場預測；
12 隊各以自己為我方算一次。"""
```

import 改為：

```python
from analysis.matchup import week_win_prob, win_probs
```

`TeamWeek` 在 `win_probs` 之後新增一欄：

```python
    win_probs: np.ndarray | None         # 各類勝率；對手未定為 None
    win_prob_week: float | None          # 本週勝率 W；對手未定為 None
    expected_wins: float | None
```

`recommend` 整段換成（前面新增 `objective`）：

```python
def objective(probs: np.ndarray) -> tuple[float, float]:
    """目標函數（amendment spec §3.2）：(本週勝率 W, 預期勝類數 E)，以 tuple 比較即「W 優先、W 相同時比 E」。"""
    return float(week_win_prob(probs)), float(probs.sum())


def recommend(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]], theirs: Totals) -> dict[date, dict[str, str]]:
    """我方建議（amendment spec §3.2）：as_of 之後由早到晚逐日一次，候選人超過可上場上限時以 trim 反覆移除
    「移除後 W 最高（W 相同時 E 較高）」的球員。"""
    plan = dict(plan)
    for day in inp.days:
        if day <= inp.as_of:
            continue

        def score(starters: list[str]) -> tuple[float, float]:
            trial = plan | {day: dict.fromkeys(starters, "")}
            return objective(category_probs(inp, _totals(inp, trial), theirs))

        plan[day] = trim(_candidates(inp, ids, day), inp.eligibility, score)
    return plan
```

`streams` 整段換成：

```python
def streams(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]], theirs: Totals) -> pd.DataFrame:
    """Streaming（amendment spec §3.2）。plan 為我方依價值排的陣容；新簽球員從 as_of + 1 起才上場，剩餘場次為 0 的自由球員不列。
    ΔW(f) ＝ W(簽 f 丟 p*) − B；p* 為使簽 f 後 W 最大（W 相同時 E 較高）的可丟球員，B ＝ max(W 不動, max_p W(只丟 p))
    （只丟人就能得到的改善不算在 f 頭上）。比較都用 objective：W 優先、W 相同時比 E。
    第 1 步：f 的剩餘場次全部先發、p 的剩餘先發全部移除，依簽 f 後的最佳 (W, E) 取前 STREAM_SHORTLIST 名自由球員（基準相同，不影響排序）；
    第 2 步：這些人 × 每位可丟球員，受影響的日子依價值重排後重算；只丟 p 同樣依價值重排，每位 p 算一次。
    取 ΔW > 0 的前 STREAM_TOP 名，依 ΔW 由大到小；改善／變差最多的類別為各類勝率相對於達成 B 的那個陣容的變化。"""
    future = [d for d in inp.days if d > inp.as_of]
    open_days = {f: [d for d in future if f in inp.scheduled.get(d, ()) and inp.available(f, d)]
                 for f in inp.free_agents if f in inp.per_game}
    fa = [f for f, days in open_days.items() if days]
    if not fa or not ids:
        return _no_streams()
    base = _totals(inp, plan)
    add_games = np.array([len(open_days[f]) for f in fa], dtype=float)
    drop_games = np.array([sum(p in plan[d] for d in future) for p in ids], dtype=float)
    add = np.array([inp.per_game[f] for f in fa]) * add_games[:, None]
    drop = np.array([inp.per_game.get(p, _ZERO) for p in ids]) * drop_games[:, None]
    total = base.actual + base.future + add[:, None, :] - drop[None, :, :]
    n = base.remaining + add_games[:, None] - drop_games[None, :]
    rough = win_probs(linear(total, inp.pct), n, linear(theirs.actual + theirs.future, inp.pct), theirs.remaining,
                      inp.tau2)
    rough_w, rough_e = week_win_prob(rough), rough.sum(axis=-1)
    best_rough = [max(zip(rough_w[i], rough_e[i])) for i in range(len(fa))]

    def relined(roster: list[str], days) -> np.ndarray:
        trial = dict(plan)
        for d in days:
            trial[d] = by_value(_candidates(inp, roster, d), inp.rank, inp.eligibility)
        return category_probs(inp, _totals(inp, trial), theirs)

    without = [category_probs(inp, base, theirs)] + [
        relined([q for q in ids if q != p], [d for d in future if p in plan[d]]) for p in ids]
    baseline = max(without, key=objective)
    base_w = objective(baseline)[0]
    rows = []
    for i in sorted(range(len(fa)), key=lambda j: (-best_rough[j][0], -best_rough[j][1]))[:STREAM_SHORTLIST]:
        f = fa[i]
        signed = [relined([q for q in ids if q != p] + [f], [d for d in future if p in plan[d] or d in open_days[f]])
                  for p in ids]
        best = max(range(len(ids)), key=lambda j: objective(signed[j]))
        rows.append({"add": f, "drop": ids[best], "add_games": len(open_days[f]),
                     "delta": objective(signed[best])[0] - base_w, "change": signed[best] - baseline})
    out = pd.DataFrame(rows).sort_values("delta", ascending=False, kind="mergesort")
    out = out[out["delta"] > 0].head(STREAM_TOP).reset_index(drop=True)
    out["gain_cat"] = pd.Series([CATEGORIES[int(c.argmax())] if c.max() > 0 else None for c in out["change"]],
                                dtype=object, index=out.index)
    out["loss_cat"] = pd.Series([CATEGORIES[int(c.argmin())] if c.min() < 0 else None for c in out["change"]],
                                dtype=object, index=out.index)
    return out[STREAM_COLUMNS]
```

`team_week` 整段換成：

```python
def team_week(inp: WeekInputs, team: str, base: dict[str, dict[date, dict[str, str]]],
              valued: dict[str, Totals]) -> TeamWeek:
    """一隊的本週結果：對手依價值排；我方 as_of 之後依 §4.3 建議；對手未定時只依價值排（spec §4.6）。"""
    ids, opponent = inp.teams[team], inp.opponents.get(team)
    if opponent is None:
        t = valued[team]
        return TeamWeek(team, None, _listing(inp, ids, base[team]), False, t.actual, t.actual + t.future,
                        t.played, t.remaining, None, None, None, _no_streams())
    theirs = valued[opponent]
    plan = recommend(inp, ids, base[team], theirs)
    mine = _totals(inp, plan)
    probs = category_probs(inp, mine, theirs)
    w, e = objective(probs)
    return TeamWeek(team, opponent, _listing(inp, ids, plan), True, mine.actual, mine.actual + mine.future,
                    mine.played, mine.remaining, probs, w, e, streams(inp, ids, base[team], theirs))
```

說明：
- `rough` 現在保留 `(F, P, C)` 的各類勝率，`week_win_prob` 沿最後一軸算出 `(F, P)` 的 W；每位 f 取 `(W, E)` 最大的 p，再依 `(-W, -E)` 排序（同分維持自由球員原順序）。
- `base_w` 已經過 `week_win_prob` 的 1e-12 四捨五入，所以穩贏週 ΔW 恰為 0、不會列出。

- [ ] **Step 5: README**

`README.md` 分析引擎指令表 `matchup` 那一列中的

```
每日先發（明天起為我方建議）與 streaming，
```

改為：

```
每日先發（明天起為我方建議）與 streaming（兩者都以本週勝率為目標、同分時比預期勝類數；設計修訂：`docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md`），
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_weekly.py tests/test_analysis_lineup.py tests/test_analysis_weekly_store.py tests/test_analysis_weekly_run.py tests/test_analysis_cli.py -q`
Expected: PASS（`write_matchup`、終端機摘要與 `run` 訊息尚未改，既有的寫入、摘要與 CLI 測試照舊通過）。

- [ ] **Step 7: Commit**

```bash
git add analysis/lineup.py analysis/weekly.py README.md tests/test_analysis_lineup.py tests/test_analysis_weekly.py \
  tests/test_analysis_weekly_store.py
git commit -m "feat(matchup): optimise lineups and streams for weekly win probability

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: migration 0008 與寫入 `win_prob_week`

**Files:**
- Create: `migrations/versions/0008_matchup_win_prob.py`
- Modify: `analysis/weekly.py`（`write_matchup`）、`README.md`
- Test: `tests/test_migrations.py`、`tests/test_analysis_weekly_store.py`、`tests/test_analysis_weekly_run.py`

**Interfaces:**
- Consumes: `TeamWeek.win_prob_week`（Task 2）。
- Produces（API 依賴）：
  - `projection.matchup_team.win_prob_week double precision NULL`：該隊自己視角的本週勝率；對手未定或 `0008` 之前的執行為 NULL。
  - `projection.matchup_stream.delta`：ΔW（0–1）。
  - Alembic revision `0008`（`down_revision = "0007"`）。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_migrations.py` 的 `test_matchup_tables`：期望清單最後（`games_remaining` 那一列之後）新增一列：

```python
        ("matchup_team", "games_played", "integer", "NO"), ("matchup_team", "games_remaining", "integer", "NO"),
        ("matchup_team", "win_prob_week", "double precision", "YES"),
    ]
```

檔尾新增：

```python


def test_0008_adds_nullable_win_prob_week_and_downgrades(conn, settings, test_db):
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("sqlalchemy.url", settings.sqlalchemy_url(test_db))
    truncate_projection(conn)
    command.downgrade(cfg, "0007")
    try:
        assert conn.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'projection' "
                            "AND table_name = 'matchup_team' AND column_name = 'win_prob_week'").fetchone() == (0,)
        run_id = conn.execute(
            "INSERT INTO projection.matchup_run (season, week, week_start, week_end, as_of, source, my_team, "
            "variance_scale, rosters_dirty) VALUES (2027, 1, '2026-10-19', '2026-10-25', '2026-10-18', 's', 'A', 2.5, "
            "false) RETURNING id").fetchone()[0]
        conn.execute("INSERT INTO projection.matchup_team (run_id, team, opponent, expected_wins, games_played, "
                     "games_remaining) VALUES (%s, 'A', 'B', 5.8, 0, 30)", (run_id,))
    finally:
        command.upgrade(cfg, "head")
    # 0008 之前的執行沒有本週勝率：保留為 NULL
    assert conn.execute("SELECT opponent, expected_wins, win_prob_week FROM projection.matchup_team").fetchall() == [
        ("B", 5.8, None)]
```

`tests/test_analysis_weekly_store.py` 的 `test_write_matchup_inserts_one_run`，`matchup_team` 的斷言改為：

```python
    assert conn.execute("SELECT team, opponent, win_prob_week, expected_wins, games_played, games_remaining "
                        "FROM projection.matchup_team WHERE run_id = %s ORDER BY team", (run_id,)).fetchall() == [
        ("A", "B", 0.75, 6.6, 1, 1), ("B", "A", 0.25, 4.4, 0, 1), ("C", None, None, None, 0, 0)]
```

`tests/test_analysis_weekly_run.py`：

`test_run_writes_all_teams` 中 `assert teams["T00"][2:] == (2, 5)  # p00 前兩天有實際數據，as_of 起還有 5 場` 之後新增：

```python
    w = conn.execute("SELECT win_prob_week FROM projection.matchup_team WHERE team = 'T00'").fetchone()[0]
    assert 0 < w < 1 and w == pytest.approx(result.matchup.team("T00").win_prob_week)
```

`test_playoff_week_without_matchups_only_has_lineups` 中 `count(expected_wins)` 那一行改為：

```python
    assert conn.execute("SELECT count(*), count(opponent), count(win_prob_week), count(expected_wins) "
                        "FROM projection.matchup_team").fetchone() == (12, 0, 0, 0)
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_migrations.py tests/test_analysis_weekly_store.py tests/test_analysis_weekly_run.py -q`
Expected: FAIL（`column "win_prob_week" does not exist`；`downgrade` 到 `0007` 可以執行但欄位清單不符）。

- [ ] **Step 3: 實作 migration**

`migrations/versions/0008_matchup_win_prob.py`：

```python
"""matchup weekly win probability

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-04
"""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE projection.matchup_team ADD COLUMN win_prob_week double precision")


def downgrade() -> None:
    op.execute("ALTER TABLE projection.matchup_team DROP COLUMN win_prob_week")
```

- [ ] **Step 4: 實作寫入**

`analysis/weekly.py` 的 `write_matchup`：docstring 與 `matchup_team` 的 `executemany` 改為：

```python
def write_matchup(conn, m: Matchup) -> int:
    """新增一組 matchup_* 紀錄（spec §5.1、amendment spec §3.3）：12 隊在單一 transaction、不刪舊資料。回傳 run_id。"""
```

```python
            cur.executemany(
                "INSERT INTO projection.matchup_team (run_id, team, opponent, win_prob_week, expected_wins, games_played, "
                "games_remaining) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [(run_id, t.team, t.opponent, None if t.win_prob_week is None else float(t.win_prob_week),
                  None if t.expected_wins is None else float(t.expected_wins), t.played, t.remaining) for t in m.teams],
            )
```

（`matchup_stream` 的寫入不變：`float(r.delta)` 現在就是 ΔW。）

- [ ] **Step 5: README**

`README.md` 分析引擎指令表 `matchup` 那一列中的

```
12 隊各算一次 11 類勝率與預期勝類數、
```

改為：

```
12 隊各算一次 11 類勝率、本週勝率（`matchup_team.win_prob_week`，對手未定為 NULL）與預期勝類數、
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_migrations.py tests/test_analysis_weekly_store.py tests/test_analysis_weekly_run.py -q`
Expected: PASS。

- [ ] **Step 7: Commit**

```bash
git add migrations/versions/0008_matchup_win_prob.py analysis/weekly.py README.md tests/test_migrations.py \
  tests/test_analysis_weekly_store.py tests/test_analysis_weekly_run.py
git commit -m "feat(matchup): store weekly win probability (migration 0008)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: 終端機摘要與類別分組

**Files:**
- Modify: `analysis/weekly.py`（常數、`group`、`render_summary`、`run` 的訊息）、`README.md`
- Test: `tests/test_analysis_weekly_run.py`、`tests/test_analysis_cli.py`、`tests/test_cli.py`

**Interfaces:**
- Consumes: `TeamWeek.win_prob_week`、`TeamWeek.win_probs`（Task 2）。
- Produces:
  - `analysis.weekly.GROUPS = ("領先", "拉鋸", "落後")`、`LEADING = 0.55`、`TRAILING = 0.45`。
  - `analysis.weekly.group(p: float) -> str`；`analysis.weekly.label` 刪除。
  - `RunResult.message` 結尾 `: <我隊> vs <對手> W = <xx%>`。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_weekly_run.py`：

import 區改為：

```python
import json
import re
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
from tests.test_analysis_weekly_store import sample
```

`test_run_writes_all_teams` 開頭的訊息斷言改為：

```python
    assert result.message.startswith(f"wrote matchup for season 2027 week 1 (2026-10-19 – 2026-10-25) from {SOURCE}: "
                                     "T00 vs T01 W = ")
```

並在 Task 3 加的 `assert 0 < w < 1 and ...` 之後新增：

```python
    assert result.message.endswith(f"T00 vs T01 W = {w:.0%}")
```

`test_render_summary` 改為：

```python
def test_render_summary(env):
    result = run(env)
    names = pd.Series({"p00": "Player Zero", "f2": "Free Two"})
    text = weekly.render_summary(result.matchup, names)
    assert "第 1 週（2026-10-19 – 2026-10-25）" in text
    assert re.search(r"T00 vs T01：本週勝率 \d+%（領先 \d+ · 拉鋸 \d+ · 落後 \d+）", text)
    assert "2026-10-22 先發：" in text and "Player Zero" in text
    assert "Streaming（每週簽約上限 5 次）：" in text and "1. 簽 Free Two（剩 4 場）丟 Player Zero：本週勝率 +" in text
    assert sum(line.startswith(c) for line in text.splitlines() for c in CATEGORIES) == len(CATEGORIES)
```

`test_label` 整段換成：

```python
def test_group_thresholds_include_both_ends_in_tossup():
    assert [weekly.group(p) for p in (1.0, 0.56, 0.55, 0.5, 0.45, 0.44, 0.0)] == [
        "領先", "領先", "拉鋸", "拉鋸", "拉鋸", "落後", "落後"]


def test_render_summary_counts_groups_and_shows_points():
    m = sample()
    text = weekly.render_summary(m, pd.Series({"a1": "Alpha", "f1": "Free"}))
    assert "A vs B：本週勝率 75%（領先 11 · 拉鋸 0 · 落後 0）" in text
    assert "1. 簽 Free（剩 3 場）丟 a2：本週勝率 +40.0%，改善 pts，變差 —" in text
    assert "穩贏" not in text and "ΔE" not in text
```

`tests/test_analysis_cli.py` 的 `test_matchup_command_prints_summary`，兩行摘要斷言改為：

```python
    assert "A vs B：本週勝率 75%（領先 11 · 拉鋸 0 · 落後 0）" in result.output
    assert "2026-11-03 先發：Util Alpha" in result.output
    assert "1. 簽 Free（剩 3 場）丟 a2：本週勝率 +40.0%，改善 pts，變差 —" in result.output
```

`tests/test_cli.py` 的 `MATCHUP_MESSAGE`（`nba update` 的替身訊息，跟著新格式）：

```python
MATCHUP_MESSAGE = ("wrote matchup for season 2027 week 3 (2026-11-02 – 2026-11-08) from A 季前預測（2027 季）: "
                   "IU 信徒 vs Evan W = 57%")
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_weekly_run.py tests/test_analysis_cli.py -q`
Expected: FAIL（`module 'analysis.weekly' has no attribute 'group'`；摘要仍是「預期勝類數」與「ΔE」；訊息仍是 `E = `）。

- [ ] **Step 3: 實作**

`analysis/weekly.py`：

`SUMMARY_STREAMS = 5` 之後新增：

```python
GROUPS = ("領先", "拉鋸", "落後")
LEADING, TRAILING = 0.55, 0.45   # 勝率 > LEADING 為領先、< TRAILING 為落後，其餘（含兩端）為拉鋸
```

`label` 整段刪除，原位置改為：

```python
def group(p: float) -> str:
    """類別分組（amendment spec §2）：勝率 > 0.55 領先、0.45–0.55（含兩端）拉鋸、< 0.45 落後；只供顯示。"""
    if p > LEADING:
        return GROUPS[0]
    if p >= TRAILING:
        return GROUPS[1]
    return GROUPS[2]
```

`render_summary` 整段換成：

```python
def render_summary(m: Matchup, names: pd.Series) -> str:
    """終端機摘要（spec §5.2、amendment spec §3.5）：我隊的對手、本週勝率與三組計數、11 類勝率與分組、明天先發、
    streaming 前 SUMMARY_STREAMS 名（本週勝率變化，以百分點顯示）。"""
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
        counts = [sum(group(p) == g for p in t.win_probs) for g in GROUPS]
        lines += [f"{t.team} vs {t.opponent}：本週勝率 {t.win_prob_week:.0%}（"
                  + " · ".join(f"{g} {n}" for g, n in zip(GROUPS, counts)) + "）",
                  "", "類別      目前      預估   勝率  分組"]
        lines += [f"{c:<7} {_fmt(c, a):>8} {_fmt(c, p):>8} {prob:6.2f}  {group(prob)}"
                  for c, a, p, prob in zip(CATEGORIES, display(t.actual), display(t.projected), t.win_probs)]
    tomorrow = next((d for d in w.days if d > m.as_of), None)
    if tomorrow is not None:
        slots = t.lineup[tomorrow]
        starters = sorted(((s, p) for p, s in slots.items() if s != BENCH), key=lambda sp: SLOTS.index(sp[0]))
        lines += ["", f"{tomorrow} 先發：" + ("、".join(f"{s} {name(p)}" for s, p in starters) or "（無）"),
                  f"{tomorrow} 板凳：" + ("、".join(name(p) for p, s in slots.items() if s == BENCH) or "（無）")]
    if t.opponent is not None:
        lines += ["", f"Streaming（每週簽約上限 {WEEKLY_ADDS} 次）："]
        lines += [f"  {i}. 簽 {name(r.add)}（剩 {r.add_games} 場）丟 {name(r.drop)}：本週勝率 {r.delta * 100:+.1f}%，"
                  f"改善 {r.gain_cat or '—'}，變差 {r.loss_cat or '—'}"
                  for i, r in enumerate(t.streams.head(SUMMARY_STREAMS).itertuples(index=False), start=1)] or ["  （沒有建議）"]
    return "\n".join(lines)
```

`run` 結尾的 `tail` 改為：

```python
    tail = (f"{mine.team} vs {mine.opponent} W = {mine.win_prob_week:.0%}" if mine.opponent
            else f"{mine.team} has no opponent")
```

- [ ] **Step 4: README**

`README.md` 分析引擎指令表 `matchup` 那一列中的

```
終端機印出我隊摘要；
```

改為：

```
終端機印出我隊摘要（本週勝率、領先／拉鋸／落後的類別數、streaming 的本週勝率變化）；
```

- [ ] **Step 5: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_weekly_run.py tests/test_analysis_cli.py tests/test_cli.py -q`
Expected: PASS。

再確認舊標籤已無殘留：

Run: `grep -n -e "label" -e "ΔE" -e "穩贏" -e "必輸" -e "關鍵" analysis/weekly.py analysis/lineup.py`
Expected: 沒有任何輸出（`analysis/moves.py` 的 ΔE 屬於交易建議 C，不在本計畫範圍）。

- [ ] **Step 6: Commit**

```bash
git add analysis/weekly.py README.md tests/test_analysis_weekly_run.py tests/test_analysis_cli.py tests/test_cli.py
git commit -m "feat(matchup): show weekly win probability and lead/toss-up/trail groups in summary

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: 校準回測加「本週勝率」一節與文件收尾

**Files:**
- Modify: `analysis/backtest_matchup.py`、`analysis/cli.py`、`README.md`、`docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md`（狀態行）、`docs/superpowers/specs/2026-10-04-weekly-matchup-design.md`（狀態行）
- Test: `tests/test_analysis_backtest_matchup.py`、`tests/test_analysis_cli.py`

**Interfaces:**
- Consumes: `analysis.matchup.week_win_prob`（Task 1）；既有 `backtest_moves.calibration`、`_probs`、`_best_k`、`_brier`。
- Produces:
  - `league_samples(...)` 每個檢查點的 `(z, actual)` 形狀改為 `(配對數, 11)`。
  - `analysis.backtest_matchup.week_outcomes(actual: np.ndarray) -> np.ndarray`：`(..., 11)` → `(...)`，贏多於輸 1、少於 0、相同 0.5。
  - `run_backtest_matchup(...) -> tuple[dict, bool, Path]`：摘要多 `category_passed`、`week_passed`（bool）；`passed` 與第二個回傳值 ＝ 兩者皆通過；兩者皆通過才寫 `params.json`。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_backtest_matchup.py`：

`test_league_samples_perfect_projection_beats_baseline` 的迴圈改為：

```python
    for z, actual in out.values():
        assert z.shape == actual.shape == (2 * 2, C)  # 2 週 × 2 組，每組 11 類
        brier, base = np.mean((norm.cdf(z) - actual) ** 2), np.mean((0.5 - actual) ** 2)
        assert brier < base
        week = bmx.week_outcomes(actual)
        assert np.mean((bmx.week_win_prob(norm.cdf(z)) - week) ** 2) < np.mean((0.5 - week) ** 2)
```

`test_run_backtest_matchup_end_to_end` 的最後兩行斷言之後新增：

```python
    assert passed is (summary["category_passed"] and summary["week_passed"])
    assert text.count("## 本週勝率：") == 2
```

`_overconfident` 整段換成，並在它之後新增 `test_week_outcomes_counts_wins_against_losses`：

```python
def _overconfident(seed: int, n: int = 3000, true_k: float = 3.0, shared: bool = False):
    """n 組配對 × 11 類，實際勝率 ＝ Φ(z / √true_k)：k = 1 時預測過度極端。
    shared 為真時同一組配對的 11 類共用同一個亂數（類別完全正相關）：各類的勝率仍準，但本週勝負不再是獨立加總。"""
    rng = np.random.default_rng(seed)
    z = rng.normal(0, 2.0, (n, C))
    u = rng.uniform(size=(n, 1) if shared else (n, C))
    return z, (u < norm.cdf(z / np.sqrt(true_k))).astype(float)


def test_week_outcomes_counts_wins_against_losses():
    actual = np.array([[1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0],
                       [1, 1, 1, 1, 1, 0.5, 0, 0, 0, 0, 0],
                       [1, 1, 1, 1, 1, 0.5, 0.5, 0.5, 0, 0, 0],
                       [1, 1, 1, 1, 0.5, 0.5, 0, 0, 0, 0, 0]], dtype=float)
    assert bmx.week_outcomes(actual).tolist() == [1.0, 0.5, 1.0, 0.0]
```

`test_run_backtest_matchup_picks_k_and_writes_block` 最後的報告斷言改為：

```python
    text = report.read_text()
    assert "跨季檢查" in text and "k ＝ 1" in text and "池化" in text
    assert text.count("## 檢查點：") == 2 and text.count("## 本週勝率：") == 2
    assert summary["category_passed"] and summary["week_passed"] and "- 本週勝率：通過" in text
```

`test_run_backtest_matchup_leaves_params_untouched_when_failing` 的 `bad` 改為二維：

```python
    bad = (rng.normal(0, 2.0, (3000, C)), (rng.uniform(size=(3000, C)) < 0.5).astype(float))  # z 與結果無關
```

檔尾新增：

```python


def test_week_bias_fails_even_when_categories_pass(monkeypatch, tmp_path):
    params = _params(tmp_path)
    before = params.read_text()
    _stub(monkeypatch, [{0: _overconfident(1, shared=True), 3: _overconfident(2, shared=True)},
                        {0: _overconfident(3, shared=True), 3: _overconfident(4, shared=True)}])
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params,
                                                       date(2026, 10, 4), (2025, 2026), leagues=1)
    assert summary["category_passed"] and not summary["week_passed"] and not passed
    assert params.read_text() == before
    text = report.read_text()
    assert "## 判定：明顯偏差" in text and "- 類別層級：通過" in text and "- 本週勝率：明顯偏差" in text
    assert "params.json 未更新" in text
```

（參考數字：`shared=True` 時兩季池化每個檢查點 6000 組配對、每分位 600 筆，k* 在 2.5–4 之間時最大分位差距約 0.16–0.19；`shared=False` 時約 0.03–0.04、Brier 約 0.185 對基準 0.25。）

`tests/test_analysis_cli.py` 的 `test_backtest_matchup_exit_code_follows_pass` 整段換成：

```python
def test_backtest_matchup_exit_code_follows_pass(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    monkeypatch.setattr(cli, "PARAMS_PATH", tmp_path / "params.json")
    (tmp_path / "params.json").write_text("{}")
    outcome = {"category": False, "week": True}
    monkeypatch.setattr(cli, "run_backtest_matchup", lambda *a: (
        {"variance_scale": 3.0, "category_passed": outcome["category"], "week_passed": outcome["week"]},
        outcome["category"] and outcome["week"], tmp_path / "r.md"))
    failed = runner.invoke(cli.app, ["backtest-matchup"])
    assert failed.exit_code == 1 and "對戰勝率校準明顯偏差；params.json 未更新" in failed.output
    outcome.update(category=True, week=False)
    week_failed = runner.invoke(cli.app, ["backtest-matchup"])
    assert week_failed.exit_code == 1
    assert "類別勝率通過，但本週勝率明顯偏差（k = 3.0）；params.json 未更新" in week_failed.output
    outcome["week"] = True
    ok = runner.invoke(cli.app, ["backtest-matchup"])
    assert ok.exit_code == 0 and "已更新 matchup 區塊（variance_scale = 3.0）" in ok.output
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_backtest_matchup.py tests/test_analysis_cli.py -q`
Expected: FAIL（`week_outcomes` 不存在；`league_samples` 仍回傳一維；摘要沒有 `category_passed`；CLI 沒有本週勝率的訊息）。

- [ ] **Step 3: 實作 `backtest_matchup.py`**

模組 docstring 改為：

```python
"""每週對戰勝率校準（D spec §7）：隨機聯盟 × 歷史逐日資料，於週初與第 4 天開始前檢查勝率，選 D 的波動倍數 k；
另以同一個 k 檢查本週勝率（amendment spec §3.4）。"""
```

import 改為（`CATEGORIES`、`week_win_prob` 為新增）：

```python
from analysis.categories import CATEGORIES, STAT_COLUMNS
from analysis.lineup import by_value, eligible
from analysis.matchup import week_win_prob
```

`league_samples` 的 docstring 改為：

```python
    """一個隨機聯盟（TEAMS 隊 × ROSTER_SIZE 人，自 ranked 不重複抽）：每週隨機配對，雙方陣容依價值排。
    回傳每個檢查點的 (z, 實際結果)，形狀皆為 (配對數, 11 類)；z ＝ (μ_A − μ_B) / √((n_A + n_B)·τ²_game)（k = 1）。
    只計雙方當週都有先發場次的配對。"""
```

並把迴圈最後兩行（不再攤平）改為：

```python
            zs[c].append(z[valid])
            results[c].append(actual[valid])
```

`_pool` 整段換成以下三個函式：

```python
def _stack(samples: dict, seasons, checkpoints=CHECKPOINTS) -> tuple[np.ndarray, np.ndarray]:
    """(z, 實際結果)，每列一組配對 × 11 類。"""
    return (np.concatenate([samples[t][c][0] for t in seasons for c in checkpoints]),
            np.concatenate([samples[t][c][1] for t in seasons for c in checkpoints]))


def _pool(samples: dict, seasons, checkpoints=CHECKPOINTS) -> tuple[np.ndarray, np.ndarray]:
    """類別層級的樣本：每組配對 × 每類一筆。"""
    z, actual = _stack(samples, seasons, checkpoints)
    return z.ravel(), actual.ravel()


def week_outcomes(actual: np.ndarray) -> np.ndarray:
    """(..., 11 類) 實際結果 → 該週勝負（amendment spec §3.4）：贏的類別多於輸的記 1，少於記 0，相同記 0.5。"""
    won, lost = (actual == 1.0).sum(axis=-1), (actual == 0.0).sum(axis=-1)
    return np.where(won > lost, 1.0, np.where(won < lost, 0.0, 0.5))
```

`run_backtest_matchup` 整段換成：

```python
def run_backtest_matchup(conn, report_dir: Path, params_path: Path, run_date: date, targets=BACKTEST_TARGETS,
                         leagues: int | None = None) -> tuple[dict, bool, Path]:
    """指標、k 選法、跨季檢查與通過條件同 C §6（K_GRID 相同），兩個檢查點池化選 k，並分檢查點列出 Brier 與 10 分位校準。
    本週勝率（amendment spec §3.4）：以 k* 算每組配對的 W，逐檢查點（所有季池化）與該週實際勝負比對，明顯偏差的判定同類別層級；
    不影響 k 的選法。類別層級與本週勝率都通過時才把 matchup 區塊合併寫入 params.json；任一未通過不動。
    回傳 (摘要, 兩者皆通過, 報告路徑)；摘要的 category_passed／week_passed 分別記錄兩項判定。"""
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
    category_ok = bool(pooled_ok and cross_ok)
    week_sections, week_ok = [], True
    for c in CHECKPOINTS:
        z, a = _stack(samples, targets, [c])
        wt, wb, wbase, wpass = calibration(week_win_prob(_probs(z, k_star)), week_outcomes(a))
        week_sections += [f"## 本週勝率：{CHECKPOINT_NAMES[c]}（k* ＝ {k_star}；樣本數 {len(z)}；Brier {wb:.4f}；"
                          f"基準 Brier {wbase:.4f}；{'通過' if wpass else '明顯偏差'}）", _table(wt)]
        week_ok &= wpass
    passed = category_ok and week_ok
    report_path = report_dir / f"{run_date.isoformat()}-matchup-calibration.md"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n\n".join([
        "# 每週對戰勝率校準報告",
        "依 spec `docs/superpowers/specs/2026-10-04-weekly-matchup-design.md` §7 與 "
        "`docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md` §3.4 產生。",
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
        "## 本週勝率檢查",
        f"- 本週勝率 W ＝ P(贏的類別數 ≥ {len(CATEGORIES) // 2 + 1})，各類勝率 Φ(z / √k*) 視為獨立，以 Poisson-binomial 分布計算。",
        "- 實際結果：該週贏的類別多於輸的記 1、少於記 0、相同記 0.5（平手的類別不算贏也不算輸）。",
        "- 樣本為每組配對一筆，兩個檢查點分開、所有季池化；k 沿用上面以類別層級選出的 k*。",
        *week_sections,
        f"## 判定：{'通過' if passed else '明顯偏差'}",
        f"- 類別層級：{'通過' if category_ok else '明顯偏差'}。池化資料在 k* 下、且每季在跨季選出的 k 下，"
        f"皆須無任一分位（樣本 ≥ {MIN_BIN}）差距超過 {MAX_GAP}，且 Brier 優於基準。",
        f"- 本週勝率：{'通過' if week_ok else '明顯偏差'}。每個檢查點皆須無任一分位（樣本 ≥ {MIN_BIN}）差距超過 {MAX_GAP}，"
        "且 Brier 優於基準。",
        *([] if week_ok else ["本週勝率明顯偏差：可能是類別之間的相關性（獨立假設不成立）；params.json 未更新，"
                              "停下由使用者決定（amendment spec §3.4、§7）。"]),
    ]) + "\n")
    if passed:
        block = {"variance_scale": k_star, "report": str(report_path.relative_to(params_path.parent.parent))}
        params_path.write_text(json.dumps(raw | {"matchup": block}, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    summary = {"variance_scale": k_star, "brier": brier, "baseline": base, "max_gap": float(table["gap"].max()),
               "category_passed": category_ok, "week_passed": week_ok, "passed": passed}
    return summary, passed, report_path
```

說明：類別層級的 Brier、k 選法、跨季檢查與分檢查點表全部透過 `_pool`（攤平成一維）計算，數字與改動前完全相同；只有本週勝率一節用 `_stack` 的二維形狀。

- [ ] **Step 4: 實作 CLI**

`analysis/cli.py` 的 `backtest_matchup_cmd` 整段換成：

```python
@app.command("backtest-matchup")
def backtest_matchup_cmd() -> None:
    """每週對戰勝率校準：隨機聯盟 × 歷史逐日資料，於週初與第 4 天開始前選波動倍數 k，並檢查本週勝率，報告寫到 docs/backtests/；
    類別層級與本週勝率都通過時更新 params.json 的 matchup 區塊。"""
    if not PARAMS_PATH.exists():
        _fail(f"{PARAMS_PATH} 不存在，請先執行 nba-analysis backtest")
    with connect() as conn:
        summary, passed, report = run_backtest_matchup(conn, BACKTEST_DIR, PARAMS_PATH, date.today())
    typer.echo(json.dumps(summary, indent=2, ensure_ascii=False))
    if not summary["category_passed"]:
        _fail(f"對戰勝率校準明顯偏差；params.json 未更新；見 {report}")
    if not passed:
        _fail(f"類別勝率通過，但本週勝率明顯偏差（k = {summary['variance_scale']}）；params.json 未更新，"
              f"請決定下一步；見 {report}")
    typer.echo(f"params.json 已更新 matchup 區塊（variance_scale = {summary['variance_scale']}）；報告 → {report}")
```

- [ ] **Step 5: 文件**

`README.md` 分析引擎指令表 `backtest-matchup` 那一列整列換成：

```
| `venv/bin/nba-analysis backtest-matchup` | 每週對戰勝率校準（隨機聯盟 × 歷史逐日資料，週初與第 4 天開始前兩個檢查點）並選 D 的波動倍數 k，再以同一個 k 檢查本週勝率（每組配對的 W 對該週實際勝負），報告寫到 `docs/backtests/`；類別層級與本週勝率都通過時才把 `matchup.variance_scale` 寫入 `params.json`（兩者都 commit）；任一明顯偏差時結束碼 1、`params.json` 不動 |
```

`docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md` 第 4 行 `- 狀態：設計中` 改為：

```
- 狀態：已實作（分析端）
```

`docs/superpowers/specs/2026-10-04-weekly-matchup-design.md` 第 4 行整行換成（補上同樣被修訂、但原本沒列出的 §5.1、§5.2、§7）：

```
- 狀態：已實作；2026-10-04 起 §4.3、§4.4、§4.5、§5.1（`matchup_team.win_prob_week`、`matchup_stream.delta` 改存 ΔW）、§5.2（終端機摘要）、§6.1、§6.3、§7（加本週勝率檢查）的目標函數與呈現改依 `2026-10-04-matchup-win-probability-design.md`
```

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_backtest_matchup.py tests/test_analysis_cli.py -q`
Expected: PASS。

再跑全套：`venv/bin/pytest -q`，Expected: 全數 PASS。最後確認 `analysis` 沒有 import `ingest`：

Run: `grep -rn "ingest" analysis/*.py`
Expected: 沒有任何輸出。

- [ ] **Step 7: Commit**

```bash
git add analysis/backtest_matchup.py analysis/cli.py README.md tests/test_analysis_backtest_matchup.py \
  tests/test_analysis_cli.py docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md \
  docs/superpowers/specs/2026-10-04-weekly-matchup-design.md
git commit -m "feat(matchup): check weekly win probability calibration in backtest-matchup

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: 本週勝率的放寬係數 k_W（spec §3.1a、§3.4 修訂）

背景：2026-10-04 依 Task 5 實際重跑 `backtest-matchup`，類別層級通過、本週勝率在週初過度自信（預測 88% 實際 77%、預測 11% 實際 24%），結束碼 1、`params.json` 未動。使用者決定改依 spec §3.1a 放寬 W（commit `42f32fc`）。本 task 在 Tasks 1–5 已完成的 branch 上接著做，不開新 branch。

**Files:**
- Modify: `analysis/matchup.py`、`analysis/weekly.py`、`analysis/backtest_matchup.py`、`analysis/cli.py`、`README.md`、`docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md`（狀態行）
- Test: `tests/test_analysis_matchup.py`、`tests/test_analysis_weekly.py`、`tests/test_analysis_weekly_run.py`、`tests/test_analysis_backtest_matchup.py`、`tests/test_analysis_cli.py`

**Interfaces:**
- Consumes: `analysis.matchup.week_win_prob`（Task 1）；`weekly.objective`、`recommend`、`streams`、`team_week`（Task 2）；`backtest_matchup._stack`、`week_outcomes`、`run_backtest_matchup` 的 `category_passed`／`week_passed`（Task 5）；`analysis.moves.load_moves_params(path, "matchup")`（既有，不改）；`backtest_moves._probs`、`calibration`（既有）。
- Produces:
  - `analysis.matchup.week_scale(k: float, spread: float, f: float) -> float`：k × (1 + spread × f²)。
  - `analysis.weekly.WeekInputs.week_tau2: np.ndarray`（新欄位，緊接在 `tau2` 之後、無預設值）：k_W × τ²_game，只用於 W。
  - `analysis.weekly.remaining_fraction(days: list[date], as_of: date, started: bool) -> float`：f。
  - `analysis.weekly.build_inputs(..., tau2: np.ndarray, week_spread: float) -> WeekInputs`（多一個位置參數 `week_spread`）。
  - `analysis.weekly.category_probs(inp, a, b) -> np.ndarray`：簽名不變，仍用 k*（`inp.tau2`）。
  - `analysis.weekly.objective(inp: WeekInputs, a: Totals, b: Totals) -> tuple[float, float]`（**簽名改變**：原本吃各類勝率）：(W 用 `inp.week_tau2`, E 用 `inp.tau2`)。
  - `analysis.weekly.load_week_spread(path: Path) -> float | None`。
  - `analysis.backtest_matchup.WEEK_DAYS = 7`、`WEEK_CHECKPOINTS = (0, 1, 2, 3, 4, 5, 6)`、`WEEK_SPREAD_GRID = (0.0, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0)`；`CHECKPOINTS = (0, 3)` 不變（只用於類別層級）。
  - `league_samples(...)` 回傳 `WEEK_CHECKPOINTS` 每個檢查點的 `(z, actual)`（原本只有 0、3）。
  - `_week_fit(samples, seasons, c, k, spread) -> (W, 實際勝負)`、`_week_brier(samples, seasons, k, spread) -> float`、`_best_spread(samples, seasons, k) -> float`。
  - `run_backtest_matchup` 摘要多 `week_spread`；通過時 `params.json` 的 `matchup` 區塊為 `{"variance_scale", "week_spread", "report"}`。

技術選擇（不改需求）：
- **f 的算法（正式執行）**：尚未發生的天數 ＝ `as_of` 之後的日子，加上 `as_of` 當天——若它在本週內、且當天還沒有任何逐場紀錄（`inp.actual` 與 `inp.dnp` 都沒有這一天）。f ＝ 尚未發生的天數 ÷ `len(week.days)`。這與回測的檢查點對齊：檢查點 c ＝「第 c + 1 天開始前」，前 c 天已發生，f ＝ (7 − c) ÷ 7。早上跑（當天還沒開打）與前一晚比賽結束後跑得到同一個 f。`as_of` 在本週之前（季前預覽、週日跑下一週）時 f ＝ 1；`target_week` 取包含 `as_of + 1` 的週，所以 f 至少是 1 ÷ 本週天數。
- **k_W 的攜帶方式**：`WeekInputs` 加 `week_tau2`（＝ `tau2` × (1 + a × f²)，`tau2` 已含 k*），由 `build_inputs` 算好；`category_probs` 照舊用 `tau2`，W 一律用 `week_tau2`。`objective` 改吃兩邊的 `Totals`，同時算兩種勝率；`streams` 的 `relined` 改回傳 `Totals`、改善／變差類別用 k* 的各類勝率相減。公式只寫在 `matchup.week_scale` 一處，正式執行與回測共用。
- **讀 `week_spread`**：`load_moves_params` 不動；`weekly.load_week_spread` 只在 `load_moves_params` 確認有 `matchup` 區塊後呼叫。區塊沒有 `week_spread` → `run` 回傳 `skipped: params.json matchup block has no week_spread; run nba-analysis backtest-matchup`（與缺區塊的略過一致，`nba update` 不算錯誤）；值不是有限的非負數 → `ValueError("params.json is invalid: ...")`（與 `variance_scale` 無效時一致，CLI 以結束碼 1 顯示、`nba update` 記為錯誤）。
- **回測檢查點**：`league_samples` 一次產生 7 個檢查點的樣本（類別層級仍只取 0、3，k* 的數字與 Task 5 完全相同）。`mart.dim_fantasy_week` 每週都是 7 天（seed 125 週全為 7 天）；`season_inputs` 一開始就檢查，任一週不是 7 天即拋 `ValueError`，避免 f ＝ (7 − c) ÷ 7 默默算錯。產生樣本的時間約為 Task 5 的 2.5 倍（每週要預測的天數由 7 + 4 增為 7 + 6 + … + 1）。
- **a 的選法**：`min(WEEK_SPREAD_GRID, key=lambda a: (池化 Brier, a))`，同分取較小的 a，與 `_best_k` 同一寫法。本週勝率不做跨季檢查（沿用 Task 5 的決定）。
- **終端機與資料表**：spec 沒有要求記錄 a，`matchup_run` 不加欄位、摘要不顯示 a（見「待使用者確認（Task 6）」第 3 點）。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_matchup.py` 的 import 改為：

```python
from analysis.matchup import expected_wins, team_amounts, week_scale, week_win_prob, win_probs
```

檔尾新增：

```python


def test_week_scale_widens_with_days_left():
    assert week_scale(2.5, 1.0, 1.0) == pytest.approx(5.0)          # 週初：k × (1 + a)
    assert week_scale(2.5, 1.0, 0.5) == pytest.approx(3.125)        # 平方：剩一半天數只加 a / 4
    assert week_scale(2.5, 0.0, 1.0) == 2.5 and week_scale(2.5, 4.0, 0.0) == 2.5
```

`tests/test_analysis_weekly.py`：

`make` 整段換成（多一個 `week_tau2`，預設與 `tau2` 相同，也就是 a ＝ 0）：

```python
def make(teams, per_game, *, as_of=BEFORE, scheduled=None, actual=None, dnp=None, out_until=None, opponents=None,
         free_agents=(), tau2=1.0, week_tau2=None, rank=None) -> weekly.WeekInputs:
    ids = [p for members in teams.values() for p in members] + list(free_agents)
    return weekly.WeekInputs(
        days=DAYS, as_of=as_of, teams=teams,
        opponents={"A": "B", "B": "A"} if opponents is None else opponents,
        per_game=per_game, rank=rank or {p: float(i) for i, p in enumerate(ids)},
        eligibility={p: eligible(ANY) for p in ids},
        scheduled={d: set(ids) for d in DAYS} if scheduled is None else scheduled,
        out_until=out_until or {}, actual=actual or {}, dnp=dnp or {}, pct=PCT, tau2=np.full(C, tau2),
        week_tau2=np.full(C, tau2 if week_tau2 is None else week_tau2), free_agents=list(free_agents))
```

`test_recommendation_maximises_week_win_prob_not_expected_wins` 裡的內部函式 `objective` 換成（`weekly.objective` 改吃 `Totals`）：

```python
    def objective(starters):
        return weekly.objective(
            inp, weekly.Totals(np.zeros(S), sum(inp.per_game[p] for p in starters), 0, len(starters)), theirs)
```

`test_build_inputs_from_frames` 的 `build_inputs` 呼叫最後一行改為（多傳 a ＝ 1.0）：

```python
                              adjustments, np.full(C, 2.0), 1.0)
```

同一個測試的最後一行之後新增，並在該測試之後新增兩個測試：

```python
    # as_of（DAYS[1]）已有 b 的 DNP 紀錄，視為已發生：剩 DAYS[2:] 5 天，f ＝ 5/7，k_W ＝ k* × (1 + 1.0 × f²)
    assert inp.week_tau2 == pytest.approx(np.full(C, 2.0 * (1 + (5 / 7) ** 2)))


def test_remaining_fraction_counts_days_not_yet_played():
    assert weekly.remaining_fraction(DAYS, BEFORE, False) == 1.0          # 週初（as_of 在本週之前）
    assert weekly.remaining_fraction(DAYS, DAYS[2], False) == 5 / 7       # as_of 當天還沒有逐場紀錄：算未發生
    assert weekly.remaining_fraction(DAYS, DAYS[2], True) == 4 / 7        # as_of 當天已有紀錄：算已發生
    assert weekly.remaining_fraction(DAYS, DAYS[5], True) == 1 / 7        # 最後一天開始前


def test_week_win_prob_uses_week_scale_but_categories_keep_k():
    per_game = {"a": stats(pts=12, reb=6), "b": stats(pts=10, reb=5)}
    narrow = make({"A": ["a"], "B": ["b"]}, per_game)
    wide = replace(narrow, week_tau2=np.full(C, 4.0))
    n, w = team(weekly.compute(narrow), "A"), team(weekly.compute(wide), "A")
    assert w.win_probs.tolist() == n.win_probs.tolist() and w.expected_wins == n.expected_wins  # 各類勝率、E 用 k*
    mine = weekly.Totals(np.zeros(S), 7 * per_game["a"], 0, 7)
    theirs = weekly.Totals(np.zeros(S), 7 * per_game["b"], 0, 7)
    assert w.win_prob_week == week_win_prob(weekly.category_probs(replace(narrow, tau2=np.full(C, 4.0)), mine, theirs))
    assert 0.5 < w.win_prob_week < n.win_prob_week  # k_W 較大：W 往 0.5 靠
```

`test_delta_is_best_signing_minus_best_move_without_signing` 整段換成（W 用 k_W ＝ 60、E 與改善／變差類別用 k* ＝ 30，兩者不同才測得出用錯）：

```python
def test_delta_is_best_signing_minus_best_move_without_signing():
    # ΔW ＝ W(簽 f 丟 p*) − max(W 不動, max_p W(只丟 p))；p* 使簽 f 後 W 最大（W 相同時 E 較高）
    inp = drop_league({"star": stats(pts=40, reb=15)}, tau2=30.0, week_tau2=60.0)  # W 用 k_W、其餘用 k*
    out = team(weekly.compute(inp), "A").streams
    assert out["add"].tolist() == ["star"]
    row = out.iloc[0]
    mine = inp.teams["A"]
    theirs = weekly.Totals(np.zeros(S), 7 * sum(inp.per_game[p] for p in inp.teams["B"]), 0, 28)

    def probs(starters, scale):  # 不到 10 人：每天全部先發
        return weekly.category_probs(replace(inp, tau2=np.full(C, scale)), weekly.Totals(
            np.zeros(S), 7 * sum(inp.per_game[p] for p in starters), 0, 7 * len(starters)), theirs)

    def key(starters):
        return week_win_prob(probs(starters, 60.0)), probs(starters, 30.0).sum()

    signed = {p: [q for q in mine if q != p] + ["star"] for p in mine}
    best = max(mine, key=lambda p: key(signed[p]))
    without = [mine] + [[q for q in mine if q != p] for p in mine]
    baseline = max(without, key=key)
    assert key(baseline)[0] > key(without[0])[0]  # 只丟 bad 就比不動好
    change = probs(signed[best], 30.0) - probs(baseline, 30.0)
    assert row["drop"] == best
    assert row["delta"] == pytest.approx(key(signed[best])[0] - key(baseline)[0])
    assert row["gain_cat"] == CATEGORIES[int(change.argmax())]
    assert row["loss_cat"] == (CATEGORIES[int(change.argmin())] if change.min() < 0 else None)
```

`tests/test_analysis_weekly_run.py`：

`PARAMS` 改為：

```python
PARAMS = {"valuation": {"method": "g"}, "matchup": {"variance_scale": 2.0, "week_spread": 1.0}}
```

`test_run_skips` 中「no matchup block」那行斷言與其後的 `params.write_text(json.dumps(PARAMS))` 之間插入，變成：

```python
    assert run(env).message == "skipped: params.json has no matchup block; run nba-analysis backtest-matchup"
    params.write_text(json.dumps({"valuation": {"method": "g"}, "matchup": {"variance_scale": 2.0}}))  # 舊版區塊
    assert run(env).message == ("skipped: params.json matchup block has no week_spread; "
                                "run nba-analysis backtest-matchup")
    params.write_text(json.dumps(PARAMS))
```

`test_run_raises_on_invalid_schedule` 之前新增：

```python
@pytest.mark.parametrize("spread", [-0.5, "wide", None, float("nan")])
def test_run_rejects_invalid_week_spread(env, spread):
    conn, p = env
    p["params.json"].write_text(json.dumps({"valuation": {"method": "g"},
                                            "matchup": {"variance_scale": 2.0, "week_spread": spread}}))
    with pytest.raises(ValueError, match="params.json is invalid"):
        run(env)
    assert count(conn, "matchup_run") == 0
```

`tests/test_analysis_backtest_matchup.py`：

import 區塊加 `import pytest`（放在 `import pandas as pd` 之後）。

`tiny_season` 的 `return bmx.SeasonInputs(...)` 最後兩行改為（`team_at` 要涵蓋 7 個檢查點）：

```python
        actual={d: dict(rows) for d in days},
        team_at={w[c]: dict.fromkeys(ids, "1") for w in weeks for c in bmx.WEEK_CHECKPOINTS}, tau2=np.ones(C))
```

`test_league_samples_perfect_projection_beats_baseline` 的 `assert set(out) == set(bmx.CHECKPOINTS)` 改為：

```python
    assert set(out) == set(bmx.WEEK_CHECKPOINTS) == set(range(7)) and set(bmx.CHECKPOINTS) <= set(out)
```

`test_checkpoint_after_three_days_uses_actual` 最後新增一行，並在它之後新增一個測試：

```python
    assert (out[6][0] != 0).any()  # 最後一天開始前：前 6 天用實際


def test_season_inputs_rejects_weeks_that_are_not_seven_days():
    weeks = pd.DataFrame({"season": [2026, 2026], "week_num": [1, 2], "start_date": [START, START + timedelta(days=7)],
                          "end_date": [START + timedelta(days=6), START + timedelta(days=12)]})  # 第 2 週只有 6 天
    with pytest.raises(ValueError, match="not 7 days"):
        bmx.season_inputs(None, None, START, 2026, None, 20, None, None, weeks)
```

`test_run_backtest_matchup_end_to_end` 的最後一行 `assert text.count("## 本週勝率：") == 2` 換成：

```python
    assert text.count("## 本週勝率：") == 7 and "## 各放寬係數 a 的本週勝率池化 Brier" in text
    assert summary["week_spread"] in bmx.WEEK_SPREAD_GRID
```

`_stub` 的 docstring 改為：

```python
    """每次呼叫 league_samples 依序回傳 sims 中的 {檢查點: (z, actual)}（WEEK_CHECKPOINTS 每個都要有）。"""
```

`_overconfident` 整段換成以下兩個函式：

```python
def _overconfident(seed: int, c: int = 0, n: int = 3000, true_k: float = 3.0, shared: bool = False, rho: float = 0.0):
    """n 組配對 × 11 類，各類實際勝率 ＝ Φ(z / √true_k)：k = 1 時預測過度極端。
    shared 為真時同一組配對的 11 類共用同一個亂數（類別完全正相關）：各類的勝率仍準，但本週勝負不再是獨立加總。
    rho > 0 時 11 類共用一個占變異 rho × f² 的整隊衝擊（f ＝ 檢查點 c 尚未發生的天數比例）：各類勝率仍準，
    但越接近週初，本週勝負越比獨立加總難預測（amendment spec §3.1a 的情境）。"""
    rng = np.random.default_rng(seed)
    z = rng.normal(0, 2.0, (n, C))
    if shared:
        return z, (rng.uniform(size=(n, 1)) < norm.cdf(z / np.sqrt(true_k))).astype(float)
    r = rho * ((bmx.WEEK_DAYS - c) / bmx.WEEK_DAYS) ** 2
    latent = z / np.sqrt(true_k) + np.sqrt(r) * rng.normal(size=(n, 1)) + np.sqrt(1 - r) * rng.normal(size=(n, C))
    return z, (latent > 0).astype(float)


def _season(seed: int, **kw) -> dict:
    """一季的 league_samples 替身：WEEK_CHECKPOINTS 每個檢查點各一組 _overconfident。"""
    return {c: _overconfident(seed + c, c, **kw) for c in bmx.WEEK_CHECKPOINTS}
```

`test_run_backtest_matchup_picks_k_and_writes_block` 整段換成：

```python
def test_run_backtest_matchup_picks_k_and_writes_block(monkeypatch, tmp_path):
    params = _params(tmp_path)
    _stub(monkeypatch, [_season(0), _season(100)])  # 類別之間獨立：不需要放寬
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params, date(2026, 10, 4),
                                                       (2025, 2026), leagues=1)
    assert passed and summary["variance_scale"] in (2.5, 3.0, 4.0) and summary["week_spread"] == 0.0
    saved = json.loads(params.read_text())
    assert saved["matchup"] == {"variance_scale": summary["variance_scale"], "week_spread": 0.0,
                                "report": "docs/backtests/2026-10-04-matchup-calibration.md"}
    assert saved["moves"] == {"variance_scale": 3.0, "report": "r.md"} and "projection" in saved
    text = report.read_text()
    assert "跨季檢查" in text and "k ＝ 1" in text and "池化" in text
    assert text.count("## 檢查點：") == 2 and text.count("## 本週勝率：") == 7 and "選定 a ＝ 0.0" in text
    assert "第 7 天開始前（前 6 天用實際）" in text
    assert summary["category_passed"] and summary["week_passed"] and "- 本週勝率：通過" in text
```

`test_run_backtest_matchup_leaves_params_untouched_when_failing` 的 `_stub(...)` 那行改為：

```python
    _stub(monkeypatch, [dict.fromkeys(bmx.WEEK_CHECKPOINTS, bad), dict.fromkeys(bmx.WEEK_CHECKPOINTS, bad)])
```

`test_week_bias_fails_even_when_categories_pass` 的 `_stub(...)`（兩行）改為：

```python
    _stub(monkeypatch, [_season(0, shared=True), _season(100, shared=True)])  # 任何 a 都救不回來
```

檔尾新增：

```python


def test_week_spread_fixes_overconfident_week_start(monkeypatch, tmp_path):
    # 整隊衝擊隨 f² 變大：a ＝ 0 時週初明顯偏差；選出的 a 讓 7 個檢查點都通過，並寫入 week_spread
    params = _params(tmp_path)
    _stub(monkeypatch, [_season(0, rho=0.6), _season(100, rho=0.6)])
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params,
                                                       date(2026, 10, 4), (2025, 2026), leagues=1)
    assert passed and summary["week_spread"] >= 1.5
    assert json.loads(params.read_text())["matchup"]["week_spread"] == summary["week_spread"]
    assert f"選定 a ＝ {summary['week_spread']}" in report.read_text()


def test_without_spread_the_same_samples_fail(monkeypatch, tmp_path):
    params = _params(tmp_path)
    before = params.read_text()
    monkeypatch.setattr(bmx, "WEEK_SPREAD_GRID", (0.0,))
    _stub(monkeypatch, [_season(0, rho=0.6), _season(100, rho=0.6)])
    summary, passed, report = bmx.run_backtest_matchup(None, tmp_path / "docs" / "backtests", params,
                                                       date(2026, 10, 4), (2025, 2026), leagues=1)
    assert summary["category_passed"] and not summary["week_passed"] and not passed
    assert params.read_text() == before
    assert "## 本週勝率：週初（全部用預測）（k_W ＝" in report.read_text()


def test_best_spread_ties_pick_the_smallest():
    # z 全為 0：任何 a 的 W 都是 0.5，Brier 相同，取最小的 a
    rng = np.random.default_rng(0)
    samples = {2026: {c: (np.zeros((50, C)), rng.integers(0, 2, (50, C)).astype(float)) for c in bmx.WEEK_CHECKPOINTS}}
    assert bmx._best_spread(samples, [2026], 2.5) == 0.0
```

（參考數字，計畫撰寫時以本 task 的實作試跑：k* 皆為 3.0。獨立類別（`_season(0)`、`_season(100)`）各 a 的池化 Brier 為 0.18507（a ＝ 0）、0.18515（0.25）…0.19023（4），選 a ＝ 0、7 個檢查點最大分位差距 ≤ 0.05。`rho=0.6` 時 a ＝ 0 週初差距 0.153（明顯偏差），選 a ＝ 3.0、最大差距 0.054，全部通過。`shared=True` 時選 a ＝ 4.0，第 4–7 天開始前的差距仍有 0.12–0.18，明顯偏差。）

`tests/test_analysis_cli.py` 的 `test_backtest_matchup_exit_code_follows_pass`：

`monkeypatch.setattr(cli, "run_backtest_matchup", ...)` 那段改為：

```python
    monkeypatch.setattr(cli, "run_backtest_matchup", lambda *a: (
        {"variance_scale": 3.0, "week_spread": 1.0, "category_passed": outcome["category"],
         "week_passed": outcome["week"]},
        outcome["category"] and outcome["week"], tmp_path / "r.md"))
```

兩行斷言改為：

```python
    assert "類別勝率通過，但本週勝率明顯偏差（k = 3.0，a = 1.0）；params.json 未更新" in week_failed.output
```

```python
    assert ok.exit_code == 0 and "已更新 matchup 區塊（variance_scale = 3.0，week_spread = 1.0）" in ok.output
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_matchup.py tests/test_analysis_weekly.py tests/test_analysis_weekly_run.py tests/test_analysis_backtest_matchup.py tests/test_analysis_cli.py -q`
Expected: FAIL（`test_analysis_matchup.py` collection error：`ImportError: cannot import name 'week_scale'`；`WeekInputs.__init__() got an unexpected keyword argument 'week_tau2'`；`remaining_fraction` 不存在；`weekly.objective` 參數個數不符；`run` 沒有略過舊版區塊；`bmx.WEEK_CHECKPOINTS` 不存在；CLI 訊息沒有 a）。

- [ ] **Step 3: 實作 `matchup.week_scale`**

`analysis/matchup.py` 檔尾新增：

```python


def week_scale(k: float, spread: float, f: float) -> float:
    """本週勝率用的波動倍數 k_W ＝ k × (1 + a × f²)（amendment spec §3.1a）：k 為類別層級的 k*，a 為放寬係數
    （params.json matchup.week_spread），f 為本週尚未發生的天數 ÷ 本週天數。"""
    return k * (1 + spread * f ** 2)
```

- [ ] **Step 4: 實作 `weekly.py`**

模組 docstring 改為：

```python
"""每週對戰與先發安排（子專案 D，spec docs/superpowers/specs/2026-10-04-weekly-matchup-design.md §4；
目標函數依 docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md §3）。
以本週勝率 W（贏下本週對戰的機率）為目標、W 相同時取預期勝類數 E 較高者：已發生日用實際數據，未發生日用每場預測；
W 的各類勝率用放寬後的 k_W（amendment spec §3.1a），各類勝率、E 與分組仍用 k*；12 隊各以自己為我方算一次。"""
```

import 改為（`json`、`math`、`week_scale` 為新增）：

```python
import json
import math
from dataclasses import dataclass
```

```python
from analysis.matchup import week_scale, week_win_prob, win_probs
```

`WeekInputs` 的 `tau2` 那行之後新增一行：

```python
    week_tau2: np.ndarray                       # k_W × τ²_game，各類；只用於本週勝率 W（amendment spec §3.1a）
```

`build_inputs` 之前新增 `remaining_fraction`，並把 `build_inputs` 的簽名與 docstring 換成：

```python
def remaining_fraction(days: list[date], as_of: date, started: bool) -> float:
    """f（amendment spec §3.1a）＝ 本週尚未發生的天數 ÷ 本週天數。尚未發生 ＝ as_of 之後的日子，加上 as_of 當天
    （在本週內且 started 為假，即當天還沒有任何逐場紀錄）。與校準回測「第 c + 1 天開始前」的檢查點一致：週初為 1。"""
    left = sum(d > as_of for d in days) + (as_of in days and not started)
    return left / len(days)


def build_inputs(week: LeagueWeek, as_of: date, league: League, opponents: dict[str, str], proj: pd.DataFrame,
                 values: pd.DataFrame, players: pd.DataFrame, schedule: pd.DataFrame, games: pd.DataFrame,
                 adjustments: pd.DataFrame, tau2: np.ndarray, week_spread: float) -> WeekInputs:
    """整理一週的計算輸入（spec §3.3、§4.1）。schedule 為 mart.fct_team_game（含未開打），games 為 fct_player_game 逐場，
    adjustments 為 active_adjustments 的結果，tau2 為 k_D × τ²_game；week_spread 為放寬係數 a，
    week_tau2 ＝ tau2 × (1 + a × f²)，f 見 remaining_fraction（as_of 當天有上場或 DNP 紀錄即視為已發生）。"""
```

`build_inputs` 內，`eligibility = {...}` 那行之前新增：

```python
    f = remaining_fraction(week.days, as_of, as_of in actual or as_of in dnp)
```

`return WeekInputs(...)` 中 `tau2=...` 那行之後新增：

```python
        week_tau2=week_scale(1.0, week_spread, f) * np.asarray(tau2, dtype=float),  # tau2 已含 k*
```

`category_probs` 與 `objective` 整段換成：

```python
def _probs(inp: WeekInputs, a: Totals, b: Totals, tau2: np.ndarray) -> np.ndarray:
    """不確定性只來自未發生的場次；雙方都沒有剩餘場次時依實際數據判定。"""
    if a.remaining + b.remaining == 0:
        return outcomes(a.actual, b.actual)
    return win_probs(linear(a.actual + a.future, inp.pct), a.remaining,
                     linear(b.actual + b.future, inp.pct), b.remaining, tau2)


def category_probs(inp: WeekInputs, a: Totals, b: Totals) -> np.ndarray:
    """A 對 B 各類勝率（spec §4.2），用 k*：顯示、分組、E 與改善／變差類別都用它。"""
    return _probs(inp, a, b, inp.tau2)


def objective(inp: WeekInputs, a: Totals, b: Totals) -> tuple[float, float]:
    """目標函數（amendment spec §3.2）：(本週勝率 W, 預期勝類數 E)，以 tuple 比較即「W 優先、W 相同時比 E」。
    W 的各類勝率用 k_W（inp.week_tau2，§3.1a），E 用 k*（inp.tau2）。"""
    return float(week_win_prob(_probs(inp, a, b, inp.week_tau2))), float(category_probs(inp, a, b).sum())
```

`recommend` 內 `score` 的回傳改為：

```python
            return objective(inp, _totals(inp, trial), theirs)
```

`streams` 整段換成：

```python
def streams(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]], theirs: Totals) -> pd.DataFrame:
    """Streaming（amendment spec §3.2）。plan 為我方依價值排的陣容；新簽球員從 as_of + 1 起才上場，剩餘場次為 0 的自由球員不列。
    ΔW(f) ＝ W(簽 f 丟 p*) − B；p* 為使簽 f 後 W 最大（W 相同時 E 較高）的可丟球員，B ＝ max(W 不動, max_p W(只丟 p))
    （只丟人就能得到的改善不算在 f 頭上）。比較都用 objective：W 優先（用 k_W）、W 相同時比 E（用 k*）。
    第 1 步：f 的剩餘場次全部先發、p 的剩餘先發全部移除，依簽 f 後的最佳 (W, E) 取前 STREAM_SHORTLIST 名自由球員（基準相同，不影響排序）；
    第 2 步：這些人 × 每位可丟球員，受影響的日子依價值重排後重算；只丟 p 同樣依價值重排，每位 p 算一次。
    只列 ΔW ≥ STREAM_MIN_DELTA 的前 STREAM_TOP 名，依 ΔW 由大到小；改善／變差最多的類別為各類勝率（k*）相對於達成 B 的那個陣容的變化。"""
    future = [d for d in inp.days if d > inp.as_of]
    open_days = {f: [d for d in future if f in inp.scheduled.get(d, ()) and inp.available(f, d)]
                 for f in inp.free_agents if f in inp.per_game}
    fa = [f for f, days in open_days.items() if days]
    if not fa or not ids:
        return _no_streams()
    base = _totals(inp, plan)
    add_games = np.array([len(open_days[f]) for f in fa], dtype=float)
    drop_games = np.array([sum(p in plan[d] for d in future) for p in ids], dtype=float)
    add = np.array([inp.per_game[f] for f in fa]) * add_games[:, None]
    drop = np.array([inp.per_game.get(p, _ZERO) for p in ids]) * drop_games[:, None]
    total = base.actual + base.future + add[:, None, :] - drop[None, :, :]
    n = base.remaining + add_games[:, None] - drop_games[None, :]
    mine_x, theirs_x = linear(total, inp.pct), linear(theirs.actual + theirs.future, inp.pct)
    rough_w = week_win_prob(win_probs(mine_x, n, theirs_x, theirs.remaining, inp.week_tau2))
    rough_e = win_probs(mine_x, n, theirs_x, theirs.remaining, inp.tau2).sum(axis=-1)
    best_rough = [max(zip(rough_w[i], rough_e[i])) for i in range(len(fa))]

    def relined(roster: list[str], days) -> Totals:
        trial = dict(plan)
        for d in days:
            trial[d] = by_value(_candidates(inp, roster, d), inp.rank, inp.eligibility)
        return _totals(inp, trial)

    without = [base] + [relined([q for q in ids if q != p], [d for d in future if p in plan[d]]) for p in ids]
    baseline = max(without, key=lambda t: objective(inp, t, theirs))
    base_w, base_probs = objective(inp, baseline, theirs)[0], category_probs(inp, baseline, theirs)
    rows = []
    for i in sorted(range(len(fa)), key=lambda j: (-best_rough[j][0], -best_rough[j][1]))[:STREAM_SHORTLIST]:
        f = fa[i]
        signed = [relined([q for q in ids if q != p] + [f], [d for d in future if p in plan[d] or d in open_days[f]])
                  for p in ids]
        scores = [objective(inp, t, theirs) for t in signed]
        best = max(range(len(ids)), key=scores.__getitem__)
        rows.append({"add": f, "drop": ids[best], "add_games": len(open_days[f]), "delta": scores[best][0] - base_w,
                     "change": category_probs(inp, signed[best], theirs) - base_probs})
    out = pd.DataFrame(rows).sort_values("delta", ascending=False, kind="mergesort")
    out = out[out["delta"] >= STREAM_MIN_DELTA].head(STREAM_TOP).reset_index(drop=True)
    out["gain_cat"] = pd.Series([CATEGORIES[int(c.argmax())] if c.max() > 0 else None for c in out["change"]],
                                dtype=object, index=out.index)
    out["loss_cat"] = pd.Series([CATEGORIES[int(c.argmin())] if c.min() < 0 else None for c in out["change"]],
                                dtype=object, index=out.index)
    return out[STREAM_COLUMNS]
```

`team_week` 中 `w, e = objective(probs)` 改為：

```python
    w, e = objective(inp, mine, theirs)
```

`run` 之前新增：

```python
def load_week_spread(path: Path) -> float | None:
    """params.json 的 matchup.week_spread（放寬係數 a，amendment spec §3.1a）；matchup 區塊沒有這個鍵時為 None。
    呼叫前須已用 load_moves_params 確認檔案與 matchup 區塊存在。"""
    block = json.loads(path.read_text())["matchup"]
    if "week_spread" not in block:
        return None
    try:
        spread = float(block["week_spread"])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"params.json is invalid: {type(exc).__name__}: {exc}") from exc
    if not math.isfinite(spread) or spread < 0:
        raise ValueError("params.json is invalid: matchup.week_spread must be a non-negative number")
    return spread
```

`run` 的 docstring 中「params.json 的 matchup 區塊或該季預測不存在」改為「params.json 的 matchup 區塊（含 week_spread）或該季預測不存在」。`run` 內「no matchup block」的 `return` 之後新增：

```python
    week_spread = load_week_spread(params_path)
    if week_spread is None:
        return RunResult(False, "skipped: params.json matchup block has no week_spread; run nba-analysis backtest-matchup")
```

`build_inputs(...)` 呼叫的最後一行改為：

```python
                       variance_scale * game_variance(window), week_spread)
```

- [ ] **Step 5: 實作 `backtest_matchup.py`**

模組 docstring 第二行改為：

```python
另於每一天開始前檢查本週勝率，並選放寬係數 a（amendment spec §3.1a、§3.4）。"""
```

import 改為：

```python
from analysis.matchup import week_scale, week_win_prob
```

`CHECKPOINTS`、`CHECKPOINT_NAMES` 兩行換成：

```python
WEEK_DAYS = 7                              # mart.dim_fantasy_week 每週 7 天（週一到週日）
CHECKPOINTS = (0, 3)                       # 類別層級（選 k）：週初與第 4 天開始前
WEEK_CHECKPOINTS = tuple(range(WEEK_DAYS))  # 本週勝率：每一天開始前（含 CHECKPOINTS）
WEEK_SPREAD_GRID = (0.0, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0)
CHECKPOINT_NAMES = {0: "週初（全部用預測）"} | {c: f"第 {c + 1} 天開始前（前 {c} 天用實際）" for c in range(1, WEEK_DAYS)}
```

（`CHECKPOINT_NAMES[3]` 仍是「第 4 天開始前（前 3 天用實際）」，類別層級的報告文字不變。）

`season_inputs`：docstring 改為下列兩行；原本在函式中段的 `w = ...`、`weeks = [...]` 三行移到最前面並加上檢查；`team_at` 改涵蓋 `WEEK_CHECKPOINTS`。函式開頭到 `proj = project(...)` 為：

```python
    """一季的回測輸入：A 以開幕日為 as_of 的季前預測（同 C §6），τ² 與 ḡ 用該季之前的訓練窗口。
    本週勝率的檢查點以 f ＝ (WEEK_DAYS − c) ÷ WEEK_DAYS 計算，所以每週都必須是 WEEK_DAYS 天，否則拋出 ValueError。"""
    w = fantasy_weeks[fantasy_weeks["season"] == season].sort_values("week_num")
    weeks = [[r.start_date + timedelta(days=i) for i in range((r.end_date - r.start_date).days + 1)]
             for r in w.itertuples(index=False)]
    if any(len(days) != WEEK_DAYS for days in weeks):
        raise ValueError(f"mart.dim_fantasy_week season {season} has a week that is not {WEEK_DAYS} days; "
                         "weekly win probability checkpoints assume 7-day weeks")
    proj = project(games, bios, opener, season, params)
```

`team_at` 那兩行改為：

```python
    team_at = {days[c]: first | this[this["game_date"] < days[c]].groupby("player_id")["team_id"].last().to_dict()
               for days in weeks for c in WEEK_CHECKPOINTS}
```

`league_samples`：docstring 第二行改為

```python
    回傳 WEEK_CHECKPOINTS 每個檢查點的 (z, 實際結果)，形狀皆為 (配對數, 11 類)；z ＝ (μ_A − μ_B) / √((n_A + n_B)·τ²_game)（k = 1）。
```

`zs`、`results` 的初始化與最後的 `return` 中的 `CHECKPOINTS` 都改為 `WEEK_CHECKPOINTS`；檢查點迴圈改為下列兩行開頭（刪掉 `if c >= len(days): continue`，週長已由 `season_inputs` 保證）：

```python
        for c in WEEK_CHECKPOINTS:
            team_of = season.team_at[days[c]]
```

`run_backtest_matchup` 之前新增：

```python
def _week_fit(samples: dict, seasons, c: int, k: float, spread: float) -> tuple[np.ndarray, np.ndarray]:
    """檢查點 c 的 (本週勝率 W, 該週實際勝負)，每組配對一筆；W 的各類勝率用 Φ(z / √k_W)，k_W ＝ week_scale(k, a, f)，
    f ＝ (WEEK_DAYS − c) ÷ WEEK_DAYS（第 c + 1 天開始前尚未發生的天數比例）。"""
    z, actual = _stack(samples, seasons, [c])
    return week_win_prob(_probs(z, week_scale(k, spread, (WEEK_DAYS - c) / WEEK_DAYS))), week_outcomes(actual)


def _week_brier(samples: dict, seasons, k: float, spread: float) -> float:
    """所有 WEEK_CHECKPOINTS、所有季池化的本週勝率 Brier。"""
    fits = [_week_fit(samples, seasons, c, k, spread) for c in WEEK_CHECKPOINTS]
    return float(np.mean((np.concatenate([w for w, _ in fits]) - np.concatenate([o for _, o in fits])) ** 2))


def _best_spread(samples: dict, seasons, k: float) -> float:
    """WEEK_SPREAD_GRID 中池化本週勝率 Brier 最小者；同分取較小的 a（amendment spec §3.4）。"""
    return min(WEEK_SPREAD_GRID, key=lambda a: (_week_brier(samples, seasons, k, a), a))
```

`run_backtest_matchup` 的 docstring 換成：

```python
    """指標、k 選法、跨季檢查與通過條件同 C §6（K_GRID 相同），兩個檢查點池化選 k，並分檢查點列出 Brier 與 10 分位校準。
    本週勝率（amendment spec §3.1a、§3.4）：k 沿用 k*；WEEK_CHECKPOINTS 每個檢查點的每組配對以 k_W ＝ k* × (1 + a × f²)
    算 W、與該週實際勝負比對，a 取 WEEK_SPREAD_GRID 中池化 Brier 最小者；選出的 a 下每個檢查點（所有季池化）都不得明顯偏差，
    判定同類別層級；不影響 k 的選法。類別層級與本週勝率都通過時才把 matchup 區塊（variance_scale、week_spread、report）
    合併寫入 params.json；任一未通過不動。回傳 (摘要, 兩者皆通過, 報告路徑)；摘要的 category_passed／week_passed
    分別記錄兩項判定，week_spread 為選出的 a。"""
```

函式內 `samples[t] = {...}` 的 `for c in CHECKPOINTS}` 改為 `for c in WEEK_CHECKPOINTS}`（類別層級的 `_pool(...)` 呼叫都用預設的 `CHECKPOINTS`，不動）。

`week_sections, week_ok = [], True` 起到 `week_ok &= wpass` 的整段換成：

```python
    spread = _best_spread(samples, targets, k_star)
    week_sections, week_ok = [], True
    for c in WEEK_CHECKPOINTS:
        w, o = _week_fit(samples, targets, c, k_star, spread)
        wt, wb, wbase, wpass = calibration(w, o)
        k_w = week_scale(k_star, spread, (WEEK_DAYS - c) / WEEK_DAYS)
        week_sections += [f"## 本週勝率：{CHECKPOINT_NAMES[c]}（k_W ＝ {k_w:.3f}；樣本數 {len(w)}；Brier {wb:.4f}；"
                          f"基準 Brier {wbase:.4f}；{'通過' if wpass else '明顯偏差'}）", _table(wt)]
        week_ok &= wpass
```

報告內容的修改（其餘行不變）：

- `"- 雙方陣容依每場排名排先發（最大匹配）；檢查點為週初與第 4 天開始前",` 改為

```python
        "- 雙方陣容依每場排名排先發（最大匹配）；類別層級的檢查點為週初與第 4 天開始前，本週勝率另於每一天開始前檢查",
```

- `"## 本週勝率檢查",` 之後到 `*week_sections,`（含）換成：

```python
        "## 本週勝率檢查",
        f"- 本週勝率 W ＝ P(贏的類別數 ≥ {len(CATEGORIES) // 2 + 1})，各類勝率 Φ(z / √k_W) 視為獨立，以 Poisson-binomial 分布計算；"
        "k_W ＝ k* × (1 + a × f²)，f ＝ 本週尚未發生的天數 ÷ 本週天數（週初為 1）。",
        "- 實際結果：該週贏的類別多於輸的記 1、少於記 0、相同記 0.5（平手的類別不算贏也不算輸）。",
        f"- 樣本為每組配對一筆，每一天開始前各一個檢查點（共 {len(WEEK_CHECKPOINTS)} 個）、所有季池化；"
        "k* 沿用上面以類別層級選出的值，a 由下表選出。",
        f"## 各放寬係數 a 的本週勝率池化 Brier（{len(WEEK_CHECKPOINTS)} 個檢查點、所有季；基準為一律預測 0.5）",
        _table(pd.DataFrame({"a": WEEK_SPREAD_GRID,
                             "Brier": [_week_brier(samples, targets, k_star, a) for a in WEEK_SPREAD_GRID]})),
        f"選定 a ＝ {spread}（同分取較小的 a）。",
        *week_sections,
```

- 判定段的「本週勝率」兩行換成：

```python
        f"- 本週勝率：{'通過' if week_ok else '明顯偏差'}。在選定的 a ＝ {spread} 下，每個檢查點皆須無任一分位"
        f"（樣本 ≥ {MIN_BIN}）差距超過 {MAX_GAP}，且 Brier 優於基準。",
```

- 未通過說明中的「params.json 未更新（沿用現有 k），」改為「params.json 未更新（沿用現有 k 與 a），」。

寫入與摘要：

```python
    if passed:
        block = {"variance_scale": k_star, "week_spread": spread,
                 "report": str(report_path.relative_to(params_path.parent.parent))}
        params_path.write_text(json.dumps(raw | {"matchup": block}, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    summary = {"variance_scale": k_star, "week_spread": spread, "brier": brier, "baseline": base,
               "max_gap": float(table["gap"].max()),
               "category_passed": category_ok, "week_passed": week_ok, "passed": passed}
    return summary, passed, report_path
```

- [ ] **Step 6: 實作 CLI**

`analysis/cli.py` 的 `backtest_matchup_cmd`：docstring 與最後兩個輸出換成：

```python
    """每週對戰勝率校準：隨機聯盟 × 歷史逐日資料，於週初與第 4 天開始前選波動倍數 k，再於每一天開始前檢查本週勝率並選放寬係數 a，
    報告寫到 docs/backtests/；類別層級與本週勝率都通過時更新 params.json 的 matchup 區塊。"""
```

```python
    if not passed:
        _fail(f"類別勝率通過，但本週勝率明顯偏差（k = {summary['variance_scale']}，a = {summary['week_spread']}）；"
              f"params.json 未更新，請決定下一步；見 {report}")
    typer.echo(f"params.json 已更新 matchup 區塊（variance_scale = {summary['variance_scale']}，"
               f"week_spread = {summary['week_spread']}）；報告 → {report}")
```

- [ ] **Step 7: 文件**

`README.md`（四處，用字串取代，其餘文字不動）：

- 「`nba update`」段落中 ``名單檔、`league.json`、`params.json` 的 `matchup` 區塊或該季預測不存在`` 改為 ``名單檔、`league.json`、`params.json` 的 `matchup` 區塊（含 `week_spread`）或該季預測不存在``。
- 指令表 `backtest-matchup` 那一列整列換成：

```
| `venv/bin/nba-analysis backtest-matchup` | 每週對戰勝率校準（隨機聯盟 × 歷史逐日資料）：以週初與第 4 天開始前兩個檢查點選 D 的波動倍數 k，再於每一天開始前（7 個檢查點）檢查本週勝率（每組配對的 W 對該週實際勝負），並選放寬係數 a（k_W ＝ k × (1 + a × f²)，f 為本週尚未發生的天數比例；取池化 Brier 最小者），報告寫到 `docs/backtests/`；類別層級與本週勝率都通過時才把 `matchup.variance_scale`、`matchup.week_spread` 寫入 `params.json`（兩者都 commit）；任一明顯偏差時結束碼 1、`params.json` 不動（沿用現有 k 與 a） |
```

- 指令表 `matchup --season 2027` 那一列：``本週勝率（`matchup_team.win_prob_week`，對手未定為 NULL）`` 改為 ``本週勝率（`matchup_team.win_prob_week`，對手未定為 NULL；各類勝率改用放寬後的 k_W ＝ k × (1 + a × f²)，a 為 `matchup.week_spread`、f 為本週尚未發生的天數比例，越接近週初越保守）``；``需要 `params.json` 的 `matchup` 區塊；`` 改為 ``需要 `params.json` 的 `matchup` 區塊（含 `variance_scale` 與 `week_spread`）；``。
- 「每季開幕前」段落中 ``（`nba-analysis moves` 需要 `moves` 區塊，`nba-analysis matchup` 需要 `matchup` 區塊）`` 改為 ``（`nba-analysis moves` 需要 `moves` 區塊，`nba-analysis matchup` 需要含 `week_spread` 的 `matchup` 區塊）``。

`docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md` 第 4 行 `- 狀態：設計中（§3.1a 追加；其餘已實作（分析端））` 改為：

```
- 狀態：已實作（分析端）
```

- [ ] **Step 8: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_matchup.py tests/test_analysis_weekly.py tests/test_analysis_weekly_run.py tests/test_analysis_backtest_matchup.py tests/test_analysis_cli.py -q`
Expected: PASS。

再跑全套：`venv/bin/pytest -q`，Expected: 全數 PASS（計畫撰寫時試跑為 408 passed）。最後確認 `analysis` 沒有 import `ingest`：

Run: `grep -rn "ingest" analysis/*.py`
Expected: 沒有任何輸出。

- [ ] **Step 9: Commit**

```bash
git add analysis/matchup.py analysis/weekly.py analysis/backtest_matchup.py analysis/cli.py README.md \
  tests/test_analysis_matchup.py tests/test_analysis_weekly.py tests/test_analysis_weekly_run.py \
  tests/test_analysis_backtest_matchup.py tests/test_analysis_cli.py \
  docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md
git commit -m "feat(matchup): widen weekly win probability by days left (week_spread)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## 交付後（controller／使用者執行，不派 subagent）

- [ ] **實際重跑校準（controller，在 `feat/matchup-win-probability` 上，Task 6 完成後）**

2026-10-04 依 Task 5 跑過一次：類別層級通過、本週勝率週初明顯偏差，報告未 commit、`params.json` 未動，因此有 Task 6。Task 6 完成後重跑：

Run: `venv/bin/nba-analysis backtest-matchup`（只讀 dev DB 的 mart；寫 `docs/backtests/YYYY-MM-DD-matchup-calibration.md`，若當天已有同名報告會覆寫；通過時寫 `projections/params.json`；7 個檢查點，產生樣本的時間約為先前的 2.5 倍）
- 結束碼 0：commit 報告與 `params.json`（`chore(matchup): recalibrate with weekly win probability spread`，結尾加 Co-Authored-By 行）。`matchup` 區塊一定會多出 `week_spread`；依 2026-10-04 的 dev 試算，a 預期落在 0.5–1。
- 結束碼 1、訊息「類別勝率通過，但本週勝率明顯偏差（k = …，a = …）」：**停下**，把報告中 a 的 Brier 表與 7 張「本週勝率」分位表給使用者決定（spec §3.4）；`params.json` 未動，報告先不 commit。
- 結束碼 1、訊息「對戰勝率校準明顯偏差」：類別層級失敗（與本次修改無關的回歸），**停下**回報。
- 這一步通過並 commit 之前，branch 上的 `params.json` 沒有 `week_spread`，`nba-analysis matchup` 會略過（Task 6 的設計）；**merge 前必須完成**，否則 merge 後 `nba update` 每天都會略過 matchup。

- [ ] **dev DB 與第一份結果（使用者，merge 後）**

執行 `venv/bin/nba db up`（套用 `0008`），再執行 `venv/bin/nba-analysis matchup --season 2027`（`params.json` 須已有上一步寫入的 `week_spread`），讓最新一次 `matchup_run` 有 `win_prob_week` 與 ΔW；之後 `nba update` 每天自動執行。在這之前，舊的執行 `win_prob_week` 為 NULL、`matchup_stream.delta` 仍是 ΔE；API 只讀最新一次執行，所以 API 端上線前要先重跑一次。

---

## 待使用者確認

1. **很小的 ΔW 是否列出**：spec 規定只列 ΔW > 0。接近穩贏或必輸的週，簽人可能只讓 W 增加 0.0004 之類，終端機與網頁會顯示「+0.0%」。本計畫照 spec 列出（只排除 1e-12 以下的浮點誤差）；若希望設門檻（例如 ΔW ≥ 0.001，即顯示至少 +0.1%），需要你決定門檻值。**已決定：ΔW ≥ 0.001（使用者 2026-10-04）。**
2. **本週勝率明顯偏差時的 `params.json`**：依你的偏好，類別層級或本週勝率任一未通過都不寫 `params.json`。這代表本週勝率失敗時，`params.json` 保留目前的 `matchup.variance_scale = 2.5`（舊報告），`nba-analysis matchup` 與 `nba update` 照常以 2.5 執行、網頁照常顯示本週勝率，直到你決定下一步；若你希望本週勝率失敗時乾脆停用對戰頁的本週勝率（或停掉 `matchup`），需要另外決定。

---

## 待使用者確認（Task 6）

1. **舊版 `matchup` 區塊（沒有 `week_spread`）時略過，而不是當作 a ＝ 0 照跑**：本計畫依指示略過，與缺整個區塊時一致。影響：若重跑校準未通過，`params.json` 不會有 `week_spread`，merge 後 `nba update` 的 matchup 會每天略過、網頁停在最後一次結果；改成 a ＝ 0 照跑則會繼續顯示週初過度自信的本週勝率。
2. **晚上執行時 `as_of` 當天整天算「已發生」**：只要當天已有任何逐場紀錄（上場或 DNP）就算已發生，f 會比實際略小、W 略偏自信；早上（當天還沒開打）執行則與回測完全一致。若要更細（例如依當天已結束的場次比例），屬於需求變更。
3. **是否記錄 a**：spec 沒有要求，`matchup_run` 只存 `variance_scale`、終端機摘要只顯示 k。若希望事後能追查某次結果用的是哪個 a，需要加 migration 欄位，或至少在摘要多顯示「a = …」；本計畫不做。
4. **14 天的週（第 7、17 週）**：f 依 spec 用本週天數計算（14 天週的週初也是 f ＝ 1、k_W ＝ k* × (1 + a)），但回測只有 7 天週，14 天週的放寬幅度沒有被校準檢查涵蓋。
