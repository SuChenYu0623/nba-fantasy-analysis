from datetime import date

import pandas as pd

from analysis.review import review_list
from tests.analysis_support import frame, game


def test_review_reasons():
    games = frame(
        [game("moved", date(2026, 3, i), 2026, team_id="1") for i in range(1, 26)]
        + [game("stay", date(2026, 3, i), 2026, team_id="2") for i in range(1, 26)]
        + [game("hurt", date(2026, 3, i), 2026, team_id="3") for i in range(1, 6)]
    )
    players = pd.DataFrame({
        "player_id": ["moved", "stay", "hurt", "rookie", "gone"],
        "display_name": ["Moved", "Stay", "Hurt", "Rookie", "Gone"],
        "current_team_id": ["9", "2", "3", "4", None],
        "position": ["G", "F", "C", "G", None],
        "on_current_roster": [True, True, True, True, False],
    })
    out = review_list(games, players, 2027).set_index("player_id")["reasons"].to_dict()
    assert out == {"moved": "team_changed", "hurt": "low_games", "rookie": "rookie"}
