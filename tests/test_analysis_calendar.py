from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from analysis.calendar import CalendarError, LeagueWeek, load_matchups, load_weeks, open_from, opponents, target_week

LEAGUE_DIR = Path(__file__).resolve().parent.parent / "league"
WEEKS = ["2027,1,2026-10-19,2026-10-25,false", "2027,2,2026-10-26,2026-11-08,false", "2027,3,2026-11-09,2026-11-15,true"]
TEAMS = {"A", "B", "C", "D"}


def weeks_csv(tmp_path, rows=WEEKS) -> Path:
    path = tmp_path / "weeks.csv"
    path.write_text("season,week,start,end,playoff\n" + "\n".join(rows) + "\n")
    return path


def schedule_csv(tmp_path, rows) -> Path:
    path = tmp_path / "schedule.csv"
    path.write_text("season,week,team_a,team_b\n" + "\n".join(rows) + "\n")
    return path


def test_load_weeks_parses_types(tmp_path):
    w = load_weeks(weeks_csv(tmp_path, [WEEKS[1], WEEKS[0], WEEKS[2]]))
    assert w["week"].tolist() == [1, 2, 3]
    assert w.loc[1, "start"] == date(2026, 10, 26) and w.loc[1, "end"] == date(2026, 11, 8)
    assert w["playoff"].tolist() == [False, False, True]


@pytest.mark.parametrize("rows, message", [
    ([WEEKS[0], "2027,3,2026-10-26,2026-11-01,false"], "season 2027: weeks must be numbered 1..2"),
    ([WEEKS[0], "2027,1,2026-10-26,2026-11-01,false"], "season 2027: weeks must be numbered 1..2"),
    ([WEEKS[0], "2027,2,2026-10-25,2026-11-01,false"], "season 2027: week 2 must start the day after week 1 ends"),
    ([WEEKS[0], "2027,2,2026-10-27,2026-11-01,false"], "season 2027: week 2 must start the day after week 1 ends"),
    (["2027,1,2026-10-25,2026-10-19,false"], "line 2: start is after end"),
    (["2027,1,2026-10-19,2026-10-25,yes"], "line 2: playoff must be true or false, got 'yes'"),
    (["2027,1,2026/10/19,2026-10-25,false"], "line 2: start is not YYYY-MM-DD"),
    (["2027,x,2026-10-19,2026-10-25,false"], "line 2: season and week must be integers"),
])
def test_load_weeks_rejects(tmp_path, rows, message):
    with pytest.raises(CalendarError, match=message):
        load_weeks(weeks_csv(tmp_path, rows))


def test_load_weeks_rejects_missing_columns(tmp_path):
    path = tmp_path / "weeks.csv"
    path.write_text("season,week,start,end\n2027,1,2026-10-19,2026-10-25\n")
    with pytest.raises(CalendarError, match=r"missing columns \['playoff'\]"):
        load_weeks(path)


def test_load_matchups_allows_week_without_rows(tmp_path):
    weeks = load_weeks(weeks_csv(tmp_path))
    m = load_matchups(schedule_csv(tmp_path, ["2027,1,A,B", "2027,1,C,D", "2027,2,A,C"]), weeks, TEAMS)
    assert m["week"].tolist() == [1, 1, 2]
    assert opponents(m, 2027, 1) == {"A": "B", "B": "A", "C": "D", "D": "C"}
    assert opponents(m, 2027, 2) == {"A": "C", "C": "A"}
    assert opponents(m, 2027, 3) == {}  # 季後賽對手未定


@pytest.mark.parametrize("rows, message", [
    (["2027,9,A,B"], "line 2: season 2027 week 9 is not in weeks.csv"),
    (["2027,1,A,Z"], "line 2: unknown team 'Z'"),
    (["2027,1,A,A"], "line 2: 'A' cannot play itself"),
    (["2027,1,A,B", "2027,1,C,A"], "line 3: 'A' already plays in week 1 on line 2"),
    (["2027,x,A,B"], "line 2: season and week must be integers"),
])
def test_load_matchups_rejects(tmp_path, rows, message):
    weeks = load_weeks(weeks_csv(tmp_path))
    with pytest.raises(CalendarError, match=message):
        load_matchups(schedule_csv(tmp_path, rows), weeks, TEAMS)


def test_target_week(tmp_path):
    w = load_weeks(weeks_csv(tmp_path))
    assert target_week(w, 2027, date(2026, 10, 1)) == LeagueWeek(2027, 1, date(2026, 10, 19), date(2026, 10, 25), False)
    assert target_week(w, 2027, date(2026, 10, 24)).week == 1  # 週六：明天週日仍在第 1 週
    assert target_week(w, 2027, date(2026, 10, 25)).week == 2  # 週末最後一天：取下一週
    two = target_week(w, 2027, date(2026, 11, 1))
    assert two.week == 2 and len(two.days) == 14 and two.days[0] == date(2026, 10, 26) and two.days[-1] == date(2026, 11, 8)
    assert target_week(w, 2027, date(2026, 11, 15)) is None  # 已過最後一週
    assert target_week(w, 2028, date(2027, 10, 1)) is None  # 週曆沒有該季


def test_repo_calendar_files_are_valid():
    weeks = load_weeks(LEAGUE_DIR / "weeks.csv")
    teams = set(pd.read_csv(LEAGUE_DIR / "rosters.csv", dtype=str)["team"])
    matchups = load_matchups(LEAGUE_DIR / "schedule.csv", weeks, teams)
    assert len(weeks) == 22 and weeks["playoff"].tolist() == [False] * 19 + [True] * 3
    assert [w.week for w in weeks.itertuples() if (w.end - w.start).days == 13] == [7, 17]
    assert len(matchups) == 114 and sorted(matchups["week"].unique()) == list(range(1, 20))


TPE = ZoneInfo("Asia/Taipei")


def test_open_from_before_lock_is_as_of():
    # 台北 11/9 14:30 ＝ 美東 11/9 01:30，美國 11/9 的陣容在台北 11/9 16:00 才鎖
    assert open_from(datetime(2026, 11, 9, 14, 30, tzinfo=TPE), date(2026, 11, 9)) == date(2026, 11, 9)


def test_open_from_after_lock_is_next_day():
    assert open_from(datetime(2026, 11, 9, 19, 0, tzinfo=TPE), date(2026, 11, 9)) == date(2026, 11, 10)


def test_open_from_follows_daylight_saving():
    # 夏令時間太平洋午夜 ＝ 台北 15:00
    assert open_from(datetime(2026, 10, 28, 14, 59, tzinfo=TPE), date(2026, 10, 28)) == date(2026, 10, 28)
    assert open_from(datetime(2026, 10, 28, 15, 0, tzinfo=TPE), date(2026, 10, 28)) == date(2026, 10, 29)


def test_open_from_rejects_naive_now():
    with pytest.raises(ValueError):
        open_from(datetime(2026, 11, 9, 14, 30), date(2026, 11, 9))
