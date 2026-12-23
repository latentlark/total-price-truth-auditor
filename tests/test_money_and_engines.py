from decimal import Decimal

from src import engines
from src.money import find_amounts, parse_number


def test_parse_number_formats():
    assert parse_number("1,234.50") == Decimal("1234.50")
    assert parse_number("1.234,50") == Decimal("1234.50")
    assert parse_number("12,50") == Decimal("12.50")
    assert parse_number("1,234") == Decimal("1234")
    assert parse_number("567") == Decimal("567")
    assert parse_number("abc") is None


def test_find_amounts_symbols_and_codes():
    a = find_amounts("Total £1,234.50 or 89 EUR and USD 12.00")
    assert [(x.value, x.currency) for x in a] == [
        (Decimal("1234.50"), "GBP"), (Decimal("89"), "EUR"), (Decimal("12.00"), "USD")]


def test_find_amounts_ignores_plain_numbers():
    assert find_amounts("3 nights, 2 adults, room 101") == []


def test_negative_amount_flagged():
    a = find_amounts("Discount -£10.00")
    assert a and a[0].negative


def test_detect_guestline_and_netaffinity_from_url():
    assert engines.detect_from_url("https://booking.eu.guestline.app/BHGROTHAY/") == "guestline"
    assert engines.detect_from_url("https://burghisland.cloud-reservations.net/BookHotel") == "hart"
    assert engines.detect_from_url("https://app.netaffinity.io/launchpad") == "netaffinity"


def test_detect_unsupported_engines_from_url():
    assert engines.detect_from_url("https://be.synxis.com/?Hotel=71181&Chain=29844") == "synxis"
    assert engines.detect_from_url("https://app.mews.com/distributor/abc") == "mews"
    assert engines.detect_from_url("https://hotels.cloudbeds.com/reservation/mr9Yei") == "cloudbeds"
    assert engines.detect_from_url("https://app.thebookingbutton.com/properties/x") == "siteminder"
    assert engines.detect_from_url("https://reservations.travelclick.com/9883868") == "travelclick"


def test_detect_unknown_host_is_none_and_not_fooled_by_lookalike():
    assert engines.detect_from_url("https://www.thehotel.example/") is None
    assert engines.detect_from_url("https://notguestline.app.evil.example/") is None
    assert engines.detect_from_url("https://guestline.app.evil.example/") is None


def test_detect_from_html(tmp_path):
    from conftest import fx
    assert engines.pick_engine("https://hotel.example/", fx("homepage_guestline_links.html"))[0] == "guestline"
    assert engines.pick_engine("https://hotel.example/", fx("netaffinity_dynamic.html"))[0] == "netaffinity"
    assert engines.pick_engine("https://hotel.example/", fx("synxis_page.html"))[0] == "synxis"
    assert engines.pick_engine("https://hotel.example/", fx("unknown_engine_homepage.html"))[0] is None


def test_booking_links_skip_scripts():
    from conftest import fx
    links = engines.find_booking_links(fx("homepage_guestline_links.html"), "guestline")
    assert links == ["https://booking.eu.guestline.app/TESTISLAND/"]
