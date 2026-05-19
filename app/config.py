import os
from pathlib import Path
from functools import lru_cache

from dotenv import load_dotenv
from pydantic.v1 import BaseSettings
from sqlalchemy.ext.asyncio import create_async_engine

basedir = Path(__file__).parents[1]
load_dotenv(basedir / ".env")

_DEFAULT_DASHBOARD = str(Path(__file__).parent / "assets" / "crop_dashboard.csv")


class Settings(BaseSettings):
    name: str = os.getenv("SERVICE_NAME", "kissan-harvest-prediction")
    version: str = "0.1.0"
    commit: str = os.getenv("COMMIT", "unknown")
    branch: str = os.getenv("BRANCH", "unknown")
    build_time: str = os.getenv("BUILD_TIME", "unknown")
    build_number: str = os.getenv("BUILD_NUMBER", "unknown")
    build_tags: tuple = tuple(os.getenv("BUILD_TAGS", "").split())

    env: str = os.getenv("ENV", "dev")
    debug: bool = bool(int(os.getenv("DEBUG", "1")))
    allowed_origins: tuple[str] = tuple(os.getenv("CORS_ORIGINS", "*").split(","))

    engine_url = f"{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST')}:{os.getenv('DB_PORT')}/{os.getenv('DB_NAME')}"
    engine_str: str = (
        f"{os.getenv('DB_DIALECT')}+{os.getenv('DB_DRIVER')}://{engine_url}"
        if os.getenv("DB_HOST")
        else "sqlite+aiosqlite:///:memory:"
    )
    supports_schema = bool(int(os.getenv("DB_SUPPORTS_SCHEMA", "0")))
    # DB_SCHEMA overrides SERVICE_NAME for schema routing (kissan_agro_dev)
    db_schema: str = os.getenv("DB_SCHEMA", "") or os.getenv("SERVICE_NAME", "kissan-harvest-prediction")
    master_api_key: str = os.getenv("MASTER_API_KEY", "12345678-unsafe-master-key")

    # Public S3 base URL for satellite CSV data
    s3_base_url: str = os.getenv(
        "S3_BASE_URL",
        "https://kissansampurna-public.s3.ap-south-1.amazonaws.com/predictions"
    )

    # Crop recommendation dashboard CSV path
    crop_dashboard_path: str = os.getenv("CROP_DASHBOARD_PATH", _DEFAULT_DASHBOARD)

    # Gemini API – used to fill missing pest/disease data via LLM
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
    aws_access_key_id: str = os.getenv("AWS_ACCESS_KEY_ID", "")
    aws_secret_access_key: str = os.getenv("AWS_SECRET_ACCESS_KEY", "")
    region_name: str = os.getenv("REGION_NAME", "ap-south-1")
    s3_bucket_name: str = os.getenv("S3_BUCKET_NAME", "")

    subscription_api_key: str = os.getenv("SUBSCRIPTION_API_KEY", "")
    subscription_base_url: str = os.getenv("SUBSCRIPTION_BASE_URL", "")

    jwt_secret: str = os.getenv("JWT_SECRET", "12345678-unsafe-jwt-secret")

    agromonitoring_api_key: str = os.getenv(
        "AGROMONITORING_API_KEY", "12345678-unsafe-agromonitoring-api-key"
    )
    agromonitoring_base_url: str = os.getenv(
        "AGROMONITORING_BASE_URL", "http://api.agromonitoring.com/agro/1.0"
    )

    kissan_sampurna_orc_url: str = os.getenv(
        "KISSAN_SAMPURNA_ORC_URL", "https://dev-orchestrator.kissansampurna.com"
    )
    users_read_api_key: str = os.getenv("USERS_READ_API_KEY", "")

    class subservices:  # noqa
        pass


@lru_cache()
def get_settings():
    return Settings()


@lru_cache()
def get_engine(schema: str):
    settings = get_settings()
    if settings.supports_schema:
        engine = create_async_engine(
            settings.engine_str,
            execution_options={"schema_translate_map": {None: schema}},
        )
    else:
        engine = create_async_engine(settings.engine_str)
    return engine
