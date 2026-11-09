"""每日先發（D spec §4.3；目標依 amendment spec §3.2）：位置資格、最大匹配、依價值排、依目標函數移除多出的人。"""
import math
from collections.abc import Callable

import numpy as np
from scipy.optimize import linear_sum_assignment

SLOTS = ("PG", "SG", "G", "SF", "PF", "F", "C", "C", "Util", "Util")
BENCH = "BN"
_POSITION_SLOTS = {"PG": {"PG", "G"}, "SG": {"SG", "G"}, "SF": {"SF", "F"}, "PF": {"PF", "F"}, "C": {"C"},
                   "G": {"PG", "SG", "G"}, "F": {"SF", "PF", "F"}}
_UTIL_ONLY = frozenset({"Util"})
# 人數相同的匹配中偏好專屬位置、其次 G／F、最後 Util（只影響顯示的格子名稱）；放不進的格子成本遠大於偏好總和。
_PREFERENCE = np.array([0.0 if s in ("PG", "SG", "SF", "PF", "C") else 1.0 if s in ("G", "F") else 2.0 for s in SLOTS])
_BLOCKED = 1000.0


def eligible(positions: str) -> frozenset[str]:
    """位置資格：Yahoo 位置（"PG,SG"）或 ESPN 位置（"G"、"G-F"）加上組合位置與 Util；未知位置只能放 Util。"""
    slots = {"Util"}
    for token in positions.replace("-", ",").split(","):
        slots |= _POSITION_SLOTS.get(token.strip(), set())
    return frozenset(slots)


def assign(players: list[str], eligibility: dict[str, frozenset[str]]) -> dict[str, str]:
    """二分圖最大匹配（scipy linear_sum_assignment）：回傳上場球員 → 格子，上場人數為可上場上限。"""
    if not players:
        return {}
    ok = np.array([[s in eligibility.get(p, _UTIL_ONLY) for s in SLOTS] for p in players])
    rows, cols = linear_sum_assignment(np.where(ok, _PREFERENCE[None, :], _BLOCKED))
    return {players[r]: SLOTS[c] for r, c in zip(rows, cols) if ok[r, c]}


def by_value(candidates: list[str], rank: dict[str, float], eligibility: dict[str, frozenset[str]]) -> dict[str, str]:
    """依每場排名由高到低放入，放不進就坐板凳（同 simulate.daily_lineup，但以最大匹配判定放不放得進）。
    沒有排名的球員排最後。"""
    placed = assign(candidates, eligibility)
    if len(placed) == len(candidates):
        return placed
    kept: list[str] = []
    for p in sorted(candidates, key=lambda q: (rank.get(q, math.inf), q)):
        if len(kept) < len(SLOTS) and len(assign(kept + [p], eligibility)) == len(kept) + 1:
            kept.append(p)
    return assign(kept, eligibility)


def trim(candidates: list[str], eligibility: dict[str, frozenset[str]],
         score: Callable[[list[str]], tuple[float, float]]) -> dict[str, str]:
    """候選人超過可上場上限時，在不減少可上場人數的前提下，反覆移除「移除後 score 最高」的球員（amendment spec §3.2）。
    score(starters) 為該日以 starters 全部上場時的 (本週勝率 W, 預期勝類數 E)，以 tuple 比較（W 相同時比 E）；
    完全同分時移除排在後面的人。"""
    limit = len(assign(candidates, eligibility))
    kept = list(candidates)
    while len(kept) > limit:
        options = [[q for q in kept if q != p] for p in reversed(kept)]
        kept = max((o for o in options if len(assign(o, eligibility)) == limit), key=score)
    return assign(kept, eligibility)


def bench(slots: dict[str, str], eligibility: dict[str, frozenset[str]],
          score: Callable[[list[str]], tuple[float, float]], min_gain: float) -> tuple[dict[str, str], float]:
    """先發已排滿後，貪婪地讓球員坐板凳：每輪移除「移除後 score 最高」的先發，僅在新分數（tuple，W 優先、再比 E）嚴格高於目前時才移除，
    否則停止；完全同分時移除排在後面的人。最終 W 增量 >= min_gain 才採用（剩下的人以 assign 重新給格子），
    否則回傳原 slots 與 0.0。回傳（新的先發 → 格子，W 增量）。"""
    original = list(slots)
    kept, current = original, score(original) if original else (0.0, 0.0)
    baseline = current
    while kept:
        best = max(([q for q in kept if q != p] for p in reversed(kept)), key=score)
        if score(best) <= current:
            break
        kept, current = best, score(best)
    gain = current[0] - baseline[0]
    if kept is original or gain < min_gain:
        return slots, 0.0
    return assign(kept, eligibility), gain
