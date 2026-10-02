from datetime import date

import httpx
import pytest

from ingest.espn import SUMMARY_KEEP, EspnClient, EspnError

BASE = "https://espn.test/nba"


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def make_client(handler, fake_time=None, **kwargs):
    fake_time = fake_time or FakeTime()
    return EspnClient(
        BASE,
        transport=httpx.MockTransport(handler),
        sleep=fake_time.sleep,
        clock=fake_time.clock,
        **kwargs,
    )


def test_scoreboard_requests_date_and_returns_payload():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"events": []})

    fetched = make_client(handler).scoreboard(date(2026, 3, 15))
    assert seen == [f"{BASE}/scoreboard?dates=20260315"]
    assert fetched.url == f"{BASE}/scoreboard?dates=20260315"
    assert fetched.payload == {"events": []}


def test_summary_keeps_only_three_blocks():
    body = {k: {"x": 1} for k in SUMMARY_KEEP} | {"plays": [1, 2], "news": {"a": 1}}
    fetched = make_client(lambda r: httpx.Response(200, json=body)).summary("401")
    assert set(fetched.payload) == set(SUMMARY_KEEP)
    assert fetched.payload["boxscore"] == {"x": 1}


def test_missing_required_key_raises():
    client = make_client(lambda r: httpx.Response(200, json={"header": {}}))
    with pytest.raises(EspnError, match="missing keys"):
        client.summary("401")


def test_retries_5xx_with_backoff_then_succeeds():
    responses = iter([httpx.Response(500), httpx.Response(503), httpx.Response(200, json={"events": []})])
    fake_time = FakeTime()
    client = make_client(lambda r: next(responses), fake_time, min_interval=0)
    assert client.scoreboard(date(2026, 3, 15)).payload == {"events": []}
    assert fake_time.sleeps == [1, 2]


def test_gives_up_after_max_retries():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429)

    client = make_client(handler, min_interval=0)
    with pytest.raises(EspnError, match="gave up after 4 attempts: HTTP 429"):
        client.injuries()
    assert len(calls) == 4


def test_timeout_is_retried():
    attempts = []

    def handler(request):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"articles": []})

    assert make_client(handler, min_interval=0).news().payload == {"articles": []}
    assert len(attempts) == 2


def test_404_is_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(404)

    with pytest.raises(EspnError, match="HTTP 404"):
        make_client(handler).roster("99")
    assert len(calls) == 1


def test_invalid_json_raises():
    client = make_client(lambda r: httpx.Response(200, content=b"<html>"))
    with pytest.raises(EspnError, match="invalid JSON"):
        client.injuries()


def test_throttle_spaces_requests_by_min_interval():
    fake_time = FakeTime()
    client = make_client(lambda r: httpx.Response(200, json={"events": []}), fake_time, min_interval=1.0)
    client.scoreboard(date(2026, 3, 15))
    client.scoreboard(date(2026, 3, 16))
    client.scoreboard(date(2026, 3, 17))
    assert fake_time.sleeps == [1.0, 1.0]


def test_teams_returns_ids():
    body = {"sports": [{"leagues": [{"teams": [{"team": {"id": "1"}}, {"team": {"id": "2"}}]}]}]}
    assert make_client(lambda r: httpx.Response(200, json=body)).teams() == ["1", "2"]


@pytest.mark.parametrize(
    "body",
    [
        {"sports": []},
        {"sports": [{"leagues": [{"teams": [{"id": "1"}]}]}]},
        {"sports": [{"leagues": None}]},
    ],
)
def test_teams_malformed_payload_raises_espn_error(body):
    with pytest.raises(EspnError, match="unexpected payload shape"):
        make_client(lambda r: httpx.Response(200, json=body)).teams()


def test_athlete_uses_core_base_url():
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"id": "3064514", "dateOfBirth": "1994-11-29T08:00Z"})

    client = make_client(handler, core_base_url="https://core.test/nba")
    fetched = client.athlete("3064514")
    assert seen == ["https://core.test/nba/athletes/3064514"]
    assert fetched.payload["dateOfBirth"] == "1994-11-29T08:00Z"


def test_athlete_without_core_base_url_raises():
    client = make_client(lambda r: httpx.Response(200, json={"id": "1"}))
    with pytest.raises(ValueError, match="core_base_url"):
        client.athlete("1")
