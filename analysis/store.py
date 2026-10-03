"""寫入／讀取 projection schema。每次執行覆寫該季（與方法）的結果，params_hash 記錄產出依據。"""
import hashlib
from pathlib import Path

import pandas as pd

from analysis.categories import CATEGORIES
from analysis.projection import PROJECTION_COLUMNS


def params_hash(*paths: Path) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.read_bytes() if path.exists() else b"")
    return digest.hexdigest()[:16]


def write_projection(conn, season: int, proj: pd.DataFrame, phash: str) -> None:
    cols = PROJECTION_COLUMNS
    with conn.transaction():
        conn.execute("DELETE FROM projection.player_projection WHERE season = %s", (season,))
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO projection.player_projection (season, {', '.join(cols)}, params_hash) "
                f"VALUES (%s, {', '.join(['%s'] * len(cols))}, %s)",
                [(season, *row, phash) for row in proj[cols].itertuples(index=False)],
            )


def write_values(conn, season: int, values: pd.DataFrame, phash: str) -> None:
    cols = ["player_id", *CATEGORIES, "total", "rank", "dollars"]
    method = values["method"].iloc[0]
    with conn.transaction():
        conn.execute("DELETE FROM projection.player_value WHERE season = %s AND method = %s", (season, method))
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO projection.player_value (season, method, {', '.join(cols)}, params_hash) "
                f"VALUES (%s, %s, {', '.join(['%s'] * len(cols))}, %s)",
                [(season, method, *row, phash) for row in values[cols].itertuples(index=False)],
            )


def read_projection(conn, season: int) -> pd.DataFrame:
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(PROJECTION_COLUMNS)} FROM projection.player_projection WHERE season = %s ORDER BY player_id", (season,))
        return pd.DataFrame(cur.fetchall(), columns=PROJECTION_COLUMNS)
