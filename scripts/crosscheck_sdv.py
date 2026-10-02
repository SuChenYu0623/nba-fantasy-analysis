"""與 sportsdataverse 的 ESPN player box CSV 交叉比對（僅驗證，不寫入倉儲）。"""
import argparse
import csv
from collections import Counter
from pathlib import Path

import httpx
import psycopg

from ingest.config import load_settings

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "cache"
REPORTS = ROOT / "reports"
SDV_URL = (
    "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
    "espn_nba_player_boxscores/player_box_{season}.csv"
)
STATS = {
    "pts": "points",
    "reb": "rebounds",
    "ast": "assists",
    "stl": "steals",
    "blk": "blocks",
    "tov": "turnovers",
    "fgm": "field_goals_made",
    "fga": "field_goals_attempted",
    "tpm": "three_point_field_goals_made",
    "tpa": "three_point_field_goals_attempted",
    "ftm": "free_throws_made",
    "fta": "free_throws_attempted",
}
LIST_LIMIT = 50


def download(season: int) -> Path:
    path = CACHE / f"player_box_{season}.csv"
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        with httpx.stream("GET", SDV_URL.format(season=season), follow_redirects=True, timeout=300) as r:
            r.raise_for_status()
            with path.open("wb") as f:
                for chunk in r.iter_bytes():
                    f.write(chunk)
    return path


def to_int(value: str) -> int | None:
    try:
        return int(float(value))
    except ValueError:
        return None


def load_sdv(path: Path) -> dict[tuple[str, str], dict]:
    rows = {}
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            if row["season_type"] != "2" or row["did_not_play"].lower() == "true" or not row["minutes"]:
                continue
            rows[(row["game_id"], row["athlete_id"])] = {k: to_int(row[col]) for k, col in STATS.items()}
    return rows


def load_ours(conn, season: int) -> tuple[dict[tuple[str, str], dict], dict[str, str]]:
    cols = ", ".join(f"pg.{k}" for k in STATS)
    rows = conn.execute(
        f"""
        SELECT pg.event_id, pg.player_id, {cols}
        FROM staging.stg_player_games pg
        JOIN staging.stg_games g ON g.event_id = pg.event_id
        WHERE g.season = %s AND g.game_type NOT IN ('preseason', 'playin', 'playoff') AND NOT pg.did_not_play
        """,
        (season,),
    ).fetchall()
    ours = {(r[0], r[1]): dict(zip(STATS, r[2:])) for r in rows}
    game_types = dict(conn.execute("SELECT event_id, game_type FROM staging.stg_games WHERE season = %s", (season,)).fetchall())
    return ours, game_types


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--season", type=int, required=True)
    season = parser.parse_args().season

    sdv = load_sdv(download(season))
    with psycopg.connect(load_settings().dsn()) as conn:
        ours, game_types = load_ours(conn, season)

    only_sdv = sorted(set(sdv) - set(ours))
    only_ours = sorted(set(ours) - set(sdv))
    both = sorted(set(sdv) & set(ours))
    diffs = [
        (key, stat, sdv[key][stat], ours[key][stat])
        for key in both
        for stat in STATS
        if sdv[key][stat] != ours[key][stat]
    ]
    only_sdv_types = Counter(game_types.get(game_id, "not_in_warehouse") for game_id, _ in only_sdv)
    only_ours_types = Counter(game_types.get(game_id, "?") for game_id, _ in only_ours)

    lines = [
        f"# 交叉比對：{season} 季（倉儲 vs. sportsdataverse player_box_{season}.csv）",
        "",
        "比對粒度：球員 × 比賽。sportsdataverse 取 `season_type = 2` 且有上場；倉儲取 preseason／playin／playoff 以外且有上場。",
        "",
        "| 項目 | 筆數 |",
        "|---|---|",
        f"| sportsdataverse 球員場次 | {len(sdv)} |",
        f"| 倉儲球員場次 | {len(ours)} |",
        f"| 兩邊都有 | {len(both)} |",
        f"| 只在 sportsdataverse | {len(only_sdv)} |",
        f"| 只在倉儲 | {len(only_ours)} |",
        f"| 兩邊都有但數值不同（球員場次 × 欄位） | {len(diffs)} |",
        "",
        "## 只在 sportsdataverse，依倉儲比賽類型分類",
        "",
        *[f"- `{t}`：{n}" for t, n in only_sdv_types.most_common()],
        "",
        "## 只在倉儲，依比賽類型分類",
        "",
        *[f"- `{t}`：{n}" for t, n in only_ours_types.most_common()],
        "",
        f"## 只在 sportsdataverse 的球員場次（最多列 {LIST_LIMIT} 筆）",
        "",
        "| game_id | athlete_id | 倉儲比賽類型 |",
        "|---|---|---|",
        *[f"| {g} | {a} | {game_types.get(g, 'not_in_warehouse')} |" for g, a in only_sdv[:LIST_LIMIT]],
        "",
        f"## 只在倉儲的球員場次（最多列 {LIST_LIMIT} 筆）",
        "",
        "| game_id | athlete_id | 倉儲比賽類型 |",
        "|---|---|---|",
        *[f"| {g} | {a} | {game_types.get(g, '?')} |" for g, a in only_ours[:LIST_LIMIT]],
        "",
        f"## 數值差異（最多列 {LIST_LIMIT} 筆）",
        "",
        "| game_id | athlete_id | 欄位 | sportsdataverse | 倉儲 |",
        "|---|---|---|---|---|",
        *[f"| {k[0]} | {k[1]} | {stat} | {a} | {b} |" for k, stat, a, b in diffs[:LIST_LIMIT]],
    ]
    REPORTS.mkdir(exist_ok=True)
    out = REPORTS / f"crosscheck_{season}.md"
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines[:14]))
    print(f"\nreport: {out}")


if __name__ == "__main__":
    main()
