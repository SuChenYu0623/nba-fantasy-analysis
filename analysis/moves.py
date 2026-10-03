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
