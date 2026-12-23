"""Engine adapter base: shared extraction pipeline with per-engine hints."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from ..models import ParsedOffer
from . import jsonoffers
from .htmloffers import extract_html_offer, page_title_name


@dataclass
class ExtractResult:
    offer: Optional[ParsedOffer]
    code: Optional[str] = None      # NO_PRICES_FOUND or JS_RENDERED_NO_PRICES when offer is None
    detail: str = ""
    hotel_name: Optional[str] = None
    country_hint: Optional[str] = None
    currency: Optional[str] = None


def _select_dbm_hotel(hotels: List[dict], url: Optional[str]) -> Optional[dict]:
    valid = [h for h in hotels if isinstance(h, dict)]
    if not valid:
        return None
    if url:
        try:
            qs = parse_qs(urlsplit(url).query)
            wanted = next((v.strip().lower() for k, vals in qs.items() if k.lower() == "hotel" for v in vals if v.strip()), None)
        except ValueError:
            wanted = None
        if wanted:
            for h in valid:
                hid = h.get("id")
                if isinstance(hid, str) and hid.strip().lower() == wanted:
                    return h
    return valid[0]


def extract_dbm_metadata(html: str, url: Optional[str] = None) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Extract (hotel_name, country_hint, currency) from Guestline DBM window.dbmData if present."""
    m = re.search(r"window\.dbmData\s*=\s*", html)
    if not m:
        return None, None, None
    start = html.find("{", m.end())
    if start == -1:
        return None, None, None
    try:
        data, _ = json.JSONDecoder().raw_decode(html, start)
    except json.JSONDecodeError:
        return None, None, None
    hotels = data.get("hotels") if isinstance(data, dict) else None
    if not isinstance(hotels, list):
        return None, None, None
    chosen = _select_dbm_hotel(hotels, url)
    if not chosen:
        return None, None, None
    name = chosen.get("name") if isinstance(chosen.get("name"), str) else None
    cc = (chosen.get("countryCode") or "").strip().upper() if isinstance(chosen.get("countryCode"), str) else ""
    country = "UK" if cc in ("GB", "UK") else ("US" if cc == "US" else None)
    cur = (chosen.get("defaultCurrency") or "").strip().upper() if isinstance(chosen.get("defaultCurrency"), str) else ""
    currency = cur if len(cur) == 3 and cur.isalpha() else None
    return name, country, currency


def _page_country_hint(html: str) -> Optional[str]:
    m = re.search(r'property=["\']og:locale["\']\s+content=["\']en[_-](GB|US)["\']', html, re.I)
    if m:
        return "UK" if m.group(1).upper() == "GB" else "US"
    return None


class EngineAdapter:
    engine_id = "generic"
    # Markers that mean prices are drawn in the browser by JavaScript (so plain HTTP cannot see them).
    dynamic_markers: tuple = ()

    def extract(self, html: str, default_nights: Optional[int] = None, url: Optional[str] = None) -> ExtractResult:
        blobs: List = list(jsonoffers.iter_json_blobs(html))
        name, country = jsonoffers.jsonld_property(blobs)
        dbm_name, dbm_country, dbm_currency = extract_dbm_metadata(html, url=url)
        meta_name = dbm_name or name or page_title_name(html)
        meta_country = dbm_country or country or _page_country_hint(html)

        offers: List[ParsedOffer] = []
        for b in blobs:
            offers.extend(jsonoffers.find_offers(b, default_nights))
        offer = jsonoffers.best_offer(offers)
        if offer is None:
            offer = extract_html_offer(html, default_nights)
            if offer is not None and offer.headline_total is None and offer.total is None:
                offer = None
        if offer is None:
            low = html.lower()
            if any(m in low for m in self.dynamic_markers):
                return ExtractResult(
                    None,
                    "JS_RENDERED_NO_PRICES",
                    "Prices on this page are drawn by JavaScript and are not in the HTML.",
                    hotel_name=meta_name,
                    country_hint=meta_country,
                    currency=dbm_currency,
                )
            return ExtractResult(
                None,
                "NO_PRICES_FOUND",
                "No price summary was found in the page HTML.",
                hotel_name=meta_name,
                country_hint=meta_country,
                currency=dbm_currency,
            )
        if not offer.hotel_name:
            offer.hotel_name = meta_name
        if meta_country and not offer.country_hint:
            offer.country_hint = meta_country
        if dbm_currency and not offer.currency:
            offer.currency = dbm_currency
        return ExtractResult(
            offer,
            hotel_name=offer.hotel_name,
            country_hint=offer.country_hint,
            currency=offer.currency,
        )
