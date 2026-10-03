from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import backtest as bt
from analysis.projection import ProjectionParams, project
from tests.analysis_support import frame, game

NO_BIOS = pd.DataFrame(columns=["player_id", "birth_date"])


def season_games(pid, season, start, n=40, **kw):
    return [game(pid, start + timedelta(days=2 * i), season, **kw) for i in range(n)]


def league(seasons=(2023, 2024, 2025, 2026)):
    rows = []
    for s in seasons:
        start = date(s - 1, 10, 25)
        for i in range(12):
            rows += season_games(f"p{i}", s, start, minutes=30, position="GFC"[i % 3], pts=8 + i, reb=3 + i % 5,
                                 ast=2 + i % 4, stl=1, blk=i % 2, tov=2, fga=10, fgm=4 + i % 3, fta=4, ftm=3, tpa=4, tpm=1 + i % 2)
    return frame(rows)


OPENERS = {s: date(s - 1, 10, 25) for s in (2023, 2024, 2025, 2026)}


def test_standardized_rmse():
    pred, actual, w = np.array([1.0, 3.0]), np.array([2.0, 4.0]), np.array([1.0, 1.0])
    assert bt.standardized_rmse(pred, actual, w) == pytest.approx(1.0 / 1.0)


def test_perfect_projection_has_zero_error():
    games = league()
    actual = games[games["season"] == 2026]
    tot = actual.groupby("player_id").sum(numeric_only=True)
    gp = actual.groupby("player_id").size()
    proj = pd.DataFrame({"player_id": tot.index, "minutes": 30.0, "games": gp.values.astype(float)})
    for c in ("fgm", "fga", "ftm", "fta", "tpm", "tpa", "pts", "reb", "ast", "stl", "blk", "tov"):
        proj[c] = (tot[c] / gp).values
    proj["dd_rate"] = (tot["dd"] / gp).values
    errors = bt.per_game_errors(proj, games, 2026)
    assert set(errors) == set(bt.CATEGORIES) | {"mean"}
    assert errors["mean"] == pytest.approx(0.0, abs=1e-9)


def test_layer1_uses_only_prior_seasons():
    games = league()
    poisoned = games.copy()
    poisoned.loc[poisoned["season"] == 2026, "pts"] = 999
    params = ProjectionParams(1.0, "league", "season", False)
    a = project(games, NO_BIOS, OPENERS[2026], 2026, params)
    b = project(poisoned, NO_BIOS, OPENERS[2026], 2026, params)
    pd.testing.assert_frame_equal(a, b)


def test_run_layer1_returns_ranked_grid_and_best():
    grid, games_results, best = bt.run_layer1(league(), NO_BIOS, OPENERS, targets=(2025, 2026))
    assert len(grid) == 64
    assert grid["score"].is_monotonic_increasing
    assert list(games_results["games_k"]) == [5.0, 10.0, 20.0, 41.0, 82.0]
    top = grid.iloc[0]
    assert (best.decay, best.shrink_target, best.minutes_basis, best.age_adjust) == (
        top["decay"], top["shrink_target"], top["minutes_basis"], top["age_adjust"])
    assert best.games_k == games_results.sort_values(["rmse", "games_k"]).iloc[0]["games_k"]


def test_games_error_counts_absent_players_as_zero_games():
    rows = season_games("a", 2025, date(2024, 10, 25), n=20, minutes=30)
    rows += season_games("b", 2025, date(2024, 10, 25), n=20, minutes=30)
    rows += season_games("c", 2025, date(2024, 10, 25), n=5, minutes=30)
    rows += season_games("a", 2026, date(2025, 10, 25), n=10, minutes=30)
    rows += season_games("c", 2026, date(2025, 10, 25), n=10, minutes=30)
    proj = pd.DataFrame({"player_id": ["a", "b", "c"], "games": [12.0, 8.0, 50.0]})
    # a: 12 vs 10 -> 2; b: 8 vs 0 (absent) -> 8; c excluded (150 min < 500)
    assert bt.games_error(proj, frame(rows), 2026) == pytest.approx(np.sqrt((2**2 + 8**2) / 2))
