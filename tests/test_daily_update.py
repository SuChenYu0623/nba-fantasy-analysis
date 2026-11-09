"""scripts/daily_update.sh 的通知行為。

腳本由自身位置推 ROOT，所以複製到 tmp 的 scripts/ 下，搭配假的 venv/bin/nba、docker、osascript。
腳本會把 PATH 覆寫成系統路徑，測試時只在複本裡把假 bin 目錄插到最前面，不改正式腳本。
"""
import os
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "daily_update.sh"


def _fake(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body)
    path.chmod(0o755)


def run_script(tmp_path: Path, sync_out: str, sync_code: int = 0, update_code: int = 0):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "venv" / "bin").mkdir(parents=True)
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    text = SCRIPT.read_text().replace(
        'export PATH="', f'export PATH="{fakebin}:', 1
    )
    script = tmp_path / "scripts" / "daily_update.sh"
    script.write_text(text)
    script.chmod(0o755)
    (tmp_path / "sync_out.txt").write_text(sync_out)
    _fake(
        tmp_path / "venv" / "bin" / "nba",
        f'case "$1" in\n  sync-rosters) cat "{tmp_path}/sync_out.txt"; exit {sync_code};;\n'
        f"  update) exit {update_code};;\nesac\n",
    )
    _fake(fakebin / "docker", "echo db\n")
    _fake(fakebin / "osascript", f'echo "$2" >> "{tmp_path}/notifications.txt"\n')
    proc = subprocess.run(
        [str(script)], capture_output=True, text=True, env={**os.environ, "HOME": str(tmp_path)}
    )
    notes = tmp_path / "notifications.txt"
    return proc.returncode, notes.read_text() if notes.exists() else ""


def test_score_failure_notifies_readable_message(tmp_path):
    code, notes = run_script(tmp_path, "unchanged\n比分抓取失敗：需要人工登入")
    assert code == 0
    assert "比分抓取失敗：需要人工登入" in notes
    assert "比分：" not in notes


def test_score_failure_with_cli_prefix_is_stripped(tmp_path):
    # nba sync-rosters 實際輸出為「比分：比分抓取失敗：…」
    code, notes = run_script(tmp_path, "committed\n比分：比分抓取失敗：對戰頁改版")
    assert code == 0
    assert 'display notification "比分抓取失敗：對戰頁改版"' in notes
    assert notes.count("display notification") == 1


def test_score_ok_does_not_notify(tmp_path):
    code, notes = run_script(tmp_path, "unchanged\n比分：ok")
    assert code == 0
    assert notes == ""


def test_score_skipped_does_not_notify(tmp_path):
    code, notes = run_script(tmp_path, "unchanged\n比分：略過（本週第一天）")
    assert code == 0
    assert notes == ""


def test_exit_code_follows_nba_update_only(tmp_path):
    code, notes = run_script(tmp_path, "unchanged\n比分抓取失敗：x", update_code=3)
    assert code == 3
    assert "比分抓取失敗：x" in notes
    assert "nba update 結束碼 3" in notes
