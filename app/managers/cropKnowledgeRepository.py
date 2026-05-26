import json
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

_SELECT = (
    "SELECT uid, crop_name, main_stage, sub_stage_name, start_day, end_day, "
    "       susceptible_pests, pest_risk_factors, pest_management, "
    "       susceptible_diseases, disease_risk_factors, disease_management, "
    "       env_conditions, data_source "
    "FROM crop_stage_knowledge "
)


class CropKnowledgeRepository:

    def __init__(self, engine: AsyncEngine):
        self.engine = engine

    async def get_by_window(
        self, crop_name: str, sub_stage_name: str, start_day: int, end_day: int
    ) -> dict | None:
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text(_SELECT +
                     "WHERE LOWER(crop_name) = LOWER(:crop) "
                     "  AND LOWER(sub_stage_name) = LOWER(:sub) "
                     "  AND start_day = :s AND end_day = :e LIMIT 1"),
                {"crop": crop_name, "sub": sub_stage_name, "s": start_day, "e": end_day},
            )).fetchone()
        return dict(row._mapping) if row else None

    async def get_by_uid(self, uid: str) -> dict | None:
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text(_SELECT + "WHERE uid = :uid LIMIT 1"),
                {"uid": uid},
            )).fetchone()
        return dict(row._mapping) if row else None

    async def get_by_stage_name(self, crop_name: str, stage_name: str) -> dict | None:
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
        async with self.engine.connect() as conn:
            rows = (await conn.execute(
                text(_SELECT + "WHERE LOWER(crop_name) = LOWER(:crop) ORDER BY start_day"),
                {"crop": crop_name},
            )).fetchall()
        return [dict(r._mapping) for r in rows]

    async def get_all_stages_grouped(
        self,
        crop_name: str | None = None,
        stage_name: str | None = None,
        sub_stage_name: str | None = None,
    ) -> list[dict]:
        """Return uid, crop_name, main_stage, sub_stage_name, start_day, end_day.
        All filters are optional ILIKE (case-insensitive partial match).
        """
        conditions, params = [], {}
        if crop_name:
            conditions.append("LOWER(crop_name) LIKE LOWER(:crop_name)")
            params["crop_name"] = f"%{crop_name}%"
        if stage_name:
            conditions.append("LOWER(main_stage) LIKE LOWER(:stage_name)")
            params["stage_name"] = f"%{stage_name}%"
        if sub_stage_name:
            conditions.append("LOWER(sub_stage_name) LIKE LOWER(:sub_stage_name)")
            params["sub_stage_name"] = f"%{sub_stage_name}%"

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""
        sql = (
            "SELECT uid, crop_name, main_stage, sub_stage_name, start_day, end_day "
            f"FROM crop_stage_knowledge {where} "
            "ORDER BY crop_name, start_day"
        )
        async with self.engine.connect() as conn:
            rows = (await conn.execute(text(sql), params)).fetchall()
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

    async def bulk_upsert(self, rows: list[dict]) -> None:
        """Insert/update multiple crop_stage_knowledge rows in one transaction."""
        async with self.engine.begin() as conn:
            for row in rows:
                env = row.get("env_conditions")
                env_json = json.dumps(env) if env else None
                await conn.execute(
                    text(
                        "INSERT INTO crop_stage_knowledge "
                        "  (uid, crop_name, main_stage, sub_stage_name, start_day, end_day, "
                        "   susceptible_pests, pest_risk_factors, pest_management, "
                        "   susceptible_diseases, disease_risk_factors, disease_management, "
                        "   env_conditions, data_source, created_at, updated_at) "
                        "VALUES "
                        "  (:uid, :crop_name, :main_stage, :sub_stage_name, :start_day, :end_day, "
                        "   :susceptible_pests, :pest_risk_factors, :pest_management, "
                        "   :susceptible_diseases, :disease_risk_factors, :disease_management, "
                        "   CAST(:env_conditions AS jsonb), :data_source, now(), now()) "
                        "ON CONFLICT (crop_name, sub_stage_name, start_day, end_day) DO UPDATE SET "
                        "  susceptible_pests    = EXCLUDED.susceptible_pests, "
                        "  pest_risk_factors    = EXCLUDED.pest_risk_factors, "
                        "  pest_management      = EXCLUDED.pest_management, "
                        "  susceptible_diseases = EXCLUDED.susceptible_diseases, "
                        "  disease_risk_factors = EXCLUDED.disease_risk_factors, "
                        "  disease_management   = EXCLUDED.disease_management, "
                        "  env_conditions       = EXCLUDED.env_conditions, "
                        "  data_source          = EXCLUDED.data_source, "
                        "  updated_at           = now()"
                    ),
                    {**row, "env_conditions": env_json},
                )

    # ── env_conditions ────────────────────────────────────────────────────────

    async def get_env_conditions(self, uid: str) -> dict | None:
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text("SELECT env_conditions FROM crop_stage_knowledge WHERE uid = :uid"),
                {"uid": uid},
            )).fetchone()
        if not row or not row[0]:
            return None
        val = row[0]
        return val if isinstance(val, dict) else json.loads(val)

    async def upsert_env_conditions(self, uid: str, data: dict) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "UPDATE crop_stage_knowledge "
                    "SET env_conditions = CAST(:data AS jsonb), updated_at = now() "
                    "WHERE uid = :uid"
                ),
                {"data": json.dumps(data), "uid": uid},
            )

    # ── translations ──────────────────────────────────────────────────────────

    async def bulk_upsert_translations(
        self, language_code: str, translations: list[dict]
    ) -> None:
        """Insert/update translations for multiple stages in one transaction."""
        async with self.engine.begin() as conn:
            for t in translations:
                t_uid = f"cst_{uuid4()}"
                await conn.execute(
                    text(
                        "INSERT INTO crop_stage_translations "
                        "  (uid, knowledge_uid, language_code, "
                        "   crop_name_local, phase_name_local, stage_name_local, "
                        "   susceptible_pests, pest_risk_factors, pest_management, "
                        "   susceptible_diseases, disease_risk_factors, disease_management, created_at) "
                        "VALUES (:uid, :k_uid, :lang, "
                        "   :crop_name_local, :phase_name_local, :stage_name_local, "
                        "   :susceptible_pests, :pest_risk_factors, :pest_management, "
                        "   :susceptible_diseases, :disease_risk_factors, :disease_management, now()) "
                        "ON CONFLICT (knowledge_uid, language_code) DO UPDATE SET "
                        "  crop_name_local        = EXCLUDED.crop_name_local, "
                        "  phase_name_local       = EXCLUDED.phase_name_local, "
                        "  stage_name_local       = EXCLUDED.stage_name_local, "
                        "  susceptible_pests      = EXCLUDED.susceptible_pests, "
                        "  pest_risk_factors      = EXCLUDED.pest_risk_factors, "
                        "  pest_management        = EXCLUDED.pest_management, "
                        "  susceptible_diseases   = EXCLUDED.susceptible_diseases, "
                        "  disease_risk_factors   = EXCLUDED.disease_risk_factors, "
                        "  disease_management     = EXCLUDED.disease_management"
                    ),
                    {
                        "uid":                   t_uid,
                        "k_uid":                 t.get("knowledge_uid", ""),
                        "lang":                  language_code,
                        "crop_name_local":       t.get("crop_name_local"),
                        "phase_name_local":      t.get("phase_name_local"),
                        "stage_name_local":      t.get("stage_name_local"),
                        "susceptible_pests":     t.get("susceptible_pests"),
                        "pest_risk_factors":     t.get("pest_risk_factors"),
                        "pest_management":       t.get("pest_management"),
                        "susceptible_diseases":  t.get("susceptible_diseases"),
                        "disease_risk_factors":  t.get("disease_risk_factors"),
                        "disease_management":    t.get("disease_management"),
                    },
                )

    async def get_translation(self, knowledge_uid: str, language_code: str) -> dict | None:
        async with self.engine.connect() as conn:
            row = (await conn.execute(
                text(
                    "SELECT crop_name_local, phase_name_local, stage_name_local, "
                    "       susceptible_pests, pest_risk_factors, pest_management, "
                    "       susceptible_diseases, disease_risk_factors, disease_management "
                    "FROM crop_stage_translations "
                    "WHERE knowledge_uid = :uid AND language_code = :lang LIMIT 1"
                ),
                {"uid": knowledge_uid, "lang": language_code},
            )).fetchone()
        if not row:
            return None
        d = dict(row._mapping)
        return d if any(v for v in d.values()) else None

    async def get_translations_for_crop(self, crop_name: str, language_code: str) -> dict:
        """Return a mapping of knowledge_uid → translation dict for a crop + language."""
        async with self.engine.connect() as conn:
            rows = (await conn.execute(
                text(
                    "SELECT t.knowledge_uid, t.crop_name_local, t.phase_name_local, t.stage_name_local "
                    "FROM crop_stage_translations t "
                    "JOIN crop_stage_knowledge k ON k.uid = t.knowledge_uid "
                    "WHERE LOWER(k.crop_name) = LOWER(:crop) AND t.language_code = :lang"
                ),
                {"crop": crop_name, "lang": language_code},
            )).fetchall()
        return {r[0]: dict(r._mapping) for r in rows}


    async def upsert_translation(
        self, knowledge_uid: str, language_code: str, data: dict
    ) -> None:
        t_uid = f"cst_{uuid4()}"
        async with self.engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO crop_stage_translations "
                    "  (uid, knowledge_uid, language_code, "
                    "   crop_name_local, phase_name_local, stage_name_local, "
                    "   susceptible_pests, pest_risk_factors, pest_management, "
                    "   susceptible_diseases, disease_risk_factors, disease_management, created_at) "
                    "VALUES (:uid, :k_uid, :lang, "
                    "   :crop_name_local, :phase_name_local, :stage_name_local, "
                    "   :susceptible_pests, :pest_risk_factors, :pest_management, "
                    "   :susceptible_diseases, :disease_risk_factors, :disease_management, now()) "
                    "ON CONFLICT (knowledge_uid, language_code) DO UPDATE SET "
                    "  crop_name_local        = EXCLUDED.crop_name_local, "
                    "  phase_name_local       = EXCLUDED.phase_name_local, "
                    "  stage_name_local       = EXCLUDED.stage_name_local, "
                    "  susceptible_pests      = EXCLUDED.susceptible_pests, "
                    "  pest_risk_factors      = EXCLUDED.pest_risk_factors, "
                    "  pest_management        = EXCLUDED.pest_management, "
                    "  susceptible_diseases   = EXCLUDED.susceptible_diseases, "
                    "  disease_risk_factors   = EXCLUDED.disease_risk_factors, "
                    "  disease_management     = EXCLUDED.disease_management"
                ),
                {
                    "uid":                   t_uid,
                    "k_uid":                 knowledge_uid,
                    "lang":                  language_code,
                    "crop_name_local":       data.get("crop_name_local"),
                    "phase_name_local":      data.get("phase_name_local"),
                    "stage_name_local":      data.get("stage_name_local"),
                    "susceptible_pests":     data.get("susceptible_pests"),
                    "pest_risk_factors":     data.get("pest_risk_factors"),
                    "pest_management":       data.get("pest_management"),
                    "susceptible_diseases":  data.get("susceptible_diseases"),
                    "disease_risk_factors":  data.get("disease_risk_factors"),
                    "disease_management":    data.get("disease_management"),
                },
            )
