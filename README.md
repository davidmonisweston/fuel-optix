# Petrol Finder

Finds the cheapest fuel along your route — ranking stations by **total trip cost** (refill + extra fuel burned on the detour), not just raw pence-per-litre.

## Quickstart

```bash
cd petrolprice

# Create and activate a virtual environment
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # Mac/Linux

# Install dependencies
pip install -r requirements.txt

# Configure (copy and edit)
cp .env.example .env

# Start the server
python server.py
```

Open **http://localhost:5000** in your browser.

The app works immediately without API credentials — it falls back to the government's public CSV file (updated twice daily).

## Configuration (`.env`)

| Variable | Default | Notes |
|---|---|---|
| `FUEL_FINDER_CLIENT_ID` | *(empty)* | Leave blank to use CSV fallback |
| `FUEL_FINDER_CLIENT_SECRET` | *(empty)* | Leave blank to use CSV fallback |
| `FUEL_FINDER_BASE_URL` | `https://api.fuelfinder.service.gov.uk` | Change if the official host differs |
| `OSRM_BASE_URL` | `https://router.project-osrm.org` | Swap to a self-hosted OSRM instance |
| `CACHE_TTL_SECONDS` | `600` | Must be ≥ 300 (5 min fair-use floor) |
| `FLASK_DEBUG` | `1` | Set to `0` in production |

## Getting API credentials

1. Go to https://www.developer.fuel-finder.service.gov.uk
2. Sign in with GOV.UK One Login (create a free account if needed)
3. Register as an **Information Recipient**
4. Copy your `client_id` and `client_secret` into `.env`

With credentials the data is live (within 30 min of any price change); without, it's the twice-daily CSV.

## Running the tests

```bash
python tests/test_algorithm.py
```

## How the algorithm works

1. Geocodes your start/end (postcodes via postcodes.io; free text via Nominatim).
2. Gets the baseline route from OSRM.
3. Pre-filters stations to those near the route (bounding box + perpendicular distance check).
4. Picks the top 25 candidates by heuristic (cheapest price vs median, minus estimated detour cost).
5. Calls OSRM for each candidate with a `start → station → end` via-route to get the exact detour distance/time.
6. Drops any exceeding your max detour budget.
7. Ranks by **total cost** = `litres × price + extra_km / kmpl × price`.
8. Returns the top 10 with savings vs the median route price.
