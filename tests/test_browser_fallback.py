"""Browser fallback and billing rules, tested offline with a fake renderer and captured page text."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from src.browser import RenderResult, guestline_results_url, netaffinity_results_url
from src.inputs import parse_config
from src.main import is_billable
from src.rendered import parse_guestline, parse_netaffinity
from src.runner import browser_audit, run_audit
from datetime import date

from conftest import Collector, fx, make_cfg, static_fetcher

LIVE = Path(__file__).parent / "fixtures" / "live_sanitized"

GL_TEXT = """Rothay Garden by Harbour Hotels
Classic Room
Total for stay from
\u00a32,048.40
Pre-paid Bed and Breakfast
\u00a32,048.40
Select
"""
GL_SUMMARY = GL_TEXT + """Your Booking
Rothay Garden by Harbour Hotels
Room 1
\u00a32,048.40
Classic Room
Pre-paid Bed and Breakfast
Per night breakdown
10/03/2027\u00a31,024.20
11/03/2027\u00a31,024.20
Total
\u00a32,048.40
Pay Now: \u00a32,048.40
Continue Booking
"""
GL_SUMMARY_FEE = GL_SUMMARY.replace("Total\n\u00a32,048.40", "Service charge\n\u00a3102.42\nTotal\n\u00a32,150.82")
NA_TEXT = """Wed
20 Jan 2027
From / Total Price
\u00a3321
HIDE RATES
Grounds Double Bedroom
From / Total Price
\u00a3321
INFO
ADD
Cosy Double Bedroom
From / Total Price
\u00a3341
INFO
ADD
"""


def gl_responses(after=1024.2, rooms=True):
    if not rooms:
        enh = {"type": "none", "availabilities": {"rooms": []}}
    else:
        enh = {"type": "availability", "availabilities": {"rooms": [
            {"roomId": "CLA", "rateId": "PP_BB", "currencyCode": "GBP",
             "prices": [{"date": "2027-03-10", "amountAfterTax": after, "amountBeforeTax": 0},
                        {"date": "2027-03-11", "amountAfterTax": after, "amountBeforeTax": 0}]},
            {"roomId": "DLX", "rateId": "PP_BB", "currencyCode": "GBP",
             "prices": [{"date": "2027-03-10", "amountAfterTax": after + 50, "amountBeforeTax": 0},
                        {"date": "2027-03-11", "amountAfterTax": after + 50, "amountBeforeTax": 0}]},
        ]}}
    meta = {"rooms": [{"id": "CLA", "name": "Classic Room"}, {"id": "DLX", "name": "Deluxe Room"}],
            "ratePlans": [{"id": "PP_BB", "name": "Pre-paid Bed and Breakfast"}]}
    return [{"url": "https://booking.eu.guestline.app/api/roomRates/X/X", "body": json.dumps(meta)},
            {"url": "https://booking.eu.guestline.app/api/availabilities/X/X/enhanced?arrival=2027-03-10", "body": json.dumps(enh)}]


class FakeRenderer:
    def __init__(self, result):
        self.result = result
        self.calls = []
        pages_rendered = 0

    async def render(self, url, engine, *, check_in, nights, adults, timeout):
        self.calls.append((url, engine))
        return self.result

    async def close(self):
        pass


def test_guestline_rendered_offer_uses_cheapest_rate_and_summary_total():
    p = parse_guestline(GL_TEXT, GL_SUMMARY, gl_responses(), 2, "Rothay")
    assert p.offer is not None
    assert p.offer.headline_total == p.offer.total
    assert p.offer.total == __import__("decimal").Decimal("2048.40")
    assert p.offer.room_name == "Classic Room / Pre-paid Bed and Breakfast"
    assert any("FINAL_TOTAL_FROM_BOOKING_SUMMARY" in n for n in p.offer.notes)


def test_guestline_summary_fee_becomes_fee_item():
    p = parse_guestline(GL_TEXT, GL_SUMMARY_FEE, gl_responses(), 2, "Rothay")
    assert str(p.offer.total) == "2150.82"
    assert [i.kind for i in p.offer.items] == ["service_charge"]


def test_guestline_no_availability():
    p = parse_guestline("There are no available rooms for the selected dates", "", gl_responses(rooms=False), 2)
    assert p.offer is None and p.code == "NO_AVAILABILITY"


def test_netaffinity_rendered_prices():
    p = parse_netaffinity(NA_TEXT, [], 2, "The Headland")
    assert p.offer is not None and str(p.offer.total) == "321"
    assert p.offer.room_name == "Grounds Double Bedroom"


def test_results_urls():
    u = guestline_results_url("https://booking.eu.guestline.app/BHGROTHAY/", date(2027, 3, 10), 2, 2)
    assert u == "https://booking.eu.guestline.app/BHGROTHAY/availability?arrival=2027-03-10&departure=2027-03-12&adults=2"
    u = guestline_results_url("https://booking.eu.guestline.app/LLLT/availability?hotel=LLLTIME&arrival=2027-04-25&departure=2027-04-28&adults=2",
                              date(2027, 3, 10), 2, 2)
    assert "hotel=LLLTIME" in u and "arrival=2027-04-25" in u and "departure=2027-04-28" in u
    n = netaffinity_results_url("https://www.headlandhotel.co.uk/hotel-booking/", date(2027, 1, 20), 2)
    assert n == "https://www.headlandhotel.co.uk/hotel-booking/#!/accommodation/search/date/2027-01-20/2027-01-22"
    assert netaffinity_results_url(n, date(2027, 2, 1), 1) == n


def _live_fetch(mapping):
    from src.fetcher import FetchResult

    async def fetch(url, timeout):
        for base, fname in mapping.items():
            if url.startswith(base.split("?")[0]):
                return FetchResult(200, url, (LIVE / fname).read_text(encoding="utf-8"), "text/html")
        return FetchResult(403, url, "", "text/html", "BLOCKED", "blocked")
    return fetch


MAPPING = {
    "https://booking.eu.guestline.app/BHGROTHAY/": "guestline_bhgrothay_live.html",
    "https://www.headlandhotel.co.uk/hotel-booking/": "headland_netaffinity_live.html",
}


def test_js_page_falls_back_to_browser_and_completes():
    cfg = make_cfg(urls=list(MAPPING))
    rr = FakeRenderer(RenderResult(ok=True, status=200, html=(LIVE / "guestline_bhgrothay_live.html").read_text(),
                                   text=GL_TEXT, summary_text=GL_SUMMARY, responses=gl_responses()))

    class ByEngine(FakeRenderer):
        async def render(self, url, engine, *, check_in, nights, adults, timeout):
            self.calls.append((url, engine))
            if engine == "netaffinity":
                return RenderResult(ok=True, status=200, html="", text=NA_TEXT, summary_text="", responses=[])
            return self.result
    rr = ByEngine(rr.result)
    col = Collector()
    summary = asyncio.run(run_audit(cfg, col.push, _live_fetch(MAPPING), per_host_delay=0, renderer=rr))
    assert summary["rows"] == 2
    assert len(rr.calls) == 2
    gl = [r for r in col.rows if r["engine"] == "guestline"][0]
    assert gl["auditStatus"] == "compliant" and gl["hotelName"] == "Rothay Garden by Harbour Hotels"
    assert gl["totalPrice"] == 2048.4


def test_browser_blocked_and_errors_still_rows():
    cfg = make_cfg(urls=["https://booking.eu.guestline.app/BHGROTHAY/"])
    for code in ("BLOCKED", "TIMEOUT", "BROWSER_UNAVAILABLE", "BROWSER_ERROR"):
        rr = FakeRenderer(RenderResult(error_code=code, hint="x"))
        row = asyncio.run(browser_audit("https://booking.eu.guestline.app/BHGROTHAY/", "guestline", cfg, rr, 30))
        assert row["errorCode"] == code and row["auditStatus"] == "error"
        assert not is_billable(row)


def test_http_403_on_guestline_uses_browser():
    from src.fetcher import FetchResult

    async def fetch(url, timeout):
        return FetchResult(403, url, "", "text/html", "BLOCKED", "blocked")

    cfg = make_cfg(urls=["https://booking.eu.guestline.app/BHGROTHAY/"])
    rr = FakeRenderer(RenderResult(ok=True, status=200, html="", text=GL_TEXT, summary_text=GL_SUMMARY, responses=gl_responses()))
    col = Collector()
    asyncio.run(run_audit(cfg, col.push, fetch, per_host_delay=0, renderer=rr))
    assert rr.calls and col.rows[0]["auditStatus"] == "compliant"


def test_billing_only_completed_non_demo_rows():
    rows = [
        {"auditStatus": "compliant", "isDemo": False},
        {"auditStatus": "non_compliant", "isDemo": False},
        {"auditStatus": "compliant", "isDemo": True},
        {"auditStatus": "non_compliant", "isDemo": True},
        {"auditStatus": "error", "isDemo": False},
        {"auditStatus": "no_prices_found", "isDemo": False},
        {"auditStatus": "unsupported_engine", "isDemo": False},
        {"auditStatus": "skipped", "isDemo": False},
        {"auditStatus": "needs_booking_url", "isDemo": False},
    ]
    assert [is_billable(r) for r in rows] == [True, True, False, False, False, False, False, False, False]


def test_mixed_batch_billable_equals_completed():
    urls = ["https://booking.eu.guestline.app/BHGROTHAY/", "https://www.headlandhotel.co.uk/hotel-booking/",
            "https://burghisland.cloud-reservations.net/BookHotel", "not a url", "http://127.0.0.1/",
            "https://booking.eu.guestline.app/BHGROTHAY/"]
    mapping = dict(MAPPING)
    mapping["https://burghisland.cloud-reservations.net/BookHotel"] = "burghisland_cloudres_live.html"
    cfg = make_cfg(urls=urls, maxUrls=50)
    rr = FakeRenderer(RenderResult(ok=True, status=200, html="", text=NA_TEXT, summary_text="", responses=[]))
    col = Collector()
    summary = asyncio.run(run_audit(cfg, col.push, _live_fetch(mapping), per_host_delay=0, renderer=rr))
    billable = [r for r in col.rows if is_billable(r)]
    completed = [r for r in col.rows if r["auditStatus"] in ("compliant", "non_compliant") and not r["isDemo"]]
    assert len(billable) == len(completed)
    assert summary["duplicateUrlsSkipped"] == 1
    assert len(col.rows) >= 5


def test_demo_rows_never_billable():
    cfg = parse_config({"mode": "demo"})
    col = Collector()
    asyncio.run(run_audit(cfg, col.push, static_fetcher({})))
    assert len(col.rows) == 3 and not any(is_billable(r) for r in col.rows)



def test_netaffinity_flaky_render_is_retried_once():
    cfg = make_cfg(urls=["https://www.headlandhotel.co.uk/hotel-booking/"])

    class Flaky(FakeRenderer):
        async def render(self, url, engine, *, check_in, nights, adults, timeout):
            self.calls.append((url, engine))
            if len(self.calls) == 1:
                return RenderResult(ok=False, status=None, html="", text="", summary_text="", responses=[],
                                    error_code="TIMEOUT", hint="timeout")
            return RenderResult(ok=True, status=200, html="", text=NA_TEXT, summary_text="", responses=[])

    rr = Flaky(None)
    col = Collector()
    summary = asyncio.run(run_audit(cfg, col.push, _live_fetch(MAPPING), per_host_delay=0, renderer=rr))
    assert summary["rows"] == 1 and len(rr.calls) == 2
    assert col.rows[0]["auditStatus"] in ("compliant", "non_compliant")
    assert "_retried" not in col.rows[0]


def test_netaffinity_persistent_timeout_still_one_row_after_retry():
    cfg = make_cfg(urls=["https://www.headlandhotel.co.uk/hotel-booking/"])
    rr = FakeRenderer(RenderResult(ok=False, status=None, html="", text="", summary_text="", responses=[],
                                   error_code="TIMEOUT", hint="timeout"))
    col = Collector()
    summary = asyncio.run(run_audit(cfg, col.push, _live_fetch(MAPPING), per_host_delay=0, renderer=rr))
    assert summary["rows"] == 1 and len(rr.calls) == 2
    assert col.rows[0]["errorCode"] == "TIMEOUT" and summary.get("completedAuditRows", 0) == 0
