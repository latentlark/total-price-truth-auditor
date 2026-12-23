"""Fee-gap math and compliance flags.

Definitions (all amounts are for the whole stay, in the quote currency):
  headlinePrice  the advertised room price (nightly rate x nights, or the room subtotal)
  mandatoryFees  fees added after the headline: resort/destination/amenity fees, service charge, other mandatory fees
  taxes          taxes added after the headline (VAT, occupancy and city taxes)
  totalPrice     the final price the guest pays (page total when shown, otherwise headline + fees + taxes)
  dripGapAmount  totalPrice - headlinePrice (what appears only after the headline)
  regulatedGapAmount  the part of the gap a total-price rule expects inside the headline:
                      US: mandatory fees (government taxes may be shown separately)
                      UK: mandatory fees, service charge and taxes
This is an engineering check, not legal advice.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any, Dict, List, Optional

from .models import (FEE_KINDS, KIND_FEE, KIND_RESORT_FEE, KIND_SERVICE_CHARGE, KIND_TAX, KIND_TAX_AND_FEE,
                     ParsedOffer, TAX_KINDS)
from .money import money

TOL = Decimal("0.02")

FTC_RESORT = "FTC_HIDDEN_RESORT_FEE"
FTC_FEE = "FTC_HIDDEN_MANDATORY_FEE"
UK_FEE = "UK_DMCC_DRIP_FEE"
UK_SERVICE = "UK_DMCC_DRIP_SERVICE_CHARGE"
UK_TAX = "UK_DMCC_DRIP_TAX"
UNKNOWN_GAP = "DRIP_GAP_UNKNOWN_JURISDICTION"
UNEXPLAINED = "UNEXPLAINED_PRICE_INCREASE"

ALL_FLAGS = (FTC_RESORT, FTC_FEE, UK_FEE, UK_SERVICE, UK_TAX, UNKNOWN_GAP, UNEXPLAINED)


def resolve_jurisdiction(requested: str, offer_country: Optional[str], currency: Optional[str], url: str) -> str:
    """US, UK or UNKNOWN. Explicit input wins, then page country, then currency, then the URL's top-level domain."""
    if requested in ("US", "UK"):
        return requested
    if offer_country in ("US", "UK"):
        return offer_country
    if currency == "GBP":
        return "UK"
    if currency == "USD":
        return "US"
    host = ""
    try:
        from urllib.parse import urlsplit
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        pass
    if host.endswith(".uk"):
        return "UK"
    return "UNKNOWN"


def compute_audit(offer: ParsedOffer, jurisdiction: str, nights: int) -> Optional[Dict[str, Any]]:
    """Return computed price fields, or None when the offer has no usable headline or total."""
    nights = offer.nights or nights or 1
    items = [i for i in offer.items if i.amount > 0]
    notes: List[str] = list(offer.notes)

    headline = offer.headline_total
    inferred = False
    if headline is None and offer.total is not None:
        extras = sum((i.amount for i in items if not i.included and i.kind != "room"), Decimal("0"))
        headline = offer.total - extras
        inferred = True
        notes.append("HEADLINE_INFERRED: no advertised room price found, derived as total minus listed fees and taxes")
    if headline is None or headline <= 0:
        return None

    tax_included_in_headline = offer.headline_includes_taxes is True
    fees = sum((i.amount for i in items if i.kind in FEE_KINDS and not i.included), Decimal("0"))
    taxes = sum((i.amount for i in items if i.kind in TAX_KINDS and not i.included and not tax_included_in_headline), Decimal("0"))
    if any(i.kind == KIND_TAX_AND_FEE and not i.included for i in items):
        notes.append("TAXES_AND_FEES_COMBINED: the page shows taxes and fees as one line, counted under taxes")

    computed_total = headline + fees + taxes
    total = offer.total if offer.total is not None else computed_total
    unexplained = Decimal("0")
    if offer.total is not None and abs(offer.total - computed_total) > TOL and not inferred:
        unexplained = offer.total - computed_total
        notes.append("TOTAL_MISMATCH: page total differs from headline plus listed fees and taxes by %s" % money(unexplained))

    gap = total - headline
    if gap < 0:
        gap = Decimal("0")
        notes.append("TOTAL_BELOW_HEADLINE: page total is lower than the headline price, gap set to 0")
    pct = (gap / headline * Decimal(100)) if headline else Decimal("0")

    flags: List[str] = []
    has_resort = any(i.kind == KIND_RESORT_FEE and not i.included for i in items)
    has_service = any(i.kind == KIND_SERVICE_CHARGE and not i.included for i in items)
    has_other_fee = any(i.kind == KIND_FEE and not i.included for i in items)

    if jurisdiction == "US":
        if has_resort:
            flags.append(FTC_RESORT)
        if has_service or has_other_fee:
            flags.append(FTC_FEE)
        regulated = fees
        if taxes > 0:
            notes.append("US_TAXES_SEPARATE: government taxes may be shown separately under the FTC rule; included in dripGapAmount, not in regulatedGapAmount")
    elif jurisdiction == "UK":
        if has_service:
            flags.append(UK_SERVICE)
        if has_resort or has_other_fee:
            flags.append(UK_FEE)
        if taxes > 0:
            flags.append(UK_TAX)
        regulated = fees + taxes
    else:
        regulated = fees + taxes
        if gap > TOL:
            flags.append(UNKNOWN_GAP)
            notes.append("JURISDICTION_UNKNOWN: set jurisdiction to US or UK to get rule-specific flags")
    if abs(unexplained) > TOL and unexplained > 0:
        flags.append(UNEXPLAINED)
        regulated = regulated + unexplained

    status = "non_compliant" if flags else "compliant"
    return {
        "nights": nights,
        "headlinePrice": money(headline),
        "headlinePricePerNight": money(headline / nights),
        "mandatoryFees": money(fees),
        "mandatoryFeesPerNight": money(fees / nights),
        "taxes": money(taxes),
        "totalPrice": money(total),
        "totalPricePerNight": money(total / nights),
        "dripGapAmount": money(gap),
        "dripGapPercent": float(pct.quantize(Decimal("0.01"))),
        "regulatedGapAmount": money(regulated),
        "complianceFlags": flags,
        "auditStatus": status,
        "feeBreakdown": [
            {"label": i.label[:80], "amount": money(i.amount), "kind": i.kind, "includedInHeadline": i.included}
            for i in items
        ],
        "notes": notes,
    }
