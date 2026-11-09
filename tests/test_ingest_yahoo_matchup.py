"""以存下的 Yahoo 對戰頁驗證 MATCHUP_SCRIPT 與 to_scores 串得起來。"""

import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from analysis.categories import STAT_COLUMNS
from ingest.espn import EspnError, Fetched
from ingest.yahoo_matchup import (MATCHUP_SCRIPT, ScoreError, ScoreRow, coverage_error, prev_day_states, score_plan,
                                  sync_score, to_scores)

CHROME = Path("/Applications/Google Chrome.app")
FIXTURES = Path(__file__).parent / "fixtures"
FINAL = FIXTURES / "yahoo_matchup.html"  # 第 3 週最終：IU 信徒 vs Phil Jackson
CURRENT = FIXTURES / "yahoo_matchup_current.html"  # 第 4 週賽前，全是 "-"

MINE = (241, 504, 97, 120, 103, 243, 682, 255, 154, 42, 17, 83, 5)
THEIRS = (214, 477, 79, 104, 67, 206, 574, 233, 143, 40, 21, 74, 4)


def _evaluate(fixture: Path) -> dict:
    if not fixture.exists():
        pytest.skip("沒有 Yahoo 頁面 fixture")
    if not CHROME.exists():
        pytest.skip("沒有安裝系統 Chrome")
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        try:
            # fixture 是渲染後的 DOM，不需要跑頁面自己的 script
            page = browser.new_page(java_script_enabled=False)
            # fixture 沒有 <meta charset>，file:// 載入時 Chrome 會猜編碼；固定以 utf-8 回應。只放行 fixture 本身，頁面內的外部資源一律擋掉，測試不連網
            page.route("**/*", lambda r: r.fulfill(path=str(fixture), content_type="text/html; charset=utf-8")
                       if r.request.url.startswith("file:") else r.abort())
            page.goto(fixture.as_uri())
            return page.evaluate(MATCHUP_SCRIPT)
        finally:
            browser.close()


def _page() -> dict:
    keys = STAT_COLUMNS
    return {
        "week": 3,
        "teams": [
            {"teamName": "IU 信徒", "stats": dict(zip(keys, MINE))},
            {"teamName": "Phil Jackson", "stats": dict(zip(keys, THEIRS))},
        ],
    }


def test_parse_final_week_page():
    data = _evaluate(FINAL)
    assert data["week"] == 3
    assert [t["teamName"] for t in data["teams"]] == ["IU 信徒", "Phil Jackson"]
    assert all(set(t["stats"]) == set(STAT_COLUMNS) for t in data["teams"])
    assert tuple(data["teams"][0]["stats"][c] for c in STAT_COLUMNS) == MINE
    assert tuple(data["teams"][1]["stats"][c] for c in STAT_COLUMNS) == THEIRS


def test_parse_not_started_week_as_zeros():
    data = _evaluate(CURRENT)
    assert data["week"] == 4
    assert len(data["teams"]) == 2
    assert all(v == 0 for t in data["teams"] for v in t["stats"].values())


def test_to_scores_orders_stat_columns():
    rows = to_scores(_page(), 3, "IU 信徒", "Phil Jackson")
    assert rows == [ScoreRow("IU 信徒", MINE), ScoreRow("Phil Jackson", THEIRS)]


def test_to_scores_puts_my_team_first():
    rows = to_scores(_page(), 3, "Phil Jackson", "IU 信徒")
    assert [r.team for r in rows] == ["Phil Jackson", "IU 信徒"]


@pytest.mark.parametrize("kw, first_line", [
    ({"week": 4}, "Yahoo 對戰頁週次不符：頁面第 3 週，預期第 4 週"),
    ({"opponent": "玉蘭花"}, "Yahoo 對戰頁隊名不符：Phil Jackson"),
])
def test_to_scores_rejects(kw, first_line):
    args = {"week": 3, "my_team": "IU 信徒", "opponent": "Phil Jackson", **kw}
    with pytest.raises(ScoreError) as e:
        to_scores(_page(), **args)
    assert str(e.value).splitlines()[0] == first_line


@pytest.mark.parametrize("change, first_line", [
    ({"teams": []}, "Yahoo 對戰頁找不到統計表（頁面可能改版）"),
    ({"week": None}, "Yahoo 對戰頁找不到週次（頁面可能改版）"),
    ({"teams": _page()["teams"][:1]}, "Yahoo 對戰頁隊名不符：IU 信徒"),
])
def test_to_scores_rejects_malformed_page(change, first_line):
    with pytest.raises(ScoreError) as e:
        to_scores({**_page(), **change}, 3, "IU 信徒", "Phil Jackson")
    assert str(e.value).splitlines()[0] == first_line


D7, D8, D9 = date(2026, 11, 7), date(2026, 11, 8), date(2026, 11, 9)
TAIPEI = ZoneInfo("Asia/Taipei")


def test_coverage_accepts_finished_yesterday_and_unstarted_today():
    assert coverage_error(["post", "post"], ["pre"], D8, D9) is None


def test_coverage_accepts_days_without_games():
    assert coverage_error([], [], D8, D9) is None


def test_coverage_rejects_unfinished_yesterday():
    msg = coverage_error(["post", "in"], ["pre"], D8, D9)
    assert msg.startswith("Yahoo 對戰比分不可用：2026-11-08 還有比賽沒打完")
    assert "\n" not in msg


def test_coverage_rejects_started_today():
    assert coverage_error(["post"], ["in", "pre"], D8, D9).startswith(
        "Yahoo 對戰比分不可用：2026-11-09 的比賽已開打")
    assert coverage_error(["post"], ["post"], D8, D9).startswith(
        "Yahoo 對戰比分不可用：2026-11-09 的比賽已開打")


@pytest.fixture
def root(tmp_path):
    league = tmp_path / "league"
    league.mkdir()
    (league / "league.json").write_text(json.dumps({"my_team": "IU 信徒"}), encoding="utf-8")
    (league / "weeks.csv").write_text(
        "season,week,start,end,playoff\n"
        "2027,1,2026-10-19,2026-10-25,false\n2027,2,2026-10-26,2026-11-01,false\n"
        "2027,3,2026-11-02,2026-11-08,false\n2027,4,2026-11-09,2026-11-15,false\n", encoding="utf-8")
    (league / "schedule.csv").write_text(
        "season,week,team_a,team_b\n2027,3,IU 信徒,Phil Jackson\n2027,4,IU 信徒,玉蘭花\n", encoding="utf-8")
    return tmp_path


class FakeEspn:
    def __init__(self, states: dict[date, list[str]] | Exception):
        self.states, self.asked = states, []

    def scoreboard(self, day):
        self.asked.append(day)
        if isinstance(self.states, Exception):
            raise self.states
        events = [{"status": {"type": {"state": s}}} for s in self.states[day]]
        return Fetched("http://espn/scoreboard", {"events": events})


QUIET = {D7: ["post", "post"], D8: ["pre"]}
PREV = ["post", "post"]  # 抓取前觀察到的 D7 狀態


def _latest_run(conn):
    return conn.execute(
        "SELECT id, command, status, args, errors FROM raw.ingest_run ORDER BY id DESC LIMIT 1").fetchone()


def test_score_plan_none_on_first_day_of_week(root):
    assert score_plan(datetime(2026, 11, 9, 14, 30, tzinfo=TAIPEI), root) is None


def test_score_plan_returns_week_in_progress(root):
    week = score_plan(datetime(2026, 11, 8, 14, 30, tzinfo=TAIPEI), root).week
    assert (week.season, week.week) == (2027, 3)


def test_sync_score_skips_on_first_day_of_week(conn, root):
    espn = FakeEspn({})
    res = sync_score(conn, None, None, None, espn, root, datetime(2026, 11, 9, 14, 30, tzinfo=TAIPEI))
    assert res.status == "skipped" and espn.asked == []
    assert conn.execute("SELECT count(*) FROM raw.yahoo_matchup_score").fetchone()[0] == 0
    assert _latest_run(conn)[2] == "success"


def test_sync_score_success_writes_two_rows_with_coverage(conn, root):
    espn = FakeEspn(QUIET)
    res = sync_score(conn, _page(), None, PREV, espn, root, datetime(2026, 11, 8, 14, 30, tzinfo=TAIPEI))
    assert res.status == "success" and espn.asked == [D8]
    rows = conn.execute(
        "SELECT run_id, season, week, team, coverage_through, fgm, fga, dd "
        "FROM raw.yahoo_matchup_score ORDER BY team").fetchall()
    assert [(r[1], r[2], r[3], r[4]) for r in rows] == [
        (2027, 3, "IU 信徒", D7), (2027, 3, "Phil Jackson", D7)]
    assert (rows[0][5], rows[0][6], rows[0][7]) == (241, 504, 5)
    run_id, command, status, args, errors = _latest_run(conn)
    assert rows[0][0] == run_id and command == "sync-matchup-score" and status == "success" and errors == []
    assert args["week"] == 3 and args["as_of"] == "2026-11-08" and args["coverage_through"] == "2026-11-07"
    assert args["espn_prev_states"] == ["post", "post"] and args["espn_today_states"] == ["pre"]


def test_sync_score_page_error_records_failed_run(conn, root):
    msg = "需要人工登入：請執行 nba sync-rosters --login"
    res = sync_score(conn, None, msg, PREV, FakeEspn(QUIET), root, datetime(2026, 11, 8, 14, 30, tzinfo=TAIPEI))
    assert res.status == "failed" and res.message.startswith("比分抓取失敗：需要人工登入")
    assert conn.execute("SELECT count(*) FROM raw.yahoo_matchup_score").fetchone()[0] == 0
    run = _latest_run(conn)
    assert run[2] == "failed" and run[4][0]["error"] == msg


def test_sync_score_rejects_unfinished_games(conn, root):
    espn = FakeEspn({D8: ["pre"]})
    res = sync_score(conn, _page(), None, ["post", "in"], espn, root, datetime(2026, 11, 8, 14, 30, tzinfo=TAIPEI))
    assert res.status == "failed"
    assert res.message.startswith("比分抓取失敗：Yahoo 對戰比分不可用：2026-11-07 還有比賽沒打完")
    assert conn.execute("SELECT count(*) FROM raw.yahoo_matchup_score").fetchone()[0] == 0
    assert _latest_run(conn)[3]["espn_prev_states"] == ["post", "in"]


def test_sync_score_espn_failure_is_failed_result(conn, root):
    espn = FakeEspn(EspnError("http://espn/scoreboard", "HTTP 500"))
    res = sync_score(conn, _page(), None, PREV, espn, root, datetime(2026, 11, 8, 14, 30, tzinfo=TAIPEI))
    assert res.status == "failed" and res.message.startswith("比分抓取失敗：ESPN")
    assert _latest_run(conn)[2] == "failed"


def test_sync_score_page_mismatch_is_failed_result(conn, root):
    page = {**_page(), "week": 4}
    res = sync_score(conn, page, None, PREV, FakeEspn(QUIET), root, datetime(2026, 11, 8, 14, 30, tzinfo=TAIPEI))
    assert res.status == "failed" and "週次不符" in res.message
    assert conn.execute("SELECT count(*) FROM raw.yahoo_matchup_score").fetchone()[0] == 0


def test_prev_day_states_reports_espn_failure():
    now = datetime(2026, 11, 8, 14, 30, tzinfo=TAIPEI)
    assert prev_day_states(FakeEspn(QUIET), now) == (["post", "post"], None)
    states, error = prev_day_states(FakeEspn(EspnError("http://espn/scoreboard", "HTTP 500")), now)
    assert states is None and error.startswith("ESPN 查詢 2026-11-07 賽程失敗")
