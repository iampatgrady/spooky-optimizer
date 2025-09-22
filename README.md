# Spooky Route Optimizer

This is the backend microservice for the **SpookyRoute** application. Its primary responsibility is to find the best nearby trick-or-treating houses and calculate the most efficient route to visit them.

It is a Python web server, built with Flask, that connects to a Firestore database to find eligible houses. It then uses Google's OR-Tools library to solve the Traveling Salesperson Problem (TSP), fetching real-world travel distances from the Google Routes API to build an accurate distance matrix for the solver.

The service is designed to be deployed as a stateless, serverless container on Google Cloud Run.

## Features

-   Exposes a single, intelligent endpoint (`/find-and-optimize-route`).
-   Connects to a Firestore database to find all currently active and available "Treat Houses".
-   Selects the **N closest** houses to the user's starting point.
-   Uses the Google Routes API's `computeRouteMatrix` for efficient driving distance calculation.
-   Solves the resulting TSP using the robust Google OR-Tools library.
-   Returns a final, ordered list of destinations representing the shortest possible path.

---

## API Documentation

The service exposes one primary endpoint.

### `POST /find-and-optimize-route`

Finds the `N` closest, currently active treat houses to a user's start location, and then calculates the optimal TSP route to visit them.

**Request Body:**

```json
{
  "start_location": {
    "latitude": 30.2672,
    "longitude": -97.7431
  },
  "num_houses": 8
}
```

-   **`start_location`** (object, required): The user's starting geographic coordinates.
-   **`num_houses`** (number, required): The desired number of houses for the final route.

**Success Response (200 OK):**

The service returns the final, optimized list of houses.

```json
{
  "optimized_route": [
    {
      "id": "house_id_5",
      "location": { "latitude": 30.270, "longitude": -97.745 },
      "distance_from_start": 350.5
    },
    {
      "id": "house_id_2",
      "location": { "latitude": 30.265, "longitude": -97.740 },
      "distance_from_start": 412.1
    }
  ],
  "total_distance_meters": 12450
}
```

---

## Local Development & Testing

You can run the Flask server locally to test changes before deploying. This requires setting up local environment variables to securely provide the necessary API keys and credentials.

### Prerequisites

-   Python 3.11+ installed.
-   The Google Cloud Service Account JSON key file you created (e.g., `spooky-route-firestore-reader-key.json`).

### Setup Steps

1.  **Create and Activate a Virtual Environment**
    This isolates your project's dependencies.
    ```bash
    # Create the virtual environment directory (named .env)
    python -m venv .env

    # Activate it (Mac/Linux)
    source .env/bin/activate

    # Activate it (Windows PowerShell)
    # .\.env\Scripts\Activate.ps1
    ```

2.  **Install Dependencies**
    ```bash
    pip install -r requirements.txt
    ```

3.  **Set Up Local Credentials File**
    Create a file named `local.env` in the root of the project. This file is listed in `.gitignore`, so your secrets will **not** be committed to the repository.

    Paste the following into your `local.env` file:
    ```sh
    # local.env

    # 1. Paste your Google Routes API Key here
    export GOOGLE_ROUTES_API_KEY="AIzaSy...YOUR_API_KEY_HERE"

    # 2. This will hold the base64 encoded service account key
    export GOOGLE_APPLICATION_CREDENTIALS_BASE64=""
    ```

4.  **Generate and Add the Service Account Secret**
    Run the following command in your terminal, replacing `path/to/your/key.json` with the actual path to your downloaded service account key file. This will generate the base64 string and copy it to your clipboard.

    ```bash
    # On Mac:
    base64 -i path/to/your/key.json | pbcopy

    # On Linux:
    base64 -w 0 path/to/your/key.json | xclip -selection clipboard
    ```
    Now, **paste the result** into the `local.env` file for the `GOOGLE_APPLICATION_CREDENTIALS_BASE64` variable.

5.  **Load Environment Variables**
    Before running the app, you must load the secrets from `local.env` into your current terminal session. **You must do this every time you open a new terminal.**
    ```bash
    source local.env
    ```

6.  **Run the Server**
    Now that your dependencies are installed and secrets are loaded, you can run the application.
    ```bash
    python main.py
    ```
    The server will start on `http://localhost:8080`.

7.  **Test with cURL**
    Open a **new terminal window** and run the following command to test the local server.
    ```bash
    curl -X POST http://localhost:8080/find-and-optimize-route \
    -H "Content-Type: application/json" \
    -d '{
      "start_location": {
        "latitude": 30.3693344,
        "longitude": -97.9194855
      },
      "num_houses": 2,
      "search_radius": 5000,
      "ignore_time_filter": true
    }'
    ```

---

## Deployment to Cloud Run

The deployment process uses Cloud Build to containerize the application and Cloud Run to serve it. It securely injects the secrets as environment variables at runtime.

1.  **Enable Required APIs**
    ```bash
    gcloud services enable run.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com
    ```

2.  **Ensure Secrets are in Secret Manager**
    Make sure you have created the following two secrets in Google Cloud Secret Manager:
    -   `GOOGLE_ROUTES_API_KEY` (containing your API key string)
    -   `GOOGLE_APPLICATION_CREDENTIALS_BASE64` (containing the base64-encoded service account JSON)

3.  **Deploy**
    Run the deploy command from the root of your project:
    ```bash
    gcloud run deploy spooky-route-optimizer \
      --source . \
      --platform managed \
      --region us-central1 \
      --allow-unauthenticated \
      --set-secrets=GOOGLE_ROUTES_API_KEY=GOOGLE_ROUTES_API_KEY:latest,GOOGLE_APPLICATION_CREDENTIALS_BASE64=GOOGLE_APPLICATION_CREDENTIALS_BASE64:latest
    ```
