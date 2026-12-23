from decimal import Decimal

from conftest import fx
from src import audit
from src.parsers.registry import get_adapter


def parse(engine, name):
    res = get_adapter(engine).extract(fx(name))
    assert res.offer is not None, res
    return res.offer


def calc(engine, name, jurisdiction, nights=2):
    offer = parse(engine, name)
    out = audit.compute_audit(offer, jurisdiction, nights)
    assert out is not None
    return offer, out


def test_guestline_uk_compliant_no_gap():
    offer, out = calc("guestline", "guestline_uk_compliant.html", "UK")
    assert offer.hotel_name == "Test Manor Hotel"
    assert out["headlinePrice"] == 360.0
    assert out["mandatoryFees"] == 0.0 and out["taxes"] == 0.0
    assert out["totalPrice"] == 360.0
    assert out["dripGapAmount"] == 0.0 and out["dripGapPercent"] == 0.0
    assert out["complianceFlags"] == []
    assert out["auditStatus"] == "compliant"


def test_guestline_uk_service_charge_drip():
    offer, out = calc("guestline", "guestline_uk_service_charge.html", "UK", nights=3)
    assert out["headlinePrice"] == 450.0
    assert out["mandatoryFees"] == 45.0
    assert out["taxes"] == 0.0  # VAT shown as included
    assert out["totalPrice"] == 495.0
    assert out["dripGapAmount"] == 45.0
    assert out["dripGapPercent"] == 10.0
    assert out["complianceFlags"] == ["UK_DMCC_DRIP_SERVICE_CHARGE"]
    assert out["auditStatus"] == "non_compliant"


def test_guestline_uk_vat_added_after_headline_flags_tax():
    offer, out = calc("guestline", "guestline_uk_vat_drip.html", "UK")
    assert out["headlinePrice"] == 200.0
    assert out["taxes"] == 40.0
    assert out["totalPrice"] == 240.0
    assert out["dripGapPercent"] == 20.0
    assert out["complianceFlags"] == ["UK_DMCC_DRIP_TAX"]


def test_guestline_us_resort_fee_html():
    offer, out = calc("guestline", "guestline_us_resort_fee.html", "US", nights=4)
    assert out["headlinePrice"] == 1000.0
    assert out["mandatoryFees"] == 180.0  # 45 per night x 4
    assert out["mandatoryFeesPerNight"] == 45.0
    assert out["taxes"] == 138.0
    assert out["totalPrice"] == 1318.0
    assert out["dripGapAmount"] == 318.0
    assert out["regulatedGapAmount"] == 180.0  # US: taxes may be shown separately
    assert out["complianceFlags"] == ["FTC_HIDDEN_RESORT_FEE"]


def test_guestline_us_json_picks_lowest_offer_and_ignores_optional_fee():
    offer, out = calc("guestline", "guestline_us_json_offers.html", "US", nights=3)
    assert offer.room_name == "Garden Queen"
    assert out["headlinePrice"] == 720.0
    assert out["mandatoryFees"] == 150.0  # resort fee 50 per night x 3, parking optional excluded
    assert out["taxes"] == 104.4
    assert out["totalPrice"] == 974.4
    assert out["complianceFlags"] == ["FTC_HIDDEN_RESORT_FEE"]
    assert not any(n.startswith("TOTAL_MISMATCH") for n in out["notes"])  # totals reconcile exactly


def test_us_taxes_only_is_compliant_with_note():
    offer, out = calc("guestline", "guestline_clean_no_fees.html", "US")
    assert out["complianceFlags"] == []
    assert out["auditStatus"] == "compliant"
    assert out["dripGapAmount"] == 31.0
    assert out["regulatedGapAmount"] == 0.0
    assert any(n.startswith("US_TAXES_SEPARATE") for n in out["notes"])


def test_combined_taxes_and_fees_line_is_counted_and_noted():
    offer, out = calc("guestline", "guestline_combined_tax_fee.html", "UK")
    assert out["taxes"] == 58.0 and out["mandatoryFees"] == 0.0
    assert any(n.startswith("TAXES_AND_FEES_COMBINED") for n in out["notes"])
    assert out["totalPrice"] == 298.0


def test_european_number_format():
    offer, out = calc("guestline", "guestline_euro_format.html", "UNKNOWN")
    assert offer.currency == "EUR"
    assert out["headlinePrice"] == 2300.0
    assert out["mandatoryFees"] == 115.0
    assert out["totalPrice"] == 2415.0
    assert out["complianceFlags"] == ["DRIP_GAP_UNKNOWN_JURISDICTION"]


def test_netaffinity_embedded_json_picks_lowest_and_flags_service_charge():
    offer, out = calc("netaffinity", "netaffinity_prices.html", "UK")
    assert offer.room_name == "Standard Double"
    assert out["headlinePrice"] == 320.0
    assert out["mandatoryFees"] == 32.0
    assert out["totalPrice"] == 352.0
    assert out["complianceFlags"] == ["UK_DMCC_DRIP_SERVICE_CHARGE"]


def test_netaffinity_js_rendered_page_reports_clearly():
    res = get_adapter("netaffinity").extract(fx("netaffinity_dynamic.html"))
    assert res.offer is None and res.code == "JS_RENDERED_NO_PRICES"


def test_page_without_prices():
    res = get_adapter("guestline").extract(fx("unknown_engine_homepage.html"))
    assert res.offer is None and res.code == "NO_PRICES_FOUND"


def test_fee_gap_math_edge_cases():
    from src.models import LineItem, ParsedOffer
    o = ParsedOffer(headline_total=Decimal("100"), total=Decimal("90"), currency="USD")
    out = audit.compute_audit(o, "US", 1)
    assert out["dripGapAmount"] == 0.0 and any(n.startswith("TOTAL_BELOW_HEADLINE") for n in out["notes"])
    o = ParsedOffer(headline_total=Decimal("100"), total=Decimal("125"), currency="USD")
    out = audit.compute_audit(o, "US", 1)
    assert out["complianceFlags"] == ["UNEXPLAINED_PRICE_INCREASE"] and out["dripGapPercent"] == 25.0
    assert audit.compute_audit(ParsedOffer(), "US", 1) is None
    o = ParsedOffer(headline_total=Decimal("0"), total=Decimal("10"))
    assert audit.compute_audit(o, "UK", 1) is None
    o = ParsedOffer(total=Decimal("300"), items=[LineItem("Resort fee", Decimal("60"), "resort_fee")])
    out = audit.compute_audit(o, "US", 2)
    assert out["headlinePrice"] == 240.0 and any(n.startswith("HEADLINE_INFERRED") for n in out["notes"])


def test_jurisdiction_resolution():
    assert audit.resolve_jurisdiction("US", "UK", "GBP", "https://x.co.uk") == "US"
    assert audit.resolve_jurisdiction("AUTO", "UK", "USD", "https://x.com") == "UK"
    assert audit.resolve_jurisdiction("AUTO", None, "GBP", "https://x.com") == "UK"
    assert audit.resolve_jurisdiction("AUTO", None, "USD", "https://x.com") == "US"
    assert audit.resolve_jurisdiction("AUTO", None, None, "https://hotel.co.uk/book") == "UK"
    assert audit.resolve_jurisdiction("AUTO", None, "EUR", "https://x.com") == "UNKNOWN"
