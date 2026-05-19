from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

_SELECT = (
    "SELECT uid, crop_name, main_stage, sub_stage_name, start_day, end_day, "
    "       susceptible_pests, pest_risk_factors, pest_management, "
    "       susceptible_diseases, disease_risk_factors, disease_management, "
    "       data_source "
    "FROM crop_stage_knowledge "
)


class CropKnowledgeRepository:

    def __init__(self, engine: AsyncEngine):
        self.engine = engine

    async def get_by_window(
        self, crop_name: str, sub_stage_name: str, start_day: int, end_day: int
    ) -> dict | None:
        """Exact match on (crop, sub_stage, start_day, end_day)."""
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text(_SELECT +
                     "WHERE LOWER(crop_name) = LOWER(:crop) "
                     "  AND LOWER(sub_stage_name) = LOWER(:sub) "
                     "  AND start_day = :s AND end_day = :e LIMIT 1"),
                {"crop": crop_name, "sub": sub_stage_name, "s": start_day, "e": end_day},
            )).fetchone()
        return dict(row._mapping) if row else None

    async def get_by_stage_name(self, crop_name: str, stage_name: str) -> dict | None:
        """Case-insensitive partial match on sub_stage_name."""
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text(_SELECT +
                     "WHERE LOWER(crop_name) = LOWER(:crop) "
                     "  AND LOWER(sub_stage_name) LIKE LOWER(:pat) "
                     "ORDER BY start_day LIMIT 1"),
                {"crop": crop_name, "pat": f"%{stage_name}%"},
            )).fetchone()
        return dict(row._mapping) if row else None

    async def get_all_for_crop(self, crop_name: str) -> list[dict]:
        """All sub-stages for a crop ordered by start_day."""
        async with self.engine.connect() as conn:
            rows = (await conn.execute(
                text(_SELECT + "WHERE LOWER(crop_name) = LOWER(:crop) ORDER BY start_day"),
                {"crop": crop_name},
            )).fetchall()
        return [dict(r._mapping) for r in rows]

    async def upsert(self, row: dict) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO crop_stage_knowledge "
                    "  (uid, crop_name, main_stage, sub_stage_name, start_day, end_day, "
                    "   susceptible_pests, pest_risk_factors, pest_management, "
                    "   susceptible_diseases, disease_risk_factors, disease_management, "
                    "   data_source, created_at, updated_at) "
                    "VALUES "
                    "  (:uid, :crop_name, :main_stage, :sub_stage_name, :start_day, :end_day, "
                    "   :susceptible_pests, :pest_risk_factors, :pest_management, "
                    "   :susceptible_diseases, :disease_risk_factors, :disease_management, "
                    "   :data_source, now(), now()) "
                    "ON CONFLICT (crop_name, sub_stage_name, start_day, end_day) DO UPDATE SET "
                    "  susceptible_pests    = EXCLUDED.susceptible_pests, "
                    "  pest_risk_factors    = EXCLUDED.pest_risk_factors, "
                    "  pest_management      = EXCLUDED.pest_management, "
                    "  susceptible_diseases = EXCLUDED.susceptible_diseases, "
                    "  disease_risk_factors = EXCLUDED.disease_risk_factors, "
                    "  disease_management   = EXCLUDED.disease_management, "
                    "  data_source          = EXCLUDED.data_source, "
                    "  updated_at           = now()"
                ),
                row,
            )
