from datetime import date

import psycopg
import pytest

from ingest.dbt import run_dbt
from tests.support import fixture_json, load_fixtures, truncate_raw

SCOREBOARDS = ["scoreboard_20251216.json", "scoreboard_20260215.json", "scoreboard_20260315.json"]
SUMMARIES = ["summary_401810831.json", "summary_401810837.json", "summary_401809839.json"]


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=SCOREBOARDS, summaries=SUMMARIES)
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]
        yield c


def test_weeks_are_monday_to_sunday(wh):
    rows = wh.execute("SELECT season, count(*), min(start_date), max(end_date) FROM mart.dim_fantasy_week GROUP BY 1 ORDER BY 1").fetchall()
    assert rows == [
        (2023, 25, date(2022, 10, 17), date(2023, 4, 9)),
        (2024, 25, date(2023, 10, 23), date(2024, 4, 14)),
        (2025, 25, date(2024, 10, 21), date(2025, 4, 13)),
        (2026, 25, date(2025, 10, 20), date(2026, 4, 12)),
        (2027, 25, date(2026, 10, 19), date(2027, 4, 11)),
    ]
    bad = wh.execute(
        "SELECT count(*) FROM mart.dim_fantasy_week WHERE extract(isodow FROM start_date) <> 1 OR end_date - start_date <> 6"
    ).fetchone()[0]
    assert bad == 0


def test_week_assignment(wh):
    # 2026-03-15（週日）屬於 2026-03-09 開始的那週；UTC 已跨日的 401810837 也要在同一週
    week = wh.execute(
        "SELECT week_num FROM mart.dim_fantasy_week WHERE season = 2026 AND start_date = '2026-03-09'"
    ).fetchone()[0]
    rows = wh.execute(
        "SELECT DISTINCT event_id, week_num FROM mart.fct_player_game WHERE event_id IN ('401810831', '401810837')"
    ).fetchall()
    assert sorted(rows) == [("401810831", week), ("401810837", week)]


def test_cup_final_and_allstar_excluded(wh):
    types = {r[0] for r in wh.execute("SELECT DISTINCT game_type FROM mart.fct_player_game").fetchall()}
    assert types == {"regular"}
    staged = wh.execute("SELECT count(*) FROM staging.stg_player_games WHERE event_id = '401809839'").fetchone()[0]
    assert staged > 0  # 冠軍戰仍保留在 staging


def test_player_week_totals_and_dnp(wh):
    box = fixture_json("summary_401810831.json")["boxscore"]["players"]
    block = box[0]["statistics"][0]
    played = next(a for a in block["athletes"] if a["stats"])
    s = dict(zip(block["keys"], played["stats"]))
    fgm, fga = (int(x) for x in s["fieldGoalsMade-fieldGoalsAttempted"].split("-"))

    row = wh.execute(
        "SELECT games_played, pts, fgm, fga FROM mart.fct_player_week WHERE season = 2026 AND player_id = %s "
        "AND week_num = (SELECT week_num FROM mart.dim_fantasy_week WHERE season = 2026 AND start_date = '2026-03-09')",
        (played["athlete"]["id"],),
    ).fetchone()
    assert row == (1, int(s["points"]), fgm, fga)

    dnp_ids = [a["athlete"]["id"] for t in box for a in t["statistics"][0]["athletes"] if not a["stats"]]
    dnp_rows = wh.execute("SELECT count(*) FROM mart.fct_player_game WHERE player_id = ANY(%s) AND event_id = '401810831'", (dnp_ids,)).fetchone()[0]
    assert dnp_rows == 0


def test_team_week_schedule(wh):
    rows = wh.execute(
        "SELECT team_id, games_scheduled FROM mart.fct_team_week_schedule WHERE season = 2026 "
        "AND week_num = (SELECT week_num FROM mart.dim_fantasy_week WHERE season = 2026 AND start_date = '2026-03-09')"
    ).fetchall()
    # fixture 只有 2026-03-15 這天：7 場例行賽 → 14 支球隊各 1 場
    assert len(rows) == 14
    assert {g for _, g in rows} == {1}
