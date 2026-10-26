"""季中調整檔（B spec §5）。傷兵填復出日、角色改變填上場時間；每列都要有原因與來源。
ESPN 傷況（mart.fct_player_injury）會自動併入，與手動檔逐欄合併，手動檔優先（見 merge_injuries）。"""
from datetime import date, datetime
from pathlib import Path

import pandas as pd

INSEASON_ADJUSTMENT_COLUMNS = ["season", "player_id", "from_date", "return_date", "minutes", "reason", "source"]
OUTPUT_COLUMNS = ["season", "player_id", "from_date", "return_date", "minutes"]


class InseasonAdjustmentError(ValueError):
    pass


def _date(text: str) -> date:
    return datetime.strptime(text, "%Y-%m-%d").date()


def load_inseason_adjustments(path: Path, known_players: set[str]) -> pd.DataFrame:
    """讀季中調整檔並一次回報所有格式問題；檔案不存在則回傳空表。"""
    if not path.exists():
        return pd.DataFrame(columns=OUTPUT_COLUMNS)
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in INSEASON_ADJUSTMENT_COLUMNS if c not in df.columns]
    if missing:
        raise InseasonAdjustmentError(f"{path}: missing columns {missing}")
    problems, rows = [], []
    seen: dict[tuple[int, str, date], int] = {}
    for i, row in enumerate(df.itertuples(index=False), start=2):
        season = from_date = return_date = None
        minutes = float("nan")
        try:
            season = int(row.season)
        except ValueError:
            problems.append(f"line {i}: season is not an integer: {row.season!r}")
        if row.player_id not in known_players:
            problems.append(f"line {i}: unknown player_id {row.player_id}")
        try:
            from_date = _date(row.from_date)
        except ValueError:
            problems.append(f"line {i}: from_date is not YYYY-MM-DD: {row.from_date!r}")
        if row.return_date != "":
            try:
                return_date = _date(row.return_date)
            except ValueError:
                problems.append(f"line {i}: return_date is not YYYY-MM-DD: {row.return_date!r}")
        if from_date and return_date and return_date < from_date:
            problems.append(f"line {i}: return_date is before from_date")
        if row.minutes != "":
            try:
                minutes = float(row.minutes)
            except ValueError:
                problems.append(f"line {i}: minutes is not a number: {row.minutes!r}")
            else:
                if not 0 <= minutes <= 48:
                    problems.append(f"line {i}: minutes must be within 0-48, got {row.minutes}")
        if not row.reason.strip():
            problems.append(f"line {i}: reason is required")
        if not row.source.strip():
            problems.append(f"line {i}: source is required")
        if season is not None and from_date is not None:
            key = (season, row.player_id, from_date)
            if key in seen:
                problems.append(f"line {i}: duplicate of line {seen[key]}")
            else:
                seen[key] = i
        rows.append({"season": season, "player_id": row.player_id, "from_date": from_date,
                     "return_date": return_date, "minutes": minutes})
    if problems:
        raise InseasonAdjustmentError("\n".join(problems))
    out = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    out["return_date"] = out["return_date"].astype(object).where(out["return_date"].notna(), None)
    return out


def active_adjustments(adj: pd.DataFrame, season: int, as_of: date) -> pd.DataFrame:
    """每位球員取 from_date <= as_of 的最新一列（spec §5）。"""
    a = adj[(adj["season"] == season) & adj["from_date"].map(lambda d: d <= as_of)]
    a = a.sort_values(["player_id", "from_date"]).drop_duplicates("player_id", keep="last")
    return a.set_index("player_id")[["return_date", "minutes"]]


def merge_injuries(manual: pd.DataFrame, injuries: pd.DataFrame, known: set[str]) -> pd.DataFrame:
    """手動調整與 ESPN 傷況逐欄合併：return_date 手動有填就用手動的，否則用 ESPN；minutes 只來自手動檔。"""
    espn = injuries[injuries["player_id"].isin(known)].drop_duplicates("player_id").set_index("player_id")["return_date"]
    ids = manual.index.union(espn.index)
    return_dates = []
    for pid in ids:
        value = manual.at[pid, "return_date"] if pid in manual.index else None
        if value is None or pd.isna(value):
            value = espn.get(pid)
        return_dates.append(None if value is None or pd.isna(value) else value)
    out = pd.DataFrame({"return_date": pd.Series(return_dates, index=ids, dtype=object),
                        "minutes": manual["minutes"].reindex(ids).astype(float)})
    out.index.name = "player_id"
    return out
