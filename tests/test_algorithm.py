"""
Synthetic unit tests for the detour algorithm — no network calls.

Route: London (51.5074, -0.1278) → Oxford (51.7520, -1.2577), roughly west, ~100 km.
Five fake stations planted at various offsets and prices.
"""

import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from algorithm import find_best_detours, haversine

# ── Fake routing functions ────────────────────────────────────────────────────

BASELINE_DIST_M = 100_000
BASELINE_DUR_S = 5400  # 90 min


def _baseline_route(start, end):
    return {
        "distance_m": BASELINE_DIST_M,
        "duration_s": BASELINE_DUR_S,
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [-0.1278, 51.5074],
                [-0.5000, 51.5500],
                [-0.9000, 51.6500],
                [-1.2577, 51.7520],
            ],
        },
    }


def _via_route(start, via, end):
    # Detour ≈ 2 × distance from the via point to the nearest polyline node.
    # Stations placed exactly on a polyline node produce zero extra distance.
    via_lat, via_lon = via
    route_nodes = [(51.5074, -0.1278), (51.55, -0.50), (51.65, -0.90), (51.7520, -1.2577)]
    min_dist_km = min(haversine(via_lat, via_lon, n[0], n[1]) for n in route_nodes)
    extra_km = 2 * min_dist_km
    return {
        "distance_m": BASELINE_DIST_M + extra_km * 1000,
        "duration_s": BASELINE_DUR_S + extra_km * 60,  # 1 min per km
    }


def _oneway_route(start, end):
    dist_km = haversine(start[0], start[1], end[0], end[1])
    return {
        "distance_m": dist_km * 1000,
        "duration_s": dist_km * 60,  # 1 min per km
    }


# ── Test stations ─────────────────────────────────────────────────────────────

def _make_station(sid, lat, lon, e10_price):
    return {
        "site_id": sid,
        "brand": f"Brand-{sid}",
        "address": f"Address {sid}",
        "postcode": "AB1 2CD",
        "lat": lat,
        "lon": lon,
        "prices": {"E10": e10_price, "E5": None, "B7": None, "SDV": None},
        "updated_at": "",
    }


# On-route (perp ≈ 0), cheap → should be best
STATION_A = _make_station("A", 51.55, -0.50, 140.0)

# On-route, very cheap but slightly off → should beat expensive on-route
STATION_B = _make_station("B", 51.65, -0.90, 135.0)

# On-route, expensive
STATION_C = _make_station("C", 51.60, -0.70, 160.0)

# Off-route, cheap but large detour
STATION_D = _make_station("D", 51.40, -0.50, 130.0)  # ~15 km south of route

# Very far off-route → should be filtered out entirely
STATION_E = _make_station("E", 52.50, -1.50, 100.0)  # way north

# Near the London start point (~3 km) — used by radius mode test
STATION_F = _make_station("F", 51.52, -0.17, 148.0)

ALL_STATIONS = [STATION_A, STATION_B, STATION_C, STATION_D, STATION_E, STATION_F]


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_route_mode_basic():
    start = (51.5074, -0.1278)
    end = (51.7520, -1.2577)

    result = find_best_detours(
        start=start,
        end=end,
        stations=ALL_STATIONS,
        max_detour_minutes=10,
        litres=40,
        mpg=45,
        fuel_type="E10",
        baseline_route_fn=_baseline_route,
        via_route_fn=_via_route,
        oneway_route_fn=_oneway_route,
    )

    assert result["baseline"] is not None
    assert result["route_geometry"] is not None
    results = result["results"]
    assert len(results) >= 1

    # Cheapest fuel (B) should be first or second — it saves most per litre
    site_ids = [r["site_id"] for r in results]
    assert "B" in site_ids or "A" in site_ids, f"Expected A or B in results, got {site_ids}"

    # All within detour budget
    for r in results:
        assert r["extra_min"] <= 10, f"Detour {r['extra_min']} min exceeds budget"

    # Sorted by total_cost_p ascending
    costs = [r["total_cost_p"] for r in results]
    assert costs == sorted(costs), "Results not sorted by total cost"

    print(f"Route mode: {len(results)} results. Cheapest total: {costs[0]:.0f}p")


def test_expensive_station_not_first():
    start = (51.5074, -0.1278)
    end = (51.7520, -1.2577)
    result = find_best_detours(
        start=start,
        end=end,
        stations=ALL_STATIONS,
        max_detour_minutes=10,
        litres=40,
        mpg=45,
        fuel_type="E10",
        baseline_route_fn=_baseline_route,
        via_route_fn=_via_route,
        oneway_route_fn=_oneway_route,
    )
    if result["results"]:
        assert result["results"][0]["site_id"] != "C", "Expensive station C should not be first"


def test_far_station_excluded():
    start = (51.5074, -0.1278)
    end = (51.7520, -1.2577)
    result = find_best_detours(
        start=start,
        end=end,
        stations=ALL_STATIONS,
        max_detour_minutes=5,
        litres=40,
        mpg=45,
        fuel_type="E10",
        baseline_route_fn=_baseline_route,
        via_route_fn=_via_route,
        oneway_route_fn=_oneway_route,
    )
    site_ids = [r["site_id"] for r in result["results"]]
    assert "E" not in site_ids, "Far-off station E should be excluded"


def test_radius_mode():
    start = (51.5074, -0.1278)
    result = find_best_detours(
        start=start,
        end=None,
        stations=ALL_STATIONS,
        max_detour_minutes=30,
        litres=40,
        mpg=45,
        fuel_type="E10",
        baseline_route_fn=_baseline_route,
        via_route_fn=_via_route,
        oneway_route_fn=_oneway_route,
    )
    assert result["baseline"] is None
    assert len(result["results"]) >= 1
    costs = [r["total_cost_p"] for r in result["results"]]
    assert costs == sorted(costs), "Radius results not sorted"
    print(f"Radius mode: {len(result['results'])} results")


def test_no_matching_fuel_type():
    start = (51.5074, -0.1278)
    end = (51.7520, -1.2577)
    result = find_best_detours(
        start=start,
        end=end,
        stations=ALL_STATIONS,
        max_detour_minutes=10,
        litres=40,
        mpg=45,
        fuel_type="SDV",  # none of the test stations have SDV
        baseline_route_fn=_baseline_route,
        via_route_fn=_via_route,
        oneway_route_fn=_oneway_route,
    )
    assert result["results"] == []


if __name__ == "__main__":
    test_route_mode_basic()
    test_expensive_station_not_first()
    test_far_station_excluded()
    test_radius_mode()
    test_no_matching_fuel_type()
    print("All tests passed.")
