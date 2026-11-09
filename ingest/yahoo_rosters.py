"""Yahoo 聯盟名單同步：用 Playwright 抓 Starting Rosters 頁、轉換 JSON 列、正規化球員名字並對應 ESPN player_id，
寫 league/rosters.csv 並 commit，由 sync 串起整個流程。"""

import csv
import io
import json
import re
import subprocess
import tempfile
import time
import unicodedata
from collections.abc import Callable
from dataclasses import astuple, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from analysis.cli import ROOT
from analysis.league import ROSTER_COLUMNS, SLOTS, LeagueError, load_league
from ingest.config import Settings
from ingest.load import finish_run, start_run
from ingest.yahoo_matchup import MATCHUP_SCRIPT

PROFILE_DIR = ROOT / ".yahoo-profile"
PARSE_SCRIPT = (Path(__file__).parent / "yahoo_rosters.js").read_text(encoding="utf-8")
# 2026-11 實測：headless 從新 profile 登入會被 Yahoo 導去身分驗證頁，headed 則正常；
# 代價是排程執行時螢幕上會短暫開一個 Chrome 視窗
HEADLESS = False

# Yahoo 的格位名稱 → 專案 CSV 的格位名稱
_SLOT_MAP = {"IL+": "IL", "UTIL": "Util"}


class RosterSyncError(Exception):
    """同步失敗。訊息第一行是可讀原因，後面每行一個細項。"""


@dataclass(frozen=True)
class YahooRow:
    team: str
    yahoo_player_id: str
    name: str
    positions: str
    slot: str


def to_rows(teams: list[dict]) -> list[YahooRow]:
    """把各隊 Yahoo JSON 攤平成列；只略過 `(Empty)` 空格位，其他缺 playerId 的列視為抓取異常，順序依輸入。"""
    rows = []
    for team in teams:
        for p in team["players"]:
            if p["name"] == "(Empty)":
                continue
            if p["playerId"] is None:
                raise RosterSyncError(
                    f"Yahoo 回傳的球員缺 playerId\n{team['teamName']}: {p['name']}"
                )
            slot = _SLOT_MAP.get(p["slot"], p["slot"])
            if slot not in SLOTS:
                raise RosterSyncError(
                    f"Yahoo 回傳未知的 slot：{p['slot']}\n"
                    f"{team['teamName']} / {p['name']}：slot={p['slot']}"
                )
            rows.append(YahooRow(
                team=team["teamName"],
                yahoo_player_id=p["playerId"],
                name=p["name"],
                positions=",".join(p["eligiblePos"]),
                slot=slot,
            ))
    return rows


def normalize_name(name: str) -> str:
    """去重音、轉小寫、刪 `.` 與 `-`、空白壓成一個，供 Yahoo 與 players 表比對。"""
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    folded = stripped.casefold().replace(".", "").replace("-", "")
    return " ".join(folded.split())


@dataclass(frozen=True)
class CatalogPlayer:
    player_id: str
    display_name: str
    on_current_roster: bool


@dataclass(frozen=True)
class RosterRow:
    # 欄位順序即輸出 CSV 的欄位順序
    team: str
    player_id: str
    name: str
    yahoo_positions: str
    slot: str


def load_aliases(path: Path) -> dict[str, str]:
    """讀別名檔，回傳 yahoo_player_id → player_id；檔案不存在視為沒有別名。"""
    if not path.exists():
        return {}
    with path.open(newline="", encoding="utf-8") as f:
        return {r["yahoo_player_id"]: r["player_id"] for r in csv.DictReader(f)}


def load_catalog(conn) -> list[CatalogPlayer]:
    rows = conn.execute(
        "SELECT player_id, display_name, on_current_roster "
        "FROM mart.dim_player WHERE display_name IS NOT NULL"
    ).fetchall()
    return [CatalogPlayer(*r) for r in rows]


def match_players(
    rows: list[YahooRow], catalog: list[CatalogPlayer], aliases: dict[str, str]
) -> list[RosterRow]:
    """別名優先，其次正規化名字精確比對；同名多筆時只留現役，仍不是恰好一筆就算對不到。
    對不到的全部收集後一次拋出，方便一次補齊別名檔。"""
    by_name: dict[str, list[CatalogPlayer]] = {}
    for p in catalog:
        by_name.setdefault(normalize_name(p.display_name), []).append(p)

    out, unmatched = [], []
    for r in rows:
        player_id = aliases.get(r.yahoo_player_id)
        if player_id is None:
            candidates = by_name.get(normalize_name(r.name), [])
            if len(candidates) > 1:
                candidates = [c for c in candidates if c.on_current_roster]
            if len(candidates) == 1:
                player_id = candidates[0].player_id
        if player_id is None:
            unmatched.append(f"{r.team}: {r.name} (yahoo {r.yahoo_player_id})")
            continue
        out.append(RosterRow(r.team, player_id, r.name, r.positions, r.slot))

    if unmatched:
        raise RosterSyncError(
            f"有 {len(unmatched)} 位球員對不到 player_id，請補進別名檔\n" + "\n".join(unmatched)
        )
    return out


def render_csv(rows: list[RosterRow]) -> str:
    """表頭加每列；只有含逗號的欄位會加引號（如 "PF,C"）。"""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(ROSTER_COLUMNS)
    writer.writerows(astuple(r) for r in rows)
    return buf.getvalue()


def validate_csv(
    text: str, league_path: Path, schedule_path: Path, known_players: set[str]
) -> None:
    """寫檔前驗證：沿用 load_league 的規則，再確認每個隊名都在 schedule.csv 裡。
    只寫暫存檔給 load_league 讀，不碰 league/rosters.csv。"""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp) / "rosters.csv"
        tmp_path.write_text(text, encoding="utf-8")
        try:
            league = load_league(tmp_path, league_path, known_players)
        except LeagueError as exc:
            raise RosterSyncError(str(exc)) from exc

    schedule = pd.read_csv(schedule_path, dtype=str, keep_default_na=False)
    scheduled = set(schedule["team_a"]) | set(schedule["team_b"])
    missing = [t for t in dict.fromkeys(league.rosters["team"]) if t not in scheduled]
    if missing:
        raise RosterSyncError(
            f"有 {len(missing)} 個隊名不在 {schedule_path.name}，Yahoo 隊名可能改了\n"
            + "\n".join(missing)
        )


def write_and_commit(root: Path, text: str, now: datetime) -> str:
    """內容有變才寫 league/rosters.csv 並 commit，回傳 unchanged / committed / written_not_committed。
    git 寫入只有 add 與 commit 這個檔案；index 裡已有別的 staged 內容時只寫檔不 commit，
    避免把使用者手上還沒打算提交的東西一起帶進自動 commit。"""
    path = root / "league" / "rosters.csv"
    data = text.encode("utf-8")
    # 逐 byte 比對，read_text 會把 CRLF 正規化而漏掉差異
    if path.exists() and path.read_bytes() == data:
        return "unchanged"
    path.write_bytes(data)

    def git(*args: str) -> str:
        try:
            return subprocess.run(
                ["git", *args], cwd=root, check=True, capture_output=True, text=True
            ).stdout
        except subprocess.CalledProcessError as exc:
            detail = "\n".join(x.strip() for x in (exc.stderr, exc.stdout) if x and x.strip())
            raise RosterSyncError(f"git {args[0]} 失敗\n{detail}") from exc

    if git("diff", "--cached", "--name-only").strip():
        return "written_not_committed"
    git("add", "league/rosters.csv")
    # 使用者手改過但未 commit、而 Yahoo 資料等於 HEAD：寫檔等於還原，add 後沒有東西可 commit
    if subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=root).returncode == 0:
        return "unchanged"
    git("commit", "-m", f"chore: update rosters.csv ({now.strftime('%Y-%m-%d %H:%M')})")
    return "committed"


@dataclass
class YahooFetch:
    teams: list[dict]
    roster_date: date | None  # 名單頁當下選中的日期；頁面上找不到為 None
    matchup: dict | None  # 對戰頁 MATCHUP_SCRIPT 的結果；沒抓（週起始日）或失敗為 None
    matchup_error: str | None  # 對戰頁失敗時的第一行訊息


@dataclass
class SyncResult:
    status: str  # success / failed
    result: str  # unchanged / committed / written_not_committed，失敗時為 failed
    players: int
    errors: list[str]


# 整個抓取（含登入）的時間上限，避免卡住排程後面的 nba update（spec §6）
FETCH_BUDGET_SECONDS = 120


def _remaining_ms(deadline: float, step_default_ms: float) -> float:
    """這一步可用的逾時：步驟預設值與剩餘預算取小者。
    下限 1 ms 而不是 0，因為 Playwright 的 timeout=0 代表「不限時」。"""
    return max(1, min(step_default_ms, (deadline - time.monotonic()) * 1000))


def _login(page, settings: Settings, timeout: Callable[[float], float]) -> None:
    """Yahoo 兩步登入：先帳號、再密碼（選擇器依 2026-11 實際頁面）。"""
    page.fill('input[name="username"]', settings.yahoo_username, timeout=timeout(30_000))
    page.click('button[name="signin"]', timeout=timeout(30_000))
    page.fill("input#login-passwd", settings.yahoo_password, timeout=timeout(30_000))
    # 密碼頁有好幾顆 submit（含拒絕），按 Enter 等同按 Next
    page.press("input#login-passwd", "Enter", timeout=timeout(30_000))
    # 密碼通過後 Yahoo 可能先跳 passkey 推銷頁（/account/upsell/），此時 session 已建立，
    # 由呼叫端重新導回名單頁即可；停在其他登入頁（驗證碼、確認身分）則會逾時
    page.wait_for_url(lambda url: "login.yahoo.com" not in url or "/account/upsell/" in url,
                      wait_until="domcontentloaded", timeout=timeout(30_000))


def _browser_error(exc: Exception, step: str, page) -> RosterSyncError:
    """非逾時的 Playwright 錯誤（profile 被鎖、net::ERR_*、JS 錯誤）轉成第一行可讀的訊息。"""
    first = (str(exc).strip().splitlines() or [type(exc).__name__])[0]
    url = page.url if page is not None else "（尚未開啟頁面）"
    return RosterSyncError(f"Yahoo 抓取失敗：{first}\n步驟：{step}\nURL：{url}")


def _fetch_matchup(page, rosters_url: str, teams: list[dict], week: int, timeout: Callable[[float], float]):
    """在同一個 session 開我隊的對戰頁並解析，回傳 (頁面資料, 錯誤訊息第一行)；對戰頁失敗不影響名單。"""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    my_team = json.loads((ROOT / "league" / "league.json").read_text(encoding="utf-8"))["my_team"]
    ids = [t["teamId"] for t in teams if t["teamName"] == my_team]
    if len(ids) != 1:
        return None, f"Yahoo 名單頁找不到我隊：{my_team}"
    url = re.sub(r"/startingrosters.*$", f"/matchup?week={week}&mid1={ids[0]}", rosters_url)
    step = "載入對戰頁"
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=timeout(60_000))
        if "/matchup" not in page.url:
            return None, "需要人工登入：請執行 nba sync-rosters --login"
        step = "等待比分表格"
        page.wait_for_selector("table.Datatable tbody tr", timeout=timeout(30_000))
        step = "解析對戰頁"
        return page.evaluate(MATCHUP_SCRIPT), None
    except PlaywrightTimeoutError:
        return None, f"Yahoo 對戰頁載入逾時（步驟：{step}）"
    except PlaywrightError as exc:
        return None, _browser_error(exc, step, page).args[0].splitlines()[0]


def fetch_rosters(settings: Settings, week: int | None = None) -> YahooFetch:
    """以持久 profile 開名單頁；被導去登入頁就自動登入一次，再執行 PARSE_SCRIPT 取各隊名單與頁面日期。
    week 不是 None 時，同一個 session 接著開我隊該週的對戰頁抓累計比分。"""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright

    deadline = time.monotonic() + FETCH_BUDGET_SECONDS

    def timeout(step_default_ms: float) -> float:
        return _remaining_ms(deadline, step_default_ms)

    url = settings.yahoo_rosters_url
    step, page, context = "開啟瀏覽器", None, None
    with sync_playwright() as p:
        try:
            context = p.chromium.launch_persistent_context(
                str(PROFILE_DIR), channel="chrome", headless=HEADLESS, timeout=timeout(30_000)
            )
            page = context.pages[0] if context.pages else context.new_page()
            step = "載入名單頁"
            page.goto(url, wait_until="domcontentloaded", timeout=timeout(60_000))
            if "login.yahoo.com" in page.url:
                step = "自動登入"
                _login(page, settings, timeout)
                step = "登入後載入名單頁"
                page.goto(url, wait_until="domcontentloaded", timeout=timeout(60_000))
            if "/startingrosters" not in page.url:
                raise RosterSyncError(
                    f"需要人工登入：請執行 nba sync-rosters --login\n步驟：{step}\nURL：{page.url}"
                )
            step = "等待名單表格"
            page.wait_for_selector('table[id^="Tst-team-"]', timeout=timeout(30_000))
            step = "解析名單"
            parsed = page.evaluate(PARSE_SCRIPT)
            matchup, matchup_error = (None, None) if week is None else _fetch_matchup(
                page, url, parsed["teams"], week, timeout)
            roster_date = date.fromisoformat(parsed["date"]) if parsed["date"] else None
            return YahooFetch(parsed["teams"], roster_date, matchup, matchup_error)
        except PlaywrightTimeoutError as exc:
            # 登入步驟逾時多半是卡在驗證碼／確認身分頁；其他步驟逾時是頁面本身沒載入或用完整體預算
            reason = ("需要人工登入：請執行 nba sync-rosters --login" if step == "自動登入"
                      else "Yahoo 頁面載入逾時")
            url_now = page.url if page is not None else "（尚未開啟頁面）"
            raise RosterSyncError(f"{reason}\n步驟：{step}（逾時）\nURL：{url_now}") from exc
        except PlaywrightError as exc:
            raise _browser_error(exc, step, page) from exc
        finally:
            if context is not None:
                context.close()


def interactive_login(settings: Settings) -> None:
    """開有畫面的視窗到名單頁，等使用者自己登入、回到名單頁後關閉，session 存在 PROFILE_DIR。"""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
    from playwright.sync_api import sync_playwright

    step, page, context = "開啟瀏覽器", None, None
    with sync_playwright() as p:
        try:
            context = p.chromium.launch_persistent_context(
                str(PROFILE_DIR), channel="chrome", headless=False
            )
            page = context.pages[0] if context.pages else context.new_page()
            step = "開啟名單頁"
            page.goto(settings.yahoo_rosters_url, wait_until="domcontentloaded", timeout=60_000)
            print("請在視窗中登入", flush=True)
            step = "等待使用者登入"
            page.wait_for_url("**/startingrosters*", wait_until="domcontentloaded", timeout=300_000)
        except PlaywrightTimeoutError as exc:
            url_now = page.url if page is not None else "（尚未開啟頁面）"
            raise RosterSyncError(
                f"登入視窗逾時：5 分鐘內沒有完成登入\n步驟：{step}（逾時）\nURL：{url_now}"
            ) from exc
        except PlaywrightError as exc:
            raise _browser_error(exc, step, page) from exc
        finally:
            if context is not None:
                context.close()


def sync(
    conn,
    settings: Settings,
    root: Path,
    fetch: Callable[[Settings], YahooFetch],
    catalog: Callable[[Any], list[CatalogPlayer]] = load_catalog,
    now: Callable[[], datetime] = datetime.now,
) -> SyncResult:
    """抓 Yahoo 名單 → 對應 player_id → 驗證 → 寫檔並 commit，結果記進 raw.ingest_run。
    RosterSyncError 視為預期內的失敗；其他例外記下 repr 後照樣往外拋。"""
    url = settings.yahoo_rosters_url
    run_id = start_run(conn, "sync-rosters", {"url": url})
    conn.commit()
    status, result, players, errors, roster_date = "failed", "failed", 0, [], None
    try:
        known = catalog(conn)
        fetched = fetch(settings)
        roster_date = fetched.roster_date
        rows = match_players(to_rows(fetched.teams), known, load_aliases(root / "league" / "yahoo_aliases.csv"))
        text = render_csv(rows)
        validate_csv(text, root / "league" / "league.json", root / "league" / "schedule.csv",
                     {c.player_id for c in known})
        result = write_and_commit(root, text, now())
        status, players = "success", len(rows)
    except RosterSyncError as exc:
        errors = [str(exc)]
    except BaseException as exc:
        errors = [repr(exc)]
        raise
    finally:
        conn.rollback()
        finish_run(conn, run_id, status, {"players": players},
                   [{"table": "rosters", "key": None, "url": url, "error": e} for e in errors],
                   {"rosters": {"result": result, "roster_date": roster_date.isoformat() if roster_date else None}})
        conn.commit()
    return SyncResult(status, result, players, errors)
