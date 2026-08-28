import logging
import os
import threading
import time

from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory

import algorithm
import fuel_finder
import geocode
import routing

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger(__name__)

# ── Init modules from env ─────────────────────────────────────────────────────

geocode.init(
    os.getenv("NOMINATIM_USER_AGENT",
              "petrolprice-localhost/0.1")
)

routing.init(os.getenv("OSRM_BASE_URL", "https://router.project-osrm.org"))

fuel_finder.init(
    client_id=os.getenv("FUEL_FINDER_CLIENT_ID", ""),
    client_secret=os.getenv("FUEL_FINDER_CLIENT_SECRET", ""),
    base_url=os.getenv("FUEL_FINDER_BASE_URL", "https://www.developer.fuel-finder.service.gov.uk"),
    cache_ttl=int(os.getenv("CACHE_TTL_SECONDS", "600")),
)

# ── Pre-warm station cache in background so first search is instant ───────────

def _prewarm():
    try:
        log.info("Pre-warming station cache…")
        routing.prewarm()
        stations = fuel_finder.get_stations()
        log.info("Cache warm: %d stations ready", len(stations))
    except Exception as exc:
        log.warning("Pre-warm failed: %s", exc)

threading.Thread(target=_prewarm, daemon=True).start()

# ── Flask app ─────────────────────────────────────────────────────────────────

app = Flask(__name__, static_folder="static")


@app.get("/")
def index():
    resp = send_from_directory("static", "index.html")
    # Let Cloudflare hold the page at the edge while browsers still revalidate:
    #   max-age=0            browser re-checks every load (cheap 304)
    #   s-maxage=300         edge serves it for 5 min, so page views never reach
    #                        the origin's single worker
    #   stale-while-revalidate  a refresh happens in the background, not in the
    #                        visitor's request
    # Deploying index.html therefore takes up to 5 min to appear unless the edge
    # cache is purged — see CLAUDE.md.
    resp.headers["Cache-Control"] = "public, max-age=0, s-maxage=300, stale-while-revalidate=60"
    resp.headers.pop("Pragma", None)
    resp.headers.pop("Expires", None)
    return resp


@app.get("/api/health")
def health():
    try:
        stations = fuel_finder.get_stations()
        n = len(stations)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503

    age = fuel_finder.cache_age_seconds()
    resp = jsonify({
        "stations_loaded": n,
        "fuel_finder_authed": bool(os.getenv("FUEL_FINDER_CLIENT_ID")),
        # Age of the station data, so a wedged refresh is visible from outside
        # rather than silently serving stale prices.
        "data_age_seconds": round(age) if age is not None else None,
    })
    # Cheap and non-personal; 30s at the edge keeps status polling off the worker.
    resp.headers["Cache-Control"] = "public, max-age=0, s-maxage=30"
    return resp


@app.post("/api/search")
def search():
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "Request body must be a JSON object"}), 400
    log.info("Search request: %s", _loggable(body))

    try:
        start_coords, end_coords = _resolve_coords(body)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        max_detour = _num(body, "max_detour_minutes", 5, 1, 60)
        litres = _num(body, "litres", 40, 5, 200)
        mpg = _num(body, "mpg", 45, 10, 200)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    fuel_type = str(body.get("fuel_type", "E10")).upper()
    if fuel_type not in ("E10", "E5", "B7", "SDV"):
        return jsonify({"error": f"Unknown fuel type: {fuel_type}"}), 400

    try:
        stations = fuel_finder.get_stations()
    except Exception as exc:
        log.exception("Failed to load stations")
        return jsonify({"error": f"Could not load fuel price data: {exc}"}), 503

    try:
        t0 = time.perf_counter()
        result = algorithm.find_best_detours(
            start=start_coords,
            end=end_coords,
            stations=stations,
            max_detour_minutes=max_detour,
            litres=litres,
            mpg=mpg,
            fuel_type=fuel_type,
            baseline_route_fn=routing.baseline_route,
            via_route_fn=routing.via_route,
            oneway_route_fn=routing.oneway_route,
        )
        log.info("Search algorithm finished in %.2fs", time.perf_counter() - t0)
    except RuntimeError as exc:
        log.warning("Routing error: %s", exc)
        return jsonify({"error": str(exc)}), 503
    except Exception as exc:
        log.exception("Algorithm error")
        return jsonify({"error": f"Search failed: {exc}"}), 500

    result["resolved_start"] = {"lat": start_coords[0], "lon": start_coords[1]}
    result["resolved_end"] = {"lat": end_coords[0], "lon": end_coords[1]} if end_coords else None
    return jsonify(result)



def _loggable(body: dict) -> dict:
    """Strip precise location out of a request before it reaches the logs.

    The raw body was logged verbatim, so journald held entries like
    {'start_coords': {'lat': 51.451, 'lon': -0.13}, ...} — precise location data,
    which is personal data under UK GDPR, with no retention policy. Coordinates
    are coarsened to ~1 km and free-text start/end are reduced to their outward
    postcode, which is enough to debug a routing problem without keeping a record
    of where individuals were.
    """
    safe = {k: v for k, v in body.items() if k not in
            ("start", "end", "start_coords", "end_coords")}
    for key in ("start_coords", "end_coords"):
        c = body.get(key)
        if isinstance(c, dict):
            try:
                safe[key] = f"~{float(c['lat']):.2f},{float(c['lon']):.2f}"
            except (KeyError, TypeError, ValueError):
                safe[key] = "<malformed>"
    for key in ("start", "end"):
        v = body.get(key)
        if isinstance(v, str) and v.strip():
            safe[key] = v.strip().split()[0].upper()[:4] + "…"
    return safe


def _num(body: dict, key: str, default: float, lo: float, hi: float) -> float:
    """Coerce body[key] to a float within [lo, hi], or raise ValueError.

    Bounds mirror the range/number inputs in static/index.html, so no request the
    UI can produce is rejected. Without this, mpg=0 reached a division by zero and
    a non-numeric value raised an unhandled 500 with a Flask HTML error page.
    """
    raw = body.get(key, default)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number, got {raw!r}")
    if val != val or val in (float("inf"), float("-inf")):
        raise ValueError(f"{key} must be a finite number")
    if not (lo <= val <= hi):
        raise ValueError(f"{key} must be between {lo:g} and {hi:g}, got {val:g}")
    return val


MAX_QUERY_LEN = 200  # generous for a UK address; stops unbounded strings reaching Nominatim


def _place(body: dict, key: str) -> str:
    q = str(body.get(key, "")).strip()
    if len(q) > MAX_QUERY_LEN:
        raise ValueError(f"{key} is too long (max {MAX_QUERY_LEN} characters)")
    return q


def _coords(raw, key: str) -> tuple:
    """Validate a {lat, lon} pair and keep it inside the UK bounding box.

    Matches the bounds fuel_finder.py already applies to station data, so a
    request cannot ask OSRM to route across the planet. Without this a missing
    key raised KeyError, which _resolve_coords' caller does not catch.
    """
    if not isinstance(raw, dict):
        raise ValueError(f"{key} must be an object with lat and lon")
    try:
        lat, lon = float(raw["lat"]), float(raw["lon"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"{key} must contain numeric lat and lon")
    if not (49 < lat < 61 and -8 < lon < 2):
        raise ValueError(f"{key} is outside the UK")
    return lat, lon


def _resolve_coords(body: dict) -> tuple:
    """Return (start_coords, end_coords | None) as (lat, lon) tuples."""
    # Direct coordinates take precedence (from browser geolocation)
    if body.get("start_coords"):
        start = _coords(body["start_coords"], "start_coords")
    elif _place(body, "start"):
        start = geocode.geocode(_place(body, "start"))
    else:
        raise ValueError("Provide 'start' address or 'start_coords'")

    end = None
    if body.get("end_coords"):
        end = _coords(body["end_coords"], "end_coords")
    elif _place(body, "end"):
        end = geocode.geocode(_place(body, "end"))

    return start, end


if __name__ == "__main__":
    import pathlib
    import gen_cert

    debug = os.getenv("FLASK_DEBUG", "1") == "1"

    cert_file, key_file = pathlib.Path("cert.pem"), pathlib.Path("key.pem")
    if not cert_file.exists() or not key_file.exists():
        log.info("Generating self-signed TLS certificate…")
        gen_cert.generate()

    log.info("Starting petrolprice server at https://localhost:5000")
    log.info("On your phone open: https://%s:5000  (accept the certificate warning once)",
             __import__("socket").gethostbyname(__import__("socket").gethostname()))
    app.run(host="0.0.0.0", port=5000, debug=debug, ssl_context=(str(cert_file), str(key_file)))
