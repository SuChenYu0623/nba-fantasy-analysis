"""人工上場時間調整檔（spec §4.3）。效率不可調整；每列都要有原因與來源。"""
from pathlib import Path

import pandas as pd

ADJUSTMENT_COLUMNS = ["season", "player_id", "minutes", "games", "reason", "source", "updated"]


class AdjustmentError(ValueError):
    pass


def load_adjustments(path: Path, known_players: set[str]) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["season", "player_id", "minutes", "games"])
    df = pd.read_csv(path, dtype=str, keep_default_na=False)
    missing = [c for c in ADJUSTMENT_COLUMNS if c not in df.columns]
    if missing:
        raise AdjustmentError(f"{path}: missing columns {missing}")
    problems = []
    seen: dict[tuple[int, str], int] = {}
    for i, row in enumerate(df.itertuples(index=False), start=2):
        try:
            key = (int(row.season), row.player_id)
        except ValueError:
            problems.append(f"line {i}: season is not an integer: {row.season!r}")
        else:
            if key in seen:
                problems.append(f"line {i}: duplicate of line {seen[key]}")
            else:
                seen[key] = i
        if row.player_id not in known_players:
            problems.append(f"line {i}: unknown player_id {row.player_id}")
        try:
            if not 0 <= float(row.minutes) <= 48:
                problems.append(f"line {i}: minutes must be within 0-48, got {row.minutes}")
        except ValueError:
            problems.append(f"line {i}: minutes is not a number: {row.minutes!r}")
        if row.games != "":
            try:
                if not 0 <= float(row.games) <= 82:
                    problems.append(f"line {i}: games must be within 0-82, got {row.games}")
            except ValueError:
                problems.append(f"line {i}: games is not a number: {row.games!r}")
        if not row.reason.strip():
            problems.append(f"line {i}: reason is required")
        if not row.source.strip():
            problems.append(f"line {i}: source is required")
    if problems:
        raise AdjustmentError("\n".join(problems))
    return pd.DataFrame({
        "season": df["season"].astype(int),
        "player_id": df["player_id"],
        "minutes": df["minutes"].astype(float),
        "games": pd.to_numeric(df["games"].where(df["games"] != ""), errors="coerce"),
    })
