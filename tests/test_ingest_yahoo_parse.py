"""以存下的 Yahoo Starting Rosters 頁面驗證 PARSE_SCRIPT 與 to_rows 串得起來。"""

from pathlib import Path

import pytest

from analysis.league import SLOTS
from ingest.yahoo_rosters import PARSE_SCRIPT, to_rows

CHROME = Path("/Applications/Google Chrome.app")
FIXTURE = Path(__file__).parent / "fixtures" / "yahoo_startingrosters.html"
pytestmark = [
    pytest.mark.skipif(not FIXTURE.exists(), reason="沒有 Yahoo 頁面 fixture"),
    pytest.mark.skipif(not CHROME.exists(), reason="沒有安裝系統 Chrome"),
]


def _evaluate(fixture: Path) -> dict:
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        try:
            # fixture 是渲染後的 DOM，不需要跑頁面自己的 script；開著的話內嵌 script 會觸發導頁，
            # evaluate 時偶發「Execution context was destroyed」
            page = browser.new_page(java_script_enabled=False)
            # fixture 沒有 <meta charset>，file:// 載入時 Chrome 會猜編碼；固定以 utf-8 回應。只放行 fixture 本身，頁面內的外部 script／圖片一律擋掉，測試不連網
            page.route("**/*", lambda r: r.fulfill(path=str(fixture), content_type="text/html; charset=utf-8")
                       if r.request.url.startswith("file:") else r.abort())
            page.goto(fixture.as_uri())
            return page.evaluate(PARSE_SCRIPT)
        finally:
            browser.close()


def test_parse_script_reads_twelve_teams():
    data = _evaluate(FIXTURE)
    teams = data["teams"]
    assert len(teams) == 12
    rows = to_rows(teams)
    assert all(r.slot in SLOTS for r in rows)
    assert all(r.yahoo_player_id and r.name != "(Empty)" for r in rows)
    assert 12 * 13 <= len(rows) <= 12 * 15


def test_parse_script_reads_selected_date():
    fixture = FIXTURE.with_name("yahoo_startingrosters_date.html")
    assert _evaluate(fixture)["date"] == "2026-11-09"
