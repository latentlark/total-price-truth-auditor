"""Orchestration: demo rows, input errors, and the bounded-concurrency audit loop.

Nothing here imports the Apify SDK, so it is fully testable offline. The caller passes a push coroutine.
Contract: every requested URL ends as exactly one dataset row, and run_audit never raises.
"""
from __future__ import annotations

import asyncio
import json
import re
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
from .rendered import parse_guestline, parse_netaffinity
from .rows import (STATUS_COMPLIANT, STATUS_ERROR, STATUS_NEEDS_URL, STATUS_NO_PRICES, STATUS_NON_COMPLIANT,
                   STATUS_UNSUPPORTED, blank_row, error_row)

BROWSER_EXTRA_SECS = 45.0  # rendering plus the booking-summary step needs more than a plain GET

Push = Callable[[Dict[str, Any]], Awaitable[None]]

# Booking-link query parameters added only when the URL has none of these.
# Guestline DBM availability URLs verified live on booking.eu.guestline.app use arrival, departure and adults.
STAY_PARAM_NAMES = {
    "guestline": {"arrive": "arrival", "departure": "departure", "adults": "adults"},
    "netaffinity": {"arrive": "arrival", "nights": "nights", "adults": "adults"},
}
DATE_PARAM_HINTS = ("arrive", "arrival", "checkin", "check_in", "from", "startdate", "date")

SUPPORTED_BROWSER_ENGINES = ("guestline", "netaffinity")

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


def _stay_fields(cfg: Config, url: Optional[str] = None) -> Dict[str, Any]:
    """Stay fields for a row. Dates already in the URL win over the input check-in date."""
    check_in, nights = cfg.check_in, cfg.nights
    if url:
        try:
            from urllib.parse import parse_qs
            parts = urlsplit(url)
            q = {k.lower(): v for k, v in parse_qs(parts.query).items()}
            arr = next((q[k][0] for k in ("arrival", "arrive", "checkin", "check_in") if q.get(k)), None)
            dep = next((q[k][0] for k in ("departure", "depart", "checkout", "check_out") if q.get(k)), None)
            m = re.search(r"search/date/(\d{4}-\d{2}-\d{2})/(\d{4}-\d{2}-\d{2})", parts.fragment or "")
            if m:
                arr, dep = m.group(1), m.group(2)
            if arr:
                from datetime import date as _date
                a = _date.fromisoformat(arr[:10])
                check_in = a
                if dep:
                    n = (_date.fromisoformat(dep[:10]) - a).days
                    if n >= 1:
                        nights = n
        except (ValueError, TypeError):
            pass
    return {"checkInDate": check_in.isoformat() if check_in else None, "nights": nights, "adults": cfg.adults}


def _title_name(html: str) -> Optional[str]:
    from .parsers.htmloffers import page_title_name
    name = page_title_name(html)
    if not name or name.lower() in ("booking", "just a moment...", "choose your stay...", "availability"):
        return None
    name = re.sub(r"^(availability|booking)\s*[-|:]\s*", "", name, flags=re.I).strip()
    return name or None


def _na_page_title(responses) -> Optional[str]:
    for r in responses or []:
        if "systemPageDetails" in r.get("url", ""):
            try:
                t = (json.loads(r.get("body") or "").get("data") or {}).get("page_title")
            except (ValueError, TypeError, AttributeError):
                t = None
            if isinstance(t, str) and t.strip():
                return t.strip()[:120]
    return None


def _offer_row(offer, url: str, engine_id: Optional[str], cfg: Config, detected: Optional[List[str]] = None,
               country_hint: Optional[str] = None) -> Dict[str, Any]:
    stay = _stay_fields(cfg, url)
    currency = offer.currency or cfg.currency
    jurisdiction = audit.resolve_jurisdiction(cfg.jurisdiction, offer.country_hint or country_hint, currency, url)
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
    if detected and len(detected) > 1:
        row["notes"].append("MULTIPLE_ENGINES_DETECTED: " + ", ".join(detected))
    return row


async def browser_audit(url: str, engine_id: Optional[str], cfg: Config, renderer, timeout: float,
                        meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Render the booking results page read-only and audit the prices it shows. Always returns one row."""
    stay = _stay_fields(cfg, url)
    meta = meta or {}
    rr = await renderer.render(url, engine_id, check_in=cfg.check_in, nights=cfg.nights, adults=cfg.adults,
                               timeout=timeout)
    base_meta = {k: v for k, v in meta.items() if v and not k.startswith("_")}
    if not rr.ok and rr.error_code in ("TIMEOUT", "BROWSER_ERROR") and not meta.get("_retried"):
        return await browser_audit(url, engine_id, cfg, renderer, timeout, meta={**meta, "_retried": True})
    if not rr.ok:
        code = rr.error_code or "BROWSER_ERROR"
        status = STATUS_NO_PRICES if code == "JS_RENDERED_NO_PRICES" else STATUS_ERROR
        return error_row(code, rr.hint or "The browser fallback could not read this page.", url=url, status=status,
                         engine=engine_id, **base_meta, **stay)
    html = rr.html or ""
    if not engine_id or engine_id == "unknown":
        detected_engine, _ = engines.pick_engine(rr.final_url or url, html)
        engine_id = detected_engine or engine_id
    if engine_id and engine_id in engines.ENGINES and not engines.ENGINES[engine_id].supported:
        eng = engines.ENGINES[engine_id]
        return error_row("UNSUPPORTED_ENGINE", f"This page uses {eng.name}, which is not supported yet. {eng.hint}".strip(),
                         url=url, status=STATUS_UNSUPPORTED, engine=engine_id, **stay)
    name = meta.get("hotelName")
    if engine_id == "guestline":
        from .parsers.base import extract_dbm_metadata
        dbm_name, dbm_country, dbm_currency = extract_dbm_metadata(html, url=rr.final_url or url)
        name = dbm_name or name or _title_name(html)
        parsed = parse_guestline(rr.text, rr.summary_text, rr.responses, cfg.nights, name)
        country = meta.get("country") or dbm_country
        if parsed.offer is not None and dbm_currency and not parsed.offer.currency:
            parsed.offer.currency = dbm_currency
    elif engine_id == "netaffinity":
        name = name or _na_page_title(rr.responses) or _title_name(html)
        parsed = parse_netaffinity(rr.text, rr.responses, cfg.nights, name)
        country = meta.get("country")
    else:
        if looks_blocked(html) or looks_blocked(rr.text):
            return error_row("BLOCKED", "The page looks like a bot-protection or captcha page, not a booking page.",
                             url=url, **stay)
        return error_row("UNSUPPORTED_ENGINE",
                         "No supported booking engine (Guestline, Net Affinity) was detected on this page, even after "
                         "rendering it in a browser.", url=url, status=STATUS_UNSUPPORTED, engine="unknown", **stay)
    if parsed.offer is None:
        code = parsed.code or "NO_PRICES_FOUND"
        if code == "JS_RENDERED_NO_PRICES" and not meta.get("_retried") and engine_id == "netaffinity":
            # One retry with a fresh browser context: the widget occasionally does not finish loading.
            return await browser_audit(url, engine_id, cfg, renderer, timeout, meta={**meta, "_retried": True})
        return error_row(code, parsed.detail or "No price summary was found.", url=url, status=STATUS_NO_PRICES,
                         engine=engine_id, hotelName=name, currency=meta.get("currency"), **stay)
    offer = parsed.offer
    if not offer.hotel_name:
        offer.hotel_name = name
    if country and not offer.country_hint:
        offer.country_hint = country
    return _offer_row(offer, url, engine_id, cfg, country_hint=country)


async def process_url(url: str, cfg: Config, fetch: Fetcher, timeout: float, renderer=None) -> Dict[str, Any]:
    """Audit one normalised URL. Returns one row. May raise only for programming errors (caller wraps)."""
    stay = _stay_fields(cfg, url)
    by_url = engines.detect_from_url(url)
    if by_url and not engines.ENGINES[by_url].supported:
        eng = engines.ENGINES[by_url]
        return error_row("UNSUPPORTED_ENGINE", f"{eng.name} is not supported yet. {eng.hint}".strip(),
                         url=url, status=STATUS_UNSUPPORTED, engine=by_url, currency=cfg.currency, **stay)

    target = with_stay_params(url, by_url, cfg)
    res: FetchResult = await fetch(target, timeout)
    if res.error_code:
        if renderer is not None and res.error_code == "BLOCKED" and by_url in SUPPORTED_BROWSER_ENGINES:
            # Plain HTTP was refused (bot filter). A real browser often gets the public page.
            return await browser_audit(target, by_url, cfg, renderer, timeout + 20)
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
        if result.code == "JS_RENDERED_NO_PRICES" and renderer is not None and engine_id in SUPPORTED_BROWSER_ENGINES:
            return await browser_audit(target, engine_id, cfg, renderer, timeout + 20, meta={
                "hotelName": result.hotel_name, "country": result.country_hint, "currency": result.currency})
        if result.code == "JS_RENDERED_NO_PRICES":
            hint += " Prices on this page are drawn by JavaScript and the browser fallback was not available."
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
                    per_url_timeout: float = 25.0, clock: Callable[[], float] = time.monotonic,
                    renderer=None) -> Dict[str, Any]:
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
                    limit = per_url_timeout + (BROWSER_EXTRA_SECS if renderer is not None else 0)
                    budget = max(1.0, min(limit, remaining))
                    row = await asyncio.wait_for(process_url(url, cfg, fetch, min(budget, per_url_timeout), renderer),
                                                 timeout=budget + 2)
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
