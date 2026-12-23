"""Tests against sanitized snapshots of real public UK hotel booking pages (captured 22 Dec 2026)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from src.fetcher import FetchResult
from src.inputs import parse_config
from src.parsers.base import extract_dbm_metadata
from src.runner import process_url, run_audit

LIVE_DIR = Path(__file__).parent / "fixtures" / "live_sanitized"


def _load(name: str) -> str:
    return (LIVE_DIR / name).read_text(encoding="utf-8")


def _run_on_fixture(url: str, fixture_name: str):
    html = _load(fixture_name)
    cfg = parse_config({
        "mode": "audit",
        "authorizedSelfAudit": True,
        "urls": [url],
        "checkInDate": "2027-03-10",
        "nights": 2,
        "adults": 2,
    })
    assert cfg.errors == []

    async def fake_fetch(target_url: str, timeout: float) -> FetchResult:
        return FetchResult(200, target_url, html, "text/html; charset=utf-8")

    return asyncio.run(process_url(url, cfg, fake_fetch, timeout=10.0))


def test_live_guestline_bhgrothay_extracts_dbm_metadata_and_flags_js():
    row = _run_on_fixture("https://booking.eu.guestline.app/BHGROTHAY/", "guestline_bhgrothay_live.html")
    assert row["engine"] == "guestline"
    assert row["auditStatus"] == "no_prices_found"
    assert row["errorCode"] == "JS_RENDERED_NO_PRICES"
    assert row["hotelName"] == "Rothay Garden by Harbour Hotels"
    assert row["jurisdiction"] == "UK"
    assert row["currency"] == "GBP"


def test_live_guestline_lllt_availability_extracts_dbm_metadata_and_flags_js():
    row = _run_on_fixture(
        "https://booking.eu.guestline.app/LLLT/availability?hotel=LLLTIME",
        "guestline_lllt_live.html",
    )
    assert row["engine"] == "guestline"
    assert row["auditStatus"] == "no_prices_found"
    assert row["errorCode"] == "JS_RENDERED_NO_PRICES"
    assert row["hotelName"] == "The Langdale Estate - Self Catering Properties"
    assert row["jurisdiction"] == "UK"
    assert row["currency"] == "GBP"


def test_live_netaffinity_headland_extracts_clean_hotel_name_and_flags_js():
    row = _run_on_fixture(
        "https://www.headlandhotel.co.uk/hotel-booking/",
        "headland_netaffinity_live.html",
    )
    assert row["engine"] == "netaffinity"
    assert row["auditStatus"] == "no_prices_found"
    assert row["errorCode"] == "JS_RENDERED_NO_PRICES"
    assert row["hotelName"] == "The Headland"
    assert row["jurisdiction"] == "UK"
    assert row["currency"] is None


def test_live_burghisland_cloud_reservations_detected_as_hart_unsupported():
    row = _run_on_fixture(
        "https://burghisland.cloud-reservations.net/BookHotel",
        "burghisland_cloudres_live.html",
    )
    assert row["engine"] == "hart"
    assert row["auditStatus"] == "unsupported_engine"
    assert row["errorCode"] == "UNSUPPORTED_ENGINE"
    hint = row["hint"] or ""
    assert "Hart PMS" in hint
    assert hint.lower().count("not supported yet") == 1


def test_live_burghisland_html_detected_as_hart_on_custom_domain():
    row = _run_on_fixture(
        "https://book.example-hotel.co.uk/BookHotel",
        "burghisland_cloudres_live.html",
    )
    assert row["engine"] == "hart"
    assert row["auditStatus"] == "unsupported_engine"
    assert row["errorCode"] == "UNSUPPORTED_ENGINE"
    assert (row["hint"] or "").lower().count("not supported yet") == 1


def test_live_hotelduvin_homepage_returns_unsupported_when_engine_in_js_bundle():
    row = _run_on_fixture("https://www.hotelduvin.com/", "hotelduvin_home_live.html")
    assert row["engine"] == "unknown"
    assert row["auditStatus"] == "unsupported_engine"
    assert row["errorCode"] == "UNSUPPORTED_ENGINE"


def test_extract_dbm_metadata_matches_hotel_query_param_and_extra_script_statements():
    html = """<script>
      window.dbmData = {
        "groupId": "GRP",
        "hotels": [
          {"id": "PROP1", "name": "First Hotel", "countryCode": "GB", "defaultCurrency": "GBP"},
          {"id": "PROP2", "name": "Second Resort", "countryCode": "US", "defaultCurrency": "USD"}
        ]
      };
      window.__after = true;
    </script>"""
    name, country, cur = extract_dbm_metadata(
        html, url="https://booking.eu.guestline.app/GRP/availability?hotel=PROP2"
    )
    assert (name, country, cur) == ("Second Resort", "US", "USD")


def test_live_batch_run_audit_all_five_fixtures_uncharged():
    mapping = {
        "https://booking.eu.guestline.app/BHGROTHAY/": "guestline_bhgrothay_live.html",
        "https://booking.eu.guestline.app/LLLT/availability?hotel=LLLTIME": "guestline_lllt_live.html",
        "https://www.headlandhotel.co.uk/hotel-booking/": "headland_netaffinity_live.html",
        "https://burghisland.cloud-reservations.net/BookHotel": "burghisland_cloudres_live.html",
        "https://www.hotelduvin.com/": "hotelduvin_home_live.html",
    }
    cfg = parse_config({
        "mode": "audit",
        "authorizedSelfAudit": True,
        "urls": list(mapping.keys()),
        "checkInDate": "2027-03-10",
        "nights": 2,
        "adults": 2,
    })
    assert cfg.errors == []

    async def fake_fetch(target_url: str, timeout: float) -> FetchResult:
        for base_url, fname in mapping.items():
            if target_url.startswith(base_url.split("?")[0]):
                return FetchResult(200, target_url, _load(fname), "text/html; charset=utf-8")
        return FetchResult(404, target_url, "", "text/html", "NOT_FOUND")

    rows = []

    async def push(r):
        rows.append(r)

    summary = asyncio.run(run_audit(cfg, push, fake_fetch, per_host_delay=0.0))
    assert summary["rows"] == 5
    assert summary["byStatus"] == {"no_prices_found": 3, "unsupported_engine": 2}
    completed = [r for r in rows if r["auditStatus"] in ("compliant", "non_compliant")]
    assert completed == []
