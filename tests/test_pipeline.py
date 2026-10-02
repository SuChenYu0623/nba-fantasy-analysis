from datetime import date, timedelta

from ingest.load import completed_events, events_missing_summary, insert_keyed, scoreboard_settled
from ingest.pipeline import backfill, season_bounds, season_for, update
from tests.support import FakeClient, fixture_json, synthetic_summary

MAR15 = date(2026, 3, 15)


def event(event_id: str, completed: bool) -> dict:
    return {"id": event_id, "status": {"type": {"completed": completed}}}


def test_season_helpers():
    assert season_bounds(2026) == (date(2025, 10, 1), date(2026, 6, 30))
    assert season_for(date(2026, 10, 2)) == 2027
    assert season_for(date(2026, 3, 15)) == 2026


def test_raw_queries(conn):
    insert_keyed(conn, "espn_scoreboard", MAR15, "u", {"events": [event("a", True), event("b", False)]})
    insert_keyed(conn, "espn_scoreboard", date(2026, 3, 16), "u", {"events": [event("c", True)]})
    insert_keyed(conn, "espn_game_summary", "c", "u", synthetic_summary(completed=True))

    assert scoreboard_settled(conn, MAR15, date(2026, 3, 17)) == {MAR15: False, date(2026, 3, 16): True}
    assert completed_events(conn, MAR15, date(2026, 3, 16)) == ["a", "c"]
    assert events_missing_summary(conn, MAR15, date(2026, 3, 16)) == ["a"]


def test_completed_events_uses_latest_scoreboard(conn):
    insert_keyed(conn, "espn_scoreboard", MAR15, "u", {"events": [event("a", False)]})
    insert_keyed(conn, "espn_scoreboard", MAR15, "u", {"events": [event("a", True)]})
    assert completed_events(conn, MAR15, MAR15) == ["a"]


def test_summary_of_unfinished_game_counts_as_missing(conn):
    insert_keyed(conn, "espn_scoreboard", MAR15, "u", {"events": [event("a", True)]})
    insert_keyed(conn, "espn_game_summary", "a", "u", synthetic_summary(completed=False))
    assert events_missing_summary(conn, MAR15, MAR15) == ["a"]


def test_backfill_fetches_every_day_and_completed_summaries(conn):
    client = FakeClient(scoreboards={MAR15: fixture_json("scoreboard_20260315.json")})
    stats = backfill(conn, client, 2026)

    start, end = season_bounds(2026)
    days = (end - start).days + 1
    assert [c for c in client.calls if c[0] == "scoreboard"][0] == ("scoreboard", start)
    assert sum(1 for c in client.calls if c[0] == "scoreboard") == days
    assert sorted(c[1] for c in client.calls if c[0] == "summary") == [
        "401810831", "401810832", "401810833", "401810834", "401810835", "401810836", "401810837",
    ]
    assert stats.counts == {"espn_scoreboard": days, "espn_game_summary": 7}
    assert stats.errors == []


def test_backfill_resume_skips_settled_work(conn):
    scoreboards = {MAR15: fixture_json("scoreboard_20260315.json")}
    backfill(conn, FakeClient(scoreboards=scoreboards), 2026)

    second = FakeClient(scoreboards=scoreboards)
    stats = backfill(conn, second, 2026)
    assert second.calls == []
    assert stats.counts == {}


def test_backfill_refetches_unsettled_dates(conn):
    future = date(2026, 4, 1)
    first = FakeClient(scoreboards={future: {"events": [event("x", False)]}})
    backfill(conn, first, 2026)

    second = FakeClient(scoreboards={future: {"events": [event("x", True)]}})
    backfill(conn, second, 2026)
    assert second.calls == [("scoreboard", future), ("summary", "x")]


def test_failed_summary_is_retried_next_run(conn):
    scoreboards = {MAR15: fixture_json("scoreboard_20260315.json")}
    first = FakeClient(scoreboards=scoreboards, fail_summaries={"401810837"})
    stats = backfill(conn, first, 2026)

    assert stats.counts["espn_game_summary"] == 6
    assert stats.errors == [
        {
            "table": "espn_game_summary",
            "key": "401810837",
            "url": "fake://summary/401810837",
            "error": "fake://summary/401810837: HTTP 500",
        }
    ]

    second = FakeClient(scoreboards=scoreboards)
    backfill(conn, second, 2026)
    assert [c for c in second.calls if c[0] == "summary"] == [("summary", "401810837")]


def test_update_daily_flow(conn):
    today = date(2026, 3, 16)
    client = FakeClient(scoreboards={MAR15: fixture_json("scoreboard_20260315.json")})
    stats = update(conn, client, today)

    scoreboard_days = [c[1] for c in client.calls if c[0] == "scoreboard"]
    # 空的 raw：首跑涵蓋 season_start..today+14（過去未抓過的日期也要補）
    assert scoreboard_days[0] == date(2025, 10, 1)
    assert scoreboard_days[-1] == date(2026, 3, 30)
    assert len(scoreboard_days) == 181
    assert MAR15 in scoreboard_days
    assert len([c for c in client.calls if c[0] == "summary"]) == 7
    assert ("roster", "1") in client.calls
    assert client.calls[-2:] == [("injuries",), ("news",)]
    assert stats.counts["espn_injuries"] == 1
    assert stats.counts["espn_news"] == 1
    assert stats.errors == []


def test_update_refetches_recent_summaries_for_corrections(conn):
    today = date(2026, 3, 16)
    scoreboards = {MAR15: fixture_json("scoreboard_20260315.json")}
    update(conn, FakeClient(scoreboards=scoreboards), today)

    second = FakeClient(scoreboards=scoreboards)
    stats = update(conn, second, today)
    assert len([c for c in second.calls if c[0] == "summary"]) == 7
    assert "espn_game_summary" not in stats.counts  # 內容相同，雜湊去重後沒有新增


def test_update_heals_missed_unsettled_days(conn):
    missed = date(2026, 3, 1)
    insert_keyed(conn, "espn_scoreboard", missed, "u", {"events": [event("m", False)]})
    client = FakeClient(scoreboards={missed: {"events": [event("m", True)]}})
    update(conn, client, date(2026, 3, 16))
    assert ("scoreboard", missed) in client.calls
    assert ("summary", "m") in client.calls


def test_update_fetches_never_fetched_past_days(conn):
    today = date(2026, 3, 16)
    first = FakeClient()
    update(conn, first, today)
    assert ("scoreboard", date(2025, 10, 1)) in first.calls
    assert ("scoreboard", date(2026, 3, 1)) in first.calls

    second = FakeClient()
    update(conn, second, today)
    window = [date(2026, 3, 15) + timedelta(days=i) for i in range(16)]
    assert [c[1] for c in second.calls if c[0] == "scoreboard"] == window


def test_update_records_teams_failure_and_continues(conn):
    client = FakeClient(fail_teams=True)
    stats = update(conn, client, date(2026, 3, 16))
    assert [e["table"] for e in stats.errors] == ["espn_team_roster"]
    assert ("injuries",) in client.calls


def test_fetch_bios_fetches_missing_and_is_idempotent(conn):
    from ingest.pipeline import fetch_bios

    insert_keyed(conn, "espn_game_summary", "401810831", "u", fixture_json("summary_401810831.json"))
    first = FakeClient()
    stats = fetch_bios(conn, first)
    fetched = [c[1] for c in first.calls if c[0] == "athlete"]
    assert len(fetched) > 0
    assert stats.counts == {"espn_athlete": len(fetched)}

    second = FakeClient()
    assert fetch_bios(conn, second).counts == {}
    assert second.calls == []
