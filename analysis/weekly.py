"""每週對戰與先發安排（子專案 D，spec docs/superpowers/specs/2026-10-04-weekly-matchup-design.md §4；
目標函數依 docs/superpowers/specs/2026-10-04-matchup-win-probability-design.md §3）。
以本週勝率 W（贏下本週對戰的機率）為目標、W 相同時取預期勝類數 E 較高者：已發生日用實際數據，未發生日用每場預測；
W 的各類勝率用放寬後的 k_W（amendment spec §3.1a），各類勝率、E 與分組仍用 k*；12 隊各以自己為我方算一次。
我隊這場的已發生部分改用 Yahoo 週累計比分、as_of 當天未鎖定就給建議、我隊可建議坐板凳
（docs/superpowers/specs/2026-11-09-yahoo-matchup-score-design.md §4、§5.4）。"""
import json
import math
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.backtest_moves import outcomes
from analysis.calendar import LeagueWeek, load_matchups, load_weeks, open_from, opponents, target_week
from analysis.categories import CATEGORIES, NEGATIVE, PCT, STAT_COLUMNS
from analysis.inseason import ET
from analysis.inseason_adjustments import active_adjustments, load_inseason_adjustments, merge_injuries
from analysis.league import League, load_league, write_roster
from analysis.lineup import BENCH, SLOTS, bench, by_value, eligible, trim
from analysis.matchup import WEEK_DECIMALS, week_scale, week_win_prob, win_probs
from analysis.moves import NoProjectionError, load_moves_params, load_projection, rosters_dirty
from analysis.projection import TRAIN_SEASONS
from analysis.valuation import MIN_WEEKS, weekly_variance

_IDX = {c: i for i, c in enumerate(STAT_COLUMNS)}
_ZERO = np.zeros(len(STAT_COLUMNS))
STREAM_SHORTLIST = 30
STREAM_TOP = 10
STREAM_MIN_DELTA = 0.001
STREAM_COLUMNS = ["add", "drop", "add_games", "delta", "gain_cat", "loss_cat"]
WEEKLY_ADDS = 5
SUMMARY_STREAMS = 5
GROUPS = ("領先", "拉鋸", "落後")
LEADING, TRAILING = 0.55, 0.45   # 勝率 > LEADING 為領先、< TRAILING 為落後，其餘（含兩端）為拉鋸
BENCH_MIN_GAIN = 0.01            # 坐板凳讓本週勝率至少提高這麼多才建議（yahoo score spec §4.7）


@dataclass(frozen=True)
class WeekInputs:
    days: list[date]
    as_of: date
    open_from: date                             # 還能調整陣容的第一天：as_of（未鎖定）或 as_of + 1
    my_team: str                                # 只有這隊做坐板凳搜尋；空字串表示都不做
    scores: dict[str, np.ndarray]               # 隊 → Yahoo 週累計比分（STAT_COLUMNS），取代 as_of 之前的實際數據
    unavailable: dict[str, str]                 # 隊 → 不出建議的原因（需要比分卻找不到）
    locked_slots: dict[str, dict[str, str]]     # 隊 → as_of 當天 Yahoo 上的格位；只在 as_of 已鎖定且名單頁日期 ＝ as_of 時有
    teams: dict[str, list[str]]                 # 每隊非 IL 球員，名單順序
    opponents: dict[str, str]                   # 對手未定的隊不在內
    per_game: dict[str, np.ndarray]             # 每場預測（STAT_COLUMNS）；沒有預測的球員不在內
    rank: dict[str, float]                      # 每場排名；沒有的球員排最後
    eligibility: dict[str, frozenset[str]]
    scheduled: dict[date, set[str]]             # 當天所屬球隊有比賽的球員（目前在 NBA 名單上）
    out_until: dict[str, date]                  # 傷病調整檔的復出日：該日之前不上場
    actual: dict[date, dict[str, np.ndarray]]   # 已有實際數據（上場時間 > 0）的球員 × 日
    dnp: dict[date, set[str]]                   # 已有逐場紀錄但上場時間 0 的球員 × 日：當天已結束、沒上場
    pct: dict[str, float]                       # 聯盟命中率（命中率類線性化用）
    tau2: np.ndarray                            # k_D × τ²_game，各類
    week_tau2: np.ndarray                       # k_W × τ²_game，各類；只用於本週勝率 W（amendment spec §3.1a）
    free_agents: list[str]

    def available(self, player: str, day: date) -> bool:
        back = self.out_until.get(player)
        return back is None or day >= back


class Totals(NamedTuple):
    actual: np.ndarray   # 已發生的先發實際總量（STAT_COLUMNS）；有 Yahoo 比分的隊為比分 ＋ as_of 起的實際數據
    future: np.ndarray   # 未發生的先發預測總量
    played: int          # 已發生的先發場次（依推算陣容計數，只供顯示）
    remaining: int       # 未發生的先發場次（n）


@dataclass(frozen=True)
class TeamWeek:
    team: str
    opponent: str | None
    lineup: dict[date, dict[str, str]]   # 每天列在陣容表的球員 → 格子或 BN
    recommended: bool                    # open_from 起的陣容是否為 §4.3 的建議（有對手且不是 unavailable 的隊為 True）
    actual: np.ndarray                   # 已發生的先發實際總量
    projected: np.ndarray                # 本週預估總量（實際＋未發生的先發預測）
    played: int
    remaining: int
    win_probs: np.ndarray | None         # 各類勝率；對手未定為 None
    win_prob_week: float | None          # 本週勝率 W；對手未定為 None
    expected_wins: float | None
    streams: pd.DataFrame                # STREAM_COLUMNS
    bench_gain: dict[date, dict[str, float]] = field(default_factory=dict)  # 建議坐板凳的日子 → 球員 → 當天本週勝率增量
    unavailable_reason: str | None = None   # 不出建議的原因；此時 W、各類勝率、E 為 None，streams 為空
    score_run_id: int | None = None         # 用到的 Yahoo 比分（raw.ingest_run.id）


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


def remaining_fraction(days: list[date], as_of: date, started: bool) -> float:
    """f（amendment spec §3.1a）＝ 本週尚未發生的天數 ÷ 本週天數。尚未發生 ＝ as_of 之後的日子，加上 as_of 當天
    （在本週內且 started 為假，即當天還沒有任何逐場紀錄）。與校準回測「第 c + 1 天開始前」的檢查點一致：週初為 1。"""
    left = sum(d > as_of for d in days) + (as_of in days and not started)
    return left / len(days)


def build_inputs(week: LeagueWeek, as_of: date, league: League, opponents: dict[str, str], proj: pd.DataFrame,
                 values: pd.DataFrame, players: pd.DataFrame, schedule: pd.DataFrame, games: pd.DataFrame,
                 adjustments: pd.DataFrame, tau2: np.ndarray, week_spread: float,
                 played: set[str] | None = None, *, open_from: date | None = None, my_team: str = "",
                 scores: dict[str, np.ndarray] | None = None, unavailable: dict[str, str] | None = None,
                 locked_slots: dict[str, dict[str, str]] | None = None) -> WeekInputs:
    """整理一週的計算輸入（spec §3.3、§4.1）。schedule 為 mart.fct_team_game（含未開打），games 為 fct_player_game 逐場，
    adjustments 為 active_adjustments 的結果，tau2 為 k_D × τ²_game；week_spread 為放寬係數 a，
    week_tau2 ＝ tau2 × (1 + a × f²)，f 見 remaining_fraction（as_of 當天有上場或 DNP 紀錄即視為已發生）。
    played 非空時自由球員只留本季有上場者（injury automation spec §5.2）。
    open_from 省略時為 as_of + 1；其餘關鍵字參數見 WeekInputs，省略時不用比分、不做坐板凳搜尋。"""
    p = proj.set_index("player_id")
    stats = p.rename(columns={"dd_rate": "dd"})[list(STAT_COLUMNS)].astype(float)
    teams = league.active()
    pool = [q for ids in teams.values() for q in ids if q in stats.index]
    roster = players[players["on_current_roster"].astype(bool)]
    team_of = dict(zip(roster["player_id"], roster["current_team_id"]))
    playing: dict[date, set[str]] = {}
    for day, team in zip(schedule["game_date"], schedule["team_id"]):
        playing.setdefault(day, set()).add(team)
    week_games = games[(games["game_date"] >= week.start) & (games["game_date"] <= min(as_of, week.end))]
    done = week_games[week_games["minutes"] > 0]
    actual: dict[date, dict[str, np.ndarray]] = {}
    for pid, day, row in zip(done["player_id"], done["game_date"], done[list(STAT_COLUMNS)].to_numpy(dtype=float)):
        actual.setdefault(day, {})[pid] = row
    sat = week_games[~(week_games["minutes"] > 0)]
    dnp: dict[date, set[str]] = {}
    for pid, day in zip(sat["player_id"], sat["game_date"]):
        dnp.setdefault(day, set()).add(pid)
    f = remaining_fraction(week.days, as_of, as_of in actual or as_of in dnp)
    free_agents = (set(stats.index) & set(roster["player_id"])) - set(league.rosters["player_id"])
    if played:
        free_agents &= played
    eligibility = {pid: eligible(pos) for pid, pos in zip(players["player_id"], players["position"].fillna(""))}
    eligibility |= {pid: eligible(pos) for pid, pos in
                    zip(league.rosters["player_id"], league.rosters["yahoo_positions"].fillna(""))}
    return WeekInputs(
        days=week.days,
        as_of=as_of,
        open_from=as_of + timedelta(days=1) if open_from is None else open_from,
        my_team=my_team,
        scores=scores or {},
        unavailable=unavailable or {},
        locked_slots=locked_slots or {},
        teams=teams,
        opponents=opponents,
        per_game=dict(zip(stats.index, stats.to_numpy())),
        rank={pid: float(r) for pid, r in zip(values["player_id"], values["per_game_rank"]) if pd.notna(r)},
        eligibility=eligibility,
        scheduled={d: {pid for pid, t in team_of.items() if t in playing.get(d, ())} for d in week.days},
        out_until={pid: d for pid, d in adjustments["return_date"].items() if d is not None and pd.notna(d)},
        actual=actual,
        dnp=dnp,
        pct=league_pct(stats, p["games"].astype(float), pool),
        tau2=np.asarray(tau2, dtype=float),
        week_tau2=week_scale(1.0, week_spread, f) * np.asarray(tau2, dtype=float),  # tau2 已含 k*
        free_agents=sorted(free_agents),
    )


def load_inputs(conn, season: int, week: LeagueWeek, as_of: date, league: League, opponents: dict[str, str],
                proj: pd.DataFrame, values: pd.DataFrame, adjustments: pd.DataFrame, variance_scale: float,
                week_spread: float, **kw) -> WeekInputs:
    """從資料庫讀球員、賽程、逐場數據與本季上場名單，組成 WeekInputs；weekly.run 與換人試算（swap spec §5.2）共用。
    τ² 為 variance_scale × 前 TRAIN_SEASONS 季的 game_variance；kw 為 build_inputs 的關鍵字參數（open_from、比分等）。"""
    players = wh.load_players(conn)
    player_weeks = wh.load_player_weeks(conn)
    window = player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)]
    schedule = wh.load_schedule(conn)
    return build_inputs(week, as_of, league, opponents, proj, values, players, schedule[schedule["season"] == season],
                        wh.load_games(conn), adjustments, variance_scale * game_variance(window), week_spread,
                        wh.load_played(conn, season, as_of), **kw)


def _candidates(inp: WeekInputs, ids: list[str], day: date) -> list[str]:
    """當天可上場的人（spec §4.3）：已有實際數據者；as_of 起另加球隊有比賽、當天還沒有逐場紀錄（DNP 不算）
    且不在傷病缺陣期間者。"""
    done = inp.actual.get(day, {})
    if day < inp.as_of:
        return [p for p in ids if p in done]
    sat = inp.dnp.get(day, ())
    return [p for p in ids if p in done or (p in inp.scheduled.get(day, ()) and p not in sat and inp.available(p, day))]


def _totals(inp: WeekInputs, plan: dict[date, dict[str, str]], team: str | None = None) -> Totals:
    """plan 的先發總量。team 有 Yahoo 比分時，as_of 之前的實際數據改用比分（那些日子只用來數 played）。"""
    score = inp.scores.get(team) if team is not None else None
    actual = np.zeros(len(STAT_COLUMNS)) if score is None else np.array(score, dtype=float)
    future = np.zeros(len(STAT_COLUMNS))
    played = remaining = 0
    for day, slots in plan.items():
        done = inp.actual.get(day, {})
        for p in slots:
            if p in done:
                if score is None or day >= inp.as_of:
                    actual += done[p]
                played += 1
            else:
                future += inp.per_game.get(p, _ZERO)
                remaining += 1
    return Totals(actual, future, played, remaining)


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


def recommend(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]], theirs: Totals,
              team: str) -> tuple[dict[date, dict[str, str]], dict[date, dict[str, float]]]:
    """我方建議（amendment spec §3.2）：open_from 起由早到晚逐日一次，候選人超過可上場上限時以 trim 反覆移除
    「移除後 W 最高（W 相同時 E 較高）」的球員。team 是我隊時再以 bench 試著讓人坐板凳，
    W 至少提高 BENCH_MIN_GAIN 才採用（yahoo score spec §4.7、§4.8）。回傳（陣容, 坐板凳的日子 → 被建議坐板凳的球員 → 當天 W 增量）。"""
    plan, gains = dict(plan), {}
    for day in inp.days:
        if day < inp.open_from:
            continue

        def score(starters: list[str]) -> tuple[float, float]:
            trial = plan | {day: dict.fromkeys(starters, "")}
            return objective(inp, _totals(inp, trial, team), theirs)

        slots = trim(_candidates(inp, ids, day), inp.eligibility, score)
        if team == inp.my_team:
            full = slots
            slots, gain = bench(full, inp.eligibility, score, BENCH_MIN_GAIN)
            if gain > 0:
                gains[day] = {p: gain for p in full if p not in slots}
        plan[day] = slots
    return plan, gains


def _no_streams() -> pd.DataFrame:
    return pd.DataFrame(columns=STREAM_COLUMNS)


def streams(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]], theirs: Totals,
            team: str | None = None) -> pd.DataFrame:
    """Streaming（amendment spec §3.2）。plan 為我方依價值排的陣容；新簽球員從 as_of + 1 起才上場，剩餘場次為 0 的自由球員不列。
    ΔW(f) ＝ W(簽 f 丟 p*) − B；p* 為使簽 f 後 W 最大（W 相同時 E 較高）的可丟球員，B ＝ max(W 不動, max_p W(只丟 p))
    （只丟人就能得到的改善不算在 f 頭上）。比較都用 objective：W 優先（用 k_W）、W 相同時比 E（用 k*）。
    第 1 步：f 的剩餘場次全部先發、p 的剩餘先發全部移除，依簽 f 後的最佳 (W, E) 取前 STREAM_SHORTLIST 名自由球員（基準相同，不影響排序）；
    第 2 步：這些人 × 每位可丟球員，受影響的日子依價值重排後重算；只丟 p 同樣依價值重排，每位 p 算一次。
    只列 ΔW ≥ STREAM_MIN_DELTA 的前 STREAM_TOP 名，依 ΔW 由大到小；改善／變差最多的類別為各類勝率（k*）相對於達成 B 的那個陣容的變化。
    不做坐板凳搜尋（yahoo score spec §4.9）；team 只用來讓總量套用該隊的 Yahoo 比分。"""
    future = [d for d in inp.days if d > inp.as_of]
    open_days = {f: [d for d in future if f in inp.scheduled.get(d, ()) and inp.available(f, d)]
                 for f in inp.free_agents if f in inp.per_game}
    fa = [f for f, days in open_days.items() if days]
    if not fa or not ids:
        return _no_streams()
    base = _totals(inp, plan, team)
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
        return _totals(inp, trial, team)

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
        rows.append({"add": f, "drop": ids[best], "add_games": len(open_days[f]), "delta": round(scores[best][0] - base_w, WEEK_DECIMALS),
                     "change": category_probs(inp, signed[best], theirs) - base_probs})
    out = pd.DataFrame(rows).sort_values("delta", ascending=False, kind="mergesort")
    out = out[out["delta"] >= STREAM_MIN_DELTA].head(STREAM_TOP).reset_index(drop=True)
    out["gain_cat"] = pd.Series([CATEGORIES[int(c.argmax())] if c.max() > 0 else None for c in out["change"]],
                                dtype=object, index=out.index)
    out["loss_cat"] = pd.Series([CATEGORIES[int(c.argmin())] if c.min() < 0 else None for c in out["change"]],
                                dtype=object, index=out.index)
    return out[STREAM_COLUMNS]


def _listing(inp: WeekInputs, ids: list[str], plan: dict[date, dict[str, str]]) -> dict[date, dict[str, str]]:
    """陣容表（spec §5.1）：每天每位當天有比賽（球隊有賽程或已有實際數據）的非 IL 球員；先發給格子，其餘 BN。"""
    return {day: {p: plan[day].get(p, BENCH) for p in ids
                  if p in plan[day] or p in inp.scheduled.get(day, ()) or p in inp.actual.get(day, {})}
            for day in inp.days}


def team_week(inp: WeekInputs, team: str, base: dict[str, dict[date, dict[str, str]]],
              valued: dict[str, Totals]) -> TeamWeek:
    """一隊的本週結果：對手依 base 排；我方 open_from 起依 §4.3 建議；對手未定或 unavailable 時只依 base 排、
    不出勝率與 streaming（spec §4.6；yahoo score spec §4.6）。"""
    ids, opponent, reason = inp.teams[team], inp.opponents.get(team), inp.unavailable.get(team)
    if opponent is None or reason is not None:
        t = valued[team]
        return TeamWeek(team, opponent, _listing(inp, ids, base[team]), False, t.actual, t.actual + t.future,
                        t.played, t.remaining, None, None, None, _no_streams(), unavailable_reason=reason)
    theirs = valued[opponent]
    plan, gains = recommend(inp, ids, base[team], theirs, team)
    mine = _totals(inp, plan, team)
    probs = category_probs(inp, mine, theirs)
    w, e = objective(inp, mine, theirs)
    return TeamWeek(team, opponent, _listing(inp, ids, plan), True, mine.actual, mine.actual + mine.future,
                    mine.played, mine.remaining, probs, w, e, streams(inp, ids, base[team], theirs, team), gains)


def _base_day(inp: WeekInputs, team: str, ids: list[str], day: date) -> dict[str, str]:
    """一隊某天的基準陣容：依價值排；as_of 已鎖定且有 Yahoo 格位時，as_of 當天改用格位（格位不是 BN 的人先發；
    ids 已不含 IL）。"""
    locked = inp.locked_slots.get(team)
    if day == inp.as_of < inp.open_from and locked is not None:
        return {p: locked[p] for p in _candidates(inp, ids, day) if locked.get(p, BENCH) != BENCH}
    return by_value(_candidates(inp, ids, day), inp.rank, inp.eligibility)


def compute(inp: WeekInputs) -> list[TeamWeek]:
    """12 隊各以自己為我方算一次（spec §1），依 inp.teams 的順序。"""
    base = {team: {day: _base_day(inp, team, ids, day) for day in inp.days} for team, ids in inp.teams.items()}
    valued = {team: _totals(inp, plan, team) for team, plan in base.items()}
    return [team_week(inp, team, base, valued) for team in inp.teams]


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
    week_spread: float                          # 以下四欄供換人試算重建 WeekInputs（spec §5.1）
    method: str
    projection_as_of: date | None               # 季中快照日；A 季前預測為 None
    out_until: dict[str, date]
    open_from: date                             # 還能調整陣容的第一天（建議從這天起）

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


def _text(v) -> str | None:
    """pandas 3 的字串欄位缺值是 NaN，寫入資料庫要轉成 NULL。"""
    return v if pd.notna(v) else None


def write_matchup(conn, m: Matchup) -> int:
    """新增一組 matchup_* 紀錄（spec §5.1、amendment spec §3.3）：12 隊在單一 transaction、不刪舊資料。回傳 run_id。
    陣容列的 recommended 為「隊伍有建議且當天 ≥ open_from」，bench_gain 只寫在被建議坐板凳的列；
    unavailable 的隊類別的 actual／projected 寫 NULL（不留推估值，yahoo score spec §7）。"""
    w = m.week
    with conn.transaction():
        run_id = conn.execute(
            "INSERT INTO projection.matchup_run (season, week, week_start, week_end, as_of, source, my_team, "
            "variance_scale, rosters_dirty, week_spread, method, projection_as_of, open_from) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (w.season, w.week, w.start, w.end, m.as_of, m.source, m.my_team, float(m.variance_scale), m.rosters_dirty,
             float(m.week_spread), m.method, m.projection_as_of, m.open_from),
        ).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO projection.matchup_out (run_id, player_id, return_date) VALUES (%s, %s, %s)",
                [(run_id, pid, back) for pid, back in m.out_until.items()],
            )
            cur.executemany(
                "INSERT INTO projection.matchup_team (run_id, team, opponent, win_prob_week, expected_wins, games_played, "
                "games_remaining, score_run_id, unavailable_reason) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [(run_id, t.team, t.opponent, None if t.win_prob_week is None else float(t.win_prob_week),
                  None if t.expected_wins is None else float(t.expected_wins), t.played, t.remaining, t.score_run_id,
                  t.unavailable_reason) for t in m.teams],
            )
            cur.executemany(
                "INSERT INTO projection.matchup_category (run_id, team, category, actual, projected, win_prob) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [(run_id, t.team, cat, None if t.unavailable_reason else actual,
                  None if t.unavailable_reason else projected, None if t.win_probs is None else float(t.win_probs[i]))
                 for t in m.teams
                 for i, (cat, actual, projected) in enumerate(zip(CATEGORIES, display(t.actual), display(t.projected)))],
            )
            cur.executemany(
                "INSERT INTO projection.matchup_lineup (run_id, team, game_date, player_id, slot, recommended, bench_gain) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [(run_id, t.team, day, pid, slot, t.recommended and day >= m.open_from,
                  t.bench_gain.get(day, {}).get(pid))
                 for t in m.teams for day, slots in t.lineup.items() for pid, slot in slots.items()],
            )
            cur.executemany(
                "INSERT INTO projection.matchup_stream (run_id, team, rank, add_id, drop_id, add_games, delta, gain_cat, "
                "loss_cat) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [(run_id, t.team, i, r.add, r.drop, int(r.add_games), float(r.delta), _text(r.gain_cat), _text(r.loss_cat))
                 for t in m.teams for i, r in enumerate(t.streams.itertuples(index=False), start=1)],
            )
    return run_id


def group(p: float) -> str:
    """類別分組（amendment spec §2）：勝率 > 0.55 領先、0.45–0.55（含兩端）拉鋸、< 0.45 落後；只供顯示。"""
    if p > LEADING:
        return GROUPS[0]
    if p >= TRAILING:
        return GROUPS[1]
    return GROUPS[2]


def _fmt(cat: str, value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.3f}" if cat in PCT else f"{value:.1f}"


def render_summary(m: Matchup, names: pd.Series) -> str:
    """終端機摘要（spec §5.2、amendment spec §3.5）：我隊的對手、本週勝率與三組計數、11 類勝率與分組、
    第一個可調整日（open_from）的先發與建議坐板凳、streaming 前 SUMMARY_STREAMS 名（本週勝率變化，以百分點顯示）。
    我隊 unavailable 時只印不出建議的原因。"""
    t, w = m.team(m.my_team), m.week

    def name(pid: str) -> str:
        return str(names.get(pid, pid))

    lines = [f"第 {w.week} 週（{w.start} – {w.end}）{'季後賽' if w.playoff else ''}",
             f"資料來源：{m.source}；k = {m.variance_scale}；as_of {m.as_of}"]
    if m.rosters_dirty:
        lines.append("⚠️ league/rosters.csv 有未 commit 的修改")
    if t.unavailable_reason is not None:
        lines.append(f"{t.team} 今日無建議：{t.unavailable_reason}")
        return "\n".join(lines)
    if t.opponent is None:
        lines.append(f"{t.team}：季後賽對手未定（只依價值排先發）")
    else:
        counts = [sum(group(p) == g for p in t.win_probs) for g in GROUPS]
        lines += [f"{t.team} vs {t.opponent}：本週勝率 {t.win_prob_week:.0%}（"
                  + " · ".join(f"{g} {n}" for g, n in zip(GROUPS, counts)) + "）",
                  "", "類別      目前      預估   勝率  分組"]
        lines += [f"{c:<7} {_fmt(c, a):>8} {_fmt(c, p):>8} {prob:6.2f}  {group(prob)}"
                  for c, a, p, prob in zip(CATEGORIES, display(t.actual), display(t.projected), t.win_probs)]
    first = next((d for d in w.days if d >= m.open_from), None)
    if first is not None:
        slots = t.lineup[first]
        starters = sorted(((s, p) for p, s in slots.items() if s != BENCH), key=lambda sp: SLOTS.index(sp[0]))
        lines += ["", f"{first} 先發：" + ("、".join(f"{s} {name(p)}" for s, p in starters) or "（無）"),
                  f"{first} 板凳：" + ("、".join(name(p) for p, s in slots.items() if s == BENCH) or "（無）")]
        benched = t.bench_gain.get(first)
        if benched:
            lines.append(f"{first} 建議坐板凳：" + "、".join(name(p) for p in benched)
                         + f"（本週勝率 {next(iter(benched.values())) * 100:+.1f}%）")
    if t.opponent is not None:
        lines += ["", f"Streaming（每週簽約上限 {WEEKLY_ADDS} 次）："]
        lines += [f"  {i}. 簽 {name(r.add)}（剩 {r.add_games} 場）丟 {name(r.drop)}：本週勝率 {r.delta * 100:+.1f}%，"
                  f"改善 {r.gain_cat or '—'}，變差 {r.loss_cat or '—'}"
                  for i, r in enumerate(t.streams.head(SUMMARY_STREAMS).itertuples(index=False), start=1)] or ["  （沒有建議）"]
    return "\n".join(lines)


@dataclass(frozen=True)
class RunResult:
    written: bool
    message: str
    matchup: Matchup | None = None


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


def load_locked_slots(conn, league: League, as_of: date, first: date) -> dict[str, dict[str, str]]:
    """as_of 已鎖定（first > as_of）且最新名單頁日期 ＝ as_of 時，各隊 as_of 當天在 Yahoo 的格位；否則空。"""
    if first > as_of and wh.load_roster_date(conn) == as_of:
        return {team: dict(zip(g["player_id"], g["slot"])) for team, g in league.rosters.groupby("team")}
    return {}


def run(conn, season: int, as_of: date, now: datetime, params_path: Path, rosters_path: Path, league_path: Path,
        weeks_path: Path, schedule_path: Path, adjustments_path: Path) -> RunResult:
    """算 12 隊本週的對戰、先發與 streaming，新增一組 projection.matchup_*（spec §5）；`nba-analysis matchup` 與
    `nba update` 共用。名單整表覆寫到 league.roster，與結果在同一個 transaction 寫入。
    now（帶時區）決定 as_of 當天是否已鎖定：目標週為包含 open_from 的那一週。我隊有對手且週起始日早於 as_of 時，
    我隊這場（兩隊）改用涵蓋到 as_of − 1 的 Yahoo 比分；找不到就兩隊都不出建議，原因取今天（美東）最新一次比分抓取的錯誤。
    as_of 已鎖定且名單頁日期 ＝ as_of 時，各隊 as_of 當天用名單檔的格位。
    週曆、賽程、名單檔、league.json、params.json 的 matchup 區塊（含 week_spread）或該季預測不存在，或已過最後一週時回傳略過原因；
    其他問題直接拋出。"""
    for path in (weeks_path, schedule_path, rosters_path, league_path):
        if not path.exists():
            return RunResult(False, f"skipped: {path} not found")
    method, variance_scale = load_moves_params(params_path, "matchup")
    if variance_scale is None:
        return RunResult(False, "skipped: params.json has no matchup block; run nba-analysis backtest-matchup")
    week_spread = load_week_spread(params_path)
    if week_spread is None:
        return RunResult(False, "skipped: params.json matchup block has no week_spread; run nba-analysis backtest-matchup")
    weeks = load_weeks(weeks_path)
    if not (weeks["season"] == season).any():
        return RunResult(False, f"skipped: {weeks_path.name} has no season {season}")
    first = open_from(now, as_of)
    week = target_week(weeks, season, first - timedelta(days=1))
    if week is None:
        return RunResult(False, f"skipped: {first} is after the last week of season {season}")
    players = wh.load_players(conn)
    known = set(players["player_id"])
    league = load_league(rosters_path, league_path, known)
    matchups = load_matchups(schedule_path, weeks, set(league.rosters["team"]))
    try:
        projection_as_of, proj, values, source = load_projection(conn, season, method)
    except NoProjectionError as exc:
        return RunResult(False, f"skipped: {exc}")
    manual = active_adjustments(load_inseason_adjustments(adjustments_path, known), season, as_of)
    adjustments = merge_injuries(manual, wh.load_injuries(conn, as_of), known)
    pairs = opponents(matchups, season, week.week)
    mine_vs = [league.my_team, pairs[league.my_team]] if league.my_team in pairs else []
    scores, unavailable, score_run_id = {}, {}, None
    if mine_vs and week.start < as_of:
        found = wh.load_matchup_score(conn, season, week.week, as_of - timedelta(days=1))
        if found is not None and set(mine_vs) <= set(found[1]):
            score_run_id, scores = found[0], {t: found[1][t] for t in mine_vs}
        else:
            reason = (wh.load_score_failure(conn, datetime.combine(as_of, time(0), ET))
                      or f"找不到涵蓋到 {as_of - timedelta(days=1)} 的 Yahoo 比分")
            unavailable = dict.fromkeys(mine_vs, reason)
    locked_slots = load_locked_slots(conn, league, as_of, first)
    inp = load_inputs(conn, season, week, as_of, league, pairs, proj, values, adjustments, variance_scale, week_spread,
                      open_from=first, my_team=league.my_team, scores=scores, unavailable=unavailable,
                      locked_slots=locked_slots)
    teams = [replace(t, score_run_id=score_run_id) if t.team in scores else t for t in compute(inp)]
    m = Matchup(week, as_of, source, league.my_team, variance_scale, rosters_dirty(rosters_path, league_path),
                teams, week_spread, method, projection_as_of, inp.out_until, first)
    with conn.transaction():
        write_roster(conn, league)
        write_matchup(conn, m)
    mine = m.team(league.my_team)
    if mine.unavailable_reason is not None:
        tail = f"{mine.team} vs {mine.opponent}: no advice ({mine.unavailable_reason})"
    elif mine.opponent:
        tail = f"{mine.team} vs {mine.opponent} W = {mine.win_prob_week:.0%}"
    else:
        tail = f"{mine.team} has no opponent"
    return RunResult(True, f"wrote matchup for season {season} week {week.week} ({week.start} – {week.end}) "
                           f"from {source}: {tail}", m)
