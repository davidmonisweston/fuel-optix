import hashlib
import logging
import time
import requests
from requests.adapters import HTTPAdapter
import diskcache

log = logging.getLogger(__name__)

_cache = diskcache.Cache(".cache")
_base_url = "https://router.project-osrm.org"

# Shared session: pools TLS + TCP connections across the parallel OSRM calls.
_session = requests.Session()
_adapter = HTTPAdapter(pool_connections=4, pool_maxsize=16)
_session.mount("https://", _adapter)
_session.mount("http://", _adapter)


def init(base_url: str) -> None:
    global _base_url
    _base_url = base_url.rstrip("/")


def prewarm() -> None:
    """Open one trivial connection so the TLS handshake is paid before the
    first real search. Safe to call from a background thread; failures are
    swallowed (we'll just pay the handshake on the first user request)."""
    try:
        _session.get(f"{_base_url}/route/v1/driving/-0.1278,51.5074;-0.1372,50.8225",
                     params={"overview": "false"}, timeout=5)
    except Exception as exc:
        log.debug("OSRM pre-warm skipped: %s", exc)


def _osrm_get(url: str, params: dict, timeout: float = 5.0) -> requests.Response:
    """GET against OSRM with one retry on transient failure (timeout, 429, conn error).
    The public OSRM demo throttles cloud IPs unpredictably; a single retry rescues
    most candidate stations that would otherwise be silently dropped."""
    last_exc = None
    for attempt in range(2):
        try:
            r = _session.get(url, params=params, timeout=timeout)
            if r.status_code == 429:
                if attempt == 0:
                    time.sleep(0.4)
                    continue
                # fall through to _raise_for_osrm on second 429
            return r
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_exc = exc
            if attempt == 0:
                continue
            raise
    if last_exc:
        raise last_exc
    return r  # unreachable


# Grid size for cache keys. 5dp is ~1.1 m, so every browser-geolocation search
# produced a unique key and never reused a cached route; 3dp is ~111 m, which is
# well inside the error of "which forecourt is on my way" and lets nearby starts
# share a route. Postcode searches were already reusing cache (identical centroids).
_CACHE_KEY_DP = 3


def _cache_key(*coords: tuple[float, float]) -> str:
    parts = ";".join(f"{round(lon, _CACHE_KEY_DP)},{round(lat, _CACHE_KEY_DP)}"
                     for lat, lon in coords)
    return "osrm:" + hashlib.md5(parts.encode()).hexdigest()


def baseline_route(start: tuple[float, float], end: tuple[float, float]) -> dict:
    """Return {distance_m, duration_s, geometry (GeoJSON LineString)}."""
    key = _cache_key(start, end)
    cached = _cache.get(key)
    if cached:
        return cached

    lat0, lon0 = start
    lat1, lon1 = end
    coords = f"{lon0},{lat0};{lon1},{lat1}"
    url = f"{_base_url}/route/v1/driving/{coords}"
    r = _osrm_get(
        url,
        params={"overview": "full", "geometries": "geojson", "alternatives": "false", "steps": "false"},
        timeout=5,
    )
    _raise_for_osrm(r)
    data = r.json()
    route = data["routes"][0]
    result = {
        "distance_m": route["distance"],
        "duration_s": route["duration"],
        "geometry": route["geometry"],
        "waypoints": data.get("waypoints", []),
    }
    _cache.set(key, result, expire=86400)
    return result


def via_route(
    start: tuple[float, float],
    via: tuple[float, float],
    end: tuple[float, float],
) -> dict:
    """Return {distance_m, duration_s} for start → via → end."""
    key = _cache_key(start, via, end)
    cached = _cache.get(key)
    if cached:
        return cached

    lat0, lon0 = start
    latv, lonv = via
    lat1, lon1 = end
    coords = f"{lon0},{lat0};{lonv},{latv};{lon1},{lat1}"
    url = f"{_base_url}/route/v1/driving/{coords}"
    r = _osrm_get(url, params={"overview": "false"}, timeout=5)
    _raise_for_osrm(r)
    route = r.json()["routes"][0]
    result = {"distance_m": route["distance"], "duration_s": route["duration"]}
    _cache.set(key, result, expire=86400)
    return result


def oneway_route(
    start: tuple[float, float],
    end: tuple[float, float],
) -> dict:
    """Return {distance_m, duration_s} for a single-leg route (used in radius mode)."""
    key = _cache_key(start, end) + ":oneway"
    cached = _cache.get(key)
    if cached:
        return cached

    lat0, lon0 = start
    lat1, lon1 = end
    coords = f"{lon0},{lat0};{lon1},{lat1}"
    url = f"{_base_url}/route/v1/driving/{coords}"
    r = _osrm_get(url, params={"overview": "false"}, timeout=5)
    _raise_for_osrm(r)
    route = r.json()["routes"][0]
    result = {"distance_m": route["distance"], "duration_s": route["duration"]}
    _cache.set(key, result, expire=86400)
    return result


def _raise_for_osrm(r: requests.Response) -> None:
    if r.status_code == 429:
        raise RuntimeError("OSRM rate limited — try again in a moment")
    r.raise_for_status()
    body = r.json()
    if body.get("code") != "Ok":
        raise RuntimeError(f"OSRM error: {body.get('code')} — {body.get('message', '')}")
