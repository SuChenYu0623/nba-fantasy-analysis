from datetime import date

import pandas as pd
import pytest

from analysis.inseason_adjustments import (
    InseasonAdjustmentError,
    active_adjustments,
    load_inseason_adjustments,
    merge_injuries,
)

HEADER = "season,player_id,from_date,return_date,minutes,reason,source\n"


def write(tmp_path, body: str):
    path = tmp_path / "inseason_adjustments.csv"
    path.write_text(HEADER + body)
    return path


def test_missing_file_is_empty(tmp_path):
    adj = load_inseason_adjustments(tmp_path / "none.csv", {"1"})
    assert adj.empty and list(adj.columns) == ["season", "player_id", "from_date", "return_date", "minutes"]


def test_parses_optional_fields(tmp_path):
    adj = load_inseason_adjustments(write(tmp_path, "2027,1,2026-11-01,2026-11-20,,ankle,espn\n2027,2,2026-11-03,,24,role,beat\n"), {"1", "2"})
    first, second = adj.iloc[0], adj.iloc[1]
    assert (first["season"], first["from_date"], first["return_date"]) == (2027, date(2026, 11, 1), date(2026, 11, 20))
    assert pd.isna(first["minutes"])
    assert second["return_date"] is None and second["minutes"] == 24.0


def test_reports_every_problem(tmp_path):
    body = (
        "2027,999,2026-11-01,,,r,s\n"           # line 2 unknown player
        "2027,1,11/01/2026,,,r,s\n"            # line 3 bad from_date
        "2027,1,2026-11-05,2026-11-01,,r,s\n"  # line 4 return before from
        "2027,1,2026-11-06,,50,r,s\n"          # line 5 minutes out of range
        "2027,1,2026-11-06,,20,,s\n"           # line 6 duplicate of 5, reason missing
        "x,1,2026-11-07,,,r,\n"                # line 7 bad season, source missing
    )
    with pytest.raises(InseasonAdjustmentError) as exc:
        load_inseason_adjustments(write(tmp_path, body), {"1"})
    msg = str(exc.value)
    for expected in ("line 2: unknown player_id 999", "line 3: from_date is not YYYY-MM-DD", "line 4: return_date is before from_date",
                     "line 5: minutes must be within 0-48", "line 6: duplicate of line 5", "line 6: reason is required",
                     "line 7: season is not an integer", "line 7: source is required"):
        assert expected in msg


def test_missing_columns(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("season,player_id\n")
    with pytest.raises(InseasonAdjustmentError, match="missing columns"):
        load_inseason_adjustments(path, {"1"})


def test_active_takes_latest_effective_row(tmp_path):
    adj = load_inseason_adjustments(write(tmp_path, (
        "2027,1,2026-11-01,2026-11-20,,ankle,espn\n"
        "2027,1,2026-11-10,,18,minutes cap,beat\n"
        "2027,1,2026-12-01,,30,full go,beat\n"
        "2026,2,2025-11-01,,10,old season,beat\n"
    )), {"1", "2"})
    active = active_adjustments(adj, 2027, date(2026, 11, 15))
    assert list(active.index) == ["1"]
    assert active.loc["1", "minutes"] == 18.0 and active.loc["1", "return_date"] is None
    assert active_adjustments(adj, 2027, date(2026, 10, 31)).empty


def test_reports_bad_return_date_and_bad_minutes(tmp_path):
    body = (
        "2027,1,2026-11-01,11/20/2026,,r,s\n"   # line 2 bad return_date
        "2027,1,2026-11-02,,abc,r,s\n"          # line 3 non-numeric minutes
        "2027,1,2026-11-03,,-5,r,s\n"           # line 4 negative minutes
    )
    with pytest.raises(InseasonAdjustmentError) as exc:
        load_inseason_adjustments(write(tmp_path, body), {"1"})
    message = str(exc.value)
    assert "line 2: return_date is not YYYY-MM-DD" in message
    assert "line 3: minutes is not a number" in message
    assert "line 4: minutes must be within 0-48" in message


def _manual(rows: dict) -> pd.DataFrame:
    df = pd.DataFrame.from_dict(rows, orient="index", columns=["return_date", "minutes"])
    df.index.name = "player_id"
    df["return_date"] = df["return_date"].astype(object)
    return df


def _espn(*rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["player_id", "fantasy_status", "return_date"])


def test_merge_espn_only_player_gets_return_date():
    out = merge_injuries(_manual({}), _espn(("p1", "OUT", date(2026, 11, 9))), {"p1"})
    assert out.loc["p1", "return_date"] == date(2026, 11, 9)
    assert pd.isna(out.loc["p1", "minutes"])
    assert list(out.columns) == ["return_date", "minutes"] and out.index.name == "player_id"


def test_merge_manual_return_date_wins():
    manual = _manual({"p1": (date(2026, 11, 2), float("nan"))})
    out = merge_injuries(manual, _espn(("p1", "OUT", date(2026, 11, 9))), {"p1"})
    assert out.loc["p1", "return_date"] == date(2026, 11, 2)


def test_merge_manual_minutes_keeps_espn_return():
    manual = _manual({"p1": (None, 20.0)})
    out = merge_injuries(manual, _espn(("p1", "OUT", date(2026, 11, 9))), {"p1"})
    assert out.loc["p1", "return_date"] == date(2026, 11, 9)
    assert out.loc["p1", "minutes"] == 20.0


def test_merge_drops_unknown_players():
    out = merge_injuries(_manual({}), _espn(("ghost", "OUT", date(2026, 11, 9))), {"p1"})
    assert "ghost" not in out.index


def test_merge_null_espn_return_date():
    out = merge_injuries(_manual({}), _espn(("p1", "GTD", None)), {"p1"})
    assert out.loc["p1", "return_date"] is None
    assert out["return_date"].dtype == object
