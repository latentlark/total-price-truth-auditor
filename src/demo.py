"""Demo mode: three synthetic audit rows produced by the real extractors. No network access."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from . import audit
from .demo_fixtures import UK_COMPLIANT_HTML, UK_SERVICE_CHARGE_HTML, US_HIDDEN_FEE_HTML
from .parsers.registry import get_adapter
from .rows import blank_row

DEMO_CASES = [
    ("guestline", "https://demo.invalid/guestline/fictional-cove-hotel", UK_COMPLIANT_HTML, "UK"),
    ("guestline", "https://demo.invalid/guestline/demo-palms-resort", US_HIDDEN_FEE_HTML, "US"),
    ("netaffinity", "https://demo.invalid/netaffinity/fictional-harbour-inn", UK_SERVICE_CHARGE_HTML, "UK"),
]

DEMO_NOTE = "Synthetic demo data for a fictional hotel. No website was contacted."


def demo_rows(check_in: Optional[date] = None) -> List[Dict[str, Any]]:
    check_in = check_in or (date.today() + timedelta(days=30))
    rows: List[Dict[str, Any]] = []
    for engine_id, url, html, jurisdiction in DEMO_CASES:
        result = get_adapter(engine_id).extract(html)
        offer = result.offer
        if offer is None:  # cannot happen unless a fixture is broken; tests guard this
            continue
        calc = audit.compute_audit(offer, jurisdiction, 2)
        if calc is None:
            continue
        row = blank_row(isDemo=True, hotelName=offer.hotel_name, sourceUrl=url, engine=engine_id,
                        jurisdiction=jurisdiction, roomName=offer.room_name, checkInDate=check_in.isoformat(),
                        adults=2, currency=offer.currency)
        row.update(calc)
        row["notes"] = [DEMO_NOTE] + list(calc.get("notes", []))
        rows.append(row)
    return rows
