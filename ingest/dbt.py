import subprocess
import sys
from pathlib import Path

WAREHOUSE = Path(__file__).resolve().parent.parent / "warehouse"
DBT = Path(sys.executable).parent / "dbt"


def run_dbt(*args: str, target: str = "dev", capture: bool = False) -> subprocess.CompletedProcess:
    cmd = [str(DBT), *args, "--project-dir", str(WAREHOUSE), "--profiles-dir", str(WAREHOUSE), "--target", target]
    return subprocess.run(cmd, capture_output=capture, text=True)
