"""聯盟週曆與對戰賽程（D spec §3.1、§3.2）：人工維護的 league/weeks.csv 與 league/schedule.csv。"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

WEEK_COLUMNS = ["season", "week", "start", "end", "playoff"]
MATCHUP_COLUMNS = ["season", "week", "team_a", "team_b"]
# Yahoo 以太平洋時間午夜鎖定當天陣容
LOCK_TZ = ZoneInfo("America/Los_Angeles")


class CalendarError(ValueError):
    pass


@dataclass(frozen=True)
class LeagueWeek:
    season: int
    week: int
    start: date
    end: date
    playoff: bool

    @property
    def days(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range((self.end - self.start).days + 1)]


def _read(path: Path, columns: list[str]) -> pd.DataFrame:
    try:
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    except pd.errors.EmptyDataError as exc:
        raise CalendarError(f"{path.name} is empty") from exc
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise CalendarError(f"{path}: missing columns {missing}")
    return df


def _int(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def _date(text: str) -> date | None:
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def load_weeks(path: Path) -> pd.DataFrame:
    """讀 weeks.csv 並一次回報所有問題；回傳 season、week（int）、start、end（date）、playoff（bool），依季、週排序。"""
    df = _read(path, WEEK_COLUMNS)
    problems, rows = [], []
    for i, r in enumerate(df.itertuples(index=False), start=2):
        season, week, start, end = _int(r.season), _int(r.week), _date(r.start), _date(r.end)
        if season is None or week is None:
            problems.append(f"line {i}: season and week must be integers")
        for name, text, value in (("start", r.start, start), ("end", r.end, end)):
            if value is None:
                problems.append(f"line {i}: {name} is not YYYY-MM-DD: {text!r}")
        if r.playoff not in ("true", "false"):
            problems.append(f"line {i}: playoff must be true or false, got {r.playoff!r}")
        if start and end and start > end:
            problems.append(f"line {i}: start is after end")
        rows.append({"season": season, "week": week, "start": start, "end": end, "playoff": r.playoff == "true"})
    if problems:
        raise CalendarError("\n".join(problems))
    out = pd.DataFrame(rows, columns=WEEK_COLUMNS).sort_values(["season", "week"]).reset_index(drop=True)
    for season, g in out.groupby("season"):
        if g["week"].tolist() != list(range(1, len(g) + 1)):
            problems.append(f"season {season}: weeks must be numbered 1..{len(g)} without gaps or duplicates")
            continue
        for prev, cur in zip(g.itertuples(), g.iloc[1:].itertuples()):
            if cur.start != prev.end + timedelta(days=1):
                problems.append(f"season {season}: week {cur.week} must start the day after week {prev.week} ends")
    if problems:
        raise CalendarError("\n".join(problems))
    return out


def load_matchups(path: Path, weeks: pd.DataFrame, teams: set[str]) -> pd.DataFrame:
    """讀 schedule.csv 並一次回報所有問題；回傳 season、week（int）、team_a、team_b。某週沒有列不算錯（spec §4.6）。"""
    df = _read(path, MATCHUP_COLUMNS)
    known = set(zip(weeks["season"], weeks["week"]))
    problems, rows = [], []
    seen: dict[tuple, int] = {}
    for i, r in enumerate(df.itertuples(index=False), start=2):
        season, week = _int(r.season), _int(r.week)
        if season is None or week is None:
            problems.append(f"line {i}: season and week must be integers")
        elif (season, week) not in known:
            problems.append(f"line {i}: season {season} week {week} is not in weeks.csv")
        for team in (r.team_a, r.team_b):
            if team not in teams:
                problems.append(f"line {i}: unknown team {team!r}")
        if r.team_a == r.team_b:
            problems.append(f"line {i}: {r.team_a!r} cannot play itself")
        else:
            for team in (r.team_a, r.team_b):
                key = (season, week, team)
                if key in seen:
                    problems.append(f"line {i}: {team!r} already plays in week {week} on line {seen[key]}")
                else:
                    seen[key] = i
        rows.append({"season": season, "week": week, "team_a": r.team_a, "team_b": r.team_b})
    if problems:
        raise CalendarError("\n".join(problems))
    return pd.DataFrame(rows, columns=MATCHUP_COLUMNS)


def target_week(weeks: pd.DataFrame, season: int, as_of: date) -> LeagueWeek | None:
    """包含 as_of + 1 天的那一週（spec §4.1）；早於第 1 週取第 1 週；晚於最後一週或該季沒有週曆時回傳 None。"""
    w = weeks[weeks["season"] == season]
    day = as_of + timedelta(days=1)
    hit = w[(w["start"] <= day) & (w["end"] >= day)]
    if hit.empty and len(w) and day < w["start"].iloc[0]:
        hit = w.iloc[:1]
    if hit.empty:
        return None
    r = hit.iloc[0]
    return LeagueWeek(int(r["season"]), int(r["week"]), r["start"], r["end"], bool(r["playoff"]))


def opponents(matchups: pd.DataFrame, season: int, week: int) -> dict[str, str]:
    """該週每隊的對手；沒有對戰列的隊不在結果內（spec §4.6）。"""
    m = matchups[(matchups["season"] == season) & (matchups["week"] == week)]
    return dict(zip(m["team_a"], m["team_b"])) | dict(zip(m["team_b"], m["team_a"]))


def open_from(now: datetime, as_of: date) -> date:
    """還能調整的第一個比賽日：as_of 當天的陣容已鎖就從隔天起算。"""
    if now.tzinfo is None:
        raise ValueError("now 必須帶時區")
    return as_of if now < datetime.combine(as_of, time(0), LOCK_TZ) else as_of + timedelta(days=1)
