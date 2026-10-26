import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from analysis import inseason as ins
from analysis.categories import STAT_COLUMNS
from analysis.projection import PRIOR_COLUMNS, PRIOR_KEYS, TARGET_GROUPS, TARGET_PREFIX
from analysis.store import write_prior
from tests.analysis_support import frame
from tests.support import truncate_projection

OPEN = date(2026, 10, 20)
N = 160
IDS = [f"{i:03d}" for i in range(N)]
BLOCK = {"lambda": 0.5, "minutes_m0": 5.0, "minutes_half_life": 10.0, "games_g0": 20.0, "report": "r.md"}


def _prior() -> pd.DataFrame:
    rows = [{"player_id": TARGET_PREFIX + g, "key": k, "value": 0.2, "strength": 50.0} for g in TARGET_GROUPS for k in PRIOR_KEYS]
    rows += [{"player_id": TARGET_PREFIX + g, "key": "avail", "value": 0.7, "strength": np.nan} for g in TARGET_GROUPS]
    for i, pid in enumerate(IDS):
        rows += [{"player_id": pid, "key": k, "value": 0.3 + i * 0.001, "strength": 100.0} for k in PRIOR_KEYS]
        rows += [{"player_id": pid, "key": "minutes", "value": 20.0 + i * 0.05, "strength": np.nan},
                 {"player_id": pid, "key": "avail", "value": 0.8, "strength": np.nan}]
    return pd.DataFrame(rows, columns=PRIOR_COLUMNS)


@pytest.fixture
def env(conn, tmp_path, monkeypatch):
    truncate_projection(conn)
    sched = pd.DataFrame([{"season": 2027, "game_date": OPEN + timedelta(days=i), "team_id": "1"} for i in range(60)])
    weeks = pd.DataFrame([{"season": 2027, "week_num": w + 1, "start_date": OPEN + timedelta(days=7 * w),
                           "end_date": OPEN + timedelta(days=7 * w + 6)} for w in range(9)])
    players = pd.DataFrame({"player_id": IDS, "display_name": IDS, "current_team_id": "1", "position": "G",
                            "on_current_roster": [True] * (N - 1) + [False]})
    monkeypatch.setattr(ins.wh, "load_schedule", lambda c: sched)
    monkeypatch.setattr(ins.wh, "load_fantasy_weeks", lambda c: weeks)
    monkeypatch.setattr(ins.wh, "load_games", lambda c: frame([]))
    monkeypatch.setattr(ins.wh, "load_players", lambda c: players)
    monkeypatch.setattr(ins.wh, "load_player_weeks", lambda c: pd.DataFrame(columns=["season"]))
    monkeypatch.setattr(ins.wh, "load_injuries", lambda c, d: pd.DataFrame(columns=["player_id", "fantasy_status", "return_date"]))
    params = tmp_path / "params.json"
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z", "replacement_delta": 0.0}, "inseason": BLOCK}))
    return conn, params, tmp_path / "inseason_adjustments.csv"


def test_skips_outside_regular_season(env):
    conn, params, adj = env
    result = ins.run(conn, 2027, OPEN - timedelta(days=1), params, adj)
    assert not result.written and "outside the 2027 regular season" in result.message


def test_skips_without_prior(env):
    conn, params, adj = env
    result = ins.run(conn, 2027, OPEN, params, adj)
    assert not result.written and "nba-analysis project --season 2027" in result.message


def test_skips_without_inseason_params(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z"}}))
    result = ins.run(conn, 2027, OPEN, params, adj)
    assert not result.written and "backtest-inseason" in result.message


def test_skips_without_replacement_delta(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z"}, "inseason": BLOCK}))
    result = ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    assert not result.written
    assert "nba-analysis calibrate-replacement --season 2027" in result.message
    assert conn.execute("SELECT count(*) FROM projection.inseason_value").fetchone() == (0,)
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z", "replacement_delta": "x"},
                                  "inseason": BLOCK}))
    with pytest.raises(ValueError, match="params.json is invalid"):
        ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)


def test_snapshot_uses_replacement_delta(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "z", "replacement_delta": 5.0},
                                  "inseason": BLOCK}))
    assert ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj).written
    top, band = conn.execute("SELECT sum(dollars) FILTER (WHERE rank <= 156), "
                             "count(*) FILTER (WHERE rank > 156 AND dollars = 1) FROM projection.inseason_value").fetchone()
    assert top == pytest.approx(2400) and band > 0


def test_writes_snapshot_for_roster_pool_and_overwrites_same_day(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    first = ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    assert first.written and first.players == N - 1
    count = conn.execute("SELECT count(*) FROM projection.inseason_projection WHERE as_of = %s", (OPEN + timedelta(days=3),)).fetchone()
    assert count == (N - 1,)
    assert conn.execute("SELECT count(*), sum(dollars) FROM projection.inseason_value").fetchone() == (N - 1, pytest.approx(2400))
    assert conn.execute("SELECT count(per_game_total), min(per_game_rank), max(per_game_rank) "
                        "FROM projection.inseason_value").fetchone() == (N - 1, 1, N - 1)


def test_adjusted_off_roster_player_joins_pool(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    adj.write_text("season,player_id,from_date,return_date,minutes,reason,source\n2027,159,2026-10-21,,25,signed,news\n")
    result = ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    assert result.players == N
    row = conn.execute("SELECT minutes, adjusted FROM projection.inseason_projection WHERE player_id = '159'").fetchone()
    assert row == (25.0, True)


def _injury(pid: str, return_date: date) -> pd.DataFrame:
    return pd.DataFrame([{"player_id": pid, "fantasy_status": "OUT", "return_date": return_date}])


def test_espn_return_date_reduces_remaining_games(env, monkeypatch):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    as_of = OPEN + timedelta(days=3)
    ins.run(conn, 2027, as_of, params, adj)
    healthy = conn.execute("SELECT games FROM projection.inseason_projection WHERE player_id = '000'").fetchone()[0]
    monkeypatch.setattr(ins.wh, "load_injuries", lambda c, d: _injury("000", as_of + timedelta(days=20)))
    ins.run(conn, 2027, as_of, params, adj)
    hurt = conn.execute("SELECT games FROM projection.inseason_projection WHERE player_id = '000'").fetchone()[0]
    assert hurt < healthy


def test_espn_injured_player_not_on_roster_is_not_added(env, monkeypatch):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    as_of = OPEN + timedelta(days=3)
    monkeypatch.setattr(ins.wh, "load_injuries", lambda c, d: _injury("159", as_of + timedelta(days=20)))
    assert ins.run(conn, 2027, as_of, params, adj).players == N - 1
    assert conn.execute("SELECT count(*) FROM projection.inseason_projection WHERE player_id = '159'").fetchone() == (0,)


def test_load_inseason_params(tmp_path):
    path = tmp_path / "params.json"
    path.write_text(json.dumps({"inseason": BLOCK}))
    path.write_text(json.dumps({"valuation": {"method": "z"}, "inseason": BLOCK}))
    assert ins.load_inseason_params(path) == (ins.InseasonParams(0.5, 5.0, 10.0, 20.0), "z")
    path.write_text(json.dumps({"valuation": {"method": "g"}}))
    assert ins.load_inseason_params(path) == (None, "g")
    path.write_text(json.dumps({"valuation": {"method": "z"}, "inseason": {"lambda": 1}}))
    with pytest.raises(ValueError, match="params.json is invalid"):
        ins.load_inseason_params(path)


def test_run_requires_params_file_and_valuation_method(env):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    params.write_text(json.dumps({"inseason": BLOCK}))
    with pytest.raises(ValueError, match="params.json is invalid"):
        ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    params.unlink()
    with pytest.raises(FileNotFoundError, match="nba-analysis backtest"):
        ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)


def test_method_g_writes_snapshot(env, monkeypatch):
    conn, params, adj = env
    write_prior(conn, 2027, _prior(), "h")
    params.write_text(json.dumps({"projection": {}, "valuation": {"method": "g", "replacement_delta": 0.0}, "inseason": BLOCK}))
    rows = [{"season": 2026, "player_id": pid, "week_num": w, **{c: 1.0 + ((i * w) % 5) * 0.3 for c in STAT_COLUMNS}}
            for i, pid in enumerate(IDS) for w in range(1, 17)]
    monkeypatch.setattr(ins.wh, "load_player_weeks", lambda c: pd.DataFrame(rows))
    result = ins.run(conn, 2027, OPEN + timedelta(days=3), params, adj)
    assert result.written
    assert conn.execute("SELECT count(*), min(method) FROM projection.inseason_value").fetchone() == (N - 1, "g")
