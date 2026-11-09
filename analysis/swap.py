"""換人試算（spec docs/superpowers/specs/2026-10-26-swap-simulator-design.md §3、§5）：指定一隊「丟掉 drop」，
對每位本週還有可上場場次的自由球員試算簽入後的本週勝率 W、預期勝類數 E 與各類勝率。
以該季最新一次 matchup 執行為基準：週次、as_of、open_from、對手、參數、預測快照日、傷停復出日、Yahoo 比分（依存下的
score_run_id）取那次存下的值；名單（league.roster）、逐場數據、球員所屬球隊讀當下資料。
該隊或其對手在那次執行不出建議（unavailable）時不試算。只讀資料庫，不寫入。"""
from dataclasses import dataclass, replace
from datetime import date, timedelta

import numpy as np
import pandas as pd

from analysis.categories import STAT_COLUMNS
from analysis.calendar import LeagueWeek
from analysis.league import LeagueError, read_league
from analysis.lineup import by_value
from analysis.store import read_projection, read_snapshot, read_values
from analysis.weekly import (Totals, WeekInputs, _base_day, _candidates, _totals, category_probs, load_inputs, load_locked_slots,
                             objective, recommend)


class SwapNotFound(LookupError):
    """找不到試算的基準：沒有 matchup 執行、舊執行、預測快照、league.roster 名單、隊伍或對手。"""


class SwapUnavailable(SwapNotFound):
    """那次 matchup 執行對該隊或其對手不出建議（例如找不到 Yahoo 比分），訊息為當時存下的原因。"""


class SwapInvalid(ValueError):
    """drop 不是該隊的非 IL 球員。"""


@dataclass(frozen=True)
class SwapOption:
    add: str
    add_games: int                   # as_of 之後可上場的場次
    win_prob: float                  # 換人後本週勝率 W
    expected_wins: float             # 換人後預期勝類數 E
    win_probs: tuple[float, ...]     # 換人後各類勝率，依 CATEGORIES


@dataclass(frozen=True)
class SwapResult:
    season: int
    week: int
    week_start: date
    week_end: date
    as_of: date
    team: str
    opponent: str
    drop: str
    win_prob: float                  # 基準（不換人）的本週勝率，與對戰頁同口徑
    expected_wins: float
    win_probs: tuple[float, ...]
    options: list[SwapOption]        # 依 (win_prob, expected_wins) 由大到小


def swapped_plan(inp: WeekInputs, ids: list[str], base: dict[date, dict[str, str]], theirs: Totals, drop: str,
                 add: str, team: str) -> dict[date, dict[str, str]]:
    """丟 drop、簽 add 後的建議陣容（spec §3.2、§3.3）：as_of 當天以前（含當天）沿用 base；as_of 隔天起先以新名單依價值排，
    再交給 recommend（以 team 的視角）重排。簽入的人因此從 as_of + 1 才上場，被丟的人 as_of 當天照算。
    base 應為舊名單的建議陣容：open_from ＝ as_of（當天未鎖定）時，as_of 當天因此是舊名單重排後的結果。"""
    new_ids = [p for p in ids if p != drop] + [add]
    start = {d: slots if d <= inp.as_of else by_value(_candidates(inp, new_ids, d), inp.rank, inp.eligibility)
             for d, slots in base.items()}
    return recommend(replace(inp, open_from=max(inp.open_from, inp.as_of + timedelta(days=1))),
                     new_ids, start, theirs, team)[0]


def _probs(inp: WeekInputs, plan: dict[date, dict[str, str]], theirs: Totals,
           team: str) -> tuple[float, float, tuple[float, ...]]:
    mine = _totals(inp, plan, team)
    w, e = objective(inp, mine, theirs)
    return w, e, tuple(float(p) for p in category_probs(inp, mine, theirs))


def _latest_run(conn, season: int | None) -> tuple:
    if season is None:
        season = conn.execute("SELECT max(season) FROM projection.matchup_run").fetchone()[0]
        if season is None:
            raise SwapNotFound("no matchup run found; run nba-analysis matchup")
    row = conn.execute(
        "SELECT id, season, week, week_start, week_end, as_of, my_team, variance_scale, week_spread, method, "
        "projection_as_of, open_from FROM projection.matchup_run WHERE season = %s ORDER BY run_at DESC, id DESC LIMIT 1",
        (season,),
    ).fetchone()
    if row is None:
        raise SwapNotFound(f"no matchup for season {season}; run nba-analysis matchup --season {season}")
    return row


def _stored_scores(conn, score_run_id: int, teams: tuple[str, ...]) -> dict[str, np.ndarray]:
    """那次 matchup 用的 Yahoo 比分（依 score_run_id，不取最新一次）：隊 → STAT_COLUMNS 向量。"""
    rows = conn.execute(f"SELECT team, {', '.join(STAT_COLUMNS)} FROM raw.yahoo_matchup_score "
                        "WHERE run_id = %s AND team = ANY(%s)", (score_run_id, list(teams))).fetchall()
    scores = {r[0]: np.array(r[1:], dtype=float) for r in rows}
    if set(scores) != set(teams):
        raise SwapNotFound(f"yahoo score run {score_run_id} is missing rows for {sorted(set(teams) - set(scores))}")
    return scores


def swap_options(conn, drop: str, team: str | None = None, season: int | None = None) -> SwapResult:
    """以該季（省略時為最新季）最新一次 matchup 執行為基準，試算 team（省略時為那次執行的我隊）丟掉 drop 後簽入各自由球員的結果。"""
    (run_id, season, week_num, week_start, week_end, as_of, my_team, variance_scale, week_spread, method,
     projection_as_of, open_from) = _latest_run(conn, season)
    open_from = as_of + timedelta(days=1) if open_from is None else open_from  # 舊執行沒存 open_from：當時 as_of 一律鎖定
    if week_spread is None:
        raise SwapNotFound(f"matchup run {run_id} has no swap inputs; run nba-analysis matchup --season {season}")
    stored = {t: (o, sid, why) for t, o, sid, why in conn.execute(
        "SELECT team, opponent, score_run_id, unavailable_reason FROM projection.matchup_team WHERE run_id = %s",
        (run_id,)).fetchall()}
    opponents = {t: o for t, (o, _, _) in stored.items() if o is not None}
    out = conn.execute("SELECT player_id, return_date FROM projection.matchup_out WHERE run_id = %s", (run_id,)).fetchall()
    adjustments = pd.DataFrame({"return_date": pd.Series([d for _, d in out], index=[p for p, _ in out], dtype=object)})
    adjustments.index.name = "player_id"
    if projection_as_of is not None:
        proj, values = read_snapshot(conn, season, projection_as_of)
        if proj.empty:
            raise SwapNotFound(f"projection snapshot {projection_as_of} of matchup run {run_id} is gone; "
                               f"run nba-analysis matchup --season {season}")
    else:
        proj, values = read_projection(conn, season), read_values(conn, season, method)
    try:
        league = read_league(conn)
    except LeagueError as exc:
        raise SwapNotFound(str(exc)) from exc
    team = team or my_team
    if team not in league.active():
        raise SwapNotFound(f"team {team} not found")
    opponent = opponents.get(team)
    if opponent is None or opponent not in league.active():
        raise SwapNotFound(f"team {team} has no opponent in week {week_num}")
    for t in (team, opponent):
        if stored.get(t, (None, None, None))[2] is not None:
            raise SwapUnavailable(stored[t][2])
    score_run_id = stored[team][1]  # weekly.run 對同一場的兩隊寫同一個 score_run_id
    scores = _stored_scores(conn, score_run_id, (team, opponent)) if score_run_id is not None else {}
    locked_slots = load_locked_slots(conn, league, as_of, open_from)  # 與 weekly.run 相同的判斷；條件不成立時由價值排
    week = LeagueWeek(season, week_num, week_start, week_end, False)  # playoff 不影響計算
    inp = load_inputs(conn, season, week, as_of, league, opponents, proj, values, adjustments, variance_scale,
                      week_spread, open_from=open_from, my_team=my_team, scores=scores, locked_slots=locked_slots)
    ids = inp.teams[team]
    if drop not in ids:
        raise SwapInvalid(f"{drop} is not an active (non-IL) player of team {team}")

    # 基準與 weekly.compute / team_week 相同：雙方先依價值排，我方再以 recommend 排 open_from 起
    base, theirs_plan = ({d: _base_day(inp, t, inp.teams[t], d) for d in inp.days} for t in (team, opponent))
    theirs = _totals(inp, theirs_plan, opponent)
    plan = recommend(inp, ids, base, theirs, team)[0]
    w, e, probs = _probs(inp, plan, theirs, team)

    future = [d for d in inp.days if d > as_of]  # 簽入的人從 as_of 隔天才上場
    options = []
    for f in inp.free_agents:
        if f not in inp.per_game:
            continue
        games = sum(f in inp.scheduled.get(d, ()) and inp.available(f, d) for d in future)
        if games:
            options.append(SwapOption(f, games, *_probs(inp, swapped_plan(inp, ids, plan, theirs, drop, f, team),
                                                        theirs, team)))
    options.sort(key=lambda o: (o.win_prob, o.expected_wins), reverse=True)
    return SwapResult(season, week_num, week_start, week_end, as_of, team, opponent, drop, w, e, probs, options)
