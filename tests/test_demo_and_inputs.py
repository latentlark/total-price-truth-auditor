import json
from datetime import date

from conftest import TODAY, make_cfg, run, static_fetcher
from src.demo import demo_rows
from src.inputs import normalize_url, parse_config
from src.rows import ROW_KEYS


def test_demo_rows_three_realistic_cases():
    rows = demo_rows(date(2027, 1, 11))
    assert len(rows) == 3
    uk_ok, us_fee, uk_drip = rows
    assert uk_ok["auditStatus"] == "compliant" and uk_ok["jurisdiction"] == "UK"
    assert uk_ok["dripGapAmount"] == 0.0 and uk_ok["complianceFlags"] == []
    assert us_fee["auditStatus"] == "non_compliant" and us_fee["jurisdiction"] == "US"
    assert us_fee["mandatoryFeesPerNight"] == 45.0 and us_fee["mandatoryFees"] == 135.0
    assert us_fee["complianceFlags"] == ["FTC_HIDDEN_RESORT_FEE"]
    assert uk_drip["jurisdiction"] == "UK" and uk_drip["complianceFlags"] == ["UK_DMCC_DRIP_SERVICE_CHARGE"]
    assert uk_drip["dripGapPercent"] == 12.5
    for r in rows:
        assert r["isDemo"] is True and r["errorCode"] is None
        assert set(r) == set(ROW_KEYS)
        assert r["checkInDate"] == "2027-01-11"
        assert r["sourceUrl"].startswith("https://demo.invalid/")
        json.dumps(r)  # serialisable


def test_empty_input_runs_demo_with_no_network():
    fetch = static_fetcher({})
    rows, summary = run(parse_config({}, today=TODAY), fetch)
    assert len(rows) == 3 and all(r["isDemo"] for r in rows)
    assert fetch.calls == []
    assert summary["rows"] == 3


def test_demo_ignores_urls_and_authorization():
    fetch = static_fetcher({})
    rows, _ = run(parse_config({"mode": "demo", "urls": ["https://example.com"]}, today=TODAY), fetch)
    assert len(rows) == 3 and fetch.calls == []


def test_store_prefill_input_succeeds_fast():
    prefill = {"mode": "demo", "authorizedSelfAudit": False, "urls": [], "nights": 2, "adults": 2,
               "currency": "AUTO", "jurisdiction": "AUTO", "maxUrls": 50, "timeoutSecs": 240}
    rows, _ = run(parse_config(prefill, today=TODAY), static_fetcher({}))
    assert len(rows) == 3 and all(r["auditStatus"] in ("compliant", "non_compliant") for r in rows)


def test_missing_authorization_emits_readable_error_row_and_no_fetch():
    fetch = static_fetcher({})
    cfg = parse_config({"mode": "audit", "urls": ["https://booking.eu.guestline.app/X/"]}, today=TODAY)
    rows, _ = run(cfg, fetch)
    assert len(rows) == 1
    r = rows[0]
    assert r["auditStatus"] == "error" and r["errorCode"] == "AUTHORIZATION_REQUIRED"
    assert "authorizedSelfAudit" in r["hint"]
    assert fetch.calls == []


def test_authorization_must_be_boolean_true():
    for bad in ("true", 1, "yes", None):
        cfg = parse_config({"mode": "audit", "authorizedSelfAudit": bad, "urls": ["https://a.example.com"]}, today=TODAY)
        rows, _ = run(cfg, static_fetcher({}))
        assert rows[0]["errorCode"] == "AUTHORIZATION_REQUIRED"


def test_audit_with_no_urls_emits_error_row():
    rows, _ = run(make_cfg(urls=[]), static_fetcher({}))
    assert len(rows) == 1 and rows[0]["errorCode"] == "INVALID_INPUT" and "urls" in rows[0]["hint"]


def test_invalid_numeric_and_date_inputs_each_explained():
    cfg = make_cfg(urls=["https://a.example.com"], nights=99, adults="x", checkInDate="next friday",
                   currency="XYZ", jurisdiction="FR", maxUrls=0, timeoutSecs=1)
    rows, _ = run(cfg, static_fetcher({}))
    assert len(rows) == 7 and all(r["errorCode"] == "INVALID_INPUT" and r["auditStatus"] == "error" for r in rows)


def test_past_check_in_date_rejected_in_audit_only():
    rows, _ = run(make_cfg(urls=["https://a.example.com"], checkInDate="2020-01-01"), static_fetcher({}))
    assert rows[0]["errorCode"] == "INVALID_INPUT" and "past" in rows[0]["hint"]
    rows, _ = run(parse_config({"mode": "demo", "checkInDate": "2020-01-01"}, today=TODAY), static_fetcher({}))
    assert len(rows) == 3


def test_invalid_mode_still_returns_demo_plus_error():
    rows, _ = run(parse_config({"mode": "scrape"}, today=TODAY), static_fetcher({}))
    assert len(rows) == 4 and rows[-1]["errorCode"] == "INVALID_INPUT"


def test_default_check_in_is_30_days_out():
    assert parse_config({}, today=TODAY).check_in == date(2027, 1, 11)


def test_url_normalisation_and_safety():
    assert normalize_url("booking.eu.guestline.app/ABC")[0] == "https://booking.eu.guestline.app/ABC"
    assert normalize_url("HTTPS://Hotel.Example.COM/Path?x=1#frag")[0] == "https://hotel.example.com/Path?x=1"
    for bad, code in [("not a url", "INVALID_URL"), ("ftp://hotel.example.com/", "INVALID_URL"),
                      ("https://", "INVALID_URL"), ("http://localhost/admin", "URL_NOT_ALLOWED"),
                      ("http://127.0.0.1/", "URL_NOT_ALLOWED"), ("http://169.254.169.254/latest/meta-data", "URL_NOT_ALLOWED"),
                      ("http://10.0.0.5/", "URL_NOT_ALLOWED"), ("http://[::1]/", "URL_NOT_ALLOWED"),
                      ("https://user:pw@hotel.example.com/", "INVALID_URL"), ("https://hotel.example.com:8443/", "URL_NOT_ALLOWED"),
                      ("https://printer.local/", "URL_NOT_ALLOWED")]:
        clean, err = normalize_url(bad)
        assert clean is None and err and err[0] == code, (bad, clean, err)
