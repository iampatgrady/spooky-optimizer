import firebase_admin
from firebase_admin import firestore
from google.cloud import bigquery
import os

# Initialize clients
firebase_admin.initialize_app()
db = firestore.client()
bq_client = bigquery.Client()

GCP_PROJECT_ID = os.environ.get('GCP_PROJECT_ID', 'your-gcp-project-id')

# THE NEW, CORRECTED BIGQUERY SQL QUERY
NEAREST_NEIGHBOR_QUERY = f"""
    WITH latest_changelog AS (
      SELECT
          *,
          ROW_NUMBER() OVER(PARTITION BY document_id ORDER BY timestamp DESC) as rn
      FROM
        `{GCP_PROJECT_ID}.fs_export_treat.treats_updated_raw_changelog`
    ),
    latest_treats AS (
      SELECT
        document_id,
        CAST(JSON_VALUE(data, '$.lat') AS FLOAT64) as lat,
        CAST(JSON_VALUE(data, '$.lng') AS FLOAT64) as lng,
        CAST(JSON_VALUE(data, '$.active') AS BOOL) as active
      FROM latest_changelog
      WHERE rn = 1 AND operation != 'DELETE'
    ),
    active_houses AS (
      SELECT
        document_id,
        ST_GEOGPOINT(lng, lat) AS geo_point
      FROM latest_treats
      WHERE active = TRUE
    )
    SELECT
      t1.document_id AS source_house_id,
      ARRAY_AGG(
        STRUCT(t2.document_id AS id, ST_Distance(t1.geo_point, t2.geo_point) AS dist)
        ORDER BY ST_Distance(t1.geo_point, t2.geo_point)
        LIMIT 55
      ) AS nearby_houses
    FROM
      active_houses AS t1
    CROSS JOIN
      active_houses AS t2
    WHERE
      t1.document_id != t2.document_id
    GROUP BY
      t1.document_id
"""

# This is the main function that will be triggered by Cloud Scheduler
def update_nearby_houses(event, context):
    print("Starting BigQuery nearest neighbor calculation job with corrected table name...")

    try:
        query_job = bq_client.query(NEAREST_NEIGHBOR_QUERY)
        results = query_job.result()
        print("BigQuery query completed successfully.")

        batch = db.batch()
        treats_collection_ref = db.collection('treats')
        update_count = 0

        for row in results:
            doc_id = row.source_house_id
            updates = {'nearby_houses': row.nearby_houses}
            doc_ref = treats_collection_ref.document(doc_id)
            batch.update(doc_ref, updates)
            update_count += 1

            if update_count >= 499:
                batch.commit()
                print(f"Committed batch of {update_count} updates to Firestore.")
                batch = db.batch()
                update_count = 0

        if update_count > 0:
            batch.commit()
            print(f"Committed final batch of {update_count} updates to Firestore.")

        print("Job finished successfully.")
        return 'OK', 200

    except Exception as e:
        print(f"An error occurred: {e}")
        return 'Error', 500