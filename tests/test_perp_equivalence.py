"""Equivalence + performance test for the vectorised perp-distance filter.

Compares _perp_filter (new, equirectangular) against _min_dist_to_polyline (old,
haversine) over a long synthetic UK route and 3000 randomly-placed stations.
"""

import math
import os
import random
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from algorithm import _min_dist_to_polyline, _perp_filter


def _make_polyline():
    """Synthetic ~200 km route from London to Newcastle-ish, 800 nodes."""
    start = (51.5074, -0.1278)
    end = (54.9783, -1.6178)
    n = 800
    return [
        (start[0] + (end[0] - start[0]) * i / (n - 1),
         start[1] + (end[1] - start[1]) * i / (n - 1))
        for i in range(n)
    ]


def _make_stations(n, polyline, seed=42):
    """Plant n stations: half within ~10 km of the route, half random across UK."""
    rng = random.Random(seed)
    stations = []
    for i in range(n):
        if i % 2 == 0:
            anchor = polyline[rng.randrange(len(polyline))]
            lat = anchor[0] + rng.uniform(-0.1, 0.1)
            lon = anchor[1] + rng.uniform(-0.15, 0.15)
        else:
            lat = rng.uniform(50.0, 56.0)
            lon = rng.uniform(-5.0, 1.5)
        stations.append({
            "site_id": f"s{i}",
            "lat": lat,
            "lon": lon,
            "prices": {"E10": 140.0},
        })
    return stations


def _old_filter(polyline, candidates, buffer_km):
    out = []
    for s in candidates:
        d = _min_dist_to_polyline(s["lat"], s["lon"], polyline)
        if d <= buffer_km:
            out.append((d, s))
    return out


def test_perp_filter_equivalence():
    polyline = _make_polyline()
    stations = _make_stations(3000, polyline)
    buffer_km = 8.0

    old = _old_filter(polyline, stations, buffer_km)
    new = _perp_filter(polyline, stations, buffer_km)

    old_ids = {s["site_id"] for _, s in old}
    new_ids = {s["site_id"] for _, s in new}

    # Selection sets must agree (allow tiny boundary disagreement: stations whose
    # true distance is within 1% of the buffer may flip due to projection error).
    only_old = old_ids - new_ids
    only_new = new_ids - old_ids

    old_d = {s["site_id"]: d for d, s in old}
    new_d = {s["site_id"]: d for d, s in new}

    for sid in only_old:
        assert old_d[sid] >= buffer_km * 0.98, f"{sid} dropped by new but old d={old_d[sid]:.3f}"
    for sid in only_new:
        assert new_d[sid] <= buffer_km * 1.02, f"{sid} added by new but new d={new_d[sid]:.3f}"

    # For stations in both sets, distances should agree closely.
    common = old_ids & new_ids
    max_err_pct = 0.0
    for sid in common:
        if old_d[sid] < 0.1:
            continue  # avoid divide-by-tiny noise
        err = abs(old_d[sid] - new_d[sid]) / old_d[sid] * 100
        max_err_pct = max(max_err_pct, err)
    # Both methods are point-to-node approximations; ~1-2% disagreement is
    # within the noise of route-node sampling itself.
    assert max_err_pct < 2.0, f"Max distance error {max_err_pct:.2f}% exceeds 2%"

    print(f"old kept {len(old_ids)}, new kept {len(new_ids)}, "
          f"boundary diffs: {len(only_old | only_new)}, max err {max_err_pct:.3f}%")


def test_perp_filter_speed():
    polyline = _make_polyline()
    stations = _make_stations(3000, polyline)
    buffer_km = 8.0

    t0 = time.perf_counter()
    _old_filter(polyline, stations, buffer_km)
    t_old = time.perf_counter() - t0

    t0 = time.perf_counter()
    _perp_filter(polyline, stations, buffer_km)
    t_new = time.perf_counter() - t0

    speedup = t_old / t_new if t_new > 0 else float("inf")
    print(f"old: {t_old*1000:.1f} ms, new: {t_new*1000:.1f} ms, speedup: {speedup:.1f}x")
    assert t_new < t_old, "New filter should be faster than old"


if __name__ == "__main__":
    test_perp_filter_equivalence()
    test_perp_filter_speed()
    print("All equivalence + speed tests passed.")
