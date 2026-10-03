from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import inseason as ins
from analysis.projection import PRIOR_COLUMNS, PRIOR_KEYS, TARGET_GROUPS, TARGET_PREFIX
from analysis.store import INSEASON_COLUMNS
from tests.analysis_support import frame, game

OPEN = date(2026, 10, 20)
P = ins.InseasonParams(lam=1.0, minutes_m0=5.0, minutes_half_life=10.0, games_g0=20.0)
NO_POS = pd.Series(dtype=str)


def day(n: int) -> date:
    return OPEN + timedelta(days=n)


def prior_frame(*players: str) -> pd.DataFrame:
    rows = [{"player_id": TARGET_PREFIX + g, "key": k, "value": 0.2, "strength": 50.0} for g in TARGET_GROUPS for k in PRIOR_KEYS]
    rows += [{"player_id": TARGET_PREFIX + g, "key": "avail", "value": 0.7, "strength": np.nan} for g in TARGET_GROUPS]
    for pid in players:
        rows += [{"player_id": pid, "key": k, "value": 0.5, "strength": 100.0} for k in PRIOR_KEYS]
        rows += [{"player_id": pid, "key": "minutes", "value": 30.0, "strength": np.nan},
                 {"player_id": pid, "key": "avail", "value": 0.8, "strength": np.nan}]
    return pd.DataFrame(rows, columns=PRIOR_COLUMNS)


def schedule(days: int = 30) -> pd.DataFrame:
    rows = [{"season": 2027, "game_date": day(i), "team_id": "1"} for i in range(days)]
    rows += [{"season": 2027, "game_date": day(i), "team_id": "2"} for i in range(0, days, 2)]
    return pd.DataFrame(rows)


def run(prior, games, as_of, params=P, positions=NO_POS, teams=None, adjustments=None, current_teams=None):
    teams = pd.Series({"a": "1"}) if teams is None else teams
    out = ins.update_projection(prior, frame(games), positions, schedule(), teams, as_of, params, adjustments,
                               current_teams=current_teams)
    assert list(out.columns) == INSEASON_COLUMNS
    return out.set_index("player_id")


def test_blend_falls_back_to_start_when_no_weight():
    assert ins.blend([0.5], [100.0], [30.0], [60.0]).tolist() == [0.5]
    assert ins.blend([0.5], [0.0], [0.0], [0.0]).tolist() == [0.5]
    assert ins.blend([0.5], [0.0], [30.0], [60.0]).tolist() == [0.5]
    assert ins.blend([0.5], [0.0], [45.0], [60.0]).tolist() == [0.75]


def test_no_season_data_returns_prior():
    a = run(prior_frame("a"), [], OPEN).loc["a"]
    assert a["minutes"] == 30.0
    assert a["fga"] == pytest.approx(15.0) and a["fgm"] == pytest.approx(7.5)
    assert a["pts"] == pytest.approx(15.0) and a["dd_rate"] == pytest.approx(0.5)
    assert a["games"] == pytest.approx(30 * 0.8)
    assert a["games_played"] == 0 and not a["adjusted"]


def test_lots_of_data_moves_to_observed():
    games = [game("a", day(i), 2027, minutes=30, team_id="1", pts=30) for i in range(20)]
    a = run(prior_frame("a"), games, day(20), ins.InseasonParams(0.001, 5.0, 10.0, 20.0)).loc["a"]
    assert a["pts"] == pytest.approx(30.0, rel=1e-3)
    assert a["games_played"] == 20


def test_minutes_half_life_weights_recent_games():
    games = [game("a", day(0), 2027, minutes=20, team_id="1"), game("a", day(1), 2027, minutes=40, team_id="1")]
    a = run(prior_frame("a"), games, day(2), ins.InseasonParams(1.0, 0.0, 1.0, 20.0)).loc["a"]
    assert a["minutes"] == pytest.approx((40 + 0.5 * 20) / 1.5)


def test_availability_and_remaining_games():
    games = [game("a", day(i), 2027, minutes=30, team_id="1") for i in range(5)]
    a = run(prior_frame("a"), games, day(10)).loc["a"]
    avail = (0.8 * 20 + 5) / (20 + 10)
    assert a["games"] == pytest.approx(20 * avail)


def test_traded_player_follows_new_team():
    games = [game("a", day(i), 2027, minutes=30, team_id="1") for i in range(3)]
    games += [game("a", day(i), 2027, minutes=30, team_id="2") for i in (4, 6)]
    a = run(prior_frame("a"), games, day(8)).loc["a"]
    remaining = len(range(8, 30, 2))
    avail = (0.8 * 20 + 2) / (20 + 2)
    assert a["games"] == pytest.approx(remaining * avail)
    assert a["games_played"] == 5


def test_roster_team_overrides_last_played_team():
    games = [game("a", day(i), 2027, minutes=30, team_id="1") for i in range(6)]
    a = run(prior_frame("a"), games, day(8), current_teams=pd.Series({"a": "2"})).loc["a"]
    assert a["games"] == pytest.approx(len(range(8, 30, 2)) * 0.8)
    assert a["games_played"] == 6
    stay = run(prior_frame("a"), games, day(8), current_teams=pd.Series({"a": "1"})).loc["a"]
    assert stay["games"] == pytest.approx(22 * ((0.8 * 20 + 6) / (20 + 8)))


def test_no_team_means_no_remaining():
    z = run(prior_frame("z"), [], day(3), teams=pd.Series({"z": np.nan})).loc["z"]
    assert z["games"] == 0.0 and z["minutes"] == 30.0


def test_new_player_uses_group_target():
    games = [game("n", day(i), 2027, minutes=20, team_id="1", position="C", pts=10) for i in range(2)]
    n = run(prior_frame(), games, day(2), positions=pd.Series({"n": "C"}), teams=pd.Series(dtype=object)).loc["n"]
    rate = (0.2 * 50 + 20) / (50 + 40)
    assert n["minutes"] == pytest.approx(20.0)
    assert n["pts"] == pytest.approx(rate * 20)
    avail = (0.7 * 20 + 2) / (20 + 2)
    assert n["games"] == pytest.approx(28 * avail)
    assert n["position"] == "C"


def test_adjustment_overrides_minutes_and_delays_return():
    adj = pd.DataFrame({"return_date": [day(20)], "minutes": [10.0]}, index=pd.Index(["a"], name="player_id"))
    a = run(prior_frame("a"), [], day(10), adjustments=adj).loc["a"]
    assert a["minutes"] == 10.0 and a["adjusted"]
    assert a["games"] == pytest.approx(10 * 0.8)


def test_zero_minutes_means_zero_dd():
    adj = pd.DataFrame({"return_date": [None], "minutes": [0.0]}, index=pd.Index(["a"], name="player_id"))
    a = run(prior_frame("a"), [], day(1), adjustments=adj).loc["a"]
    assert a["dd_rate"] == 0.0 and a["pts"] == 0.0


def test_adjusted_only_when_adjustment_changes_something():
    past = pd.DataFrame({"return_date": [day(-2)], "minutes": [np.nan]}, index=pd.Index(["a"], name="player_id"))
    assert not run(prior_frame("a"), [], day(3), adjustments=past).loc["a"]["adjusted"]
    future = pd.DataFrame({"return_date": [day(10)], "minutes": [np.nan]}, index=past.index)
    assert run(prior_frame("a"), [], day(3), adjustments=future).loc["a"]["adjusted"]


def test_adjusted_player_without_prior_or_games_is_projected():
    adj = pd.DataFrame({"return_date": [None], "minutes": [15.0]}, index=pd.Index(["s"], name="player_id"))
    s = run(prior_frame(), [], day(1), teams=pd.Series({"s": "1"}), adjustments=adj).loc["s"]
    assert s["minutes"] == 15.0 and s["pts"] == pytest.approx(0.2 * 15)
    assert s["games"] == pytest.approx(29 * 0.7)


def test_remaining_weeks_and_regular_season():
    weeks = pd.DataFrame({"season": [2027, 2027], "week_num": [1, 2],
                          "start_date": [date(2026, 10, 20), date(2026, 10, 27)],
                          "end_date": [date(2026, 10, 26), date(2026, 11, 2)]})
    assert ins.remaining_weeks(weeks, 2027, date(2026, 10, 26)) == 2
    assert ins.remaining_weeks(weeks, 2027, date(2026, 10, 27)) == 1
    assert ins.remaining_weeks(weeks, 2027, date(2026, 11, 3)) == 0
    sched = schedule()
    assert ins.in_regular_season(sched, 2027, OPEN) and ins.in_regular_season(sched, 2027, day(29))
    assert not ins.in_regular_season(sched, 2027, day(-1)) and not ins.in_regular_season(sched, 2027, day(30))
    assert not ins.in_regular_season(sched, 2028, OPEN)


def test_season_of():
    assert ins.season_of(date(2026, 10, 20)) == 2027
    assert ins.season_of(date(2027, 3, 1)) == 2027
    assert ins.season_of(date(2027, 7, 1)) == 2028
