"""以存下的 Yahoo Starting Rosters 頁面驗證 PARSE_SCRIPT 與 to_rows 串得起來。"""

from pathlib import Path

import pytest

from analysis.league import SLOTS
from ingest.yahoo_rosters import PARSE_SCRIPT, to_rows

FIXTURE = Path(__file__).parent / "fixtures" / "yahoo_startingrosters.html"
pytestmark = pytest.mark.skipif(not FIXTURE.exists(), reason="沒有 Yahoo 頁面 fixture")


def test_parse_script_reads_twelve_teams():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        page.goto(FIXTURE.as_uri())
        teams = page.evaluate(PARSE_SCRIPT)
        browser.close()
    assert len(teams) == 12
    rows = to_rows(teams)
    assert all(r.slot in SLOTS for r in rows)
    assert all(r.yahoo_player_id and r.name != "(Empty)" for r in rows)
    assert 12 * 13 <= len(rows) <= 12 * 15
