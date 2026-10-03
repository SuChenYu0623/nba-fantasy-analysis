import pytest

from analysis.adjustments import AdjustmentError, load_adjustments

HEADER = "season,player_id,minutes,games,reason,source,updated\n"


def write(tmp_path, body):
    p = tmp_path / "adjustments.csv"
    p.write_text(HEADER + body)
    return p


def test_missing_file_is_empty(tmp_path):
    assert load_adjustments(tmp_path / "nope.csv", set()).empty


def test_valid_rows(tmp_path):
    p = write(tmp_path, "2027,1,28,70,traded to X,https://espn.com/a,2026-10-03\n2027,2,15,,rookie,https://espn.com/b,2026-10-03\n")
    df = load_adjustments(p, {"1", "2"})
    assert list(df.columns) == ["season", "player_id", "minutes", "games"]
    assert df["player_id"].tolist() == ["1", "2"]
    assert df["games"].isna().tolist() == [False, True]


def test_invalid_rows_are_all_reported(tmp_path):
    p = write(tmp_path, "2027,999,28,,r,s,2026-10-03\n2027,1,60,,r,s,2026-10-03\n2027,1,20,90,r,s,2026-10-03\n2027,1,20,,,s,2026-10-03\n")
    with pytest.raises(AdjustmentError) as err:
        load_adjustments(p, {"1"})
    msg = str(err.value)
    for expected in ("line 2: unknown player_id 999", "line 3: minutes", "line 4: games", "line 5: reason"):
        assert expected in msg


def test_duplicate_rows_are_reported(tmp_path):
    p = write(tmp_path, "2027,1,28,,r,s,2026-10-03\n2026,1,28,,r,s,2026-10-03\n2027,1,20,,r,s,2026-10-03\n2027,2,20,,,s,2026-10-03\n")
    with pytest.raises(AdjustmentError) as err:
        load_adjustments(p, {"1", "2"})
    msg = str(err.value)
    assert "line 4: duplicate of line 2" in msg
    assert "line 5: reason is required" in msg
    assert "line 3" not in msg


def test_non_integer_season_is_reported(tmp_path):
    p = write(tmp_path, "2027a,1,28,,r,s,2026-10-03\n2027,999,20,,r,s,2026-10-03\n")
    with pytest.raises(AdjustmentError) as err:
        load_adjustments(p, {"1"})
    msg = str(err.value)
    assert "line 2: season is not an integer: '2027a'" in msg
    assert "line 3: unknown player_id 999" in msg
