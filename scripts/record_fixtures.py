"""錄製測試用 ESPN 回傳到 tests/fixtures/（真實資料，只供測試使用）。"""
import json
from datetime import datetime
from pathlib import Path

from ingest.config import load_settings
from ingest.espn import EspnClient

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
SCOREBOARD_DATES = [
    "20251005",  # preseason
    "20251114",  # NBA Cup - Group Play
    "20251209",  # NBA Cup - Quarterfinals
    "20251216",  # NBA Cup Championship
    "20260215",  # All-Star
    "20260315",  # regular season；含 UTAH @ SAC 2026-03-16T02:00Z
    "20260414",  # play-in
    "20260418",  # playoffs
]
SUMMARY_EVENTS = [
    "401810831",  # MIN @ OKC 2026-03-15
    "401810837",  # UTAH @ SAC 2026-03-15（UTC 已跨日）
    "401809839",  # NBA Cup Championship 2025-12-16
]


def write(name: str, payload: dict) -> None:
    (FIXTURES / name).write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    print(f"wrote {name}")


def main() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    client = EspnClient(load_settings().espn_base_url)
    for d in SCOREBOARD_DATES:
        write(f"scoreboard_{d}.json", client.scoreboard(datetime.strptime(d, "%Y%m%d").date()).payload)
    for event_id in SUMMARY_EVENTS:
        write(f"summary_{event_id}.json", client.summary(event_id).payload)
    write("teams.json", client._get("/teams", {}, ("sports",)).payload)
    write("roster_1.json", client.roster("1").payload)
    write("injuries.json", client.injuries().payload)
    write("news.json", client.news().payload)


if __name__ == "__main__":
    main()
