# Kissan Harvest Prediction — Architecture & Feature Guide

## What this service does

This is a FastAPI backend that ingests 5-year satellite vegetation data for a farm from S3,
runs a phenology detection engine, and returns the current crop growth stage plus
pest/disease recommendations from an agronomic knowledge base.

---

## System Architecture

```
┌──────────────────────────────────────────────────────────────────────────┐
│                           CLIENT (Mobile / Web)                          │
└────────────────────────────────┬─────────────────────────────────────────┘
                                 │  POST /api/v1/prediction/analyze
                                 ▼
┌──────────────────────────────────────────────────────────────────────────┐
│                          FastAPI Application                             │
│                                                                          │
│  ┌──────────────────────┐     ┌──────────────────────────────────────┐  │
│  │   SDKMiddleware      │────▶│   /api/v1/prediction/analyze         │  │
│  │  (API Key Auth)      │     │   prediction.py router               │  │
│  └──────────────────────┘     └──────────┬───────────────────────────┘  │
│                                          │                               │
│                          ┌───────────────┼────────────────┐             │
│                          ▼               ▼                ▼             │
│               ┌──────────────┐  ┌──────────────┐  ┌──────────────┐     │
│               │  S3 Service  │  │ Vegetation   │  │    Crop      │     │
│               │  (boto3)     │  │ Intelligence │  │Recommendation│     │
│               │              │  │   Engine     │  │   Lookup     │     │
│               └──────┬───────┘  └──────┬───────┘  └──────┬───────┘     │
│                      │                 │                  │             │
└──────────────────────┼─────────────────┼──────────────────┼─────────────┘
                       │                 │                  │
                       ▼                 ▼                  ▼
              ┌────────────────┐  ┌────────────────┐  ┌────────────────┐
              │   AWS S3       │  │  scipy/pandas  │  │ crop_dashboard │
              │  5-yr CSV data │  │  CVGI engine   │  │    .csv        │
              └────────────────┘  └────────────────┘  └────────────────┘
```

---

## Request → Response Flow

```
1. Client sends:
   POST /api/v1/prediction/analyze
   { "farm_id": "farm_abc123", "crop_name": "Rice" }

2. S3Service fetches:
   s3://{S3_BUCKET}/satellite-data/farm_abc123.csv
   (5-year satellite time-series: NDVI, EVI, EVI2, cloud coverage, etc.)

3. VegetationIntelligenceEngine processes:
   a. Filter cloudy observations (cloud_coverage > 50%)
   b. Resample to 5-day intervals, interpolate gaps
   c. Apply Savitzky-Golay smoothing on vegetation indices
   d. Compute CVGI (Composite Vegetation Growth Index)
   e. Detect growth cycle peaks year-by-year
   f. Classify farm type: single / double / perennial / unknown
   g. Predict upcoming season stage windows (weighted by recency + amplitude)
   h. Detect current stage from today's date vs predicted windows

4. CropRecommendationLookup matches:
   (crop_name="Rice", stage="vegetative") → pest + disease advice

5. Response:
   {
     "farm_id": "farm_abc123",
     "farm_type": "single",
     "current_stage": "vegetative",
     "stage_windows": { "sowing": "2026-06-14", "harvest": "2026-10-12", ... },
     "multi_cycle_predictions": { "kharif": {...}, "rabi": {...} },
     "detected_cycles": [...],
     "missing_years": [2022],
     "recommendations": {
       "pest_susceptibility": "High risk of stem borer...",
       "pest_management": "Use pheromone traps at 8/ha...",
       "disease_susceptibility": "Sheath Blight, Bacterial Leaf Blight...",
       "disease_management": "Spray Tricyclazole (0.6g/L)..."
     },
     "analyzed_at": "2026-05-14T10:30:00Z"
   }
```

---

## Crop Stage Definitions

| Stage            | Description                                         | CVGI Signal     |
|------------------|-----------------------------------------------------|-----------------|
| `fallow`         | Before sowing season starts                        | Low / baseline  |
| `sowing`         | Seeds planted, no visible growth yet               | Rising from low |
| `emergence`      | First shoots visible                               | Rising          |
| `vegetative`     | Rapid leaf/stem growth (tillering for rice/wheat)  | Rising steeply  |
| `flowering`      | Reproductive phase, peak biomass                   | Near peak       |
| `grain_filling`  | Grain/tuber filling, canopy starts declining       | Declining       |
| `harvest_ready`  | Crop mature, ready for harvest                     | Low / dry-down  |

---

## Farm Type Classification

| Farm Type    | Description                                           |
|--------------|-------------------------------------------------------|
| `single`     | One crop cycle per year (e.g. Kharif paddy)           |
| `double`     | Two crop cycles per year (e.g. Rabi + Kharif)         |
| `perennial`  | Continuous canopy with low seasonal swing (orchards)  |
| `unknown`    | Insufficient data or no clear cycle detected          |

---

## Season Classification

| Season   | Day-of-year range | Typical crop         |
|----------|-------------------|----------------------|
| `rabi`   | DOY < 120         | Wheat, Mustard       |
| `kharif` | DOY 120–300       | Paddy, Maize, Cotton |
| `zaid`   | DOY > 300         | Vegetables, Melon    |

---

## Supported Crops (Recommendation Database)

26 crops from the agronomic knowledge base:

Arecanut, Banana, Cardamom, Chilli, Coconut, Coffee, Ginger, Grapes,
Groundnut, Maize, Mango, Onion, Oranges, Pearl Millet, Pepper, Potato,
Ragi, Rice, Sorghum, Soybean, Sugarcane, Sunflower, Tobacco, Tomato,
Tur Dhal, Turmeric

---

## API Endpoints

### Core

| Method | Path                              | Auth        | Description                                 |
|--------|-----------------------------------|-------------|---------------------------------------------|
| POST   | `/api/v1/prediction/analyze`      | API Key     | Run full crop stage + harvest prediction    |
| GET    | `/api/v1/prediction/supported-crops` | API Key  | List crops with recommendation data         |
| GET    | `/api/v1/health-check`            | API Key     | Service health check                        |

### Admin

| Method | Path                              | Auth        | Description                                 |
|--------|-----------------------------------|-------------|---------------------------------------------|
| GET    | `/admin/health-check`             | Master Key  | Detailed health check with build info       |
| POST   | `/admin/generate-api-key`         | Master Key  | Generate a new API key                      |
| DELETE | `/admin/revoke-api-key/{uid}`     | Master Key  | Revoke an API key                           |

---

## Environment Variables

```env
# Service
SERVICE_NAME=kissan-harvest-prediction
ENV=prod
DEBUG=0
CORS_ORIGINS=https://yourdomain.com

# Auth
MASTER_API_KEY=<strong-key>

# Database (optional — defaults to in-memory SQLite)
DB_DIALECT=postgresql
DB_DRIVER=asyncpg
DB_HOST=localhost
DB_PORT=5432
DB_NAME=kissan
DB_USER=postgres
DB_PASSWORD=secret
DB_SUPPORTS_SCHEMA=1

# AWS / S3
AWS_ACCESS_KEY_ID=<key>
AWS_SECRET_ACCESS_KEY=<secret>
AWS_REGION=ap-south-1
S3_BUCKET=your-satellite-data-bucket
S3_KEY_PREFIX=satellite-data

# Crop dashboard (optional — defaults to app/assets/crop_dashboard.csv)
CROP_DASHBOARD_PATH=/path/to/crop_dashboard.csv
```

---

## S3 Data Format

The service expects one CSV per farm at:
`s3://{S3_BUCKET}/{S3_KEY_PREFIX}/{farm_id}.csv`

Required columns:

| Column           | Type    | Description                           |
|------------------|---------|---------------------------------------|
| `date`           | string  | Observation date (YYYY-MM-DD)         |
| `cloud_coverage` | float   | Cloud cover % (rows >50% filtered)    |
| `ndvi_mean`      | float   | Normalized Difference Vegetation Index|
| `evi_mean`       | float   | Enhanced Vegetation Index             |
| `evi2_mean`      | float   | Two-band EVI                          |

Optional (used if present): `ndmi_mean`, `ndwi_mean`, `dswi_mean`, `nri_mean`, `timestamp`, `image_type`

Minimum recommended: **3 years of data** with at least one clear observation per month.

---

## What can be extended

- **Crop type auto-detection** — correlate CVGI peak shape with crop phenology signatures
- **Field-level caching** — store prediction results in DB (PredictionCacheSchema), re-run only when new data arrives
- **Push notifications** — alert farmers when stage transitions are imminent (e.g. "harvest in 7 days")
- **Multi-field batch endpoint** — `POST /api/v1/prediction/batch` with a list of farm_ids
- **Historical stage replay** — `GET /api/v1/prediction/history/{farm_id}` to show past cycle records
- **Weather integration** — combine satellite CVGI with weather forecast to adjust harvest window
- **Confidence score** — expose amplitude/cycle-strength as a prediction confidence metric
