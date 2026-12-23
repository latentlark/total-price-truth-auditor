"""Orchestration: demo rows, input errors, and the bounded-concurrency audit loop.

Nothing here imports the Apify SDK, so it is fully testable offline. The caller passes a push coroutine.
Contract: every requested URL ends as exactly one dataset row, and run_audit never raises.
"""
from __future__ import annotations

import asyncio
from datetime import timedelta
import time
from collections import Counter
from typing import Any, Awaitable, Callable, Dict, List, Optional
from urllib.parse import urlsplit

from . import audit, engines
from .demo import demo_rows
from .fetcher import FetchResult, Fetcher, looks_blocked
from .inputs import Config, dedupe_key, normalize_url
from .models import StayContext
from .parsers.registry import get_adapter
from .rows import (STATUS_COMPLIANT, STATUS_ERROR, STATUS_NEEDS_URL, STATUS_NO_PRICES, STATUS_NON_COMPLIANT,
                   STATUS_UNSUPPORTED, blank_row, error_row)

Push = Callable[[Dict[str, Any]], Awaitable[None]]

# Booking-link query parameters added only when the URL has none of these.
# Guestline DBM availability URLs verified live on booking.eu.guestline.app use arrival, departure and adults.
STAY_PARAM_NAMES = {
    "guestline": {"arrive": "arrival", "departure": "departure", "adults": "adults"},
    "netaffinity": {"arrive": "arrival", "nights": "nights", "adults": "adults"},
}
DATE_PARAM_HINTS = ("arrive", "arrival", "checkin", "check_in", "from", "startdate", "date")

NEEDS_AUTH_HINT = ("Live audits only run for hotels, hotel groups or agencies auditing their own booking pages. "
                   "Set authorizedSelfAudit to true to confirm you are authorised to audit these URLs, "
                   "or switch mode to demo to see sample output.")


def with_stay_params(url: str, engine_id: Optional[str], cfg: Config) -> str:
    names = STAY_PARAM_NAMES.get(engine_id or "")
    if not names or not cfg.check_in:
        return url
    parts = urlsplit(url)
    q = parts.query.lower()
    if any(h in q for h in DATE_PARAM_HINTS):
        return url
    if "departure" in names:
        dep = (cfg.check_in + timedelta(days=cfg.nights)).isoformat()
        add = f"{names['arrive']}={cfg.check_in.isoformat()}&{names['departure']}={dep}&{names['adults']}={cfg.adults}"
    else:
        add = f"{names['arrive']}={cfg.check_in.isoformat()}&{names['nights']}={cfg.nights}&{names['adults']}={cfg.adults}"
    sep = "&" if parts.query else ""
    return parts._replace(query=f"{parts.query}{sep}{add}").geturl()


def _stay_fields(cfg: Config) -> Dict[str, Any]:
    return {"checkInDate": cfg.check_in.isoformat() if cfg.check_in else None, "nights": cfg.nights, "adults": cfg.adults}


async def process_url(url: str, cfg: Config, fetch: Fetcher, timeout: float) -> Dict[str, Any]:
    """Audit one normalised URL. Returns one row. May raise only for programming errors (caller wraps)."""
    stay = _stay_fields(cfg)
    by_url = engines.detect_from_url(url)
    if by_url and not engines.ENGINES[by_url].supported:
        eng = engines.ENGINES[by_url]
        return error_row("UNSUPPORTED_ENGINE", f"{eng.name} is not supported yet. {eng.hint}".strip(),
                         url=url, status=STATUS_UNSUPPORTED, engine=by_url, currency=cfg.currency, **stay)

    target = with_stay_params(url, by_url, cfg)
    res: FetchResult = await fetch(target, timeout)
    if res.error_code:
        return error_row(res.error_code, res.hint or "The page could not be read.", url=url, engine=by_url,
                         currency=cfg.currency, **stay)
    html = res.text or ""
    if not html.strip():
        return error_row("NO_PRICES_FOUND", "The page was empty.", url=url, status=STATUS_NO_PRICES, engine=by_url, **stay)

    engine_id, detected = engines.pick_engine(url, html)
    if engine_id and not engines.ENGINES[engine_id].supported:
        eng = engines.ENGINES[engine_id]
        return error_row("UNSUPPORTED_ENGINE", f"This page uses {eng.name}, which is not supported yet. {eng.hint}".strip(),
                         url=url, status=STATUS_UNSUPPORTED, engine=engine_id, **stay)

    adapter = get_adapter(engine_id) if engine_id else None
    if adapter is None:
        if looks_blocked(html):
            return error_row("BLOCKED", "The page looks like a bot-protection or captcha page, not a booking page.", url=url, **stay)
        return error_row("UNSUPPORTED_ENGINE",
                         "No supported booking engine (Guestline, Net Affinity) was detected on this page. "
                         "Paste the booking-engine results URL itself, or contact us to request your engine.",
                         url=url, status=STATUS_UNSUPPORTED, engine="unknown", **stay)

    result = adapter.extract(html, cfg.nights, url=url)
    if result.offer is None:
        if looks_blocked(html):
            return error_row("BLOCKED", "The page looks like a bot-protection or captcha page, not a booking page.",
                             url=url, engine=engine_id, **stay)
        links = engines.find_booking_links(html, engine_id)
        if links and by_url is None:
            return error_row("NEEDS_BOOKING_URL",
                             "This looks like a hotel page, not a priced booking page. Open the booking engine for your "
                             "chosen dates, copy that URL, and audit it instead.",
                             url=url, status=STATUS_NEEDS_URL, engine=engine_id, bookingUrlCandidates=links, **stay)
        meta_currency = result.currency or cfg.currency
        meta_jurisdiction = audit.resolve_jurisdiction(cfg.jurisdiction, result.country_hint, meta_currency, url)
        meta_kw: Dict[str, Any] = {
            "hotelName": result.hotel_name,
            "currency": meta_currency,
            "jurisdiction": meta_jurisdiction,
        }
        hint = result.detail
        if result.code == "JS_RENDERED_NO_PRICES":
            hint += (" Use a booking-engine URL whose HTML already contains the price summary. "
                     "Browser-rendered audits are not part of this version.")
            if links:
                return error_row(result.code, hint, url=url, status=STATUS_NO_PRICES, engine=engine_id,
                                 bookingUrlCandidates=links, **meta_kw, **stay)
        return error_row(result.code or "NO_PRICES_FOUND", hint or "No price summary was found.",
                         url=url, status=STATUS_NO_PRICES, engine=engine_id, **meta_kw, **stay)

    offer = result.offer
    currency = offer.currency or cfg.currency
    jurisdiction = audit.resolve_jurisdiction(cfg.jurisdiction, offer.country_hint, currency, url)
    calc = audit.compute_audit(offer, jurisdiction, cfg.nights)
    if calc is None:
        return error_row("NO_PRICES_FOUND", "A price block was found but no usable room price or total could be read.",
                         url=url, status=STATUS_NO_PRICES, engine=engine_id, **stay)
    row = blank_row(
        hotelName=offer.hotel_name or (urlsplit(url).hostname or None),
        sourceUrl=url, engine=engine_id, jurisdiction=jurisdiction, roomName=offer.room_name,
        checkInDate=stay["checkInDate"], adults=cfg.adults, currency=currency,
    )
    row.update(calc)
    if len(detected) > 1:
        row["notes"].append("MULTIPLE_ENGINES_DETECTED: " + ", ".join(detected))
    return row


async def run_audit(cfg: Config, push: Push, fetch: Fetcher, *, concurrency: int = 4, per_host_delay: float = 0.4,
                    per_url_timeout: float = 25.0, clock: Callable[[], float] = time.monotonic) -> Dict[str, Any]:
    """Run the whole job. Always pushes at least one row. Never raises."""
    stats: Counter = Counter()

    async def emit(row: Dict[str, Any]) -> None:
        stats[row.get("auditStatus") or "unknown"] += 1
        await push(row)

    try:
        if cfg.mode == "demo":
            for r in demo_rows(cfg.check_in):
                await emit(r)
            for code, hint in cfg.errors:
                await emit(error_row(code, hint, **_stay_fields(cfg)))
            return _summary(stats, cfg, 0)

        if cfg.errors:
            for code, hint in cfg.errors:
                await emit(error_row(code, hint, **_stay_fields(cfg)))
            return _summary(stats, cfg, 0)
        if not cfg.authorized:
            await emit(error_row("AUTHORIZATION_REQUIRED", NEEDS_AUTH_HINT, **_stay_fields(cfg)))
            return _summary(stats, cfg, 0)
        if not cfg.urls:
            await emit(error_row("INVALID_INPUT", "urls is empty. Add at least one hotel or booking page URL, or use demo mode.",
                                 **_stay_fields(cfg)))
            return _summary(stats, cfg, 0)

        start = clock()
        deadline = start + cfg.timeout_secs - 5  # leave a margin so rows are flushed before the run limit
        sem = asyncio.Semaphore(concurrency)
        host_locks: Dict[str, asyncio.Lock] = {}
        host_last: Dict[str, float] = {}
        seen: set = set()
        tasks: List[asyncio.Task] = []
        duplicates = 0

        async def worker(url: str) -> None:
            host = urlsplit(url).hostname or ""
            try:
                async with sem:
                    remaining = deadline - clock()
                    if remaining <= 1:
                        await emit(error_row("TIME_BUDGET_EXCEEDED",
                                             "The time budget ended before this URL was audited. Raise timeoutSecs or audit fewer URLs.",
                                             url=url, **_stay_fields(cfg)))
                        return
                    lock = host_locks.setdefault(host, asyncio.Lock())
                    async with lock:
                        wait = per_host_delay - (clock() - host_last.get(host, -1e9))
                        if wait > 0:
                            await asyncio.sleep(min(wait, remaining - 1))
                        host_last[host] = clock()
                    remaining = deadline - clock()
                    budget = max(1.0, min(per_url_timeout, remaining))
                    row = await asyncio.wait_for(process_url(url, cfg, fetch, min(budget, per_url_timeout)), timeout=budget + 2)
                    await emit(row)
            except asyncio.TimeoutError:
                await emit(error_row("TIMEOUT", "Auditing this URL took too long and was stopped.", url=url, **_stay_fields(cfg)))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # last-resort guard: always leave a readable row
                await emit(error_row("INTERNAL_ERROR", f"Unexpected error ({type(exc).__name__}). The URL was skipped.",
                                     url=url, **_stay_fields(cfg)))

        for i, raw in enumerate(cfg.urls):
            if len(tasks) >= cfg.max_urls:
                await emit(error_row("MAX_URLS_EXCEEDED",
                                     f"Skipped because maxUrls is {cfg.max_urls}. Raise maxUrls to audit this URL.",
                                     url=raw[:300], status="skipped", **_stay_fields(cfg)))
                continue
            clean, err = normalize_url(raw)
            if err or not clean:
                await emit(error_row(err[0] if err else "INVALID_URL", err[1] if err else "Invalid URL.",
                                     url=raw[:300], **_stay_fields(cfg)))
                continue
            key = dedupe_key(clean)
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            tasks.append(asyncio.create_task(worker(clean)))
        if tasks:
            await asyncio.gather(*tasks)
        return _summary(stats, cfg, duplicates)
    except Exception as exc:  # never crash the Actor
        await emit(error_row("INTERNAL_ERROR", f"Unexpected error ({type(exc).__name__}). Partial results were saved."))
        return _summary(stats, cfg, 0)


def _summary(stats: Counter, cfg: Config, duplicates: int) -> Dict[str, Any]:
    return {"mode": cfg.mode, "rows": sum(stats.values()), "byStatus": dict(stats), "duplicateUrlsSkipped": duplicates}
