from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import data as wh, moves
from analysis.categories import CATEGORIES
from analysis.league import League
from analysis.projection import PROJECTION_COLUMNS
from analysis.store import INSEASON_COLUMNS, read_latest_snapshot, write_projection, write_snapshot, write_values
from analysis.valuation import VALUE_COLUMNS
from tests.support import truncate_projection

TAU2 = dict.fromkeys(CATEGORIES, 1.0)


def proj_rows(ids, pts=10.0, games=82.0) -> pd.DataFrame:
    rows = []
    for i, pid in enumerate(ids):
        row = dict.fromkeys(PROJECTION_COLUMNS, 1.0)
        row |= {"player_id": pid, "position": "G", "adjusted": False, "pts": pts + i, "games": games,
                "fga": 10.0, "fgm": 5.0, "fta": 4.0, "ftm": 3.0, "tpa": 4.0, "tpm": 1.5}
        rows.append(row)
    return pd.DataFrame(rows)[PROJECTION_COLUMNS]


def league_of(teams: dict[str, list[tuple[str, str]]], me: str = "A") -> League:
    rows = [{"team": t, "player_id": pid, "name": pid, "yahoo_positions": "PG", "slot": slot}
            for t, players in teams.items() for pid, slot in players]
    return League(me, pd.DataFrame(rows))


def test_build_state_weekly_amounts_free_agents_and_missing():
    league = league_of({"A": [("a1", "PG"), ("a2", "IL"), ("ghost", "BN")], "B": [("b1", "PG")]})
    proj = proj_rows(["a1", "a2", "b1", "f1", "f2"])
    dollars = pd.Series({"a1": 30.0, "b1": 10.0, "f1": 2.0})
    state = moves.build_state(proj, dollars, 41, league, {"a1", "b1", "f1"}, TAU2, 1.0, "src")
    assert list(state.x.columns) == list(CATEGORIES)
    assert state.x.loc["a1", "pts"] == pytest.approx(10.0 * 82 / 41)
    assert state.x.loc["b1", "tov"] == pytest.approx(-1.0 * 82 / 41)
    assert state.teams == {"A": ["a1", "ghost"], "B": ["b1"]}
    assert state.free_agents == ["f1"]
    assert state.missing == [("ghost", "A")]
    assert state.dollars["f2"] == 0.0 and state.dollars["a1"] == 30.0
    assert state.tau2.tolist() == [1.0] * len(CATEGORIES) and state.me == "A" and state.source == "src"


def test_build_state_drops_unplayed_free_agents():
    league = league_of({"A": [("a1", "PG")], "B": [("b1", "PG")]})
    state = moves.build_state(proj_rows(["a1", "b1", "f1", "f2"]), pd.Series(dtype=float), 41, league,
                              {"a1", "b1", "f1", "f2"}, TAU2, 1.0, "src", played={"a1", "f1"})
    assert state.free_agents == ["f1"] and state.played == frozenset({"a1", "f1"})


def test_build_state_without_played_keeps_all_free_agents():
    league = league_of({"A": [("a1", "PG")], "B": [("b1", "PG")]})
    for played in (set(), None):
        state = moves.build_state(proj_rows(["a1", "b1", "f1", "f2"]), pd.Series(dtype=float), 41, league,
                                  {"a1", "b1", "f1", "f2"}, TAU2, 1.0, "src", played=played)
        assert state.free_agents == ["f1", "f2"]


def test_rostered_player_without_projection_is_zero_and_listed():
    league = league_of({"A": [("a1", "PG"), ("ghost", "BN")], "B": [("b1", "PG")]})
    state = moves.build_state(proj_rows(["a1", "b1"]), pd.Series(dtype=float), 41, league, set(), TAU2, 1.0, "src")
    assert state.missing == [("ghost", "A")]
    assert "ghost" not in state.x.index


def value_rows(ids) -> pd.DataFrame:
    return pd.DataFrame([{c: 1.0 for c in VALUE_COLUMNS} | {"player_id": p, "rank": i + 1, "method": "g",
                                                            "per_game_total": 1.0, "per_game_rank": i + 1}
                         for i, p in enumerate(ids)])


def _snapshot(conn, as_of, pts):
    proj = proj_rows(["a1"], pts=pts).assign(games_played=0)[INSEASON_COLUMNS]
    write_snapshot(conn, 2027, as_of, proj, value_rows(["a1"]), "h")


def test_latest_snapshot_is_used(conn):
    truncate_projection(conn)
    assert read_latest_snapshot(conn, 2027)[0] is None
    _snapshot(conn, date(2026, 11, 1), 10.0)
    _snapshot(conn, date(2026, 11, 3), 20.0)
    as_of, proj, values = read_latest_snapshot(conn, 2027)
    assert as_of == date(2026, 11, 3)
    assert proj["pts"].tolist() == [20.0] and list(proj.columns) == INSEASON_COLUMNS
    assert values["player_id"].tolist() == ["a1"]


def _load_env(monkeypatch, weeks_left):
    players = pd.DataFrame({"player_id": ["a1", "b1"], "display_name": ["a1", "b1"], "current_team_id": "1",
                            "position": "G", "on_current_roster": True})
    weeks = pd.DataFrame({"season": [2027] * 4, "week_num": [1, 2, 3, 4],
                          "start_date": [date(2026, 10, 19) + timedelta(days=7 * i) for i in range(4)],
                          "end_date": [date(2026, 10, 25) + timedelta(days=7 * i) for i in range(4)]})
    monkeypatch.setattr(moves.wh, "load_players", lambda c: players)
    monkeypatch.setattr(moves.wh, "load_fantasy_weeks", lambda c: weeks.tail(weeks_left))
    monkeypatch.setattr(moves.wh, "load_week_counts", lambda c: {2027: 20})
    monkeypatch.setattr(moves.wh, "load_player_weeks", lambda c: pd.DataFrame({"season": []}))
    monkeypatch.setattr(moves.wh, "load_played", lambda c, season, before: {f"{season}-{before}"})
    monkeypatch.setattr(moves, "weekly_variance", lambda window: TAU2)


def test_build_state_scales_tau2_by_variance_scale():
    league = league_of({"A": [("a1", "PG")], "B": [("b1", "PG")]})
    state = moves.build_state(proj_rows(["a1", "b1"]), pd.Series(dtype=float), 41, league, set(), TAU2, 2.5, "src")
    assert state.variance_scale == 2.5 and (state.tau2 == 2.5).all()


def test_load_state_scales_tau2(conn, monkeypatch):
    truncate_projection(conn)
    _load_env(monkeypatch, 4)
    league = league_of({"A": [("a1", "PG")], "B": [("b1", "PG")]})
    write_projection(conn, 2027, proj_rows(["a1", "b1"]), "h")
    write_values(conn, 2027, value_rows(["a1", "b1"]), "h")
    state = moves.load_state(conn, 2027, league, "g", 3.0, wh.load_players(conn))
    assert (state.tau2 == 3.0).all() and state.variance_scale == 3.0


def test_load_state_prefers_snapshot_else_preseason(conn, monkeypatch):
    truncate_projection(conn)
    _load_env(monkeypatch, 4)
    league = league_of({"A": [("a1", "PG")], "B": [("b1", "PG")]})
    proj = proj_rows(["a1", "b1"])
    write_projection(conn, 2027, proj, "h")
    write_values(conn, 2027, value_rows(["a1", "b1"]), "h")
    pre = moves.load_state(conn, 2027, league, "g", 1.0, wh.load_players(conn))
    assert pre.source == "A 季前預測（2027 季）" and pre.as_of is None and pre.played is None
    assert pre.x.loc["a1", "pts"] == pytest.approx(10.0 * 82 / 20)
    _snapshot(conn, date(2026, 11, 3), 10.0)
    mid = moves.load_state(conn, 2027, league, "g", 1.0, wh.load_players(conn))
    assert mid.source == "B 季中快照 2026-11-03" and mid.as_of == date(2026, 11, 3)
    assert mid.played == frozenset({"2027-2026-11-03"})
    assert mid.x.loc["a1", "pts"] == pytest.approx(10.0 * 82 / 2)  # end_date >= 11-03：11-08、11-15 兩週


def test_load_state_without_any_projection_fails(conn, monkeypatch):
    truncate_projection(conn)
    _load_env(monkeypatch, 4)
    with pytest.raises(ValueError, match="nba-analysis project --season 2027"):
        moves.load_state(conn, 2027, league_of({"A": [("a1", "PG")]}), "g", 1.0, wh.load_players(conn))
