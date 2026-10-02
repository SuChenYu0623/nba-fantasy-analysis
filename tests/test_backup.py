import subprocess
from datetime import datetime
from types import SimpleNamespace

import pytest

import ingest.backup as backup
from ingest.backup import backup_db, prune

SETTINGS = SimpleNamespace(pg_user="nba", pg_db="nba")


def test_prune_keeps_newest(tmp_path):
    for day in range(1, 18):
        (tmp_path / f"nba_202610{day:02d}_030000.dump").write_bytes(b"x")
    (tmp_path / "notes.txt").write_text("keep me")

    removed = prune(tmp_path, keep=14)

    assert [p.name for p in removed] == [f"nba_202610{d:02d}_030000.dump" for d in (1, 2, 3)]
    remaining = sorted(p.name for p in tmp_path.glob("nba_*.dump"))
    assert remaining[0] == "nba_20261004_030000.dump"
    assert len(remaining) == 14
    assert (tmp_path / "notes.txt").exists()


def test_backup_db_success_names_file_and_prunes(tmp_path, monkeypatch):
    for day in range(1, 15):
        (tmp_path / f"nba_202609{day:02d}_030000.dump").write_bytes(b"x")

    def fake_run(cmd, stdout, check, cwd):
        stdout.write(b"dump")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(backup.subprocess, "run", fake_run)
    path = backup_db(SETTINGS, tmp_path, now=datetime(2026, 10, 2, 3, 4, 5))

    assert path.name == "nba_20261002_030405.dump"
    assert path.read_bytes() == b"dump"
    dumps = sorted(tmp_path.glob("nba_*.dump"))
    assert len(dumps) == 14
    assert path in dumps
    assert not (tmp_path / "nba_20260901_030000.dump").exists()


def test_backup_db_failure_removes_partial_file(tmp_path, monkeypatch):
    def fake_run(cmd, stdout, check, cwd):
        stdout.write(b"partial")
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(backup.subprocess, "run", fake_run)
    with pytest.raises(subprocess.CalledProcessError):
        backup_db(SETTINGS, tmp_path, now=datetime(2026, 10, 2, 3, 4, 5))

    assert list(tmp_path.glob("nba_*.dump")) == []
