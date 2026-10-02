import subprocess
from collections.abc import Callable
from pathlib import Path

import psycopg
import typer
from alembic import command as alembic_command
from alembic.config import Config

from ingest import pipeline
from ingest.backup import backup_db
from ingest.config import load_settings
from ingest.dbt import run_dbt
from ingest.espn import EspnClient
from ingest.load import finish_run, start_run
from ingest.pipeline import RunStats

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
    """每日更新：賽程、summary、名單、傷病、新聞 → dbt → 備份。"""
    today = pipeline.today_et()
    code = _run("update", {"today": today.isoformat()}, lambda conn, client: pipeline.update(conn, client, today), backup=True)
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


def _run(command: str, args: dict, job: Callable[..., RunStats], backup: bool) -> int:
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
            finish_run(conn, run_id, status, stats.counts, stats.errors)
            conn.commit()
    _print_summary(status, stats)
    return 0 if status == "success" else 1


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
