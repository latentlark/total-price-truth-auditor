"""Money parsing helpers. Pure functions, no I/O."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import List, Optional

_CODE = r"(?:GBP|USD|EUR|CAD|AUD|US\$|CA\$|AU\$|C\$|A\$)"
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?"
AMOUNT_RE = re.compile(
    rf"(?P<c1>{_CODE}|[£$€])\s?(?P<n1>{_NUM})(?!\d)"
    rf"|(?P<n2>{_NUM})\s?(?P<c2>GBP|USD|EUR|CAD|AUD|£|€)(?![A-Za-z])",
    re.IGNORECASE,
)

_CUR_MAP = {
    "£": "GBP", "$": "USD", "€": "EUR", "US$": "USD", "CA$": "CAD", "C$": "CAD", "AU$": "AUD", "A$": "AUD",
    "GBP": "GBP", "USD": "USD", "EUR": "EUR", "CAD": "CAD", "AUD": "AUD",
}


@dataclass(frozen=True)
class Amount:
    value: Decimal
    currency: Optional[str]
    start: int
    end: int
    negative: bool = False


def normalize_currency(token: Optional[str]) -> Optional[str]:
    if not token:
        return None
    t = token.strip().upper()
    return _CUR_MAP.get(t) or _CUR_MAP.get(token.strip())


def parse_number(text: str) -> Optional[Decimal]:
    """Parse '1,234.50', '1.234,50', '12,50', '567' into a Decimal. None if not numeric."""
    s = str(text).strip()
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        if re.fullmatch(r"\d{1,3}(,\d{3})+", s):
            s = s.replace(",", "")
        else:
            s = s.replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        return Decimal(s)
    except (InvalidOperation, ValueError):
        return None


def find_amounts(text: str) -> List[Amount]:
    out: List[Amount] = []
    for m in AMOUNT_RE.finditer(text):
        num = m.group("n1") or m.group("n2")
        cur = normalize_currency(m.group("c1") or m.group("c2"))
        val = parse_number(num)
        if val is None:
            continue
        pre = text[max(0, m.start() - 2):m.start()]
        neg = pre.rstrip().endswith(("-", "\u2212", "\u2013"))
        out.append(Amount(val, cur, m.start(), m.end(), neg))
    return out


def strip_amounts(text: str) -> str:
    return AMOUNT_RE.sub(" ", text)


def to_decimal(value) -> Optional[Decimal]:
    """Best-effort conversion of JSON-ish values (number, '£12.50', {'amount': 12.5}) to Decimal."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return Decimal(str(value))
        except InvalidOperation:
            return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, str):
        am = find_amounts(value)
        if am:
            return am[0].value
        return parse_number(value.strip())
    if isinstance(value, dict):
        for k in ("amount", "value", "total", "price", "gross", "amountAfterTax", "amountBeforeTax"):
            if k in value:
                d = to_decimal(value[k])
                if d is not None:
                    return d
    return None


def money(d: Optional[Decimal]) -> Optional[float]:
    if d is None:
        return None
    return float(d.quantize(Decimal("0.01")))
