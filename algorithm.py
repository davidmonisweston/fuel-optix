"""
Detour-search algorithm.

Callable signature for routing_fn:
  baseline_route(start, end) → {distance_m, duration_s, geometry}
  via_route(start, via, end) → {distance_m, duration_s}
  oneway_route(start, end) → {distance_m, duration_s}
"""

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from heapq import nlargest
from statistics import median
from typing import Callable, Optional

log = logging.getLogger(__name__)

MPG_TO_KMPL = 0.354006  # 1 mpg = 0.354006 km/litre


def find_best_detours(
    start: tuple[float, float],
    end: Optional[tuple[float, float]],
    stations: list[dict],
    max_detour_minutes: float,
    litres: float,
    mpg: float,
    fuel_type: str,
    baseline_route_fn: Callable,
    via_route_fn: Callable,
    oneway_route_fn: Callable,
    max_candidates: int = 10,
) -> dict:
    """
    Return {baseline, results, route_geometry}.

    baseline = {cost_p, distance_km, duration_min} or None (radius mode)
    results  = list of ≤10 dicts sorted by total_cost_p ascending
    """
    kmpl = mpg * MPG_TO_KMPL

    # Filter to stations with the requested fuel
    candidates = [s for s in stations if s["prices"].get(fuel_type) is not None]
    log.info("%d stations have %s prices", len(candidates), fuel_type)

    if end is not None:
        return _route_mode(
            start, end, candidates, max_detour_minutes, litres, kmpl, fuel_type,
            baseline_route_fn, via_route_fn, max_candidates,
        )
    else:
        return _radius_mode(
            start, candidates, max_detour_minutes, litres, kmpl, fuel_type,
            oneway_route_fn, max_candidates,
        )


# ── Mode A: route mode ────────────────────────────────────────────────────────

def _route_mode(
    start, end, candidates, max_detour_minutes, litres, kmpl, fuel_type,
    baseline_route_fn, via_route_fn, max_candidates,
) -> dict:
    baseline = baseline_route_fn(start, end)
    geom = baseline["geometry"]
    polyline = _extract_polyline(geom)
    baseline_dist_m = baseline["distance_m"]
    baseline_dur_s = baseline["duration_s"]

    # bbox + buffer filter
    buffer_km = max(2.0, (max_detour_minutes / 60) * 50 / 2)
    bbox = _expanded_bbox(_polyline_bbox(polyline), buffer_km)
    bbox_candidates = [s for s in candidates if _in_bbox(s["lat"], s["lon"], bbox)]
    log.info("%d stations in bbox+%dkm", len(bbox_candidates), int(buffer_km))

    # perp-distance filter (vectorised: equirectangular projection, no trig in inner loop)
    perp_candidates = _perp_filter(polyline, bbox_candidates, buffer_km)
    log.info("%d stations within perpendicular buffer", len(perp_candidates))

    if not perp_candidates:
        prices = [s["prices"][fuel_type] for s in candidates]
        med = median(prices) if prices else 0
        return {
            "baseline": {
                "cost_p": litres * med,
                "distance_km": baseline_dist_m / 1000,
                "duration_min": baseline_dur_s / 60,
            },
            "route_geometry": geom,
            "results": [],
        }

    # Heuristic score to limit OSRM calls
    prices_all = [s["prices"][fuel_type] for _, s in perp_candidates]
    med_price = median(prices_all)

    scored = []
    for perp, s in perp_candidates:
        price = s["prices"][fuel_type]
        heuristic = (med_price - price) * litres - (2 * perp / kmpl) * price
        scored.append((heuristic, perp, s))

    top = nlargest(max_candidates, scored, key=lambda x: x[0])
    log.info("Routing %d candidate stations in parallel", len(top))

    def _route_one(args):
        perp, s = args
        via = via_route_fn(start, (s["lat"], s["lon"]), end)
        return perp, s, via

    results = []
    routing_failed = 0
    t0 = time.perf_counter()
    # Concurrency capped at 4 to reduce rate-limit bursts on the public OSRM
    # demo. Higher values caused most candidates to be silently dropped.
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(_route_one, (perp, s)): s for _, perp, s in top}
        for future in as_completed(futures):
            s = futures[future]
            try:
                perp, s, via = future.result()
                extra_km = (via["distance_m"] - baseline_dist_m) / 1000
                extra_min = (via["duration_s"] - baseline_dur_s) / 60
                if extra_km < 0 or extra_min > max_detour_minutes:
                    continue
                price = s["prices"][fuel_type]
                detour_fuel_p = (extra_km / kmpl) * price
                total_cost_p = litres * price + detour_fuel_p
                results.append({
                    **_station_public(s, fuel_type),
                    "extra_km": round(extra_km, 2),
                    "extra_min": round(extra_min, 1),
                    "detour_fuel_cost_p": round(detour_fuel_p, 1),
                    "total_cost_p": round(total_cost_p, 1),
                    "perp_km": round(perp, 2),
                })
            except Exception as exc:
                routing_failed += 1
                log.debug("Routing failed for %s: %s", s.get("site_id"), exc)
    log.info("Candidate routing finished in %.2fs; %d ok, %d failed of %d attempted",
             time.perf_counter() - t0, len(results), routing_failed, len(top))

    results.sort(key=lambda r: r["total_cost_p"])
    baseline_cost_p = litres * med_price
    for r in results:
        r["saving_p"] = round(baseline_cost_p - r["total_cost_p"], 1)

    return {
        "baseline": {
            "cost_p": round(baseline_cost_p, 1),
            "median_price": round(med_price, 1),
            "distance_km": round(baseline_dist_m / 1000, 1),
            "duration_min": round(baseline_dur_s / 60, 1),
        },
        "route_geometry": geom,
        "results": results[:10],
        "routing_attempted": len(top),
        "routing_failed": routing_failed,
    }


# ── Mode B: radius mode ───────────────────────────────────────────────────────

def _radius_mode(
    start, candidates, max_detour_minutes, litres, kmpl, fuel_type,
    oneway_route_fn, max_candidates,
) -> dict:
    # Quick haversine pre-filter: max_detour_minutes/2 one-way at 50 km/h
    radius_km = max(2.0, (max_detour_minutes / 60 / 2) * 50)
    nearby = []
    for s in candidates:
        dist = haversine(start[0], start[1], s["lat"], s["lon"])
        if dist <= radius_km:
            nearby.append((dist, s))
    log.info("%d stations within %.1f km radius", len(nearby), radius_km)

    prices_all = [s["prices"][fuel_type] for _, s in nearby]
    med_price = median(prices_all) if prices_all else 0

    # Heuristic score
    scored = []
    for dist, s in nearby:
        price = s["prices"][fuel_type]
        heuristic = (med_price - price) * litres - (2 * dist / kmpl) * price
        scored.append((heuristic, dist, s))
    top = nlargest(max_candidates, scored, key=lambda x: x[0])
    log.info("Routing %d candidate stations in parallel (radius mode)", len(top))

    def _route_one_radius(args):
        dist, s = args
        leg = oneway_route_fn(start, (s["lat"], s["lon"]))
        return dist, s, leg

    results = []
    routing_failed = 0
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(_route_one_radius, (dist, s)): s for _, dist, s in top}
        for future in as_completed(futures):
            s = futures[future]
            try:
                dist, s, leg = future.result()
                one_way_km = leg["distance_m"] / 1000
                one_way_min = leg["duration_s"] / 60
                if one_way_min * 2 > max_detour_minutes:
                    continue
                price = s["prices"][fuel_type]
                detour_fuel_p = (2 * one_way_km / kmpl) * price
                total_cost_p = litres * price + detour_fuel_p
                results.append({
                    **_station_public(s, fuel_type),
                    "extra_km": round(2 * one_way_km, 2),
                    "extra_min": round(2 * one_way_min, 1),
                    "detour_fuel_cost_p": round(detour_fuel_p, 1),
                    "total_cost_p": round(total_cost_p, 1),
                    "perp_km": round(dist, 2),
                })
            except Exception as exc:
                routing_failed += 1
                log.debug("Routing failed for %s: %s", s.get("site_id"), exc)
    log.info("Candidate routing finished in %.2fs; %d ok, %d failed of %d attempted (radius)",
             time.perf_counter() - t0, len(results), routing_failed, len(top))

    results.sort(key=lambda r: r["total_cost_p"])
    baseline_cost_p = litres * med_price
    for r in results:
        r["saving_p"] = round(baseline_cost_p - r["total_cost_p"], 1)

    return {
        "baseline": None,
        "route_geometry": None,
        "results": results[:10],
        "routing_attempted": len(top),
        "routing_failed": routing_failed,
    }


# ── Geometry helpers ──────────────────────────────────────────────────────────

def _extract_polyline(geometry: dict) -> list[tuple[float, float]]:
    """GeoJSON LineString coordinates [[lon, lat], ...] → [(lat, lon), ...]."""
    coords = geometry.get("coordinates", [])
    return [(c[1], c[0]) for c in coords]


def _polyline_bbox(polyline: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    lats = [p[0] for p in polyline]
    lons = [p[1] for p in polyline]
    return min(lats), max(lats), min(lons), max(lons)


def _expanded_bbox(bbox, buffer_km):
    min_lat, max_lat, min_lon, max_lon = bbox
    # 1 degree lat ≈ 111 km; 1 degree lon ≈ 111*cos(lat) km
    dlat = buffer_km / 111.0
    avg_lat = (min_lat + max_lat) / 2
    dlon = buffer_km / (111.0 * math.cos(math.radians(avg_lat)))
    return min_lat - dlat, max_lat + dlat, min_lon - dlon, max_lon + dlon


def _in_bbox(lat, lon, bbox):
    min_lat, max_lat, min_lon, max_lon = bbox
    return min_lat <= lat <= max_lat and min_lon <= lon <= max_lon


def _min_dist_to_polyline(lat, lon, polyline: list[tuple[float, float]]) -> float:
    """Minimum haversine distance (km) from point to any polyline node (sampled).
    Retained for tests / external callers — _perp_filter is the hot path."""
    if not polyline:
        return float("inf")
    step = max(1, len(polyline) // 200)
    sampled = polyline[::step]
    return min(haversine(lat, lon, p[0], p[1]) for p in sampled)


def _perp_filter(
    polyline: list[tuple[float, float]],
    candidates: list[dict],
    buffer_km: float,
) -> list[tuple[float, dict]]:
    """Return [(perp_km, station)] for candidates within buffer_km of the polyline.

    Uses an equirectangular projection around the polyline mid-latitude so the
    inner loop is a pure squared-distance calc with no trig. UK-scale error vs
    haversine is well under 1%. Sqrt is only paid for survivors."""
    if not polyline or not candidates:
        return []
    step = max(1, len(polyline) // 200)
    sampled = polyline[::step]

    ref_lat = sampled[0][0]
    ref_lon = sampled[0][1]
    KM_PER_DEG_LAT = 111.0

    # Pre-project the polyline once. Each point uses cos(its own lat) for the
    # lon→km factor; for nearby station/polyline pairs (which is all we care
    # about for the buffer check) the resulting distance approximates the true
    # great-circle distance to well under 0.1%.
    pts = [
        ((p[1] - ref_lon) * KM_PER_DEG_LAT * math.cos(math.radians(p[0])),
         (p[0] - ref_lat) * KM_PER_DEG_LAT)
        for p in sampled
    ]

    buffer_sq = buffer_km * buffer_km
    out = []
    for s in candidates:
        s_lat = s["lat"]
        cx = (s["lon"] - ref_lon) * KM_PER_DEG_LAT * math.cos(math.radians(s_lat))
        cy = (s_lat - ref_lat) * KM_PER_DEG_LAT
        # Manual min loop — faster than min(generator) in CPython for hot paths.
        min_sq = float("inf")
        for x, y in pts:
            dx = cx - x
            dy = cy - y
            d2 = dx * dx + dy * dy
            if d2 < min_sq:
                min_sq = d2
        if min_sq <= buffer_sq:
            out.append((math.sqrt(min_sq), s))
    return out


def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine distance in km."""
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))


def _station_public(s: dict, fuel_type: str) -> dict:
    updated = (s.get("prices_updated_at") or {}).get(fuel_type)
    return {
        "site_id": s["site_id"],
        "brand": s["brand"],
        "address": s["address"],
        "postcode": s["postcode"],
        "lat": s["lat"],
        "lon": s["lon"],
        "price_p": s["prices"][fuel_type],
        "fuel_type": fuel_type,
        "price_updated_at": updated,
    }
