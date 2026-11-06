"""Yahoo 聯盟名單同步：Yahoo JSON 列轉換、球員名字正規化與對應 ESPN player_id。"""

import csv
import io
import subprocess
import tempfile
import unicodedata
from collections.abc import Callable
from dataclasses import astuple, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from analysis.cli import ROOT
from analysis.league import ROSTER_COLUMNS, SLOTS, LeagueError, load_league
from ingest.config import Settings
from ingest.load import finish_run, start_run

ALIASES_PATH = ROOT / "league" / "yahoo_aliases.csv"
PROFILE_DIR = ROOT / ".yahoo-profile"

# Yahoo 的格位名稱 → 專案 CSV 的格位名稱
_SLOT_MAP = {"IL+": "IL", "UTIL": "Util"}


class RosterSyncError(Exception):
    """同步失敗、不寫檔。訊息第一行是可讀原因，後面每行一個細項。"""


@dataclass(frozen=True)
class YahooRow:
    team: str
    yahoo_player_id: str
    name: str
    positions: str
    slot: str


def to_rows(teams: list[dict]) -> list[YahooRow]:
    """把各隊 Yahoo JSON 攤平成列；空格位（playerId 為 None）略過，順序依輸入。"""
    rows = []
    for team in teams:
        for p in team["players"]:
            if p["playerId"] is None:
                continue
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
class SyncResult:
    status: str  # success / failed
    result: str  # unchanged / committed / written_not_committed，失敗時為 failed
    players: int
    errors: list[str]


def fetch_rosters(settings: Settings) -> list[dict]:
    """Task 8 補上：以 Playwright 抓 Yahoo 各隊名單。"""
    raise NotImplementedError


def interactive_login(settings: Settings) -> None:
    """Task 8 補上：開有畫面的視窗讓使用者登入並存下 session。"""
    raise NotImplementedError


def sync(
    conn,
    settings: Settings,
    root: Path,
    fetch: Callable[[Settings], list[dict]],
    catalog: Callable[[Any], list[CatalogPlayer]] = load_catalog,
    now: Callable[[], datetime] = datetime.now,
) -> SyncResult:
    """抓 Yahoo 名單 → 對應 player_id → 驗證 → 寫檔並 commit，結果記進 raw.ingest_run。
    RosterSyncError 視為預期內的失敗；其他例外記下 repr 後照樣往外拋。"""
    url = settings.yahoo_rosters_url
    run_id = start_run(conn, "sync-rosters", {"url": url})
    conn.commit()
    status, result, players, errors = "failed", "failed", 0, []
    try:
        known = catalog(conn)
        rows = match_players(to_rows(fetch(settings)), known, load_aliases(root / "league" / "yahoo_aliases.csv"))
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
                   {"rosters": {"result": result}})
        conn.commit()
    return SyncResult(status, result, players, errors)
