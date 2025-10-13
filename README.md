### **Spooky Route Optimizer**

This repository contains the complete backend system for the SpookyRoute application. It is a high-performance, two-part architecture designed to provide near-instantaneous route optimization for users.

1.  **Pre-computation Job (`precompute-job/`):** A scheduled Cloud Function that uses BigQuery's powerful GIS capabilities to periodically pre-calculate the 55 nearest neighbors for every active house.
2.  **API Service (`api/`):** A Python Flask application deployed on Cloud Run that serves real-time route requests, using the pre-computed data to deliver incredibly fast results.

### **System Architecture**

The system separates the heavy computational work from the user-facing request. An offline job enriches the data, and the live API reads this enriched data for its lightweight calculations.

```mermaid
---
config:
  layout: dagre
---
flowchart TD
 subgraph subGraph0["Offline Job"]
    direction LR
        B("BigQuery Table")
        A@{ label: "Firestore 'treats' Collection" }
        C("Scheduled Cloud Function")
  end
 subgraph subGraph1["Real-time API Request"]
        E{"API on Cloud Run"}
        D["fa:fa-user User"]
        F@{ label: "Firestore 'route_cache'" }
  end
    A -- Firebase Extension Syncs Data --> B
    C -- Runs GIS Query --> B
    B --> C
    C -- Writes 'nearby_houses' field --> A
    D --> E
    E -- "1\. Gets 'seed' houses" --> A
    A -- "2\. Returns houses with 'nearby_houses'" --> E
    E -- "3\. Selects N houses & checks TSP Cache" --> F
    F --> E
    E -- "4\. Returns optimal route" --> D
    A@{ shape: rect}
    F@{ shape: rect}
    style C fill:#ddeeff,stroke:#333
```

### **Deployment**

Commands are run from the repository root.

#### **1. Pre-computation Job (`precompute-job/`)**

This Cloud Function runs the BigQuery job.

```bash
# Deploy the Cloud Function
gcloud functions deploy update-nearby-houses-job \
  --source ./precompute-job \
  --gen2 \
  --region=us-central1 \
  --runtime=python311 \
  --trigger-topic=run-neighbor-update-job \
  --entry-point=update_nearby_houses \
  --set-env-vars=GCP_PROJECT_ID=your-gcp-project-id
```

#### **2. API Service (`api/`)**

This Flask app serves the user requests.

```bash
# Deploy the API Service to Cloud Run
gcloud run deploy spooky-route-optimizer \
  --source ./api \
  --platform managed \
  --region us-central1 \
  --allow-unauthenticated \
  --set-secrets=GOOGLE_ROUTES_API_KEY=GOOGLE_ROUTES_API_KEY:latest,GOOGLE_APPLICATION_CREDENTIALS_BASE64=GOOGLE_APPLICATION_CREDENTIALS_BASE64:latest \
  --memory=1Gi \
  --cpu=2
```

---

### **API Documentation**

#### `POST /find-and-optimize-route`

**Request Body:**
```json
{
  "start_location": { "latitude": 30.26, "longitude": -97.74 },
  "num_houses": 8
}
```

**Success Response (200 OK):**
```json
{
  "optimized_route": [
    { "id": "house_id_5", "location": { "latitude": 30.27, "longitude": -97.74 } },
    { "id": "house_id_2", "location": { "latitude": 30.26, "longitude": -97.74 } }
  ],
  "total_distance_meters": 12450
}
```

---

### **Local Development & Testing**

#### **1. Setup**

1.  **Activate Virtual Environment:** `python -m venv .env && source .env/bin/activate`
2.  **Install Dependencies:** `pip install -r api/requirements.txt && pip install -r precompute-job/requirements.txt`
3.  **Create `local.env`:** Create this file in the project root. It is gitignored.
    ```sh
    export GOOGLE_ROUTES_API_KEY="AIzaSy...YOUR_KEY"
    export GOOGLE_APPLICATION_CREDENTIALS_BASE64="ey..."
    ```4.  **Load Secrets:** `source local.env` (run in any new terminal session).

#### **2. Run the Local API Server**

```bash
python api/main.py
```

#### **3. Test with cURL**

Open a new terminal and run:
```bash
curl -X POST http://localhost:8080/find-and-optimize-route \
-H "Content-Type: application/json" \
-d '{
  "start_location": {
    "latitude": 30.3693344,
    "longitude": -97.9194855
  },
  "num_houses": 8,
  "ignore_time_filter": true
}' | jq
```

---

### **First-Time System Setup**

To make the system work, a few pieces of infrastructure must be created once.

1.  **Firebase Extension:** Install the **"Export Collections to BigQuery"** extension from the Firebase Console to sync your `treats` collection.
2.  **Pub/Sub Topic:** Create the topic for the Cloud Function trigger:
    `gcloud pubsub topics create run-neighbor-update-job`
3.  **Cloud Scheduler:** Create a job in the GCP Console to publish a message to the `run-neighbor-update-job` topic on a schedule (e.g., once an hour with `0 * * * *`).