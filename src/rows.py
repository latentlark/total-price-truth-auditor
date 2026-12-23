"""Output row construction. Every row, success or error, has the same keys."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

ROW_KEYS = [
    "auditStatus", "isDemo", "hotelName", "sourceUrl", "engine", "jurisdiction", "roomName",
    "checkInDate", "nights", "adults", "currency",
    "headlinePrice", "headlinePricePerNight", "mandatoryFees", "mandatoryFeesPerNight", "taxes",
    "totalPrice", "totalPricePerNight", "dripGapAmount", "dripGapPercent", "regulatedGapAmount",
    "complianceFlags", "feeBreakdown", "notes", "errorCode", "hint", "bookingUrlCandidates", "auditedAt",
]

STATUS_COMPLIANT = "compliant"
STATUS_NON_COMPLIANT = "non_compliant"
STATUS_ERROR = "error"
STATUS_UNSUPPORTED = "unsupported_engine"
STATUS_NEEDS_URL = "needs_booking_url"
STATUS_NO_PRICES = "no_prices_found"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def blank_row(**kw: Any) -> Dict[str, Any]:
    row: Dict[str, Any] = {k: None for k in ROW_KEYS}
    row["complianceFlags"] = []
    row["feeBreakdown"] = []
    row["notes"] = []
    row["bookingUrlCandidates"] = []
    row["isDemo"] = False
    row["auditedAt"] = now_iso()
    row.update(kw)
    return row


def error_row(code: str, hint: str, *, url: Optional[str] = None, status: str = STATUS_ERROR, **kw: Any) -> Dict[str, Any]:
    return blank_row(auditStatus=status, errorCode=code, hint=hint, sourceUrl=url, **kw)
