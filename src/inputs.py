"""Input normalisation and URL safety checks. No I/O."""
from __future__ import annotations

import ipaddress
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

CURRENCIES = ("AUTO", "USD", "GBP", "EUR", "CAD", "AUD")
JURISDICTIONS = ("AUTO", "US", "UK")
DEFAULT_LEAD_DAYS = 30


@dataclass
class Config:
    mode: str = "demo"
    urls: List[str] = field(default_factory=list)
    check_in: Optional[date] = None
    nights: int = 2
    adults: int = 2
    currency: Optional[str] = None  # None means AUTO
    jurisdiction: str = "AUTO"
    authorized: bool = False
    max_urls: int = 50
    timeout_secs: int = 240
    errors: List[Tuple[str, str]] = field(default_factory=list)  # (errorCode, hint)


def _int(raw: Any, name: str, default: int, lo: int, hi: int, errors: List[Tuple[str, str]]) -> int:
    if raw is None or raw == "":
        return default
    try:
        v = int(raw)
    except (TypeError, ValueError):
        errors.append(("INVALID_INPUT", f"{name} must be a whole number between {lo} and {hi}."))
        return default
    if v < lo or v > hi:
        errors.append(("INVALID_INPUT", f"{name} must be between {lo} and {hi}, got {v}."))
        return default
    return v


def parse_config(raw: Optional[Dict[str, Any]], today: Optional[date] = None) -> Config:
    raw = raw if isinstance(raw, dict) else {}
    today = today or date.today()
    errors: List[Tuple[str, str]] = []
    cfg = Config()
    mode = str(raw.get("mode") or "demo").strip().lower()
    if mode not in ("demo", "audit"):
        errors.append(("INVALID_INPUT", f"mode must be 'demo' or 'audit', got '{mode[:20]}'."))
        mode = "demo"
    cfg.mode = mode
    urls = raw.get("urls") or []
    if isinstance(urls, str):
        urls = [u for u in re.split(r"[\s,]+", urls) if u]
    if isinstance(urls, list):
        out: List[str] = []
        for u in urls:
            if isinstance(u, dict):
                u = u.get("url")
            if isinstance(u, str) and u.strip():
                out.append(u.strip())
        cfg.urls = out
    else:
        errors.append(("INVALID_INPUT", "urls must be a list of hotel or booking page URLs."))
    cfg.nights = _int(raw.get("nights"), "nights", 2, 1, 30, errors)
    cfg.adults = _int(raw.get("adults"), "adults", 2, 1, 10, errors)
    cfg.max_urls = _int(raw.get("maxUrls"), "maxUrls", 50, 1, 1000, errors)
    cfg.timeout_secs = _int(raw.get("timeoutSecs"), "timeoutSecs", 240, 10, 3600, errors)
    cur = str(raw.get("currency") or "AUTO").upper()
    if cur not in CURRENCIES:
        errors.append(("INVALID_INPUT", f"currency must be one of {', '.join(CURRENCIES)}."))
        cur = "AUTO"
    cfg.currency = None if cur == "AUTO" else cur
    jur = str(raw.get("jurisdiction") or "AUTO").upper()
    if jur not in JURISDICTIONS:
        errors.append(("INVALID_INPUT", "jurisdiction must be AUTO, US or UK."))
        jur = "AUTO"
    cfg.jurisdiction = jur
    cfg.authorized = raw.get("authorizedSelfAudit") is True
    cin = raw.get("checkInDate")
    if cin in (None, ""):
        cfg.check_in = today + timedelta(days=DEFAULT_LEAD_DAYS)
    else:
        try:
            cfg.check_in = datetime.strptime(str(cin).strip()[:10], "%Y-%m-%d").date()
            if cfg.check_in < today and mode == "audit":
                errors.append(("INVALID_INPUT", "checkInDate is in the past. Use a future date (YYYY-MM-DD)."))
        except ValueError:
            errors.append(("INVALID_INPUT", "checkInDate must look like 2026-12-20 (YYYY-MM-DD)."))
            cfg.check_in = today + timedelta(days=DEFAULT_LEAD_DAYS)
    cfg.errors = errors
    return cfg


def normalize_url(url: str) -> Tuple[Optional[str], Optional[Tuple[str, str]]]:
    """Return (clean_url, None) or (None, (errorCode, hint)). Rejects non-http(s), credentials, private hosts."""
    u = url.strip()
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", u):
        u = "https://" + u
    try:
        parts = urlsplit(u)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None, ("INVALID_URL", "This is not a valid URL. Paste a full address such as https://booking.eu.guestline.app/HOTELCODE/")
    if parts.scheme not in ("http", "https"):
        return None, ("INVALID_URL", "Only http and https URLs are supported.")
    if not host:
        return None, ("INVALID_URL", "The URL has no valid host name.")
    if "." not in host and ":" not in host and host != "localhost":
        return None, ("INVALID_URL", "The URL has no valid host name.")
    if parts.username or parts.password:
        return None, ("INVALID_URL", "Remove the user name and password from the URL.")
    if _is_private_host(host):
        return None, ("URL_NOT_ALLOWED", "Local and private network addresses cannot be audited.")
    if port and port not in (80, 443):
        return None, ("URL_NOT_ALLOWED", "Only the standard web ports 80 and 443 are allowed.")
    clean = urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", parts.query, ""))
    return clean, None


def _is_private_host(host: str) -> bool:
    h = host.strip("[]").lower()
    if h in ("localhost",) or h.endswith((".local", ".internal", ".localhost", ".lan", ".home")):
        return True
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified


def dedupe_key(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.netloc}{p.path.rstrip('/')}?{p.query}".lower()
