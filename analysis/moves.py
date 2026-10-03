"""Waiver 與交易建議（C spec §3–§5）：以我隊每週對 11 隊的預期勝類數評估。"""
from dataclasses import dataclass

import numpy as np
import pandas as pd

from analysis import data as wh
from analysis.categories import CATEGORIES
from analysis.inseason import remaining_weeks
from analysis.league import League
from analysis.matchup import expected_wins, team_amounts, win_probs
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
