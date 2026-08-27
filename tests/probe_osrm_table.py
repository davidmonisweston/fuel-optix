"""Probe the public OSRM /table endpoint:
  1. Is it enabled? Does it return distance + duration matrices?
  2. How does its output compare to the existing /route calls?
  3. How fast is it vs N parallel /route calls?

We compare table-derived (start→station + station→end) against the
3-waypoint route call we currently use, for a handful of real UK stations
along a London → Brighton route.
"""

import time
import requests
from concurrent.futures import ThreadPoolExecutor

OSRM = "https://router.project-osrm.org"

START = (51.5074, -0.1278)   # London
END = (50.8225, -0.1372)     # Brighton

# Ten fake "stations" along the corridor (matches production max_candidates=10)
STATIONS = [
    (51.40, -0.20), (51.35, -0.18), (51.30, -0.15), (51.25, -0.12),
    (51.20, -0.18), (51.15, -0.20), (51.10, -0.20), (51.05, -0.18),
    (51.00, -0.15), (50.95, -0.13),
]


def coord_str(latlon):
    return f"{latlon[1]},{latlon[0]}"


def via_route(start, via, end):
    coords = ";".join(coord_str(p) for p in (start, via, end))
    r = requests.get(
        f"{OSRM}/route/v1/driving/{coords}",
        params={"overview": "false"},
        timeout=10,
    )
    r.raise_for_status()
    route = r.json()["routes"][0]
    return route["distance"], route["duration"]


def table_call(sources, destinations, all_points):
    """sources/destinations are index lists into all_points."""
    coords = ";".join(coord_str(p) for p in all_points)
    r = requests.get(
        f"{OSRM}/table/v1/driving/{coords}",
        params={
            "sources": ";".join(str(i) for i in sources),
            "destinations": ";".join(str(i) for i in destinations),
            "annotations": "duration,distance",
        },
        timeout=15,
    )
    r.raise_for_status()
    body = r.json()
    if body.get("code") != "Ok":
        raise RuntimeError(f"OSRM table error: {body}")
    return body  # contains "durations" and "distances" matrices


def main():
    print("=" * 60)
    print("Step 1: probe /table endpoint availability")
    print("=" * 60)
    all_pts = [START] + STATIONS + [END]
    src_indices = [0, len(all_pts) - 1]            # start, end
    dst_indices = list(range(1, len(STATIONS) + 1))  # the stations
    try:
        body = table_call(src_indices, dst_indices, all_pts)
    except Exception as exc:
        print(f"FAILED: {exc}")
        return
    if "distances" not in body:
        print("FAILED: /table returned no distance matrix")
        print(body)
        return
    print("OK — /table returns durations + distances")
    durs = body["durations"]
    dists = body["distances"]
    # durs[0] = start → each station; durs[1] = end → each station
    print(f"  start->station0: {dists[0][0]:.0f}m / {durs[0][0]:.0f}s")
    print(f"  end  ->station0: {dists[1][0]:.0f}m / {durs[1][0]:.0f}s")

    print()
    print("=" * 60)
    print("Step 2: compare table vs per-call /route")
    print("=" * 60)
    # Per-call: start → station → end (3-waypoint) for each station, sequentially
    via_results = []
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=8) as pool:
        via_results = list(pool.map(lambda s: via_route(START, s, END), STATIONS))
    t_route = time.perf_counter() - t0

    # Table v2: 2 separate calls — one for start->stations, one for stations->end
    t0 = time.perf_counter()
    body_st_to_st = table_call([0], dst_indices, all_pts)
    body_st_to_end = table_call(dst_indices, [len(all_pts) - 1], all_pts)
    t_table = time.perf_counter() - t0

    # Table v3: SINGLE call. sources=[start, end], destinations=stations.
    # We approximate station->end ≈ end->station (driving is mostly symmetric).
    t0 = time.perf_counter()
    body_combined = table_call([0, len(all_pts) - 1], dst_indices, all_pts)
    t_combined = time.perf_counter() - t0

    print(f"\n{'station':10} {'route(m)':>10} {'route(s)':>10}  "
          f"{'table(m)':>10} {'table(s)':>10}  {'Δm%':>6} {'Δs%':>6}")
    for i, ((rd, rt), s) in enumerate(zip(via_results, STATIONS)):
        td = body_st_to_st["distances"][0][i] + body_st_to_end["distances"][i][0]
        tt = body_st_to_st["durations"][0][i] + body_st_to_end["durations"][i][0]
        d_pct = (td - rd) / rd * 100
        t_pct = (tt - rt) / rt * 100
        print(f"  s{i:<8} {rd:>10.0f} {rt:>10.0f}  {td:>10.0f} {tt:>10.0f}  "
              f"{d_pct:>+5.2f}% {t_pct:>+5.2f}%")

    # Combined-table accuracy: compare station->end (combined uses end->station)
    print(f"\n{'station':10} {'2-call(m)':>10}  {'1-call(m)':>10}  {'asym%':>6}")
    for i in range(len(STATIONS)):
        d_two = body_st_to_st["distances"][0][i] + body_st_to_end["distances"][i][0]
        d_one = body_combined["distances"][0][i] + body_combined["distances"][1][i]
        asym = (d_one - d_two) / d_two * 100 if d_two > 0 else 0
        print(f"  s{i:<8} {d_two:>10.0f}  {d_one:>10.0f}  {asym:>+5.2f}%")

    print()
    print(f"{len(STATIONS)} parallel /route calls: {t_route*1000:.0f} ms")
    print(f"2 sequential /table calls:  {t_table*1000:.0f} ms  (speedup {t_route/t_table:.2f}x)")
    print(f"1 combined /table call:     {t_combined*1000:.0f} ms  (speedup {t_route/t_combined:.2f}x)")


if __name__ == "__main__":
    main()
