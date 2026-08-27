# Petrolprice — implementation plan

A localhost web tool that finds the cheapest **unleaded (E10)** detour along a chosen route, using the official UK **Fuel Finder Public API** plus open routing/geocoding services.

User sets a start (and optionally an end), a maximum detour they're willing to make, and gets back a ranked list of stations whose total trip cost (fuel + detour fuel burn) is lowest.

---

## 1. Goal & UX

A single-page Flask app at `http://localhost:5000` with one form:

| Field | Type | Default |
|---|---|---|
| Start | text (postcode or free-text address) or "📍 use my location" button | — |
| End | text, optional | empty = radius search around start |
| Max detour | number, minutes | 5 |
| Refill amount | number, litres | 40 |
| Vehicle economy | number, mpg | 45 |
| Fuel type | select: E10 / E5 / B7 / SDV | E10 |

Submit → results panel below the form:

- **Baseline cost** — what you'd pay refilling at the median station along the route.
- **Top 10 stations** ranked by *true total cost* (fuel + detour fuel). Each row: brand, address, price (p/L), detour minutes, extra km, total £, saving vs baseline £, "Directions" link to Google Maps.
- **Leaflet map** with OSM tiles showing the baseline route (blue), top-3 detour routes (orange), and all candidate markers colour-graded by saving.

---

## 2. Tech stack

- **Python 3.11+ / Flask** for the server (single process, sync, debug mode for dev).
- **requests** for HTTP, **diskcache** for response caching, **python-dotenv** for credentials.
- **Leaflet + OSM tiles** in vanilla HTML/JS — no build step.
- **No database** — all state is the on-disk cache.

`requirements.txt`:
```
flask>=3.0
requests>=2.31
python-dotenv>=1.0
diskcache>=5.6
```

---

## 3. File layout

```
petrolprice/
├── PLAN.md                  (this file)
├── README.md                (run instructions, written last)
├── requirements.txt
├── .env.example
├── .gitignore               (.env, .cache/, __pycache__/)
├── server.py                Flask app, routes, JSON serialisation
├── fuel_finder.py           Fuel Finder API client (OAuth + cache + CSV fallback)
├── routing.py               OSRM client (baseline + via routing)
├── geocode.py               postcodes.io + Nominatim
├── algorithm.py             detour search + scoring
├── static/
│   └── index.html           form + Leaflet map + result rendering
└── tests/
    └── test_algorithm.py    synthetic route + stations, no network
```

---

## 4. External services

### 4a. Fuel Finder Public API (primary data source)

Concrete things we know:

- Auth: **OAuth 2.0 client credentials**, requires GOV.UK One Login + registering as an "Information Recipient" to get a `client_id` / `client_secret`.
- Token endpoint (path observed in third-party HA integration): `POST /api/v1/oauth/generate_access_token`
- Data endpoints (paths observed in same integration):
  - `GET /api/v1/pfs` — petrol filling station metadata (id, brand, address, location, hours, fuel grades stocked).
  - `GET /api/v1/pfs/fuel-prices` — current prices per station per grade with timestamps.
- Bearer token in `Authorization: Bearer …` header.
- **Fair-use limit**: poll on average no more than once every 5 minutes — so cache responses for ≥ 600 s.

**Things Sonnet must verify on first run** (the spec is partly behind the developer login):

- Exact **host** for the API. The gov.uk apicontent page shows an example URL `https://api.fuelfinder.service.gov.uk/v1/prices/GB-12345`, but the HA integration paths use `/api/v1/...`. Make the host configurable via `FUEL_FINDER_BASE_URL` and try both `https://api.fuelfinder.service.gov.uk` and `https://www.developer.fuel-finder.service.gov.uk` if the first 404s.
- Whether the token POST takes form-encoded body (`application/x-www-form-urlencoded`) or JSON. Try form first (RFC 6749 default) — fall back to JSON on 4xx.
- Exact JSON field names. Build a small `_normalise_station(raw)` adapter that maps whatever the API returns into a uniform dict:
  ```python
  {"site_id": str, "brand": str, "address": str, "postcode": str,
   "lat": float, "lon": float,
   "prices": {"E10": float | None, "E5": ..., "B7": ..., "SDV": ...},
   "updated_at": iso8601 str}
  ```
  When you hit the live API, log one sample raw response so the mapping can be tightened.

### 4b. CSV fallback (no auth)

Gov.uk publishes a twice-daily CSV. If `FUEL_FINDER_CLIENT_ID` is unset, `fuel_finder.py` should fall back to downloading the CSV (URL: discover from `https://www.gov.uk/guidance/access-the-latest-fuel-prices-and-forecourt-data-via-api-or-email` — there's a "Download" link on that page). This means the demo runs end-to-end before the user finishes registering.

### 4c. Routing — OSRM public demo

- Base URL: `https://router.project-osrm.org`
- Baseline: `GET /route/v1/driving/{lon1},{lat1};{lon2},{lat2}?overview=full&geometries=geojson&alternatives=false&steps=false`
- Via (detour) route: `GET /route/v1/driving/{lon1},{lat1};{lon_s},{lat_s};{lon2},{lat2}?overview=false`
- Demo policy is "no heavy use" — that's why the algorithm pre-filters before routing each candidate (max ≈25 routing calls per search).
- Make `OSRM_BASE_URL` env-configurable so the user can swap to a self-hosted instance later.

### 4d. Geocoding

- **postcodes.io** (free, no key) — `GET https://api.postcodes.io/postcodes/{pc}` → `result.{latitude, longitude}`. Try this first if the input matches the UK postcode regex `^[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}$`.
- **Nominatim** (OSM) — `GET https://nominatim.openstreetmap.org/search?q={q}&format=json&limit=1&countrycodes=gb`. Set `User-Agent: petrolprice-localhost/0.1` per their policy. Cache results.
- **Browser geolocation** for the "📍" button — read `navigator.geolocation` in the frontend and POST `{lat, lon}` directly so we skip geocoding.

---

## 5. The algorithm — `find_best_detours`

Inputs: `start`, `end | None`, `max_detour_minutes`, `litres`, `mpg`, `fuel_type`.

Output: list of ≤ 10 candidate stations with detour metrics, sorted by `total_cost` ascending.

```
mpg → kmpl  =  mpg * 0.354006
```

### Mode A — start + end (route mode)

1. Geocode `start` → `(lat0, lon0)`, `end` → `(lat1, lon1)`.
2. Baseline route from OSRM. Save `geometry` (GeoJSON LineString), `distance_m`, `duration_s`.
3. Load station list (cached). Drop stations missing the requested `fuel_type`.
4. **Bbox filter** — keep stations inside the route's bbox expanded by `buffer_km`, where
   ```
   buffer_km = max(2, (max_detour_minutes / 60) * 50 / 2)
   ```
   (50 km/h average, halved because detour = out + back).
5. **Perpendicular-distance filter** — for each survivor, compute the haversine distance to the *nearest* point on the route polyline, sampled every ~500 m. Keep stations with `perp_km ≤ buffer_km`.
6. **Cheap heuristic score** — to limit OSRM calls, compute
   ```
   median_price = median of all surviving stations' price for fuel_type
   heuristic_saving = (median_price - station_price) * litres
                    - (2 * perp_km / kmpl) * station_price
   ```
   Sort by `heuristic_saving` desc, keep top 25.
7. **Exact via-routing** — for each of those 25, call OSRM with `start; station; end`. Compute
   ```
   extra_km   = (via_distance_m - baseline_distance_m) / 1000
   extra_min  = (via_duration_s - baseline_duration_s) / 60
   detour_fuel_cost_p = (extra_km / kmpl) * station_price
   total_cost_p       = litres * station_price + detour_fuel_cost_p
   ```
8. Drop any with `extra_min > max_detour_minutes` or `extra_km < 0` (OSRM noise on coincident points).
9. Compute baseline reference: `baseline_cost_p = litres * median_price`. Per-station `saving_p = baseline_cost_p - total_cost_p`.
10. Sort by `total_cost_p` asc. Return top 10 plus the `baseline_geometry` and `via_geometry` for the top 3 (frontend draws them).

### Mode B — start only (radius mode)

Same as A but skip baseline routing. Candidate filter uses haversine from `start`. For exact routing, call OSRM `start; station` and treat as one-way; double the distance/time for the round trip. Keep stations with `2 * one_way_min ≤ max_detour_minutes`. Total cost uses `2 * one_way_km` for the detour.

### Why this scores well

- One routing call per candidate (not O(n²)).
- The pre-filter keeps OSRM calls bounded (≤ 25) regardless of station count.
- Ranking by *total cost* rewards stations that are both cheap and conveniently near the route, not just cheapest in raw p/L.
- Median-price baseline avoids over-promising savings against an unrealistic "most expensive" comparator.

---

## 6. Server endpoints

| Method | Path | Body / params | Returns |
|---|---|---|---|
| GET | `/` | — | `static/index.html` |
| POST | `/api/search` | `{start, end?, max_detour_minutes, litres, mpg, fuel_type, start_coords?: {lat,lon}, end_coords?: {lat,lon}}` | `{baseline: {cost_p, geometry, distance_km, duration_min}, results: [...], data_age_seconds}` |
| GET | `/api/health` | — | `{stations_loaded, cache_age_s, fuel_finder_authed: bool}` |

All money is returned as **pence**; the frontend formats to £.

Errors → JSON `{error: "human readable"}` with appropriate status. Catch and log routing failures per-candidate (skip that candidate, don't fail the whole request).

---

## 7. Frontend (`static/index.html`)

Single file, no framework. Roughly:

- Top: title + form (HTML5 inputs, plain CSS, max-width 720px, system font).
- Below form: results table (sortable by clicking column headers — vanilla JS, no library) and the Leaflet map below it.
- On submit: `fetch('/api/search', {method: 'POST', ...})`, render the table, draw routes/markers on the map.
- Map setup:
  ```js
  L.map('map').setView([54.5, -2.5], 6);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
    {attribution: '© OpenStreetMap'}).addTo(map);
  ```
- Use `L.geoJSON(baseline.geometry, {style: {color: '#3388ff', weight: 4}})` for the route, and circle markers for stations sized by saving.

Keep it under ~250 lines. No build step, no npm.

---

## 8. Caching & rate-limit hygiene

- `diskcache.Cache('.cache')` with TTLs:
  - Fuel Finder station + price responses: `CACHE_TTL_SECONDS` (default 600 s) — comfortably above the 5-min fair-use floor.
  - OAuth token: cache until 60 s before `expires_in`.
  - Geocode results: 30 days.
  - OSRM responses: 24 h keyed on rounded lat/lon (5 dp).
- Wrap the fuel-finder calls in a single-flight lock so concurrent searches don't refetch.

---

## 9. Configuration — `.env.example`

```
# Leave blank to use the public CSV fallback (no auth)
FUEL_FINDER_CLIENT_ID=
FUEL_FINDER_CLIENT_SECRET=
FUEL_FINDER_BASE_URL=https://api.fuelfinder.service.gov.uk

OSRM_BASE_URL=https://router.project-osrm.org
NOMINATIM_USER_AGENT=petrolprice-localhost/0.1

CACHE_TTL_SECONDS=600
FLASK_DEBUG=1
```

`README.md` walks the user through registering at the Fuel Finder developer portal, but the app must run end-to-end on the CSV fallback alone.

---

## 10. Implementation order (Sonnet's checklist)

1. **Scaffold** — folder, `.env.example`, `.gitignore`, `requirements.txt`, empty stubs for each module. Confirm `pip install -r requirements.txt` succeeds.
2. **`geocode.py`** — postcode + Nominatim. Smoke-test with `SW1A 1AA` and `"Cambridge"`.
3. **`fuel_finder.py`** —
   1. CSV fallback path first (so the rest can be built without credentials). Parse, normalise, return list.
   2. Then OAuth + `/pfs` + `/pfs/fuel-prices` path. On the first successful call, log one sample raw record (`logging.info`, single line, truncated) so the field mapping can be confirmed and tightened.
3. **`routing.py`** — `baseline_route(a, b)` and `via_route(a, s, b)`. Return distance_m, duration_s, geometry (only on baseline).
4. **`algorithm.py`** — implement Mode A first (route mode). Pure function, takes pre-fetched stations + a routing callable, so it's unit-testable. Then add Mode B (radius).
5. **`tests/test_algorithm.py`** — synthetic 100 km E-W route, 5 fake stations at varying offsets and prices, mock routing function. Assert ranking matches hand-computed expected order. ~50 lines.
6. **`server.py`** — wire the modules, add `/api/search` and `/api/health`, serve `static/`. Log every request.
7. **`static/index.html`** — form, fetch, table, Leaflet map. Test against the local server with start=`CB2 1TN`, end=`OX1 2JD`, detour=10 min.
8. **README** — quickstart (`python -m venv .venv`, install, `python server.py`, open browser), env var explanation, how to register for the API.

After step 5, commit. After step 7, do an end-to-end smoke test: start the server, hit it from a browser, watch the logs, sanity-check that the cheapest station shown is actually cheaper than the baseline.

---

## 11. Known unknowns Sonnet should resolve at runtime

- Exact Fuel Finder host / path / token-request body shape — verify on first auth attempt and adjust. Make this loud in logs, not silent.
- Exact field names in the API response — the normaliser should `dict.get()` defensively and log unknown shapes.
- CSV download URL — needs to be discovered from the gov.uk guidance page. If you can't find it in code, fail the CSV path with a clear error pointing the user at the page.
- OSRM demo may rate-limit on a busy day — surface a clear "routing service unavailable, try again" error rather than silently returning empty results.

---

## 12. Out of scope (don't build)

- Accounts, persistence, history, favourites.
- Multi-stop trips with > 2 endpoints.
- HGV/diesel-only logic beyond grade selection.
- Mobile-specific UI tweaks — desktop browser only.
- Production deployment (no gunicorn, no Docker).

If something isn't on this list, ask before building it.
