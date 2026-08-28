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

**Host:** `132.145.68.250` (`pa-arm`) — Oracle Cloud Ubuntu 24.04.4 LTS, **aarch64**, Python 3.12  
**SSH key:** `~/.ssh/oracle.key` (passphrase-protected — see below)  
**App directory:** `/var/www/petrolprice/`  
**Service:** `petrolprice.service` (systemd, runs as `ubuntu`)  
**Web server:** Apache2 (reverse proxy → gunicorn on port 5001)  
**Other sites on same box:** briefhound, westons, andybutterfield, wordpress,
teamuk, dottodotcoaching, language.informededucation.com

> **Moved Aug 2026.** This app used to live on `141.147.118.120`, an x86 Ubuntu
> 22.04 micro. That box is decommissioned — its `petrolprice` service was stopped
> and disabled on 24 Aug 2026 and the instance is being terminated. Deploying
> there now publishes into a void with no error. The migration record lives in
> the `daily-pa` repo: `memory/project_arm_migration.md` and
> `memory/reference_vps_ssh_access.md`.

**The SSH key has a passphrase**, so non-interactive `ssh`/`scp` fails with
`Permission denied (publickey)` unless an agent is loaded first:

```bash
. ~/.ssh/agent.env        # note the leading dot-space
```

If that file is missing or the agent holds no identities, run
`ssh-add ~/.ssh/oracle.key` in a **new** WSL window.

```bash
. ~/.ssh/agent.env            # load the passphrase-protected key once per session

# SSH in
ssh ubuntu@132.145.68.250

# Deploy a changed Python file
scp myfile.py ubuntu@132.145.68.250:/var/www/petrolprice/

# Deploy the frontend (no restart needed — Flask reads index.html from disk per request)
scp static/index.html ubuntu@132.145.68.250:/var/www/petrolprice/static/

# Restart the service (needed after any .py change)
ssh ubuntu@132.145.68.250 "sudo systemctl restart petrolprice"

# Watch live logs
ssh ubuntu@132.145.68.250 "journalctl -u petrolprice -f"

# Check service status
ssh ubuntu@132.145.68.250 "sudo systemctl status petrolprice --no-pager"
```

**Deployment rule of thumb:**
- Changed `static/index.html` only → SCP the file, no restart needed, **but purge the
  Cloudflare edge cache or wait up to 5 minutes** (the page is served with
  `s-maxage=300`; before Aug 2026 it was `no-store` and appeared instantly)
- Changed any `.py` file → SCP the file(s) + `sudo systemctl restart petrolprice`

Purge the edge cache for the page after a frontend deploy:

```bash
set -a; . ~/.config/cloudflare/fuel-optix.env; set +a
curl -s -X POST -H "Authorization: Bearer $CLOUDFLARE_API_TOKEN" \
  -H "Content-Type: application/json" \
  --data '{"files":["https://fuel.informededucation.com/"]}' \
  https://api.cloudflare.com/client/v4/zones/9ed1418ff7e736ca503aa6c04234aa90/purge_cache
```

---

## External services

### 1. Fuel Finder Public API (gov.uk)
- **What:** Live UK petrol station prices, updated within 30 min
- **Auth:** OAuth 2.0 client credentials (GOV.UK One Login)
- **Token endpoint:** `POST /api/v1/oauth/generate_access_token`
- **Data endpoints:** `GET /api/v1/pfs` (stations), `GET /api/v1/pfs/fuel-prices`
- **Fair-use limit:** average ≤ 1 call per 5 minutes → cache TTL is 1800s (30 min)
- **Credentials:** stored in `/var/www/petrolprice/.env` — **set and working in
  production.** `/api/health` returns `fuel_finder_authed: true` and ~8,000 stations;
  the CMA fallback yields ~2,600, so the station count tells you which path is live.
  Local dev has no `.env` credentials and therefore uses the CMA feeds.
- **Base URL in use:** `https://www.developer.fuel-finder.service.gov.uk`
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

### 6. Esri World Street Map (basemap tiles)
- `https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}`
- **No API key, no account.** Note the `{y}/{x}` order — Esri's, not Leaflet's
  usual `{x}/{y}`. Getting this backwards silently serves the wrong part of the
  world rather than erroring.
- `maxZoom` is 19. Harmless: the app never zooms past 14 itself (`flyTo` uses 14,
  `fitBounds` caps at 13); 19 is only reachable by manual pinch/scroll.
- No retina (`{r}`) variant and no `{s}` subdomain sharding, unlike the old CARTO URL.
- Licence caveat: Esri's terms nominally expect an ArcGIS account for production
  use. Keyless use through Leaflet is widespread and untroubled, but it is
  tolerated rather than explicitly granted. If that ever becomes a problem, the
  fallback is **OpenFreeMap** (`https://tiles.openfreemap.org/styles/positron`) —
  explicitly free forever, no key, no limits, and self-hostable on pa-arm — but it
  is vector, so it needs MapLibre GL (+223KB gzipped over plain Leaflet).

**Why not CARTO Voyager (the original choice):** in Aug 2026 CARTO began baking an
`API KEY REQUIRED` watermark into unkeyed basemap tiles. They still return HTTP 200
with a valid PNG, so nothing errors and no log line appears — the stamp is simply
part of the image. A carto.com free account issues a key but it is a **14-day
trial**, and testing showed the key did not lift the watermark anyway (verified on
a cache-MISS tile, so not a stale-CDN artefact). Note the CDN caches ignoring the
query string, so `?api_key=` experiments on popular tiles return the cached unkeyed
object — test on obscure tiles or the result is meaningless.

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
- **Leaflet 1.9.4** — map rendering, Esri World Street Map tiles (keyless — see
  External services 6, including the `{z}/{y}/{x}` order gotcha)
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
ExecStart=/var/www/petrolprice/.venv/bin/gunicorn --bind 127.0.0.1:5001 --workers 3 --timeout 120 server:app
EnvironmentFile=/var/www/petrolprice/.env
```

**Apache vhost:** `/etc/apache2/sites-enabled/petrolprice-le-ssl.conf`
Proxies `https://fuel.informededucation.com` → `http://127.0.0.1:5001`

**SSL cert:** Let's Encrypt, auto-renews. Managed by certbot.

---

## Known gotchas

- **Cloudflare blocks any path outside the app's real endpoints.** A WAF rule allows
  only `/`, `/api/health`, `/api/search`, `/favicon.ico`, `/robots.txt`, `/sitemap.xml`,
  `/llms.txt` and `/.well-known/*`; everything else gets a 403 at the edge. That removed
  ~87% of origin traffic (328 of 375 requests in a 24h sample were WordPress scanners).
  **Adding a new endpoint means updating that rule**, or it will 403 with nothing in the
  origin logs to explain why. Rule lives in ruleset `1b6251317c0d4f0da441fe5c6fe66299`.

- **OSRM public demo is slow from cloud IPs.** Keep `max_candidates ≤ 10` and
  `timeout ≤ 5s`. If searches are timing out, reduce further or swap to a self-hosted
  OSRM instance (`OSRM_BASE_URL` in .env).
- **Worker count is capped by OSRM, not by CPU or memory.** Production runs
  `--workers 3` on a 2-core box with ~10 GB free, which looks conservative until you
  notice `algorithm.py` already routes 4 candidates concurrently *per search*. Three
  workers is therefore up to 12 simultaneous calls to the public OSRM demo, which
  throttles cloud IPs. Raising workers further makes results **worse**, not better:
  throttled candidate routes are silently dropped, so you get fewer stations ranked.
  Go higher only after self-hosting OSRM.
- **Multiple workers are safe as of Aug 2026, and were not before.** The refresh mutex
  in `fuel_finder.py` is now `cache.add()`, which is atomic across processes. It used
  to be a `threading.Lock`, which guards only one process — so raising the worker count
  would have had every worker refresh simultaneously and stampede the gov.uk API, whose
  fair-use limit is one call per five minutes.
- **The `mobile-results-view` div is `display:none` on desktop via CSS.** If you add
  new mobile-only element IDs, guard all JS references with `?.` optional chaining or
  `if (el)` checks — a missing element will crash `renderResults` silently and leave
  the map empty with no error shown.
- **Tailwind CDN doesn't process dynamically-injected class names** (e.g. via
  `innerHTML`). Use inline `style=` for dynamic colours/sizes in generated HTML.
- **The Fuel Finder API host is settled** — `https://www.developer.fuel-finder.service.gov.uk`.
  It is both the `server.py` default and the `FUEL_FINDER_BASE_URL` value in `.env`.
  Until Aug 2026 the code default was `https://api.fuelfinder.service.gov.uk`, which
  **does not resolve at all** (NXDOMAIN), so only the `.env` line kept the API path
  alive and a fresh setup from `.env.example` silently got CMA feeds instead. Both are
  fixed. The failure mode is worth remembering: `_api_get()` tries a single host, not
  several, and `_fetch_stations()` catches the error and falls through to the CSV and
  CMA paths. So a bad host never surfaces as an exception or a failed request — it
  shows up as *fewer stations*, plus a `API fetch failed (…), trying CSV fallback`
  warning in `journalctl -u petrolprice`. ~8,000 stations means the API path is live;
  ~2,600 means it silently fell back.
