"""Total Price Truth Auditor: Apify entry point.

Hotel-authorised self-audits of advertised price versus final total price (US FTC junk-fees rule, UK DMCC Act drip pricing).
The Actor never fails a run because of a bad URL, a blocked page or a timeout: it writes an explanatory row and exits 0.
Billing: only completed, non-demo audit rows (auditStatus compliant or non_compliant) are charged as
"completed-audit-row". Demo, error, blocked, timeout, unsupported, skipped and no-availability rows are free.
"""
from __future__ import annotations

import time
from typing import Any, Dict

from apify import Actor

from .browser import BrowserRenderer
from .fetcher import httpx_fetch
from .inputs import parse_config
from .rows import error_row
from .runner import run_audit

CHARGE_EVENT = "completed-audit-row"
COMPLETED = ("compliant", "non_compliant")


def is_billable(row: Dict[str, Any]) -> bool:
    return not row.get("isDemo") and row.get("auditStatus") in COMPLETED


async def main() -> None:
    async with Actor:
        pushed = 0
        billable = 0
        charged = 0
        limit_reached = False
        t0 = time.monotonic()
        renderer = None

        async def push(row: Dict[str, Any]) -> None:
            nonlocal pushed, billable, charged, limit_reached
            if is_billable(row):
                billable += 1
                if not limit_reached:
                    try:
                        res = await Actor.charge(event_name=CHARGE_EVENT, count=1)
                        charged += int(getattr(res, "charged_count", 1) or 0)
                        if getattr(res, "event_charge_limit_reached", False):
                            limit_reached = True
                    except Exception as exc:  # charging must never lose a result row
                        Actor.log.warning("Charge call failed (%s); row still saved", type(exc).__name__)
            await Actor.push_data(row)
            pushed += 1

        try:
            raw = await Actor.get_input() or {}
            cfg = parse_config(raw)
            Actor.log.info("Mode %s, %d URLs requested", cfg.mode, len(cfg.urls))
            if cfg.mode == "audit" and cfg.authorized and cfg.urls and not cfg.errors:
                renderer = BrowserRenderer(concurrency=1, log=Actor.log)  # one page at a time: concurrent headed pages starved each other on the platform
            summary = await run_audit(cfg, push, httpx_fetch, renderer=renderer,
                                      concurrency=3 if renderer is not None else 4)
        except Exception as exc:  # last resort: never exit non-zero or leave the dataset empty
            Actor.log.exception("Unexpected failure")
            await push(error_row("INTERNAL_ERROR", f"Unexpected error ({type(exc).__name__}). Please retry or contact support."))
            summary = {"mode": "unknown", "rows": pushed}
        finally:
            if renderer is not None:
                await renderer.close()
        if pushed == 0:
            await push(error_row("INTERNAL_ERROR", "No rows were produced. Please retry or contact support."))
        summary["seconds"] = round(time.monotonic() - t0, 2)
        summary["completedAuditRows"] = billable
        summary["chargedEvents"] = charged
        if renderer is not None:
            summary["browserPagesRendered"] = renderer.pages_rendered
            summary["browserHeaded"] = renderer.headed
        if limit_reached:
            summary["chargeLimitReached"] = True
        await Actor.set_value("SUMMARY", summary)
        by = summary.get("byStatus") or {}
        if summary.get("mode") == "demo":
            msg = f"Done: {pushed} demo row(s), not charged. Switch mode to audit to check your own booking pages."
        else:
            msg = f"Done: {pushed} row(s), {billable} completed audit(s). Mode {summary.get('mode')}."
        if limit_reached:
            msg += " The maximum charge for this run was reached."
        await Actor.set_status_message(msg)
        Actor.log.info("Summary: %s", summary)
