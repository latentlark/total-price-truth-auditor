"""Plain data containers shared by parsers and the audit calculator."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import List, Optional

# Line item kinds
KIND_RESORT_FEE = "resort_fee"          # resort, destination, amenity, facility fees
KIND_SERVICE_CHARGE = "service_charge"  # service charge, service fee, gratuity
KIND_FEE = "fee"                        # any other mandatory fee (cleaning, booking, admin)
KIND_TAX = "tax"                        # VAT, occupancy tax, city tax, levy
KIND_TAX_AND_FEE = "tax_and_fee"        # page combines taxes and fees in one line
FEE_KINDS = (KIND_RESORT_FEE, KIND_SERVICE_CHARGE, KIND_FEE)
TAX_KINDS = (KIND_TAX, KIND_TAX_AND_FEE)


@dataclass
class LineItem:
    label: str
    amount: Decimal            # whole-stay amount (per-night amounts are multiplied before storing)
    kind: str
    included: bool = False     # shown as included in the headline price, not added on top


@dataclass
class StayContext:
    check_in: Optional[date] = None
    nights: int = 2
    adults: int = 2
    currency: Optional[str] = None  # None means AUTO


@dataclass
class ParsedOffer:
    hotel_name: Optional[str] = None
    room_name: Optional[str] = None
    currency: Optional[str] = None
    nights: Optional[int] = None
    headline_nightly: Optional[Decimal] = None
    headline_total: Optional[Decimal] = None
    headline_includes_taxes: Optional[bool] = None
    items: List[LineItem] = field(default_factory=list)
    total: Optional[Decimal] = None
    country_hint: Optional[str] = None   # "US", "UK" or None
    source: str = "html"                 # "json" or "html"
    notes: List[str] = field(default_factory=list)
