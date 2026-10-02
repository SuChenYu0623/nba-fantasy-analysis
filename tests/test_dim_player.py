import psycopg
import pytest

from ingest.dbt import run_dbt
from tests.support import fixture_json, load_fixtures, truncate_raw


@pytest.fixture(scope="module")
def wh(settings, test_db):
    with psycopg.connect(settings.dsn(test_db), autocommit=True) as c:
        truncate_raw(c)
        load_fixtures(
            c,
            scoreboards=["scoreboard_20260315.json"],
            summaries=["summary_401810831.json"],
            rosters=["roster_1.json"],
        )
        result = run_dbt("build", target="test", capture=True)
        assert result.returncode == 0, result.stdout[-6000:]
        yield c


def _box_players():
    out = {}
    for t in fixture_json("summary_401810831.json")["boxscore"]["players"]:
        for a in t["statistics"][0]["athletes"]:
            if a["athlete"].get("id"):
                out[a["athlete"]["id"]] = a["athlete"]["displayName"]
    return out


def test_box_score_player_off_roster_gets_box_name(wh):
    roster_ids = {a["id"] for a in fixture_json("roster_1.json")["athletes"]}
    pid, name = next((i, n) for i, n in _box_players().items() if i not in roster_ids)
    assert wh.execute(
        "SELECT display_name, current_team_id, position, jersey, on_current_roster, last_game_date "
        "FROM mart.dim_player WHERE player_id = %s",
        (pid,),
    ).fetchone() == (name, None, None, None, False, wh.execute("SELECT game_date_et FROM staging.stg_games WHERE event_id = '401810831'").fetchone()[0])


def test_roster_player_gets_roster_info(wh):
    a = fixture_json("roster_1.json")["athletes"][0]
    row = wh.execute(
        "SELECT display_name, current_team_id, position, jersey, on_current_roster FROM mart.dim_player WHERE player_id = %s",
        (a["id"],),
    ).fetchone()
    assert row == (a["displayName"], "1", a["position"]["abbreviation"], a.get("jersey"), True)


def test_roster_only_player_has_no_last_game(wh):
    box = _box_players()
    pid = next(a["id"] for a in fixture_json("roster_1.json")["athletes"] if a["id"] not in box)
    assert wh.execute("SELECT last_game_date FROM mart.dim_player WHERE player_id = %s", (pid,)).fetchone() == (None,)


def test_every_fct_player_week_player_has_a_dim_row(wh):
    assert wh.execute("SELECT count(*) FROM mart.fct_player_week").fetchone()[0] > 0
    missing = wh.execute(
        "SELECT count(*) FROM mart.fct_player_week w LEFT JOIN mart.dim_player d USING (player_id) WHERE d.display_name IS NULL"
    ).fetchone()[0]
    assert missing == 0
