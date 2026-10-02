import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKUP_DIR = ROOT / "backups"
KEEP = 14


def prune(backup_dir: Path, keep: int) -> list[Path]:
    dumps = sorted(backup_dir.glob("nba_*.dump"))
    removed = dumps[:-keep] if len(dumps) > keep else []
    for path in removed:
        path.unlink()
    return removed


def backup_db(settings, backup_dir: Path = BACKUP_DIR, now: datetime | None = None) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    path = backup_dir / f"nba_{(now or datetime.now()):%Y%m%d_%H%M%S}.dump"
    cmd = ["docker", "compose", "exec", "-T", "db", "pg_dump", "-U", settings.pg_user, "-d", settings.pg_db, "-Fc"]
    try:
        with path.open("wb") as f:
            subprocess.run(cmd, stdout=f, check=True, cwd=ROOT)
    except subprocess.CalledProcessError:
        path.unlink(missing_ok=True)
        raise
    prune(backup_dir, KEEP)
    return path
