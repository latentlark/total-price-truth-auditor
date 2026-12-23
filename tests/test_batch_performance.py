import asyncio
import resource
import time
import tracemalloc

from conftest import Collector, fx, make_cfg, static_fetcher
from src.runner import run_audit

PAGES = [
    ("guestline_uk_compliant.html", "compliant"),
    ("guestline_uk_service_charge.html", "non_compliant"),
    ("guestline_uk_vat_drip.html", "non_compliant"),
    ("guestline_us_resort_fee.html", "non_compliant"),
    ("guestline_us_json_offers.html", "non_compliant"),
    ("guestline_clean_no_fees.html", "compliant"),
    ("netaffinity_prices.html", "non_compliant"),
    ("netaffinity_dynamic.html", "no_prices_found"),
    ("synxis_page.html", "unsupported_engine"),
    ("homepage_guestline_links.html", "needs_booking_url"),
]


def test_batch_of_200_synthetic_urls_fast_and_complete():
    n = 200
    urls, pages, expected = [], {}, {}
    for i in range(n):
        name, status = PAGES[i % len(PAGES)]
        if name.startswith("netaffinity"):
            url = f"https://app.netaffinity.io/launchpad/BATCH{i:04d}"
        elif name in ("synxis_page.html", "homepage_guestline_links.html"):
            url = f"https://www.hotel{i:04d}.example/book"
        else:
            url = f"https://booking.eu.guestline.app/BATCH{i:04d}/rooms"
        urls.append(url)
        pages[url] = fx(name)
        expected[url] = status
    # a few failures mixed in
    urls += ["not a url", "http://127.0.0.1/", "https://booking.eu.guestline.app/MISSING/rooms"]
    fetch = static_fetcher(pages)
    cfg = make_cfg(urls=urls, maxUrls=500)
    col = Collector()
    tracemalloc.start()
    t0 = time.perf_counter()
    summary = asyncio.run(run_audit(cfg, col.push, fetch, concurrency=8, per_host_delay=0))
    elapsed = time.perf_counter() - t0
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert len(col.rows) == n + 3
    by = {r["sourceUrl"]: r for r in col.rows if r["sourceUrl"]}
    for url, status in expected.items():
        assert by[url]["auditStatus"] == status, (url, by[url]["auditStatus"], by[url]["errorCode"])
    errors = [r for r in col.rows if r["auditStatus"] == "error"]
    assert len(errors) == 3 and all(r["hint"] for r in errors)
    assert summary["rows"] == n + 3
    # budget: fast CPU path and bounded memory
    assert elapsed < 20, elapsed
    assert peak < 60 * 1024 * 1024, peak
    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    assert rss_mb < 250, rss_mb
    print(f"batch: rows={len(col.rows)} elapsed={elapsed:.2f}s tracemalloc_peak={peak/1e6:.1f}MB rss={rss_mb:.0f}MB")


def test_parser_is_linear_not_quadratic_on_large_page():
    big = "<html><body>" + "".join(
        f"<div><span>Room type {i}</span><span>£{100 + i}.00</span></div>" for i in range(3000)) + \
        "<div><span>Total</span><span>£99.00</span></div></body></html>"
    from src.parsers.registry import get_adapter
    t0 = time.perf_counter()
    get_adapter("guestline").extract(big, 2)
    assert time.perf_counter() - t0 < 5
