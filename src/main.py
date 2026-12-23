"""Total Price Truth Auditor: Apify entry point.

Hotel-authorised self-audits of advertised price versus final total price (US FTC junk-fees rule, UK DMCC Act drip pricing).
The Actor never fails a run because of a bad URL, a blocked page or a timeout: it writes an explanatory row and exits 0.
"""
from __future__ import annotations

import time
from typing import Any, Dict

from apify import Actor

from .fetcher import httpx_fetch
from .inputs import parse_config
from .rows import error_row
from .runner import run_audit


async def main() -> None:
    async with Actor:
        pushed = 0
        t0 = time.monotonic()

        async def push(row: Dict[str, Any]) -> None:
            nonlocal pushed
            await Actor.push_data(row)
            pushed += 1

        try:
            raw = await Actor.get_input() or {}
            cfg = parse_config(raw)
            Actor.log.info("Mode %s, %d URLs requested", cfg.mode, len(cfg.urls))
            summary = await run_audit(cfg, push, httpx_fetch)
        except Exception as exc:  # last resort: never exit non-zero or leave the dataset empty
            Actor.log.exception("Unexpected failure")
            await push(error_row("INTERNAL_ERROR", f"Unexpected error ({type(exc).__name__}). Please retry or contact support."))
            summary = {"mode": "unknown", "rows": pushed}
        if pushed == 0:
            await push(error_row("INTERNAL_ERROR", "No rows were produced. Please retry or contact support."))
        summary["seconds"] = round(time.monotonic() - t0, 2)
        await Actor.set_value("SUMMARY", summary)
        await Actor.set_status_message(f"Done: {pushed} row(s). Mode {summary.get('mode')}.")
        Actor.log.info("Summary: %s", summary)
