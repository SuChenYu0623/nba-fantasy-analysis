"""每週對戰勝率校準（D spec §7）：隨機聯盟 × 歷史逐日資料，於週初與第 4 天開始前檢查勝率，選 D 的波動倍數 k；
另於每一天開始前檢查本週勝率，並選放寬係數 a（amendment spec §3.1a、§3.4）。"""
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
from analysis.categories import CATEGORIES, STAT_COLUMNS
from analysis.lineup import by_value, eligible
from analysis.matchup import week_scale, week_win_prob
from analysis.projection import TRAIN_SEASONS, ProjectionParams, primary_positions, project
from analysis.valuation import add_per_game, value_players, weekly_variance
from analysis.weekly import game_variance, league_pct, linear

WEEK_DAYS = 7                              # mart.dim_fantasy_week 每週 7 天（週一到週日）
CHECKPOINTS = (0, 3)                       # 類別層級（選 k）：週初與第 4 天開始前
WEEK_CHECKPOINTS = tuple(range(WEEK_DAYS))  # 本週勝率：每一天開始前（含 CHECKPOINTS）
WEEK_SPREAD_GRID = (0.0, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0)
CHECKPOINT_NAMES = {0: "週初（全部用預測）"} | {c: f"第 {c + 1} 天開始前（前 {c} 天用實際）" for c in range(1, WEEK_DAYS)}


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
    """一季的回測輸入：A 以開幕日為 as_of 的季前預測（同 C §6），τ² 與 ḡ 用該季之前的訓練窗口。
    本週勝率的檢查點以 f ＝ (WEEK_DAYS − c) ÷ WEEK_DAYS 計算，所以每週都必須是 WEEK_DAYS 天，否則拋出 ValueError。"""
    w = fantasy_weeks[fantasy_weeks["season"] == season].sort_values("week_num")
    weeks = [[r.start_date + timedelta(days=i) for i in range((r.end_date - r.start_date).days + 1)]
             for r in w.itertuples(index=False)]
    if any(len(days) != WEEK_DAYS for days in weeks):
        raise ValueError(f"mart.dim_fantasy_week season {season} has a week that is not {WEEK_DAYS} days; "
                         "weekly win probability checkpoints assume 7-day weeks")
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
    first = this.groupby("player_id")["team_id"].first().to_dict()
    team_at = {days[c]: first | this[this["game_date"] < days[c]].groupby("player_id")["team_id"].last().to_dict()
               for days in weeks for c in WEEK_CHECKPOINTS}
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
    回傳 WEEK_CHECKPOINTS 每個檢查點的 (z, 實際結果)，形狀皆為 (配對數, 11 類)；z ＝ (μ_A − μ_B) / √((n_A + n_B)·τ²_game)（k = 1）。
    只計雙方當週都有先發場次的配對。"""
    picks = rng.choice(np.asarray(season.ranked), TEAMS * ROSTER_SIZE, replace=False)
    rosters = [list(r) for r in picks.reshape(TEAMS, ROSTER_SIZE)]
    pct = league_pct(season.stats, season.games, [p for p in picks if p in season.stats.index])
    per_game = dict(zip(season.stats.index, season.stats.to_numpy()))
    zero = np.zeros(len(STAT_COLUMNS))

    @lru_cache(maxsize=None)
    def pick(candidates: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(by_value(list(candidates), season.rank, season.eligibility))

    zs: dict[int, list[np.ndarray]] = {c: [] for c in WEEK_CHECKPOINTS}
    results: dict[int, list[np.ndarray]] = {c: [] for c in WEEK_CHECKPOINTS}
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
        for c in WEEK_CHECKPOINTS:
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
            zs[c].append(z[valid])
            results[c].append(actual[valid])
    return {c: (np.concatenate(zs[c]), np.concatenate(results[c])) for c in WEEK_CHECKPOINTS}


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


def run_backtest_matchup(conn, report_dir: Path, params_path: Path, run_date: date, targets=BACKTEST_TARGETS,
                         leagues: int | None = None) -> tuple[dict, bool, Path]:
    """指標、k 選法、跨季檢查與通過條件同 C §6（K_GRID 相同），兩個檢查點池化選 k，並分檢查點列出 Brier 與 10 分位校準。
    本週勝率（amendment spec §3.1a、§3.4）：k 沿用 k*；WEEK_CHECKPOINTS 每個檢查點的每組配對以 k_W ＝ k* × (1 + a × f²)
    算 W、與該週實際勝負比對，a 取 WEEK_SPREAD_GRID 中池化 Brier 最小者；選出的 a 下每個檢查點（所有季池化）都不得明顯偏差，
    判定同類別層級；不影響 k 的選法。類別層級與本週勝率都通過時才把 matchup 區塊（variance_scale、week_spread、report）
    合併寫入 params.json；任一未通過不動。回傳 (摘要, 兩者皆通過, 報告路徑)；摘要的 category_passed／week_passed
    分別記錄兩項判定，week_spread 為選出的 a。"""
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
                      for c in WEEK_CHECKPOINTS}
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
    spread = _best_spread(samples, targets, k_star)
    week_sections, week_ok = [], True
    for c in WEEK_CHECKPOINTS:
        w, o = _week_fit(samples, targets, c, k_star, spread)
        wt, wb, wbase, wpass = calibration(w, o)
        k_w = week_scale(k_star, spread, (WEEK_DAYS - c) / WEEK_DAYS)
        week_sections += [f"## 本週勝率：{CHECKPOINT_NAMES[c]}（k_W ＝ {k_w:.3f}；樣本數 {len(w)}；Brier {wb:.4f}；"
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
        "- 雙方陣容依每場排名排先發（最大匹配）；類別層級的檢查點為週初與第 4 天開始前，本週勝率另於每一天開始前檢查",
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
        f"- 本週勝率 W ＝ P(贏的類別數 ≥ {len(CATEGORIES) // 2 + 1})，各類勝率 Φ(z / √k_W) 視為獨立，以 Poisson-binomial 分布計算；"
        "k_W ＝ k* × (1 + a × f²)，f ＝ 本週尚未發生的天數 ÷ 本週天數（週初為 1）。",
        "- 實際結果：該週贏的類別多於輸的記 1、少於記 0、相同記 0.5（平手的類別不算贏也不算輸）。",
        f"- 樣本為每組配對一筆，每一天開始前各一個檢查點（共 {len(WEEK_CHECKPOINTS)} 個）、所有季池化；"
        "k* 沿用上面以類別層級選出的值，a 由下表選出。",
        f"## 各放寬係數 a 的本週勝率池化 Brier（{len(WEEK_CHECKPOINTS)} 個檢查點、所有季）",
        _table(pd.DataFrame({"a": WEEK_SPREAD_GRID,
                             "Brier": [_week_brier(samples, targets, k_star, a) for a in WEEK_SPREAD_GRID]})),
        f"選定 a ＝ {spread}（選 Brier 最小者；同分時取較小的 a）。",
        *week_sections,
        f"## 判定：{'通過' if passed else '明顯偏差'}",
        f"- 類別層級：{'通過' if category_ok else '明顯偏差'}。池化資料在 k* 下、且每季在跨季選出的 k 下，"
        f"皆須無任一分位（樣本 ≥ {MIN_BIN}）差距超過 {MAX_GAP}，且 Brier 優於基準。",
        f"- 本週勝率：{'通過' if week_ok else '明顯偏差'}。在選定的 a ＝ {spread} 下，每個檢查點皆須無任一分位"
        f"（樣本 ≥ {MIN_BIN}）差距超過 {MAX_GAP}，且 Brier 優於基準。",
        *([] if passed else ["類別層級與本週勝率須都通過才寫入；任一未通過：params.json 未更新（沿用現有 k 與 a），"
                             "停下由使用者決定（amendment spec §3.4）。"]),
    ]) + "\n")
    if passed:
        block = {"variance_scale": k_star, "week_spread": spread,
                 "report": str(report_path.relative_to(params_path.parent.parent))}
        params_path.write_text(json.dumps(raw | {"matchup": block}, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    summary = {"variance_scale": k_star, "week_spread": spread, "brier": brier, "baseline": base,
               "max_gap": float(table["gap"].max()),
               "category_passed": category_ok, "week_passed": week_ok, "passed": passed}
    return summary, passed, report_path
