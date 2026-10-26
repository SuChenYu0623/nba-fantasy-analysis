"""子專案 B：季中每日更新（spec docs/superpowers/specs/2026-10-03-inseason-update-design.md §4）。
凍結的季前 prior ＋ 本季逐場 → 剩餘賽季的每場預測與剩餘場數。"""
import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.categories import STAT_COLUMNS
from analysis.inseason_adjustments import active_adjustments, load_inseason_adjustments, merge_injuries
from analysis.projection import PCT_STATS, RATE_STATS, TARGET_PREFIX, TRAIN_SEASONS, position_group, primary_positions
from analysis.store import INSEASON_COLUMNS, params_hash, read_prior, write_snapshot
from analysis.valuation import add_per_game, check_dollars, load_replacement_delta, value_players, weekly_variance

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
                      adjustments: pd.DataFrame | None = None, *, current_teams: pd.Series | None = None) -> pd.DataFrame:
    """球隊解析順序：current_teams（每日名單）→ 本季最近一場出賽的球隊 → fallback_teams（spec §4.3）。"""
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
            adjusted[pid] = True
        return_date = row["return_date"]
        if return_date is not None and not pd.isna(return_date) and return_date > as_of:
            resume[pid] = return_date
            adjusted[pid] = True

    last_team = played.sort_values(["game_date", "event_id"]).groupby("player_id")["team_id"].last()
    teams = last_team.reindex(index).fillna(fallback_teams.reindex(index))
    if current_teams is not None:
        teams = current_teams.reindex(index).fillna(teams)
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


@dataclass(frozen=True)
class RunResult:
    written: bool
    message: str
    players: int = 0


def load_inseason_params(path: Path) -> tuple[InseasonParams | None, str]:
    """讀一次 params.json，回傳 (inseason 參數或 None, valuation.method)。"""
    if not path.exists():
        raise FileNotFoundError(f"{path} 不存在，請先執行 nba-analysis backtest")
    try:
        raw = json.loads(path.read_text())
        method = raw["valuation"]["method"]
        if "inseason" not in raw:
            return None, method
        block = raw["inseason"]
        return InseasonParams(float(block["lambda"]), float(block["minutes_m0"]),
                              float(block["minutes_half_life"]), float(block["games_g0"])), method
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
    params, method = load_inseason_params(params_path)
    if params is None:
        return RunResult(False, "skipped: params.json has no inseason block; run nba-analysis backtest-inseason")
    delta = load_replacement_delta(params_path)
    if delta is None:
        return RunResult(False, "skipped: params.json has no valuation.replacement_delta; "
                                f"run nba-analysis calibrate-replacement --season {season}")

    games, players = wh.load_games(conn), wh.load_players(conn)
    roster = players[players["on_current_roster"].astype(bool)]
    known = set(players["player_id"])
    manual = active_adjustments(load_inseason_adjustments(adjustments_path, known), season, as_of)
    adjustments = merge_injuries(manual, wh.load_injuries(conn, as_of), known)
    history = games[pd.to_datetime(games["game_date"]) < pd.Timestamp(as_of)]
    proj = update_projection(prior, history[history["season"] == season], primary_positions(history), schedule,
                             players.set_index("player_id")["current_team_id"], as_of, params, adjustments,
                             current_teams=roster.set_index("player_id")["current_team_id"])
    pool = set(roster["player_id"]) | set(manual.index)  # ESPN 傷兵不擴大名單，只有手動檔的球員會加入
    proj = proj[proj["player_id"].isin(pool)].reset_index(drop=True)

    player_weeks = wh.load_player_weeks(conn)
    window = player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)]
    tau2 = weekly_variance(window) if method == "g" else None
    weeks = remaining_weeks(wh.load_fantasy_weeks(conn), season, as_of)
    values = value_players(proj, weeks, method, tau2, replacement_delta=delta)
    check_dollars(values)
    values = add_per_game(values, proj, weeks, method, tau2)
    write_snapshot(conn, season, as_of, proj, values, params_hash(params_path, adjustments_path))
    return RunResult(True, f"wrote {len(proj)} players for season {season} as of {as_of}", len(proj))
