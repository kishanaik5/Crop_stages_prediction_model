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
                    "SELECT uid, user_uid, crop, growth_stage, agromonitoring_id, "
                    "       preferred_language, sowing_date "
                    "FROM farms WHERE uid = :uid AND is_deleted = false"
                ),
                {"uid": farm_id},
            )
            row = result.fetchone()

        if not row:
            raise HTTPException(status_code=404, detail=f"Farm '{farm_id}' not found")

        return dict(row._mapping)

    async def update_farm_crop(self, farm_id: str, crop_name: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text("UPDATE farms SET crop = :crop WHERE uid = :uid"),
                {"crop": crop_name, "uid": farm_id},
            )

    async def update_farm_sowing_date(self, farm_id: str, sowing_date: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text("UPDATE farms SET sowing_date = :sd WHERE uid = :uid"),
                {"sd": sowing_date, "uid": farm_id},
            )

    async def update_farm_language(self, farm_id: str, language_code: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text("UPDATE farms SET preferred_language = :lang WHERE uid = :uid"),
                {"lang": language_code, "uid": farm_id},
            )

    # ── prediction_jobs ───────────────────────────────────────────────────────

    async def create_prediction_job(
        self, user_uid: str, farm_id: str, s3_csv_url: str = ""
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

    async def save_stage_result(self, user_uid: str, farm_id: str, result: dict) -> str:
        """
        Persist a directly-computed stage result to prediction_jobs.

        No satellite fetch and no S3 link are involved — s3_csv_url stays empty.
        Reuses the latest job row for the farm if one exists (so polling /jobs
        does not spawn duplicate rows), otherwise inserts a new one.
        """
        existing = await self.get_latest_job(farm_id)
        if existing:
            job_uid = existing["uid"]
            async with self.engine.begin() as conn:
                await conn.execute(
                    text(
                        "UPDATE prediction_jobs "
                        "SET status = 'success', "
                        "    result = cast(:result AS json), "
                        "    s3_csv_url = '', "
                        "    updated_at = now() "
                        "WHERE uid = :uid"
                    ),
                    {"result": json.dumps(result), "uid": job_uid},
                )
            return job_uid

        job_uid = f"prediction_jobs_{uuid4()}"
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO prediction_jobs "
                    "(uid, user_uid, farm_id, status, s3_csv_url, result, created_at) "
                    "VALUES (:uid, :user_uid, :farm_id, 'success', '', cast(:result AS json), now())"
                ),
                {
                    "uid": job_uid,
                    "user_uid": user_uid,
                    "farm_id": farm_id,
                    "result": json.dumps(result),
                },
            )
        return job_uid

    async def get_job(self, job_uid: str) -> dict | None:
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text("SELECT uid, status, s3_csv_url, result FROM prediction_jobs WHERE uid = :uid"),
                {"uid": job_uid},
            )).fetchone()
        if not row:
            return None
        d = dict(row._mapping)
        if d.get("result") and not isinstance(d["result"], dict):
            d["result"] = json.loads(d["result"])
        return d

    async def get_latest_job(self, farm_id: str) -> dict | None:
        """Most recent prediction_job for this farm regardless of status."""
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text(
                    "SELECT uid, status, s3_csv_url FROM prediction_jobs "
                    "WHERE farm_id = :farm_id ORDER BY created_at DESC LIMIT 1"
                ),
                {"farm_id": farm_id},
            )).fetchone()
        return dict(row._mapping) if row else None

    async def get_latest_job_with_result(self, farm_id: str) -> dict | None:
        """Most recent prediction_job (by created_at DESC) including result JSON."""
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text(
                    "SELECT uid, status, s3_csv_url, result, created_at "
                    "FROM prediction_jobs "
                    "WHERE farm_id = :farm_id "
                    "ORDER BY created_at DESC "
                    "LIMIT 1"
                ),
                {"farm_id": farm_id},
            )).fetchone()
        if not row:
            return None
        d = dict(row._mapping)
        if d.get("result") and not isinstance(d["result"], dict):
            d["result"] = json.loads(d["result"])
        return d

    async def save_fetch_result(
        self, job_uid: str, s3_csv_url: str, result: dict
    ) -> None:
        """Single call to mark fetch job complete with s3_csv_url and full result."""
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE prediction_jobs "
                    "SET status = 'success', "
                    "    s3_csv_url = :url, "
                    "    result = cast(:result AS json), "
                    "    updated_at = now() "
                    "WHERE uid = :uid"
                ),
                {"url": s3_csv_url, "result": json.dumps(result), "uid": job_uid},
            )

    async def get_latest_completed_job(self, farm_id: str) -> dict | None:
        """Most recent successful data-fetch job (has a valid s3_csv_url)."""
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text(
                    "SELECT uid, status, s3_csv_url FROM prediction_jobs "
                    "WHERE farm_id = :farm_id "
                    "  AND status = 'success' "
                    "  AND s3_csv_url IS NOT NULL AND s3_csv_url <> '' "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"farm_id": farm_id},
            )).fetchone()
        return dict(row._mapping) if row else None

    async def get_recent_successful_job(self, farm_id: str, within_days: int = 7) -> dict | None:
        """Return the most recent successful job if it was created within `within_days` days."""
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text(
                    "SELECT uid, status, s3_csv_url, result, created_at "
                    "FROM prediction_jobs "
                    "WHERE farm_id = :farm_id "
                    "  AND status = 'success' "
                    "  AND s3_csv_url IS NOT NULL AND s3_csv_url <> '' "
                    "  AND created_at >= now() - (:days || ' days')::interval "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"farm_id": farm_id, "days": within_days},
            )).fetchone()
        if not row:
            return None
        d = dict(row._mapping)
        if d.get("result") and not isinstance(d["result"], dict):
            d["result"] = json.loads(d["result"])
        return d

    async def complete_fetch_job(self, job_uid: str, s3_csv_url: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE prediction_jobs "
                    "SET status = 'success', s3_csv_url = :url, updated_at = now() "
                    "WHERE uid = :uid"
                ),
                {"url": s3_csv_url, "uid": job_uid},
            )

    async def update_job_status(self, job_uid: str, status: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE prediction_jobs SET status = :status, updated_at = now() WHERE uid = :uid"
                ),
                {"status": status, "uid": job_uid},
            )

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

    async def get_latest_s3_url(self, farm_id: str) -> str | None:
        async with self.engine.connect() as conn:
            result = await conn.execute(
                text(
                    "SELECT s3_csv_url FROM prediction_jobs "
                    "WHERE farm_id = :farm_id "
                    "  AND s3_csv_url IS NOT NULL AND s3_csv_url <> '' "
                    "ORDER BY created_at DESC LIMIT 1"
                ),
                {"farm_id": farm_id},
            )
            row = result.fetchone()
        return row[0] if row else None
