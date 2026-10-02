from datetime import date

import pandas as pd

from analysis.categories import STAT_COLUMNS
from analysis.data import GAME_COLUMNS


def game(player_id: str, game_date: date, season: int, *, minutes: int = 30, position: str = "G",
         team_id: str = "1", week_num: int = 1, event_id: str | None = None, **stats) -> dict:
    row = {
        "player_id": player_id, "event_id": event_id or f"{player_id}-{game_date}", "season": season,
        "week_num": week_num, "game_date": game_date, "team_id": team_id, "position": position, "minutes": minutes,
    }
    for col in STAT_COLUMNS:
        row[col] = stats.get(col, 0)
    return row


def frame(rows: list[dict]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=GAME_COLUMNS)
