import copy
from datetime import date

import psycopg
import pytest

from ingest.dbt import run_dbt
from ingest.load import insert_keyed
from tests.support import fixture_json, load_fixtures, truncate_raw

SCOREBOARDS = [
    "scoreboard_20251005.json",
    "scoreboard_20251114.json",
    "scoreboard_20251209.json",
    "scoreboard_20251216.json",
    "scoreboard_20260215.json",
    "scoreboard_20260315.json",
    "scoreboard_20260414.json",
    "scoreboard_20260418.json",
]
SUMMARIES = ["summary_401810831.json", "summary_401810837.json", "summary_401809839.json"]


def dbt_build():
    result = run_dbt("build", target="test", capture=True)
    assert result.returncode == 0, result.stdout[-6000:]


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=SCOREBOARDS, summaries=SUMMARIES)
        dbt_build()
        yield c


def one(conn, sql, params=()):
    return conn.execute(sql, params).fetchone()


def test_game_types_by_date(wh):
    rows = wh.execute(
        "SELECT game_date_et, array_agg(DISTINCT game_type ORDER BY game_type) FROM staging.stg_games GROUP BY 1"
    ).fetchall()
    by_date = dict(rows)
    assert by_date[date(2025, 10, 5)] == ["preseason"]
    assert by_date[date(2025, 11, 14)] == ["cup_group"]
    assert by_date[date(2025, 12, 9)] == ["cup_knockout"]
    assert by_date[date(2025, 12, 16)] == ["cup_final"]
    assert by_date[date(2026, 2, 15)] == ["allstar"]
    assert by_date[date(2026, 3, 15)] == ["regular"]
    assert by_date[date(2026, 4, 14)] == ["playin"]
    assert by_date[date(2026, 4, 18)] == ["playoff"]


def test_late_game_uses_et_date(wh):
    row = one(wh, "SELECT start_time_utc::date, game_date_et FROM staging.stg_games WHERE event_id = '401810837'")
    assert row == (date(2026, 3, 16), date(2026, 3, 15))


def test_game_scores_and_teams(wh):
    row = one(
        wh,
        "SELECT season, home_team_id, away_team_id, home_score, away_score, is_completed "
        "FROM staging.stg_games WHERE event_id = '401810831'",
    )
    assert row == (2026, "25", "16", 116, 103, True)


def expected_player(summary_name: str, player_id: str) -> dict:
    box = fixture_json(summary_name)["boxscore"]["players"]
    for team in box:
        block = team["statistics"][0]
        for athlete in block["athletes"]:
            if athlete["athlete"]["id"] == player_id:
                s = dict(zip(block["keys"], athlete["stats"]))
                fgm, fga = s["fieldGoalsMade-fieldGoalsAttempted"].split("-")
                tpm, tpa = s["threePointFieldGoalsMade-threePointFieldGoalsAttempted"].split("-")
                ftm, fta = s["freeThrowsMade-freeThrowsAttempted"].split("-")
                return {
                    "team_id": team["team"]["id"],
                    "fgm": int(fgm), "fga": int(fga), "tpm": int(tpm), "tpa": int(tpa),
                    "ftm": int(ftm), "fta": int(fta), "pts": int(s["points"]),
                    "reb": int(s["rebounds"]), "ast": int(s["assists"]), "stl": int(s["steals"]),
                    "blk": int(s["blocks"]), "tov": int(s["turnovers"]),
                }
    raise AssertionError(f"{player_id} not in {summary_name}")


def first_player(summary_name: str, played: bool) -> str:
    for team in fixture_json(summary_name)["boxscore"]["players"]:
        for athlete in team["statistics"][0]["athletes"]:
            if bool(athlete["stats"]) == played and athlete.get("didNotPlay", False) != played:
                return athlete["athlete"]["id"]
    raise AssertionError("no matching athlete")


def test_player_stat_parsing_matches_fixture(wh):
    player_id = first_player("summary_401810831.json", played=True)
    expected = expected_player("summary_401810831.json", player_id)
    cols = list(expected)
    row = one(
        wh,
        f"SELECT {', '.join(cols)} FROM staging.stg_player_games WHERE event_id = '401810831' AND player_id = %s",
        (player_id,),
    )
    assert dict(zip(cols, row)) == expected


def test_dnp_player_is_flagged_with_null_stats(wh):
    player_id = first_player("summary_401810831.json", played=False)
    row = one(
        wh,
        "SELECT did_not_play, pts, minutes, is_double_double FROM staging.stg_player_games "
        "WHERE event_id = '401810831' AND player_id = %s",
        (player_id,),
    )
    assert row == (True, None, None, False)


def test_double_double_flag(wh):
    rows = wh.execute(
        "SELECT pts, reb, ast, stl, blk, is_double_double FROM staging.stg_player_games WHERE NOT did_not_play"
    ).fetchall()
    for *cats, flag in rows:
        assert flag == (sum(1 for v in cats if (v or 0) >= 10) >= 2)


def test_non_numeric_minutes_row_is_flagged_dnp(wh):
    name = "summary_401810837.json"
    found = None
    for team in fixture_json(name)["boxscore"]["players"]:
        block = team["statistics"][0]
        idx = block["keys"].index("minutes")
        for athlete in block["athletes"]:
            if athlete["stats"] and not athlete["stats"][idx].isdigit():
                found = athlete["athlete"]["id"]
    assert found, "fixture has no athlete with non-numeric minutes"
    row = one(
        wh,
        "SELECT did_not_play, minutes FROM staging.stg_player_games WHERE event_id = '401810837' AND player_id = %s",
        (found,),
    )
    assert row == (True, None)
    bad = one(wh, "SELECT count(*) FROM staging.stg_player_games WHERE NOT did_not_play AND minutes IS NULL")
    assert bad[0] == 0


def test_athlete_without_id_is_excluded_and_points_check_only_warns(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        player_id = first_player("summary_401810831.json", played=True)
        gapped = copy.deepcopy(fixture_json("summary_401810831.json"))
        for team in gapped["boxscore"]["players"]:
            for athlete in team["statistics"][0]["athletes"]:
                if athlete["athlete"]["id"] == player_id:
                    del athlete["athlete"]["id"]
        load_fixtures(c, scoreboards=["scoreboard_20260315.json"], summaries=[])
        insert_keyed(c, "espn_game_summary", "401810831", "fixture://id-gap", gapped)
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]

        assert one(c, "SELECT count(*) FROM staging.stg_player_games WHERE player_id IS NULL")[0] == 0
        assert one(c, "SELECT count(*) FROM staging.stg_player_games WHERE event_id = '401810831' AND player_id = %s", (player_id,))[0] == 0
        assert one(c, "SELECT count(*) FROM staging.stg_player_games WHERE event_id = '401810831'")[0] > 0
        assert "WARN" in result.stdout and "assert_team_points_match_score" in result.stdout


def test_latest_summary_wins(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(c, scoreboards=["scoreboard_20260315.json"], summaries=["summary_401810831.json"])
        player_id = first_player("summary_401810831.json", played=True)
        corrected = copy.deepcopy(fixture_json("summary_401810831.json"))
        for team in corrected["boxscore"]["players"]:
            block = team["statistics"][0]
            reb_idx = block["keys"].index("rebounds")
            for athlete in block["athletes"]:
                if athlete["athlete"]["id"] == player_id:
                    athlete["stats"][reb_idx] = str(int(athlete["stats"][reb_idx]) + 1)
        insert_keyed(c, "espn_game_summary", "401810831", "fixture://corrected", corrected)
        result = run_dbt("run", "--select", "stg_player_games", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]

        row = one(c, "SELECT reb FROM staging.stg_player_games WHERE event_id = '401810831' AND player_id = %s", (player_id,))
        assert row[0] == expected_player("summary_401810831.json", player_id)["reb"] + 1
