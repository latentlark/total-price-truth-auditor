"""Turn a browser-rendered booking results page (visible text + the page's own read-only availability JSON)
into a ParsedOffer.

Guestline DBM: each rate card shows its price for the whole stay. After "Select", the "Your Booking" panel lists
the same room with a per-night breakdown, a "Total" and "Pay Now". The card price is the advertised price and the
panel total is the final price before guest details.
Net Affinity Launchpad: each room card is labelled "From / Total Price" with the stay price.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from .classify import classify_label
from .models import KIND_FEE, KIND_RESORT_FEE, KIND_SERVICE_CHARGE, KIND_TAX, KIND_TAX_AND_FEE, LineItem, ParsedOffer
from .money import find_amounts

PRICE_RE = re.compile(r"[\u00a3$\u20ac]|\b(GBP|USD|EUR)\b")
NO_AVAIL_RE = re.compile(r"(no available rooms|no availability|not available for the selected|no rooms available|"
                         r"there are no available|sold out)", re.I)
EXTRA_KINDS = (KIND_FEE, KIND_RESORT_FEE, KIND_SERVICE_CHARGE, KIND_TAX, KIND_TAX_AND_FEE)


@dataclass
class RenderedParse:
    offer: Optional[ParsedOffer]
    code: Optional[str] = None
    detail: str = ""


def _lines(text: str) -> List[str]:
    out = []
    for raw in (text or "").split("\n"):
        s = re.sub(r"\s+", " ", raw.replace("\xa0", " ")).strip()
        if s:
            out.append(s)
    return out


def _amount_only(line: str) -> Optional[Tuple[Decimal, Optional[str]]]:
    if not PRICE_RE.search(line):
        return None
    ams = [a for a in find_amounts(line) if not a.negative]
    if len(ams) != 1:
        return None
    rest = re.sub(r"[\d.,\s\u00a3$\u20ac]|GBP|USD|EUR", "", line)
    if rest:
        return None
    return ams[0].value, ams[0].currency


def _amount_after_label(lines: List[str], i: int, lookahead: int = 3) -> Optional[Tuple[Decimal, Optional[str]]]:
    """Amount on the same line after a label, or on one of the next lines if that line is only an amount."""
    tail = re.sub(r"^.*?(total|pay now)\s*:?", "", lines[i], flags=re.I)
    got = _amount_only(tail) if tail.strip() else None
    if got:
        return got
    for j in range(i + 1, min(len(lines), i + 1 + lookahead)):
        got = _amount_only(lines[j])
        if got:
            return got
        if re.search(r"[A-Za-z]{3}", lines[j]):
            return None
    return None


def _json(responses: List[Dict[str, Any]], needle: str) -> List[Any]:
    out = []
    for r in responses or []:
        if needle in r.get("url", ""):
            try:
                out.append(json.loads(r.get("body") or ""))
            except (ValueError, TypeError):
                pass
    return out


def _dec(v: Any) -> Optional[Decimal]:
    try:
        d = Decimal(str(v))
        return d if d > 0 else None
    except Exception:
        return None


# ---------------------------------------------------------------- Guestline

def parse_guestline(text: str, summary_text: str, responses: List[Dict[str, Any]], nights: int,
                    hotel_name: Optional[str] = None) -> RenderedParse:
    rooms_meta: Dict[str, str] = {}
    rates_meta: Dict[str, str] = {}
    for d in _json(responses, "/api/roomRates/"):
        if isinstance(d, dict):
            for r in d.get("rooms") or []:
                if isinstance(r, dict) and r.get("id"):
                    rooms_meta[str(r["id"])] = str(r.get("name") or r["id"])
            for r in d.get("ratePlans") or []:
                if isinstance(r, dict) and r.get("id"):
                    rates_meta[str(r["id"])] = str(r.get("name") or r["id"])

    quotes: List[Dict[str, Any]] = []
    saw_availability_response = False
    for d in _json(responses, "/enhanced"):
        if not isinstance(d, dict):
            continue
        saw_availability_response = True
        rooms = ((d.get("availabilities") or {}).get("rooms")) or []
        for r in rooms:
            if not isinstance(r, dict):
                continue
            prices = [p for p in (r.get("prices") or []) if isinstance(p, dict)]
            after = [_dec(p.get("amountAfterTaxMarkup") or p.get("amountAfterTax")) for p in prices]
            if not after or any(a is None for a in after):
                continue
            before = [_dec(p.get("amountBeforeTax")) for p in prices]
            quotes.append({
                "room": rooms_meta.get(str(r.get("roomId")), str(r.get("roomId"))),
                "rate": rates_meta.get(str(r.get("rateId")), str(r.get("rateId"))),
                "after": sum(after, Decimal("0")),
                "before": sum(before, Decimal("0")) if all(b is not None for b in before) else None,
                "currency": r.get("currencyCode"),
                "nights": len(prices),
            })

    lines = _lines(text)
    if not quotes:
        if NO_AVAIL_RE.search(text or "") or (saw_availability_response and not quotes):
            return RenderedParse(None, "NO_AVAILABILITY",
                                 "The booking page loaded but shows no available rooms for these dates and guests. "
                                 "Try other dates (checkInDate) or fewer adults.")
        # Fall back to prices visible on the rendered page.
        vis = _visible_stay_prices(lines)
        if not vis:
            return RenderedParse(None, "JS_RENDERED_NO_PRICES",
                                 "The browser rendered the page but no room price could be read.")
        cheapest = min(vis)
        offer = ParsedOffer(source="browser", hotel_name=hotel_name, headline_total=cheapest, total=cheapest,
                            nights=nights, currency=_currency_from_text(text))
        offer.notes.append("BROWSER_RENDERED: price read from the rendered results page")
        return RenderedParse(offer)

    quotes.sort(key=lambda q: q["after"])
    q = quotes[0]
    offer = ParsedOffer(source="browser", hotel_name=hotel_name, room_name=f"{q['room']} / {q['rate']}",
                        currency=q["currency"], nights=q["nights"] or nights)
    offer.headline_total = q["after"]
    offer.notes.append(f"BROWSER_RENDERED: cheapest of {len(quotes)} room rates on the Guestline results page")
    if q["before"] is not None and q["after"] - q["before"] > Decimal("0.02"):
        offer.items.append(LineItem(label="Taxes included in displayed price", amount=q["after"] - q["before"],
                                    kind=KIND_TAX, included=True))

    summary = _guestline_summary(summary_text)
    if summary:
        total, extras, currency = summary
        offer.total = total
        offer.items.extend(extras)
        if currency and not offer.currency:
            offer.currency = currency
        offer.notes.append("FINAL_TOTAL_FROM_BOOKING_SUMMARY: total read from the 'Your Booking' panel before guest details")
    else:
        offer.total = q["after"]
        offer.notes.append("BOOKING_SUMMARY_NOT_READ: final total taken from the rate price shown on the results page")
    return RenderedParse(offer)


def _visible_stay_prices(lines: List[str]) -> List[Decimal]:
    out = []
    for i, line in enumerate(lines):
        if re.search(r"total for stay|total price|per stay", line, re.I):
            got = _amount_after_label(lines, i)
            if got:
                out.append(got[0])
    return out


def _currency_from_text(text: str) -> Optional[str]:
    for a in find_amounts(text or ""):
        if a.currency:
            return a.currency
    if "\u00a3" in (text or ""):
        return "GBP"
    return None


def _guestline_summary(summary_text: str) -> Optional[Tuple[Decimal, List[LineItem], Optional[str]]]:
    lines = _lines(summary_text)
    try:
        start = next(i for i, l in enumerate(lines) if l.lower() == "your booking")
    except StopIteration:
        return None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].lower().startswith("continue booking"):
            end = j
            break
    block = lines[start:end]
    total = None
    currency = None
    extras: List[LineItem] = []
    in_breakdown = False
    for i, line in enumerate(block):
        low = line.lower()
        if low.startswith("per night breakdown"):
            in_breakdown = True
            continue
        if low == "total" or low.startswith("total ") or low.startswith("total:"):
            in_breakdown = False
            got = _amount_after_label(block, i)
            if got:
                total, currency = got[0], got[1] or currency
            continue
        if in_breakdown:
            if re.match(r"^\d{1,2}/\d{1,2}/\d{2,4}", line) or _amount_only(line):
                continue
            in_breakdown = False
        if not PRICE_RE.search(line) and i + 1 < len(block) and not PRICE_RE.search(block[i + 1]):
            continue
        if i == 0 or re.search(r"pay now|pay at|deposit|balance", low):
            continue
        kind = classify_label(line)
        if kind in EXTRA_KINDS:
            got = _amount_after_label(block, i, lookahead=1)
            if got and got[0] > 0:
                extras.append(LineItem(label=line[:80], amount=got[0], kind=kind, included=False))
    if total is None:
        for i, line in enumerate(block):
            if line.lower().startswith("pay now"):
                got = _amount_after_label(block, i)
                if got:
                    total, currency = got
                break
    if total is None:
        return None
    return total, extras, currency


NA_SKIP = ("INFO", "ADD", "HIDE RATES", "SHOW RATES", "SHOW", "RATES", "BOOK DIRECT BENEFITS", "INCLUDES BREAKFAST",
           "FREE PARKING", "... READ MORE", "READ MORE", "DISMISS")


# ---------------------------------------------------------------- Net Affinity

def parse_netaffinity(text: str, responses: List[Dict[str, Any]], nights: int,
                      hotel_name: Optional[str] = None) -> RenderedParse:
    lines = _lines(text)
    prices: List[Tuple[Decimal, Optional[str], Optional[str]]] = []
    label_total = False
    for i, line in enumerate(lines):
        if re.search(r"total price", line, re.I):
            label_total = True
            got = _amount_after_label(lines, i)
            if got:
                # Room cards put the room name above the price label (sometimes with "ONLY n LEFT" between).
                room = None
                for j in range(i - 1, max(-1, i - 4), -1):
                    cand = lines[j]
                    if re.search(r"only \d+ left", cand, re.I) or cand.upper() in NA_SKIP or _amount_only(cand):
                        continue
                    if re.search(r"total price", cand, re.I):
                        break
                    if len(cand) <= 80 and len(re.findall(r"[A-Za-z]", cand)) >= 3 and not re.search(r"[.!?]\s|read more", cand, re.I) \
                            and not re.match(r"^\d{1,2} [A-Za-z]{3} \d{4}$", cand) and cand.lower() not in ("guests", "guest"):
                        room = cand
                    break
                prices.append((got[0], got[1], room))
    # Package header prices repeat the cheapest room price; prefer entries that have a room name.
    if any(r for _, _, r in prices):
        prices = [t for t in prices if t[2]] or prices
    if not prices:
        searches = _json(responses, "accommodationStaySearch")
        if NO_AVAIL_RE.search(text or "") or (searches and not _na_has_availability(searches)):
            return RenderedParse(None, "NO_AVAILABILITY",
                                 "The booking page loaded but shows no available rooms for these dates. "
                                 "Try other dates (checkInDate).")
        return RenderedParse(None, "JS_RENDERED_NO_PRICES",
                             "The browser rendered the page but no room price could be read. Make sure the URL is the "
                             "hotel's Net Affinity booking page.")
    prices.sort(key=lambda t: t[0])
    amount, currency, room = prices[0]
    offer = ParsedOffer(source="browser", hotel_name=hotel_name, room_name=room, currency=currency or _currency_from_text(text),
                        nights=nights, headline_total=amount, total=amount)
    offer.notes.append(f"BROWSER_RENDERED: cheapest of {len(prices)} prices on the Net Affinity results page")
    if label_total:
        offer.notes.append("PAGE_LABELS_PRICE_AS_TOTAL: the results page labels the displayed price 'Total Price'")
    return RenderedParse(offer)


def _na_has_availability(searches: List[Any]) -> bool:
    for d in searches:
        data = d.get("data") if isinstance(d, dict) else None
        av = (data or {}).get("availabilities") if isinstance(data, dict) else None
        if av:
            return True
    return False
