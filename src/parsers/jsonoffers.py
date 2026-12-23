"""Extract price offers from JSON embedded in the page (script JSON, JSON-LD, window.X = {...}).

Key names are matched against alias lists so several engine layouts work with one walker.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any, Dict, Iterator, List, Optional, Tuple

from ..classify import classify_label, INCLUDED_RE
from ..models import FEE_KINDS, KIND_FEE, KIND_TAX, LineItem, ParsedOffer, TAX_KINDS
from ..money import normalize_currency, to_decimal

TOTAL_KEYS = ("totalPrice", "grandTotal", "totalAmount", "totalCost", "totalAfterTax", "priceTotal", "total", "stayTotal")
BASE_KEYS = ("roomTotal", "roomRate", "baseRate", "basePrice", "subtotal", "subTotal", "amountBeforeTax",
             "roomCharge", "accommodationTotal", "headlinePrice", "rate", "price")
NIGHTLY_KEYS = ("nightlyRate", "ratePerNight", "averageNightlyRate", "avgNightlyRate", "perNight", "pricePerNight", "avgRate")
FEE_LIST_KEYS = ("fees", "mandatoryFees", "charges", "extras", "surcharges", "supplements", "additionalCharges")
TAX_LIST_KEYS = ("taxes", "taxBreakdown", "taxesAndFees", "taxLines")
TAX_NUM_KEYS = ("taxTotal", "totalTax", "taxAmount", "taxes", "vat", "vatAmount")
LABEL_KEYS = ("name", "description", "label", "title", "type", "code")
AMOUNT_KEYS = ("amount", "value", "price", "total", "cost")
CURRENCY_KEYS = ("currency", "currencyCode", "currencyIso")
NIGHTS_KEYS = ("nights", "numberOfNights", "lengthOfStay", "los")
ROOM_KEYS = ("roomName", "roomTypeName", "roomType", "name", "title")
HOTEL_KEYS = ("hotelName", "propertyName", "hotel")
TAX_INCL_KEYS = ("includesTax", "taxInclusive", "taxIncluded", "priceIncludesTax", "pricesIncludeTax")

_ASSIGN_RE = re.compile(r"(?:window\.[A-Za-z_$][\w$]*|var\s+[A-Za-z_$][\w$]*|const\s+[A-Za-z_$][\w$]*|let\s+[A-Za-z_$][\w$]*)\s*=\s*(?=[\[{])")
_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.I | re.S)

MAX_NODES = 60000
MAX_DEPTH = 14


def iter_json_blobs(html: str) -> Iterator[Any]:
    """Yield JSON values found in <script> tags (type JSON / ld+json) and in window.X = {...} assignments."""
    dec = json.JSONDecoder()
    for m in _SCRIPT_RE.finditer(html):
        attrs, body = m.group(1), m.group(2).strip()
        if not body:
            continue
        if re.search(r"type\s*=\s*[\"']application/(ld\+)?json[\"']", attrs, re.I) or body[0] in "{[":
            try:
                yield json.loads(body)
                continue
            except ValueError:
                pass
        for am in _ASSIGN_RE.finditer(body):
            try:
                val, _ = dec.raw_decode(body[am.end():])
            except ValueError:
                continue
            yield val


def _first(d: Dict[str, Any], keys: Tuple[str, ...]) -> Optional[Any]:
    for k in keys:
        if k in d and d[k] not in (None, "", [], {}):
            return d[k]
    return None


def _currency_of(d: Dict[str, Any], inherited: Optional[str]) -> Optional[str]:
    for k in CURRENCY_KEYS:
        v = d.get(k)
        if isinstance(v, str) and normalize_currency(v):
            return normalize_currency(v)
    for k in TOTAL_KEYS + BASE_KEYS:
        v = d.get(k)
        if isinstance(v, dict):
            for ck in CURRENCY_KEYS:
                cv = v.get(ck)
                if isinstance(cv, str) and normalize_currency(cv):
                    return normalize_currency(cv)
        elif isinstance(v, str):
            from ..money import find_amounts
            am = find_amounts(v)
            if am and am[0].currency:
                return am[0].currency
    return inherited


def _line_items(d: Dict[str, Any], nights: Optional[int]) -> List[LineItem]:
    items: List[LineItem] = []
    for key in FEE_LIST_KEYS + TAX_LIST_KEYS:
        lst = d.get(key)
        if isinstance(lst, dict):
            lst = [{"name": k, "amount": v} for k, v in lst.items()]
        if not isinstance(lst, list):
            continue
        is_tax_list = key in TAX_LIST_KEYS
        for el in lst:
            if not isinstance(el, dict):
                continue
            label = str(_first(el, LABEL_KEYS) or ("Taxes" if is_tax_list else "Fee"))
            type_hint = str(el.get("type") or "") if el.get("type") != label else ""
            amount = to_decimal(_first(el, AMOUNT_KEYS))
            if amount is None:
                continue
            if el.get("perNight") is True or str(el.get("frequency", "")).lower() in ("pernight", "per_night", "nightly"):
                amount = amount * (nights or 1)
            kind = classify_label(label, type_hint)
            if kind in ("optional", "discount"):
                continue
            if kind in ("room", "other"):
                kind = KIND_TAX if is_tax_list else KIND_FEE
            optional = el.get("optional") is True or el.get("isOptional") is True
            if optional and not (el.get("mandatory") is True or el.get("isMandatory") is True):
                continue
            included = bool(el.get("included") or el.get("isIncluded") or el.get("inclusive")) or bool(INCLUDED_RE.search(label))
            items.append(LineItem(label=label, amount=amount, kind=kind, included=included))
    for key in TAX_NUM_KEYS:
        v = d.get(key)
        if isinstance(v, (int, float, str, dict)) and not isinstance(v, bool) and not any(i.kind in TAX_KINDS for i in items):
            amt = to_decimal(v)
            if amt is not None:
                items.append(LineItem(label="Taxes", amount=amt, kind=KIND_TAX))
                break
    return items


def offer_from_dict(d: Dict[str, Any], inherited: Dict[str, Any]) -> Optional[ParsedOffer]:
    total = to_decimal(_first(d, TOTAL_KEYS))
    if total is None:
        return None
    nights_raw = _first(d, NIGHTS_KEYS)
    nights = int(nights_raw) if isinstance(nights_raw, (int, float, str)) and str(nights_raw).isdigit() else inherited.get("nights")
    nightly = to_decimal(_first(d, NIGHTLY_KEYS))
    base_val = None
    for k in BASE_KEYS:
        if k in d:
            base_val = to_decimal(d[k])
            if base_val is not None:
                break
    if base_val is None and nightly is None:
        return None
    items = _line_items(d, nights)
    headline_total = None
    if nightly is not None and nights:
        headline_total = nightly * nights
    elif base_val is not None:
        headline_total = base_val
    offer = ParsedOffer(
        hotel_name=(_first(d, HOTEL_KEYS) if isinstance(_first(d, HOTEL_KEYS), str) else inherited.get("hotel")),
        room_name=(_first(d, ROOM_KEYS) if isinstance(_first(d, ROOM_KEYS), str) else None),
        currency=_currency_of(d, inherited.get("currency")),
        nights=nights,
        headline_nightly=nightly if nightly is not None else (base_val / nights if (base_val is not None and nights) else None),
        headline_total=headline_total,
        items=items,
        total=total,
        source="json",
    )
    incl = _first(d, TAX_INCL_KEYS)
    if isinstance(incl, bool):
        offer.headline_includes_taxes = incl
    return offer


def _global_defaults(blob: Any) -> Dict[str, Any]:
    """First nights and currency found anywhere in the blob (search context often sits beside the offers)."""
    out: Dict[str, Any] = {}
    stack = [blob]
    seen = 0
    while stack and seen < 5000 and len(out) < 2:
        node = stack.pop(0)
        seen += 1
        if isinstance(node, dict):
            if "nights" not in out:
                nr = _first(node, NIGHTS_KEYS)
                if isinstance(nr, (int, float, str)) and str(nr).isdigit():
                    out["nights"] = int(nr)
            if "currency" not in out:
                for k in CURRENCY_KEYS:
                    if isinstance(node.get(k), str) and normalize_currency(node[k]):
                        out["currency"] = normalize_currency(node[k])
                        break
            stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
        elif isinstance(node, list):
            stack.extend(v for v in node if isinstance(v, (dict, list)))
    return out


def find_offers(blob: Any, default_nights: Optional[int] = None) -> List[ParsedOffer]:
    offers: List[ParsedOffer] = []
    seen = 0
    start_ctx = _global_defaults(blob)
    if default_nights and "nights" not in start_ctx:
        start_ctx["nights"] = default_nights
    stack: List[Tuple[Any, Dict[str, Any], int]] = [(blob, start_ctx, 0)]
    while stack and seen < MAX_NODES:
        node, inh, depth = stack.pop()
        seen += 1
        if depth > MAX_DEPTH:
            continue
        if isinstance(node, dict):
            inh2 = dict(inh)
            cur = _currency_of(node, inh.get("currency"))
            if cur:
                inh2["currency"] = cur
            for k in HOTEL_KEYS:
                if isinstance(node.get(k), str):
                    inh2["hotel"] = node[k]
            nr = _first(node, NIGHTS_KEYS)
            if isinstance(nr, (int, float, str)) and str(nr).isdigit():
                inh2["nights"] = int(nr)
            off = offer_from_dict(node, inh2)
            if off is not None:
                offers.append(off)
            for v in node.values():
                if isinstance(v, (dict, list)):
                    stack.append((v, inh2, depth + 1))
        elif isinstance(node, list):
            for v in node:
                if isinstance(v, (dict, list)):
                    stack.append((v, inh, depth + 1))
    return offers


_LD_TYPES = {"hotel", "lodgingbusiness", "resort", "bedandbreakfast", "hostel", "motel", "apartmenthotel"}


def jsonld_property(blobs: List[Any]) -> Tuple[Optional[str], Optional[str]]:
    """(hotel name, country hint 'US'/'UK'/None) from JSON-LD Hotel objects."""
    def walk(n: Any) -> Iterator[Dict[str, Any]]:
        if isinstance(n, dict):
            yield n
            for v in n.values():
                yield from walk(v)
        elif isinstance(n, list):
            for v in n:
                yield from walk(v)
    for blob in blobs:
        for d in walk(blob):
            t = d.get("@type")
            ts = [t] if isinstance(t, str) else (t if isinstance(t, list) else [])
            if any(isinstance(x, str) and x.lower() in _LD_TYPES for x in ts):
                name = d.get("name") if isinstance(d.get("name"), str) else None
                addr = d.get("address")
                country = None
                if isinstance(addr, dict):
                    c = addr.get("addressCountry")
                    if isinstance(c, dict):
                        c = c.get("name")
                    if isinstance(c, str):
                        country = country_hint(c)
                return name, country
    return None, None


def country_hint(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    t = text.strip().lower()
    if t in ("gb", "uk", "united kingdom", "great britain", "england", "scotland", "wales", "northern ireland"):
        return "UK"
    if t in ("us", "usa", "united states", "united states of america"):
        return "US"
    return None


def best_offer(offers: List[ParsedOffer]) -> Optional[ParsedOffer]:
    """The advertised offer: the one with the lowest headline total."""
    valid = [o for o in offers if o.headline_total is not None]
    if not valid:
        return None
    return min(valid, key=lambda o: o.headline_total)
