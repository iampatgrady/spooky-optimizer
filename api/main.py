import os
import requests
import json
import base64
import math
import hashlib
from datetime import datetime, timezone
import time # <-- IMPORT THE TIME MODULE

import pytz
import geohash as pgh

from flask import Flask, request, jsonify
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp
import firebase_admin
from firebase_admin import credentials, firestore

# --- INITIALIZATION & CONFIGURATION ---
app = Flask(__name__)
GOOGLE_ROUTES_API_KEY = os.environ.get("GOOGLE_ROUTES_API_KEY")
FIREBASE_SA_KEY_B64 = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS_BASE64")
ROUTES_API_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"
TIMEZONE = os.environ.get("TZ", "America/Chicago")
CACHE_COLLECTION = "route_cache"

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

# --- FLASK ROUTE ---
@app.route('/find-and-optimize-route', methods=['POST'])
def find_and_optimize_route():
    # --- START OF REQUEST TIMING ---
    request_start_time = time.time()
    print(f"Request received. Starting timer.")

    # --- 1. Input Validation ---
    try:
        data = request.get_json()
        start_location = data['start_location']
        num_houses = int(data['num_houses'])
        user_lat = start_location['latitude']
        user_lng = start_location['longitude']
    except Exception as e:
        return jsonify({"error": f"Invalid request body: {str(e)}"}), 400

    # --- 2. Find Candidate Houses via Pre-computed Neighbors ---
    t0_filter = time.time()
    try:
        # Step A: Find "seed" houses
        t_seed_start = time.time()
        center_geohash = pgh.encode(user_lat, user_lng, precision=7)
        treats_ref = db.collection('treats')
        query = treats_ref.where('active', '==', True).where('geohash', '>=', center_geohash).where('geohash', '<', center_geohash + '~').limit(10)
        seed_houses = [doc for doc in query.stream()]
        print(f"[TIMER] Step A: Seed house query: {time.time() - t_seed_start:.4f} seconds for {len(seed_houses)} seeds")
        
        # Step B: Build candidate pool
        t_pool_start = time.time()
        candidate_pool = {}
        neighbor_ids_to_fetch = set()
        for house_doc in seed_houses:
            house_data = house_doc.to_dict()
            candidate_pool[house_doc.id] = {"id": house_doc.id, "location": {"latitude": house_data.get('lat'), "longitude": house_data.get('lng')}}
            for neighbor in house_data.get('nearby_houses', []):
                if neighbor['id'] not in candidate_pool:
                    neighbor_ids_to_fetch.add(neighbor['id'])
        
        if neighbor_ids_to_fetch:
            # Firestore 'IN' queries are limited to 30 values per query. We must batch.
            neighbor_ids_list = list(neighbor_ids_to_fetch)
            for i in range(0, len(neighbor_ids_list), 30):
                batch_ids = neighbor_ids_list[i:i+30]
                neighbor_docs = db.collection('treats').where(firestore.FieldPath.document_id(), 'in', batch_ids).stream()
                for neighbor_doc in neighbor_docs:
                     if neighbor_doc.id not in candidate_pool:
                         neighbor_data = neighbor_doc.to_dict()
                         candidate_pool[neighbor_doc.id] = {"id": neighbor_doc.id, "location": {"latitude": neighbor_data.get('lat'), "longitude": neighbor_data.get('lng')}}
        print(f"[TIMER] Step B: Build candidate pool (neighbor reads): {time.time() - t_pool_start:.4f} seconds for {len(neighbor_ids_to_fetch)} neighbors")

        if not candidate_pool:
             return jsonify({"optimized_route": [], "total_distance_meters": 0, "note": "No houses found near start location."}), 200

        # Step C: Final in-memory sort
        t_sort_start = time.time()
        all_candidates = list(candidate_pool.values())
        for candidate in all_candidates:
            candidate['distance_from_start'] = haversine(user_lat, user_lng, candidate['location']['latitude'], candidate['location']['longitude'])
        all_candidates.sort(key=lambda h: h['distance_from_start'])
        selected_houses = all_candidates[:num_houses]
        print(f"[TIMER] Step C: Final in-memory sort: {time.time() - t_sort_start:.4f} seconds on {len(all_candidates)} candidates")

    except Exception as e:
        return jsonify({"error": f"Failed to query and filter houses: {str(e)}"}), 500
    print(f"[TIMER] TOTAL for Find & Filter (Section 2): {time.time() - t0_filter:.4f} seconds")

    if not selected_houses:
        return jsonify({"optimized_route": [], "total_distance_meters": 0}), 200

    # --- 3. Canonical Caching Logic ---
    t0_cache = time.time()
    canonical_route = None
    total_distance = 0
    cache_key = None
    try:
        house_ids = sorted([h['id'] for h in selected_houses])
        canonical_string = ";".join(house_ids)
        cache_key = hashlib.md5(canonical_string.encode('utf-8')).hexdigest()
        cached_doc = db.collection(CACHE_COLLECTION).document(cache_key).get()
        if cached_doc.exists:
            cache_data = cached_doc.to_dict()
            canonical_route = json.loads(cache_data.get('route_json'))
            total_distance = cache_data.get('distance_meters')
            print(f"[TIMER] TOTAL for Cache Check (HIT): {time.time() - t0_cache:.4f} seconds")
        else:
            print(f"[TIMER] TOTAL for Cache Check (MISS): {time.time() - t0_cache:.4f} seconds")
    except Exception as e:
        print(f"WARN: Firestore cache check failed: {e}")

    # --- 4. Route Optimization on Cache Miss ---
    if canonical_route is None:
        t0_opt = time.time()
        try:
            headers = {"Content-Type": "application/json", "X-Goog-Api-Key": GOOGLE_ROUTES_API_KEY, "X-Goog-FieldMask": "originIndex,destinationIndex,distanceMeters"}
            api_origins = [{"waypoint": {"location": {"latLng": loc["location"]}}} for loc in selected_houses]
            api_payload = {"origins": api_origins, "destinations": api_origins, "travelMode": "DRIVE"}
            response = requests.post(ROUTES_API_URL, json=api_payload, headers=headers)
            response.raise_for_status()
            matrix_data = response.json()
            num_locations = len(selected_houses)
            distance_matrix = [[0] * num_locations for _ in range(num_locations)]
            for item in matrix_data:
                distance_matrix[item["originIndex"]][item["destinationIndex"]] = item.get("distanceMeters", 9999999)
            manager = pywrapcp.RoutingIndexManager(num_locations, 1, 0)
            routing = pywrapcp.RoutingModel(manager)
            def distance_callback(from_index, to_index): return distance_matrix[manager.IndexToNode(from_index)][manager.IndexToNode(to_index)]
            transit_callback_index = routing.RegisterTransitCallback(distance_callback)
            routing.SetArcCostEvaluatorOfAllVehicles(transit_callback_index)
            search_parameters = pywrapcp.DefaultRoutingSearchParameters()
            search_parameters.first_solution_strategy = (routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC)
            solution = routing.SolveWithParameters(search_parameters)
            if solution:
                ordered_indices = []
                index = routing.Start(0)
                while not routing.IsEnd(index):
                    ordered_indices.append(manager.IndexToNode(index))
                    index = solution.Value(routing.NextVar(index))
                full_canonical_route = [selected_houses[i] for i in ordered_indices]
                total_distance = solution.ObjectiveValue()
                canonical_route = [{"id": h["id"], "location": h["location"]} for h in full_canonical_route]
                if cache_key:
                    db.collection(CACHE_COLLECTION).document(cache_key).set({
                        'route_json': json.dumps(canonical_route),
                        'distance_meters': total_distance,
                        'createdAt': datetime.now(timezone.utc)
                    })
            else:
                canonical_route = [{"id": h["id"], "location": h["location"]} for h in selected_houses]
        except Exception as e:
             return jsonify({"error": f"Error during route optimization: {str(e)}"}), 500
        print(f"[TIMER] TOTAL for Optimization (Section 4 - Cache MISS): {time.time() - t0_opt:.4f} seconds")

    # --- 5. Personalize the Route ---
    t0_personalize = time.time()
    closest_house_index = -1
    min_dist_to_loop = float('inf')
    for i, house in enumerate(canonical_route):
        dist = haversine(user_lat, user_lng, house['location']['latitude'], house['location']['longitude'])
        if dist < min_dist_to_loop:
            min_dist_to_loop = dist
            closest_house_index = i
    reordered_route = canonical_route[closest_house_index:] + canonical_route[:closest_house_index] if closest_house_index != -1 else canonical_route
    final_result = {"optimized_route": reordered_route, "total_distance_meters": total_distance}
    print(f"[TIMER] TOTAL for Personalization (Section 5): {time.time() - t0_personalize:.4f} seconds")

    print(f"[TIMER] TOTAL REQUEST TIME: {time.time() - request_start_time:.4f} seconds")
    
    return jsonify(final_result), 200

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)