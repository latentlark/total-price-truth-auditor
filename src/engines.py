"""Booking engine detection from URLs and page HTML.

Supported (price extraction implemented): guestline, netaffinity.
Everything else is recognised only so the Actor can say so clearly instead of guessing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Engine:
    id: str
    name: str
    supported: bool
    host_suffixes: Tuple[str, ...]
    html_markers: Tuple[str, ...]
    hint: str = ""


ENGINES: Dict[str, Engine] = {e.id: e for e in [
    Engine("guestline", "Guestline", True,
           ("guestline.app", "guestline.net", "rezlynx.com"),
           ("tag.guestline.net", "booking.eu.guestline.app", "guestline.app", "guestline-tag", "window.dbmdata")),
    Engine("netaffinity", "Net Affinity", True,
           ("netaffinity.io", "netaffinity.com"),
           ("app.netaffinity.io", "launchpad-bookings", "netaffinity.com", "netaffinity.io")),
    Engine("synxis", "SynXis (Sabre / Aven Hospitality)", False,
           ("synxis.com",),
           ("be.synxis.com", "gc.synxis.com", "controlcenter-p1.synxis.com", "synxis_hotel_id", "synxis"),
           "SynXis publishes a robots.txt that disallows automated access to its booking engine, and its APIs need "
           "vendor certification. Ask your Sabre or Aven Hospitality contact for a rate export, or audit the total "
           "price manually and compare."),
    Engine("mews", "Mews Booking Engine", False,
           ("mews.com",),
           ("app.mews.com/distributor", "mews.com/distributor", "mews-giftvoucher"),
           "Mews disallows automated access to its booking pages and documents anti-scraping protection. "
           "Use a Mews-registered client or the Mews APIs with Mews approval."),
    Engine("cloudbeds", "Cloudbeds", False,
           ("cloudbeds.com",),
           ("hotels.cloudbeds.com", "cloudbeds.com/widget", "cloudbeds.com/reservation"),
           "Cloudbeds terms restrict robots used for commercial purposes. Use the Cloudbeds API with property credentials."),
    Engine("siteminder", "SiteMinder (TheBookingButton / Direct Booking)", False,
           ("thebookingbutton.com", "direct-book.com", "siteminder.com"),
           ("thebookingbutton.com", "direct-book.com"),
           "SiteMinder restricts automated access in its website terms and its Direct Booking API needs keys issued to the property."),
    Engine("travelclick", "TravelClick iHotelier (Amadeus)", False,
           ("travelclick.com", "ihotelier.com"),
           ("reservations.travelclick.com", "api.travelclick.com", "ihotelier"),
           "The iHotelier terms of use forbid scraping, data mining and robots."),
    Engine("profitroom", "Profitroom", False,
           ("profitroom.com", "upperbooking.com", "profitroom.net"),
           ("upperbooking.com", "profitroom.com", "profitroom-js"),
           "Profitroom terms prohibit automated systems that collect information from its website. Ask Profitroom for a data export."),
    Engine("avvio", "Avvio (Booking Engine+)", False,
           ("avvio.com",),
           ("avvio.com", "avvioapp"),
           "No public terms or API were found for Avvio. Ask your Avvio contact for an export."),
    Engine("opera", "Oracle OPERA Cloud booking widget", False,
           ("oraclehospitality.us-ashburn-1.ocs.oraclecloud.com", "oraclecloud.com"),
           ("opera-wbe-sdk", "oraclehospitality"),
           "Oracle terms bar robots and scrapers without written permission."),
    Engine("hart", "Hart PMS (Cloud-Reservations)", False,
           ("cloud-reservations.net",),
           ("cloud-reservations.net", "/scripts/hart.js", "/scripts/wbe.js"),
           "Cloud-Reservations (Hart PMS) loads room rates dynamically via AJAX."),
    Engine("elina", "Elina PMS", False,
           ("elinapms.com",),
           ("elinapms.com",),
           "No public API or terms were reviewed for Elina PMS."),
]}

SUPPORTED_IDS = tuple(e.id for e in ENGINES.values() if e.supported)


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def detect_from_url(url: str) -> Optional[str]:
    """Engine id from the URL host, or None when the host says nothing (e.g. a hotel's own domain)."""
    host = _host(url)
    if not host:
        return None
    for eng in ENGINES.values():
        for suf in eng.host_suffixes:
            if host == suf or host.endswith("." + suf):
                return eng.id
    return None


def detect_from_html(html: str) -> List[Tuple[str, int]]:
    """All engines with markers in the HTML, strongest first (marker hit counts)."""
    low = html.lower()
    scores: List[Tuple[str, int]] = []
    for eng in ENGINES.values():
        n = sum(low.count(m) for m in eng.html_markers)
        if n:
            scores.append((eng.id, n))
    scores.sort(key=lambda t: -t[1])
    return scores


def pick_engine(url: str, html: Optional[str] = None) -> Tuple[Optional[str], List[str]]:
    """Return (engine id or None, all detected ids). URL host wins, then the strongest HTML marker."""
    by_url = detect_from_url(url)
    detected: List[str] = [by_url] if by_url else []
    if html:
        for eid, _ in detect_from_html(html):
            if eid not in detected:
                detected.append(eid)
    if by_url:
        return by_url, detected
    return (detected[0] if detected else None), detected


def find_booking_links(html: str, engine_id: str, limit: int = 5) -> List[str]:
    """Absolute booking URLs for the given engine found in href/src attributes."""
    import re
    eng = ENGINES.get(engine_id)
    if not eng:
        return []
    out: List[str] = []
    for m in re.finditer(r"""(?:href|src|action)\s*=\s*["'](https?://[^"'\s>]+)["']""", html, re.I):
        u = m.group(1).replace("&amp;", "&")
        path = u.split("?")[0].lower()
        if path.endswith((".js", ".css", ".png", ".jpg", ".svg", ".ico", ".woff", ".woff2")):
            continue
        if detect_from_url(u) == engine_id and u not in out:
            out.append(u)
            if len(out) >= limit:
                break
    return out
