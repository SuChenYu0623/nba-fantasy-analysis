"""Waiver 與交易建議（C spec §3–§5）：以某隊每週對 11 隊的預期勝類數評估；每次執行 12 隊各算一次（teams spec §3.2）。"""
import json
import math
import subprocess
from dataclasses import dataclass, replace
from datetime import date
from itertools import combinations, product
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


def build_state(proj: pd.DataFrame, dollars: pd.Series, weeks: int, league: League, on_roster: set[str],
                tau2: dict[str, float], variance_scale: float, source: str, as_of: date | None = None) -> LeagueState:
    """每類週量 x 以聯盟所有非 IL 球員為命中率基準（spec §4）；自由球員見 spec §3.2。"""
    weekly = weekly_expectation(proj, weeks)
    teams = league.active()
    pool = [p for ids in teams.values() for p in ids if p in weekly.index]
    x = contributions(weekly, pool)[list(CATEGORIES)]
    rostered = set(league.rosters["player_id"])
    no_projection = league.rosters[~league.rosters["player_id"].isin(weekly.index)].sort_values("player_id")
    return LeagueState(
        x=x,
        dollars=dollars.reindex(x.index).fillna(0.0),
        teams=teams,
        me=league.my_team,
        free_agents=sorted((set(proj["player_id"]) & on_roster) - rostered),
        tau2=np.array([tau2[c] for c in CATEGORIES], dtype=float) * variance_scale,
        variance_scale=variance_scale,
        source=source,
        missing=list(zip(no_projection["player_id"], no_projection["team"])),
        as_of=as_of,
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
    """預測來源見 load_projection；τ² 乘以 variance_scale（spec §4）。"""
    as_of, proj, values, source = load_projection(conn, season, method)
    if as_of is not None:
        weeks = remaining_weeks(wh.load_fantasy_weeks(conn), season, as_of)
    else:
        weeks = wh.load_week_counts(conn)[season]
    on_roster = set(players.loc[players["on_current_roster"].astype(bool), "player_id"])
    player_weeks = wh.load_player_weeks(conn)
    window = player_weeks[(player_weeks["season"] >= season - TRAIN_SEASONS) & (player_weeks["season"] < season)]
    return build_state(proj, values.set_index("player_id")["dollars"].astype(float), weeks, league, on_roster,
                       weekly_variance(window), variance_scale, source, as_of)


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
TRADE_COLUMNS = ["team", "give", "get", "fill", "drop", "delta", "gain_cat", "loss_cat", "dollar_diff"]


def _best_free_agent(state: LeagueState, opp_mu: np.ndarray, opp_n: np.ndarray) -> str | None:
    """單獨加入我隊（不丟人）時 ΔE 最大的自由球員（spec §5.2 的 2 換 1 補人）。"""
    fa = [f for f in state.free_agents if f in state.x.index]
    if not fa:
        return None
    mine = state.teams[state.me]
    mu = team_amounts(state.x, mine) + state.x.loc[fa].to_numpy(dtype=float)
    e, _ = _evaluate(state, mu, np.full(len(fa), len(mine) + 1.0), opp_mu, opp_n)
    return fa[int(e.argmax())]


def _candidates(mine: list[str], theirs: list[str], fill: str | None) -> list[dict]:
    """列舉一個對手的所有交易；1 換 2 展開成每個可丟的我隊球員各一筆（之後每筆交易只留最佳丟人）。"""
    out = []
    for g, r in product(mine, theirs):
        out.append({"give": (g,), "get": (r,), "fill": None, "drop": None})
    for gs, r in product(combinations(mine, 2), theirs):
        out.append({"give": gs, "get": (r,), "fill": fill, "drop": None})
    for g, rs in product(mine, combinations(theirs, 2)):
        for d in mine:
            if d != g:
                out.append({"give": (g,), "get": rs, "fill": None, "drop": d})
    return out


def _trade_pool(state: LeagueState) -> pd.DataFrame:
    """對每個對手列舉 1 換 1、2 換 1、1 換 2，依我隊 ΔE 排序（spec §5.2）。對手陣容同步更新、不補不丟。
    只留 ΔE > 0、每個（對象, 收到）ΔE 最大的一筆，附金額差（收到 − 給出）；不截斷，供主表與接近等值表共用。"""
    names, opp_mu, opp_n = _opponents(state)
    mine = state.teams[state.me]
    base_e, base_cats = current(state)
    fill = _best_free_agent(state, opp_mu, opp_n)
    mu_me, n_me = team_amounts(state.x, mine), float(len(mine))

    rows = dict(zip(state.x.index, state.x.to_numpy(dtype=float)))
    zero = np.zeros(len(CATEGORIES))

    def amount(ids) -> np.ndarray:
        return sum((rows.get(i, zero) for i in ids if i is not None), zero)

    frames = []
    for t, team in enumerate(names):
        cands = _candidates(mine, state.teams[team], fill)
        if not cands:
            continue
        my_in = [c["get"] + (c["fill"],) for c in cands]
        my_out = [c["give"] + (c["drop"],) for c in cands]
        mu = np.array([mu_me + amount(i) - amount(o) for i, o in zip(my_in, my_out)])
        n = np.array([n_me + sum(p is not None for p in i) - sum(p is not None for p in o) for i, o in zip(my_in, my_out)])
        team_mu = np.array([opp_mu[t] + amount(c["give"]) - amount(c["get"]) for c in cands])
        team_n = np.array([opp_n[t] + len(c["give"]) - len(c["get"]) for c in cands], dtype=float)
        e, cats = _evaluate(state, mu, n, opp_mu, opp_n, t, team_mu, team_n)
        gain, loss = _labels(cats, base_cats)
        df = pd.DataFrame(cands).assign(team=team, delta=e - base_e, gain_cat=gain, loss_cat=loss)
        df["key"] = list(zip(df["give"], df["get"]))
        df = df.sort_values("delta", ascending=False, kind="mergesort").drop_duplicates("key")
        frames.append(df)
    if not frames:
        return pd.DataFrame(columns=TRADE_COLUMNS)
    out = pd.concat(frames, ignore_index=True)
    out = out[out["delta"] > 0].sort_values("delta", ascending=False, kind="mergesort").drop_duplicates(["team", "get"]).copy()
    out["dollar_diff"] = [state.dollars.reindex(list(g)).fillna(0.0).sum() - state.dollars.reindex(list(v)).fillna(0.0).sum()
                          for g, v in zip(out["get"], out["give"])]
    return out[TRADE_COLUMNS]


def _top_trades(pool: pd.DataFrame, top: int, max_dollar_gain: float | None) -> pd.DataFrame:
    """max_dollar_gain 不為 None 時只留金額差不超過它的交易；取前 top 筆，fill／drop 的缺值為 None。"""
    out = pool if max_dollar_gain is None else pool[pool["dollar_diff"] <= max_dollar_gain]
    out = out.head(top).reset_index(drop=True)
    for col in ("fill", "drop"):
        out[col] = out[col].astype(object).where(out[col].notna(), None)
    return out


def trades(state: LeagueState, top: int = TRADE_TOP, max_dollar_gain: float | None = None) -> pd.DataFrame:
    """交易建議（spec §5.2）：_trade_pool 的前 top 筆；max_dollar_gain 見 _top_trades。"""
    return _top_trades(_trade_pool(state), top, max_dollar_gain)


@dataclass(frozen=True)
class Moves:
    """一次計算的完整結果；報告與資料庫共用（web spec §3）。"""
    state: LeagueState
    expected_wins: float
    category_rates: pd.Series
    waiver: pd.DataFrame
    trades: pd.DataFrame
    near_even: pd.DataFrame
    rosters_dirty: bool


def compute(state: LeagueState, rosters_dirty: bool) -> Moves:
    """算一次：該隊戰力、waiver、全部交易、接近等值交易（C spec §5）；交易只搜尋一次，兩張表由同一份結果切出。"""
    e, cats = current(state)
    pool = _trade_pool(state)
    return Moves(state, e, cats, waiver(state), _top_trades(pool, TRADE_TOP, None),
                 _top_trades(pool, TRADE_TOP, NEAR_EVEN_MAX), rosters_dirty)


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
                "delta, gain_cat, loss_cat, dollar_diff) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                [(run_id, kind, i, r.team, list(r.give), list(r.get), r.fill, r.drop, float(r.delta),
                  _category(r.gain_cat), _category(r.loss_cat), float(r.dollar_diff))
                 for kind, df in (("main", m.trades), ("near_even", m.near_even))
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
    """報告（C spec §5.3）。"""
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
    for title, df in (("交易建議", m.trades), (f"接近等值的交易（金額差 ≤ +${NEAR_EVEN_MAX:.0f}）", m.near_even)):
        lines += ["", f"## {title}", "", "| 對象 | 給出 | 收到 | 補入 | 丟掉 | ΔE | 改善最多 | 變差最多 | 金額差 |",
                  "|---|---|---|---|---|---|---|---|---|"]
        lines += [f"| {r.team} | {_names(r.give, names)} | {_names(r.get, names)} | {_names([r.fill], names) or '—'} | "
                  f"{_names([r.drop], names) or '—'} | {r.delta:+.3f} | {r.gain_cat} | {r.loss_cat} | {r.dollar_diff:+.1f} |"
                  for r in df.itertuples(index=False)] or ["| （沒有能提升的交易） | | | | | | | | |"]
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
