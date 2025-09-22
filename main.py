import os
import requests
import json
import base64
import math
from datetime import datetime
import pytz
import geohash as pgh

from flask import Flask, request, jsonify
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp
import firebase_admin
from firebase_admin import credentials, firestore

# --- INITIALIZATION ---
app = Flask(__name__)

# --- CONFIGURATION ---
GOOGLE_ROUTES_API_KEY = os.environ.get("GOOGLE_ROUTES_API_KEY")
FIREBASE_SA_KEY_B64 = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_BASE64")
ROUTES_API_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
TIMEZONE = os.environ.get("TZ", "America/Chicago") 

if not GOOGLE_ROUTES_API_KEY or not FIREBASE_SA_KEY_B64:
    raise ValueError("FATAL: Missing one or more required environment variables.")

# --- FIREBASE ADMIN SDK SETUP ---
try:
    decoded_key = base64.b64decode(FIREBASE_SA_KEY_B64)
    service_account_info = json.loads(decoded_key)
    cred = credentials.Certificate(service_account_info)
    firebase_admin.initialize_app(cred)
    db = firestore.client()
    print("Firebase Admin SDK initialized successfully.")
except Exception as e:
    raise RuntimeError(f"FATAL: Failed to initialize Firebase Admin SDK: {e}")

# --- HELPER FUNCTIONS ---
def haversine(lat1, lon1, lat2, lon2):
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    a = math.sin(math.radians(lat2 - lat1) / 2.0)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(math.radians(lon2 - lon1) / 2.0)**2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

# MODIFIED: New helper function to determine geohash precision dynamically
def get_geohash_precision(radius_meters):
    """
    Selects an appropriate geohash precision to ensure the query area
    is large enough to contain the search radius.
    """
    if radius_meters <= 75: return 8      # Box size: ~150m
    if radius_meters <= 300: return 7     # Box size: ~600m
    if radius_meters <= 2500: return 6    # Box size: ~5km
    if radius_meters <= 10000: return 5   # Box size: ~20km
    if radius_meters <= 80000: return 4   # Box size: ~160km
    return 3 # For very large areas

# --- FLASK ROUTE ---
@app.route('/find-and-optimize-route', methods=['POST'])
def find_and_optimize_route():
    print("\n--- [DEBUG] Received new request (Adaptive Geohash) ---")
    
    # 1. Get and validate input
    try:
        data = request.get_json()
        start_location = data['start_location']
        num_houses = int(data['num_houses'])
        user_lat = start_location['latitude']
        user_lng = start_location['longitude']
        search_radius = int(data.get('search_radius', 5000))
        ignore_time_filter = data.get('ignore_time_filter', False)
        print(f"[DEBUG] Input: num_houses={num_houses}, radius={search_radius}m, start=({user_lat}, {user_lng}), ignore_time={ignore_time_filter}")
    except Exception as e:
        return jsonify({"error": f"Invalid request body: {str(e)}"}), 400

    # 2. Perform a Geohash-based query with adaptive precision
    try:
        # MODIFIED: Precision is now dynamic
        precision = get_geohash_precision(search_radius)
        center_geohash = pgh.encode(user_lat, user_lng, precision=precision)
        query_geohashes = [center_geohash] + pgh.neighbors(center_geohash)
        
        print(f"[DEBUG] Using geohash precision {precision} for a {search_radius}m radius.")
        print(f"[DEBUG] Querying Firestore with {len(query_geohashes)} geohash prefixes...")

        candidate_docs = {}
        treats_ref = db.collection('treats')
        for prefix in query_geohashes:
            query = treats_ref.where(filter=firestore.FieldFilter('active', '==', True)) \
                              .where(filter=firestore.FieldFilter('geohash', '>=', prefix)) \
                              .where(filter=firestore.FieldFilter('geohash', '<', prefix + '~'))
            for doc in query.stream():
                candidate_docs[doc.id] = doc
        all_candidate_houses = list(candidate_docs.values())
        print(f"[DEBUG] Geohash query returned {len(all_candidate_houses)} candidate documents.")
    except Exception as e:
        return jsonify({"error": f"Failed to query Firestore with geohash: {str(e)}"}), 500

    # 3. Refine the candidates by radius and time
    tz = pytz.timezone(TIMEZONE)
    now_in_tz = datetime.now(tz)
    eligible_houses = []
    
    for house in all_candidate_houses:
        house_data = house.to_dict()
        dist = haversine(user_lat, user_lng, house_data.get('lat', 0.0), house_data.get('lng', 0.0))
        if dist > search_radius:
            continue
        if not ignore_time_filter:
            start_h, start_m = map(int, house_data.get('startTime', '0:0').split(':'))
            end_h, end_m = map(int, house_data.get('endTime', '0:0').split(':'))
            start_time = now_in_tz.replace(hour=start_h, minute=start_m, second=0, microsecond=0)
            end_time = now_in_tz.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
            if not (start_time <= now_in_tz < end_time):
                continue
        eligible_houses.append({
            "id": house.id,
            "location": {"latitude": house_data.get('lat'), "longitude": house_data.get('lng')},
            "distance_from_start": dist
        })

    print(f"\n[DEBUG] Total eligible houses after refinement: {len(eligible_houses)}")

    # 4. Select the closest N houses
    eligible_houses.sort(key=lambda h: h['distance_from_start'])
    selected_houses = eligible_houses[:num_houses]
    print(f"[DEBUG] Selected the top {len(selected_houses)} closest houses for optimization.")
    
    if not selected_houses:
        return jsonify({"optimized_route": [], "total_distance_meters": 0}), 200

    # 5. Optimize the route (unchanged)
    # ... (rest of the file is identical) ...
    print("[DEBUG] Starting TSP optimization...")
    start_loc_for_api = {"location": {"latitude": user_lat, "longitude": user_lng}}
    all_locations = [start_loc_for_api] + selected_houses
    try:
        headers = {"Content-Type": "application/json", "X-Goog-Api-Key": GOOGLE_ROUTES_API_KEY, "X-Goog-FieldMask": "originIndex,destinationIndex,distanceMeters"}
        api_origins = [{"waypoint": {"location": {"latLng": loc["location"]}}} for loc in all_locations]
        api_payload = { "origins": api_origins, "destinations": api_origins, "travelMode": "DRIVE" }
        response = requests.post(ROUTES_API_URL, json=api_payload, headers=headers)
        response.raise_for_status()
        matrix_data = response.json()
        num_locations = len(all_locations)
        distance_matrix = [[0] * num_locations for _ in range(num_locations)]
        for item in matrix_data:
            distance = item.get("distanceMeters", 9999999)
            distance_matrix[item["originIndex"]][item["destinationIndex"]] = distance
        manager = pywrapcp.RoutingIndexManager(num_locations, 1, 0)
        routing = pywrapcp.RoutingModel(manager)
        def distance_callback(from_index, to_index):
            return distance_matrix[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]
        transit_callback_index = routing.RegisterTransitCallback(distance_callback)
        routing.SetArcCostEvaluatorOfAllVehicles(transit_callback_index)
        search_parameters = pywrapcp.DefaultRoutingSearchParameters()
        search_parameters.first_solution_strategy = (routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC)
        solution = routing.SolveWithParameters(search_parameters)
        if not solution:
            return jsonify({"optimized_route": [h for h in selected_houses], "total_distance_meters": 0, "note": "Optimization failed; returned closest houses."}), 200
        ordered_indices = []
        index = routing.Start(0)
        while not routing.IsEnd(index):
            node = manager.IndexToNode(index)
            if node != 0: ordered_indices.append(node)
            index = solution.Value(routing.NextVar(index))
        optimized_route_objects = [selected_houses[i - 1] for i in ordered_indices]
        return jsonify({"optimized_route": optimized_route_objects, "total_distance_meters": solution.ObjectiveValue()}), 200
    except Exception as e:
        return jsonify({"error": f"Error during route optimization: {str(e)}"}), 500

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)