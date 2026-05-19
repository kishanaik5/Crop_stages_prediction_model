import os
import csv
import time
import requests
from datetime import datetime, timezone

# ==========================================
# GLOBAL VARIABLES
# ==========================================
APP_ID = "161f762626640fa3a61cebba20d0c3b0"
POLYGON_ID = "69a67f9e3d476809794cd8c5"

# Start and End Times
START_TIME = "2024-01-01"  # Format: YYYY-MM-DD
END_TIME = "2025-12-31"  # Format: YYYY-MM-DD

# FILE_GROUPING can be: "yearly", "monthly", or "none" (all in one file)
FILE_GROUPING = "yearly"

# Directory to save the output CSV files
OUTPUT_DIR = "satellite_stats_output"

# Static CSV column order — update here if the API ever adds/removes indices
CSV_FIELDNAMES = [
    "timestamp",
    "date",
    "image_type",
    "cloud_coverage",
    "dswi_mean",
    "evi2_mean",
    "evi_mean",
    "ndvi_mean",
    "ndwi_mean",
    "nri_mean",
]
# ==========================================


def get_unix_timestamp(date_str):
    """Converts a typical date string to unix timestamp (seconds)."""
    try:
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        return int(dt.replace(tzinfo=timezone.utc).timestamp())
    except ValueError as e:
        print(f"Error parsing date {date_str}. Please use YYYY-MM-DD. Error: {e}")
        return None


def get_grouping_key(timestamp):
    """Returns a string key to group the data based on FILE_GROUPING."""
    dt = datetime.fromtimestamp(timestamp, tz=timezone.utc)
    if FILE_GROUPING.lower() == "yearly":
        return dt.strftime("%Y")
    elif FILE_GROUPING.lower() == "monthly":
        return dt.strftime("%Y-%m")
    else:
        return "all"


def fetch_stats(url):
    """Fetches stats from the specific index URL."""
    try:
        # Note: Some URLs from the API already include the appid query parameter.
        res = requests.get(url, timeout=15)
        res.raise_for_status()
        return res.json()
    except requests.RequestException as e:
        print(f"  [!] Failed to fetch data from {url}: {e}")
        return {}


def main():
    if not os.path.exists(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)

    start_ts = get_unix_timestamp(START_TIME)
    end_ts = get_unix_timestamp(END_TIME)

    if start_ts is None or end_ts is None:
        return

    print(f"Fetching Satellite Images for Polygon ID: {POLYGON_ID}")
    print(f"Date Range: {START_TIME} to {END_TIME}")
    print(f"Grouping Mode: {FILE_GROUPING}")
    print("-" * 50)

    # 1. Fetch the image metadata
    # API search endpoint
    search_url = "http://api.agromonitoring.com/agro/1.0/image/search"
    params = {"start": start_ts, "end": end_ts, "polyid": POLYGON_ID, "appid": APP_ID}

    try:
        response = requests.get(search_url, params=params, timeout=15)
        response.raise_for_status()
        images = response.json()
    except requests.RequestException as e:
        print(f"Error fetching image search data: {e}")
        return

    if not images:
        print("No images found for the given parameters.")
        return

    print(f"Found {len(images)} images. Fetching stats for each...")

    # Sort images chronologically by timestamp before processing
    images.sort(key=lambda x: x.get("dt", 0))

    initialized_files = set()

    # 2. Process each image
    start_time = time.time()
    for i, img in enumerate(images, 1):
        dt_ts = img.get("dt")
        if not dt_ts:
            continue

        dt_str = datetime.fromtimestamp(dt_ts, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        img_type = img.get("type", "Unknown")
        cloud_cov = img.get("cl", "")

        print(f"[{i}/{len(images)}] Processing image {img_type} on {dt_str} ...")

        row_data = {
            "timestamp": dt_ts,
            "date": dt_str,
            "image_type": img_type,
            "cloud_coverage": cloud_cov,
        }

        # Look for stats URLs
        stats_dict = img.get("stats", {})

        for stat_name, stat_url in stats_dict.items():
            # Example: stat_name = "ndvi", stat_url = "http://api.agromonitoring.com/stats/1.0/..."
            data = fetch_stats(stat_url)
            # print(data)
            # The stats return JSON like {"max": x, "min": y, "mean": z, ...}
            if isinstance(data, dict) and "mean" in data:
                col_name = f"{stat_name}_mean"
                row_data[col_name] = data["mean"]
            print(row_data)

            # A small delay to respect API limits and not get blocked
            # time.sleep(0.1)

        # 3. Write row immediately to CSV
        group_key = get_grouping_key(dt_ts)
        filename = f"satellite_data_{POLYGON_ID}_{group_key}.csv"
        filepath = os.path.join(OUTPUT_DIR, filename)

        file_exists = filepath in initialized_files or os.path.exists(filepath)

        with open(filepath, "a", newline="", encoding="utf-8") as csvfile:
            writer = csv.DictWriter(
                csvfile, fieldnames=CSV_FIELDNAMES, restval="", extrasaction="ignore"
            )
            if not file_exists:
                writer.writeheader()
                initialized_files.add(filepath)

            writer.writerow(row_data)

    print("-" * 50)
    end_time = time.time()
    print(f"Finished writing all data to CSV in {end_time - start_time} seconds.")


if __name__ == "__main__":
    main()
