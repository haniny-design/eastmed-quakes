"""Download Wikipedia list pages politely.

Before fetching, robots.txt is read and checked for our User-Agent; if the
page is disallowed the extractor stops. One page is fetched, with the honest
User-Agent and the polite delay of HttpClient. The HTML is saved untouched;
tables are parsed in staging (src/transform/stage_wikipedia.py)."""
from __future__ import annotations

import logging
from urllib.robotparser import RobotFileParser

from src import config
from src.extract.http import HttpClient
from src.extract.raw_store import save_raw

log = logging.getLogger(__name__)


class RobotsDisallowed(RuntimeError):
    pass


def robots_allows(client: HttpClient, url: str) -> bool:
    resp = client.get(config.WIKI_ROBOTS)
    rp = RobotFileParser()
    rp.parse(resp.text.splitlines())
    return rp.can_fetch(config.USER_AGENT, url)


def extract(client: HttpClient, run_id: str) -> dict[str, int]:
    sizes = {}
    for key, url in config.WIKI_PAGES.items():
        if not robots_allows(client, url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")
        log.info("robots.txt allows %s", url)
        resp = client.get(url)
        save_raw(resp.content, f"wikipedia/{key}.html", run_id=run_id,
                 source="wikipedia", url=url, records=resp.text.count("<table"))
        sizes[key] = len(resp.content)
    return sizes
