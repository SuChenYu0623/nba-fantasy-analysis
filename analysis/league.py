"""聯盟名單（C spec §3.1）：人工維護的 league/rosters.csv 與 league/league.json；matchup 執行時同步一份到 league.roster。"""
import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

ROSTER_COLUMNS = ["team", "player_id", "name", "yahoo_positions", "slot"]
SLOTS = ("PG", "SG", "G", "SF", "PF", "F", "C", "Util", "BN", "IL")
LEAGUE_TEAMS = 12


class LeagueError(ValueError):
    pass


@dataclass(frozen=True)
class League:
    my_team: str
    rosters: pd.DataFrame

    def active(self) -> dict[str, list[str]]:
        """每隊非 IL 球員（spec §4 的陣容 R），依 CSV 順序；12 隊都列出，全隊在 IL 的隊為空清單。"""
        return {team: list(group.loc[group["slot"] != "IL", "player_id"])
                for team, group in self.rosters.groupby("team", sort=False)}


def load_league(rosters_path: Path, league_path: Path, known_players: set[str]) -> League:
    try:
        df = pd.read_csv(rosters_path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except pd.errors.EmptyDataError as exc:
        raise LeagueError(f"{rosters_path.name} is empty") from exc
    except UnicodeDecodeError as exc:
        raise LeagueError(f"{rosters_path.name} must be UTF-8 encoded") from exc
    missing = [c for c in ROSTER_COLUMNS if c not in df.columns]
    if missing:
        raise LeagueError(f"{rosters_path}: missing columns {missing}")
    problems = []
    seen: dict[str, int] = {}
    for i, row in enumerate(df.itertuples(index=False), start=2):
        for col in ROSTER_COLUMNS:
            if not getattr(row, col).strip():
                problems.append(f"line {i}: {col} is required")
        if row.player_id and row.player_id not in known_players:
            problems.append(f"line {i}: unknown player_id {row.player_id}")
        if row.player_id in seen:
            problems.append(f"line {i}: player_id {row.player_id} duplicates line {seen[row.player_id]}")
        elif row.player_id:
            seen[row.player_id] = i
        if row.slot and row.slot not in SLOTS:
            problems.append(f"line {i}: slot must be one of {', '.join(SLOTS)}, got {row.slot!r}")
    teams = set(df.loc[df["team"].str.strip() != "", "team"])
    if len(teams) != LEAGUE_TEAMS:
        problems.append(f"expected {LEAGUE_TEAMS} teams, got {len(teams)}")
    if problems:
        raise LeagueError("\n".join(problems))
    try:
        my_team = json.loads(league_path.read_text())["my_team"]
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise LeagueError(f"{league_path.name} is invalid: {type(exc).__name__}: {exc}") from exc
    if not isinstance(my_team, str) or not my_team.strip():
        raise LeagueError(f"{league_path.name} is invalid: my_team must be a string")
    if my_team not in teams:
        raise LeagueError(f"my_team {my_team!r} is not a team in {rosters_path.name}")
    return League(my_team, df[ROSTER_COLUMNS].reset_index(drop=True))


def write_roster(conn, league: League) -> None:
    """整表覆寫 league.roster 成名單檔現況（teams spec §3.1）；roster_order 為名單檔順序（從 1 起），updated_at 為 transaction 時間。"""
    with conn.transaction():
        conn.execute("DELETE FROM league.roster")
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO league.roster (team, player_id, name, yahoo_positions, slot, is_mine, roster_order) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [(r.team, r.player_id, r.name, r.yahoo_positions, r.slot, r.team == league.my_team, i)
                 for i, r in enumerate(league.rosters.itertuples(index=False), start=1)],
            )


def read_league(conn) -> League:
    """從 league.roster 讀回名單（依 roster_order，即名單檔順序）；my_team 為 is_mine 的隊。換人試算用，不讀名單檔。"""
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(ROSTER_COLUMNS)}, is_mine FROM league.roster ORDER BY roster_order")
        rows = cur.fetchall()
    if not rows:
        raise LeagueError("league.roster is empty; run nba-analysis matchup")
    df = pd.DataFrame(rows, columns=[*ROSTER_COLUMNS, "is_mine"])
    mine = df.loc[df["is_mine"].astype(bool), "team"]
    if mine.empty:
        raise LeagueError("league.roster has no team marked is_mine; run nba-analysis matchup")
    return League(str(mine.iloc[0]), df[ROSTER_COLUMNS])
