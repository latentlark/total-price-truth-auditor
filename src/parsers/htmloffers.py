"""Extract a price summary from server-rendered HTML by reading visible text lines.

Works on 'label + amount' layouts (tables, lists, definition lists, divs) because it flattens the page to
text lines and pairs each amount with the label on the same or the previous line.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import List, Optional, Tuple

from bs4 import BeautifulSoup

from ..classify import INCLUDED_RE, classify_label, clean_label, is_pretax_total_label, is_total_label
from ..models import KIND_FEE, KIND_TAX, LineItem, ParsedOffer
from ..money import Amount, find_amounts, strip_amounts

PER_NIGHT_RE = re.compile(r"(per\s+night|/\s*night|a\s+night|each\s+night|nightly|per\s+room\s+per\s+night)", re.I)
NIGHTS_RE = re.compile(r"\b(\d{1,2})\s*nights?\b", re.I)
HEADLINE_TAX_INCL_RE = re.compile(
    r"((prices?|rates?)\s+(are\s+|is\s+)?(all\s+)?(inclusive|include|includes|incl)\b|"
    r"\b(inc\.?|incl\.?|including)\s+vat\b|\bvat\s+(is\s+)?included\b)", re.I)
MAX_LINES = 4000


def _soup_lines(html: str) -> Tuple[BeautifulSoup, List[str]]:
    soup = BeautifulSoup(html, "html.parser")
    for t in soup(["script", "style", "noscript", "template", "svg", "head"]):
        t.decompose()
    text = soup.get_text("\n")
    lines: List[str] = []
    for raw in text.split("\n"):
        s = re.sub(r"\s+", " ", raw.replace("\xa0", " ")).strip()
        if s:
            lines.append(s)
        if len(lines) >= MAX_LINES:
            break
    return soup, lines


def page_title_name(html: str) -> Optional[str]:
    soup = BeautifulSoup(html, "html.parser")
    for sel in (("meta", {"property": "og:site_name"}), ("meta", {"property": "og:title"})):
        t = soup.find(*sel)
        if t and t.get("content"):
            return _clean_title(t["content"])
    h1 = soup.find("h1")
    if h1 and h1.get_text(strip=True):
        return _clean_title(h1.get_text(" ", strip=True))
    if soup.title and soup.title.string:
        return _clean_title(soup.title.string)
    return None


def _clean_title(t: str) -> Optional[str]:
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^(?:hotel\s+)?(?:book|booking|reservations?)\s+[|\u2013-]\s+", "", t, flags=re.I)
    t = re.split(r"\s+[|\u2013-]\s+(book|booking|reservations?|rooms?|official|your stay|select)", t, flags=re.I)[0].strip()
    if t.lower() in ("book", "booking", "book now", "reservations", "reservation", "availability"):
        return None
    return t[:120] or None


def _label_for(lines: List[str], i: int) -> str:
    line = lines[i]
    label = clean_label(PER_NIGHT_RE.sub(" ", strip_amounts(line)))
    if len(re.findall(r"[A-Za-z]", label)) >= 2:
        return label
    for j in (i - 1, i - 2):
        if j >= 0 and not find_amounts(lines[j]) and len(re.findall(r"[A-Za-z]", lines[j])) >= 2:
            return clean_label(PER_NIGHT_RE.sub(" ", lines[j]))
    return ""


def extract_html_offer(html: str, default_nights: Optional[int] = None) -> Optional[ParsedOffer]:
    soup, lines = _soup_lines(html)
    if not lines:
        return None
    offer = ParsedOffer(source="html")
    currencies: List[str] = []
    items: List[LineItem] = []
    totals: List[Decimal] = []
    nightly_candidates: List[Decimal] = []
    room_totals: List[Decimal] = []
    seen = set()
    per_night_items: List[LineItem] = []
    all_text = " ".join(lines)

    m = None
    for m in NIGHTS_RE.finditer(all_text):
        pass
    nights = int(m.group(1)) if m else default_nights
    offer.nights = nights

    for i, line in enumerate(lines):
        ams: List[Amount] = [a for a in find_amounts(line) if not a.negative]
        if not ams:
            continue
        amt = ams[-1]
        label = _label_for(lines, i)
        after = lines[i + 1] if i + 1 < len(lines) and not find_amounts(lines[i + 1]) else ""
        window = f"{label} {line} {after}"
        per_night = bool(PER_NIGHT_RE.search(window))
        if amt.currency:
            currencies.append(amt.currency)
        key = (label.lower(), str(amt.value))
        if key in seen:
            continue
        seen.add(key)

        if is_total_label(label):
            totals.append(amt.value)
            continue
        if is_pretax_total_label(label):
            room_totals.append(amt.value)
            continue
        kind = classify_label(label)
        if kind in ("optional", "discount", "other"):
            if kind == "other" and per_night and not label:
                nightly_candidates.append(amt.value)
            continue
        if kind == "room":
            if not offer.room_name and not per_night and nights and NIGHTS_RE.search(label):
                offer.room_name = re.split(r"[,(\-\u2013]\s*\d{1,2}\s*nights?", label, flags=re.I)[0].strip() or None
            if per_night:
                nightly_candidates.append(amt.value)
            else:
                room_totals.append(amt.value)
            continue
        value = amt.value * (nights or 1) if per_night else amt.value
        short_after = after if len(after.split()) <= 3 else ""
        included = bool(INCLUDED_RE.search(f"{label} {short_after}")) and "total" not in label.lower()
        li = LineItem(label=label, amount=value, kind=kind, included=included)
        items.append(li)
        if per_night:
            per_night_items.append(li)

    if not totals and not items and not nightly_candidates and not room_totals:
        return None
    # Drop a restated whole-stay line ("Resort fee $45 per night" then "Resort fee total $135").
    if per_night_items:
        pn_ids = {id(i) for i in per_night_items}
        pn_keys = {(i.kind, i.amount) for i in per_night_items}
        items = [i for i in items if id(i) in pn_ids or (i.kind, i.amount) not in pn_keys]
    offer.items = items
    offer.currency = max(set(currencies), key=currencies.count) if currencies else None
    if totals:
        offer.total = totals[-1]
        if len(set(totals)) > 1:
            offer.notes.append("MULTIPLE_TOTALS_FOUND: used the last total on the page")
    if nightly_candidates:
        offer.headline_nightly = min(nightly_candidates)
        if nights:
            offer.headline_total = offer.headline_nightly * nights
    if offer.headline_total is None and room_totals:
        offer.headline_total = room_totals[0]
        if nights:
            offer.headline_nightly = (room_totals[0] / nights)
    non_total_text = " ".join(l for l in lines if not l.lower().startswith("total"))
    if HEADLINE_TAX_INCL_RE.search(non_total_text):
        offer.headline_includes_taxes = True
    offer.hotel_name = page_title_name(html)
    return offer
