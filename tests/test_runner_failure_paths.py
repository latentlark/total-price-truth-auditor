import asyncio

from conftest import Collector, fx, make_cfg, run, static_fetcher
from src.fetcher import FetchResult, _classify, looks_blocked
from src.runner import run_audit, with_stay_params

G = "https://booking.eu.guestline.app/TESTHOTEL/rooms"


def one(url_pages, urls=None, **kw):
    cfg = make_cfg(urls=urls or list(url_pages), **kw)
    return run(cfg, static_fetcher(url_pages))


def test_guestline_url_end_to_end_row():
    rows, summary = one({G: fx("guestline_us_resort_fee.html")}, nights=4)
    r = rows[0]
    assert r["auditStatus"] == "non_compliant" and r["engine"] == "guestline"
    assert r["hotelName"] == "Test Bayfront Resort" and r["jurisdiction"] == "US" and r["currency"] == "USD"
    assert r["complianceFlags"] == ["FTC_HIDDEN_RESORT_FEE"]
    assert r["headlinePrice"] == 1000.0 and r["totalPrice"] == 1318.0
    assert r["checkInDate"] == "2027-02-01" and r["errorCode"] is None
    assert summary["byStatus"] == {"non_compliant": 1}


def test_stay_params_added_only_when_url_has_none():
    cfg = make_cfg()
    assert "arrival=2027-02-01&departure=2027-02-03&adults=2" in with_stay_params(G, "guestline", cfg)
    assert with_stay_params(G + "?arrival=2027-03-03&departure=2027-03-04", "guestline", cfg).count("arrival") == 1
    assert with_stay_params("https://hotel.example.com/", None, cfg) == "https://hotel.example.com/"


def test_unsupported_engine_by_url_is_not_fetched():
    url = "https://be.synxis.com/?Hotel=71181&Chain=29844"
    fetch = static_fetcher({})
    rows, _ = run(make_cfg(urls=[url]), fetch)
    r = rows[0]
    assert r["auditStatus"] == "unsupported_engine" and r["errorCode"] == "UNSUPPORTED_ENGINE" and r["engine"] == "synxis"
    assert "SynXis" in r["hint"] and fetch.calls == []


def test_unsupported_engine_detected_from_html():
    rows, _ = one({"https://www.hotel-one.example/book": fx("synxis_page.html")})
    assert rows[0]["auditStatus"] == "unsupported_engine" and rows[0]["engine"] == "synxis"


def test_unknown_engine_page_reports_unsupported_not_crash():
    rows, _ = one({"https://www.plain.example/": fx("unknown_engine_homepage.html")})
    r = rows[0]
    assert r["auditStatus"] == "unsupported_engine" and r["engine"] == "unknown" and "Guestline" in r["hint"]


def test_homepage_with_booking_links_needs_booking_url():
    rows, _ = one({"https://www.island.example/": fx("homepage_guestline_links.html")})
    r = rows[0]
    assert r["auditStatus"] == "needs_booking_url" and r["errorCode"] == "NEEDS_BOOKING_URL"
    assert r["bookingUrlCandidates"] == ["https://booking.eu.guestline.app/TESTISLAND/"]


def test_js_rendered_netaffinity_page():
    rows, _ = one({"https://app.netaffinity.io/launchpad/x": fx("netaffinity_dynamic.html")})
    r = rows[0]
    assert r["auditStatus"] == "no_prices_found" and r["errorCode"] == "JS_RENDERED_NO_PRICES"
    assert "JavaScript" in r["hint"]


def test_blocked_challenge_page_in_200_response():
    rows, _ = one({G: fx("blocked_incapsula.html")})
    assert rows[0]["auditStatus"] == "error" and rows[0]["errorCode"] == "BLOCKED"


def test_http_status_classification():
    for status, code in [(403, "BLOCKED"), (429, "BLOCKED"), (401, "BLOCKED"), (404, "NOT_FOUND"), (410, "NOT_FOUND"),
                         (500, "HTTP_ERROR"), (502, "HTTP_ERROR")]:
        r = _classify(status, "https://x.example/", "body", "text/html")
        assert r.error_code == code and r.hint
    assert _classify(503, "u", "<html>Pardon Our Interruption</html>", "text/html").error_code == "BLOCKED"
    assert _classify(503, "u", "Service down", "text/html").error_code == "HTTP_ERROR"
    assert _classify(200, "u", "x", "application/pdf").error_code == "UNEXPECTED_CONTENT_TYPE"
    assert _classify(200, "u", "x", "text/html").error_code is None
    assert looks_blocked("Please complete the CAPTCHA") and not looks_blocked("Welcome to the hotel")


def test_fetch_error_codes_become_rows():
    cases = {"TIMEOUT": "timed out", "NETWORK_ERROR": "conn", "BLOCKED": "403", "NOT_FOUND": "404"}
    for code, hint in cases.items():
        async def fetch(url, timeout, code=code, hint=hint):
            return FetchResult(0, url, "", "", code, hint)
        rows, _ = run(make_cfg(urls=[G]), fetch)
        assert rows[0]["auditStatus"] == "error" and rows[0]["errorCode"] == code and rows[0]["hint"] == hint


def test_fetcher_raising_never_crashes_run_and_other_urls_continue():
    good = "https://booking.eu.guestline.app/GOOD/"
    pages = {good: fx("guestline_uk_compliant.html")}

    async def fetch(url, timeout):
        if "BOOM" in url:
            raise RuntimeError("secret-token-123 should not leak")
        return await static_fetcher(pages)(url, timeout)

    rows, _ = run(make_cfg(urls=["https://booking.eu.guestline.app/BOOM/", good]), fetch)
    by = {r["sourceUrl"]: r for r in rows}
    assert by["https://booking.eu.guestline.app/BOOM/"]["errorCode"] == "INTERNAL_ERROR"
    assert "secret-token" not in str(rows)
    assert by[good]["auditStatus"] == "compliant"


def test_hanging_fetch_is_cut_off_by_per_url_timeout():
    async def fetch(url, timeout):
        await asyncio.sleep(30)
        return FetchResult(200, url, "x")

    col = Collector()
    cfg = make_cfg(urls=[G], timeoutSecs=60)
    asyncio.run(run_audit(cfg, col.push, fetch, per_host_delay=0, per_url_timeout=0.2))
    assert len(col.rows) == 1 and col.rows[0]["errorCode"] == "TIMEOUT" and col.rows[0]["auditStatus"] == "error"


def test_time_budget_stops_new_work_and_marks_rest():
    urls = [f"https://booking.eu.guestline.app/H{i}/" for i in range(6)]
    t = {"now": 0.0}

    async def fetch(url, timeout):
        t["now"] += 100.0  # first URL consumes the whole budget
        return FetchResult(200, url, fx("guestline_uk_compliant.html"), "text/html")

    col = Collector()
    cfg = make_cfg(urls=urls, timeoutSecs=30)
    asyncio.run(run_audit(cfg, col.push, fetch, concurrency=1, per_host_delay=0, clock=lambda: t["now"]))
    codes = sorted(r["errorCode"] or "ok" for r in col.rows)
    assert len(col.rows) == 6
    assert codes.count("ok") >= 1 and codes.count("TIME_BUDGET_EXCEEDED") >= 4


def test_invalid_urls_get_rows_and_valid_ones_still_run():
    pages = {G: fx("guestline_uk_compliant.html")}
    rows, summary = one(pages, urls=["not a url", "http://localhost:8080/x", "ftp://x.example.com", G])
    codes = sorted(r["errorCode"] or "ok" for r in rows)
    assert codes == ["INVALID_URL", "INVALID_URL", "URL_NOT_ALLOWED", "ok"]
    assert all(r["hint"] for r in rows if r["errorCode"])


def test_duplicates_are_audited_once():
    fetch = static_fetcher({G: fx("guestline_uk_compliant.html")})
    rows, summary = run(make_cfg(urls=[G, G + "#top", G.upper().replace("HTTPS", "https"), G]), fetch)
    assert len(rows) == 1 and summary["duplicateUrlsSkipped"] == 3
    assert len(fetch.calls) == 1


def test_max_urls_cap_marks_skipped_without_fetching():
    urls = [f"https://booking.eu.guestline.app/H{i}/" for i in range(10)]
    pages = {u: fx("guestline_uk_compliant.html") for u in urls}
    fetch = static_fetcher(pages)
    rows, _ = run(make_cfg(urls=urls, maxUrls=4), fetch)
    assert len(rows) == 10 and len(fetch.calls) == 4
    skipped = [r for r in rows if r["auditStatus"] == "skipped"]
    assert len(skipped) == 6 and all(r["errorCode"] == "MAX_URLS_EXCEEDED" for r in skipped)


def test_empty_and_garbage_pages_do_not_crash():
    for body in ["", "   ", "<html", "\x00\x01 binary-ish", "<script>{bad json</script>", "<p>" + "£" * 5000 + "</p>"]:
        rows, _ = one({G: body})
        assert len(rows) == 1 and rows[0]["auditStatus"] in ("error", "no_prices_found", "unsupported_engine"), body[:20]
        assert rows[0]["errorCode"] and rows[0]["hint"]


def test_every_row_has_same_keys_and_is_json_safe():
    import json
    from src.rows import ROW_KEYS
    rows, _ = one({G: fx("guestline_uk_service_charge.html")}, urls=[G, "bad url", "https://be.synxis.com/x"])
    for r in rows:
        assert set(r) == set(ROW_KEYS)
        json.dumps(r)
