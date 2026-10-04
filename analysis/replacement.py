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
        f"A 隊名次 {OUT_RANKS[0]}–{min(OUT_RANKS[1], DRAW_TOP)} 的球員中隨機挑一人換出，換入者從名次 {IN_RANKS[0]}–{IN_RANKS[1]}、"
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
