"""模擬聯盟（spec §5.5）：蛇形選秀、每日排先發、逐週 H2H Most Categories。"""
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from analysis.categories import CATEGORIES, NEGATIVE, PCT, STAT_COLUMNS
from analysis.projection import position_group

SLOTS = ("C", "C", "PG", "SG", "SF", "PF", "G", "F", "UTIL", "UTIL")
GROUP_SLOTS = {"G": {"PG", "SG", "G"}, "F": {"SF", "PF", "F"}, "C": {"C"}}
TEAMS = 12
ROUNDS = 13
_IDX = {c: i for i, c in enumerate(STAT_COLUMNS)}


def eligible_slots(position: str) -> frozenset[str]:
    slots = {"UTIL"}
    for token in position.split("-") if position else ():
        slots |= GROUP_SLOTS.get(position_group(token), set())
    return frozenset(slots)


def snake_draft(rankings: list[list[str]], rounds: int = ROUNDS) -> list[list[str]]:
    teams = len(rankings)
    taken: set[str] = set()
    rosters: list[list[str]] = [[] for _ in range(teams)]
    cursor = [0] * teams
    for r in range(rounds):
        for t in (range(teams) if r % 2 == 0 else range(teams - 1, -1, -1)):
            ranking, i = rankings[t], cursor[t]
            while ranking[i] in taken:
                i += 1
            taken.add(ranking[i])
            rosters[t].append(ranking[i])
            cursor[t] = i + 1
    return rosters


def daily_lineup(playing: list[str], rank_index: dict[str, int], eligibility: dict[str, frozenset]) -> tuple[list[str], int]:
    open_slots = list(SLOTS)
    placed, blocked = [], 0
    for pid in sorted(playing, key=lambda p: (rank_index[p], p)):
        slot = next((s for s in open_slots if s in eligibility[pid]), None)
        if slot is None:
            blocked += bool(open_slots)
            continue
        open_slots.remove(slot)
        placed.append(pid)
    return placed, blocked


@dataclass(frozen=True)
class SeasonData:
    weeks: tuple[int, ...]
    days: tuple[tuple[int, date], ...]
    stats: dict


def season_data(games: pd.DataFrame) -> SeasonData:
    stats: dict[date, dict[str, np.ndarray]] = {}
    values = games[list(STAT_COLUMNS)].to_numpy(dtype=float)
    for pid, day, row in zip(games["player_id"], games["game_date"], values):
        stats.setdefault(day, {})[pid] = row
    days = tuple(sorted(set(zip(games["week_num"], games["game_date"])), key=lambda wd: wd[1]))
    return SeasonData(weeks=tuple(sorted({w for w, _ in days})), days=days, stats=stats)


def team_weekly_totals(roster, rank_index, eligibility, data: SeasonData) -> tuple[dict[int, np.ndarray], int]:
    totals = {w: np.zeros(len(STAT_COLUMNS)) for w in data.weeks}
    blocked = 0
    for week, day in data.days:
        today = data.stats.get(day, {})
        placed, b = daily_lineup([p for p in roster if p in today], rank_index, eligibility)
        blocked += b
        for pid in placed:
            totals[week] += today[pid]
    return totals, blocked


def _value(totals: np.ndarray, cat: str) -> float:
    if cat in PCT:
        mk, att = PCT[cat]
        return totals[_IDX[mk]] / totals[_IDX[att]] if totals[_IDX[att]] > 0 else 0.0
    return totals[_IDX[cat]]


def category_wins(a: np.ndarray, b: np.ndarray) -> tuple[int, int]:
    wins_a = wins_b = 0
    for cat in CATEGORIES:
        va, vb = _value(a, cat), _value(b, cat)
        if va == vb:
            continue
        a_better = va < vb if cat in NEGATIVE else va > vb
        wins_a += a_better
        wins_b += not a_better
    return wins_a, wins_b


def play_season(totals: list[dict[int, np.ndarray]], weeks: tuple[int, ...], seed: int) -> np.ndarray:
    n = len(totals)
    rng = np.random.default_rng(seed)
    points = np.zeros(n)
    for week in weeks:
        order = rng.permutation(n)
        for a, b in zip(order[0::2], order[1::2]):
            ca, cb = category_wins(totals[a][week], totals[b][week])
            if ca > cb:
                points[a] += 1
            elif cb > ca:
                points[b] += 1
            else:
                points[a] += 0.5
                points[b] += 0.5
    return points / len(weeks)


def run_league(tested: list[str], baseline: list[str], seat: int, seed: int, data: SeasonData,
               eligibility: dict[str, frozenset]) -> tuple[float, float]:
    rankings = [baseline] * TEAMS
    rankings[seat] = tested
    rosters = snake_draft(rankings)
    index_tested = {p: i for i, p in enumerate(tested)}
    index_base = {p: i for i, p in enumerate(baseline)}
    totals, blocked = [], 0
    for t, roster in enumerate(rosters):
        team_totals, b = team_weekly_totals(roster, index_tested if t == seat else index_base, eligibility, data)
        totals.append(team_totals)
        blocked += b
    rates = play_season(totals, data.weeks, seed)
    return float(rates[seat]), blocked / (TEAMS * len(data.weeks))
