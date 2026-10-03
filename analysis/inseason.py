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
