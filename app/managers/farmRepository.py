import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine


class FarmRepository:
    """
    Direct SQL access to kissan_agro_dev.farms and .prediction_jobs.
    Schema routing is handled by the engine's schema_translate_map.
    """

    def __init__(self, engine: AsyncEngine):
        self.engine = engine

    async def get_farm(self, farm_id: str) -> dict:
        async with self.engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT uid, user_uid, crop, growth_stage, agromonitoring_id "
                    "FROM farms WHERE uid = :uid AND is_deleted = false"
                ),
                {"uid": farm_id},
            )
            row = result.fetchone()

        if not row:
            raise HTTPException(status_code=404, detail=f"Farm '{farm_id}' not found")

        return dict(row._mapping)

    async def get_latest_s3_url(self, farm_id: str) -> str | None:
        """
        Returns the most recent non-null s3_csv_url stored by the agro-monitoring
        service for this farm. Used as the data source for prediction.
        """
        async with self.engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT s3_csv_url FROM prediction_jobs "
                    "WHERE farm_id = :farm_id "
                    "  AND s3_csv_url IS NOT NULL "
                    "  AND s3_csv_url <> '' "
                    "ORDER BY created_at DESC "
                    "LIMIT 1"
                ),
                {"farm_id": farm_id},
            )
            row = result.fetchone()

        return row[0] if row else None

    async def create_prediction_job(
        self, user_uid: str, farm_id: str, s3_csv_url: str
    ) -> str:
        job_uid = f"prediction_jobs_{uuid4()}"
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO prediction_jobs (uid, user_uid, farm_id, status, s3_csv_url, created_at) "
                    "VALUES (:uid, :user_uid, :farm_id, :status, :s3_csv_url, now())"
                ),
                {
                    "uid": job_uid,
                    "user_uid": user_uid,
                    "farm_id": farm_id,
                    "status": "processing",
                    "s3_csv_url": s3_csv_url,
                },
            )
        return job_uid

    async def get_latest_prediction_result(self, farm_id: str) -> dict | None:
        """
        Returns the result JSON from the most recent successful/partial
        prediction job for this farm.  Used by the lightweight stage/pest/disease
        endpoints so they don't re-run the full pipeline.
        """
        async with self.engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT result FROM prediction_jobs "
                    "WHERE farm_id = :farm_id "
                    "  AND status IN ('success', 'partial') "
                    "  AND result IS NOT NULL "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"farm_id": farm_id},
            )
            row = result.fetchone()
        if not row:
            return None
        val = row[0]
        return val if isinstance(val, dict) else json.loads(val)

    async def update_prediction_job(
        self, job_uid: str, status: str, result: dict
    ) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE prediction_jobs "
                    "SET status = :status, result = cast(:result AS json), updated_at = now() "
                    "WHERE uid = :uid"
                ),
                {
                    "uid": job_uid,
                    "status": status,
                    "result": json.dumps(result),
                },
            )
