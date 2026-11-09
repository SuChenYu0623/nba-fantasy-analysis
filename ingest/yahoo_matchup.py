"""Yahoo 對戰頁的週累計比分：解析腳本與轉成依 STAT_COLUMNS 排列的列。"""

from dataclasses import dataclass
from pathlib import Path

from analysis.categories import STAT_COLUMNS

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
