"""Yahoo 對戰頁的週累計比分：解析腳本、轉成依 STAT_COLUMNS 排列的列，
以及 sync_score——用 ESPN 當下的比賽狀態驗證涵蓋範圍後寫進 raw.yahoo_matchup_score。"""

import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from analysis.calendar import LeagueWeek, load_matchups, load_weeks, open_from, opponents, target_week
from analysis.categories import STAT_COLUMNS
from analysis.inseason import season_of
from ingest.espn import EspnClient, EspnError
from ingest.load import finish_run, start_run
from ingest.pipeline import ET

MATCHUP_SCRIPT = (Path(__file__).parent / "yahoo_matchup.js").read_text(encoding="utf-8")


class ScoreError(Exception):
    """對戰頁內容不符預期。訊息第一行是可讀原因，後面每行一個細項。"""


@dataclass(frozen=True)
class ScoreRow:
    team: str
    stats: tuple[float, ...]  # 順序同 STAT_COLUMNS


def to_scores(page: dict, week: int, my_team: str, opponent: str) -> list[ScoreRow]:
    """驗證頁面週次與兩隊隊名，回傳 [我隊, 對手]。"""
    if not page["teams"]:
        raise ScoreError("Yahoo 對戰頁找不到統計表（頁面可能改版）")
    if page["week"] is None:
        raise ScoreError("Yahoo 對戰頁找不到週次（頁面可能改版）")
    if page["week"] != week:
        raise ScoreError(f"Yahoo 對戰頁週次不符：頁面第 {page['week']} 週，預期第 {week} 週")
    names = [t["teamName"] for t in page["teams"]]
    if len(names) != 2 or set(names) != {my_team, opponent}:
        # 第一行只列預期之外的隊名；沒有多出來的（缺隊、列數不對）就列頁面上全部
        unexpected = [n for n in names if n not in (my_team, opponent)] or names
        raise ScoreError(
            f"Yahoo 對戰頁隊名不符：{'、'.join(unexpected)}\n"
            f"頁面：{' vs '.join(names)}；預期：{my_team} vs {opponent}"
        )
    by_name = {t["teamName"]: t for t in page["teams"]}
    return [
        ScoreRow(name, tuple(by_name[name]["stats"][c] for c in STAT_COLUMNS))
        for name in (my_team, opponent)
    ]


def coverage_error(prev_states: list[str], today_states: list[str], prev_day: date, today: date) -> str | None:
    """Yahoo 累計要剛好涵蓋到 prev_day：prev_day 的比賽全部結束、today 的比賽全部未開打。
    參數是 ESPN events[].status.type.state；沒有比賽的日子（空列表）視為符合。"""
    if any(s != "post" for s in prev_states):
        return f"Yahoo 對戰比分不可用：{prev_day.isoformat()} 還有比賽沒打完"
    if any(s != "pre" for s in today_states):
        return f"Yahoo 對戰比分不可用：{today.isoformat()} 的比賽已開打"
    return None


@dataclass(frozen=True)
class ScorePlan:
    week: LeagueWeek
    my_team: str
    opponent: str


def score_plan(now: datetime, root: Path) -> ScorePlan | None:
    """這次是否需要 Yahoo 比分（None 表示不需要，呼叫端不必開對戰頁）：週起始日（as_of 當天以前沒有比賽）或我隊本週沒有對手都不需要。"""
    as_of = now.astimezone(ET).date()
    league = root / "league"
    my_team = json.loads((league / "league.json").read_text(encoding="utf-8"))["my_team"]
    weeks = load_weeks(league / "weeks.csv")
    schedule = pd.read_csv(league / "schedule.csv", dtype=str, keep_default_na=False)
    matchups = load_matchups(league / "schedule.csv", weeks, set(schedule["team_a"]) | set(schedule["team_b"]))
    week = target_week(weeks, season_of(as_of), open_from(now, as_of) - timedelta(days=1))
    if week is None or week.start >= as_of:
        return None
    opponent = opponents(matchups, week.season, week.week).get(my_team)
    return None if opponent is None else ScorePlan(week, my_team, opponent)


def score_week(now: datetime, root: Path) -> LeagueWeek | None:
    """需要抓比分的那一週；None 表示這次不需要，呼叫端不必開對戰頁。"""
    plan = score_plan(now, root)
    return None if plan is None else plan.week


@dataclass
class ScoreResult:
    status: str  # success / skipped / failed
    message: str


def _first_line(text: str) -> str:
    return (text.strip().splitlines() or [""])[0]


def _states(espn: EspnClient, day: date) -> list[str]:
    try:
        events = espn.scoreboard(day).payload["events"]
    except EspnError as exc:
        raise ScoreError(f"ESPN 查詢 {day.isoformat()} 賽程失敗：{exc.reason}") from exc
    return [e["status"]["type"]["state"] for e in events]


def prev_day_states(espn: EspnClient, now: datetime) -> tuple[list[str] | None, str | None]:
    """抓 Yahoo 之前先查 as_of - 1 的比賽狀態：「全部結束」要在抓取前觀察到才證明累計已涵蓋；
    回傳 (狀態列表, None) 或 (None, 失敗訊息)。"""
    day = now.astimezone(ET).date() - timedelta(days=1)
    try:
        return _states(espn, day), None
    except ScoreError as exc:
        return None, str(exc)


def sync_score(conn, page: dict | None, page_error: str | None, prev_states: list[str] | None,
               espn: EspnClient, root: Path, now: datetime) -> ScoreResult:
    """驗證涵蓋範圍後把我隊這場的週累計比分寫進 raw.yahoo_matchup_score，自己記一筆 raw.ingest_run。
    只查 as_of - 1 與 as_of 兩天的 ESPN 狀態，更早的日子必然已結束。時序是證據的一部分：as_of - 1 的狀態
    （prev_states）必須在抓 Yahoo 之前由 prev_day_states 取得，as_of 的狀態則在這裡、抓取之後才查——
    抓取後才發現的「全部結束」可能是抓取之後才打完的，不能證明數字涵蓋了它。ScoreError、涵蓋不符、ESPN 失敗記 failed；
    其他例外記下 repr 後照樣往外拋。page 與 page_error 是 fetch_rosters 的對戰頁結果。"""
    as_of = now.astimezone(ET).date()
    coverage_through = as_of - timedelta(days=1)
    args = {"as_of": as_of.isoformat(), "coverage_through": coverage_through.isoformat()}
    run_id = start_run(conn, "sync-matchup-score", args)
    conn.commit()
    status, result, errors, rows = "failed", None, [], 0
    try:
        try:
            plan = score_plan(now, root)
        except (OSError, KeyError, ValueError) as exc:
            raise ScoreError(f"讀不到聯盟週曆或賽程設定：{_first_line(str(exc)) or type(exc).__name__}") from exc
        if plan is None:
            status, result = "success", ScoreResult("skipped", "週第一天或本週沒有對手，不需要 Yahoo 比分")
            args["skipped"] = True
        else:
            args["week"] = plan.week.week
            if page_error is not None or page is None:
                raise ScoreError(page_error or "Yahoo 對戰頁沒有資料")
            if prev_states is None:
                raise ScoreError("沒有抓取前的 ESPN 比賽狀態")
            args["espn_prev_states"] = prev_states
            args["espn_today_states"] = _states(espn, as_of)
            problem = coverage_error(args["espn_prev_states"], args["espn_today_states"], coverage_through, as_of)
            if problem:
                raise ScoreError(problem)
            scores = to_scores(page, plan.week.week, plan.my_team, plan.opponent)
            for r in scores:
                conn.execute(
                    "INSERT INTO raw.yahoo_matchup_score (run_id, season, week, team, coverage_through, "
                    + ", ".join(STAT_COLUMNS) + ") VALUES (%s, %s, %s, %s, %s, " + ", ".join(["%s"] * len(STAT_COLUMNS)) + ")",
                    (run_id, plan.week.season, plan.week.week, r.team, coverage_through, *r.stats))
            conn.commit()
            rows = len(scores)
            status = "success"
            result = ScoreResult("success", f"第 {plan.week.week} 週累計比分已寫入，涵蓋到 {coverage_through.isoformat()}")
    except ScoreError as exc:
        errors = [str(exc)]
        result = ScoreResult("failed", f"比分抓取失敗：{_first_line(str(exc))}")
    except BaseException as exc:
        errors = [repr(exc)]
        raise
    finally:
        conn.rollback()
        finish_run(conn, run_id, status, {"rows": rows},
                   [{"table": "yahoo_matchup_score", "key": None, "url": None, "error": e} for e in errors], args)
        conn.commit()
    return result
