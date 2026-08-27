import re
import logging
import requests
import diskcache

log = logging.getLogger(__name__)

_cache = diskcache.Cache(".cache")
_POSTCODE_RE = re.compile(r"^[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}$", re.IGNORECASE)
_NOMINATIM_UA = None  # set from env at import time via init()


def init(user_agent: str) -> None:
    global _NOMINATIM_UA
    _NOMINATIM_UA = user_agent


def geocode(query: str) -> tuple[float, float]:
    """Return (lat, lon) for a UK postcode or free-text address."""
    key = f"geo:{query.strip().upper()}"
    cached = _cache.get(key)
    if cached:
        return cached

    query = query.strip()
    if _POSTCODE_RE.match(query):
        coords = _geocode_postcode(query.replace(" ", "").upper())
    else:
        coords = _geocode_nominatim(query)

    _cache.set(key, coords, expire=30 * 86400)
    return coords


def _geocode_postcode(pc: str) -> tuple[float, float]:
    url = f"https://api.postcodes.io/postcodes/{pc}"
    r = requests.get(url, timeout=10)
    if r.status_code == 404:
        raise ValueError(f"Postcode not found: {pc}")
    r.raise_for_status()
    result = r.json()["result"]
    return result["latitude"], result["longitude"]


def _geocode_nominatim(query: str) -> tuple[float, float]:
    if not _NOMINATIM_UA:
        raise RuntimeError("geocode.init() not called")
    r = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 1, "countrycodes": "gb"},
        headers={"User-Agent": _NOMINATIM_UA},
        timeout=10,
    )
    r.raise_for_status()
    results = r.json()
    if not results:
        raise ValueError(f"Address not found: {query!r}")
    return float(results[0]["lat"]), float(results[0]["lon"])
