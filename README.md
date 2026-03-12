# Kissan Harvest Prediction Service

This repository contains the backend service for **Kissan Harvest Prediction**. It is a FastAPI-based application designed to manage prediction jobs (like crop stage predictions), store data in PostgreSQL (or SQLite), and interact with AWS S3 for data storage. The application integrates with a `SharedBackend` submodule to handle core architectural components like API key and entity middleware.

## Technical Stack

- **Framework**: FastAPI (Python 3.12+)
- **Database**: PostgreSQL (via asyncpg/SQLAlchemy) / SQLite (for local/testing via aiosqlite)
- **Dependency Management**: `uv`
- **AWS Integration**: `boto3` (S3)
- **Data Processing**: Pandas, SciPy
- **Migrations**: Alembic

## Repository Structure

```text
kissan-harvest-prediction/
├── app/                  # Main FastAPI application code
│   ├── app.py            # FastAPI app initialization & middlewares
│   ├── config.py         # Configuration settings (environment variables)
│   ├── routers/          # API Routers (admin, v1 endpoints like /predictions)
│   ├── models/           # SQLAlchemy DB Models and Pydantic Schemas
│   ├── services/         # Core business logic (Prediction service, AWS jobs, etc.)
│   ├── managers/         # Database operations/managers
│   └── utils/            # Utility functions
├── SharedBackend/        # Git Submodule for shared backend services
├── migrations/           # Alembic database migrations
├── tests/                # Unit and integration tests
├── run.bat               # Windows batch script to run the server locally
├── pyproject.toml        # Project dependencies and configs
└── Dockerfile            # Docker image configuration using `uv`
```

## Setup and Installation

### Prerequisites

1. **Python 3.12+**
2. **`uv` package manager**: Recommended for faster dependency installation. (Install via `pip install uv` or follow [Astral's docs](https://github.com/astral-sh/uv))
3. **Git**: To clone the repo and initialize submodules.

### 1. Clone the Repository and Submodules

```bash
git clone <repository-url>
cd kissan-harvest-prediction

# Initialize and update the SharedBackend submodule
git submodule update --init --recursive

# Switch SharedBackend to the desired branch (e.g., `jx`)
cd SharedBackend
git checkout jx
git pull origin jx
cd ..
```

### 2. Set Up Virtual Environment & Dependencies

Using `uv` to create a virtual environment and install packages:

```bash
# Create a virtual environment
uv venv

# Activate the virtual environment
# On Windows:
.venv\Scripts\activate
# On macOS/Linux:
source .venv/bin/activate

# Install dependencies
uv pip install -r pyproject.toml
```

### 3. Environment Variables

Create a `.env` file in the root directory (you can copy a hypothetical `.env.example` if available) and configure your database, AWS credentials, and other required variables based on `app/config.py`.

Key variables you might need:
- `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_DIALECT`, `DB_DRIVER`
- `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `S3_BUCKET_NAME`
- `SERVICE_NAME`

### 4. Database Migrations

Apply the database migrations using Alembic:

```bash
alembic upgrade head
```

## Running the Application

### Locally (Windows)

You can use the provided batch script to run the server with the correct `PYTHONPATH`:

```cmd
run.bat
```

### Locally (Manual)

If you are not on Windows or prefer to run it manually, make sure your `PYTHONPATH` points to both the `app` directory and `SharedBackend/src`:

**On macOS/Linux:**
```bash
export PYTHONPATH=$PYTHONPATH:$(pwd)/SharedBackend/src:$(pwd)/app
python app/app.py
```

**On Windows (PowerShell):**
```powershell
$env:PYTHONPATH = "$env:PYTHONPATH;$pwd\SharedBackend\src;$pwd\app"
python app\app.py
```

The server will start at `http://localhost:8000`.

## Docker

You can build and run the service using Docker. The `Dockerfile` handles the installation of `SharedBackend` requirements and app requirements using `uv`.

```bash
# Build the image
docker build -t kissan-harvest-prediction .

# Run the container (ensure you pass the necessary env vars)
docker run --env-file .env -p 8000:8000 kissan-harvest-prediction
```
