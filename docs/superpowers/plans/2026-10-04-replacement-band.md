# 拍賣金額改以「同級區間」定替補線 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 拍賣金額的替補線改依分數決定：L ＝ v₁₅₆ ＋ δ，總分與第 156 名相差不超過 δ 的球員都是 $1（含第 156 名以後），高於 L 的人分配其餘 $2400 − 156；δ 由新指令 `nba-analysis calibrate-replacement --season` 以模擬聯盟校準（本週勝率平均變化達 1% 的分數差），寫入 `params.json` 的 `valuation.replacement_delta`，`value` 與季中快照讀取它。

**Architecture:** `analysis/valuation.py` 的 `auction_dollars` 多一個 `delta` 參數（δ ＝ 0 即現行公式），`check_dollars` 改驗新規則，`value_players` 多一個 `replacement_delta`（預設 0.0，只影響金額），並新增 `load_replacement_delta` 讀 `params.json`。新模組 `analysis/replacement.py` 負責校準：從預測算出排名與每類週量，以固定種子模擬「兩隊各 13 人、A 隊換一人」，記錄 |Δ|（總分差）與 |ΔW|（D 的 `week_win_prob`，週初 k_W ＝ k × (1 + a)），依 |Δ| 分組取平均後線性插值到 1% 的交點，寫報告與 `params.json`。`analysis/cli.py` 的 `value`、`analysis/inseason.py` 的 `run` 讀 δ 後傳給 `value_players`；`analysis/backtest.py` 重寫 `params.json` 時保留 δ。

**Tech Stack:** Python 3.12、pandas 3、numpy、scipy（既有依賴）、Typer、pytest（PostgreSQL `nba_test`）。

**Spec:** `docs/superpowers/specs/2026-10-04-replacement-band-design.md`（修訂 `docs/superpowers/specs/2026-10-03-preseason-valuation-design.md` §5.4 的金額公式與 `docs/superpowers/specs/2026-10-03-inseason-update-design.md` §4.4 的金額）。範圍只有 analysis；API 與網頁的 `dollars` 欄位不變。

## Global Constraints

- 從 `main` 開 branch `feat/replacement-band` 實作；不要碰既有的 `feat/daily-cron` branch。
- 一律用 `venv/bin/pytest`、`venv/bin/python`；不新增任何依賴套件（`pyproject.toml` 不動）。
- 測試共用 `nba_test` 資料庫：**同一時間只能有一個 pytest 在跑**。
- 不讀取、不印出 `.env` 的內容。
- 實作者不執行 `nba`／`nba-analysis` 指令、不碰開發用資料庫；實際校準與重算金額見文末「交付後」。
- `analysis` 不 import `ingest`。
- 金額公式（spec §3，逐字）：令 vᵢ 為依總分排序後第 i 名的總分，N ＝ 156（名額），B ＝ $2400：
  - 替補線 L ＝ v_N ＋ δ；同級下限 ＝ v_N − δ。
  - 總分 > L 的球員，金額為 $1 ＋ (vᵢ − L) ÷ Σ(vⱼ − L) × (B − N)，分母 Σ 只加總分 > L 的人。
  - 總分落在 [v_N − δ, L] 之間的球員：$1。
  - 總分 < v_N − δ 的球員：$0。
  - 前 N 人的金額加總為 B；δ ＝ 0 時，結果與現行公式相同。
- δ 的校準（spec §4）：`REPLACEMENT_WIN_IMPACT = 0.01`；用該季預測（有 B 快照時用最新快照，否則用 A；即 `moves.load_projection`）、該季的 τ²（`weekly_variance`，訓練窗口同 `value`）、`params.json` `matchup` 區塊的 k（`variance_scale`）與 a（`week_spread`）；週初 k_W ＝ k × (1 + a)（`week_scale(k, a, 1.0)`）；本週勝率用 `week_win_prob(win_probs(...))`，各類週量用 `weekly_expectation` ＋ `contributions`（命中率基準為估值前 156 名）。
- 模擬常數（計畫定案，寫在 `analysis/replacement.py`）：`SEED = 7`、`LEAGUES = 400`、`SWAPS = 15`、`DRAW_TOP = 200`、`TEAM_SIZE = 13`、`OUT_RANKS = (100, 220)`、`IN_RANKS = (90, 230)`、`BIN_EDGES = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 1.5, 2.0)`。名次從 1 起算、範圍含兩端。
- 執行順序（spec §5）：`backtest` → `backtest-inseason` → `backtest-moves` → `backtest-matchup` → `project` → `calibrate-replacement` → `value`。
- 錯誤訊息（計畫定案，測試會比對）：
  - `calibrate-replacement` 缺 `matchup` 區塊：`params.json has no matchup block; run nba-analysis backtest-matchup`；缺 `week_spread`：`params.json matchup block has no week_spread; run nba-analysis backtest-matchup`；缺預測：沿用 `NoProjectionError` 的 `season <季> 沒有預測，請先執行 nba-analysis project --season <季>`；缺週數：`season <季> has no fantasy weeks; run nba backfill and add fantasy_weeks seed rows`。以上都結束碼 1，`params.json` 與報告都不寫。
  - `value` 缺 δ：`params.json 沒有 valuation.replacement_delta，請先執行 nba-analysis calibrate-replacement --season <季>`（結束碼 1）。
  - 季中快照缺 δ：`RunResult(False, "skipped: params.json has no valuation.replacement_delta; run nba-analysis calibrate-replacement --season <季>")`。
  - δ 無效（負數、字串、null、NaN、inf）：`params.json is invalid: ...`。
- 技術選擇（不改需求）：
  - `value_players(..., replacement_delta=0.0)` 預設 0.0：只用排名的呼叫端（`backtest.compare_methods`、`add_per_game`、`backtest_matchup`、`replacement.run` 自己）不必改；會寫金額的兩處（`value`、季中快照）一律明確傳入讀到的 δ。
  - 依 spec 的閉區間，總分剛好等於 v_N 的第 157 名以後球員也是 $1；這是 δ ＝ 0 時與現行公式唯一可能的差別（現行公式給 $0），真實資料幾乎不會出現浮點完全同分。
  - 沒有人總分 > L（δ 大於前段分差）時，前 N 名平分 B − N，避免除以 0（與現行公式「前 N 名同分」的處理相同）。
  - 交點：每組的橫座標用該組樣本的平均 |Δ|（不是組中點）；第一組之前以 (0, 0) 為起點；取第一個平均 |ΔW| ≥ 1% 的組與前一點線性插值；任何一組都沒達到時拋 `ValueError`、什麼都不寫。分組左開右閉，|Δ| ＝ 0 或 > 2 的樣本不計。
  - 兩隊的 n 都用 13（`win_probs(..., 13, ..., 13, τ)`，與探索腳本相同）。
  - `valuation.replacement_delta` 存未四捨五入的 float。
  - 季中快照缺 δ 時「略過」（與缺 `inseason` 區塊一致，`nba update` 不算錯誤）；`value` 缺 δ 時結束碼 1。
- 不留死碼；沒有用到的 import 一併移除。docstring／註解用繁體中文，與既有檔案風格一致。
- 改 code 的同一個 commit 同步更新會因此失真的文件（README、spec）。
- 每個 commit 結尾加 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`；若實作者所在環境指定了不同的 Co-Authored-By 行，改用環境指定的那一行。

## Review Focus

1. δ ＝ 0（或 δ 大到沒有人高於替補線）：δ ＝ 0 時金額與現行公式逐值相同；沒有人高於 L 時前 156 名平分、不除以 0、加總仍為 $2400（Task 1 `test_zero_delta_matches_previous_formula`、`test_delta_wider_than_spread_splits_extra_evenly`）。
2. 總分剛好等於替補線 L 或同級下限 v_N − δ：兩端都算 $1；略低於下限是 $0（Task 1 `test_band_boundaries_are_inclusive`）。
3. `params.json` 是本次之前的版本（沒有 `replacement_delta`）或值無效：`value` 結束碼 1 並提示 `calibrate-replacement`；季中快照（含 `nba update`）略過、不寫資料、不拋例外；負數、字串、null、NaN 明確報錯（Task 1 `test_load_replacement_delta`；Task 3 `test_value_without_replacement_delta_fails_with_hint`、`test_skips_without_replacement_delta`）。
4. 重跑 `backtest`：`valuation.replacement_delta` 保留、`matchup` 等區塊照舊移除；舊 `params.json` 不存在或內容損毀時照常重寫、不崩（Task 3 `test_run_backtest_keeps_replacement_delta`、`test_kept_valuation_ignores_missing_or_unreadable_params`）。
5. 校準拒絕執行的情況（缺 `matchup` 區塊或 `week_spread`、缺預測、缺週數、平均 |ΔW| 從未達到 1%）：`params.json` 不動、不留下報告；季中有 B 快照時改用剩餘週數（Task 2 `test_run_refuses_*`、`test_run_writes_nothing_when_no_crossing`、`test_run_uses_remaining_weeks_for_inseason_snapshot`）。

## 檔案結構

| 檔案 | 責任 |
|---|---|
| `analysis/valuation.py`（改） | `auction_dollars(delta)`、`check_dollars` 新規則、`value_players(replacement_delta)`、`load_replacement_delta` |
| `analysis/replacement.py`（新） | δ 校準：`swap_samples`、`bin_table`、`crossing`、`calibrate`、`band_ranks`、`render_report`、`run` |
| `analysis/cli.py`（改） | 新指令 `calibrate-replacement`；`value` 讀 δ |
| `analysis/inseason.py`（改） | 季中快照讀 δ |
| `analysis/backtest.py`（改） | `kept_valuation`：重寫 `params.json` 時保留 δ |
| `README.md`（改） | 新指令、`value`／`inseason` 說明、季前執行順序 |
| `docs/superpowers/specs/*.md`（改） | 本 spec 狀態 → 已實作；A、B 兩份 spec 註明金額規則改依本 spec |

---

### Task 1: 金額公式與 `check_dollars`

**Files:**
- Modify: `analysis/valuation.py`
- Test: `tests/test_analysis_valuation.py`

**Interfaces:**
- Consumes: 無。
- Produces:
  - `analysis.valuation.auction_dollars(total_sorted: pd.Series, spots: int = ROSTER_SPOTS, budget: int = BUDGET, delta: float = 0.0) -> np.ndarray`；`delta` 為負數或非有限數時拋 `ValueError("replacement delta must be a non-negative number, ...")`。
  - `analysis.valuation.check_dollars(values: pd.DataFrame, spots: int = ROSTER_SPOTS, budget: int = BUDGET) -> None`：需要 `rank`、`dollars` 欄位。
  - `analysis.valuation.value_players(proj, weeks, method, tau2=None, spots=ROSTER_SPOTS, budget=BUDGET, replacement_delta: float = 0.0) -> pd.DataFrame`（欄位不變，`VALUE_COLUMNS`）。
  - `analysis.valuation.load_replacement_delta(path: Path) -> float | None`：沒有鍵時 None；無效時拋 `ValueError("params.json is invalid: ...")`；呼叫前須已確認檔案存在且有 `valuation` 區塊。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_valuation.py` 檔首 import 改為：

```python
import json

import numpy as np
import pandas as pd
import pytest

from analysis import valuation as va
from analysis.categories import CATEGORIES
```

檔尾追加：

```python
def _old_auction_dollars(total_sorted, spots=156, budget=2400):
    """2026-10-04 之前的公式（替補線固定在第 spots 名），用來確認 δ ＝ 0 時結果不變。"""
    total = total_sorted.to_numpy(dtype=float)
    var = np.clip(total[:spots] - total[spots - 1], 0, None)
    dollars = np.zeros(len(total))
    extra = budget - spots
    dollars[:spots] = 1 + (var / var.sum() * extra if var.sum() > 0 else extra / spots)
    return dollars


def test_zero_delta_matches_previous_formula():
    total = va.value_players(proj(), 25, "z")["total"]
    np.testing.assert_array_equal(va.auction_dollars(total, delta=0.0), _old_auction_dollars(total))


def test_replacement_band_hand_example():
    # 第 4 名 4.5、δ ＝ 0.5：替補線 5.0、同級下限 4.0；超過替補線的 5、2 分攤 11 − 4 ＝ 7
    total = pd.Series([10.0, 7.0, 5.0, 4.5, 4.2, 3.0])
    dollars = va.auction_dollars(total, spots=4, budget=11, delta=0.5)
    np.testing.assert_allclose(dollars, [6.0, 3.0, 1.0, 1.0, 1.0, 0.0])
    assert dollars[:4].sum() == pytest.approx(11)


def test_band_boundaries_are_inclusive():
    # 剛好等於替補線 L（5.0）與同級下限（4.0）的人都是 $1
    total = pd.Series([10.0, 5.0, 4.5, 4.5, 4.0, 3.999])
    dollars = va.auction_dollars(total, spots=3, budget=8, delta=0.5)
    np.testing.assert_allclose(dollars, [6.0, 1.0, 1.0, 1.0, 1.0, 0.0])


def test_delta_wider_than_spread_splits_extra_evenly():
    # 沒有人高於替補線：前 spots 名平分 budget − spots，不除以 0
    dollars = va.auction_dollars(pd.Series([3.0, 2.0, 1.0, 0.0]), spots=2, budget=6, delta=5.0)
    np.testing.assert_allclose(dollars, [3.0, 3.0, 1.0, 1.0])


@pytest.mark.parametrize("delta", [-0.1, float("nan"), float("inf")])
def test_auction_dollars_rejects_bad_delta(delta):
    with pytest.raises(ValueError, match="non-negative"):
        va.auction_dollars(pd.Series([3.0, 2.0, 1.0]), spots=2, budget=4, delta=delta)


def test_value_players_with_delta_pays_band_beyond_spots():
    values = va.value_players(proj(), 25, "z", replacement_delta=0.8)
    va.check_dollars(values)
    top = values[values["rank"] <= 156]
    assert top["dollars"].sum() == pytest.approx(2400)
    assert (top["dollars"] >= 1).all()
    v_n = values.loc[values["rank"] == 156, "total"].iloc[0]
    band = values[(values["total"] >= v_n - 0.8) & (values["total"] <= v_n + 0.8)]
    assert (band["dollars"] == 1.0).all() and (band["rank"] > 156).any()
    assert (values.loc[values["total"] < v_n - 0.8, "dollars"] == 0).all()
    assert values["dollars"].is_monotonic_decreasing
    plain = va.value_players(proj(), 25, "z")
    assert values["dollars"].iloc[0] > plain["dollars"].iloc[0]
    pd.testing.assert_series_equal(values["total"], plain["total"])


def test_check_dollars_rules():
    values = va.value_players(proj(), 25, "z", replacement_delta=0.8)
    below = values["rank"] > 156
    bad = values.copy()
    bad.loc[bad.index[below][0], "dollars"] = 0.5
    with pytest.raises(ValueError, match="\\$0 or \\$1"):
        va.check_dollars(bad)
    bad = values.copy()
    shift = bad.loc[155, "dollars"] - 0.5  # 第 156 名降到 $0.5，差額給第 1 名：加總仍為 2400
    bad.loc[155, "dollars"] = 0.5
    bad.loc[0, "dollars"] += shift
    with pytest.raises(ValueError, match=">= \\$1"):
        va.check_dollars(bad)


def test_load_replacement_delta(tmp_path):
    path = tmp_path / "params.json"
    path.write_text(json.dumps({"valuation": {"method": "g"}}))
    assert va.load_replacement_delta(path) is None
    path.write_text(json.dumps({"valuation": {"method": "g", "replacement_delta": 0.8}}))
    assert va.load_replacement_delta(path) == 0.8
    path.write_text(json.dumps({"valuation": {"method": "g", "replacement_delta": 0}}))
    assert va.load_replacement_delta(path) == 0.0
    for bad in (-0.1, "x", None, "NaN"):
        path.write_text(json.dumps({"valuation": {"method": "g", "replacement_delta": bad}}))
        with pytest.raises(ValueError, match="params.json is invalid"):
            va.load_replacement_delta(path)
```

既有測試不改：`test_auction_dollars_integrity`（δ 預設 0，仍是正好 156 人 ≥ $1）、`test_check_dollars_rejects_bad_totals`（訊息仍含 `2400`）、`test_zero_games_star_keeps_per_game_rank`（δ 預設 0）。

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_valuation.py -q`
Expected: 新測試 FAIL（`auction_dollars() got an unexpected keyword argument 'delta'`、`value_players() got an unexpected keyword argument 'replacement_delta'`、`module 'analysis.valuation' has no attribute 'load_replacement_delta'`）；既有測試 PASS。

- [ ] **Step 3: 實作**

`analysis/valuation.py` 檔首改為：

```python
"""第 2 層：估價（spec §5）。Z／G-score、替補等級、拍賣金額（金額公式依 2026-10-04-replacement-band-design.md §3）。"""
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from analysis.categories import CATEGORIES, NEGATIVE, PCT
```

把整個 `auction_dollars` 與 `check_dollars` 換成：

```python
def auction_dollars(total_sorted: pd.Series, spots: int = ROSTER_SPOTS, budget: int = BUDGET,
                    delta: float = 0.0) -> np.ndarray:
    """拍賣金額（replacement band spec §3）：v_N 為第 spots 名的總分，替補線 L ＝ v_N ＋ δ。
    總分 > L：$1 ＋ (v − L) ÷ Σ(v − L) × (budget − spots)，Σ 只加總分 > L 的人；v_N − δ ≤ 總分 ≤ L：$1（含第 spots 名以後）；
    其餘 $0。沒有人總分 > L 時，前 spots 名平分 budget − spots（與現行公式前 spots 名全部同分時的處理相同）。"""
    if not math.isfinite(delta) or delta < 0:
        raise ValueError(f"replacement delta must be a non-negative number, got {delta}")
    total = total_sorted.to_numpy(dtype=float)
    floor = total[spots - 1]
    above = np.clip(total - (floor + delta), 0, None)
    dollars = np.where(total >= floor - delta, 1.0, 0.0)
    extra = budget - spots
    if above.sum() > 0:
        dollars += above / above.sum() * extra
    else:
        dollars[:spots] += extra / spots
    return dollars


def check_dollars(values: pd.DataFrame, spots: int = ROSTER_SPOTS, budget: int = BUDGET) -> None:
    """金額完整性（replacement band spec §3）：前 spots 名加總為 budget 且每人 ≥ $1；之後的名次只能是 $0 或 $1。"""
    top = values["rank"] <= spots
    total = values.loc[top, "dollars"].sum()
    if abs(total - budget) > 1e-6:
        raise ValueError(f"top {spots} dollars sum to {total:.4f}, expected {budget}")
    if int(top.sum()) != spots or (values.loc[top, "dollars"] < 1).any():
        raise ValueError(f"every player ranked 1..{spots} must have >= $1")
    if not values.loc[~top, "dollars"].isin([0.0, 1.0]).all():
        raise ValueError(f"players ranked below {spots} must have $0 or $1")
```

`value_players` 的簽名與第一行改為（函式本體其餘不動）：

```python
def value_players(proj: pd.DataFrame, weeks: int, method: str, tau2: dict[str, float] | None = None,
                  spots: int = ROSTER_SPOTS, budget: int = BUDGET, replacement_delta: float = 0.0) -> pd.DataFrame:
    """排名與金額；replacement_delta 為同級區間 δ（只影響金額，不影響總分與排名）。"""
```

同一函式內：

```python
    out["dollars"] = auction_dollars(out["total"], spots, budget)
```

改為：

```python
    out["dollars"] = auction_dollars(out["total"], spots, budget, replacement_delta)
```

在 `weekly_variance` 之前新增：

```python
def load_replacement_delta(path: Path) -> float | None:
    """params.json 的 valuation.replacement_delta（replacement band spec §4–§5）；沒有這個鍵時為 None。
    呼叫前須已確認檔案存在且有 valuation 區塊（load_params／load_inseason_params）。"""
    block = json.loads(path.read_text())["valuation"]
    if "replacement_delta" not in block:
        return None
    try:
        delta = float(block["replacement_delta"])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"params.json is invalid: {type(exc).__name__}: {exc}") from exc
    if not math.isfinite(delta) or delta < 0:
        raise ValueError("params.json is invalid: valuation.replacement_delta must be a non-negative number")
    return delta
```

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_valuation.py tests/test_analysis_backtest_layer2.py tests/test_analysis_cli.py tests/test_analysis_inseason_run.py -q`
Expected: 全數 PASS（`value` 與季中快照此時仍用預設 δ ＝ 0，行為不變；`test_value_writes_nothing_when_dollar_check_fails` 斷言的 `dollars sum to` 仍在新訊息 `top 156 dollars sum to ...` 裡）。

- [ ] **Step 5: Commit**

```bash
git add analysis/valuation.py tests/test_analysis_valuation.py
git commit -m "feat(valuation): score-based replacement band in auction dollars

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: δ 校準模組與 `calibrate-replacement` 指令

**Files:**
- Create: `analysis/replacement.py`
- Modify: `analysis/cli.py`、`README.md`
- Test: `tests/test_analysis_replacement.py`（新）、`tests/test_analysis_cli.py`

**Interfaces:**
- Consumes:
  - `analysis.valuation.value_players`、`contributions`、`weekly_expectation`、`weekly_variance`、`ROSTER_SPOTS`（Task 1 後的簽名；這裡只用排名，不傳 `replacement_delta`）。
  - `analysis.moves.load_moves_params(path, "matchup") -> (method, variance_scale | None)`、`analysis.moves.load_projection(conn, season, method) -> (as_of | None, proj, values, source)`（缺預測拋 `NoProjectionError`，是 `ValueError` 子類別）。
  - `analysis.weekly.load_week_spread(path) -> float | None`。
  - `analysis.matchup.win_probs`、`week_win_prob`、`week_scale`；`analysis.inseason.remaining_weeks`；`analysis.backtest._table`。
- Produces:
  - `analysis.replacement.REPLACEMENT_WIN_IMPACT = 0.01` 與模擬常數（見 Global Constraints）。
  - `analysis.replacement.Calibration`（frozen dataclass）：`delta: float`、`table: pd.DataFrame`（欄位 `bin`、`n`、`mean_abs_dscore`、`mean_abs_dw`）、`monotonic: bool`、`samples: int`。
  - `analysis.replacement.swap_samples(x, totals, tau, rng, leagues=LEAGUES) -> pd.DataFrame`（欄位 `dscore`、`dw`）。
  - `analysis.replacement.bin_table(samples) -> pd.DataFrame`、`crossing(table, target=REPLACEMENT_WIN_IMPACT) -> float`、`calibrate(x, totals, tau, seed=SEED, leagues=LEAGUES) -> Calibration`。
  - `analysis.replacement.band_ranks(totals, delta, spots=ROSTER_SPOTS) -> dict`：鍵 `v_n`、`line`、`floor`、`above`、`band_last`。
  - `analysis.replacement.run(conn, season: int, params_path: Path, report_dir: Path, run_date: date) -> tuple[Calibration, dict, Path]`。
  - CLI：`nba-analysis calibrate-replacement --season <季>`。

- [ ] **Step 1: 寫校準模組的失敗測試**

建立 `tests/test_analysis_replacement.py`：

```python
import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import replacement as rep
from analysis.categories import CATEGORIES
from analysis.moves import NoProjectionError
from tests.test_analysis_valuation import proj as synthetic_proj


def synthetic(n=300, noise=0.3, seed=1):
    """總分由高到低等距；每類週量 ＝ 總分 × 0.5 ＋ 雜訊，所以分數差越大、對本週勝率的影響越大。"""
    rng = np.random.default_rng(seed)
    totals = pd.Series(np.linspace(6, -6, n), index=[f"p{i:03d}" for i in range(n)])
    x = pd.DataFrame({c: totals.to_numpy() * 0.5 + rng.normal(0, noise, n) for c in CATEGORIES}, index=totals.index)
    return x, totals


def test_crossing_interpolates_between_bins():
    table = pd.DataFrame({"mean_abs_dscore": [0.15, 0.35, 0.6], "mean_abs_dw": [0.004, 0.008, 0.012]})
    assert rep.crossing(table) == pytest.approx(0.35 + (0.01 - 0.008) / (0.012 - 0.008) * (0.6 - 0.35))


def test_crossing_in_first_bin_starts_from_origin():
    table = pd.DataFrame({"mean_abs_dscore": [0.2, 0.4], "mean_abs_dw": [0.02, 0.03]})
    assert rep.crossing(table) == pytest.approx(0.1)


def test_crossing_uses_first_bin_reaching_target_when_not_monotonic():
    table = pd.DataFrame({"mean_abs_dscore": [0.1, 0.3, 0.5, 0.7], "mean_abs_dw": [0.005, 0.012, 0.009, 0.02]})
    assert rep.crossing(table) == pytest.approx(0.1 + (0.01 - 0.005) / (0.012 - 0.005) * 0.2)


def test_crossing_never_reached_raises():
    table = pd.DataFrame({"mean_abs_dscore": [0.1, 0.3], "mean_abs_dw": [0.002, 0.004]})
    with pytest.raises(ValueError, match="never reaches 1%"):
        rep.crossing(table)


def test_bin_table_groups_by_absolute_score_gap():
    samples = pd.DataFrame({"dscore": [0.05, -0.08, 0.15, 0.0, 2.5], "dw": [0.01, -0.03, 0.02, 0.5, 0.5]})
    table = rep.bin_table(samples)
    assert table["bin"].tolist() == ["0–0.1", "0.1–0.2"]
    assert table["n"].tolist() == [2, 1]
    np.testing.assert_allclose(table["mean_abs_dscore"], [0.065, 0.15])
    np.testing.assert_allclose(table["mean_abs_dw"], [0.02, 0.02])


def test_calibrate_finds_delta_on_synthetic_league():
    x, totals = synthetic()
    tau = np.ones(len(CATEGORIES))
    cal = rep.calibrate(x, totals, tau)
    assert cal.monotonic
    assert cal.samples >= cal.table["n"].sum() > 1000  # |Δ| > 2 的樣本不進分組
    below = cal.table[cal.table["mean_abs_dw"] < rep.REPLACEMENT_WIN_IMPACT]["mean_abs_dscore"].max()
    above = cal.table[cal.table["mean_abs_dw"] >= rep.REPLACEMENT_WIN_IMPACT]["mean_abs_dscore"].min()
    assert below < cal.delta <= above
    again = rep.calibrate(x, totals, tau)
    assert again.delta == cal.delta
    pd.testing.assert_frame_equal(again.table, cal.table)


def test_noisier_weeks_need_larger_gap():
    x, totals = synthetic()
    calm = rep.calibrate(x, totals, np.ones(len(CATEGORIES)))
    noisy = rep.calibrate(x, totals, np.full(len(CATEGORIES), 16.0))
    assert noisy.delta > calm.delta


def test_swap_samples_respect_rank_ranges():
    x, totals = synthetic()
    samples = rep.swap_samples(x, totals, np.ones(len(CATEGORIES)), np.random.default_rng(0), leagues=50)
    assert len(samples) > 0 and list(samples.columns) == ["dscore", "dw"]
    step = totals.iloc[0] - totals.iloc[1]
    # 總分等距：dscore ＝ (換出者名次 − 換入者名次) × step；換出者 100–200（兩隊從前 200 名抽），換入者 90–230
    assert samples["dscore"].min() >= (100 - 230) * step - 1e-9
    assert samples["dscore"].max() <= (200 - 90) * step + 1e-9


def test_band_ranks():
    band = rep.band_ranks(pd.Series([10.0, 7.0, 5.0, 4.5, 4.2, 3.0]), 0.5, spots=4)
    assert band == {"v_n": 4.5, "line": 5.0, "floor": 4.0, "above": 2, "band_last": 5}


MATCHUP = {"variance_scale": 2.0, "week_spread": 0.5, "report": "m.md"}


@pytest.fixture
def env(monkeypatch, tmp_path):
    params = tmp_path / "projections" / "params.json"
    params.parent.mkdir()
    params.write_text(json.dumps({"projection": {"decay": 0.7}, "valuation": {"method": "z"},
                                  "inseason": {"lambda": 0.25}, "matchup": MATCHUP}))
    proj = synthetic_proj(300)
    monkeypatch.setattr(rep, "load_projection", lambda c, s, m: (None, proj, pd.DataFrame(), "A 季前預測（2027 季）"))
    monkeypatch.setattr(rep.wh, "load_week_counts", lambda c: {2027: 25})
    monkeypatch.setattr(rep.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": [2026]}))
    monkeypatch.setattr(rep, "weekly_variance", lambda w: dict.fromkeys(CATEGORIES, 1.0))
    seen = {}

    def fake_calibrate(x, totals, tau):
        seen.update(x=x, totals=totals, tau=tau)
        table = pd.DataFrame({"bin": ["0–0.1"], "n": [10], "mean_abs_dscore": [0.05], "mean_abs_dw": [0.02]})
        return rep.Calibration(0.5, table, False, 10)

    monkeypatch.setattr(rep, "calibrate", fake_calibrate)
    return params, tmp_path / "docs" / "backtests", seen


def test_run_writes_delta_and_report_keeping_other_blocks(env):
    params, report_dir, seen = env
    before = json.loads(params.read_text())
    cal, band, report = rep.run(None, 2027, params, report_dir, date(2026, 10, 5))
    after = json.loads(params.read_text())
    assert after == before | {"valuation": {"method": "z", "replacement_delta": 0.5}}
    assert report == report_dir / "2026-10-05-replacement-band.md"
    np.testing.assert_allclose(seen["tau"], np.full(len(CATEGORIES), 2.0 * 1.5))
    assert list(seen["x"].columns) == list(CATEGORIES)
    assert seen["totals"].is_monotonic_decreasing
    assert band == rep.band_ranks(seen["totals"], 0.5)
    text = report.read_text()
    for part in ("# 同級區間 δ 校準報告", "A 季前預測（2027 季）", "δ ＝ 0.5000", "沒有隨 |Δ| 遞增",
                 f"同級區間（$1）：第 {band['above'] + 1}–{band['band_last']} 名"):
        assert part in text


def test_run_uses_remaining_weeks_for_inseason_snapshot(env, monkeypatch):
    params, report_dir, _ = env
    proj = synthetic_proj(300)
    monkeypatch.setattr(rep, "load_projection", lambda c, s, m: (date(2026, 12, 1), proj, pd.DataFrame(), "B 季中快照 2026-12-01"))
    weeks = pd.DataFrame({"season": 2027, "week_num": range(1, 21),
                          "end_date": [date(2026, 10, 25) + timedelta(days=7 * w) for w in range(20)]})
    monkeypatch.setattr(rep.wh, "load_fantasy_weeks", lambda c: weeks)
    _, _, report = rep.run(None, 2027, params, report_dir, date(2026, 12, 1))
    expected = int((weeks["end_date"] >= date(2026, 12, 1)).sum())
    assert f"預測來源：B 季中快照 2026-12-01；估值方法：z；週數：{expected}" in report.read_text()


@pytest.mark.parametrize("raw, message", [
    ({"valuation": {"method": "z"}}, "backtest-matchup"),
    ({"valuation": {"method": "z"}, "matchup": {"variance_scale": 2.0}}, "backtest-matchup"),
])
def test_run_refuses_without_matchup_params(env, raw, message):
    params, report_dir, _ = env
    params.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match=message):
        rep.run(None, 2027, params, report_dir, date(2026, 10, 5))
    assert json.loads(params.read_text()) == raw
    assert not report_dir.exists()


def test_run_refuses_without_fantasy_weeks(env):
    params, report_dir, _ = env
    with pytest.raises(ValueError, match="season 2028 has no fantasy weeks"):
        rep.run(None, 2028, params, report_dir, date(2026, 10, 5))
    assert not report_dir.exists()


def test_run_refuses_without_projection(env, monkeypatch):
    params, report_dir, _ = env
    before = params.read_text()

    def missing(c, s, m):
        raise NoProjectionError("season 2027 沒有預測，請先執行 nba-analysis project --season 2027")

    monkeypatch.setattr(rep, "load_projection", missing)
    with pytest.raises(ValueError, match="nba-analysis project --season 2027"):
        rep.run(None, 2027, params, report_dir, date(2026, 10, 5))
    assert params.read_text() == before and not report_dir.exists()


def test_run_writes_nothing_when_no_crossing(env, monkeypatch):
    params, report_dir, _ = env
    before = params.read_text()

    def no_crossing(x, totals, tau):
        raise ValueError("mean |ΔW| never reaches 1%")

    monkeypatch.setattr(rep, "calibrate", no_crossing)
    with pytest.raises(ValueError, match="never reaches"):
        rep.run(None, 2027, params, report_dir, date(2026, 10, 5))
    assert params.read_text() == before and not report_dir.exists()
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_replacement.py -q`
Expected: collection ERROR，`ModuleNotFoundError: No module named 'analysis.replacement'`。

- [ ] **Step 3: 實作 `analysis/replacement.py`**

```python
"""拍賣金額的同級區間 δ（spec docs/superpowers/specs/2026-10-04-replacement-band-design.md §4）：
模擬聯盟中把 A 隊一名球員換成分數差 Δ 的另一名球員，記錄本週勝率的變化；依 |Δ| 分組取平均 |ΔW|，
平均達到 REPLACEMENT_WIN_IMPACT 的 |Δ| 即為 δ。"""
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.backtest import _table
from analysis.categories import CATEGORIES
from analysis.inseason import remaining_weeks
from analysis.matchup import week_scale, week_win_prob, win_probs
from analysis.moves import load_moves_params, load_projection
from analysis.projection import TRAIN_SEASONS
from analysis.valuation import ROSTER_SPOTS, contributions, value_players, weekly_expectation, weekly_variance
from analysis.weekly import load_week_spread

REPLACEMENT_WIN_IMPACT = 0.01
SEED = 7
LEAGUES = 400          # 模擬聯盟數
SWAPS = 15             # 每個聯盟換入的候選人數
DRAW_TOP = 200         # 兩隊從估值前 DRAW_TOP 名抽
TEAM_SIZE = 13
OUT_RANKS = (100, 220)  # 換出者：A 隊中估值名次在此範圍（含兩端）的球員
IN_RANKS = (90, 230)    # 換入者：估值名次在此範圍（含兩端）、不在兩隊名單上的球員
BIN_EDGES = (0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.75, 1.0, 1.5, 2.0)  # |Δ| 分組，左開右閉；|Δ| ＝ 0 或 > 2 的樣本不計


@dataclass(frozen=True)
class Calibration:
    delta: float
    table: pd.DataFrame  # bin、n、mean_abs_dscore、mean_abs_dw
    monotonic: bool      # 各組平均 |ΔW| 是否隨 |Δ| 遞增（不嚴格）
    samples: int


def swap_samples(x: pd.DataFrame, totals: pd.Series, tau: np.ndarray, rng: np.random.Generator,
                 leagues: int = LEAGUES) -> pd.DataFrame:
    """x：各球員各類週量（index player_id）；totals：依估值排名排序的總分（第 i 個為第 i 名）；tau：週初的每類 τ² × k_W。
    回傳每次換人一列：dscore ＝ 換入者總分 − 換出者總分，dw ＝ 換人後 − 換人前的本週勝率。"""
    amounts = x.reindex(totals.index)[list(CATEGORIES)].to_numpy(dtype=float)
    score = totals.to_numpy(dtype=float)
    rank = np.arange(1, len(score) + 1)
    incoming = np.flatnonzero((rank >= IN_RANKS[0]) & (rank <= IN_RANKS[1]))
    parts = []
    for _ in range(leagues):
        league = rng.choice(min(DRAW_TOP, len(score)), 2 * TEAM_SIZE, replace=False)
        a, b = league[:TEAM_SIZE], league[TEAM_SIZE:]
        out = a[(rank[a] >= OUT_RANKS[0]) & (rank[a] <= OUT_RANKS[1])]
        free = np.setdiff1d(incoming, league)
        if len(out) == 0 or len(free) == 0:
            continue
        o = rng.choice(out)
        q = rng.choice(free, min(SWAPS, len(free)), replace=False)
        mu_a, mu_b = amounts[a].sum(axis=0), amounts[b].sum(axis=0)
        base = week_win_prob(win_probs(mu_a, TEAM_SIZE, mu_b, TEAM_SIZE, tau))
        swapped = week_win_prob(win_probs(mu_a - amounts[o] + amounts[q], TEAM_SIZE, mu_b, TEAM_SIZE, tau))
        parts.append(pd.DataFrame({"dscore": score[q] - score[o], "dw": swapped - base}))
    if not parts:
        raise ValueError(f"no swap samples: need players ranked {OUT_RANKS[0]}..{IN_RANKS[1]}, got {len(score)}")
    return pd.concat(parts, ignore_index=True)


def bin_table(samples: pd.DataFrame) -> pd.DataFrame:
    """依 |Δ| 以 BIN_EDGES 分組：每組的樣本數、平均 |Δ|、平均 |ΔW|；沒有樣本的組不列。"""
    size, impact = samples["dscore"].abs(), samples["dw"].abs()
    grouped = pd.DataFrame({"size": size, "impact": impact}).groupby(pd.cut(size, list(BIN_EDGES)), observed=True).agg(
        n=("impact", "size"), mean_abs_dscore=("size", "mean"), mean_abs_dw=("impact", "mean"))
    return pd.DataFrame({"bin": [f"{iv.left:g}–{iv.right:g}" for iv in grouped.index],
                         "n": grouped["n"].to_numpy(),
                         "mean_abs_dscore": grouped["mean_abs_dscore"].to_numpy(dtype=float),
                         "mean_abs_dw": grouped["mean_abs_dw"].to_numpy(dtype=float)})


def crossing(table: pd.DataFrame, target: float = REPLACEMENT_WIN_IMPACT) -> float:
    """平均 |ΔW| 第一次達到 target 的 |Δ|：在相鄰兩組的 (平均 |Δ|, 平均 |ΔW|) 之間線性插值；第一組之前以 (0, 0) 為起點。
    沒有任何一組達到時拋 ValueError。"""
    xs = np.concatenate([[0.0], table["mean_abs_dscore"].to_numpy(dtype=float)])
    ys = np.concatenate([[0.0], table["mean_abs_dw"].to_numpy(dtype=float)])
    hit = np.flatnonzero(ys >= target)
    if len(hit) == 0:
        raise ValueError(f"mean |ΔW| never reaches {target:.0%} within |Δ| ≤ {BIN_EDGES[-1]:g} "
                         f"(largest bin mean {ys.max():.4f}); params.json not updated")
    i = hit[0]
    return float(xs[i - 1] + (target - ys[i - 1]) / (ys[i] - ys[i - 1]) * (xs[i] - xs[i - 1]))


def calibrate(x: pd.DataFrame, totals: pd.Series, tau: np.ndarray, seed: int = SEED,
              leagues: int = LEAGUES) -> Calibration:
    """以固定種子跑 swap_samples、分組並取 1% 交點。"""
    samples = swap_samples(x, totals, tau, np.random.default_rng(seed), leagues)
    table = bin_table(samples)
    return Calibration(crossing(table), table, bool(table["mean_abs_dw"].is_monotonic_increasing), len(samples))


def band_ranks(totals: pd.Series, delta: float, spots: int = ROSTER_SPOTS) -> dict:
    """依排序後總分與 δ 算替補線與名次範圍（與 valuation.auction_dollars 同一規則）：
    above ＝ 總分 > L 的人數（金額 > $1 為第 1..above 名），band_last ＝ 總分 ≥ v_N − δ 的人數（$1 到第 band_last 名）。"""
    t = totals.to_numpy(dtype=float)
    v_n = float(t[spots - 1])
    return {"v_n": v_n, "line": v_n + delta, "floor": v_n - delta,
            "above": int((t > v_n + delta).sum()), "band_last": int((t >= v_n - delta).sum())}


def render_report(cal: Calibration, band: dict, *, season: int, source: str, method: str, weeks: int,
                  k: float, spread: float) -> str:
    table = cal.table.rename(columns={"bin": "|Δ| 區間", "n": "樣本數", "mean_abs_dscore": "平均 |Δ|",
                                      "mean_abs_dw": "平均 |ΔW|"})
    return "\n\n".join([
        "# 同級區間 δ 校準報告",
        "依 spec `docs/superpowers/specs/2026-10-04-replacement-band-design.md` §4 產生。",
        f"- 季別：{season}；預測來源：{source}；估值方法：{method}；週數：{weeks}",
        f"- 本週勝率用週初的 k_W ＝ k × (1 + a) ＝ {k} × (1 + {spread}) ＝ {week_scale(k, spread, 1.0):.4f}",
        f"- 模擬（種子 {SEED}）：{LEAGUES} 個聯盟，每個聯盟從估值前 {DRAW_TOP} 名抽兩隊各 {TEAM_SIZE} 人；"
        f"A 隊名次 {OUT_RANKS[0]}–{OUT_RANKS[1]} 的球員中隨機挑一人換出，換入者從名次 {IN_RANKS[0]}–{IN_RANKS[1]}、"
        f"不在兩隊名單上的球員中抽 {SWAPS} 人；共 {cal.samples} 筆，其中 {int(cal.table['n'].sum())} 筆落在下表分組內"
        f"（|Δ| ＝ 0 或 > {BIN_EDGES[-1]:g} 的不計）",
        "## 依分數差分組（|Δ| 為兩人總分差，|ΔW| 為本週勝率變化的絕對值）",
        _table(table),
        f"- δ ＝ 平均 |ΔW| 第一次達到 {REPLACEMENT_WIN_IMPACT:.0%} 的 |Δ|：在相鄰兩組的（平均 |Δ|, 平均 |ΔW|）之間線性插值，"
        "第一組之前以 (0, 0) 為起點。",
        *([] if cal.monotonic else ["- 注意：各組平均 |ΔW| 沒有隨 |Δ| 遞增；δ 取第一次達到門檻的位置。"]),
        "## 結果（寫入 projections/params.json 的 valuation.replacement_delta）",
        "\n".join([
            f"- δ ＝ {cal.delta:.4f}",
            f"- 第 {ROSTER_SPOTS} 名總分 v_N ＝ {band['v_n']:.4f}；替補線 L ＝ {band['line']:.4f}；同級下限 ＝ {band['floor']:.4f}",
            f"- 金額 > $1：第 1–{band['above']} 名",
            f"- 同級區間（$1）：第 {band['above'] + 1}–{band['band_last']} 名",
            f"- $0：第 {band['band_last'] + 1} 名以後",
        ]),
    ]) + "\n"


def run(conn, season: int, params_path: Path, report_dir: Path, run_date: date) -> tuple[Calibration, dict, Path]:
    """`nba-analysis calibrate-replacement`：讀 params.json 的 matchup 區塊（k、week_spread）與該季預測（B 快照優先，否則 A），
    校準 δ，寫報告 docs/backtests/YYYY-MM-DD-replacement-band.md，並把 valuation.replacement_delta 合併寫入 params.json
    （其他區塊保留）。缺 matchup 區塊、week_spread、預測或週數時拋 ValueError，什麼都不寫；params.json 不存在時拋 FileNotFoundError。"""
    method, k = load_moves_params(params_path, "matchup")
    if k is None:
        raise ValueError("params.json has no matchup block; run nba-analysis backtest-matchup")
    spread = load_week_spread(params_path)
    if spread is None:
        raise ValueError("params.json matchup block has no week_spread; run nba-analysis backtest-matchup")
    as_of, proj, _, source = load_projection(conn, season, method)
    if as_of is not None:
        weeks = remaining_weeks(wh.load_fantasy_weeks(conn), season, as_of)
    else:
        counts = wh.load_week_counts(conn)
        if season not in counts:
            raise ValueError(f"season {season} has no fantasy weeks; run nba backfill and add fantasy_weeks seed rows")
        weeks = counts[season]
    player_weeks = wh.load_player_weeks(conn)
    tau2 = weekly_variance(player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)])
    values = value_players(proj, weeks, method, tau2 if method == "g" else None).set_index("player_id")
    x = contributions(weekly_expectation(proj, weeks), values.index[:ROSTER_SPOTS])[list(CATEGORIES)]
    tau = np.array([tau2[c] for c in CATEGORIES], dtype=float) * week_scale(k, spread, 1.0)
    cal = calibrate(x, values["total"], tau)
    band = band_ranks(values["total"], cal.delta)
    report_path = report_dir / f"{run_date.isoformat()}-replacement-band.md"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path.write_text(render_report(cal, band, season=season, source=source, method=method, weeks=weeks,
                                         k=k, spread=spread))
    raw = json.loads(params_path.read_text())
    raw["valuation"] = raw["valuation"] | {"replacement_delta": cal.delta}
    params_path.write_text(json.dumps(raw, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    return cal, band, report_path
```

- [ ] **Step 4: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_replacement.py -q`
Expected: PASS（計畫撰寫時試跑為 15 passed，約 1 秒）。

- [ ] **Step 5: 寫 CLI 的失敗測試**

在 `tests/test_analysis_cli.py` 的 `test_inseason_command_reports_missing_params_cleanly` 之前加入：

```python
def test_calibrate_replacement_command(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)
    seen = {}
    table = pd.DataFrame({"bin": ["0.5–0.75"], "n": [10], "mean_abs_dscore": [0.6], "mean_abs_dw": [0.011]})

    def fake_run(c, season, params_path, report_dir, run_date):
        seen.update(season=season, params_path=params_path, report_dir=report_dir)
        return (cli.replacement.Calibration(0.8123, table, False, 10), {"above": 109, "band_last": 193},
                tmp_path / "r.md")

    monkeypatch.setattr(cli.replacement, "run", fake_run)
    result = runner.invoke(cli.app, ["calibrate-replacement", "--season", "2027"])
    assert result.exit_code == 0, result.output
    assert seen == {"season": 2027, "params_path": cli.PARAMS_PATH, "report_dir": cli.BACKTEST_DIR}
    assert "注意：各組平均 |ΔW| 沒有隨 |Δ| 遞增" in result.output
    assert "valuation.replacement_delta = 0.8123（金額 > $1：第 1–109 名；$1：第 110–193 名）" in result.output
    assert "nba-analysis value --season 2027" in result.output


def test_calibrate_replacement_command_fails_cleanly(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path)

    def refuse(*a):
        raise ValueError("params.json has no matchup block; run nba-analysis backtest-matchup")

    monkeypatch.setattr(cli.replacement, "run", refuse)
    result = runner.invoke(cli.app, ["calibrate-replacement", "--season", "2027"])
    assert result.exit_code == 1 and "backtest-matchup" in result.output
    assert "Traceback" not in result.output
```

Run: `venv/bin/pytest tests/test_analysis_cli.py -q -k calibrate_replacement`
Expected: FAIL（`module 'analysis.cli' has no attribute 'replacement'`）。

- [ ] **Step 6: 實作 CLI 指令**

`analysis/cli.py`：

```python
from analysis import inseason, moves, weekly
```

改為：

```python
from analysis import inseason, moves, replacement, weekly
```

在 `@app.command("review-list")` 之前加入：

```python
@app.command("calibrate-replacement")
def calibrate_replacement_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """拍賣金額的同級區間 δ：模擬聯盟中換一名球員，本週勝率平均變化達 1% 的分數差；報告寫到 docs/backtests/，
    並把 valuation.replacement_delta 寫入 params.json（其他區塊保留）。需要 matchup 區塊與該季預測。"""
    with connect() as conn:
        try:
            cal, band, report = replacement.run(conn, season, PARAMS_PATH, BACKTEST_DIR, date.today())
        except (FileNotFoundError, ValueError) as exc:
            _fail(str(exc))
    if not cal.monotonic:
        typer.echo("注意：各組平均 |ΔW| 沒有隨 |Δ| 遞增，見報告")
    typer.echo(f"params.json 已更新 valuation.replacement_delta = {cal.delta:.4f}"
               f"（金額 > $1：第 1–{band['above']} 名；$1：第 {band['above'] + 1}–{band['band_last']} 名）；報告 → {report}")
    typer.echo(f"接著執行 nba-analysis value --season {season}")
```

- [ ] **Step 7: README 加新指令**

`README.md`「分析引擎」指令表中，在 `project` 那一列之後、`value` 那一列之前插入一列：

```markdown
| `venv/bin/nba-analysis calibrate-replacement --season 2027` | 校準拍賣金額的同級區間 δ（設計：`docs/superpowers/specs/2026-10-04-replacement-band-design.md`）：模擬聯盟中把一名球員換成分數差 Δ 的另一名球員，取本週勝率平均變化達 1% 的 Δ（用該季預測，有季中快照時用最新快照；用 `matchup` 區塊的 k 與 `week_spread`，週初 k_W ＝ k × (1 + a)），報告寫到 `docs/backtests/YYYY-MM-DD-replacement-band.md`，`valuation.replacement_delta` 寫入 `params.json`（其他區塊保留；兩者都 commit）；缺 `matchup` 區塊、`week_spread` 或該季預測，或平均變化始終未達 1% 時結束碼 1、什麼都不寫 |
```

- [ ] **Step 8: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_replacement.py tests/test_analysis_cli.py -q`
Expected: 全數 PASS。

- [ ] **Step 9: Commit**

```bash
git add analysis/replacement.py analysis/cli.py README.md tests/test_analysis_replacement.py tests/test_analysis_cli.py
git commit -m "feat(valuation): calibrate-replacement command for replacement band delta

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: `value`、季中快照讀 δ；`backtest` 保留 δ；文件收尾

**Files:**
- Modify: `analysis/cli.py`、`analysis/inseason.py`、`analysis/backtest.py`、`README.md`、`docs/superpowers/specs/2026-10-04-replacement-band-design.md`、`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md`、`docs/superpowers/specs/2026-10-03-inseason-update-design.md`
- Test: `tests/test_analysis_cli.py`、`tests/test_analysis_inseason_run.py`、`tests/test_analysis_backtest_layer2.py`

**Interfaces:**
- Consumes: `analysis.valuation.load_replacement_delta(path) -> float | None`、`value_players(..., replacement_delta=...)`、`check_dollars`（Task 1）。
- Produces: `analysis.backtest.kept_valuation(params_path: Path) -> dict`（`{"replacement_delta": <舊值>}` 或 `{}`）。

- [ ] **Step 1: 寫失敗的測試**

`tests/test_analysis_cli.py`：

檔首 import 加 `pytest`：

```python
import numpy as np
import pandas as pd
import pytest
from typer.testing import CliRunner
```

`PARAMS` 改為（加上 `replacement_delta`，讓既有的 `value` 測試照舊走到後面的檢查）：

```python
PARAMS = ('{"projection": {"decay": 0.5, "shrink_target": "position", "minutes_basis": "season", '
          '"age_adjust": true, "games_k": 41.0}, "valuation": {"method": "z", "replacement_delta": 0.0}}')
```

在 `test_value_writes_nothing_when_dollar_check_fails` 之前加入：

```python
def test_value_without_replacement_delta_fails_with_hint(monkeypatch, conn, tmp_path):
    use_db(monkeypatch, conn, tmp_path, params=PARAMS.replace(', "replacement_delta": 0.0', ""))
    result = runner.invoke(cli.app, ["value", "--season", "2027"])
    assert result.exit_code == 1
    assert "nba-analysis calibrate-replacement --season 2027" in result.output
    assert "Traceback" not in result.output
    use_db(monkeypatch, conn, tmp_path, params=PARAMS.replace('"replacement_delta": 0.0', '"replacement_delta": -1'))
    bad = runner.invoke(cli.app, ["value", "--season", "2027"])
    assert bad.exit_code == 1 and "params.json is invalid" in bad.output
```

`test_value_writes_per_game_columns` 的開頭兩行改為：

```python
def test_value_writes_per_game_columns(monkeypatch, conn, tmp_path):
    truncate_projection(conn)
    use_db(monkeypatch, conn, tmp_path, params=PARAMS.replace('"replacement_delta": 0.0', '"replacement_delta": 0.8'))
```

並在該測試最後一行 `assert [r[0] for r in ranks] == list(range(1, 201))` 之後加：

```python
    top, band = conn.execute("SELECT sum(dollars) FILTER (WHERE rank <= 156), "
                             "count(*) FILTER (WHERE rank > 156 AND dollars = 1) "
                             "FROM projection.player_value WHERE season = 2027").fetchone()
    assert top == pytest.approx(2400) and band > 0
```

`tests/test_analysis_inseason_run.py`：

`env` fixture 裡的 params 改為：

```python
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z", "replacement_delta": 0.0}, "inseason": BLOCK}))
```

`test_method_g_writes_snapshot` 裡的 params 改為：

```python
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "g", "replacement_delta": 0.0}, "inseason": BLOCK}))
```

在 `test_writes_snapshot_for_roster_pool_and_overwrites_same_day` 之前加入：

```python
def test_skips_without_replacement_delta(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z"}, "inseason": BLOCK}))
    result = ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    assert not result.written
    assert "nba-analysis calibrate-replacement --season 2027" in result.message
    assert conn.execute("SELECT count(*) FROM projection.inseason_value").fetchone() == (0,)
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z", "replacement_delta": "x"},
                                  "inseason": BLOCK}))
    with pytest.raises(ValueError, match="params.json is invalid"):
        ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)


def test_snapshot_uses_replacement_delta(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z", "replacement_delta": 5.0},
                                  "inseason": BLOCK}))
    assert ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj).written
    top, band = conn.execute("SELECT sum(dollars) FILTER (WHERE rank <= 156), "
                             "count(*) FILTER (WHERE rank > 156 AND dollars = 1) FROM projection.inseason_value").fetchone()
    assert top == pytest.approx(2400) and band > 0
```

`tests/test_analysis_backtest_layer2.py`：在 `test_run_backtest_writes_report_and_params` 最後一行 `assert params["valuation"]["method"] in ("g", "z")` 之後加：

```python
    assert "replacement_delta" not in params["valuation"]
```

並在該測試之後加入：

```python
def test_run_backtest_keeps_replacement_delta(monkeypatch, tmp_path):
    _patch_loaders(monkeypatch, *_league_inputs())
    params_path = tmp_path / "projections" / "params.json"
    params_path.parent.mkdir()
    params_path.write_text(json.dumps({"valuation": {"method": "z", "replacement_delta": 0.8},
                                       "matchup": {"variance_scale": 2.5, "week_spread": 0.5}}))
    params = bt.run_backtest(None, tmp_path / "docs" / "backtests", params_path, date(2026, 10, 3),
                             seeds=1, targets=(2026,))
    assert params["valuation"]["replacement_delta"] == 0.8
    assert "matchup" not in params
    assert json.loads(params_path.read_text()) == params


def test_kept_valuation_ignores_missing_or_unreadable_params(tmp_path):
    path = tmp_path / "params.json"
    assert bt.kept_valuation(path) == {}
    for text in ("not json", "[]", json.dumps({"projection": {}}), json.dumps({"valuation": {"method": "g"}})):
        path.write_text(text)
        assert bt.kept_valuation(path) == {}
    path.write_text(json.dumps({"valuation": {"method": "g", "replacement_delta": 0.8}}))
    assert bt.kept_valuation(path) == {"replacement_delta": 0.8}
```

- [ ] **Step 2: 跑測試確認失敗**

Run: `venv/bin/pytest tests/test_analysis_cli.py tests/test_analysis_inseason_run.py tests/test_analysis_backtest_layer2.py -q`
Expected: FAIL：`test_value_without_replacement_delta_fails_with_hint`（結束碼 0 或沒有提示）、`test_value_writes_per_game_columns`（band ＝ 0）、`test_skips_without_replacement_delta`、`test_snapshot_uses_replacement_delta`、`test_run_backtest_keeps_replacement_delta`、`test_kept_valuation_ignores_missing_or_unreadable_params`（`no attribute 'kept_valuation'`）；其他 PASS。

- [ ] **Step 3: `value` 讀 δ**

`analysis/cli.py` 的 import：

```python
from analysis.valuation import add_per_game, check_dollars, value_players, weekly_variance
```

改為：

```python
from analysis.valuation import add_per_game, check_dollars, load_replacement_delta, value_players, weekly_variance
```

`value` 指令開頭：

```python
    try:
        _, method = load_params(PARAMS_PATH)
    except (FileNotFoundError, ValueError) as exc:
        _fail(str(exc))
    with connect() as conn:
        proj = read_projection(conn, season)
```

改為：

```python
    try:
        _, method = load_params(PARAMS_PATH)
        delta = load_replacement_delta(PARAMS_PATH)
    except (FileNotFoundError, ValueError) as exc:
        _fail(str(exc))
    if delta is None:
        _fail(f"params.json 沒有 valuation.replacement_delta，請先執行 nba-analysis calibrate-replacement --season {season}")
    with connect() as conn:
        proj = read_projection(conn, season)
```

同一指令內：

```python
        values = value_players(proj, week_counts[season], method, tau2)
```

改為：

```python
        values = value_players(proj, week_counts[season], method, tau2, replacement_delta=delta)
```

- [ ] **Step 4: 季中快照讀 δ**

`analysis/inseason.py` 的 import：

```python
from analysis.valuation import add_per_game, check_dollars, value_players, weekly_variance
```

改為：

```python
from analysis.valuation import add_per_game, check_dollars, load_replacement_delta, value_players, weekly_variance
```

`run` 裡：

```python
    if params is None:
        return RunResult(False, "skipped: params.json has no inseason block; run nba-analysis backtest-inseason")
```

之後加上：

```python
    delta = load_replacement_delta(params_path)
    if delta is None:
        return RunResult(False, "skipped: params.json has no valuation.replacement_delta; "
                                f"run nba-analysis calibrate-replacement --season {season}")
```

同一函式內：

```python
    values = value_players(proj, weeks, method, tau2)
```

改為：

```python
    values = value_players(proj, weeks, method, tau2, replacement_delta=delta)
```

- [ ] **Step 5: `backtest` 保留 δ**

`analysis/backtest.py`：在 `run_backtest` 之前加入：

```python
def kept_valuation(params_path: Path) -> dict:
    """舊 params.json 的 valuation.replacement_delta（replacement band spec §5：backtest 重寫時保留）；
    檔案不存在、無法解析或沒有這個鍵時為空 dict。"""
    try:
        return {"replacement_delta": json.loads(params_path.read_text())["valuation"]["replacement_delta"]}
    except (FileNotFoundError, json.JSONDecodeError, KeyError, TypeError):
        return {}
```

`run_backtest` 裡：

```python
        "valuation": {"method": choose_method(layer2)},
```

改為：

```python
        "valuation": {"method": choose_method(layer2)} | kept_valuation(params_path),
```

（`params` 在寫檔之前組好，所以讀到的是舊檔。）

- [ ] **Step 6: 跑測試確認通過**

Run: `venv/bin/pytest tests/test_analysis_cli.py tests/test_analysis_inseason_run.py tests/test_analysis_backtest_layer2.py tests/test_analysis_valuation.py tests/test_analysis_replacement.py -q`
Expected: 全數 PASS。

- [ ] **Step 7: 文件**

`README.md`「分析引擎」指令表：

`value` 那一列改為：

```markdown
| `venv/bin/nba-analysis value --season 2027` | 算分數、整季排名、每場排名（所有球員出賽場數視為相同，不算金額）、拍賣金額，寫入 `projection.player_value`，排名表輸出到 `reports/values_2027.md`；金額以同級區間定替補線：第 156 名總分 ± δ 以內的球員都是 $1（含第 156 名以後），總分高於「第 156 名 ＋ δ」的人依超出的分數分配其餘金額，前 156 名合計 $2400，以下 $0；δ 讀 `params.json` 的 `valuation.replacement_delta`，沒有時結束碼 1 並提示先跑 `calibrate-replacement` |
```

`inseason` 那一列改為：

```markdown
| `venv/bin/nba-analysis inseason --season 2027 [--as-of YYYY-MM-DD]` | 產生當日（或指定日）季中快照：剩餘賽季預測與估值（含每場排名；金額規則同 `value`）。`params.json` 沒有 `valuation.replacement_delta` 時略過並提示先跑 `calibrate-replacement`。`nba update` 會自動執行 |
```

「每季開幕前依序執行……」那一段改為：

```markdown
每季開幕前依序執行 `nba-analysis backtest` → `nba-analysis backtest-inseason` → `nba-analysis backtest-moves` → `nba-analysis backtest-matchup` → `nba-analysis project --season <季>` → `nba-analysis calibrate-replacement --season <季>` → `nba-analysis value --season <季>`；`backtest` 會重寫 `params.json`、移除 `inseason`、`moves` 與 `matchup` 三個區塊（`valuation.replacement_delta` 保留），所以之後一定要重跑 `backtest-inseason`、`backtest-moves` 與 `backtest-matchup`（`nba-analysis moves` 需要 `moves` 區塊，`nba-analysis matchup` 需要含 `week_spread` 的 `matchup` 區塊）。`calibrate-replacement` 需要 `matchup` 區塊與該季預測，所以排在 `backtest-matchup` 與 `project` 之後；`value` 與季中快照需要它寫入的 `valuation.replacement_delta`。
```

`docs/superpowers/specs/2026-10-04-replacement-band-design.md` 第 4 行：

```markdown
- 狀態：設計中
```

改為：

```markdown
- 狀態：已實作
```

`docs/superpowers/specs/2026-10-03-preseason-valuation-design.md` 第 4 行：

```markdown
- 狀態：待審閱
```

改為：

```markdown
- 狀態：待審閱；2026-10-04 起 §1.4 第 4 點、§5.4、§7、§8 的金額公式與金額完整性檢查改依 `2026-10-04-replacement-band-design.md`（同級區間：第 156 名 ± δ 內皆 $1，前 156 名合計 $2400）
```

`docs/superpowers/specs/2026-10-03-inseason-update-design.md` §4.4：

```markdown
- 金額：仍以 156 名額、$2400 計（「若今天重新拍賣值多少」）。
```

改為：

```markdown
- 金額：仍以 156 名額、$2400 計（「若今天重新拍賣值多少」）；2026-10-04 起替補線依 `2026-10-04-replacement-band-design.md` 的同級區間（δ 讀 `params.json` 的 `valuation.replacement_delta`，沒有時略過快照）。
```

- [ ] **Step 8: 全套測試**

Run: `venv/bin/pytest -q`
Expected: 全數 PASS。

Run: `grep -rn "ingest" analysis/*.py`
Expected: 沒有任何輸出。

- [ ] **Step 9: Commit**

```bash
git add analysis/cli.py analysis/inseason.py analysis/backtest.py README.md \
  tests/test_analysis_cli.py tests/test_analysis_inseason_run.py tests/test_analysis_backtest_layer2.py \
  docs/superpowers/specs/2026-10-04-replacement-band-design.md \
  docs/superpowers/specs/2026-10-03-preseason-valuation-design.md \
  docs/superpowers/specs/2026-10-03-inseason-update-design.md
git commit -m "feat(valuation): value and in-season snapshot use replacement_delta

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## 交付後（controller／使用者執行，不派 subagent）

- [ ] **實際校準（controller，在 `feat/replacement-band` 上，Task 3 完成後、merge 前）**

Task 3 之後，branch 上的 `projections/params.json` 還沒有 `valuation.replacement_delta`：`nba-analysis value` 會拒絕執行、`nba update` 的季中快照會略過。**merge 前必須完成這一步。**

Run: `venv/bin/nba-analysis calibrate-replacement --season 2027`（只讀 dev DB；寫 `docs/backtests/YYYY-MM-DD-replacement-band.md` 與 `projections/params.json`）
- 結束碼 0：檢查報告的分組表與結果。2026-10-04 探索腳本的試算為 δ ≈ 0.8、替補線約第 109 名、同級區間約第 110–193 名；本計畫的名次範圍從 1 起算、種子與抽樣順序不同，數字可能略有差異。差異明顯（例如 δ 差一倍以上），或報告寫「沒有隨 |Δ| 遞增」時，**停下**把報告給使用者決定。沒問題就 commit 報告與 `params.json`（`chore(valuation): calibrate replacement band delta`，結尾加 Co-Authored-By 行）。
- 結束碼 1：**停下**回報訊息（缺 `matchup` 區塊或預測，或平均 |ΔW| 未達 1%），不 commit。

- [ ] **重算金額（使用者，merge 後）**

執行 `venv/bin/nba-analysis value --season 2027`，讓 `projection.player_value` 與 `reports/values_2027.md` 換成新金額（第 1 名預期從約 $76 變成約 $99）。`nba-analysis moves` 在沒有季中快照時讀這張表的金額（交易表的金額差與「≤ +$5 的接近等值交易」會跟著變）。季中快照、waiver／交易建議與每週對戰會在下一次 `nba update` 時用新的 δ 重算。

---

## 待使用者確認

1. **季中快照缺 δ 時「略過」而不是「失敗」**：本計畫與「缺 `inseason` 區塊」一致，回傳略過原因，`nba update` 不記為錯誤、結束碼不受影響；之後的交易建議與對戰改用前一份快照（沒有快照時用季前估值）。若希望缺 δ 時 `nba update` 記為失敗以便提醒，需要你決定。
2. **找不到 1% 交點時不留報告**：平均 |ΔW| 在 |Δ| ≤ 2 的範圍內始終未達 1% 時，指令結束碼 1，`params.json` 與報告都不寫，只印出最大的組平均。若希望仍寫出報告供檢查，需要你決定。
3. **第 156 名同分的人**：spec 的同級區間含兩端，所以總分與第 156 名完全相同的第 157 名以後球員也拿 $1；這是 δ ＝ 0 時唯一與現行公式不同之處（現行給 $0）。真實資料幾乎不會發生；若要嚴格與現行公式一致，需要另訂規則。
4. **季中是否重新校準 δ**：δ 只在執行 `calibrate-replacement` 時更新。季中快照一直沿用最近一次寫入的 δ（季前用 A 預測校準的值），除非你手動在季中重跑（屆時會用最新的 B 快照與剩餘週數）。spec 沒有規定季中要不要定期重跑。
5. **交易建議的「接近等值」門檻**：金額分配改變後前段球員變貴（第 1 名約 $76 → $99），`moves` 的「金額差 ≤ +$5 的接近等值交易」實際涵蓋的範圍會跟著變。本計畫不調整這個門檻。
