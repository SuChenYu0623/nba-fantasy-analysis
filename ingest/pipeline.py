from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from ingest.espn import EspnError, Fetched
from ingest.load import (
    athletes_missing_bio,
    completed_events,
    events_missing_summary,
    insert_keyed,
    insert_snapshot,
    scoreboard_settled,
)

SCHEDULE_AHEAD_DAYS = 14
REFETCH_DAYS = 3
ET = ZoneInfo("America/New_York")


@dataclass
class RunStats:
    counts: dict[str, int] = field(default_factory=dict)
    errors: list[dict] = field(default_factory=list)
    notes: dict = field(default_factory=dict)


def season_bounds(season: int) -> tuple[date, date]:
    return date(season - 1, 10, 1), date(season, 6, 30)


def season_for(day: date) -> int:
    return day.year + 1 if day.month >= 7 else day.year


def today_et() -> date:
    return datetime.now(ET).date()


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _store(conn, stats: RunStats, table: str, fetch: Callable[[], Fetched], key=None) -> None:
    try:
        fetched = fetch()
    except EspnError as exc:
        stats.errors.append(
            {"table": table, "key": None if key is None else str(key), "url": exc.url, "error": str(exc)}
        )
        return
    if key is None:
        insert_snapshot(conn, table, fetched.url, fetched.payload)
        inserted = True
    else:
        inserted = insert_keyed(conn, table, key, fetched.url, fetched.payload)
    conn.commit()
    if inserted:
        stats.counts[table] = stats.counts.get(table, 0) + 1


def _fetch_scoreboards(conn, client, stats: RunStats, days: list[date]) -> None:
    for day in days:
        _store(conn, stats, "espn_scoreboard", lambda d=day: client.scoreboard(d), key=day)


def _fetch_summaries(conn, client, stats: RunStats, event_ids: list[str]) -> None:
    for event_id in event_ids:
        _store(conn, stats, "espn_game_summary", lambda e=event_id: client.summary(e), key=event_id)


def backfill(conn, client, season: int) -> RunStats:
    stats = RunStats()
    start, end = season_bounds(season)
    settled = scoreboard_settled(conn, start, end)
    _fetch_scoreboards(conn, client, stats, [d for d in _days(start, end) if not settled.get(d, False)])
    _fetch_summaries(conn, client, stats, events_missing_summary(conn, start, end))
    return stats


def update(conn, client, today: date) -> RunStats:
    stats = RunStats()
    season_start, _ = season_bounds(season_for(today))
    yesterday = today - timedelta(days=1)

    past_end = yesterday - timedelta(days=1)
    settled = scoreboard_settled(conn, season_start, past_end)
    unsettled_past = [d for d in _days(season_start, past_end) if not settled.get(d, False)]
    window = _days(yesterday, today + timedelta(days=SCHEDULE_AHEAD_DAYS))
    _fetch_scoreboards(conn, client, stats, sorted(set(unsettled_past) | set(window)))

    recent = completed_events(conn, today - timedelta(days=REFETCH_DAYS), today)
    missing = events_missing_summary(conn, season_start, today)
    _fetch_summaries(conn, client, stats, sorted(set(recent) | set(missing)))

    try:
        team_ids = client.teams()
    except EspnError as exc:
        stats.errors.append({"table": "espn_team_roster", "key": None, "url": exc.url, "error": str(exc)})
        team_ids = []
    for team_id in team_ids:
        _store(conn, stats, "espn_team_roster", lambda t=team_id: client.roster(t), key=team_id)

    _store(conn, stats, "espn_injuries", client.injuries)
    _store(conn, stats, "espn_news", client.news)
    return stats


def fetch_bios(conn, client) -> RunStats:
    stats = RunStats()
    for athlete_id in athletes_missing_bio(conn):
        _store(conn, stats, "espn_athlete", lambda a=athlete_id: client.athlete(a), key=athlete_id)
    return stats
