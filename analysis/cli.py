import json
from datetime import date, datetime, timezone
from pathlib import Path

import typer

from analysis import data as wh
from analysis import inseason, moves, replacement, weekly
from analysis.adjustments import AdjustmentError, load_adjustments
from analysis.backtest import SEEDS, run_backtest
from analysis.backtest_inseason import run_backtest_inseason
from analysis.backtest_matchup import run_backtest_matchup
from analysis.backtest_moves import run_backtest_moves
from analysis.db import connect
from analysis.inseason import today_et
from analysis.inseason_adjustments import InseasonAdjustmentError
from analysis.projection import TRAIN_SEASONS, ProjectionParams, project_with_prior
from analysis.review import current_players, missing_bios, review_list
from analysis.store import params_hash, read_prior, read_projection, write_prior, write_projection, write_values
from analysis.valuation import add_per_game, check_dollars, load_replacement_delta, value_players, weekly_variance

ROOT = Path(__file__).resolve().parent.parent
PARAMS_PATH = ROOT / "projections" / "params.json"
ADJUSTMENTS_PATH = ROOT / "projections" / "adjustments.csv"
INSEASON_ADJUSTMENTS_PATH = ROOT / "projections" / "inseason_adjustments.csv"
MISSING_BIO_LINES = 30
BACKTEST_DIR = ROOT / "docs" / "backtests"
REPORTS_DIR = ROOT / "reports"
ROSTERS_PATH = ROOT / "league" / "rosters.csv"
LEAGUE_PATH = ROOT / "league" / "league.json"
WEEKS_PATH = ROOT / "league" / "weeks.csv"
SCHEDULE_PATH = ROOT / "league" / "schedule.csv"

app = typer.Typer(no_args_is_help=True, help="NBA fantasy 分析引擎：季前初始分數與季中更新")


def load_params(path: Path) -> tuple[ProjectionParams, str]:
    if not path.exists():
        raise FileNotFoundError(f"{path} 不存在，請先執行 nba-analysis backtest")
    try:
        raw = json.loads(path.read_text())
        return ProjectionParams(**raw["projection"]), raw["valuation"]["method"]
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f"params.json is invalid: {type(exc).__name__}: {exc}") from exc


def _fail(message: str) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(1)


def _require_season(table: dict, season: int, what: str) -> None:
    if season not in table:
        _fail(f"season {season} has no {what}; run nba backfill and add fantasy_weeks seed rows")


@app.command()
def backtest(seeds: int = typer.Option(SEEDS, help="每個順位的配對種子數")) -> None:
    """跑兩層回測，寫 docs/backtests/ 報告與 projections/params.json。"""
    with connect() as conn:
        params = run_backtest(conn, BACKTEST_DIR, PARAMS_PATH, date.today(), seeds)
    typer.echo(json.dumps(params, indent=2, ensure_ascii=False))


@app.command("backtest-inseason")
def backtest_inseason_cmd() -> None:
    """季中更新回測：寫 docs/backtests/ 報告；同時優於兩個基準時才更新 params.json 的 inseason 區塊。"""
    if not PARAMS_PATH.exists():
        _fail(f"{PARAMS_PATH} 不存在，請先執行 nba-analysis backtest")
    with connect() as conn:
        block, passed, report = run_backtest_inseason(conn, BACKTEST_DIR, PARAMS_PATH, date.today())
    typer.echo(json.dumps(block, indent=2, ensure_ascii=False))
    if not passed:
        _fail(f"季中更新未同時優於「只用季前」與「只用本季」，params.json 未更新；見 {report}")
    typer.echo(f"params.json 已更新 inseason 區塊；報告 → {report}")


@app.command("backtest-moves")
def backtest_moves_cmd() -> None:
    """勝率模型校準：隨機聯盟 × 歷史逐週資料選波動倍數 k，報告寫到 docs/backtests/；通過時更新 params.json 的 moves 區塊。"""
    if not PARAMS_PATH.exists():
        _fail(f"{PARAMS_PATH} 不存在，請先執行 nba-analysis backtest")
    with connect() as conn:
        summary, passed, report = run_backtest_moves(conn, BACKTEST_DIR, PARAMS_PATH, date.today())
    typer.echo(json.dumps(summary, indent=2, ensure_ascii=False))
    if not passed:
        _fail(f"勝率校準明顯偏差；params.json 未更新；見 {report}")
    typer.echo(f"params.json 已更新 moves 區塊（variance_scale = {summary['variance_scale']}）；報告 → {report}")


@app.command("backtest-matchup")
def backtest_matchup_cmd() -> None:
    """每週對戰勝率校準：隨機聯盟 × 歷史逐日資料，於週初與第 4 天開始前選波動倍數 k，再於每一天開始前檢查本週勝率並選放寬係數 a，
    報告寫到 docs/backtests/；類別層級與本週勝率都通過時更新 params.json 的 matchup 區塊。"""
    if not PARAMS_PATH.exists():
        _fail(f"{PARAMS_PATH} 不存在，請先執行 nba-analysis backtest")
    with connect() as conn:
        summary, passed, report = run_backtest_matchup(conn, BACKTEST_DIR, PARAMS_PATH, date.today())
    typer.echo(json.dumps(summary, indent=2, ensure_ascii=False))
    if not summary["category_passed"]:
        _fail(f"對戰勝率校準明顯偏差；params.json 未更新；見 {report}")
    if not passed:
        _fail(f"類別勝率通過，但本週勝率明顯偏差（k = {summary['variance_scale']}，a = {summary['week_spread']}）；"
              f"params.json 未更新，請決定下一步；見 {report}")
    typer.echo(f"params.json 已更新 matchup 區塊（variance_scale = {summary['variance_scale']}，"
               f"week_spread = {summary['week_spread']}）；報告 → {report}")


@app.command("calibrate-replacement")
def calibrate_replacement_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """拍賣金額的同級區間 δ：模擬聯盟中換一名球員，本週勝率平均變化達 1% 的分數差；報告寫到 docs/backtests/，
    並把 valuation.replacement_delta 寫入 params.json（其他區塊保留）。需要 matchup 區塊與該季預測。"""
    with connect() as conn:
        try:
            cal, band, report = replacement.run(conn, season, PARAMS_PATH, BACKTEST_DIR, date.today())
        except (FileNotFoundError, ValueError) as exc:
            _fail(str(exc))
    if not cal.monotonic:
        typer.echo("注意：各組平均 |ΔW| 沒有隨 |Δ| 遞增，見報告")
    typer.echo(f"params.json 已更新 valuation.replacement_delta = {cal.delta:.4f}"
               f"（金額 > $1：第 1–{band['above']} 名；$1：第 {band['above'] + 1}–{band['band_last']} 名）；報告 → {report}")
    typer.echo(f"接著執行 nba-analysis value --season {season}")


@app.command("review-list")
def review_list_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """列出需要人工檢查上場時間的球員。"""
    with connect() as conn:
        out = review_list(wh.load_games(conn), wh.load_players(conn), season)
    typer.echo(out.to_string(index=False) if len(out) else "（沒有需要檢查的球員）")


@app.command("project")
def project_cmd(season: int = typer.Option(..., help="目標季（結束年份）"),
                force_prior: bool = typer.Option(False, "--force-prior", help="開季後仍覆寫凍結的季前 prior")) -> None:
    """用 params.json ＋ adjustments.csv 算預測，寫入 projection.player_projection 與 player_prior（開季後 prior 凍結）。"""
    try:
        params, _ = load_params(PARAMS_PATH)
    except (FileNotFoundError, ValueError) as exc:
        _fail(str(exc))
    with connect() as conn:
        games, players = wh.load_games(conn), wh.load_players(conn)
        try:
            adjustments = load_adjustments(ADJUSTMENTS_PATH, set(players["player_id"]))
        except AdjustmentError as exc:
            _fail(str(exc))
        openers, bios = wh.load_openers(conn), wh.load_bios(conn)
        _require_season(openers, season, "regular-season schedule")
        frozen = not force_prior and today_et() >= openers[season] and not read_prior(conn, season).empty
        everyone, prior = project_with_prior(games, bios, openers[season], season, params, adjustments)
        proj = current_players(everyone, players, adjustments, season)
        phash = params_hash(PARAMS_PATH, ADJUSTMENTS_PATH)
        write_projection(conn, season, proj, phash)
        if not frozen:
            write_prior(conn, season, prior, phash)
    if frozen:
        typer.echo(f"player_prior for season {season} is frozen since {openers[season]}; kept (use --force-prior to overwrite)")
    typer.echo(f"projected {len(proj)} players for season {season} ({int(proj['adjusted'].sum())} adjusted)")
    typer.echo(f"excluded {len(everyone) - len(proj)} players not on a current roster or in adjustments")
    if params.age_adjust:
        missing = missing_bios(proj, bios, players)
        if len(missing):
            typer.echo(f"{len(missing)} players have no birth_date, age adjustment skipped:")
            for row in missing.head(MISSING_BIO_LINES).itertuples(index=False):
                typer.echo(f"  {row.player_id}  {row.display_name}")
            if len(missing) > MISSING_BIO_LINES:
                typer.echo(f"  ...{len(missing) - MISSING_BIO_LINES} more")


@app.command()
def value(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """算分數、整季排名、每場排名、拍賣金額，寫入 projection.player_value 並輸出 reports/values_{season}.md。"""
    try:
        _, method = load_params(PARAMS_PATH)
        delta = load_replacement_delta(PARAMS_PATH)
    except (FileNotFoundError, ValueError) as exc:
        _fail(str(exc))
    if delta is None:
        _fail(f"params.json 沒有 valuation.replacement_delta，請先執行 nba-analysis calibrate-replacement --season {season}")
    with connect() as conn:
        proj = read_projection(conn, season)
        if proj.empty:
            _fail(f"season {season} 沒有預測，請先執行 nba-analysis project --season {season}")
        week_counts = wh.load_week_counts(conn)
        _require_season(week_counts, season, "fantasy weeks")
        weeks = wh.load_player_weeks(conn)
        window = weeks[(weeks["season"] >= season - TRAIN_SEASONS) & (weeks["season"] < season)]
        tau2 = weekly_variance(window) if method == "g" else None
        values = value_players(proj, week_counts[season], method, tau2, replacement_delta=delta)
        try:
            check_dollars(values)
        except ValueError as exc:
            _fail(f"dollar check failed, nothing written: {exc}")
        values = add_per_game(values, proj, week_counts[season], method, tau2)
        write_values(conn, season, values, params_hash(PARAMS_PATH, ADJUSTMENTS_PATH))
        names = wh.load_players(conn).set_index("player_id")["display_name"]
    REPORTS_DIR.mkdir(exist_ok=True)
    table = values.assign(name=values["player_id"].map(names), dollars=values["dollars"].round().astype(int))
    cols = ["rank", "name", "player_id", "dollars", "total", "fg_pct", "ft_pct", "tpm", "tp_pct", "pts", "reb", "ast", "stl", "blk", "tov", "dd"]
    lines = [f"# {season} 季價值（method = {method}）", "", "| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for row in table[cols].itertuples(index=False):
        lines.append("| " + " | ".join(f"{v:.2f}" if isinstance(v, float) else str(v) for v in row) + " |")
    out = REPORTS_DIR / f"values_{season}.md"
    out.write_text("\n".join(lines) + "\n")
    typer.echo(f"valued {len(values)} players ({int((values['dollars'] >= 1).sum())} at >= $1) → {out}")


@app.command("inseason")
def inseason_cmd(season: int = typer.Option(..., help="目標季（結束年份）"),
                 as_of: str | None = typer.Option(None, "--as-of", help="YYYY-MM-DD；預設今天（美東）")) -> None:
    """產生季中快照：剩餘賽季預測與估值，寫入 projection.inseason_projection／inseason_value。"""
    try:
        day = datetime.strptime(as_of, "%Y-%m-%d").date() if as_of else today_et()
    except ValueError:
        _fail(f"--as-of must be YYYY-MM-DD, got {as_of!r}")
    with connect() as conn:
        try:
            result = inseason.run(conn, season, day, PARAMS_PATH, INSEASON_ADJUSTMENTS_PATH)
        except (InseasonAdjustmentError, FileNotFoundError, ValueError) as exc:
            _fail(str(exc))
    typer.echo(result.message)


@app.command("moves")
def moves_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """依聯盟名單產出 12 隊的 waiver 與交易建議：每隊新增一組到 projection.moves_*、覆寫 league.roster，並寫我隊的 reports/moves_YYYY-MM-DD.md。"""
    with connect() as conn:
        try:
            result = moves.run(conn, season, PARAMS_PATH, ROSTERS_PATH, LEAGUE_PATH)
        except (FileNotFoundError, ValueError) as exc:
            _fail(str(exc))
        if not result.written:
            _fail(result.message)
        names = wh.load_players(conn).set_index("player_id")["display_name"]
    run_date = today_et()
    REPORTS_DIR.mkdir(exist_ok=True)
    out = REPORTS_DIR / f"moves_{run_date}.md"
    out.write_text(moves.render_report(result.moves, names, run_date))
    typer.echo(result.message)
    typer.echo(f"每週預期勝類數 {result.moves.expected_wins:.2f}（{result.moves.state.source}）→ {out}")


@app.command("matchup")
def matchup_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """本週對戰：12 隊的類別勝率、每日先發與 streaming 新增一組到 projection.matchup_*、覆寫 league.roster，並印出我隊摘要。"""
    with connect() as conn:
        try:
            result = weekly.run(conn, season, today_et(), datetime.now(timezone.utc), PARAMS_PATH, ROSTERS_PATH,
                                LEAGUE_PATH, WEEKS_PATH, SCHEDULE_PATH, INSEASON_ADJUSTMENTS_PATH)
        except (FileNotFoundError, ValueError) as exc:
            _fail(str(exc))
        if not result.written:
            _fail(result.message)
        names = wh.load_players(conn).set_index("player_id")["display_name"]
    typer.echo(weekly.render_summary(result.matchup, names))
    typer.echo(result.message)
