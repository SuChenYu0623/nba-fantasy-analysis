from datetime import datetime

from ingest.backup import prune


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
