import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import httpx

SUMMARY_KEEP = ("boxscore", "header", "gameInfo")
RETRY_STATUS = {429, 500, 502, 503, 504}


class EspnError(Exception):
    def __init__(self, url: str, reason: str):
        super().__init__(f"{url}: {reason}")
        self.url = url
        self.reason = reason


@dataclass(frozen=True)
class Fetched:
    url: str
    payload: dict


class EspnClient:
    def __init__(
        self,
        base_url: str,
        *,
        core_base_url: str | None = None,
        min_interval: float = 1.0,
        max_retries: int = 3,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._http = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "nba-fantasy-analysis/0.1"},
        )
        self._core_base_url = core_base_url
        self._min_interval = min_interval
        self._max_retries = max_retries
        self._sleep = sleep
        self._clock = clock
        self._last_request: float | None = None

    def scoreboard(self, day: date) -> Fetched:
        return self._get("/scoreboard", {"dates": day.strftime("%Y%m%d")}, ("events",))

    def summary(self, event_id: str) -> Fetched:
        fetched = self._get("/summary", {"event": event_id}, ("boxscore", "header"))
        return Fetched(fetched.url, {k: fetched.payload[k] for k in SUMMARY_KEEP if k in fetched.payload})

    def teams(self) -> list[str]:
        fetched = self._get("/teams", {}, ("sports",))
        try:
            return [t["team"]["id"] for t in fetched.payload["sports"][0]["leagues"][0]["teams"]]
        except (KeyError, IndexError, TypeError) as exc:
            raise EspnError(fetched.url, f"unexpected payload shape: {type(exc).__name__}: {exc}") from exc

    def roster(self, team_id: str) -> Fetched:
        return self._get(f"/teams/{team_id}/roster", {}, ("athletes",))

    def injuries(self) -> Fetched:
        return self._get("/injuries", {}, ("injuries",))

    def news(self) -> Fetched:
        return self._get("/news", {"limit": 50}, ("articles",))

    def athlete(self, athlete_id: str) -> Fetched:
        if not self._core_base_url:
            raise ValueError("core_base_url is required for athlete()")
        return self._get(f"{self._core_base_url}/athletes/{athlete_id}", {}, ("id",))

    def _throttle(self) -> None:
        if self._last_request is not None:
            wait = self._min_interval - (self._clock() - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _get(self, path: str, params: dict, required: tuple[str, ...]) -> Fetched:
        url = str(self._http.build_request("GET", path, params=params).url)
        reason = ""
        for attempt in range(self._max_retries + 1):
            self._throttle()
            try:
                response = self._http.get(path, params=params)
            except httpx.TransportError as exc:
                reason = f"{type(exc).__name__}: {exc}"
            else:
                if response.status_code == 200:
                    return Fetched(url, self._parse(url, response, required))
                if response.status_code not in RETRY_STATUS:
                    raise EspnError(url, f"HTTP {response.status_code}")
                reason = f"HTTP {response.status_code}"
            if attempt < self._max_retries:
                self._sleep(2**attempt)
        raise EspnError(url, f"gave up after {self._max_retries + 1} attempts: {reason}")

    @staticmethod
    def _parse(url: str, response: httpx.Response, required: tuple[str, ...]) -> dict:
        try:
            payload = response.json()
        except ValueError as exc:
            raise EspnError(url, f"invalid JSON: {exc}") from exc
        if not isinstance(payload, dict):
            raise EspnError(url, "invalid JSON: top level is not an object")
        missing = [k for k in required if k not in payload]
        if missing:
            raise EspnError(url, f"missing keys {missing}")
        return payload
