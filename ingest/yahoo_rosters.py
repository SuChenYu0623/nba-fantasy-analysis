"""Yahoo 聯盟名單同步：Yahoo JSON 列轉換、球員名字正規化與對應 ESPN player_id。"""

import csv
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from analysis.league import SLOTS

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
