# FuelOptix — Developer Notes

A UK petrol price route optimiser. Given a start and end point, it finds the cheapest
fuel stops along the route, ranking by **true total cost** (price × litres + extra fuel
burned on the detour), not just raw pence-per-litre.

Live at: **https://fuel.informededucation.com**

---

## Architecture

```
petrolprice/
├── server.py          Flask app — routes, request handling, pre-warm thread
├── fuel_finder.py     Fuel price data: OAuth API → CSV fallback → CMA feeds
├── routing.py         OSRM HTTP client (baseline + via-route + one-way)
├── geocode.py         postcodes.io (UK postcodes) + Nominatim (free-text)
├── algorithm.py       Detour-search algorithm (route mode + radius mode)
├── gen_cert.py        Self-signed TLS cert generator (localhost dev only)
├── static/
│   └── index.html     Entire frontend — Tailwind CDN, Leaflet, vanilla JS
├── tests/
│   └── test_algorithm.py  Synthetic unit tests (no network)
├── requirements.txt
├── .env               Server credentials (not in git)
└── .env.example
```

**No database.** All state lives in a `diskcache` directory at `.cache/`.

---

## Running locally

```bash
cd petrolprice
python -m venv .venv
.venv\Scripts\activate        # Windows
source .venv/bin/activate     # Mac/Linux
pip install -r requirements.txt
cp .env.example .env
python server.py
```

Opens at **https://localhost:5000** (self-signed cert — click through the warning once).
The cert is generated automatically on first run by `gen_cert.py` and saved as
`cert.pem` / `key.pem`. On subsequent starts it reuses the same cert.

---

## Server access

**Host:** `141.147.118.120` — Oracle Cloud Ubuntu 22.04 LTS  
**SSH key:** `C:\Users\David\Downloads\ssh-key-2026-04-06 (1).key`  
**App directory:** `/var/www/petrolprice/`  
**Service:** `petrolprice.service` (systemd, runs as `ubuntu`)  
**Web server:** Apache2 (reverse proxy → gunicorn on port 5001)  
**Other sites on same box:** briefhound, westons, andybutterfield, wordpress

```bash
# SSH in
ssh -i "C:\Users\David\Downloads\ssh-key-2026-04-06 (1).key" ubuntu@141.147.118.120

# Deploy a changed Python file
scp -i "C:\Users\David\Downloads\ssh-key-2026-04-06 (1).key" myfile.py ubuntu@141.147.118.120:/var/www/petrolprice/

# Deploy the frontend (no restart needed — Apache serves static files directly)
scp -i "C:\Users\David\Downloads\ssh-key-2026-04-06 (1).key" static/index.html ubuntu@141.147.118.120:/var/www/petrolprice/static/

# Restart the service (needed after any .py change)
ssh ... "sudo systemctl restart petrolprice"

# Watch live logs
ssh ... "journalctl -u petrolprice -f"

# Check service status
ssh ... "sudo systemctl status petrolprice --no-pager"
```

**Deployment rule of thumb:**
- Changed `static/index.html` only → SCP the file, no restart needed
- Changed any `.py` file → SCP the file(s) + `sudo systemctl restart petrolprice`

---

## External services

### 1. Fuel Finder Public API (gov.uk)
- **What:** Live UK petrol station prices, updated within 30 min
- **Auth:** OAuth 2.0 client credentials (GOV.UK One Login)
- **Token endpoint:** `POST /api/v1/oauth/generate_access_token`
- **Data endpoints:** `GET /api/v1/pfs` (stations), `GET /api/v1/pfs/fuel-prices`
- **Fair-use limit:** average ≤ 1 call per 5 minutes → cache TTL is 1800s (30 min)
- **Credentials:** stored in `/var/www/petrolprice/.env` (currently empty — falls back to CMA feeds)
- **Register at:** https://www.developer.fuel-finder.service.gov.uk

### 2. CMA per-retailer JSON feeds (fallback, no auth)
When Fuel Finder API credentials are not set, `fuel_finder.py` fetches 11 public JSON
feeds in parallel (Asda, Tesco, Morrisons, BP, MFG, Sainsbury's, JET, Rontec, Ascona,
Esso, SGN). Each has schema: `{stations: [{site_id, brand, address, postcode,
location: {latitude, longitude}, prices: {E10, E5, B7, SDV}}]}`. Yields ~3000 stations.

### 3. OSRM public demo (routing)
- **Base URL:** `https://router.project-osrm.org`
- **Endpoints used:**
  - `GET /route/v1/driving/{lon,lat};{lon,lat}?overview=full&geometries=geojson` — baseline route
  - `GET /route/v1/driving/{start};{via};{end}?overview=false` — detour via-route
- **Known issue:** The public demo server is slow and throttles concurrent requests
  from cloud IPs. We limit to 10 candidate stations (max_candidates=10) with 5s timeout
  to keep searches under ~10s. Do not increase max_candidates without a self-hosted OSRM.
- **Caching:** OSRM responses cached 24h, keyed on rounded coords (5dp MD5 hash)

### 4. postcodes.io (geocoding UK postcodes)
- `GET https://api.postcodes.io/postcodes/{pc}` — no key, no rate limit
- Used first if input matches UK postcode regex

### 5. Nominatim / OSM (geocoding free-text addresses)
- `GET https://nominatim.openstreetmap.org/search?q={q}&format=json&countrycodes=gb`
- Requires `User-Agent` header (set in .env as `NOMINATIM_USER_AGENT`)
- Geocode results cached 30 days

---

## The algorithm

**Route mode** (start + end given):
1. Geocode start/end
2. Get baseline route from OSRM (distance, duration, GeoJSON geometry)
3. Load stations from cache; drop those missing the requested fuel grade
4. Bbox pre-filter with buffer = `max(2, max_detour_min / 60 * 50 / 2)` km
5. Perpendicular-distance filter (haversine to nearest polyline sample point)
6. Heuristic score: `(median_price - price) × litres - (2 × perp_km / kmpl) × price`
7. Keep top 10 candidates; route each via OSRM (`start → station → end`)
8. Drop any with `extra_min > max_detour_minutes` or `extra_km < 0`
9. Rank by **total_cost_p** = `litres × price + (extra_km / kmpl) × price`
10. Return top 10 with saving vs median baseline cost

**Radius mode** (start only, no end):
Same but no baseline route. Candidates filtered by haversine from start.
Round-trip distance/time used (`2 × one_way`).

**Colour scale:** #1 = bright green `#3fe56c`. Remainder fade from green→grey using
`hsl(135, sat%, lightness%)` where both sat and lightness scale with saving fraction.
Colours are computed once and shared between map markers and results-list badges.

---

## Frontend (static/index.html)

Single file, no build step. Uses:
- **Tailwind CSS CDN** — `https://cdn.tailwindcss.com?plugins=forms,container-queries`
- **Leaflet 1.9.4** — map rendering, CartoDB Voyager tiles
- **Material Symbols Outlined** — icons (loaded from Google Fonts)
- **Inter + Space Grotesk** — typography

**Important Tailwind CDN caveat:** Arbitrary values with `calc()` (e.g.
`translate-y-[calc(100%-80px)]`) are unreliable with the CDN. Use inline `style=`
attributes or a `<style>` block for anything involving `calc()`.

**Mobile layout:**
- Sidebar (`#sidebar`) is `display:none` by default on mobile; JS adds `mobile-open`
  class to show it as a full-screen overlay (fixed, inset header-to-nav)
- After search: `has-results` class on sidebar swaps form view out, results view in
- Hamburger button (top-left) and OPTIMIZE tab both call `toggleSheet()`
- Map tap calls `hideMobilePanel()`
- `isMobile()` = `window.innerWidth < 768`
- **Do NOT** use CSS `transform` for mobile show/hide — breaks on iOS Safari when
  `overflow:hidden` is set on ancestor elements. Use `display:none` / `display:flex`.

**Desktop layout:**
- Left sidebar (`#sidebar`): `md:fixed md:left-0 md:top-14 md:w-72` — always visible
- Right results panel (`#results-panel`): hidden until search, then `display:flex`
- Map fills remaining space between sidebar and results panel

**URL params:** Search state is written to URL on success and read on load.
Params: `start`, `end`, `detour`, `litres`, `mpg`, `fuel`. If `start` or `end` is
present on load, the search auto-runs.

---

## Caching strategy

All caching uses `diskcache.Cache(".cache")` (multi-process safe, file-based).

| Data | TTL | Key pattern |
|---|---|---|
| Station list | 1800s (30 min) | `"stations"` |
| OAuth token | `expires_in - 60s` | `"oauth_token"` |
| Geocode results | 30 days | `"geo:{POSTCODE}"` |
| OSRM routes | 24h | `"osrm:{md5(coords)}"` |

Station data is **pre-warmed at server startup** in a background thread so the first
real search doesn't pay the fetch cost.

---

## Server config files (reference)

**Systemd service:** `/etc/systemd/system/petrolprice.service`
```ini
[Service]
User=ubuntu
WorkingDirectory=/var/www/petrolprice
ExecStart=/var/www/petrolprice/.venv/bin/gunicorn --bind 127.0.0.1:5001 --workers 2 --timeout 120 server:app
EnvironmentFile=/var/www/petrolprice/.env
```

**Apache vhost:** `/etc/apache2/sites-enabled/petrolprice-le-ssl.conf`
Proxies `https://fuel.informededucation.com` → `http://127.0.0.1:5001`

**SSL cert:** Let's Encrypt, auto-renews. Managed by certbot.

---

## Known gotchas

- **OSRM public demo is slow from cloud IPs.** Keep `max_candidates ≤ 10` and
  `timeout ≤ 5s`. If searches are timing out, reduce further or swap to a self-hosted
  OSRM instance (`OSRM_BASE_URL` in .env).
- **Two gunicorn workers both pre-warm on startup.** They race to write the station
  cache simultaneously. This is harmless (diskcache handles concurrent writes) but
  you'll see duplicate log lines.
- **The `mobile-results-view` div is `display:none` on desktop via CSS.** If you add
  new mobile-only element IDs, guard all JS references with `?.` optional chaining or
  `if (el)` checks — a missing element will crash `renderResults` silently and leave
  the map empty with no error shown.
- **Tailwind CDN doesn't process dynamically-injected class names** (e.g. via
  `innerHTML`). Use inline `style=` for dynamic colours/sizes in generated HTML.
- **Fuel Finder API host is uncertain.** The spec mentions
  `https://api.fuelfinder.service.gov.uk` but the HA community integration uses
  `/api/v1/...` paths. The `_api_get()` function tries both. Log the first raw API
  response to verify field names before tightening the normaliser.
