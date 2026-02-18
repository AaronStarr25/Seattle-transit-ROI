# Seattle Bus & Rail Tracker

Live map of King County Metro buses and Sound Transit light rail with transit analytics, neighborhood connectivity rankings, and budget optimization tools.

## Features

- **Live Vehicle Tracking** -- Real-time positions of all King County Metro buses and Sound Transit light rail trains, auto-refreshing every 5 seconds
- **Route Focus Mode** -- Click any vehicle or route to isolate it on the map with density stats
- **Vehicle Density Ranking** -- All active routes ranked by vehicles per mile
- **Transit Isochrone** -- Double-click anywhere to see travel time contours (5-90 min) computed via RAPTOR algorithm on GTFS schedule data
- **Neighborhood Connectivity** -- 40 Seattle neighborhoods ranked by average transit travel time to all others
- **Service Gap Analysis** -- Multivariate regression (distance + population density + geography) identifies neighborhoods with worse-than-expected transit
- **Spatial Self-Sorting** -- Analyzes correlation between household income and geographic isolation (peninsula/waterfront neighborhoods)
- **Transit ROI Ranking** -- Composite score combining ridership potential, service gap, network multiplier, and transit dependency
- **Budget Optimizer** -- Enter any budget ($500K to $1B+) and see optimized allocation across bus frequency, new routes, BRT, light rail, and stop upgrades

## Quick Start

```bash
# Clone the repo
git clone https://github.com/YOUR_USERNAME/seattle-bus-tracker.git
cd seattle-bus-tracker

# Install dependencies
pip install -r requirements.txt

# Run the app
python seattle_bus_tracker.py
```

Then open http://localhost:8050 in your browser.

On first run, the app downloads ~11 MB of GTFS schedule data from King County Metro and Sound Transit (cached locally as .zip files for subsequent runs).

## Deploy to Render

1. Push this repo to GitHub
2. Go to [render.com](https://render.com) and create a new **Web Service**
3. Connect your GitHub repo
4. Render auto-detects the `Procfile` -- no configuration needed
5. Click **Deploy**

The free tier works fine. First deploy takes ~2 minutes (GTFS download + dependency install).

## API Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /` | Main map interface |
| `GET /api/buses` | Live bus positions (GeoJSON) |
| `GET /api/trains` | Live train positions (GeoJSON) |
| `GET /api/routes` | Active bus route shapes (GeoJSON) |
| `GET /api/rail-routes` | Light rail route shapes (GeoJSON) |
| `GET /api/density` | Route density rankings (JSON) |
| `GET /api/isochrone?lat=...&lon=...` | Transit isochrone from point (GeoJSON) |
| `GET /api/neighborhood-connectivity` | Neighborhood connectivity analysis (JSON) |
| `GET /api/budget-allocation?budget=10M` | Budget optimization (JSON) |

## Data Sources

- **King County Metro**: GTFS static + GTFS-Realtime vehicle positions
- **Sound Transit**: GTFS static + OneBusAway API
- **Census**: ACS 2019-2023 5-year estimates (income, density)
- **Statistical Atlas**: Neighborhood-level population density

## Tech Stack

Python, Flask, Folium/Leaflet, RAPTOR transit routing algorithm, multivariate OLS regression (hand-rolled, no numpy dependency for stats), scipy KDTree for spatial queries.
