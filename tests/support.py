RAW_TABLES = (
    "espn_scoreboard",
    "espn_game_summary",
    "espn_team_roster",
    "espn_injuries",
    "espn_news",
    "ingest_run",
)


def truncate_raw(conn) -> None:
    conn.execute("TRUNCATE " + ", ".join(f"raw.{t}" for t in RAW_TABLES) + " RESTART IDENTITY")
