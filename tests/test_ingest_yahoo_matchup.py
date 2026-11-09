"""以存下的 Yahoo 對戰頁驗證 MATCHUP_SCRIPT 與 to_scores 串得起來。"""

from pathlib import Path

import pytest

from analysis.categories import STAT_COLUMNS
from ingest.yahoo_matchup import MATCHUP_SCRIPT, ScoreError, ScoreRow, to_scores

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
            # 只放行 fixture 本身，頁面內的外部資源一律擋掉，測試不連網
            page.route("**/*", lambda r: r.continue_() if r.request.url.startswith("file:") else r.abort())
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
