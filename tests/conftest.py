import asyncio
import sys
from datetime import date
from pathlib import Path
from typing import Dict, List

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.fetcher import FetchResult  # noqa: E402
from src.inputs import parse_config  # noqa: E402
from src.runner import run_audit  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
TODAY = date(2026, 12, 12)


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


def make_cfg(**kw):
    raw = {"mode": "audit", "authorizedSelfAudit": True, "checkInDate": "2027-02-01", "nights": 2, "adults": 2}
    raw.update(kw)
    return parse_config(raw, today=TODAY)


class Collector:
    def __init__(self):
        self.rows: List[dict] = []

    async def push(self, row: dict) -> None:
        self.rows.append(row)


def static_fetcher(pages: Dict[str, str], status: int = 200):
    """Offline fetcher: maps URL to HTML. Unknown URLs return a 404 result."""
    calls: List[str] = []

    async def fetch(url: str, timeout: float) -> FetchResult:
        calls.append(url)
        base_url = url.split("?")[0]
        if base_url in pages:
            return FetchResult(status, url, pages[base_url], "text/html; charset=utf-8")
        return FetchResult(404, url, "", "text/html", "NOT_FOUND", "The page was not found. Check the URL.")

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


def run(cfg, fetch, **kw):
    col = Collector()
    summary = asyncio.run(run_audit(cfg, col.push, fetch, per_host_delay=0, **kw))
    return col.rows, summary
