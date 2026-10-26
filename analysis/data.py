"""從 staging／mart 讀資料成 DataFrame。analysis 只讀這兩層。"""
from datetime import date

import pandas as pd

from analysis.categories import STAT_COLUMNS

GAME_COLUMNS = ["player_id", "event_id", "season", "week_num", "game_date", "team_id", "position", "minutes", *STAT_COLUMNS]


def _frame(conn, sql: str, params: tuple | None = None) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
        columns = [d.name for d in cur.description]
    return pd.DataFrame(rows, columns=columns)


def load_games(conn) -> pd.DataFrame:
    games = _frame(
        conn,
        """
        SELECT player_id, event_id, season, week_num, game_date_et AS game_date, team_id,
               coalesce(position, '') AS position, minutes, fgm, fga, ftm, fta, tpm, tpa,
               pts, reb, ast, stl, blk, tov, is_double_double::int AS dd
        FROM mart.fct_player_game
        ORDER BY game_date_et, event_id, player_id
        """,
    )
    return games[GAME_COLUMNS]


def load_player_weeks(conn) -> pd.DataFrame:
    return _frame(
        conn,
        f"SELECT season, week_num, player_id, games_played, {', '.join(STAT_COLUMNS)} FROM mart.fct_player_week",
    )


def load_bios(conn) -> pd.DataFrame:
    return _frame(conn, "SELECT player_id, birth_date FROM staging.stg_player_bio ORDER BY player_id")


def load_openers(conn) -> dict[int, date]:
    df = _frame(conn, "SELECT season, min(game_date_et) AS opener FROM staging.stg_games WHERE game_type = 'regular' GROUP BY season")
    return dict(zip(df["season"], df["opener"]))


def load_week_counts(conn) -> dict[int, int]:
    df = _frame(conn, "SELECT season, count(*) AS weeks FROM mart.dim_fantasy_week GROUP BY season")
    return dict(zip(df["season"], df["weeks"]))


def load_players(conn) -> pd.DataFrame:
    return _frame(
        conn,
        "SELECT player_id, display_name, current_team_id, position, on_current_roster FROM mart.dim_player ORDER BY player_id",
    )


def load_schedule(conn) -> pd.DataFrame:
    """各隊賽程（含未開打），比賽集合同 mart.fct_team_game。"""
    return _frame(conn, "SELECT season, game_date_et AS game_date, team_id FROM mart.fct_team_game ORDER BY season, game_date_et, team_id")


def load_fantasy_weeks(conn) -> pd.DataFrame:
    """各季 fantasy 週的起迄日。"""
    return _frame(conn, "SELECT season, week_num, start_date, end_date FROM mart.dim_fantasy_week ORDER BY season, week_num")


def load_injuries(conn, as_of: date) -> pd.DataFrame:
    """ESPN 傷況：取 snapshot_date <= as_of 的最新一天快照；沒有快照則回傳空表。"""
    return _frame(
        conn,
        """
        SELECT player_id, fantasy_status, return_date
        FROM mart.fct_player_injury
        WHERE snapshot_date = (SELECT max(snapshot_date) FROM mart.fct_player_injury WHERE snapshot_date <= %s)
        ORDER BY player_id
        """,
        (as_of,),
    )


def load_played(conn, season: int, before: date) -> set[str]:
    """本季有上場的球員：該季 before 以前（不含當天）至少一場上場時間 > 0。"""
    return set(_frame(
        conn,
        """
        SELECT DISTINCT player_id
        FROM mart.fct_player_game
        WHERE season = %s AND game_date_et < %s AND minutes > 0
        """,
        (season, before),
    )["player_id"])
