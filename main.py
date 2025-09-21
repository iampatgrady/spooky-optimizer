import os
import requests
from flask import Flask, request, jsonify
from ortools.constraint_solver import routing_enums_pb2
from ortools.constraint_solver import pywrapcp

# Initialize the Flask application
app = Flask(__name__)

# --- CONFIGURATION ---
# Load the API key from an environment variable set by Cloud Run Secrets.
# This is the secure way to handle secrets.
GOOGLE_ROUTES_API_KEY = os.environ.get("GOOGLE_ROUTES_API_KEY")

# Fail fast if the secret isn't configured. This will cause the container to crash
# on startup, which is a clear signal that the secret is missing.
if not GOOGLE_ROUTES_API_KEY:
    raise ValueError("FATAL: The GOOGLE_ROUTES_API_KEY environment variable is not set.")

ROUTES_API_URL = "https://routes.googleapis.com/distanceMatrix/v2:computeRouteMatrix"

# --- FLASK ROUTE ---
@app.route('/optimize-route', methods=['POST'])
def optimize_route_endpoint():
    """
    HTTP endpoint to receive a list of locations and return an optimized route.
    """
    # 1. Get and validate the input JSON from the request
    try:
        data = request.get_json()
        if not data or 'start_location' not in data or 'treat_houses' not in data:
            return jsonify({"error": "Missing 'start_location' or 'treat_houses' in request body"}), 400
        
        start_location = data['start_location']
        treat_houses = data['treat_houses']
        
        if not treat_houses:
            return jsonify({"optimized_route": [], "total_distance_meters": 0}), 200

    except Exception as e:
        return jsonify({"error": f"Invalid JSON format: {str(e)}"}), 400

    # 2. Combine start location and treat houses for the distance matrix call
    # The start_location will be at index 0
    all_locations = [start_location] + treat_houses
    
    # 3. Call the Google Routes API to get the distance matrix
    try:
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": GOOGLE_ROUTES_API_KEY,
            "X-Goog-FieldMask": "originIndex,destinationIndex,distanceMeters" 
        }

        # Format locations for the API request body
        api_origins = [{"waypoint": {"address": loc["address"]}} for loc in all_locations]
        
        api_payload = {
            "origins": api_origins,
            "destinations": api_origins, # Origins and destinations are the same set of points
            "travelMode": "DRIVE",
            "routingPreference": "TRAFFIC_UNAWARE"
        }

        response = requests.post(ROUTES_API_URL, json=api_payload, headers=headers)
        response.raise_for_status() # Raises an exception for bad status codes (4xx or 5xx)
        
        matrix_data = response.json()

    except requests.exceptions.RequestException as e:
        return jsonify({"error": f"Failed to call Google Routes API: {str(e)}", "details": e.response.text if e.response else "No response"}), 500

    # 4. Create the distance matrix for the OR-Tools solver
    num_locations = len(all_locations)
    distance_matrix = [[0] * num_locations for _ in range(num_locations)]

    for item in matrix_data:
        # The API guarantees that if a route is found, distanceMeters will be present.
        # If a route is not found, the key will be missing. We use a large penalty number.
        distance = item.get("distanceMeters", 9999999) # Use a large number for unreachable routes
        origin_idx = item["originIndex"]
        dest_idx = item["destinationIndex"]
        distance_matrix[origin_idx][dest_idx] = distance

    # 5. Solve the Traveling Salesperson Problem (TSP) with OR-Tools
    try:
        manager = pywrapcp.RoutingIndexManager(num_locations, 1, 0) # num_locations, num_vehicles, start_node
        routing = pywrapcp.RoutingModel(manager)

        def distance_callback(from_index, to_index):
            """Returns the distance between the two nodes."""
            from_node = manager.IndexToNode(from_index)
            to_node = manager.IndexToNode(to_index)
            return distance_matrix[from_node][to_node]

        transit_callback_index = routing.RegisterTransitCallback(distance_callback)
        routing.SetArcCostEvaluatorOfAllVehicles(transit_callback_index)
        
        search_parameters = pywrapcp.DefaultRoutingSearchParameters()
        search_parameters.first_solution_strategy = (
            routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC)

        solution = routing.SolveWithParameters(search_parameters)

        if not solution:
            return jsonify({"error": "No solution found for the route."}), 500
            
    except Exception as e:
        return jsonify({"error": f"Error during optimization: {str(e)}"}), 500

    # 6. Extract and format the solution
    ordered_route_indices = []
    index = routing.Start(0)
    while not routing.IsEnd(index):
        node_index = manager.IndexToNode(index)
        if node_index != 0: # Exclude the start node from the list of destinations
             ordered_route_indices.append(node_index)
        index = solution.Value(routing.NextVar(index))

    # Map indices back to the original treat house objects
    # Note: The indices from OR-Tools are based on `all_locations`, so we subtract 1
    # because the treat_houses array is 1 shorter (it doesn't have the start location).
    optimized_route_objects = [treat_houses[i - 1] for i in ordered_route_indices]

    result = {
        "optimized_route": optimized_route_objects,
        "total_distance_meters": solution.ObjectiveValue()
    }
    
    return jsonify(result), 200


# --- MAIN EXECUTION ---
if __name__ == "__main__":
    # Cloud Run automatically sets the PORT environment variable.
    # Default to 8080 for local development.
    port = int(os.environ.get("PORT", 8080))
    app.run(host='0.0.0.0', port=port)