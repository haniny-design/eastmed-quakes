"""Polite HTTP helper shared by every extractor.

* honest User-Agent on every request
* a fixed delay between requests (politeness / rate limit)
* retries with exponential back-off on 429, 5xx and network errors,
  honouring the Retry-After header when the server sends one
"""
from __future__ import annotations

import logging
import time

import requests

from src import config

log = logging.getLogger(__name__)

RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpClient:
    def __init__(self, session: requests.Session | None = None,
                 delay_s: float | None = None, sleep=time.sleep):
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": config.USER_AGENT})
        self.delay_s = config.POLITE_DELAY_S if delay_s is None else delay_s
        self._sleep = sleep
        self._last_request = 0.0
        self.requests_made = 0

    def _wait_politely(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.delay_s:
            self._sleep(self.delay_s - elapsed)

    def get(self, url: str, params: dict | None = None,
            stream: bool = False) -> requests.Response:
        last_error: Exception | None = None
        for attempt in range(config.MAX_RETRIES + 1):
            self._wait_politely()
            try:
                self._last_request = time.monotonic()
                self.requests_made += 1
                resp = self.session.get(url, params=params, stream=stream,
                                        timeout=config.REQUEST_TIMEOUT_S)
            except requests.RequestException as exc:  # network error
                last_error = exc
                wait = config.BACKOFF_BASE_S * 2 ** attempt
                log.warning("Network error on %s (%s); retry %d in %.0fs",
                            url, exc, attempt + 1, wait)
                self._sleep(wait)
                continue
            if resp.status_code in RETRY_STATUS:
                retry_after = resp.headers.get("Retry-After")
                wait = (float(retry_after) if retry_after and retry_after.isdigit()
                        else config.BACKOFF_BASE_S * 2 ** attempt)
                log.warning("HTTP %s on %s; retry %d in %.0fs",
                            resp.status_code, url, attempt + 1, wait)
                last_error = requests.HTTPError(f"HTTP {resp.status_code}")
                self._sleep(wait)
                continue
            resp.raise_for_status()  # other 4xx: a bug in our request, fail now
            return resp
        raise RuntimeError(f"Giving up on {url} after {config.MAX_RETRIES} retries: "
                           f"{last_error}")
