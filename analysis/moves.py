"""Waiver 與交易建議（C spec §3–§5）：以某隊每週對 11 隊的預期勝類數評估；每次執行 12 隊各算一次（teams spec §3.2）。"""
import json
import math
import subprocess
from dataclasses import dataclass, replace
from datetime import date
from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
from psycopg.types.json import Jsonb

from analysis import data as wh
from analysis.categories import CATEGORIES
from analysis.inseason import remaining_weeks
from analysis.league import League, load_league, write_roster
from analysis.matchup import expected_wins, team_amounts, win_probs
from analysis.projection import TRAIN_SEASONS
from analysis.store import read_latest_snapshot, read_projection, read_values
from analysis.valuation import contributions, weekly_expectation, weekly_variance


@dataclass(frozen=True)
class LeagueState:
    x: pd.DataFrame
    dollars: pd.Series
    teams: dict[str, list[str]]
    me: str
    free_agents: list[str]
    tau2: np.ndarray
    variance_scale: float
    source: str
    missing: list[tuple[str, str]]
    as_of: date | None = None
    played: frozenset[str] | None = None  # 本季有上場的球員；None 或空集合（季初）表示不過濾


def build_state(proj: pd.DataFrame, dollars: pd.Series, weeks: int, league: League, on_roster: set[str],
                tau2: dict[str, float], variance_scale: float, source: str, as_of: date | None = None,
                played: set[str] | None = None) -> LeagueState:
    """每類週量 x 以聯盟所有非 IL 球員為命中率基準（spec §4）；自由球員見 spec §3.2，
    played 非空時另排除本季沒上場的人（injury automation spec §5.2）。"""
    weekly = weekly_expectation(proj, weeks)
    teams = league.active()
    pool = [p for ids in teams.values() for p in ids if p in weekly.index]
    x = contributions(weekly, pool)[list(CATEGORIES)]
    rostered = set(league.rosters["player_id"])
    free_agents = (set(proj["player_id"]) & on_roster) - rostered
    if played:
        free_agents &= played
    no_projection = league.rosters[~league.rosters["player_id"].isin(weekly.index)].sort_values("player_id")
    return LeagueState(
        x=x,
        dollars=dollars.reindex(x.index).fillna(0.0),
        teams=teams,
        me=league.my_team,
        free_agents=sorted(free_agents),
        tau2=np.array([tau2[c] for c in CATEGORIES], dtype=float) * variance_scale,
        variance_scale=variance_scale,
        source=source,
        missing=list(zip(no_projection["player_id"], no_projection["team"])),
        as_of=as_of,
        played=None if played is None else frozenset(played),
    )


class NoProjectionError(ValueError):
    """該季沒有 B 快照也沒有 A 季前預測。"""


def load_projection(conn, season: int, method: str) -> tuple[date | None, pd.DataFrame, pd.DataFrame, str]:
    """預測來源（spec §3.2）：最新的 B 快照；沒有快照時用 A 季前預測。回傳 (快照日或 None, 預測, 估值, 來源字串)；D 共用。"""
    as_of, proj, values = read_latest_snapshot(conn, season)
    if as_of is not None:
        return as_of, proj, values, f"B 季中快照 {as_of}"
    proj, values = read_projection(conn, season), read_values(conn, season, method)
    if proj.empty:
        raise NoProjectionError(f"season {season} 沒有預測，請先執行 nba-analysis project --season {season}")
    return None, proj, values, f"A 季前預測（{season} 季）"


def load_state(conn, season: int, league: League, method: str, variance_scale: float,
               players: pd.DataFrame) -> LeagueState:
    """預測來源見 load_projection；τ² 乘以 variance_scale（spec §4）。季中快照時以快照日前已上場的球員過濾推薦，
    A 季前預測不過濾。"""
    as_of, proj, values, source = load_projection(conn, season, method)
    if as_of is not None:
        weeks = remaining_weeks(wh.load_fantasy_weeks(conn), season, as_of)
        played = wh.load_played(conn, season, as_of)
    else:
        weeks, played = wh.load_week_counts(conn)[season], None
    on_roster = set(players.loc[players["on_current_roster"].astype(bool), "player_id"])
    player_weeks = wh.load_player_weeks(conn)
    window = player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)]
    return build_state(proj, values.set_index("player_id")["dollars"].astype(float), weeks, league, on_roster,
                       weekly_variance(window), variance_scale, source, as_of, played)


WAIVER_TOP = 20


def _opponents(state: LeagueState) -> tuple[list[str], np.ndarray, np.ndarray]:
    names = [t for t in state.teams if t != state.me]
    mu = np.array([team_amounts(state.x, state.teams[t]) for t in names])
    n = np.array([len(state.teams[t]) for t in names], dtype=float)
    return names, mu, n


def _evaluate(state: LeagueState, mu_me: np.ndarray, n_me: np.ndarray, opp_mu: np.ndarray, opp_n: np.ndarray,
              team_idx: int | None = None, team_mu: np.ndarray | None = None,
              team_n: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """k 個候選陣容 → (每週預期勝類數 (k,), 各類對 11 隊平均勝率 (k, C))。team_idx 的對手陣容可逐候選替換。"""
    probs = win_probs(mu_me[:, None, :], n_me[:, None], opp_mu[None, :, :], opp_n[None, :], state.tau2)
    if team_idx is not None:
        probs[:, team_idx, :] = win_probs(mu_me, n_me, team_mu, team_n, state.tau2)
    return expected_wins(probs), probs.mean(axis=1)


def current(state: LeagueState) -> tuple[float, pd.Series]:
    _, opp_mu, opp_n = _opponents(state)
    mine = state.teams[state.me]
    e, cats = _evaluate(state, team_amounts(state.x, mine)[None, :], np.array([len(mine)], dtype=float), opp_mu, opp_n)
    return float(e[0]), pd.Series(cats[0], index=list(CATEGORIES))


NO_CATEGORY = "—"


def _labels(cats: np.ndarray, base: pd.Series) -> tuple[list[str], list[str]]:
    change = cats - base.to_numpy()
    top, bottom = change.argmax(axis=1), change.argmin(axis=1)
    rows = np.arange(len(change))
    gain = [CATEGORIES[i] if change[r, i] > 0 else NO_CATEGORY for r, i in zip(rows, top)]
    loss = [CATEGORIES[i] if change[r, i] < 0 else NO_CATEGORY for r, i in zip(rows, bottom)]
    return gain, loss


def waiver(state: LeagueState, top: int = WAIVER_TOP) -> pd.DataFrame:
    """每位自由球員 × 我隊每位非 IL 球員：加入並丟掉後的 ΔE；每位自由球員只留最佳丟人選擇（spec §5.1）。"""
    columns = ["add", "drop", "delta", "gain_cat", "loss_cat"]
    fa = [f for f in state.free_agents if f in state.x.index]
    mine = state.teams[state.me]
    if not fa or not mine:
        return pd.DataFrame(columns=columns)
    base_e, base_cats = current(state)
    _, opp_mu, opp_n = _opponents(state)
    x = state.x.reindex(fa + mine).fillna(0.0).to_numpy(dtype=float)
    add, drop = x[: len(fa)], x[len(fa):]
    mu = (team_amounts(state.x, mine) + add[:, None, :] - drop[None, :, :]).reshape(-1, len(CATEGORIES))
    e, cats = _evaluate(state, mu, np.full(len(mu), float(len(mine))), opp_mu, opp_n)
    e = e.reshape(len(fa), len(mine))
    best = e.argmax(axis=1)
    rows = np.arange(len(fa)) * len(mine) + best
    gain, loss = _labels(cats[rows], base_cats)
    out = pd.DataFrame({"add": fa, "drop": [mine[j] for j in best], "delta": e.max(axis=1) - base_e,
                        "gain_cat": gain, "loss_cat": loss})
    return out[out["delta"] > 0].sort_values("delta", ascending=False, kind="mergesort").head(top).reset_index(drop=True)


TRADE_TOP = 30
NEAR_EVEN_MAX = 5.0
WIN_WIN_MAX_GAIN = 10.0
TRADE_COLUMNS = ["team", "give", "get", "fill", "drop", "delta", "opp_delta", "gain_cat", "loss_cat", "dollar_diff"]
# 候選交易的 8 個位置（值為球員在 x 的列號；空位指向最後一列的 0 向量）：給出 2、收到 2、我方補／丟、對方補／丟
SLOTS = ("give1", "give2", "get1", "get2", "fill", "drop", "opp_fill", "opp_drop")
ME_IN, ME_OUT = [2, 3, 4], [0, 1, 5]
OPP_IN, OPP_OUT = [0, 1, 6], [2, 3, 7]


def _best_free_agent(state: LeagueState, team: str) -> str | None:
    """單獨加入 team（不丟人）時該隊 E 最大的自由球員：我方 2 換 1 的補人（C spec §5.2）；
    對方 1 換 2 的補人依對方自己的 E 用同一規則（win-win spec §3.1）。"""
    fa = [f for f in state.free_agents if f in state.x.index]
    if not fa:
        return None
    view = replace(state, me=team)
    _, opp_mu, opp_n = _opponents(view)
    ids = state.teams[team]
    mu = team_amounts(state.x, ids) + state.x.loc[fa].to_numpy(dtype=float)
    e, _ = _evaluate(view, mu, np.full(len(fa), len(ids) + 1.0), opp_mu, opp_n)
    return fa[int(e.argmax())]


def _block(none: int, shape: tuple[int, ...], **slots) -> np.ndarray:
    """一批候選交易 (∏shape, 8)：slots 依 SLOTS 命名、可 broadcast 到 shape；沒給的位置為空位 none。"""
    out = np.full(shape + (len(SLOTS),), none, dtype=int)
    for name, v in slots.items():
        out[..., SLOTS.index(name)] = v
    return out.reshape(-1, len(SLOTS))


def _pairs(n: int) -> np.ndarray:
    """0..n−1 的所有兩兩組合 (n(n−1)/2, 2)。"""
    return np.array(list(combinations(range(n), 2)), dtype=int).reshape(-1, 2)


def _others(n: int) -> np.ndarray:
    """(n, n−1)：第 j 列為 0..n−1 去掉 j（丟人不能丟同一筆交易換出去的人）。"""
    return np.array([[k for k in range(n) if k != j] for j in range(n)], dtype=int).reshape(n, max(n - 1, 0))


def _best(c: np.ndarray, choices: int, score) -> np.ndarray:
    """c 每連續 choices 列是同一筆交易的不同丟人選擇；每組只留 score(c) 最大的一列（同分取先列者）。"""
    if not len(c):
        return c
    best = score(c).reshape(-1, choices).argmax(axis=1)
    return c.reshape(-1, choices, len(SLOTS))[np.arange(len(best)), best]


def _trade_pool(state: LeagueState) -> pd.DataFrame:
    """對每個對手 T 列舉 1 換 1、2 換 1、1 換 2（C spec §5.2），雙方都做名單平衡（win-win spec §3.1）：
    收到的人只限 state.played 中的 T 隊球員（為空時不限，injury automation spec §5.2）；我方給出、我方丟人、T 丟人不受此限。
    2 換 1 我方補我方的最佳自由球員、T 丟掉讓 T 的 E 最大的一人（可丟本季沒上場的人）；1 換 2 我方丟掉讓我方 E 最大的一人、T 補 T 的最佳自由球員。
    每筆算我方 ΔE（T 換成平衡後的陣容）、對方 ΔE（T 對 11 隊的 E，我隊換成交易後的陣容）與金額差（收到 − 給出）。
    只留我方 ΔE > 0，依我方 ΔE 由大到小（穩定排序）；不去重、不截斷：兩張表各自先篩選再去重（win-win spec §3.1）。"""
    names, opp_mu, opp_n = _opponents(state)
    mine = state.teams[state.me]
    base_e, base_cats = current(state)
    ids = list(dict.fromkeys([*state.x.index, *(p for team in state.teams.values() for p in team)]))
    pos, none = {p: i for i, p in enumerate(ids)}, len(ids)
    x = np.vstack([state.x.reindex(ids).fillna(0.0).to_numpy(dtype=float), np.zeros((1, len(CATEGORIES)))])
    label = np.array([*ids, None], dtype=object)
    dollars = np.append(state.dollars.reindex(ids).fillna(0.0).to_numpy(dtype=float), 0.0)
    mu_me, n_me = team_amounts(state.x, mine), float(len(mine))
    fill = _best_free_agent(state, state.me)
    m = np.array([pos[p] for p in mine], dtype=int)

    def move(c, mu, n, add, remove):
        return (mu + x[c[:, add]].sum(axis=1) - x[c[:, remove]].sum(axis=1),
                n + (c[:, add] != none).sum(axis=1) - (c[:, remove] != none).sum(axis=1))

    def players(rows) -> list[tuple]:
        return [tuple(p for p in r if p is not None) for r in label[rows]]

    frames = []
    for t, team in enumerate(names):
        theirs = state.teams[team]
        sel = np.array([i for i, p in enumerate(theirs) if not state.played or p in state.played], dtype=int)
        if not mine or not len(sel):
            continue
        view_names, view_mu, view_n = _opponents(replace(state, me=team))
        me_at = view_names.index(state.me)
        opp_base = _evaluate(state, opp_mu[t][None, :], opp_n[t:t + 1], view_mu, view_n)[0][0]
        opp_fill = _best_free_agent(state, team)

        def ours(c):
            me_mu, me_n = move(c, mu_me, n_me, ME_IN, ME_OUT)
            t_mu, t_n = move(c, opp_mu[t], opp_n[t], OPP_IN, OPP_OUT)
            return _evaluate(state, me_mu, me_n, opp_mu, opp_n, t, t_mu, t_n)

        def theirs_e(c):
            me_mu, me_n = move(c, mu_me, n_me, ME_IN, ME_OUT)
            t_mu, t_n = move(c, opp_mu[t], opp_n[t], OPP_IN, OPP_OUT)
            return _evaluate(state, t_mu, t_n, view_mu, view_n, me_at, me_mu, me_n)[0]

        h = np.array([pos[p] for p in theirs], dtype=int)
        g = h[sel]
        a, b = len(m), len(h)
        pm, pg = _pairs(a), _pairs(len(g))
        one = _block(none, (a, len(g)), give1=m[:, None], get1=g[None, :])
        two = _block(none, (len(pm), len(g), b - 1), give1=m[pm[:, 0], None, None], give2=m[pm[:, 1], None, None],
                     get1=g[None, :, None], fill=pos[fill] if fill else none,
                     opp_drop=h[_others(b)][sel][None, :, :])
        three = _block(none, (a, len(pg), a - 1), give1=m[:, None, None], get1=g[pg[:, 0]][None, :, None],
                       get2=g[pg[:, 1]][None, :, None], drop=m[_others(a)][:, None, :],
                       opp_fill=pos[opp_fill] if opp_fill else none)
        c = np.vstack([one, _best(two, b - 1, theirs_e), _best(three, a - 1, lambda c: ours(c)[0])])
        e, cats = ours(c)
        gain, loss = _labels(cats, base_cats)
        frames.append(pd.DataFrame({"team": team, "give": players(c[:, :2]), "get": players(c[:, 2:4]),
                                    "fill": label[c[:, 4]], "drop": label[c[:, 5]], "delta": e - base_e,
                                    "opp_delta": theirs_e(c) - opp_base, "gain_cat": gain, "loss_cat": loss,
                                    "dollar_diff": dollars[c[:, 2:4]].sum(axis=1) - dollars[c[:, :2]].sum(axis=1)}))
    if not frames:
        return pd.DataFrame(columns=TRADE_COLUMNS)
    out = pd.concat(frames, ignore_index=True)
    return out[out["delta"] > 0].sort_values("delta", ascending=False, kind="mergesort")[TRADE_COLUMNS]


def _top_trades(pool: pd.DataFrame, top: int) -> pd.DataFrame:
    """pool（已依我方 ΔE 由大到小排序、已套用該表的條件）每個（對象, 收到）只留我方 ΔE 最大的一筆後的前 top 筆
    （先篩選、再去重，win-win spec §3.1）；fill／drop 的缺值為 None。"""
    out = pool.drop_duplicates(["team", "get"]).head(top).reset_index(drop=True)
    for col in ("fill", "drop"):
        out[col] = out[col].astype(object).where(out[col].notna(), None)
    return out


def win_win_trades(pool: pd.DataFrame, top: int = TRADE_TOP) -> pd.DataFrame:
    """雙贏表（win-win spec §3.2）：我方 ΔE > 0（pool 已保證）、對方 ΔE ≥ 0 且金額差 ≤ WIN_WIN_MAX_GAIN，依我方 ΔE 取前 top 筆。"""
    return _top_trades(pool[(pool["opp_delta"] >= 0) & (pool["dollar_diff"] <= WIN_WIN_MAX_GAIN)], top)


def near_even_trades(pool: pd.DataFrame, top: int = TRADE_TOP) -> pd.DataFrame:
    """接近等值表（win-win spec §3.2）：我方 ΔE > 0（pool 已保證）且金額差 ≤ NEAR_EVEN_MAX，依我方 ΔE 取前 top 筆。"""
    return _top_trades(pool[pool["dollar_diff"] <= NEAR_EVEN_MAX], top)


@dataclass(frozen=True)
class Moves:
    """一次計算的完整結果；報告與資料庫共用（web spec §3）。"""
    state: LeagueState
    expected_wins: float
    category_rates: pd.Series
    waiver: pd.DataFrame
    win_win: pd.DataFrame
    near_even: pd.DataFrame
    rosters_dirty: bool


def compute(state: LeagueState, rosters_dirty: bool) -> Moves:
    """算一次：該隊戰力、waiver、雙贏與接近等值交易（C spec §5、win-win spec §3.2）；交易只搜尋一次，兩張表由同一份結果切出。"""
    e, cats = current(state)
    pool = _trade_pool(state)
    return Moves(state, e, cats, waiver(state), win_win_trades(pool), near_even_trades(pool), rosters_dirty)


def _category(label: str) -> str | None:
    return None if label == NO_CATEGORY else label


def write_moves(conn, season: int, m: Moves, my_team: str) -> int:
    """新增一組 moves_* 紀錄（web spec §3.1）：單一 transaction、不刪舊資料；「—」存為 NULL。
    team 為這組建議的視角隊伍（m.state.me），my_team 為使用者的隊伍（teams spec §3.1）。回傳 run_id。"""
    s = m.state
    with conn.transaction():
        run_id = conn.execute(
            "INSERT INTO projection.moves_run (season, source, as_of, team, my_team, variance_scale, expected_wins, "
            "category_rates, rosters_dirty) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (season, s.source, s.as_of, s.me, my_team, float(s.variance_scale), float(m.expected_wins),
             Jsonb({c: float(v) for c, v in m.category_rates.items()}), m.rosters_dirty),
        ).fetchone()[0]
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO projection.moves_waiver (run_id, rank, add_id, drop_id, delta, gain_cat, loss_cat) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                [(run_id, i, r.add, r.drop, float(r.delta), _category(r.gain_cat), _category(r.loss_cat))
                 for i, r in enumerate(m.waiver.itertuples(index=False), start=1)],
            )
            cur.executemany(
                "INSERT INTO projection.moves_trade (run_id, kind, rank, team, give_ids, get_ids, fill_id, drop_id, "
                "delta, opp_delta, gain_cat, loss_cat, dollar_diff) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [(run_id, kind, i, r.team, list(r.give), list(r.get), r.fill, r.drop, float(r.delta), float(r.opp_delta),
                  _category(r.gain_cat), _category(r.loss_cat), float(r.dollar_diff))
                 for kind, df in (("win_win", m.win_win), ("near_even", m.near_even))
                 for i, r in enumerate(df.itertuples(index=False), start=1)],
            )
            cur.executemany(
                "INSERT INTO projection.moves_missing (run_id, player_id, team) VALUES (%s, %s, %s)",
                [(run_id, p, team) for p, team in s.missing],
            )
    return run_id


def _names(ids, names: pd.Series) -> str:
    return "、".join(str(names.get(i, i)) for i in ids if i is not None)


def render_report(m: Moves, names: pd.Series, run_date: date) -> str:
    """報告（C spec §5.3；交易兩節見 win-win spec §3.4）。"""
    state = m.state
    lines = [f"# {run_date} Waiver 與交易建議", "", f"- 資料來源：{state.source}", f"- 我隊：{state.me}",
             f"- 波動倍數 k：{state.variance_scale}"]
    if m.rosters_dirty:
        lines.append("- ⚠️ league/rosters.csv 有未 commit 的修改")
    lines += ["", "## 我隊目前戰力", "", f"每週預期勝類數：{m.expected_wins:.2f} / {len(CATEGORIES)}", "",
              "| 類別 | 對 11 隊平均勝率 |", "|---|---|"]
    lines += [f"| {c} | {m.category_rates[c]:.2f} |" for c in CATEGORIES]
    lines += ["", "## Waiver 建議", "", "| 撿 | 丟 | ΔE | 改善最多 | 變差最多 |", "|---|---|---|---|---|"]
    lines += [f"| {_names([r.add], names)} | {_names([r.drop], names)} | {r.delta:+.3f} | {r.gain_cat} | {r.loss_cat} |"
              for r in m.waiver.itertuples(index=False)] or ["| （沒有能提升的 waiver） | | | | |"]
    for title, df, empty in ((f"雙贏交易（對方 ΔE ≥ 0、金額差 ≤ +${WIN_WIN_MAX_GAIN:.0f}）", m.win_win, "（沒有雙贏的交易）"),
                             (f"接近等值的交易（金額差 ≤ +${NEAR_EVEN_MAX:.0f}）", m.near_even, "（沒有能提升的交易）")):
        lines += ["", f"## {title}", "", "| 對象 | 給出 | 收到 | 補入 | 丟掉 | ΔE | 對方 ΔE | 改善最多 | 變差最多 | 金額差 |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        lines += [f"| {r.team} | {_names(r.give, names)} | {_names(r.get, names)} | {_names([r.fill], names) or '—'} | "
                  f"{_names([r.drop], names) or '—'} | {r.delta:+.3f} | {r.opp_delta:+.3f} | {r.gain_cat} | {r.loss_cat} | "
                  f"{r.dollar_diff:+.1f} |"
                  for r in df.itertuples(index=False)] or [f"| {empty} | | | | | | | | | |"]
    lines += ["", "## 名單上找不到預測的球員", ""]
    lines += [f"- {_names([p], names)}（{team}，{p}）" for p, team in state.missing] or ["- （無）"]
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class RunResult:
    """moves 為使用者隊伍的結果（報告用）；runs 為寫入的 moves_run 組數。"""
    written: bool
    message: str
    moves: Moves | None = None
    runs: int = 0


def load_moves_params(path: Path, block: str = "moves") -> tuple[str, float | None]:
    """讀一次 params.json，回傳 (valuation.method, <block>.variance_scale；沒有該區塊時為 None)。
    block 為 moves（C）或 matchup（D）。"""
    if not path.exists():
        raise FileNotFoundError(f"{path} 不存在，請先執行 nba-analysis backtest")
    try:
        raw = json.loads(path.read_text())
        method = raw["valuation"]["method"]
        if block not in raw:
            return method, None
        scale = float(raw[block]["variance_scale"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"params.json is invalid: {type(exc).__name__}: {exc}") from exc
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError(f"params.json is invalid: {block}.variance_scale must be a positive number")
    return method, scale


def rosters_dirty(rosters_path: Path, league_path: Path) -> bool:
    """名單檔或 league.json 有未 commit 的修改；git 不存在或不在 repo 內時視為 False。"""
    rosters_path, league_path = rosters_path.resolve(), league_path.resolve()
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--", str(rosters_path), str(league_path)],
                             cwd=rosters_path.parent, capture_output=True, text=True)
    except OSError:
        return False
    return bool(out.stdout.strip())


def run(conn, season: int, params_path: Path, rosters_path: Path, league_path: Path) -> RunResult:
    """算 12 隊的 waiver 與交易建議並各新增一組 moves_*（teams spec §3.2）；`nba-analysis moves` 與 `nba update` 共用。
    LeagueState 只建一次（球員週量、自由球員、τ² 各隊共用），每隊換視角各算一次；名單整表覆寫到 league.roster，
    與 12 組結果在同一個 transaction 寫入（共用 run_at）。
    名單檔、league.json、params.json 的 moves 區塊或該季預測不存在時回傳略過原因；其他問題直接拋出。"""
    for path in (rosters_path, league_path):
        if not path.exists():
            return RunResult(False, f"skipped: {path} not found")
    method, variance_scale = load_moves_params(params_path)
    if variance_scale is None:
        return RunResult(False, "skipped: params.json has no moves block; run nba-analysis backtest-moves")
    players = wh.load_players(conn)
    league = load_league(rosters_path, league_path, set(players["player_id"]))
    try:
        state = load_state(conn, season, league, method, variance_scale, players)
    except NoProjectionError as exc:
        return RunResult(False, f"skipped: {exc}")
    dirty = rosters_dirty(rosters_path, league_path)
    results = [compute(replace(state, me=team), dirty) for team in state.teams]
    with conn.transaction():
        write_roster(conn, league)
        for m in results:
            write_moves(conn, season, m, league.my_team)
    mine = next(m for m in results if m.state.me == league.my_team)
    return RunResult(True, f"wrote moves for {len(results)} teams for season {season} from {state.source}: "
                           f"{league.my_team} E = {mine.expected_wins:.2f}", mine, len(results))
