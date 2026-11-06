"""Yahoo 聯盟名單同步：Yahoo JSON 列轉換與球員名字正規化。"""

import unicodedata
from dataclasses import dataclass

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
