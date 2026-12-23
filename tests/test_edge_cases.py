from conftest import make_cfg, run, static_fetcher
from src import audit
from src.parsers.registry import get_adapter

G = "https://booking.eu.guestline.app/EDGE/"


def go(html, jurisdiction="US", nights=2):
    res = get_adapter("guestline").extract(html, nights)
    assert res.offer is not None
    return audit.compute_audit(res.offer, jurisdiction, nights)


def test_restated_whole_stay_fee_line_not_double_counted():
    out = go("<p>From $100.00 per night</p><div>Room 2 nights</div><div>$200.00</div>"
             "<div>Resort fee $20.00 per night</div><div>Resort fee total $40.00</div><div>Total</div><div>$240.00</div>")
    assert out["mandatoryFees"] == 40.0 and out["totalPrice"] == 240.0 and out["notes"] == []


def test_optional_extras_are_not_mandatory_fees():
    out = go("<p>$100 per night</p><ul><li>Room, 2 nights $200.00</li><li>Optional breakfast $30.00</li>"
             "<li>Parking $25.00 per night</li><li>Total $200.00</li></ul>")
    assert out["mandatoryFees"] == 0.0 and out["complianceFlags"] == []


def test_total_due_at_hotel_is_not_the_total():
    out = go("<ul><li>Room, 2 nights $200.00</li><li>Resort fee $50.00</li><li>Total due at hotel $250.00</li></ul>")
    assert out["totalPrice"] == 250.0 and out["mandatoryFees"] == 50.0


def test_total_before_taxes_is_not_the_final_total():
    out = go("<ul><li>Room, 2 nights $200.00</li><li>Resort fee $50.00</li><li>Total before taxes $250.00</li>"
             "<li>Taxes $30.00</li><li>Total $280.00</li></ul>")
    assert out["totalPrice"] == 280.0 and out["mandatoryFees"] == 50.0 and out["taxes"] == 30.0


def test_zero_value_fee_is_not_flagged():
    out = go("<ul><li>Room, 2 nights: $200.00</li><li>Resort fee $0.00</li><li>Total $200.00</li></ul>")
    assert out["complianceFlags"] == [] and out["auditStatus"] == "compliant"


def test_discount_line_ignored_and_negative_total_gap_noted():
    out = go("<ul><li>Room, 2 nights: $200.00</li><li>Discount -$20.00</li><li>Total $180.00</li></ul>")
    assert out["dripGapAmount"] == 0.0 and any(n.startswith("TOTAL_BELOW_HEADLINE") for n in out["notes"])


def test_url_engine_wins_over_html_mentions_and_multi_engine_noted():
    html = ("<html><script src='https://tag.guestline.net/x.js'></script>"
            "<p>From £100.00 per night</p><ul><li>Room, 2 nights £200.00</li><li>Service charge £20.00</li><li>Total £220.00</li></ul>"
            "<a href='https://app.mews.com/distributor/abc'>Mews gift</a></html>")
    rows, _ = run(make_cfg(urls=[G]), static_fetcher({G.rstrip("/"): html, G: html}))
    r = rows[0]
    assert r["engine"] == "guestline" and r["complianceFlags"] == ["UK_DMCC_DRIP_SERVICE_CHARGE"]
    assert any(n.startswith("MULTIPLE_ENGINES_DETECTED") for n in r["notes"])
