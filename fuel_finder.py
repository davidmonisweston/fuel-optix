"""
Fuel Finder data client.

Priority:
  1. OAuth API (if FUEL_FINDER_CLIENT_ID is set)
  2. Public CSV download from Fuel Finder service (requires discovery)
  3. CMA per-retailer JSON feeds (public, no auth — older scheme but still live)

All data is normalised to a list of station dicts:
  {site_id, brand, address, postcode, lat, lon,
   prices: {E10, E5, B7, SDV},  (float pence/litre or None)
   updated_at: str}
"""

import csv
import io
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import diskcache
import requests

log = logging.getLogger(__name__)

_cache = diskcache.Cache(".cache")
_lock = threading.Lock()

_client_id: Optional[str] = None
_client_secret: Optional[str] = None
_base_url: str = "https://api.fuelfinder.service.gov.uk"
_cache_ttl: int = 600

# CSV download discovery URL
_CSV_INFO_URL = "https://www.gov.uk/guidance/access-the-latest-fuel-prices-and-forecourt-data-via-api-or-email"
_CSV_DIRECT_URLS = [
    "https://www.developer.fuel-finder.service.gov.uk/csv/fuel-prices-data.csv",
    "https://assets.publishing.service.gov.uk/media/fuel-prices/fuel_prices_data.csv",
]


def init(client_id: str, client_secret: str, base_url: str, cache_ttl: int) -> None:
    global _client_id, _client_secret, _base_url, _cache_ttl
    _client_id = client_id or None
    _client_secret = client_secret or None
    _base_url = base_url.rstrip("/")
    _cache_ttl = max(cache_ttl, 300)  # never poll faster than 5 min (fair-use floor)


# Keys. The station list is stored WITHOUT an expiry so a stale copy survives to
# be served while a refresh runs; freshness is tracked by _FETCHED_AT_KEY instead.
_STATIONS_KEY = "stations"
_FETCHED_AT_KEY = "stations_fetched_at"
_REFRESH_LOCK_KEY = "stations_refresh_lock"

# Beyond this age, data is too old to serve: refresh synchronously instead.
_MAX_STALE_SECONDS = 4 * 3600

# How long a cold-start caller waits for another worker's in-flight fetch.
# A full fetch is ~70s; gunicorn's timeout is 120s, so stay under it.
_COLD_START_WAIT_SECONDS = 100

# In-process guard so one worker starts at most one refresh thread.
_refresh_thread_lock = threading.Lock()
_refreshing = False


def get_stations() -> list[dict]:
    """Return the station list, serving stale data rather than blocking on a refresh.

    A full fetch is ~70s (34 paginated API calls). It used to run inline whenever
    a request found the cache expired, which — with a single sync gunicorn worker —
    took the entire site down for over a minute every ~30 minutes. Now a stale copy
    is returned immediately and the refresh happens on a background thread.
    """
    cached = _cache.get(_STATIONS_KEY)
    age = cache_age_seconds()

    if cached:
        if age is not None and age >= _MAX_STALE_SECONDS:
            # Too stale to be honest about; the caller waits for real data.
            log.warning("Station data is %.0fs old (limit %ds) — refreshing synchronously",
                        age, _MAX_STALE_SECONDS)
            return _refresh_blocking()
        if age is None or age >= _cache_ttl:
            _start_background_refresh(age)
        return cached

    # Cold start: nothing cached at all, so this caller has to wait.
    log.info("No station cache present — fetching synchronously")
    return _refresh_blocking()


def cache_age_seconds() -> Optional[float]:
    """Seconds since the last successful fetch, or None if never fetched.

    Previously returned _cache.touch(), which yields a bool, not an age.
    """
    ts = _cache.get(_FETCHED_AT_KEY)
    if ts is None:
        return None
    try:
        return max(0.0, time.time() - float(ts))
    except (TypeError, ValueError):
        return None


def _start_background_refresh(age: Optional[float]) -> None:
    global _refreshing
    with _refresh_thread_lock:
        if _refreshing:
            return
        _refreshing = True
    log.info("Station data %s — refreshing in background, serving stale meanwhile",
             f"{age:.0f}s old" if age is not None else "of unknown age")
    threading.Thread(target=_background_refresh, daemon=True).start()


def _background_refresh() -> None:
    global _refreshing
    try:
        _refresh_locked()
    except Exception as exc:
        log.warning("Background station refresh failed (stale data still served): %s", exc)
    finally:
        with _refresh_thread_lock:
            _refreshing = False


def _refresh_blocking() -> list[dict]:
    """Fetch synchronously. Falls back to whatever is cached if the fetch fails."""
    try:
        return _refresh_locked()
    except Exception:
        cached = _cache.get(_STATIONS_KEY)
        if cached:
            log.exception("Synchronous refresh failed — falling back to stale data")
            return cached
        raise


def _refresh_locked() -> list[dict]:
    """Fetch and store, at most one refresh at a time across all worker processes.

    cache.add() is atomic and only succeeds when the key is absent, which makes it
    a cross-process mutex; _lock alone is per-process and would let several gunicorn
    workers stampede the upstream API. The expiry means a worker dying mid-refresh
    cannot wedge the lock permanently.
    """
    if not _cache.add(_REFRESH_LOCK_KEY, True, expire=600):
        cached = _cache.get(_STATIONS_KEY)
        if cached:
            log.info("Another refresh is already running — serving current data")
            return cached
        # Cold cache and someone else holds the lock: wait for their result rather
        # than erroring. This is the multi-worker cold-start case — without it,
        # every worker but one would 503 while the first fetch runs.
        deadline = time.time() + _COLD_START_WAIT_SECONDS
        while time.time() < deadline:
            time.sleep(0.5)
            cached = _cache.get(_STATIONS_KEY)
            if cached:
                log.info("Waited %.1fs for another worker's fetch",
                         _COLD_START_WAIT_SECONDS - (deadline - time.time()))
                return cached
        raise RuntimeError("Timed out waiting for an in-progress station refresh")

    try:
        # Someone may have refreshed while we were acquiring the lock.
        age = cache_age_seconds()
        cached = _cache.get(_STATIONS_KEY)
        if cached and age is not None and age < _cache_ttl:
            return cached

        t0 = time.time()
        stations = _fetch_stations()
        _cache.set(_STATIONS_KEY, stations)          # no expiry: keep a servable stale copy
        _cache.set(_FETCHED_AT_KEY, time.time())
        log.info("Station refresh complete: %d stations in %.1fs", len(stations), time.time() - t0)
        return stations
    finally:
        _cache.delete(_REFRESH_LOCK_KEY)


def _fetch_stations() -> list[dict]:
    if _client_id and _client_secret:
        try:
            return _fetch_via_api()
        except Exception as exc:
            log.warning("API fetch failed (%s), trying CSV fallback", exc)

    # Try Fuel Finder CSV (may be behind auth)
    try:
        return _fetch_via_csv()
    except Exception as exc:
        log.warning("CSV fallback failed (%s), trying CMA per-retailer feeds", exc)

    # Last resort: CMA per-retailer JSON feeds (public, no auth)
    return _fetch_via_cma_feeds()


# ── OAuth API path ────────────────────────────────────────────────────────────

def _get_token() -> str:
    cached = _cache.get("oauth_token")
    if cached:
        return cached

    token_url = f"{_base_url}/api/v1/oauth/generate_access_token"
    log.info("Fetching OAuth token from %s", token_url)

    # RFC 6749 form-encoded first, JSON fallback
    try:
        r = requests.post(
            token_url,
            data={"grant_type": "client_credentials",
                  "client_id": _client_id,
                  "client_secret": _client_secret},
            timeout=15,
        )
        if r.status_code in (400, 415):
            r = requests.post(
                token_url,
                json={"grant_type": "client_credentials",
                      "client_id": _client_id,
                      "client_secret": _client_secret},
                timeout=15,
            )
        r.raise_for_status()
    except requests.HTTPError as exc:
        raise RuntimeError(
            f"Token request failed {exc.response.status_code}: {exc.response.text[:200]}"
        ) from exc

    body = r.json()
    payload = _unwrap(body)
    token = payload.get("access_token") or payload.get("token")
    if not token:
        raise RuntimeError(f"No access_token in response: {list(payload.keys())} (raw keys: {list(body.keys())})")

    expires_in = int(payload.get("expires_in", 3600))
    _cache.set("oauth_token", token, expire=max(60, expires_in - 60))
    return token


def _unwrap(body):
    """Fuel Finder wraps responses as {success, data, message, error}.
    Unwrap to the inner payload; fall back to body if not wrapped."""
    if isinstance(body, dict) and "data" in body and ("success" in body or "message" in body):
        return body["data"]
    return body


def _api_get(path: str) -> dict | list | None:
    """GET against the Fuel Finder API. Returns the unwrapped payload, or None on 404
    (used by batch loops to detect end-of-pages)."""
    token = _get_token()
    url = f"{_base_url}{path}"
    r = requests.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=30)
    if r.status_code == 404:
        return None
    if r.status_code in (401, 403):
        _cache.delete("oauth_token")
        raise RuntimeError(f"{r.status_code} {r.reason} — check client credentials")
    r.raise_for_status()
    return _unwrap(r.json())


# Map Fuel Finder fuel_type strings to the app's internal codes.
_FUEL_TYPE_MAP = {
    "E10":          "E10",
    "E5":           "E5",
    "B7_STANDARD":  "B7",
    "B7_PREMIUM":   "SDV",
    # B10 / HVO are returned by the API but not exposed in this app's UI.
}

# Drop prices not updated in this many days (stale/non-compliant retailers).
_MAX_PRICE_AGE_DAYS = 30


def _parse_iso(ts: str) -> Optional[datetime]:
    """Parse an ISO 8601 timestamp ending in 'Z' or with offset; return None on failure."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _fetch_via_api() -> list[dict]:
    """Pull all batches from /api/v1/pfs + /api/v1/pfs/fuel-prices and merge."""
    log.info("Fetching stations from Fuel Finder API")
    stations_raw = _fetch_all_batches("/api/v1/pfs")
    prices_raw = _fetch_all_batches("/api/v1/pfs/fuel-prices")

    if stations_raw:
        log.info("API sample station: %.300s", str(stations_raw[0]))
    if prices_raw:
        log.info("API sample price: %.300s", str(prices_raw[0]))

    price_map = _build_price_map(prices_raw)

    stations = []
    for raw in stations_raw:
        try:
            s = _normalise_api_station(raw, price_map)
            if s:
                stations.append(s)
        except Exception as exc:
            log.debug("Skipping malformed station: %s", exc)

    log.info("Loaded %d stations from API (%d raw, %d with prices)",
             len(stations), len(stations_raw), len(price_map))
    return stations


def _fetch_all_batches(path: str, page_size: int = 500) -> list:
    out = []
    batch = 1
    while True:
        sep = "&" if "?" in path else "?"
        page = _api_get(f"{path}{sep}batch-number={batch}")
        if not isinstance(page, list) or not page:
            break
        out.extend(page)
        if len(page) < page_size:
            break
        batch += 1
        if batch > 50:  # safety cap (~25k stations)
            log.warning("batch loop exceeded safety cap at %s", path)
            break
    log.info("  %s: fetched %d records across %d batches", path, len(out), batch)
    return out


def _build_price_map(prices_raw: list) -> dict:
    """Map node_id → {prices: {E10,E5,B7,SDV}, updated: {E10,E5,B7,SDV}}.
    Drops any individual price not updated within _MAX_PRICE_AGE_DAYS so stale
    retailer feeds don't mislead users into chasing 88-day-old data."""
    price_map = {}
    cutoff = datetime.now(timezone.utc) - timedelta(days=_MAX_PRICE_AGE_DAYS)
    dropped = 0
    for record in prices_raw:
        nid = record.get("node_id") or record.get("site_id") or record.get("id")
        if not nid:
            continue
        prices = {"E10": None, "E5": None, "B7": None, "SDV": None}
        updated = {"E10": None, "E5": None, "B7": None, "SDV": None}
        for fp in record.get("fuel_prices", []):
            internal = _FUEL_TYPE_MAP.get(fp.get("fuel_type"))
            if not internal:
                continue
            ts = _parse_iso(fp.get("price_last_updated"))
            if ts is None or ts < cutoff:
                dropped += 1
                continue
            prices[internal] = _pence(fp.get("price"))
            updated[internal] = fp.get("price_last_updated")
        price_map[str(nid)] = {"prices": prices, "updated": updated}
    if dropped:
        log.info("Dropped %d stale price entries (>%dd old)", dropped, _MAX_PRICE_AGE_DAYS)
    return price_map


def _normalise_api_station(raw: dict, price_map: dict) -> Optional[dict]:
    nid = raw.get("node_id") or raw.get("site_id") or raw.get("id")
    if not nid:
        return None

    if raw.get("permanent_closure") or raw.get("temporary_closure"):
        return None

    loc = raw.get("location") or {}
    try:
        lat = float(loc.get("latitude"))
        lon = float(loc.get("longitude"))
    except (TypeError, ValueError):
        return None
    if not (49 < lat < 61 and -8 < lon < 2):
        return None

    addr_parts = [loc.get("address_line_1"), loc.get("address_line_2"), loc.get("city")]
    address = ", ".join(p for p in addr_parts if p)

    entry = price_map.get(str(nid), {})
    return {
        "site_id": str(nid),
        "brand": raw.get("brand_name") or raw.get("trading_name") or "Unknown",
        "address": address,
        "postcode": loc.get("postcode") or "",
        "lat": lat,
        "lon": lon,
        "prices": entry.get("prices") or {"E10": None, "E5": None, "B7": None, "SDV": None},
        "prices_updated_at": entry.get("updated") or {"E10": None, "E5": None, "B7": None, "SDV": None},
        "updated_at": "",
    }


def _pence(v) -> Optional[float]:
    if v is None:
        return None
    f = float(v)
    return f if f > 0 else None


# ── CSV fallback path ─────────────────────────────────────────────────────────

def _fetch_via_csv() -> list[dict]:
    log.info("Using CSV fallback (no API credentials)")
    text = _download_csv()
    return _parse_csv(text)


def _download_csv() -> str:
    # Try known direct URLs first
    for url in _CSV_DIRECT_URLS:
        try:
            r = requests.get(url, timeout=20, headers={"Accept": "text/csv,*/*"})
            if r.status_code == 200 and "," in r.text[:200]:
                log.info("Downloaded CSV from %s (%d bytes)", url, len(r.text))
                return r.text
        except Exception:
            pass

    # Discover from gov.uk page
    try:
        r = requests.get(_CSV_INFO_URL, timeout=15)
        r.raise_for_status()
        urls = re.findall(r'href="([^"]+\.csv[^"]*)"', r.text)
        for href in urls:
            if not href.startswith("http"):
                href = "https://www.gov.uk" + href
            try:
                rc = requests.get(href, timeout=20)
                if rc.status_code == 200 and "," in rc.text[:200]:
                    log.info("Downloaded CSV from discovered URL %s", href)
                    return rc.text
            except Exception:
                pass
    except Exception:
        pass

    raise RuntimeError(
        "Could not download fuel price CSV. "
        "Either set FUEL_FINDER_CLIENT_ID/SECRET, or visit "
        f"{_CSV_INFO_URL} to find the download link and set CSV_URL in .env."
    )


def _parse_csv(text: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text))
    stations = []
    fieldnames = None
    for i, row in enumerate(reader):
        if fieldnames is None:
            fieldnames = list(row.keys())
            log.info("CSV columns: %s", fieldnames)
        try:
            s = _normalise_csv_row(row)
            if s:
                stations.append(s)
        except Exception as exc:
            log.debug("Skipping CSV row %d: %s", i, exc)
    log.info("Loaded %d stations from CSV", len(stations))
    return stations


def _normalise_csv_row(row: dict) -> Optional[dict]:
    # Field names vary — try several conventions
    def g(*keys):
        for k in keys:
            v = row.get(k) or row.get(k.lower()) or row.get(k.upper())
            if v not in (None, ""):
                return v
        return None

    lat_str = g("latitude", "lat", "Latitude")
    lon_str = g("longitude", "lon", "Longitude", "lng")
    if not lat_str or not lon_str:
        return None

    lat, lon = float(lat_str), float(lon_str)
    if not (49 < lat < 61 and -8 < lon < 2):
        return None

    def price(key_e10, key_e5=None, key_b7=None, key_sdv=None):
        return {
            "E10": _pence(g("E10", "e10", key_e10, "unleaded", "petrol")),
            "E5": _pence(g("E5", "e5", key_e5 or "", "premium_unleaded")),
            "B7": _pence(g("B7", "b7", key_b7 or "", "diesel")),
            "SDV": _pence(g("SDV", "sdv", key_sdv or "", "super_diesel")),
        }

    return {
        "site_id": g("site_id", "id", "SiteId", "node_id"),
        "brand": g("brand", "Brand", "operator", "company") or "Unknown",
        "address": g("address", "Address", "street", "street_address") or "",
        "postcode": g("postcode", "Postcode", "post_code") or "",
        "lat": lat,
        "lon": lon,
        "prices": price("E10"),
        "updated_at": g("updated_at", "last_updated", "date") or "",
    }


# ── CMA per-retailer JSON feeds (public fallback) ─────────────────────────────

_CMA_FEEDS = [
    ("Asda",        "https://storelocator.asda.com/fuel_prices_data.json"),
    ("Tesco",       "https://www.tesco.com/fuel_prices/fuel_prices_data.json"),
    ("Morrisons",   "https://www.morrisons.com/fuel-prices/fuel.json"),
    ("BP",          "https://www.bp.com/en_gb/united-kingdom/home/fuelprices/fuel_prices_data.json"),
    ("MFG",         "https://fuel.motorfuelgroup.com/fuel_prices_data.json"),
    ("Sainsbury's", "https://api.sainsburys.co.uk/v1/exports/latest/fuel_prices_data.json"),
    ("JET",         "https://jetlocal.co.uk/fuel_prices_data.json"),
    ("Rontec",      "https://www.rontec-servicestations.co.uk/fuel-prices/data/fuel_prices_data.json"),
    ("Ascona",      "https://fuelprices.asconagroup.co.uk/newfuel.json"),
    ("Esso",        "https://fuelprices.esso.co.uk/latestdata.json"),
    ("SGN",         "https://www.sgnretail.uk/files/data/SGN_daily_fuel_prices.json"),
]


def _fetch_via_cma_feeds() -> list[dict]:
    log.info("Fetching %d CMA feeds in parallel…", len(_CMA_FEEDS))

    def _fetch_one(brand_url):
        brand, url = brand_url
        r = requests.get(url, timeout=15, headers={"User-Agent": "petrolprice-localhost/0.1"})
        r.raise_for_status()
        data = r.json()
        raw_list = data.get("stations") or data.get("S") or []
        stations = [s for raw in raw_list for s in [_normalise_cma_station(raw, brand)] if s]
        log.info("  %s: %d stations", brand, len(stations))
        return stations

    from concurrent.futures import ThreadPoolExecutor, as_completed
    all_stations = []
    with ThreadPoolExecutor(max_workers=len(_CMA_FEEDS)) as pool:
        futures = {pool.submit(_fetch_one, item): item[0] for item in _CMA_FEEDS}
        for future in as_completed(futures):
            brand = futures[future]
            try:
                all_stations.extend(future.result())
            except Exception as exc:
                log.warning("  %s feed failed: %s", brand, exc)

    if not all_stations:
        raise RuntimeError(
            "All data sources failed. Check your internet connection or set "
            "FUEL_FINDER_CLIENT_ID/SECRET in .env."
        )
    log.info("CMA feeds total: %d stations", len(all_stations))
    return all_stations


def _normalise_cma_station(raw: dict, default_brand: str) -> Optional[dict]:
    loc = raw.get("location") or {}
    lat = _float(loc.get("latitude") or raw.get("latitude") or raw.get("lat"))
    lon = _float(loc.get("longitude") or raw.get("longitude") or raw.get("lon"))
    if lat is None or lon is None:
        return None
    if not (49 < lat < 61 and -8 < lon < 2):
        return None

    prices_raw = raw.get("prices") or {}
    return {
        "site_id": str(raw.get("site_id") or raw.get("id") or ""),
        "brand": raw.get("brand") or default_brand,
        "address": raw.get("address") or "",
        "postcode": raw.get("postcode") or "",
        "lat": lat,
        "lon": lon,
        "prices": {
            "E10": _pence(prices_raw.get("E10")),
            "E5":  _pence(prices_raw.get("E5")),
            "B7":  _pence(prices_raw.get("B7")),
            "SDV": _pence(prices_raw.get("SDV")),
        },
        "updated_at": raw.get("last_updated") or "",
    }


def _float(v) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (ValueError, TypeError):
        return None
