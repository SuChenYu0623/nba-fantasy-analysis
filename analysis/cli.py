import json
from datetime import date
from pathlib import Path

import typer

from analysis import data as wh
from analysis.adjustments import AdjustmentError, load_adjustments
from analysis.backtest import SEEDS, run_backtest
from analysis.db import connect
from analysis.projection import TRAIN_SEASONS, ProjectionParams, project
from analysis.review import current_players, missing_bios, review_list
from analysis.store import params_hash, read_projection, write_projection, write_values
from analysis.valuation import check_dollars, value_players, weekly_variance

ROOT = Path(__file__).resolve().parent.parent
PARAMS_PATH = ROOT / "projections" / "params.json"
ADJUSTMENTS_PATH = ROOT / "projections" / "adjustments.csv"
MISSING_BIO_LINES = 30
BACKTEST_DIR = ROOT / "docs" / "backtests"
REPORTS_DIR = ROOT / "reports"

app = typer.Typer(no_args_is_help=True, help="NBA fantasy 分析引擎：季前初始分數")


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


@app.command("review-list")
def review_list_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """列出需要人工檢查上場時間的球員。"""
    with connect() as conn:
        out = review_list(wh.load_games(conn), wh.load_players(conn), season)
    typer.echo(out.to_string(index=False) if len(out) else "（沒有需要檢查的球員）")


@app.command("project")
def project_cmd(season: int = typer.Option(..., help="目標季（結束年份）")) -> None:
    """用 params.json ＋ adjustments.csv 算預測，寫入 projection.player_projection。"""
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
        everyone = project(games, bios, openers[season], season, params, adjustments)
        proj = current_players(everyone, players, adjustments, season)
        write_projection(conn, season, proj, params_hash(PARAMS_PATH, ADJUSTMENTS_PATH))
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
    """算分數、排名、拍賣金額，寫入 projection.player_value 並輸出 reports/values_{season}.md。"""
    try:
        _, method = load_params(PARAMS_PATH)
    except (FileNotFoundError, ValueError) as exc:
        _fail(str(exc))
    with connect() as conn:
        proj = read_projection(conn, season)
        if proj.empty:
            _fail(f"season {season} 沒有預測，請先執行 nba-analysis project --season {season}")
        week_counts = wh.load_week_counts(conn)
        _require_season(week_counts, season, "fantasy weeks")
        weeks = wh.load_player_weeks(conn)
        window = weeks[(weeks["season"] >= season - TRAIN_SEASONS) & (weeks["season"] < season)]
        tau2 = weekly_variance(window) if method == "g" else None
        values = value_players(proj, week_counts[season], method, tau2)
        try:
            check_dollars(values)
        except ValueError as exc:
            _fail(f"dollar check failed, nothing written: {exc}")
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
