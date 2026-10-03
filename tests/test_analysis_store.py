import numpy as np
import pandas as pd

from analysis.projection import PROJECTION_COLUMNS
from analysis.store import params_hash, read_projection, write_projection, write_values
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
    values = pd.DataFrame([{c: 0.5 for c in VALUE_COLUMNS} | {"player_id": "1", "rank": 1, "method": "g"}])
    write_values(conn, 2027, values, "h")
    write_values(conn, 2027, values, "h")
    assert conn.execute("SELECT count(*), max(rank) FROM projection.player_value").fetchone() == (1, 1)
