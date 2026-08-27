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
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@app.get("/api/health")
def health():
    try:
        stations = fuel_finder.get_stations()
        n = len(stations)
    except Exception as exc:
        return jsonify({"error": str(exc)}), 503

    return jsonify({
        "stations_loaded": n,
        "fuel_finder_authed": bool(os.getenv("FUEL_FINDER_CLIENT_ID")),
    })


@app.post("/api/search")
def search():
    body = request.get_json(force=True)
    log.info("Search request: %s", body)

    try:
        start_coords, end_coords = _resolve_coords(body)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    max_detour = float(body.get("max_detour_minutes", 5))
    litres = float(body.get("litres", 40))
    mpg = float(body.get("mpg", 45))
    fuel_type = body.get("fuel_type", "E10").upper()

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


def _resolve_coords(body: dict) -> tuple:
    """Return (start_coords, end_coords | None) as (lat, lon) tuples."""
    # Direct coordinates take precedence (from browser geolocation)
    if body.get("start_coords"):
        sc = body["start_coords"]
        start = (float(sc["lat"]), float(sc["lon"]))
    elif body.get("start"):
        start = geocode.geocode(body["start"])
    else:
        raise ValueError("Provide 'start' address or 'start_coords'")

    end = None
    if body.get("end_coords"):
        ec = body["end_coords"]
        end = (float(ec["lat"]), float(ec["lon"]))
    elif body.get("end", "").strip():
        end = geocode.geocode(body["end"])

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
