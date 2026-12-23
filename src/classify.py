"""Label classification for price-summary lines (fees, taxes, totals, optional extras)."""
from __future__ import annotations

import re
from typing import Optional

from .models import KIND_FEE, KIND_RESORT_FEE, KIND_SERVICE_CHARGE, KIND_TAX, KIND_TAX_AND_FEE

_TAX_RE = re.compile(
    r"\b(vat|v\.a\.t\.?|tax|taxes|levy|gst|hst|pst|occupancy|tourism|tourist|city tax|visitor levy|lodging)\b", re.I)
_RESORT_RE = re.compile(
    r"\b(resort|destination|amenit(?:y|ies)|facilit(?:y|ies)|urban|hospitality|activity|experience|property)\s+(fee|charge|levy)s?\b", re.I)
_SERVICE_RE = re.compile(r"\b(service\s+(charge|fee)|gratuity|gratuities)\b", re.I)
_FEE_RE = re.compile(
    r"\b(fee|fees|surcharge|charge|charges|housekeeping|cleaning|booking fee|admin(?:istration)?)\b", re.I)
_OPTIONAL_RE = re.compile(
    r"\b(optional|breakfast|parking|pet|pets|add-?ons?|extra bed|cot|insurance|upgrade|transfer|late check-?out|"
    r"spa|dinner|lunch|wifi upgrade|cancellation protection)\b", re.I)
_MANDATORY_RE = re.compile(r"\b(mandatory|compulsory|required|non-optional|unavoidable)\b", re.I)
_DISCOUNT_RE = re.compile(r"\b(discount|promo|promotion|offer saving|saving|savings|you save|voucher|coupon|deposit|due now|pay now)\b", re.I)
_ROOM_RE = re.compile(r"\b(room|accommodation|rate|stay|nights?|sub-?total|from|lodging|suite|per night|avg|average)\b", re.I)
_BEFORE_RE = re.compile(r"\b(before|excl\.?|excluding|ex\.?|without|exclusive of)\b", re.I)
INCLUDED_RE = re.compile(r"\b(included|incl\.?|inclusive|no charge|waived|free of charge)\b", re.I)

_TOTAL_STRICT = re.compile(
    r"^(grand |final |overall |stay )?total( price| cost| amount| charge| to pay| payable| for (your )?stay| for \d+ nights?)?( to pay)?$",
    re.I)


def clean_label(label: str) -> str:
    s = re.sub(r"\s+", " ", label or "").strip(" :-\u2013|\u00b7\u2022*\t")
    return s


def is_total_label(label: str) -> bool:
    """True only for the final payable total (not 'Total taxes', 'Total before tax', 'Total due at hotel')."""
    s = clean_label(label).lower()
    if not s.startswith(("total", "grand", "final", "overall", "stay total")):
        return False
    if _BEFORE_RE.search(s):
        return False
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.split(r"\b(including|inclusive|incl\.?|inc\.?)\b", s)[0]
    s = re.sub(r"\s+", " ", s).strip(" :-")
    return bool(_TOTAL_STRICT.match(s))


def is_pretax_total_label(label: str) -> bool:
    s = clean_label(label).lower()
    return s.startswith("total") and bool(_BEFORE_RE.search(s))


def classify_label(label: str, type_hint: Optional[str] = None) -> str:
    """Return one of: resort_fee, service_charge, fee, tax, tax_and_fee, room, discount, optional, other."""
    text = clean_label(label)
    hint = (type_hint or "").strip()
    both = f"{text} {hint}".strip()
    if not both:
        return "other"
    low = both.lower()
    mandatory = bool(_MANDATORY_RE.search(low))
    if _DISCOUNT_RE.search(low):
        return "discount"
    if _OPTIONAL_RE.search(low) and not mandatory and not _SERVICE_RE.search(low) and not _RESORT_RE.search(low):
        return "optional"
    has_tax = bool(_TAX_RE.search(low))
    has_fee = bool(_FEE_RE.search(low))
    if re.match(r"^(room|rooms|accommodation|stay|lodging|suite)", low) and not has_tax             and not re.search(r"(fee|fees|surcharge|service|gratuity)", low):
        return "room"
    if has_tax and has_fee:
        return KIND_TAX_AND_FEE
    if _RESORT_RE.search(low):
        return KIND_RESORT_FEE
    if _SERVICE_RE.search(low):
        return KIND_SERVICE_CHARGE
    if has_tax:
        return KIND_TAX
    if has_fee:
        return KIND_FEE
    if _ROOM_RE.search(low):
        return "room"
    return "other"
