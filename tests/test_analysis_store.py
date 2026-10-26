from datetime import date

import numpy as np
import pandas as pd

from analysis.categories import CATEGORIES
from analysis.projection import PRIOR_COLUMNS, PROJECTION_COLUMNS
from analysis.store import (
    INSEASON_COLUMNS, VALUE_FIELDS, params_hash, read_prior, read_projection, read_snapshot, read_values, write_prior,
    write_projection, write_snapshot, write_values,
)
from analysis.valuation import VALUE_COLUMNS
from tests.support import truncate_projection


def test_params_hash_changes_with_content(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("x")
    h1 = params_hash(a, b)
    b.write_text("y")
    assert len(h1) == 16 and params_hash(a, b) != h1


def test_write_and_read_projection_overwrites_season(conn):
    truncate_projection(conn)
    proj = pd.DataFrame([{c: 1.0 for c in PROJECTION_COLUMNS} | {"player_id": "1", "position": "G", "adjusted": False}])
    write_projection(conn, 2027, proj, "h1")
    write_projection(conn, 2027, proj.assign(minutes=2.0), "h2")
    back = read_projection(conn, 2027)
    assert list(back.columns) == PROJECTION_COLUMNS
    assert back["minutes"].tolist() == [2.0]
    assert conn.execute("SELECT params_hash FROM projection.player_projection").fetchall() == [("h2",)]


def test_write_values(conn):
    truncate_projection(conn)
    values = pd.DataFrame([{c: 0.5 for c in VALUE_COLUMNS} | {"player_id": "1", "rank": 1, "method": "g",
                                                              "per_game_total": 0.25, "per_game_rank": 3}])
    write_values(conn, 2027, values, "h")
    write_values(conn, 2027, values, "h")
    assert conn.execute("SELECT count(*), max(rank) FROM projection.player_value").fetchone() == (1, 1)
    back = read_values(conn, 2027, "g")
    assert back[["per_game_total", "per_game_rank"]].values.tolist() == [[0.25, 3]]


def test_read_values_accepts_rows_without_per_game(conn):
    truncate_projection(conn)
    zeros = ", ".join(["0"] * len(CATEGORIES))
    conn.execute(f"INSERT INTO projection.player_value (season, method, player_id, {', '.join(CATEGORIES)}, total, rank, "
                 f"dollars, params_hash) VALUES (2027, 'g', '1', {zeros}, 0.5, 1, 30, 'h')")
    back = read_values(conn, 2027, "g")
    assert back["dollars"].tolist() == [30.0] and back["per_game_rank"].isna().all()


def _prior(value: float) -> pd.DataFrame:
    return pd.DataFrame(
        [{"player_id": "1", "key": "r_pts", "value": value, "strength": 120.0},
         {"player_id": "1", "key": "minutes", "value": 30.0, "strength": np.nan}],
        columns=PRIOR_COLUMNS,
    )


def test_write_and_read_prior_overwrites_season(conn):
    truncate_projection(conn)
    write_prior(conn, 2027, _prior(0.5), "h1")
    write_prior(conn, 2027, _prior(0.7), "h2")
    write_prior(conn, 2026, _prior(0.1), "h0")
    back = read_prior(conn, 2027).set_index("key")
    assert list(read_prior(conn, 2027).columns) == PRIOR_COLUMNS
    assert back.loc["r_pts", "value"] == 0.7 and back.loc["r_pts", "strength"] == 120.0
    assert np.isnan(back.loc["minutes", "strength"])
    assert read_prior(conn, 2028).empty


def _snapshot_rows(minutes: float):
    proj = pd.DataFrame([{c: 1.0 for c in INSEASON_COLUMNS} | {"player_id": "1", "position": "G", "adjusted": False,
                                                                "minutes": minutes, "games_played": 3}])
    values = pd.DataFrame([{c: 0.5 for c in VALUE_COLUMNS} | {"player_id": "1", "rank": 1, "method": "g",
                                                              "per_game_total": 0.5, "per_game_rank": 1}])
    return proj, values


def test_snapshot_same_day_overwrites_other_days_kept(conn):
    truncate_projection(conn)
    write_snapshot(conn, 2027, date(2026, 11, 1), *_snapshot_rows(30.0), "h")
    write_snapshot(conn, 2027, date(2026, 11, 2), *_snapshot_rows(31.0), "h")
    write_snapshot(conn, 2027, date(2026, 11, 2), *_snapshot_rows(32.0), "h")
    rows = conn.execute(
        "SELECT as_of, minutes, games_played FROM projection.inseason_projection ORDER BY as_of"
    ).fetchall()
    assert rows == [(date(2026, 11, 1), 30.0, 3), (date(2026, 11, 2), 32.0, 3)]
    assert conn.execute("SELECT count(*), count(per_game_rank) FROM projection.inseason_value").fetchone() == (2, 2)


def test_read_snapshot_reads_given_day(conn):
    truncate_projection(conn)
    write_snapshot(conn, 2027, date(2026, 11, 1), *_snapshot_rows(30.0), "h")
    write_snapshot(conn, 2027, date(2026, 11, 2), *_snapshot_rows(31.0), "h")
    proj, values = read_snapshot(conn, 2027, date(2026, 11, 1))
    assert list(proj.columns) == INSEASON_COLUMNS and proj["minutes"].tolist() == [30.0]
    assert list(values.columns) == VALUE_FIELDS and values["player_id"].tolist() == ["1"]
    proj, values = read_snapshot(conn, 2027, date(2026, 11, 3))
    assert proj.empty and values.empty
    assert list(proj.columns) == INSEASON_COLUMNS and list(values.columns) == VALUE_FIELDS
