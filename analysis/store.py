"""寫入／讀取 projection schema。每次執行覆寫該季（與方法）的結果，params_hash 記錄產出依據。"""
import hashlib
from datetime import date
from pathlib import Path

import pandas as pd

from analysis.categories import CATEGORIES
from analysis.projection import PRIOR_COLUMNS, PROJECTION_COLUMNS

INSEASON_COLUMNS = [*PROJECTION_COLUMNS, "games_played"]
VALUE_FIELDS = ["player_id", *CATEGORIES, "total", "rank", "dollars", "per_game_total", "per_game_rank"]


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
    cols = VALUE_FIELDS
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


def write_prior(conn, season: int, prior: pd.DataFrame, phash: str) -> None:
    """整季覆寫 player_prior。"""
    with conn.transaction():
        conn.execute("DELETE FROM projection.player_prior WHERE season = %s", (season,))
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO projection.player_prior (season, player_id, key, value, strength, params_hash) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                [(season, r.player_id, r.key, float(r.value), None if pd.isna(r.strength) else float(r.strength), phash)
                 for r in prior[PRIOR_COLUMNS].itertuples(index=False)],
            )


def read_prior(conn, season: int) -> pd.DataFrame:
    """讀取該季凍結的季前 prior；沒有則為空表。"""
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(PRIOR_COLUMNS)} FROM projection.player_prior WHERE season = %s ORDER BY player_id, key", (season,))
        df = pd.DataFrame(cur.fetchall(), columns=PRIOR_COLUMNS)
    return df.astype({"value": float, "strength": float})


def write_snapshot(conn, season: int, as_of: date, proj: pd.DataFrame, values: pd.DataFrame, phash: str) -> None:
    """當日快照（spec §7）：同一 (season, as_of) 先刪後寫，其他日期保留。"""
    method = values["method"].iloc[0]
    with conn.transaction():
        conn.execute("DELETE FROM projection.inseason_projection WHERE season = %s AND as_of = %s", (season, as_of))
        conn.execute("DELETE FROM projection.inseason_value WHERE season = %s AND as_of = %s", (season, as_of))
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO projection.inseason_projection (season, as_of, {', '.join(INSEASON_COLUMNS)}, params_hash) "
                f"VALUES (%s, %s, {', '.join(['%s'] * len(INSEASON_COLUMNS))}, %s)",
                [(season, as_of, *row[:-1], int(row[-1]), phash) for row in proj[INSEASON_COLUMNS].itertuples(index=False)],
            )
            cur.executemany(
                f"INSERT INTO projection.inseason_value (season, as_of, method, {', '.join(VALUE_FIELDS)}, params_hash) "
                f"VALUES (%s, %s, %s, {', '.join(['%s'] * len(VALUE_FIELDS))}, %s)",
                [(season, as_of, method, *row, phash) for row in values[VALUE_FIELDS].itertuples(index=False)],
            )


def read_values(conn, season: int, method: str) -> pd.DataFrame:
    """A 的季前估值（player_value）。"""
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(VALUE_FIELDS)} FROM projection.player_value WHERE season = %s AND method = %s ORDER BY rank",
                    (season, method))
        return pd.DataFrame(cur.fetchall(), columns=VALUE_FIELDS)


def read_snapshot(conn, season: int, as_of: date) -> tuple[pd.DataFrame, pd.DataFrame]:
    """指定日的季中快照 (預測, 估值)；那天沒有快照時為兩個空表。"""
    with conn.cursor() as cur:
        cur.execute(f"SELECT {', '.join(INSEASON_COLUMNS)} FROM projection.inseason_projection "
                    "WHERE season = %s AND as_of = %s ORDER BY player_id", (season, as_of))
        proj = pd.DataFrame(cur.fetchall(), columns=INSEASON_COLUMNS)
        cur.execute(f"SELECT {', '.join(VALUE_FIELDS)} FROM projection.inseason_value "
                    "WHERE season = %s AND as_of = %s ORDER BY rank", (season, as_of))
        values = pd.DataFrame(cur.fetchall(), columns=VALUE_FIELDS)
    return proj, values


def read_latest_snapshot(conn, season: int) -> tuple[date | None, pd.DataFrame, pd.DataFrame]:
    """該季最新一天的季中快照；沒有快照時回傳 (None, 空表, 空表)。"""
    as_of = conn.execute("SELECT max(as_of) FROM projection.inseason_projection WHERE season = %s", (season,)).fetchone()[0]
    if as_of is None:
        return None, pd.DataFrame(columns=INSEASON_COLUMNS), pd.DataFrame(columns=VALUE_FIELDS)
    return as_of, *read_snapshot(conn, season, as_of)
