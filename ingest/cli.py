import subprocess
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg
import typer
from alembic import command as alembic_command
from alembic.config import Config

from analysis import inseason as analysis_inseason
from analysis import moves as analysis_moves
from analysis import weekly as analysis_weekly
from analysis.cli import (INSEASON_ADJUSTMENTS_PATH, LEAGUE_PATH, PARAMS_PATH, ROOT, ROSTERS_PATH,
                          SCHEDULE_PATH, WEEKS_PATH)
from ingest import pipeline
from ingest.backup import backup_db
from ingest.config import load_settings
from ingest.dbt import run_dbt
from ingest.espn import EspnClient
from ingest.load import finish_run, start_run
from ingest.pipeline import ET, RunStats
from ingest.yahoo_matchup import prev_day_states, score_plan, sync_score
from ingest.yahoo_rosters import RosterSyncError, YahooFetch, fetch_rosters, interactive_login, sync

ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"

app = typer.Typer(no_args_is_help=True, help="NBA fantasy 資料倉儲")
db_app = typer.Typer(help="資料庫 migration")
app.add_typer(db_app, name="db")


@db_app.command("up")
def db_up() -> None:
    """執行 alembic upgrade head。"""
    alembic_command.upgrade(Config(str(ALEMBIC_INI)), "head")


@app.command()
def backfill(season: int = typer.Option(..., help="結束年份，例如 2026 代表 2025-26 季")) -> None:
    """回填整季：逐日賽程 → 已完賽比賽 summary → dbt。可中斷後接續執行。"""
    code = _run("backfill", {"season": season}, lambda conn, client: pipeline.backfill(conn, client, season), backup=False)
    raise typer.Exit(code)


@app.command()
def update() -> None:
    """每日更新：賽程、summary、名單、傷病、新聞 → dbt → 季中快照 → waiver 與交易建議 → 每週對戰 → 備份。"""
    today = pipeline.today_et()
    code = _run("update", {"today": today.isoformat()}, lambda conn, client: pipeline.update(conn, client, today),
                backup=True, after_dbt=lambda conn, stats: _after_dbt(conn, stats, today))
    raise typer.Exit(code)


@app.command("fetch-bios")
def fetch_bios() -> None:
    """補抓出現在 box score 但沒有出生日期的球員（ESPN core API）→ dbt。"""
    code = _run("fetch-bios", {}, lambda conn, client: pipeline.fetch_bios(conn, client), backup=False)
    raise typer.Exit(code)


@app.command()
def backup() -> None:
    """pg_dump 到 backups/，保留最近 14 份。"""
    typer.echo(backup_db(load_settings()))


@app.command("sync-rosters")
def sync_rosters(
    login: bool = typer.Option(False, "--login", help="以有畫面的視窗開啟登入頁，等使用者登入完成後存下 session"),
) -> None:
    """從 Yahoo 抓聯盟名單，更新 league/rosters.csv 並自動 commit。"""
    settings = load_settings()
    if not settings.yahoo_rosters_url:
        typer.echo(".env 缺 YAHOO_ROSTERS_URL")
        raise typer.Exit(1)
    if login:
        try:
            interactive_login(settings)
        except RosterSyncError as exc:
            typer.echo(str(exc))
            raise typer.Exit(1)
        raise typer.Exit(0)
    now = datetime.now(ET)
    try:
        plan = score_plan(now, ROOT)
    except (OSError, KeyError, ValueError):
        plan = None  # 設定檔有問題：不開對戰頁，sync_score 會把原因記成比分失敗
    espn = EspnClient(settings.espn_base_url, core_base_url=settings.espn_core_base_url)
    # as_of - 1 的比賽狀態要在抓 Yahoo 之前查；失敗只算比分失敗，不擋名單
    prev_states, pre_error = prev_day_states(espn, now) if plan else (None, None)
    fetched: list[YahooFetch] = []

    def fetch(s):
        week = plan.week.week if plan and not pre_error else None
        fetched.append(fetch_rosters(s, week, plan.my_team if plan else ""))
        return fetched[0]

    with psycopg.connect(settings.dsn()) as conn:
        res = sync(conn, settings, ROOT, fetch)
        # 先印名單結果：sync_score 若意外拋例外，每日排程通知用的第一行也不會不見
        typer.echo(res.result if res.status == "success" else "\n".join(res.errors))
        # 名單與比分各自成敗：名單頁整個失敗時，比分失敗原因沿用名單頁的錯誤
        page = fetched[0].matchup if fetched else None
        page_error = pre_error or (fetched[0].matchup_error if fetched else res.errors[0].splitlines()[0])
        try:
            message = sync_score(conn, page, page_error, prev_states, espn, ROOT, now).message
        except Exception as exc:  # sync_score 已把這次記成 failed；退出碼只看名單，不讓排程誤報名單失敗
            message = f"比分抓取失敗：{(repr(exc).splitlines() or [''])[0]}"
    typer.echo(f"比分：{message}")
    raise typer.Exit(0 if res.status == "success" else 1)


def _run(command: str, args: dict, job: Callable[..., RunStats], backup: bool,
         after_dbt: Callable[[psycopg.Connection, RunStats], bool] | None = None) -> int:
    settings = load_settings()
    with psycopg.connect(settings.dsn()) as conn:
        run_id = start_run(conn, command, args)
        conn.commit()
        stats = RunStats()
        status = "failed"
        try:
            stats = job(conn, EspnClient(settings.espn_base_url, core_base_url=settings.espn_core_base_url))
            status = "partial" if stats.errors else "success"
            if _dbt_failed("seed", stats) or _dbt_failed("run", stats):
                status = "failed"
            else:
                if _dbt_failed("test", stats):
                    status = "failed"
                elif after_dbt is not None and after_dbt(conn, stats) and status == "success":
                    status = "partial"
                if backup:
                    try:
                        backup_db(settings)
                    except subprocess.CalledProcessError as exc:
                        stats.errors.append({"table": "backup", "key": None, "url": None, "error": str(exc)})
                        status = "failed"
        except BaseException as exc:
            status = "failed"
            stats.errors.append({"table": "exception", "key": None, "url": None, "error": repr(exc)})
            raise
        finally:
            conn.rollback()
            finish_run(conn, run_id, status, stats.counts, stats.errors, stats.notes)
            conn.commit()
    _print_summary(status, stats)
    return 0 if status == "success" else 1


def _after_dbt(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """dbt 後依序產生季中快照、waiver／交易建議與每週對戰，各步各自隔離錯誤；前一步略過或失敗仍會執行後面的步驟
    （web spec 2026-10-03-inseason-moves-web-design §3.2、D spec 2026-10-04-weekly-matchup-design §5.2）。回傳是否有任一步失敗。"""
    inseason_failed = _update_inseason(conn, stats, today)
    moves_failed = _update_moves(conn, stats, today)
    matchup_failed = _update_matchup(conn, stats, today)
    return inseason_failed or moves_failed or matchup_failed


def _update_inseason(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """dbt 後產生季中快照（analysis spec 2026-10-03-inseason-update-design §8）。回傳是否失敗；失敗不阻擋備份。"""
    try:
        result = analysis_inseason.run(conn, analysis_inseason.season_of(today), today, PARAMS_PATH, INSEASON_ADJUSTMENTS_PATH)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        stats.errors.append({"table": "inseason", "key": today.isoformat(), "url": None, "error": repr(exc)})
        return True
    typer.echo(f"inseason: {result.message}")
    stats.notes["inseason"] = result.message
    if result.written:
        stats.counts["inseason_projection"] = result.players
    return False


def _update_moves(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """重算 12 隊的 waiver 與交易建議並寫入 projection.moves_* 與 league.roster（不產 markdown 報告）。回傳是否失敗；失敗不阻擋備份。"""
    try:
        result = analysis_moves.run(conn, analysis_inseason.season_of(today), PARAMS_PATH, ROSTERS_PATH, LEAGUE_PATH)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        stats.errors.append({"table": "moves", "key": today.isoformat(), "url": None, "error": repr(exc)})
        return True
    typer.echo(f"moves: {result.message}")
    stats.notes["moves"] = result.message
    if result.written:
        stats.counts["moves_run"] = result.runs
    return False


def _update_matchup(conn: psycopg.Connection, stats: RunStats, today: date) -> bool:
    """重算本週 12 隊的對戰、先發與 streaming 並寫入 projection.matchup_* 與 league.roster（不印摘要）。回傳是否失敗；失敗不阻擋備份。"""
    try:
        result = analysis_weekly.run(conn, analysis_inseason.season_of(today), today, datetime.now(timezone.utc),
                                     PARAMS_PATH, ROSTERS_PATH, LEAGUE_PATH, WEEKS_PATH, SCHEDULE_PATH,
                                     INSEASON_ADJUSTMENTS_PATH)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        stats.errors.append({"table": "matchup", "key": today.isoformat(), "url": None, "error": repr(exc)})
        return True
    typer.echo(f"matchup: {result.message}")
    stats.notes["matchup"] = result.message
    if result.written:
        stats.counts["matchup_run"] = 1
    return False


def _dbt_failed(step: str, stats: RunStats) -> bool:
    code = run_dbt(step).returncode
    if code != 0:
        stats.errors.append({"table": "dbt", "key": step, "url": None, "error": f"dbt {step} exited {code}"})
    return code != 0


def _print_summary(status: str, stats: RunStats) -> None:
    typer.echo(f"status: {status}")
    for table, n in sorted(stats.counts.items()):
        typer.echo(f"  {table}: +{n}")
    if stats.errors:
        typer.echo(f"errors ({len(stats.errors)}):")
        for err in stats.errors[:20]:
            typer.echo(f"  [{err['table']}] {err['error']}")
        if len(stats.errors) > 20:
            typer.echo(f"  ... 其餘 {len(stats.errors) - 20} 筆見 raw.ingest_run.errors")
