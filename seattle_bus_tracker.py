"""
Seattle Bus Tracker - Live map of King County Metro buses and Sound Transit light rail.

Uses free King County Metro GTFS-Realtime and Sound Transit OneBusAway API
to display buses and trains on an auto-refreshing Folium map served via Flask.

Usage:
    pip install flask folium requests numpy scipy matplotlib
    python seattle_bus_tracker.py

Then open http://localhost:8050 in your browser.
"""

import bisect
import csv
import datetime
import io
import json
import math
import os
import zipfile
from collections import defaultdict

import folium
import matplotlib
import numpy as np
import requests
from flask import Flask, Response, request as flask_request
from folium import Element, JsCode
from folium.plugins import Realtime
from scipy.spatial import KDTree

matplotlib.use("Agg")

app = Flask(__name__)

# King County Metro (buses)
KCM_VEHICLE_POSITIONS_URL = (
    "https://s3.amazonaws.com/kcm-alerts-realtime-prod/vehiclepositions_pb.json"
)
KCM_GTFS_URL = "http://metro.kingcounty.gov/gtfs/google_transit.zip"
KCM_GTFS_PATH = os.path.join(os.path.dirname(__file__) or ".", "google_transit.zip")

# Sound Transit (light rail)
ST_VEHICLES_URL = (
    "https://api.pugetsound.onebusaway.org/api/where/vehicles-for-agency/40.json?key=TEST"
)
ST_GTFS_URL = "https://www.soundtransit.org/GTFS-rail/40_gtfs.zip"
ST_GTFS_PATH = os.path.join(os.path.dirname(__file__) or ".", "st_gtfs.zip")

# Light rail route types in GTFS (0 = light rail/tram)
LIGHT_RAIL_ROUTE_TYPES = {"0"}

SEATTLE_CENTER = (47.6062, -122.3321)

# Loaded on startup
route_shapes = {}  # KCM route_id -> {name, desc, coords}
st_route_shapes = {}  # ST route_id -> {name, desc, coords}
st_trip_to_route = {}  # "40_<trip_id>" -> route_id
st_light_rail_routes = set()  # route_ids that are light rail

# Isochrone data (loaded on startup)
iso_stops = {}  # stop_id -> (lat, lon)
iso_stop_times = {}  # trip_id -> [(stop_id, arr_sec, dep_sec), ...] sorted by sequence
iso_trips_at_stop = {}  # stop_id -> [(trip_id, idx_in_trip, dep_sec), ...] sorted by dep_sec
iso_stop_id_to_idx = {}  # stop_id -> index in KDTree arrays
iso_stop_ids_list = []  # ordered list of stop_ids matching KDTree
iso_stop_kdtree = None  # scipy KDTree for spatial queries
iso_dep_keys = {}  # stop_id -> [dep_sec, ...] for binary search in RAPTOR

# Neighborhood connectivity cache
_neighborhood_cache = {}
_neighborhood_cache_time = 0
NEIGHBORHOOD_CACHE_TTL = 900  # 15 minutes

# Isochrone constants
WALK_SPEED_MPH = 3.0
MANHATTAN_FACTOR = 1.3
MAX_WALK_MILES = 0.5
TRANSFER_WALK_MILES = 0.25
MAX_TRAVEL_SEC = 90 * 60
RAPTOR_ROUNDS = 3
ISO_TIME_THRESHOLDS = [5, 10, 20, 30, 45, 60, 90]
ISO_COLORS = ["#e31a1c", "#e8451c", "#ed6e1c", "#f2981c", "#c76dba", "#9b3fb5", "#6a0dad"]

# Median household income by neighborhood (ACS 2019-2023 estimates)
NEIGHBORHOOD_INCOME = {
    "Downtown": 77_500,
    "Capitol Hill": 138_234,
    "University District": 44_115,
    "Ballard": 110_000,
    "Fremont": 115_000,
    "Wallingford": 135_000,
    "Green Lake": 155_000,
    "Ravenna": 140_000,
    "Roosevelt": 110_000,
    "Northgate": 65_000,
    "Lake City": 85_000,
    "Wedgwood": 142_000,
    "Sand Point": 95_000,
    "Laurelhurst": 250_000,
    "Madison Park": 210_000,
    "Central District": 95_000,
    "First Hill": 85_000,
    "International District": 37_000,
    "SoDo": 60_000,
    "Georgetown": 80_000,
    "Beacon Hill": 82_000,
    "Columbia City": 95_000,
    "Rainier Beach": 101_436,
    "Seward Park": 150_000,
    "Mount Baker": 105_000,
    "West Seattle": 114_780,
    "South Lake Union": 130_000,
    "Queen Anne": 130_000,
    "Magnolia": 155_000,
    "Phinney Ridge": 140_000,
    "Greenwood": 115_000,
    "Bitter Lake": 72_000,
    "Maple Leaf": 125_000,
    "Montlake": 216_000,
    "Eastlake": 105_000,
    "Belltown": 138_558,
    "Pioneer Square": 55_000,
    "Rainier Valley": 85_000,
    "White Center": 82_500,
    "Burien": 90_597,
}

# Population density by neighborhood (people per sq mile, ACS 2019-2023 / Statistical Atlas)
NEIGHBORHOOD_DENSITY = {
    "Downtown": 18000, "Belltown": 38000, "Pioneer Square": 7000,
    "International District": 15000, "SoDo": 1500, "First Hill": 27000,
    "Capitol Hill": 16500, "South Lake Union": 10000, "Central District": 14400,
    "Montlake": 8800, "Madison Park": 9600, "Eastlake": 15700,
    "Queen Anne": 12000, "Magnolia": 6400, "Fremont": 12600,
    "Wallingford": 10500, "Phinney Ridge": 11400, "Green Lake": 9900,
    "Greenwood": 10400, "Ballard": 12100, "University District": 14600,
    "Ravenna": 9900, "Roosevelt": 9900, "Northgate": 9900,
    "Maple Leaf": 9900, "Lake City": 9500, "Wedgwood": 9600,
    "Sand Point": 5000, "Laurelhurst": 6300, "Bitter Lake": 9900,
    "Beacon Hill": 9900, "Mount Baker": 8300, "Columbia City": 9900,
    "Seward Park": 6300, "Rainier Beach": 7000, "Rainier Valley": 8100,
    "Georgetown": 5000, "West Seattle": 9400, "White Center": 6600,
    "Burien": 5200,
}

# Geographic constraint flags: peninsula, waterfront dead-end, or island geography
# that inherently limits transit routing options regardless of political factors
NEIGHBORHOOD_GEOGRAPHY = {
    "Magnolia": "peninsula",        # Connected by only 3 roads; Discovery Park blocks west
    "Laurelhurst": "peninsula",     # Surrounded by water on 3 sides (Union Bay + Lake WA)
    "Madison Park": "waterfront",   # Dead-end at Lake Washington shoreline
    "Seward Park": "peninsula",     # Narrow neck connecting to Bailey Peninsula + lakefront
    "Sand Point": "waterfront",     # Dead-end at Magnuson Park / Lake Washington
    "West Seattle": "peninsula",    # Separated by Duwamish; bridge-dependent access
    "Montlake": "waterfront",       # Pinched between Portage Bay and the Arboretum/520
}

# Transit investment cost model: per-unit costs for budget allocation optimizer
TRANSIT_COST_MODEL = {
    "increased_frequency": {
        "label": "Increase Bus Frequency",
        "unit": "bus-year",
        "cost_per_unit": 600_000,
        "min_budget": 0,
        "color": "#2980b9",
        "description": "Add buses to existing routes to reduce wait times",
    },
    "new_routes": {
        "label": "New Bus Routes",
        "unit": "route",
        "cost_per_unit": 3_000_000,
        "min_budget": 5_000_000,
        "color": "#27ae60",
        "description": "Create new routes connecting underserved neighborhoods",
    },
    "brt": {
        "label": "Bus Rapid Transit (BRT)",
        "unit": "mile",
        "cost_per_unit": 30_000_000,
        "min_budget": 20_000_000,
        "color": "#e67e22",
        "description": "Dedicated-lane rapid bus corridors with stations",
    },
    "light_rail": {
        "label": "Light Rail Extension",
        "unit": "mile",
        "cost_per_unit": 500_000_000,
        "min_budget": 200_000_000,
        "color": "#8e44ad",
        "description": "Extend Link light rail to new neighborhoods",
    },
    "stop_improvement": {
        "label": "Stop & Station Upgrades",
        "unit": "stop",
        "cost_per_unit": 150_000,
        "min_budget": 0,
        "color": "#95a5a6",
        "description": "Shelters, real-time info, accessibility improvements",
    },
}

# Budget tier allocation percentages
BUDGET_TIERS = [
    (5_000_000, "<$5M", {"increased_frequency": 70, "stop_improvement": 30}),
    (20_000_000, "$5M-$20M", {"increased_frequency": 45, "new_routes": 25, "stop_improvement": 30}),
    (50_000_000, "$20M-$50M", {"increased_frequency": 30, "new_routes": 20, "brt": 35, "stop_improvement": 15}),
    (200_000_000, "$50M-$200M", {"increased_frequency": 15, "new_routes": 15, "brt": 45, "stop_improvement": 15, "light_rail": 10}),
    (float("inf"), "$200M+", {"increased_frequency": 10, "new_routes": 10, "brt": 25, "light_rail": 45, "stop_improvement": 10}),
]

SEATTLE_NEIGHBORHOODS = [
    ("Downtown", 47.6062, -122.3321),
    ("Capitol Hill", 47.6253, -122.3222),
    ("University District", 47.6614, -122.3131),
    ("Ballard", 47.6677, -122.3845),
    ("Fremont", 47.6510, -122.3505),
    ("Wallingford", 47.6615, -122.3360),
    ("Green Lake", 47.6801, -122.3290),
    ("Ravenna", 47.6760, -122.3080),
    ("Roosevelt", 47.6780, -122.3175),
    ("Northgate", 47.7068, -122.3274),
    ("Lake City", 47.7130, -122.2900),
    ("Wedgwood", 47.6880, -122.2920),
    ("Sand Point", 47.6830, -122.2650),
    ("Laurelhurst", 47.6590, -122.2770),
    ("Madison Park", 47.6340, -122.2770),
    ("Central District", 47.6090, -122.2990),
    ("First Hill", 47.6083, -122.3250),
    ("International District", 47.5985, -122.3270),
    ("SoDo", 47.5800, -122.3340),
    ("Georgetown", 47.5430, -122.3200),
    ("Beacon Hill", 47.5680, -122.3100),
    ("Columbia City", 47.5600, -122.2870),
    ("Rainier Beach", 47.5230, -122.2630),
    ("Seward Park", 47.5500, -122.2650),
    ("Mount Baker", 47.5800, -122.2960),
    ("West Seattle", 47.5630, -122.3870),
    ("South Lake Union", 47.6265, -122.3380),
    ("Queen Anne", 47.6372, -122.3575),
    ("Magnolia", 47.6400, -122.3990),
    ("Phinney Ridge", 47.6720, -122.3550),
    ("Greenwood", 47.6900, -122.3550),
    ("Bitter Lake", 47.7200, -122.3500),
    ("Maple Leaf", 47.6930, -122.3160),
    ("Montlake", 47.6420, -122.3050),
    ("Eastlake", 47.6360, -122.3250),
    ("Belltown", 47.6150, -122.3480),
    ("Pioneer Square", 47.6020, -122.3340),
    ("Rainier Valley", 47.5420, -122.2800),
    ("White Center", 47.5170, -122.3540),
    ("Burien", 47.4700, -122.3470),
]


def haversine_miles(lon1, lat1, lon2, lat2):
    """Return distance in miles between two (lon, lat) points."""
    R = 3958.8  # Earth radius in miles
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    )
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def route_length_miles(coords):
    """Sum haversine distances along a list of [lon, lat] coordinate pairs."""
    total = 0.0
    for i in range(len(coords) - 1):
        total += haversine_miles(coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1])
    return round(total, 2)


def download_file(url, path):
    """Download a file if not already present."""
    if os.path.exists(path):
        print(f"Using cached: {path}")
        return
    print(f"Downloading {url}...")
    resp = requests.get(url, timeout=60)
    resp.raise_for_status()
    with open(path, "wb") as f:
        f.write(resp.content)
    print(f"Saved {path} ({len(resp.content) / 1e6:.1f} MB)")


def parse_gtfs_shapes(zip_path, route_type_filter=None):
    """Parse a GTFS zip and return route shapes and metadata.

    Args:
        zip_path: Path to GTFS zip file.
        route_type_filter: If set, only include routes with these route_types.

    Returns:
        (shapes_dict, trip_to_route, matching_route_ids)
        shapes_dict: route_id -> {name, desc, coords}
        trip_to_route: "40_<trip_id>" -> route_id (only for ST)
        matching_route_ids: set of route_ids matching the filter
    """
    with zipfile.ZipFile(zip_path) as z:
        # 1. Parse routes.txt
        route_info = {}
        filtered_route_ids = set()
        with z.open("routes.txt") as f:
            for row in csv.DictReader(io.TextIOWrapper(f)):
                rid = row["route_id"]
                route_info[rid] = {
                    "short_name": row["route_short_name"],
                    "desc": row.get("route_desc", ""),
                }
                if route_type_filter is None or row["route_type"] in route_type_filter:
                    filtered_route_ids.add(rid)

        # 2. Parse trips.txt
        route_shape_ids = defaultdict(set)
        trip_to_route = {}
        with z.open("trips.txt") as f:
            for row in csv.DictReader(io.TextIOWrapper(f)):
                rid = row["route_id"]
                if rid not in filtered_route_ids:
                    continue
                if row.get("shape_id"):
                    route_shape_ids[rid].add(row["shape_id"])
                trip_to_route["40_" + row["trip_id"]] = rid

        # 3. Parse shapes.txt
        shapes = defaultdict(list)
        with z.open("shapes.txt") as f:
            for row in csv.DictReader(io.TextIOWrapper(f)):
                shapes[row["shape_id"]].append(
                    (
                        int(row["shape_pt_sequence"]),
                        float(row["shape_pt_lat"]),
                        float(row["shape_pt_lon"]),
                    )
                )

        for shape_id in shapes:
            shapes[shape_id].sort(key=lambda x: x[0])

        # 4. Pick best shape per route
        result = {}
        for rid, shape_ids in route_shape_ids.items():
            best = max(shape_ids, key=lambda sid: len(shapes.get(sid, [])))
            pts = shapes.get(best, [])
            if not pts:
                continue
            info = route_info.get(rid, {})
            coords = [[lon, lat] for _, lat, lon in pts]
            result[rid] = {
                "name": info.get("short_name", rid),
                "desc": info.get("desc", ""),
                "coords": coords,
                "length_miles": route_length_miles(coords),
            }

        return result, trip_to_route, filtered_route_ids


def _gtfs_time_to_seconds(t):
    """Parse GTFS time string 'HH:MM:SS' to seconds since midnight. Handles >24:00:00."""
    parts = t.split(":")
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(float(parts[2]))


def load_isochrone_data():
    """Parse stops, stop_times, calendar, and trips from both GTFS zips for isochrone computation."""
    global iso_stops, iso_stop_times, iso_trips_at_stop
    global iso_stop_id_to_idx, iso_stop_ids_list, iso_stop_kdtree, iso_dep_keys

    today = datetime.date.today()
    today_str = today.strftime("%Y%m%d")
    weekday_col = [
        "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
    ][today.weekday()]

    all_stops = {}
    all_stop_times_raw = defaultdict(list)

    for zip_path, prefix in [(KCM_GTFS_PATH, "kcm"), (ST_GTFS_PATH, "st")]:
        with zipfile.ZipFile(zip_path) as z:
            # 1. Parse calendar.txt -> active service_ids for today
            active_services = set()
            with z.open("calendar.txt") as f:
                for row in csv.DictReader(io.TextIOWrapper(f)):
                    if (
                        row[weekday_col] == "1"
                        and row["start_date"] <= today_str
                        and row["end_date"] >= today_str
                    ):
                        active_services.add(row["service_id"])

            # 2. Parse trips.txt -> active trip_ids
            active_trips = set()
            with z.open("trips.txt") as f:
                for row in csv.DictReader(io.TextIOWrapper(f)):
                    if row["service_id"] in active_services:
                        active_trips.add(row["trip_id"])

            # 3. Parse stops.txt
            with z.open("stops.txt") as f:
                for row in csv.DictReader(io.TextIOWrapper(f)):
                    loc_type = row.get("location_type", "0")
                    if loc_type in ("0", ""):
                        sid = f"{prefix}:{row['stop_id']}"
                        all_stops[sid] = (float(row["stop_lat"]), float(row["stop_lon"]))

            # 4. Parse stop_times.txt (only active trips)
            with z.open("stop_times.txt") as f:
                for row in csv.DictReader(io.TextIOWrapper(f)):
                    if row["trip_id"] not in active_trips:
                        continue
                    tid = f"{prefix}:{row['trip_id']}"
                    sid = f"{prefix}:{row['stop_id']}"
                    arr = _gtfs_time_to_seconds(row["arrival_time"])
                    dep = _gtfs_time_to_seconds(row["departure_time"])
                    seq = int(row["stop_sequence"])
                    all_stop_times_raw[tid].append((seq, sid, arr, dep))

    # Sort each trip's stops by sequence
    stop_times_final = {}
    for tid, entries in all_stop_times_raw.items():
        entries.sort(key=lambda x: x[0])
        stop_times_final[tid] = [(sid, arr, dep) for _, sid, arr, dep in entries]

    # Build trips_at_stop index: stop_id -> [(trip_id, idx_in_trip, dep_sec), ...]
    trips_at_stop_tmp = defaultdict(list)
    for tid, stops_seq in stop_times_final.items():
        for idx, (sid, _arr, dep) in enumerate(stops_seq):
            trips_at_stop_tmp[sid].append((tid, idx, dep))

    # Sort by departure time for binary search
    for sid in trips_at_stop_tmp:
        trips_at_stop_tmp[sid].sort(key=lambda x: x[2])

    # Build KDTree for spatial queries
    stop_ids_list = list(all_stops.keys())
    coords = np.array([all_stops[sid] for sid in stop_ids_list])
    kdtree = KDTree(coords)

    # Assign globals
    iso_stops = all_stops
    iso_stop_times = stop_times_final
    iso_trips_at_stop = dict(trips_at_stop_tmp)
    iso_stop_ids_list = stop_ids_list
    iso_stop_id_to_idx = {sid: i for i, sid in enumerate(stop_ids_list)}
    iso_stop_kdtree = kdtree
    iso_dep_keys = {sid: [d[2] for d in deps] for sid, deps in trips_at_stop_tmp.items()}

    print(
        f"Isochrone data: {len(iso_stops)} stops, {len(iso_stop_times)} trips, "
        f"{sum(len(v) for v in iso_trips_at_stop.values())} stop-time entries"
    )


def load_all_gtfs():
    """Download and parse both KCM and Sound Transit GTFS data."""
    global route_shapes, st_route_shapes, st_trip_to_route, st_light_rail_routes

    # King County Metro (all routes)
    download_file(KCM_GTFS_URL, KCM_GTFS_PATH)
    route_shapes, _, _ = parse_gtfs_shapes(KCM_GTFS_PATH)
    print(f"Loaded {len(route_shapes)} KCM bus route shapes")

    # Sound Transit (light rail only)
    download_file(ST_GTFS_URL, ST_GTFS_PATH)
    st_route_shapes, st_trip_to_route, st_light_rail_routes = parse_gtfs_shapes(
        ST_GTFS_PATH, route_type_filter=LIGHT_RAIL_ROUTE_TYPES
    )
    print(f"Loaded {len(st_route_shapes)} light rail route shapes")
    print(
        f"Light rail routes: {', '.join(st_route_shapes.get(r, {}).get('name', r) for r in st_light_rail_routes)}"
    )

    # Load isochrone data (stops, stop_times, calendar)
    load_isochrone_data()


def _count_kcm_vehicles_by_route():
    """Fetch KCM vehicle positions and return {route_id: count}."""
    try:
        resp = requests.get(KCM_VEHICLE_POSITIONS_URL, timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, json.JSONDecodeError):
        return {}, []

    counts = defaultdict(int)
    entities = data.get("entity", [])
    for entity in entities:
        vehicle = entity.get("vehicle", {})
        trip = vehicle.get("trip", {})
        rid = trip.get("route_id")
        if rid:
            counts[rid] += 1

    return dict(counts), entities


def _count_st_trains_by_route():
    """Fetch ST vehicle positions and return {route_id: count} for light rail only."""
    try:
        resp = requests.get(ST_VEHICLES_URL, timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, json.JSONDecodeError):
        return {}, []

    counts = defaultdict(int)
    vehicles = data.get("data", {}).get("list", [])
    for vehicle in vehicles:
        trip_status = vehicle.get("tripStatus", {})
        if not trip_status.get("position"):
            continue

        trip_id = vehicle.get("tripId", "")
        route_id = st_trip_to_route.get(trip_id, "")
        if not route_id:
            for rid in st_light_rail_routes:
                if rid in trip_id:
                    route_id = rid
                    break

        if route_id in st_light_rail_routes:
            counts[route_id] += 1

    return dict(counts), vehicles


@app.route("/api/buses")
def buses_geojson():
    """Fetch live bus positions from KCM and return as GeoJSON."""
    try:
        resp = requests.get(KCM_VEHICLE_POSITIONS_URL, timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, json.JSONDecodeError):
        return Response(
            json.dumps({"type": "FeatureCollection", "features": []}),
            mimetype="application/json",
        )

    features = []
    for entity in data.get("entity", []):
        vehicle = entity.get("vehicle", {})
        position = vehicle.get("position", {})
        lat = position.get("latitude")
        lon = position.get("longitude")
        if lat is None or lon is None:
            continue

        trip = vehicle.get("trip", {})
        vehicle_info = vehicle.get("vehicle", {})
        route_id = trip.get("route_id", "?")
        route = route_shapes.get(route_id, {})

        bearing = position.get("bearing")

        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {
                    "vehicle_id": vehicle_info.get("id", ""),
                    "route_id": route_id,
                    "route_name": route.get("name", route_id),
                    "status": vehicle.get("current_status", ""),
                    "stop_id": vehicle.get("stop_id", ""),
                    "bearing": bearing,
                },
            }
        )

    geojson = {"type": "FeatureCollection", "features": features}
    return Response(json.dumps(geojson), mimetype="application/json")


@app.route("/api/routes")
def routes_geojson():
    """Return GeoJSON of route shapes for currently active buses with vehicle counts."""
    vehicle_counts, entities = _count_kcm_vehicles_by_route()

    active_route_ids = set(vehicle_counts.keys())

    features = []
    for route_id in active_route_ids:
        shape = route_shapes.get(route_id)
        if not shape or len(shape["coords"]) < 2:
            continue

        vc = vehicle_counts.get(route_id, 0)
        length = shape.get("length_miles", 0)
        density = round(vc / length, 2) if length > 0 else 0

        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": shape["coords"],
                },
                "properties": {
                    "route_id": route_id,
                    "route_name": shape["name"],
                    "route_desc": shape["desc"],
                    "vehicle_count": vc,
                    "length_miles": length,
                    "density": density,
                },
            }
        )

    geojson = {"type": "FeatureCollection", "features": features}
    return Response(json.dumps(geojson), mimetype="application/json")


@app.route("/api/trains")
def trains_geojson():
    """Fetch live light rail positions from Sound Transit OBA API."""
    try:
        resp = requests.get(ST_VEHICLES_URL, timeout=10)
        resp.raise_for_status()
        data = resp.json()
    except (requests.RequestException, json.JSONDecodeError):
        return Response(
            json.dumps({"type": "FeatureCollection", "features": []}),
            mimetype="application/json",
        )

    features = []
    for vehicle in data.get("data", {}).get("list", []):
        trip_status = vehicle.get("tripStatus", {})
        position = trip_status.get("position")
        if not position:
            continue

        lat = position.get("lat")
        lon = position.get("lon")
        if lat is None or lon is None:
            continue

        # Match route by exact trip lookup or by route_id embedded in trip string
        trip_id = vehicle.get("tripId", "")
        route_id = st_trip_to_route.get(trip_id, "")
        if not route_id:
            for rid in st_light_rail_routes:
                if rid in trip_id:
                    route_id = rid
                    break

        if route_id not in st_light_rail_routes:
            continue

        route = st_route_shapes.get(route_id, {})
        vehicle_id = vehicle.get("vehicleId", "").replace("40_", "")
        orientation = trip_status.get("orientation")

        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
                "properties": {
                    "vehicle_id": vehicle_id,
                    "route_id": route_id,
                    "route_name": route.get("name", route_id),
                    "route_desc": route.get("desc", ""),
                    "status": vehicle.get("status", ""),
                    "phase": vehicle.get("phase", ""),
                    "bearing": orientation,
                },
            }
        )

    geojson = {"type": "FeatureCollection", "features": features}
    return Response(json.dumps(geojson), mimetype="application/json")


@app.route("/api/rail-routes")
def rail_routes_geojson():
    """Return GeoJSON of light rail route shapes with train counts."""
    train_counts, _ = _count_st_trains_by_route()

    features = []
    for route_id in st_light_rail_routes:
        shape = st_route_shapes.get(route_id)
        if not shape or len(shape["coords"]) < 2:
            continue

        vc = train_counts.get(route_id, 0)
        length = shape.get("length_miles", 0)
        density = round(vc / length, 2) if length > 0 else 0

        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": shape["coords"],
                },
                "properties": {
                    "route_id": route_id,
                    "route_name": shape["name"],
                    "route_desc": shape["desc"],
                    "vehicle_count": vc,
                    "length_miles": length,
                    "density": density,
                },
            }
        )

    geojson = {"type": "FeatureCollection", "features": features}
    return Response(json.dumps(geojson), mimetype="application/json")


def _run_raptor(origin_lat, origin_lon, departure_time_sec):
    """Run RAPTOR-like transit routing from an origin point.

    Returns dict mapping stop_id -> travel_seconds from departure, or empty dict.
    """
    if iso_stop_kdtree is None:
        return {}

    # Find walkable stops from origin
    max_walk_deg = MAX_WALK_MILES / 69.0 * MANHATTAN_FACTOR
    origin_point = np.array([origin_lat, origin_lon])
    nearby_indices = iso_stop_kdtree.query_ball_point(origin_point, max_walk_deg)

    earliest_arrival = {}
    for idx in nearby_indices:
        stop_id = iso_stop_ids_list[idx]
        slat, slon = iso_stops[stop_id]
        dist_miles = haversine_miles(origin_lon, origin_lat, slon, slat)
        if dist_miles > MAX_WALK_MILES:
            continue
        walk_seconds = (dist_miles * MANHATTAN_FACTOR / WALK_SPEED_MPH) * 3600
        if walk_seconds <= MAX_TRAVEL_SEC:
            earliest_arrival[stop_id] = walk_seconds

    if not earliest_arrival:
        return {}

    # RAPTOR rounds
    marked_stops = set(earliest_arrival.keys())

    for _round in range(RAPTOR_ROUNDS):
        newly_reached = {}

        for stop_id in list(marked_stops):
            arr_time = earliest_arrival.get(stop_id, float("inf"))
            if arr_time > MAX_TRAVEL_SEC:
                continue

            abs_time = departure_time_sec + arr_time
            departures = iso_trips_at_stop.get(stop_id)
            if not departures:
                continue

            dep_times = iso_dep_keys.get(stop_id, [])
            lo = bisect.bisect_left(dep_times, abs_time)

            trips_boarded = set()
            for i in range(lo, len(departures)):
                trip_id, board_idx, _dep_time = departures[i]
                if trip_id in trips_boarded:
                    continue
                trips_boarded.add(trip_id)
                if len(trips_boarded) > 5:
                    break

                trip_stops = iso_stop_times[trip_id]
                for next_stop, next_arr, _next_dep in trip_stops[board_idx + 1 :]:
                    travel_sec = next_arr - departure_time_sec
                    if travel_sec > MAX_TRAVEL_SEC:
                        break
                    if travel_sec < 0:
                        continue
                    if travel_sec < earliest_arrival.get(next_stop, float("inf")):
                        earliest_arrival[next_stop] = travel_sec
                        newly_reached[next_stop] = travel_sec

        # Walking transfers
        transfer_walk_deg = TRANSFER_WALK_MILES / 69.0 * MANHATTAN_FACTOR
        transfer_additions = {}
        for stop_id, arr_time in newly_reached.items():
            idx = iso_stop_id_to_idx.get(stop_id)
            if idx is None:
                continue
            neighbors = iso_stop_kdtree.query_ball_point(
                iso_stop_kdtree.data[idx], transfer_walk_deg
            )
            slat1, slon1 = iso_stops[stop_id]
            for n_idx in neighbors:
                n_stop = iso_stop_ids_list[n_idx]
                if n_stop == stop_id:
                    continue
                slat2, slon2 = iso_stops[n_stop]
                dist = haversine_miles(slon1, slat1, slon2, slat2)
                if dist > TRANSFER_WALK_MILES:
                    continue
                walk_sec = (dist * MANHATTAN_FACTOR / WALK_SPEED_MPH) * 3600
                new_arr = arr_time + walk_sec
                if new_arr <= MAX_TRAVEL_SEC and new_arr < earliest_arrival.get(
                    n_stop, float("inf")
                ):
                    earliest_arrival[n_stop] = new_arr
                    transfer_additions[n_stop] = new_arr

        newly_reached.update(transfer_additions)
        marked_stops = set(newly_reached.keys())
        if not marked_stops:
            break

    return earliest_arrival


def _travel_time_to_point(earliest_arrival, dest_lat, dest_lon):
    """Compute travel time from a RAPTOR result to a destination point (seconds)."""
    if iso_stop_kdtree is None or not earliest_arrival:
        return float("inf")

    max_walk_deg = MAX_WALK_MILES / 69.0 * MANHATTAN_FACTOR
    dest_point = np.array([dest_lat, dest_lon])
    nearby_indices = iso_stop_kdtree.query_ball_point(dest_point, max_walk_deg)

    best_time = float("inf")
    for idx in nearby_indices:
        stop_id = iso_stop_ids_list[idx]
        if stop_id not in earliest_arrival:
            continue
        slat, slon = iso_stops[stop_id]
        dist_miles = haversine_miles(dest_lon, dest_lat, slon, slat)
        if dist_miles > MAX_WALK_MILES:
            continue
        walk_sec = (dist_miles * MANHATTAN_FACTOR / WALK_SPEED_MPH) * 3600
        total = earliest_arrival[stop_id] + walk_sec
        if total < best_time:
            best_time = total

    return best_time


def compute_neighborhood_connectivity(departure_time_sec):
    """Compute NxN travel time matrix between all Seattle neighborhoods."""
    import time as _time

    global _neighborhood_cache, _neighborhood_cache_time

    bucket = (departure_time_sec // 900) * 900
    now = _time.time()
    if bucket in _neighborhood_cache and (now - _neighborhood_cache_time) < NEIGHBORHOOD_CACHE_TTL:
        return _neighborhood_cache[bucket]

    n = len(SEATTLE_NEIGHBORHOODS)

    # Run RAPTOR from each neighborhood
    raptor_results = []
    for _i, (name, lat, lon) in enumerate(SEATTLE_NEIGHBORHOODS):
        ea = _run_raptor(lat, lon, departure_time_sec)
        raptor_results.append(ea)

    # Fill NxN matrix
    matrix = [[0.0] * n for _ in range(n)]
    for i in range(n):
        origin_lat = SEATTLE_NEIGHBORHOODS[i][1]
        origin_lon = SEATTLE_NEIGHBORHOODS[i][2]
        ea = raptor_results[i]
        for j in range(n):
            if i == j:
                continue
            dest_lat = SEATTLE_NEIGHBORHOODS[j][1]
            dest_lon = SEATTLE_NEIGHBORHOODS[j][2]

            transit_time = _travel_time_to_point(ea, dest_lat, dest_lon)
            walk_dist = haversine_miles(origin_lon, origin_lat, dest_lon, dest_lat)
            walk_time = (walk_dist * MANHATTAN_FACTOR / WALK_SPEED_MPH) * 3600
            best = min(transit_time, walk_time)
            if best > MAX_TRAVEL_SEC:
                best = MAX_TRAVEL_SEC
            matrix[i][j] = round(best / 60.0, 1)

    # Compute average inbound travel time and distance from downtown
    downtown_lat, downtown_lon = SEATTLE_CENTER
    neighborhoods_result = []
    for i, (name, lat, lon) in enumerate(SEATTLE_NEIGHBORHOODS):
        inbound = [matrix[j][i] for j in range(n) if j != i]
        avg = round(sum(inbound) / len(inbound), 1) if inbound else 0
        travel_times = {}
        for j, (other_name, _, _) in enumerate(SEATTLE_NEIGHBORHOODS):
            if j != i:
                travel_times[other_name] = matrix[j][i]
        income = NEIGHBORHOOD_INCOME.get(name, 0)
        density = NEIGHBORHOOD_DENSITY.get(name, 9000)
        geo_type = NEIGHBORHOOD_GEOGRAPHY.get(name, None)
        dist_from_dt = round(haversine_miles(lon, lat, downtown_lon, downtown_lat), 2)
        neighborhoods_result.append({
            "name": name,
            "lat": lat,
            "lon": lon,
            "avg_travel_min": avg,
            "travel_times": travel_times,
            "median_income": income,
            "pop_density": density,
            "geo_constraint": geo_type,
            "dist_from_downtown_mi": dist_from_dt,
        })

    neighborhoods_result.sort(key=lambda x: x["avg_travel_min"])
    for rank, entry in enumerate(neighborhoods_result, 1):
        entry["rank"] = rank

    # Multivariate OLS regression: transit_time ~ distance + density + geo_constraint
    # Controls for distance from downtown, population density, and peninsula/waterfront geography
    # so residuals isolate unexplained transit service gaps
    n_nb = len(neighborhoods_result)

    # Build feature matrix X (n x 4): [1, distance, log_density, geo_flag]
    # Using log(density) because density effect on transit is diminishing-returns
    y = [nb["avg_travel_min"] for nb in neighborhoods_result]
    X = []
    for nb in neighborhoods_result:
        dist = nb["dist_from_downtown_mi"]
        log_dens = math.log(nb["pop_density"]) if nb["pop_density"] > 0 else 0
        geo_flag = 1.0 if nb["geo_constraint"] else 0.0
        X.append([1.0, dist, log_dens, geo_flag])

    # OLS: beta = (X^T X)^-1 X^T y  (4x4 matrix inversion, no numpy needed)
    k = 4  # number of coefficients
    # X^T X
    XtX = [[sum(X[r][i] * X[r][j] for r in range(n_nb)) for j in range(k)] for i in range(k)]
    # X^T y
    Xty = [sum(X[r][i] * y[r] for r in range(n_nb)) for i in range(k)]

    # Invert 4x4 matrix via Gauss-Jordan elimination
    aug = [XtX[i][:] + [1.0 if i == j else 0.0 for j in range(k)] for i in range(k)]
    for col in range(k):
        max_row = max(range(col, k), key=lambda r: abs(aug[r][col]))
        aug[col], aug[max_row] = aug[max_row], aug[col]
        pivot = aug[col][col]
        if abs(pivot) < 1e-12:
            continue
        aug[col] = [x / pivot for x in aug[col]]
        for row in range(k):
            if row != col:
                factor = aug[row][col]
                aug[row] = [aug[row][c] - factor * aug[col][c] for c in range(2 * k)]
    XtX_inv = [aug[i][k:] for i in range(k)]

    # beta = XtX_inv @ Xty
    beta = [sum(XtX_inv[i][j] * Xty[j] for j in range(k)) for i in range(k)]
    b_intercept, b_distance, b_log_density, b_geo = beta

    incomes = [nb["median_income"] for nb in neighborhoods_result]
    residuals = []
    for idx, nb in enumerate(neighborhoods_result):
        expected = sum(beta[j] * X[idx][j] for j in range(k))
        residual = round(nb["avg_travel_min"] - expected, 1)
        nb["expected_travel_min"] = round(expected, 1)
        nb["transit_residual"] = residual
        residuals.append(residual)

    # Service gap rank: most negative residual = best served (rank #1)
    eff_ranked = sorted(neighborhoods_result, key=lambda x: x["transit_residual"])
    for er, entry in enumerate(eff_ranked, 1):
        entry["effectiveness_rank"] = er

    # Pearson correlation: income vs transit_residual (after controlling for distance+density+geo)
    # Positive correlation = wealthier neighborhoods have less transit than expected,
    # consistent with exclusionary opposition to transit expansion
    mean_inc = sum(incomes) / n_nb
    mean_res = sum(residuals) / n_nb
    cov_ir = sum((inc - mean_inc) * (r - mean_res) for inc, r in zip(incomes, residuals)) / n_nb
    var_inc = sum((inc - mean_inc) ** 2 for inc in incomes) / n_nb
    var_res = sum((r - mean_res) ** 2 for r in residuals) / n_nb
    denom = (var_inc * var_res) ** 0.5
    pearson_r = round(cov_ir / denom, 3) if denom > 0 else 0

    # R-squared for the multivariate model
    ss_res = sum(r ** 2 for r in residuals)
    mean_y = sum(y) / n_nb
    ss_tot = sum((yi - mean_y) ** 2 for yi in y)
    r_squared = round(1 - ss_res / ss_tot, 3) if ss_tot > 0 else 0

    # Flag neighborhoods with both high income and large positive residual
    # as potential transit exclusion indicators
    median_income_all = sorted(incomes)[n_nb // 2]
    for nb in neighborhoods_result:
        is_high_income = nb["median_income"] > median_income_all
        is_underserved = nb["transit_residual"] > 3.0
        nb["exclusion_flag"] = is_high_income and is_underserved

    # Spatial self-sorting: do wealthier households cluster in geo-isolated locations?
    geo_incomes = [nb["median_income"] for nb in neighborhoods_result if nb["geo_constraint"]]
    non_geo_incomes = [nb["median_income"] for nb in neighborhoods_result if not nb["geo_constraint"]]
    avg_geo_income = round(sum(geo_incomes) / len(geo_incomes)) if geo_incomes else 0
    avg_non_geo_income = round(sum(non_geo_incomes) / len(non_geo_incomes)) if non_geo_incomes else 0
    # Point-biserial correlation: income vs geo_flag (binary)
    geo_flags = [1.0 if nb["geo_constraint"] else 0.0 for nb in neighborhoods_result]
    mean_geo = sum(geo_flags) / n_nb
    mean_inc2 = sum(incomes) / n_nb
    cov_ig = sum((inc - mean_inc2) * (g - mean_geo) for inc, g in zip(incomes, geo_flags)) / n_nb
    var_g = sum((g - mean_geo) ** 2 for g in geo_flags) / n_nb
    var_i2 = sum((inc - mean_inc2) ** 2 for inc in incomes) / n_nb
    denom_ig = (var_g * var_i2) ** 0.5
    income_geo_r = round(cov_ig / denom_ig, 3) if denom_ig > 0 else 0

    # Transit ROI score: maximize riders served per dollar invested
    # ROI framing: each component estimates return per unit of investment
    #
    #   ridership_potential (0.35): density * low_car_proxy (inverted income)
    #       = how many people would actually ride new transit here
    #   service_gap (0.25): positive residual = unmet demand, room for improvement
    #       = marginal value of new service is highest where current service is worst
    #   network_multiplier (0.20): centrality * (1 - geo_constraint)
    #       = routes through well-connected, unconstrained areas serve pass-through
    #         riders too, multiplying the investment's reach
    #   transit_dependency (0.20): inverted income normalized
    #       = low-income residents rely on transit; investment here reduces car
    #         dependency, emissions, and transportation cost burden
    all_residuals = [nb["transit_residual"] for nb in neighborhoods_result]
    all_densities = [nb["pop_density"] for nb in neighborhoods_result]
    all_incomes_inv = [1.0 / nb["median_income"] if nb["median_income"] > 0 else 0 for nb in neighborhoods_result]

    def _norm(vals):
        lo, hi = min(vals), max(vals)
        return [(v - lo) / (hi - lo) if hi > lo else 0.5 for v in vals]

    norm_gap = _norm(all_residuals)
    norm_dens = _norm(all_densities)
    norm_low_inc = _norm(all_incomes_inv)

    # Ridership potential: density * transit dependency (people who would ride)
    ridership_raw = [norm_dens[i] * (0.5 + 0.5 * norm_low_inc[i]) for i in range(n_nb)]
    norm_ridership = _norm(ridership_raw)

    for i, nb in enumerate(neighborhoods_result):
        # Centrality: fraction of other neighborhoods reachable within 60 min
        tt = nb["travel_times"]
        reachable = sum(1 for t in tt.values() if t <= 60)
        centrality = reachable / (n_nb - 1) if n_nb > 1 else 0

        # Network multiplier: centrality scaled down if geo-constrained
        # (peninsula routes are dead-ends, fewer pass-through riders)
        geo_factor = 0.3 if nb["geo_constraint"] else 1.0
        net_mult = centrality * geo_factor

        score = (
            norm_ridership[i] * 0.35
            + norm_gap[i] * 0.25
            + net_mult * 0.20
            + norm_low_inc[i] * 0.20
        )
        nb["investment_score"] = round(score, 3)
        nb["investment_centrality"] = round(centrality, 2)
        nb["ridership_potential"] = round(norm_ridership[i], 2)
        nb["network_multiplier"] = round(net_mult, 2)

    # Rank by ROI (highest score = rank #1)
    inv_ranked = sorted(neighborhoods_result, key=lambda x: x["investment_score"], reverse=True)
    for ir, entry in enumerate(inv_ranked, 1):
        entry["investment_rank"] = ir

    dep_h = departure_time_sec // 3600
    dep_m = (departure_time_sec % 3600) // 60
    result = {
        "departure_time": f"{dep_h:02d}:{dep_m:02d}",
        "neighborhoods": neighborhoods_result,
        "matrix": matrix,
        "neighborhood_names": [name for name, _, _ in SEATTLE_NEIGHBORHOODS],
        "regression": {
            "type": "multivariate_ols",
            "controls": ["distance_from_downtown", "log_pop_density", "geo_constraint"],
            "coefficients": {
                "intercept": round(b_intercept, 1),
                "distance_min_per_mi": round(b_distance, 2),
                "log_density": round(b_log_density, 2),
                "geo_constraint_penalty": round(b_geo, 1),
            },
            "r_squared": r_squared,
            "interpretation": (
                f"{round(b_distance, 1)} min/mi from downtown, "
                f"{round(b_log_density, 1)} min per ln(density), "
                f"+{round(b_geo, 1)} min penalty for peninsula/waterfront"
            ),
        },
        "income_transit_correlation": {
            "pearson_r": pearson_r,
            "note": "income vs residual after controlling for distance, density, and geography",
            "interpretation": (
                "Wealthier neighborhoods have less transit access than expected"
                if pearson_r > 0
                else "Wealthier neighborhoods have more transit access than expected"
            ),
        },
        "spatial_sorting": {
            "income_geo_correlation": income_geo_r,
            "avg_income_geo_constrained": avg_geo_income,
            "avg_income_unconstrained": avg_non_geo_income,
            "geo_count": len(geo_incomes),
            "non_geo_count": len(non_geo_incomes),
            "income_premium_pct": round((avg_geo_income / avg_non_geo_income - 1) * 100, 1) if avg_non_geo_income > 0 else 0,
        },
    }

    _neighborhood_cache[bucket] = result
    _neighborhood_cache_time = now
    return result


def _parse_budget(budget_str):
    """Parse flexible budget strings: '$10M', '10000000', '$50,000,000', '1.5B', etc."""
    s = budget_str.strip().replace("$", "").replace(",", "").replace(" ", "")
    multiplier = 1
    if s.lower().endswith("b"):
        multiplier = 1_000_000_000
        s = s[:-1]
    elif s.lower().endswith("m"):
        multiplier = 1_000_000
        s = s[:-1]
    elif s.lower().endswith("k"):
        multiplier = 1_000
        s = s[:-1]
    return int(float(s) * multiplier)


def compute_budget_allocation(total_budget, connectivity_data):
    """Compute optimal transit investment allocation across categories and neighborhoods."""
    neighborhoods = connectivity_data["neighborhoods"]
    n_nb = len(neighborhoods)

    # Determine budget tier
    tier_label = "<$5M"
    allocations = {"increased_frequency": 70, "stop_improvement": 30}
    for threshold, label, alloc in BUDGET_TIERS:
        if total_budget < threshold:
            tier_label = label
            allocations = alloc
            break

    # Pre-compute normalized scores for neighborhood ranking
    all_gaps = [nb.get("transit_residual", 0) for nb in neighborhoods]
    all_roi = [nb.get("investment_score", 0) for nb in neighborhoods]
    all_rider = [nb.get("ridership_potential", 0) for nb in neighborhoods]
    all_dist = [nb.get("dist_from_downtown_mi", 0) for nb in neighborhoods]
    all_centrality = [nb.get("investment_centrality", 0) for nb in neighborhoods]

    def _norm(vals):
        lo, hi = min(vals), max(vals)
        return [(v - lo) / (hi - lo) if hi > lo else 0.5 for v in vals]

    norm_gap = _norm(all_gaps)
    norm_roi = _norm(all_roi)
    norm_rider = _norm(all_rider)
    norm_dist = _norm(all_dist)
    norm_central = _norm(all_centrality)

    # Category-specific neighborhood scoring
    def score_for_category(cat_id, i):
        if cat_id == "increased_frequency":
            return norm_roi[i] * 0.6 + norm_gap[i] * 0.4
        elif cat_id == "new_routes":
            return norm_gap[i] * 0.6 + (1 - norm_central[i]) * 0.4
        elif cat_id == "brt":
            return norm_rider[i] * 0.5 + norm_central[i] * 0.3 + norm_gap[i] * 0.2
        elif cat_id == "light_rail":
            return norm_rider[i] * 0.4 + norm_dist[i] * 0.4 + norm_gap[i] * 0.2
        elif cat_id == "stop_improvement":
            return norm_roi[i] * 0.5 + norm_gap[i] * 0.3 + norm_rider[i] * 0.2
        return 0.5

    # Format budget display
    if total_budget >= 1_000_000_000:
        budget_display = f"${total_budget / 1_000_000_000:.1f}B"
    elif total_budget >= 1_000_000:
        budget_display = f"${total_budget / 1_000_000:.1f}M"
    elif total_budget >= 1_000:
        budget_display = f"${total_budget / 1_000:.0f}K"
    else:
        budget_display = f"${total_budget:,}"

    categories = []
    neighborhood_summary = {nb["name"]: [] for nb in neighborhoods}

    for cat_id, alloc_pct in sorted(allocations.items(), key=lambda x: -x[1]):
        model = TRANSIT_COST_MODEL[cat_id]
        alloc_dollars = int(total_budget * alloc_pct / 100)
        units = max(1, alloc_dollars // model["cost_per_unit"])
        actual_cost = units * model["cost_per_unit"]

        # Rank neighborhoods for this category
        scored = [(i, score_for_category(cat_id, i)) for i in range(n_nb)]
        scored.sort(key=lambda x: -x[1])

        # Assign projects to top neighborhoods
        max_projects = min(units, max(3, n_nb // 3))
        projects = []
        for rank, (idx, score) in enumerate(scored[:max_projects]):
            nb = neighborhoods[idx]
            projects.append({
                "neighborhood": nb["name"],
                "lat": nb["lat"],
                "lon": nb["lon"],
                "score": round(score, 2),
                "priority": rank + 1,
            })
            neighborhood_summary[nb["name"]].append({
                "category": cat_id,
                "label": model["label"],
                "color": model["color"],
                "priority": rank + 1,
            })

        categories.append({
            "id": cat_id,
            "label": model["label"],
            "description": model["description"],
            "color": model["color"],
            "allocation_pct": alloc_pct,
            "allocation_dollars": alloc_dollars,
            "units": units,
            "unit_label": model["unit"] + ("s" if units != 1 else ""),
            "cost_per_unit": model["cost_per_unit"],
            "actual_cost": actual_cost,
            "projects": projects,
        })

    return {
        "total_budget": total_budget,
        "budget_display": budget_display,
        "tier": tier_label,
        "categories": categories,
        "neighborhood_summary": neighborhood_summary,
    }


def compute_isochrone(origin_lat, origin_lon, departure_time_sec):
    """Compute transit isochrone contours from an origin point.

    Returns a GeoJSON FeatureCollection of contour polygons at ISO_TIME_THRESHOLDS.
    """
    import matplotlib.pyplot as plt

    earliest_arrival = _run_raptor(origin_lat, origin_lon, departure_time_sec)
    if not earliest_arrival:
        return {"type": "FeatureCollection", "features": []}

    # Build travel-time grid
    grid_size = 120
    lat_min, lat_max = origin_lat - 0.18, origin_lat + 0.18
    lon_min, lon_max = origin_lon - 0.25, origin_lon + 0.25

    lat_range = np.linspace(lat_min, lat_max, grid_size)
    lon_range = np.linspace(lon_min, lon_max, grid_size)
    LON, LAT = np.meshgrid(lon_range, lat_range)

    # Start with pure walking from origin
    dlat = LAT - origin_lat
    dlon = (LON - origin_lon) * math.cos(math.radians(origin_lat))
    dist_deg = np.sqrt(dlat**2 + dlon**2)
    dist_miles = dist_deg * 69.0
    travel_grid = (dist_miles * MANHATTAN_FACTOR / WALK_SPEED_MPH) * 3600

    # Overlay transit-reachable stops
    for stop_id, arr_time in earliest_arrival.items():
        if arr_time >= MAX_TRAVEL_SEC:
            continue
        slat, slon = iso_stops[stop_id]
        dlat = LAT - slat
        dlon = (LON - slon) * math.cos(math.radians(slat))
        dist_deg = np.sqrt(dlat**2 + dlon**2)
        dist_miles = dist_deg * 69.0
        walk_sec = (dist_miles * MANHATTAN_FACTOR / WALK_SPEED_MPH) * 3600
        total = arr_time + walk_sec
        travel_grid = np.minimum(travel_grid, total)

    # Step 4: Extract contour polygons
    travel_grid_min = travel_grid / 60.0
    fig, ax = plt.subplots()
    cs = ax.contour(LON, LAT, travel_grid_min, levels=ISO_TIME_THRESHOLDS)

    # Extract segments — use get_paths() (modern matplotlib) with allsegs fallback
    def _extract_segments(cs, level_idx):
        """Get coordinate arrays for a contour level, compatible with all matplotlib versions."""
        # Modern API (matplotlib >= 3.8): collections with get_paths()
        try:
            if hasattr(cs, 'collections') and level_idx < len(cs.collections):
                paths = cs.collections[level_idx].get_paths()
                return [p.vertices.tolist() for p in paths if len(p.vertices) >= 5]
        except (AttributeError, IndexError):
            pass
        # Legacy API: allsegs
        try:
            if hasattr(cs, 'allsegs') and level_idx < len(cs.allsegs):
                return [seg.tolist() for seg in cs.allsegs[level_idx]]
        except (AttributeError, IndexError):
            pass
        # Newest API (matplotlib >= 3.14): direct get_paths() on contour set
        try:
            paths = cs.get_paths()
            codes = [lvl for lvl in cs.levels]
            result = []
            for p in paths:
                verts = p.vertices.tolist()
                if len(verts) >= 5:
                    result.append(verts)
            return result
        except (AttributeError, IndexError):
            pass
        return []

    features = []
    for i, level in enumerate(ISO_TIME_THRESHOLDS):
        segs = _extract_segments(cs, i)
        for coords in segs:
            if len(coords) < 5:
                continue
            if len(coords) > 100:
                step = max(1, len(coords) // 100)
                coords = coords[::step]
            if coords[0] != coords[-1]:
                coords.append(coords[0])
            coords = [[round(c[0], 5), round(c[1], 5)] for c in coords]
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Polygon", "coordinates": [coords]},
                    "properties": {
                        "time_minutes": level,
                        "color": ISO_COLORS[i],
                        "label": f"{level} min",
                    },
                }
            )

    plt.close(fig)
    return {"type": "FeatureCollection", "features": features}


@app.route("/api/density")
def density_ranking():
    """Return all active routes ranked by density (vehicles per mile), most dense first."""
    # Bus routes
    vehicle_counts, _ = _count_kcm_vehicles_by_route()
    rows = []
    for route_id, vc in vehicle_counts.items():
        shape = route_shapes.get(route_id)
        if not shape or shape.get("length_miles", 0) <= 0:
            continue
        length = shape["length_miles"]
        density = round(vc / length, 2)
        rows.append(
            {
                "route_id": route_id,
                "route_name": shape["name"],
                "type": "bus",
                "vehicle_count": vc,
                "length_miles": length,
                "density": density,
            }
        )

    # Rail routes
    train_counts, _ = _count_st_trains_by_route()
    for route_id, vc in train_counts.items():
        shape = st_route_shapes.get(route_id)
        if not shape or shape.get("length_miles", 0) <= 0:
            continue
        length = shape["length_miles"]
        density = round(vc / length, 2)
        rows.append(
            {
                "route_id": route_id,
                "route_name": shape["name"],
                "type": "rail",
                "vehicle_count": vc,
                "length_miles": length,
                "density": density,
            }
        )

    rows.sort(key=lambda r: r["density"], reverse=True)

    # Add rank
    for i, row in enumerate(rows):
        row["rank"] = i + 1

    return Response(json.dumps(rows), mimetype="application/json")


@app.route("/api/isochrone")
def isochrone_api():
    """Compute transit isochrone from a clicked point."""
    try:
        lat = float(flask_request.args.get("lat"))
        lon = float(flask_request.args.get("lon"))
    except (TypeError, ValueError):
        return Response(
            json.dumps({"error": "lat and lon are required numeric parameters"}),
            status=400,
            mimetype="application/json",
        )

    time_str = flask_request.args.get("time")
    departure_sec = None
    if time_str:
        try:
            parts = time_str.split(":")
            departure_sec = int(parts[0]) * 3600 + int(parts[1]) * 60
        except (ValueError, IndexError):
            pass

    if departure_sec is None:
        now = datetime.datetime.now()
        departure_sec = now.hour * 3600 + now.minute * 60 + now.second

    geojson = compute_isochrone(lat, lon, departure_sec)
    return Response(json.dumps(geojson), mimetype="application/json")


@app.route("/api/neighborhood-connectivity")
def neighborhood_connectivity_api():
    """Compute neighborhood connectivity rankings."""
    time_str = flask_request.args.get("time")
    departure_sec = None
    if time_str:
        try:
            parts = time_str.split(":")
            departure_sec = int(parts[0]) * 3600 + int(parts[1]) * 60
        except (ValueError, IndexError):
            pass

    if departure_sec is None:
        now = datetime.datetime.now()
        departure_sec = now.hour * 3600 + now.minute * 60 + now.second

    result = compute_neighborhood_connectivity(departure_sec)
    return Response(json.dumps(result), mimetype="application/json")


@app.route("/api/budget-allocation")
def budget_allocation_api():
    """Compute optimal budget allocation across transit investment categories."""
    budget_str = flask_request.args.get("budget", "10M")
    try:
        total_budget = _parse_budget(budget_str)
    except (ValueError, TypeError):
        return Response(
            json.dumps({"error": f"Invalid budget format: {budget_str}"}),
            status=400,
            mimetype="application/json",
        )

    if total_budget <= 0:
        return Response(
            json.dumps({"error": "Budget must be positive"}),
            status=400,
            mimetype="application/json",
        )

    # Get connectivity data (uses cache if available)
    time_str = flask_request.args.get("time")
    departure_sec = None
    if time_str:
        try:
            parts = time_str.split(":")
            departure_sec = int(parts[0]) * 3600 + int(parts[1]) * 60
        except (ValueError, IndexError):
            pass
    if departure_sec is None:
        now = datetime.datetime.now()
        departure_sec = now.hour * 3600 + now.minute * 60 + now.second

    conn_data = compute_neighborhood_connectivity(departure_sec)
    result = compute_budget_allocation(total_budget, conn_data)
    return Response(json.dumps(result), mimetype="application/json")


@app.route("/")
def index():
    """Serve the live bus and train tracker map."""
    m = folium.Map(location=SEATTLE_CENTER, zoom_start=12, tiles="cartodbpositron")

    # Bus route lines (blue dotted)
    rt_bus_routes = Realtime(
        source="/api/routes",
        get_feature_id=JsCode("(f) => { return f.properties.route_id; }"),
        on_each_feature=JsCode(
            """
            (f, layer) => {
                layer.bindTooltip(
                    '<b>Route ' + f.properties.route_name + '</b>' +
                    '<br>' + f.properties.route_desc +
                    '<br><b>Vehicles:</b> ' + f.properties.vehicle_count +
                    '<br><b>Length:</b> ' + f.properties.length_miles + ' mi' +
                    '<br><b>Density:</b> ' + f.properties.density + ' veh/mi',
                    {sticky: true}
                );
            }
            """
        ),
        style=JsCode(
            """
            (f) => {
                return {
                    color: '#2980b9',
                    weight: 3,
                    opacity: 0.6,
                    dashArray: '6 8'
                };
            }
            """
        ),
        interval=30000,
    )
    rt_bus_routes.add_to(m)

    # Light rail route lines (solid green)
    rt_rail_routes = Realtime(
        source="/api/rail-routes",
        get_feature_id=JsCode("(f) => { return f.properties.route_id; }"),
        on_each_feature=JsCode(
            """
            (f, layer) => {
                layer.bindTooltip(
                    '<b>' + f.properties.route_name + '</b>' +
                    '<br>' + f.properties.route_desc +
                    '<br><b>Trains:</b> ' + f.properties.vehicle_count +
                    '<br><b>Length:</b> ' + f.properties.length_miles + ' mi' +
                    '<br><b>Density:</b> ' + f.properties.density + ' veh/mi',
                    {sticky: true}
                );
            }
            """
        ),
        style=JsCode(
            """
            (f) => {
                return {
                    color: '#27ae60',
                    weight: 4,
                    opacity: 0.8
                };
            }
            """
        ),
        interval=30000,
    )
    rt_rail_routes.add_to(m)

    # Bus markers (red arrows with direction, dots if no bearing)
    rt_buses = Realtime(
        source="/api/buses",
        get_feature_id=JsCode("(f) => { return f.properties.vehicle_id; }"),
        point_to_layer=JsCode(
            """
            (f, latlng) => {
                var b = f.properties.bearing;
                if (b !== null && b !== undefined) {
                    var icon = L.divIcon({
                        html: '<div style="' +
                            'font-size: 18px; ' +
                            'color: #e74c3c; ' +
                            'transform: rotate(' + b + 'deg); ' +
                            'text-shadow: 0 0 2px #fff, 0 0 2px #fff;' +
                        '">&#9650;</div>',
                        className: '',
                        iconSize: [18, 18],
                        iconAnchor: [9, 9]
                    });
                    return L.marker(latlng, {icon: icon}).bindPopup(
                        '<b>Route ' + f.properties.route_name + '</b>' +
                        '<br><b>Vehicle:</b> ' + f.properties.vehicle_id +
                        '<br><b>Heading:</b> ' + Math.round(b) + '&deg;' +
                        '<br><b>Status:</b> ' + f.properties.status
                    );
                }
                return L.circleMarker(latlng, {
                    radius: 5,
                    color: '#e74c3c',
                    fillColor: '#e74c3c',
                    fillOpacity: 0.8,
                    weight: 1
                }).bindPopup(
                    '<b>Route ' + f.properties.route_name + '</b>' +
                    '<br><b>Vehicle:</b> ' + f.properties.vehicle_id +
                    '<br><b>Status:</b> ' + f.properties.status
                );
            }
            """
        ),
        interval=5000,
    )
    rt_buses.add_to(m)

    # Train markers (green arrows with direction)
    rt_trains = Realtime(
        source="/api/trains",
        get_feature_id=JsCode("(f) => { return f.properties.vehicle_id; }"),
        point_to_layer=JsCode(
            """
            (f, latlng) => {
                var b = f.properties.bearing;
                var rotation = (b !== null && b !== undefined) ? b : 0;
                var icon = L.divIcon({
                    html: '<div style="' +
                        'font-size: 22px; ' +
                        'color: #27ae60; ' +
                        'transform: rotate(' + rotation + 'deg); ' +
                        'text-shadow: 0 0 3px #fff, 0 0 3px #fff;' +
                    '">&#9650;</div>',
                    className: '',
                    iconSize: [22, 22],
                    iconAnchor: [11, 11]
                });
                var headingStr = (b !== null && b !== undefined) ? Math.round(b) + '&deg;' : 'N/A';
                return L.marker(latlng, {icon: icon}).bindPopup(
                    '<b>' + f.properties.route_name + '</b>' +
                    '<br>' + f.properties.route_desc +
                    '<br><b>Vehicle:</b> ' + f.properties.vehicle_id +
                    '<br><b>Heading:</b> ' + headingStr +
                    '<br><b>Phase:</b> ' + f.properties.phase
                );
            }
            """
        ),
        interval=5000,
    )
    rt_trains.add_to(m)

    # Get JS variable names for all 4 Realtime layers
    bus_routes_var = rt_bus_routes.get_name()
    rail_routes_var = rt_rail_routes.get_name()
    buses_var = rt_buses.get_name()
    trains_var = rt_trains.get_name()
    map_var = m.get_name()

    # Inject custom JavaScript for focus mode
    focus_js = f"""
    (function() {{
        var map = {map_var};
        var busRoutesLayer = {bus_routes_var};
        var railRoutesLayer = {rail_routes_var};
        var busesLayer = {buses_var};
        var trainsLayer = {trains_var};

        window._focusedRouteId = null;
        window._focusedPopup = null;

        // --- Shared panel system: collapsible, draggable, pinned headers ---
        function makePanel(className, title, position, opts) {{
            opts = opts || {{}};
            var maxH = opts.maxHeight || 400;
            var minW = opts.minWidth || 240;
            var startCollapsed = opts.collapsed || false;

            var ctrl = L.control({{ position: position }});
            ctrl.onAdd = function() {{
                var wrap = L.DomUtil.create('div', className);
                wrap.style.cssText = 'background:#fff; border-radius:8px; ' +
                    'box-shadow:0 2px 8px rgba(0,0,0,0.25); font-family:sans-serif; font-size:12px; ' +
                    'min-width:' + minW + 'px; cursor:default; position:relative; display:flex; flex-direction:column; ' +
                    'max-height:' + maxH + 'px;';

                // Header: pinned, draggable, has collapse toggle
                var hdr = document.createElement('div');
                hdr.className = 'panel-header';
                hdr.style.cssText = 'padding:8px 12px; cursor:grab; display:flex; align-items:center; ' +
                    'justify-content:space-between; border-bottom:1px solid #eee; flex-shrink:0; ' +
                    'user-select:none; -webkit-user-select:none; background:#fff; border-radius:8px 8px 0 0;';
                hdr.innerHTML = '<b style="font-size:13px;">' + title + '</b>' +
                    '<span class="panel-toggle" style="cursor:pointer; font-size:16px; color:#888; ' +
                    'padding:0 4px; line-height:1;">&#x25BC;</span>';
                wrap.appendChild(hdr);

                // Body: scrollable content area
                var body = document.createElement('div');
                body.className = 'panel-body';
                body.style.cssText = 'padding:6px 12px 10px 12px; overflow-y:auto; flex:1; ' +
                    'max-height:' + (maxH - 40) + 'px;';
                body.innerHTML = '<span style="color:#888;">Loading...</span>';
                wrap.appendChild(body);

                // Resize handle at bottom
                var resizeBar = document.createElement('div');
                resizeBar.className = 'panel-resize';
                resizeBar.style.cssText = 'height:6px; cursor:ns-resize; background:linear-gradient(transparent, #e0e0e0); ' +
                    'border-radius:0 0 8px 8px; flex-shrink:0; display:flex; align-items:center; justify-content:center;';
                resizeBar.innerHTML = '<span style="display:inline-block; width:30px; height:3px; ' +
                    'background:#bbb; border-radius:2px;"></span>';
                wrap.appendChild(resizeBar);

                // Resize drag logic
                var resizing = false, resizeStartY = 0, resizeStartH = 0;
                function startResize(cy) {{
                    resizing = true;
                    resizeStartY = cy;
                    resizeStartH = body.offsetHeight;
                    resizeBar.style.cursor = 'ns-resize';
                    document.body.style.cursor = 'ns-resize';
                    document.body.style.userSelect = 'none';
                }}
                function moveResize(cy) {{
                    if (!resizing) return;
                    var delta = cy - resizeStartY;
                    var newH = Math.max(60, resizeStartH + delta);
                    body.style.maxHeight = newH + 'px';
                    wrap.style.maxHeight = 'none';
                }}
                function endResize() {{
                    if (!resizing) return;
                    resizing = false;
                    document.body.style.cursor = '';
                    document.body.style.userSelect = '';
                }}
                resizeBar.addEventListener('mousedown', function(e) {{
                    e.preventDefault();
                    e.stopPropagation();
                    startResize(e.clientY);
                }});
                document.addEventListener('mousemove', function(e) {{ if (resizing) moveResize(e.clientY); }});
                document.addEventListener('mouseup', endResize);
                resizeBar.addEventListener('touchstart', function(e) {{
                    e.stopPropagation();
                    startResize(e.touches[0].clientY);
                }}, {{ passive: true }});
                document.addEventListener('touchmove', function(e) {{
                    if (resizing) moveResize(e.touches[0].clientY);
                }}, {{ passive: true }});
                document.addEventListener('touchend', endResize);

                if (startCollapsed) {{
                    body.style.display = 'none';
                    resizeBar.style.display = 'none';
                    hdr.querySelector('.panel-toggle').innerHTML = '&#x25B6;';
                    wrap.style.maxHeight = 'none';
                }}

                // Toggle collapse
                hdr.querySelector('.panel-toggle').addEventListener('click', function(e) {{
                    e.stopPropagation();
                    var hidden = body.style.display === 'none';
                    body.style.display = hidden ? '' : 'none';
                    resizeBar.style.display = hidden ? '' : 'none';
                    this.innerHTML = hidden ? '&#x25BC;' : '&#x25B6;';
                    if (!hidden) {{
                        wrap.style.maxHeight = 'none';
                    }} else {{
                        wrap.style.maxHeight = maxH + 'px';
                    }}
                }});

                // Drag support (mouse + touch)
                var dragging = false, dragOffX = 0, dragOffY = 0;
                function startDrag(cx, cy) {{
                    dragging = true;
                    var rect = wrap.getBoundingClientRect();
                    dragOffX = cx - rect.left;
                    dragOffY = cy - rect.top;
                    wrap.style.position = 'fixed';
                    wrap.style.zIndex = '10000';
                    hdr.style.cursor = 'grabbing';
                }}
                function moveDrag(cx, cy) {{
                    if (!dragging) return;
                    wrap.style.left = (cx - dragOffX) + 'px';
                    wrap.style.top = (cy - dragOffY) + 'px';
                    wrap.style.right = 'auto';
                    wrap.style.bottom = 'auto';
                }}
                function endDrag() {{
                    dragging = false;
                    hdr.style.cursor = 'grab';
                }}
                hdr.addEventListener('mousedown', function(e) {{
                    if (e.target.classList.contains('panel-toggle')) return;
                    e.preventDefault();
                    startDrag(e.clientX, e.clientY);
                }});
                document.addEventListener('mousemove', function(e) {{ moveDrag(e.clientX, e.clientY); }});
                document.addEventListener('mouseup', endDrag);
                hdr.addEventListener('touchstart', function(e) {{
                    if (e.target.classList.contains('panel-toggle')) return;
                    var t = e.touches[0];
                    startDrag(t.clientX, t.clientY);
                }}, {{ passive: true }});
                document.addEventListener('touchmove', function(e) {{
                    if (!dragging) return;
                    var t = e.touches[0];
                    moveDrag(t.clientX, t.clientY);
                }}, {{ passive: true }});
                document.addEventListener('touchend', endDrag);

                L.DomEvent.disableClickPropagation(wrap);
                L.DomEvent.disableScrollPropagation(wrap);
                return wrap;
            }};
            ctrl.addTo(map);
            return ctrl;
        }}

        // Helper: set layer visibility based on route_id match
        function applyFocus(routeId) {{
            // Bus route lines
            busRoutesLayer._container.eachLayer(function(layer) {{
                if (!layer.feature) return;
                var rid = layer.feature.properties.route_id;
                if (routeId && rid !== routeId) {{
                    layer.setStyle({{ opacity: 0 }});
                    if (layer.getTooltip()) layer.closeTooltip();
                }} else {{
                    layer.setStyle({{ opacity: 0.6, color: '#2980b9', weight: 3, dashArray: '6 8' }});
                }}
            }});

            // Rail route lines
            railRoutesLayer._container.eachLayer(function(layer) {{
                if (!layer.feature) return;
                var rid = layer.feature.properties.route_id;
                if (routeId && rid !== routeId) {{
                    layer.setStyle({{ opacity: 0 }});
                    if (layer.getTooltip()) layer.closeTooltip();
                }} else {{
                    layer.setStyle({{ opacity: 0.8, color: '#27ae60', weight: 4 }});
                }}
            }});

            // Bus markers (mix of circleMarkers and divIcon markers)
            busesLayer._container.eachLayer(function(layer) {{
                if (!layer.feature) return;
                var rid = layer.feature.properties.route_id;
                var hidden = routeId && rid !== routeId;
                if (layer.setStyle) {{
                    layer.setStyle({{ opacity: hidden ? 0 : 1, fillOpacity: hidden ? 0 : 0.8 }});
                }}
                var el = layer.getElement && layer.getElement();
                if (el) {{
                    el.style.display = hidden ? 'none' : '';
                }}
            }});

            // Train markers
            trainsLayer._container.eachLayer(function(layer) {{
                if (!layer.feature) return;
                var rid = layer.feature.properties.route_id;
                var el = layer.getElement && layer.getElement();
                if (el) {{
                    el.style.display = (routeId && rid !== routeId) ? 'none' : '';
                }}
            }});
        }}

        function resetFocus() {{
            window._focusedRouteId = null;
            if (window._focusedPopup) {{
                map.closePopup(window._focusedPopup);
                window._focusedPopup = null;
            }}
            applyFocus(null);
        }}

        function focusRoute(routeId, latlng, props) {{
            window._focusedRouteId = routeId;
            applyFocus(routeId);

            // Build popup content
            var isBus = !props.route_desc || props.route_desc === '';
            var label = isBus ? 'Vehicles' : 'Trains';
            var namePrefix = isBus ? 'Route ' : '';
            var densityStr = props.density !== undefined ? props.density + ' veh/mi' : '';
            var lengthStr = props.length_miles !== undefined ? props.length_miles + ' mi' : '';
            var content = '<div style="min-width:180px">' +
                '<b>' + namePrefix + props.route_name + '</b>' +
                (props.route_desc ? '<br>' + props.route_desc : '') +
                '<br><b>' + label + ':</b> ' + (props.vehicle_count || '?') +
                (lengthStr ? '<br><b>Length:</b> ' + lengthStr : '') +
                (densityStr ? '<br><b>Density:</b> ' + densityStr : '') +
                '</div>';

            if (window._focusedPopup) {{
                map.closePopup(window._focusedPopup);
            }}
            window._focusedPopup = L.popup()
                .setLatLng(latlng)
                .setContent(content)
                .openOn(map);
        }}

        // Attach click handlers to route lines via on_each_feature equivalent
        function attachRouteClickHandlers(realtimeLayer, isRail) {{
            realtimeLayer._container.on('click', function(e) {{
                if (e.layer && e.layer.feature) {{
                    var props = e.layer.feature.properties;
                    if (isRail) {{
                        props.route_desc = props.route_desc || '';
                    }}
                    L.DomEvent.stopPropagation(e);
                    focusRoute(props.route_id, e.latlng, props);
                }}
            }});
        }}

        // Attach click handlers to vehicle markers
        function attachVehicleClickHandlers(realtimeLayer) {{
            realtimeLayer._container.on('click', function(e) {{
                if (e.layer && e.layer.feature) {{
                    L.DomEvent.stopPropagation(e);
                    var rid = e.layer.feature.properties.route_id;
                    // Find the route props from the route layers
                    var routeProps = null;

                    busRoutesLayer._container.eachLayer(function(layer) {{
                        if (layer.feature && layer.feature.properties.route_id === rid) {{
                            routeProps = layer.feature.properties;
                        }}
                    }});
                    if (!routeProps) {{
                        railRoutesLayer._container.eachLayer(function(layer) {{
                            if (layer.feature && layer.feature.properties.route_id === rid) {{
                                routeProps = layer.feature.properties;
                            }}
                        }});
                    }}

                    if (routeProps) {{
                        focusRoute(rid, e.latlng, routeProps);
                    }} else {{
                        focusRoute(rid, e.latlng, {{
                            route_name: e.layer.feature.properties.route_name || rid,
                            route_desc: e.layer.feature.properties.route_desc || '',
                            vehicle_count: '?'
                        }});
                    }}
                }}
            }});
        }}

        // Wait for initial data load then attach handlers
        function setup() {{
            if (!busRoutesLayer._container || !railRoutesLayer._container ||
                !busesLayer._container || !trainsLayer._container) {{
                setTimeout(setup, 1000);
                return;
            }}
            attachRouteClickHandlers(busRoutesLayer, false);
            attachRouteClickHandlers(railRoutesLayer, true);
            attachVehicleClickHandlers(busesLayer);
            attachVehicleClickHandlers(trainsLayer);
        }}

        // Re-apply focus when data refreshes
        busRoutesLayer.on('update', function() {{
            if (window._focusedRouteId) applyFocus(window._focusedRouteId);
        }});
        railRoutesLayer.on('update', function() {{
            if (window._focusedRouteId) applyFocus(window._focusedRouteId);
        }});
        busesLayer.on('update', function() {{
            if (window._focusedRouteId) applyFocus(window._focusedRouteId);
        }});
        trainsLayer.on('update', function() {{
            if (window._focusedRouteId) applyFocus(window._focusedRouteId);
        }});

        // --- Isochrone Mode ---
        var isochroneLayer = null;
        var isoMarker = null;
        var isoActive = false;
        var isoLoading = false;

        var isoColors = {{
            5: '#e31a1c', 10: '#e8451c', 20: '#ed6e1c', 30: '#f2981c',
            45: '#c76dba', 60: '#9b3fb5', 90: '#6a0dad'
        }};

        function clearIsochrone() {{
            if (isochroneLayer) {{
                map.removeLayer(isochroneLayer);
                isochroneLayer = null;
            }}
            if (isoMarker) {{
                map.removeLayer(isoMarker);
                isoMarker = null;
            }}
            isoActive = false;
            var isoPB = panelBody('iso-panel');
            if (isoPB) isoPB.innerHTML = '<span style="color:#888;">Double-click map to compute</span>';
        }}

        function fetchIsochrone(lat, lng) {{
            if (isoLoading) return;
            isoLoading = true;
            clearIsochrone();

            isoMarker = L.circleMarker([lat, lng], {{
                radius: 8, color: '#333', fillColor: '#ff0', fillOpacity: 1, weight: 2
            }}).addTo(map);
            isoMarker.bindPopup('<b>Isochrone Origin</b><br>Computing travel times...').openPopup();

            var isoPB = panelBody('iso-panel');
            if (isoPB) isoPB.innerHTML = '<span style="color:#888;">Computing...</span>';

            fetch('/api/isochrone?lat=' + lat + '&lon=' + lng)
                .then(function(r) {{ return r.json(); }})
                .then(function(geojson) {{
                    isoLoading = false;
                    if (!geojson.features || geojson.features.length === 0) {{
                        isoMarker.setPopupContent('<b>Isochrone Origin</b><br>No transit found nearby.');
                        return;
                    }}

                    var sortedFeatures = geojson.features.slice().sort(function(a, b) {{
                        return b.properties.time_minutes - a.properties.time_minutes;
                    }});

                    isochroneLayer = L.geoJSON({{
                        type: 'FeatureCollection',
                        features: sortedFeatures
                    }}, {{
                        style: function(feature) {{
                            var t = feature.properties.time_minutes;
                            return {{
                                color: isoColors[t] || '#999',
                                fillColor: isoColors[t] || '#999',
                                fillOpacity: 0.25,
                                weight: 2,
                                opacity: 0.8
                            }};
                        }},
                        onEachFeature: function(feature, layer) {{
                            layer.bindTooltip(feature.properties.label, {{sticky: true}});
                        }}
                    }}).addTo(map);

                    isoActive = true;
                    isoMarker.setPopupContent(
                        '<b>Isochrone Origin</b><br>' +
                        '<span style="color:#888;">Double-click elsewhere to move.<br>Click blank space to clear.</span>'
                    );

                    if (isoPB) {{
                        var html = '';
                        [5,10,20,30,45,60,90].forEach(function(t) {{
                            html += '<div style="display:flex;align-items:center;gap:4px;padding:1px 0;">' +
                                '<span style="display:inline-block;width:14px;height:14px;background:' +
                                isoColors[t] + ';border-radius:2px;opacity:0.7;"></span>' +
                                '<span>' + t + ' min</span></div>';
                        }});
                        isoPB.innerHTML = html;
                    }}
                }})
                .catch(function(err) {{
                    isoLoading = false;
                    console.error('Isochrone error:', err);
                    if (isoMarker) isoMarker.setPopupContent('<b>Isochrone Origin</b><br>Error computing isochrone.');
                }});
        }}

        // Click on blank map: reset focus or clear isochrone
        // Isochrone is triggered by double-click to avoid conflicts with other click handlers
        map.on('click', function(e) {{
            if (window._focusedRouteId) {{
                resetFocus();
                return;
            }}
            if (isoActive) {{
                clearIsochrone();
                return;
            }}
        }});

        map.on('dblclick', function(e) {{
            L.DomEvent.preventDefault(e);
            L.DomEvent.stopPropagation(e);
            if (window._focusedRouteId) return;
            fetchIsochrone(e.latlng.lat, e.latlng.lng);
        }});
        map.doubleClickZoom.disable();

        // Close popup also resets focus
        map.on('popupclose', function(e) {{
            if (e.popup === window._focusedPopup) {{
                window._focusedRouteId = null;
                window._focusedPopup = null;
                applyFocus(null);
            }}
        }});

        // --- Create all panels using shared system ---
        makePanel('iso-panel', 'Isochrone', 'bottomleft', {{ maxHeight: 250, minWidth: 140, collapsed: true }});
        makePanel('density-panel', 'Density Ranking', 'topright', {{ maxHeight: 400, minWidth: 220, collapsed: true }});
        makePanel('conn-panel', 'Neighborhood Connectivity', 'topleft', {{ maxHeight: 450, minWidth: 240 }});
        makePanel('eff-panel', 'Spatial Self-Sorting & Transit', 'bottomright', {{ maxHeight: 450, minWidth: 280, collapsed: true }});
        makePanel('inv-panel', 'Transit ROI & Budget', 'bottomleft', {{ maxHeight: 450, minWidth: 280 }});

        // Helper to get the panel body for content updates
        function panelBody(cls) {{
            var el = document.querySelector('.' + cls);
            return el ? el.querySelector('.panel-body') : null;
        }}

        // Init isochrone panel body
        var isoPB = panelBody('iso-panel');
        if (isoPB) isoPB.innerHTML = '<span style="color:#888;">Double-click map to compute</span>';

        function refreshDensity() {{
            fetch('/api/density').then(function(r) {{ return r.json(); }}).then(function(rows) {{
                var el = panelBody('density-panel');
                if (!el) return;
                var html = '<div style="color:#888; font-size:10px; margin-bottom:6px;">vehicles / mile</div>';
                rows.forEach(function(r) {{
                    var color = r.type === 'rail' ? '#27ae60' : '#2980b9';
                    var typeLabel = r.type === 'rail' ? '[Rail]' : '';
                    html += '<div style="padding:2px 0; border-bottom:1px solid #f0f0f0; display:flex; align-items:baseline; gap:6px;">' +
                        '<span style="color:#888; min-width:20px; text-align:right;">' + r.rank + '.</span>' +
                        '<span style="color:' + color + '; font-weight:bold; min-width:50px;">' + r.route_name + '</span>' +
                        '<span style="color:#555;">' + r.density + '</span>' +
                        '<span style="color:#aaa; font-size:10px;">(' + r.vehicle_count + 'v / ' + r.length_miles + 'mi)</span>' +
                        (typeLabel ? ' <span style="color:#27ae60; font-size:9px;">' + typeLabel + '</span>' : '') +
                        '</div>';
                }});
                el.innerHTML = html;
            }});
        }}

        refreshDensity();
        setInterval(refreshDensity, 30000);

        var connMarkers = L.layerGroup().addTo(map);

        var budgetMarkers = L.layerGroup().addTo(map);
        var _budgetMode = false;

        function parseBudgetInput(val) {{
            var s = val.trim().replace(/[$, ]/g, '');
            var mult = 1;
            if (s.match(/[bB]$/)) {{ mult = 1e9; s = s.slice(0, -1); }}
            else if (s.match(/[mM]$/)) {{ mult = 1e6; s = s.slice(0, -1); }}
            else if (s.match(/[kK]$/)) {{ mult = 1e3; s = s.slice(0, -1); }}
            var n = parseFloat(s);
            return isNaN(n) ? 0 : Math.round(n * mult);
        }}

        function fetchBudgetAllocation(budgetStr) {{
            var invEl = panelBody('inv-panel');
            if (invEl) {{
                invEl.querySelector('.budget-results').innerHTML =
                    '<div style="color:#888; padding:10px 0;">Computing allocation...</div>';
            }}
            fetch('/api/budget-allocation?budget=' + encodeURIComponent(budgetStr))
                .then(function(r) {{ return r.json(); }})
                .then(function(data) {{
                    if (data.error) {{
                        if (invEl) invEl.querySelector('.budget-results').innerHTML =
                            '<div style="color:#c00; padding:4px 0;">' + data.error + '</div>';
                        return;
                    }}
                    _budgetMode = true;
                    renderBudgetResults(data);
                }})
                .catch(function(err) {{
                    console.error('Budget allocation error:', err);
                    if (invEl) invEl.querySelector('.budget-results').innerHTML =
                        '<div style="color:#c00; padding:4px 0;">Error computing allocation</div>';
                }});
        }}

        function renderBudgetResults(data) {{
            var invEl = panelBody('inv-panel');
            if (!invEl) return;
            var resultsDiv = invEl.querySelector('.budget-results');
            if (!resultsDiv) return;

            var html = '<div style="margin-bottom:8px; padding:4px 8px; background:#eafaf1; border-radius:4px;">' +
                '<b>' + data.budget_display + '</b> &mdash; Tier: <b>' + data.tier + '</b>' +
                '</div>';

            // Category breakdown bars
            data.categories.forEach(function(cat) {{
                var dollarStr;
                if (cat.allocation_dollars >= 1e9) dollarStr = '$' + (cat.allocation_dollars / 1e9).toFixed(1) + 'B';
                else if (cat.allocation_dollars >= 1e6) dollarStr = '$' + (cat.allocation_dollars / 1e6).toFixed(1) + 'M';
                else if (cat.allocation_dollars >= 1e3) dollarStr = '$' + (cat.allocation_dollars / 1e3).toFixed(0) + 'K';
                else dollarStr = '$' + cat.allocation_dollars.toLocaleString();

                html += '<div style="margin-bottom:6px;">' +
                    '<div style="display:flex; justify-content:space-between; align-items:center;">' +
                    '<span style="font-weight:bold; color:' + cat.color + ';">' + cat.label + '</span>' +
                    '<span style="color:#888; font-size:10px;">' + cat.allocation_pct + '% &mdash; ' + dollarStr + '</span>' +
                    '</div>' +
                    '<div style="background:#eee; border-radius:3px; height:8px; margin:2px 0;">' +
                    '<div style="background:' + cat.color + '; width:' + cat.allocation_pct + '%; height:100%; border-radius:3px; opacity:0.8;"></div>' +
                    '</div>' +
                    '<div style="color:#555; font-size:10px;">' +
                    cat.units + ' ' + cat.unit_label + ' &mdash; ' + cat.description +
                    '</div>';

                // Top 5 project neighborhoods
                html += '<div style="margin-left:8px; margin-top:2px;">';
                cat.projects.slice(0, 5).forEach(function(p) {{
                    html += '<div style="font-size:10px; color:#666; display:flex; gap:4px;">' +
                        '<span style="color:' + cat.color + ';">#' + p.priority + '</span> ' +
                        '<span>' + p.neighborhood + '</span>' +
                        '<span style="color:#aaa; margin-left:auto;">score: ' + p.score + '</span>' +
                        '</div>';
                }});
                if (cat.projects.length > 5) {{
                    html += '<div style="font-size:10px; color:#aaa;">+' + (cat.projects.length - 5) + ' more...</div>';
                }}
                html += '</div></div>';
            }});

            html += '<div style="text-align:center; margin-top:6px;">' +
                '<a href="#" class="budget-back-link" style="color:#2980b9; font-size:11px; text-decoration:none;">' +
                '&larr; Back to ROI Ranking</a></div>';

            resultsDiv.innerHTML = html;

            // Back link handler
            var backLink = resultsDiv.querySelector('.budget-back-link');
            if (backLink) {{
                backLink.addEventListener('click', function(e) {{
                    e.preventDefault();
                    _budgetMode = false;
                    budgetMarkers.clearLayers();
                    refreshConnectivity();
                }});
            }}

            // Update map markers
            budgetMarkers.clearLayers();
            var catColors = {{}};
            data.categories.forEach(function(cat) {{
                catColors[cat.id] = cat.color;
                cat.projects.forEach(function(p) {{
                    var circle = L.circle([p.lat, p.lon], {{
                        radius: 500 + (1 - (p.priority - 1) / cat.projects.length) * 400,
                        color: cat.color,
                        weight: 2,
                        fillColor: cat.color,
                        fillOpacity: 0.15,
                        dashArray: '6 4',
                        interactive: true
                    }});
                    circle.bindTooltip(
                        '<b>' + p.neighborhood + '</b><br>' +
                        '<span style="color:' + cat.color + ';">' + cat.label + '</span><br>' +
                        'Priority: #' + p.priority + ' | Score: ' + p.score,
                        {{ sticky: true }}
                    );
                    budgetMarkers.addLayer(circle);
                }});
            }});
        }}

        function connColor(avgMin, minAvg, maxAvg) {{
            var t = (maxAvg > minAvg) ? (avgMin - minAvg) / (maxAvg - minAvg) : 0;
            var r, g, b;
            if (t < 0.5) {{
                var s = t * 2;
                r = Math.round(39 + (241 - 39) * s);
                g = Math.round(174 + (196 - 174) * s);
                b = Math.round(96 + (15 - 96) * s);
            }} else {{
                var s = (t - 0.5) * 2;
                r = Math.round(241 + (231 - 241) * s);
                g = Math.round(196 + (76 - 196) * s);
                b = Math.round(15 + (60 - 15) * s);
            }}
            return 'rgb(' + r + ',' + g + ',' + b + ')';
        }}

        function showNeighborhoodDetail(nb, minAvg, maxAvg) {{
            var incomeStr = nb.median_income ? '$' + nb.median_income.toLocaleString() : 'N/A';
            var resSign = nb.transit_residual > 0 ? '+' : '';
            var resColor = nb.transit_residual < 0 ? '#27ae60' : '#e74c3c';
            var exclusionBadge = nb.exclusion_flag ?
                '<span style="background:#e74c3c; color:#fff; padding:1px 6px; border-radius:3px; font-size:10px; margin-left:4px;">EXCLUSION INDICATOR</span>' : '';
            var densStr = nb.pop_density ? nb.pop_density.toLocaleString() + '/mi&sup2;' : 'N/A';
            var geoStr = nb.geo_constraint ? '<span style="color:#e67e22;">' + nb.geo_constraint + '</span>' : 'none';
            var invRank = nb.investment_rank || '?';
            var invScore = nb.investment_score ? Math.round(nb.investment_score * 100) : '?';
            var invColor = invRank <= 5 ? '#27ae60' : invRank <= 15 ? '#f39c12' : '#888';
            var riderPct = nb.ridership_potential ? Math.round(nb.ridership_potential * 100) : '?';
            var netMult = nb.network_multiplier ? Math.round(nb.network_multiplier * 100) : '?';
            var content = '<div style="max-height:300px; overflow-y:auto; font-size:12px; min-width:260px;">' +
                '<b>' + nb.name + '</b><br>' +
                '<span style="color:#888;">Transit #' + nb.rank + ' | Service Gap #' + nb.effectiveness_rank +
                ' | <span style="color:' + invColor + ';font-weight:bold;">ROI #' + invRank + ' (' + invScore + '/100)</span></span><br>' +
                '<span style="color:#888;">Avg inbound: ' + nb.avg_travel_min + ' min (expected: ' + nb.expected_travel_min + ')</span><br>' +
                '<span style="color:' + resColor + ';font-weight:bold;">Residual: ' + resSign + nb.transit_residual + ' min</span><br>' +
                '<span style="color:#888;">Distance: ' + nb.dist_from_downtown_mi + ' mi | Density: ' + densStr + '</span><br>' +
                '<span style="color:#888;">Income: ' + incomeStr + ' | Geo constraint: ' + geoStr + '</span><br>' +
                '<span style="color:#888;">Ridership potential: ' + riderPct + '% | Network multiplier: ' + netMult + '%</span>' +
                '<hr style="margin:4px 0;">';
            var entries = Object.entries(nb.travel_times);
            entries.sort(function(a, b) {{ return a[1] - b[1]; }});
            entries.forEach(function(e) {{
                var mins = e[1];
                var barColor = mins >= 90 ? '#d73027' : mins >= 60 ? '#f46d43' : mins >= 30 ? '#fee08b' : '#66bd63';
                content += '<div style="display:flex; justify-content:space-between; gap:8px; padding:1px 0;">' +
                    '<span>' + e[0] + '</span>' +
                    '<span style="color:#555; white-space:nowrap;">' + mins + ' min</span></div>';
            }});
            content += '</div>';
            L.popup()
                .setLatLng([nb.lat, nb.lon])
                .setContent(content)
                .openOn(map);
        }}

        function refreshConnectivity() {{
            fetch('/api/neighborhood-connectivity')
                .then(function(r) {{ return r.json(); }})
                .then(function(data) {{
                    var el = panelBody('conn-panel');
                    if (!el) return;
                    var neighborhoods = data.neighborhoods;
                    var minAvg = neighborhoods[0].avg_travel_min;
                    var maxAvg = neighborhoods[neighborhoods.length - 1].avg_travel_min;

                    var html = '<div style="color:#888; font-size:10px; margin-bottom:6px;">' +
                        'avg transit time (min) at ' + data.departure_time + '</div>';
                    neighborhoods.forEach(function(n) {{
                        var color = connColor(n.avg_travel_min, minAvg, maxAvg);
                        html += '<div class="conn-row" data-idx="' + (n.rank - 1) + '" ' +
                            'style="padding:3px 0; border-bottom:1px solid #f0f0f0; ' +
                            'display:flex; align-items:center; gap:6px; cursor:pointer;" ' +
                            'onmouseover="this.style.background=&#39;#f5f5f5&#39;" onmouseout="this.style.background=&#39;&#39;">' +
                            '<span style="color:#888; min-width:22px; text-align:right; font-size:11px;">' +
                            n.rank + '.</span>' +
                            '<span style="display:inline-block;width:10px;height:10px;' +
                            'background:' + color + ';border-radius:50%;flex-shrink:0;"></span>' +
                            '<span style="font-weight:bold; flex:1;">' + n.name + '</span>' +
                            '<span style="color:#555;">' + n.avg_travel_min + '</span>' +
                            '</div>';
                    }});
                    el.innerHTML = html;

                    // Click handlers for panel rows
                    el.querySelectorAll('.conn-row').forEach(function(row) {{
                        row.addEventListener('click', function() {{
                            var idx = parseInt(this.getAttribute('data-idx'));
                            var nb = neighborhoods[idx];
                            if (nb) showNeighborhoodDetail(nb, minAvg, maxAvg);
                        }});
                    }});

                    // Update map markers
                    connMarkers.clearLayers();
                    neighborhoods.forEach(function(n) {{
                        var color = connColor(n.avg_travel_min, minAvg, maxAvg);
                        var marker = L.circleMarker([n.lat, n.lon], {{
                            radius: n.exclusion_flag ? 11 : 9,
                            color: n.exclusion_flag ? '#e74c3c' : '#333',
                            weight: n.exclusion_flag ? 3 : 1.5,
                            fillColor: color,
                            fillOpacity: 0.85
                        }});
                        var incStr = n.median_income ? '$' + n.median_income.toLocaleString() : 'N/A';
                        var densStr = n.pop_density ? n.pop_density.toLocaleString() + '/mi\u00B2' : 'N/A';
                        var resSign = n.transit_residual > 0 ? '+' : '';
                        var resColor = n.transit_residual < 0 ? '#27ae60' : '#e74c3c';
                        var geoLabel = n.geo_constraint ? '<br><span style="color:#e67e22;">Geo: ' + n.geo_constraint + '</span>' : '';
                        var invRankColor = n.investment_rank <= 5 ? '#27ae60' : n.investment_rank <= 15 ? '#f39c12' : '#888';
                        marker.bindTooltip(
                            '<b>' + n.name + '</b><br>' +
                            'Transit: #' + n.rank + ' | Service gap: #' + n.effectiveness_rank + '<br>' +
                            '<span style="color:' + invRankColor + ';font-weight:bold;">ROI: #' + n.investment_rank + ' (' + Math.round(n.investment_score * 100) + '/100)</span><br>' +
                            'Avg travel: ' + n.avg_travel_min + ' min (expected: ' + n.expected_travel_min + ')<br>' +
                            '<span style="color:' + resColor + '">Residual: ' + resSign + n.transit_residual + ' min</span><br>' +
                            'Income: ' + incStr + ' | Density: ' + densStr + geoLabel,
                            {{ sticky: true }}
                        );
                        marker.on('click', function(e) {{
                            L.DomEvent.stopPropagation(e);
                            showNeighborhoodDetail(n, minAvg, maxAvg);
                        }});
                        connMarkers.addLayer(marker);
                    }});

                    // Spatial self-sorting: large halo circles around geo-constrained neighborhoods
                    // colored by income (red-orange = wealthy, blue = lower income)
                    neighborhoods.forEach(function(n) {{
                        if (!n.geo_constraint) return;
                        var incK = n.median_income / 1000;
                        // Income color: blue (<100K) -> orange (100-150K) -> red (>150K)
                        var haloColor;
                        if (incK < 100) {{
                            haloColor = '#3498db';  // blue - lower income
                        }} else if (incK < 150) {{
                            var s = (incK - 100) / 50;
                            haloColor = 'rgb(' + Math.round(52 + (230-52)*s) + ',' + Math.round(152 + (126-152)*s) + ',' + Math.round(219 + (34-219)*s) + ')';
                        }} else {{
                            haloColor = '#e74c3c';  // red - high income
                        }}
                        var halo = L.circle([n.lat, n.lon], {{
                            radius: 800,
                            color: haloColor,
                            weight: 3,
                            fillColor: haloColor,
                            fillOpacity: 0.12,
                            dashArray: '8 4',
                            interactive: false
                        }});
                        connMarkers.addLayer(halo);
                    }});

                    // Update transit effectiveness panel
                    var effEl = panelBody('eff-panel');
                    if (effEl) {{
                        var effSorted = neighborhoods.slice().sort(function(a, b) {{
                            return a.transit_residual - b.transit_residual;
                        }});
                        var minRes = effSorted[0].transit_residual;
                        var maxRes = effSorted[effSorted.length - 1].transit_residual;

                        var corr = data.income_transit_correlation || {{}};
                        var reg = data.regression || {{}};
                        var ss = data.spatial_sorting || {{}};
                        var corrR = corr.pearson_r || 0;
                        var corrColor = Math.abs(corrR) > 0.15 ? '#e74c3c' : '#888';

                        var rSq = reg.r_squared || 0;
                        var geoR = ss.income_geo_correlation || 0;
                        var geoColor = geoR > 0.15 ? '#e74c3c' : '#888';
                        var avgGeoInc = ss.avg_income_geo_constrained ? '$' + Math.round(ss.avg_income_geo_constrained / 1000) + 'K' : '?';
                        var avgNonInc = ss.avg_income_unconstrained ? '$' + Math.round(ss.avg_income_unconstrained / 1000) + 'K' : '?';
                        var premium = ss.income_premium_pct || 0;

                        var ehtml = '<div style="color:#888; font-size:10px; margin-bottom:4px;">' +
                            'controls: distance + pop density + geography<br>' +
                            'model R&sup2; = ' + rSq + ' | residual r vs income: ' + corrR + '</div>' +
                            '<div style="padding:5px 6px; margin-bottom:6px; border-radius:4px; background:#fdf6ec; font-size:11px; border-left:3px solid #e67e22;">' +
                            '<b>Wealthy households cluster in geo-isolated areas</b><br>' +
                            '<span style="color:#555;">Income-geography r = <b style="color:' + geoColor + '">' + geoR + '</b></span><br>' +
                            '<span style="color:#555;">Avg income (peninsula/waterfront): <b>' + avgGeoInc + '</b></span><br>' +
                            '<span style="color:#555;">Avg income (other neighborhoods): <b>' + avgNonInc + '</b></span><br>' +
                            '<span style="color:#555;">Premium: <b style="color:#e67e22;">+' + premium + '%</b></span>' +
                            '</div>' +
                            '<div style="color:#888; font-size:10px; margin-bottom:4px;">' +
                            '<span style="display:inline-block;width:10px;height:10px;background:#e74c3c;border-radius:50%;border:2px dashed #e74c3c;opacity:0.5;"></span> high-income isolated &nbsp;' +
                            '<span style="display:inline-block;width:10px;height:10px;background:#3498db;border-radius:50%;border:2px dashed #3498db;opacity:0.5;"></span> lower-income isolated</div>';

                        effSorted.forEach(function(n, idx) {{
                            var resRange = maxRes - minRes;
                            var t = resRange > 0 ? (n.transit_residual - minRes) / resRange : 0.5;
                            var eColor;
                            if (t < 0.5) {{
                                var s = t * 2;
                                eColor = 'rgb(' + Math.round(39 + 202*s) + ',' + Math.round(174 - (174-196)*s) + ',' + Math.round(96 - 81*s) + ')';
                            }} else {{
                                var s = (t - 0.5) * 2;
                                eColor = 'rgb(' + Math.round(241 - 10*s) + ',' + Math.round(196 - 120*s) + ',' + Math.round(15 + 45*s) + ')';
                            }}
                            var resSign = n.transit_residual > 0 ? '+' : '';
                            var incStr = n.median_income ? '$' + Math.round(n.median_income / 1000) + 'K' : '?';
                            var rowBg = n.exclusion_flag ? 'background:#fef0f0;' : '';
                            var excIcon = n.exclusion_flag ? '<span title="Exclusion indicator" style="color:#e74c3c; font-size:10px; margin-left:2px;">&#x26A0;</span>' : '';
                            var geoTag = n.geo_constraint ? '<span style="color:#e67e22; font-size:8px; margin-left:2px;" title="' + n.geo_constraint + '">&#x1F30A;</span>' : '';
                            ehtml += '<div class="eff-row" data-name="' + n.name + '" ' +
                                'style="padding:3px 0; border-bottom:1px solid #f0f0f0; ' + rowBg +
                                'display:flex; align-items:center; gap:5px; cursor:pointer;" ' +
                                'onmouseover="this.style.background=&#39;#f5f5f5&#39;" onmouseout="this.style.background=&#39;' + (n.exclusion_flag ? '#fef0f0' : '') + '&#39;">' +
                                '<span style="color:#888; min-width:22px; text-align:right; font-size:11px;">' +
                                (idx + 1) + '.</span>' +
                                '<span style="display:inline-block;width:10px;height:10px;' +
                                'background:' + eColor + ';border-radius:50%;flex-shrink:0;"></span>' +
                                '<span style="font-weight:bold; flex:1;">' + n.name + excIcon + geoTag + '</span>' +
                                '<span style="color:#888; min-width:30px; text-align:right; font-size:10px;">' + incStr + '</span>' +
                                '<span style="color:#888; min-width:28px; text-align:right; font-size:10px;">' +
                                n.dist_from_downtown_mi + 'mi</span>' +
                                '<span style="color:' + (n.transit_residual < 0 ? '#27ae60' : '#e74c3c') +
                                '; min-width:38px; text-align:right; font-weight:bold;">' +
                                resSign + n.transit_residual + '</span>' +
                                '</div>';
                        }});
                        effEl.innerHTML = ehtml;

                        effEl.querySelectorAll('.eff-row').forEach(function(row) {{
                            row.addEventListener('click', function() {{
                                var name = this.getAttribute('data-name');
                                var nb = neighborhoods.find(function(x) {{ return x.name === name; }});
                                if (nb) showNeighborhoodDetail(nb, minAvg, maxAvg);
                            }});
                        }});
                    }}

                    // Update investment priority panel
                    var invEl = panelBody('inv-panel');
                    if (invEl && !_budgetMode) {{
                        var invSorted = neighborhoods.slice().sort(function(a, b) {{
                            return a.investment_rank - b.investment_rank;
                        }});
                        var topScore = invSorted[0].investment_score;
                        var botScore = invSorted[invSorted.length - 1].investment_score;

                        var ihtml = '<div style="display:flex; gap:4px; margin:0 0 8px 0; align-items:center;">' +
                            '<input type="text" class="budget-input" placeholder="$10M" ' +
                            'style="flex:1; padding:4px 8px; border:1px solid #ccc; border-radius:4px; ' +
                            'font-size:12px; font-family:sans-serif;" value="">' +
                            '<button class="budget-btn" style="padding:4px 10px; background:#2980b9; color:#fff; ' +
                            'border:none; border-radius:4px; font-size:11px; cursor:pointer; white-space:nowrap;">Optimize</button>' +
                            '</div>' +
                            '<div class="budget-results"></div>' +
                            '<div class="roi-ranking">';

                        ihtml += '<div style="color:#888; font-size:10px; margin-bottom:6px;">' +
                            'ridership potential 35% + service gap 25% +<br>' +
                            'network multiplier 20% + transit dependency 20%</div>';

                        invSorted.forEach(function(n, idx) {{
                            var scoreRange = topScore - botScore;
                            var t = scoreRange > 0 ? (n.investment_score - botScore) / scoreRange : 0.5;
                            var iR = Math.round(39 + (180 - 39) * (1 - t));
                            var iG = Math.round(174 + (180 - 174) * (1 - t));
                            var iB = Math.round(96 + (180 - 96) * (1 - t));
                            var iColor = 'rgb(' + iR + ',' + iG + ',' + iB + ')';

                            var incStr = n.median_income ? '$' + Math.round(n.median_income / 1000) + 'K' : '?';
                            var densK = n.pop_density ? Math.round(n.pop_density / 1000) + 'K' : '?';
                            var pctScore = Math.round(n.investment_score * 100);
                            var isTop5 = idx < 5;
                            var rowBg = isTop5 ? 'background:#eafaf1;' : '';

                            ihtml += '<div class="inv-row" data-name="' + n.name + '" ' +
                                'style="padding:3px 0; border-bottom:1px solid #f0f0f0; ' + rowBg +
                                'display:flex; align-items:center; gap:5px; cursor:pointer;" ' +
                                'onmouseover="this.style.background=&#39;#f5f5f5&#39;" onmouseout="this.style.background=&#39;' + (isTop5 ? '#eafaf1' : '') + '&#39;">' +
                                '<span style="color:#888; min-width:22px; text-align:right; font-size:11px;">' +
                                (idx + 1) + '.</span>' +
                                '<span style="display:inline-block;width:10px;height:10px;' +
                                'background:' + iColor + ';border-radius:50%;flex-shrink:0;"></span>' +
                                '<span style="font-weight:' + (isTop5 ? 'bold' : 'normal') + '; flex:1;">' + n.name + '</span>' +
                                '<span style="color:#888; font-size:10px; min-width:28px; text-align:right;">' + incStr + '</span>' +
                                '<span style="color:#888; font-size:10px; min-width:24px; text-align:right;">' + densK + '</span>' +
                                '<span style="color:' + (isTop5 ? '#27ae60' : '#888') + '; font-weight:bold; min-width:30px; text-align:right;">' +
                                pctScore + '</span>' +
                                '</div>';
                        }});
                        ihtml += '</div>';
                        invEl.innerHTML = ihtml;

                        // Budget input handlers
                        var budgetInput = invEl.querySelector('.budget-input');
                        var budgetBtn = invEl.querySelector('.budget-btn');
                        if (budgetBtn && budgetInput) {{
                            budgetBtn.addEventListener('click', function() {{
                                var val = budgetInput.value.trim();
                                if (!val) return;
                                var parsed = parseBudgetInput(val);
                                if (parsed <= 0) {{
                                    invEl.querySelector('.budget-results').innerHTML =
                                        '<div style="color:#c00; font-size:11px;">Invalid budget. Try $10M, $500K, etc.</div>';
                                    return;
                                }}
                                invEl.querySelector('.roi-ranking').style.display = 'none';
                                fetchBudgetAllocation(val);
                            }});
                            budgetInput.addEventListener('keydown', function(e) {{
                                if (e.key === 'Enter') budgetBtn.click();
                            }});
                        }}

                        invEl.querySelectorAll('.inv-row').forEach(function(row) {{
                            row.addEventListener('click', function() {{
                                var name = this.getAttribute('data-name');
                                var nb = neighborhoods.find(function(x) {{ return x.name === name; }});
                                if (nb) showNeighborhoodDetail(nb, minAvg, maxAvg);
                            }});
                        }});
                    }}
                }})
                .catch(function(err) {{
                    console.error('Connectivity error:', err);
                    var el = panelBody('conn-panel');
                    if (el) el.innerHTML = '<span style="color:#c00;">Error loading data</span>';
                }});
        }}

        // Load connectivity after a short delay
        setTimeout(refreshConnectivity, 2000);

        // Set up after a short delay to let initial data load
        setTimeout(setup, 3000);
    }})();
    """

    html = m.get_root().render()

    # Inject focus JS at the very end so it runs after all Folium/Leaflet initialization
    html = html.replace("</html>", f"<script>{focus_js}</script></html>")

    return html


def create_app():
    """Factory for gunicorn: loads GTFS data and returns the Flask app."""
    load_all_gtfs()
    return app


if __name__ == "__main__":
    load_all_gtfs()
    port = int(os.environ.get("PORT", 8050))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    print("Starting Seattle Bus & Rail Tracker...")
    print(f"Open http://localhost:{port} in your browser")
    app.run(debug=debug, port=port, host="0.0.0.0")
