"""需要人工檢查上場時間的球員（spec §4.3）。"""
import pandas as pd

REVIEW_MIN_GAMES = 20


def review_list(games: pd.DataFrame, players: pd.DataFrame, season: int) -> pd.DataFrame:
    last = games[games["season"] == season - 1]
    last_team = last.sort_values(["game_date", "event_id"]).groupby("player_id")["team_id"].last()
    gp = last.groupby("player_id").size()
    seen = set(games["player_id"])
    rows = []
    for p in players[players["on_current_roster"]].itertuples(index=False):
        reasons = []
        if p.player_id not in seen:
            reasons.append("rookie")
        else:
            if p.player_id in last_team.index and last_team[p.player_id] != p.current_team_id:
                reasons.append("team_changed")
            if gp.get(p.player_id, 0) < REVIEW_MIN_GAMES:
                reasons.append("low_games")
        if reasons:
            rows.append({"player_id": p.player_id, "display_name": p.display_name, "reasons": ", ".join(reasons)})
    return pd.DataFrame(rows, columns=["player_id", "display_name", "reasons"])


def missing_bios(proj: pd.DataFrame, bios: pd.DataFrame, players: pd.DataFrame) -> pd.DataFrame:
    """被預測、但沒有生日的球員（年齡調整會略過他們）。"""
    known = set(bios.loc[bios["birth_date"].notna(), "player_id"])
    names = players.set_index("player_id")["display_name"]
    ids = [pid for pid in proj["player_id"] if pid not in known]
    return pd.DataFrame({"player_id": ids, "display_name": [names.get(pid, "") for pid in ids]})


def current_players(proj: pd.DataFrame, players: pd.DataFrame, adjustments: pd.DataFrame, season: int) -> pd.DataFrame:
    """正式預測只保留目前在名單上、或在該季調整檔裡的球員（spec §4.3）。回測不經過這裡。"""
    keep = set(players.loc[players["on_current_roster"].astype(bool), "player_id"])
    keep |= set(adjustments.loc[adjustments["season"] == season, "player_id"])
    return proj[proj["player_id"].isin(keep)].reset_index(drop=True)
