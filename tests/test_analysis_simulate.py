from datetime import date, timedelta

import numpy as np

from analysis import simulate as sim
from tests.analysis_support import frame, game


def test_eligible_slots_handles_combo_and_unknown():
    assert sim.eligible_slots("G") == {"PG", "SG", "G", "UTIL"}
    assert sim.eligible_slots("C") == {"C", "UTIL"}
    assert sim.eligible_slots("G-F") == {"PG", "SG", "G", "SF", "PF", "F", "UTIL"}
    assert sim.eligible_slots("") == {"UTIL"}


def test_snake_draft_order():
    ranking = [f"p{i}" for i in range(30)]
    rosters = sim.snake_draft([ranking, ranking, ranking], rounds=2)
    assert rosters == [["p0", "p5"], ["p1", "p4"], ["p2", "p3"]]


def test_snake_draft_uses_each_teams_ranking():
    a = [f"p{i}" for i in range(10)]
    b = list(reversed(a))
    assert sim.snake_draft([a, b], rounds=1) == [["p0"], ["p9"]]


def test_daily_lineup_respects_positions_and_counts_blocked():
    elig = {f"c{i}": sim.eligible_slots("C") for i in range(5)}
    rank = {f"c{i}": i for i in range(5)}
    placed, blocked = sim.daily_lineup(list(rank), rank, elig)
    assert placed == ["c0", "c1", "c2", "c3"]  # 2 C + 2 UTIL
    assert blocked == 1


def test_category_wins_and_negative_tov():
    idx = {c: i for i, c in enumerate(sim.STAT_COLUMNS)}
    a, b = np.zeros(len(sim.STAT_COLUMNS)), np.zeros(len(sim.STAT_COLUMNS))
    a[idx["pts"]], b[idx["pts"]] = 10, 5
    a[idx["tov"]], b[idx["tov"]] = 1, 3
    a[idx["fgm"]], a[idx["fga"]] = 5, 10
    b[idx["fgm"]], b[idx["fga"]] = 4, 10
    assert sim.category_wins(a, b) == (3, 0)


def _season(players, days=14):
    rows = []
    for d in range(days):
        day = date(2025, 10, 20) + timedelta(days=d)
        for pid, (pos, pts) in players.items():
            rows.append(game(pid, day, 2026, position=pos, week_num=d // 7 + 1, pts=pts, reb=pts, ast=pts,
                             stl=pts, blk=pts, tpm=pts, tpa=pts * 2, fgm=pts, fga=pts * 2, ftm=pts, fta=pts * 2, tov=0, dd=1))
    return frame(rows)


def test_stronger_team_always_wins():
    data = sim.season_data(_season({"s": ("G", 10), "w": ("G", 1)}))
    elig = {"s": sim.eligible_slots("G"), "w": sim.eligible_slots("G")}
    totals = [sim.team_weekly_totals(["s"], {"s": 0}, elig, data)[0], sim.team_weekly_totals(["w"], {"w": 0}, elig, data)[0]]
    rates = sim.play_season(totals, data.weeks, seed=0)
    assert list(rates) == [1.0, 0.0]


def test_identical_teams_tie():
    data = sim.season_data(_season({"a": ("G", 5), "b": ("G", 5)}))
    elig = {p: sim.eligible_slots("G") for p in "ab"}
    totals = [sim.team_weekly_totals([p], {p: 0}, elig, data)[0] for p in "ab"]
    assert list(sim.play_season(totals, data.weeks, seed=0)) == [0.5, 0.5]


def test_run_league_is_deterministic():
    players = {f"p{i:03d}": ("GFC"[i % 3], 1 + i % 7) for i in range(200)}
    data = sim.season_data(_season(players))
    elig = {p: sim.eligible_slots(pos) for p, (pos, _) in players.items()}
    tested = sorted(players)
    baseline = sorted(players, reverse=True)
    first = sim.run_league(tested, baseline, seat=3, seed=7, data=data, eligibility=elig)
    second = sim.run_league(tested, baseline, seat=3, seed=7, data=data, eligibility=elig)
    assert first == second
    assert 0.0 <= first[0] <= 1.0
