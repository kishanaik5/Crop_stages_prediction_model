"""
DB-first lookup for crop stage pest/disease/env knowledge and translations.
Cache miss → Gemini → store → return.
"""

import logging
from uuid import uuid4

from managers.cropKnowledgeRepository import CropKnowledgeRepository
from services.llmService import (
    generate_all_translations,
    generate_crop_knowledge_per_stage,
    generate_crop_stages_structure,
    generate_env_conditions,
    translate_stage_knowledge,
)

logger = logging.getLogger(__name__)


class CropKnowledgeService:

    def __init__(self, repo: CropKnowledgeRepository, api_key: str, model: str):
        self._repo    = repo
        self._api_key = api_key
        self._model   = model

    async def get_by_window(
        self, *, crop_name: str, main_stage: str,
        sub_stage_name: str, start_day: int, end_day: int,
        language_code: str = "en",
        all_stages: list[dict] | None = None,
    ) -> dict:
        """Return knowledge row; on cache miss generates ALL stages + translations at once."""
        row = await self._repo.get_by_window(crop_name, sub_stage_name, start_day, end_day)
        if row:
            return row
        return await self._generate_and_store(
            crop_name=crop_name, main_stage=main_stage,
            sub_stage_name=sub_stage_name, start_day=start_day, end_day=end_day,
            language_code=language_code,
            all_stages=all_stages,
        )

    async def get_by_stage_name(self, *, crop_name: str, stage_name: str) -> dict | None:
        return await self._repo.get_by_stage_name(crop_name, stage_name)

    async def get_stage_dropdown(
        self,
        crop_name: str | None = None,
        stage_name: str | None = None,
        sub_stage_name: str | None = None,
        lang: str = "en",
    ) -> list[dict]:
        """
        Return a flat list of stage entries for the stage-picker dropdown.
        Each entry has explicit keys so the frontend knows exactly what each field represents.
        All filters are optional case-insensitive partial matches.
        If lang != 'en', applies translated phase_name_local and stage_name_local where available.
        """
        rows = await self._repo.get_all_stages_grouped(
            crop_name=crop_name,
            stage_name=stage_name,
            sub_stage_name=sub_stage_name,
        )

        # Fetch translations for the requested language in one DB call
        translations: dict = {}
        if lang != "en" and rows:
            # Use the first row's crop_name as the anchor (all rows same crop when filtered)
            effective_crop = crop_name or (rows[0]["crop_name"] if rows else None)
            if effective_crop:
                translations = await self._repo.get_translations_for_crop(effective_crop, lang)

        return [
            {
                "uid":           r["uid"],
                "crop_name":     r["crop_name"],
                "crop_stage":    translations.get(r["uid"], {}).get("phase_name_local") or r["main_stage"],
                "crop_substage": translations.get(r["uid"], {}).get("stage_name_local") or r["sub_stage_name"],
                "start_day":     r["start_day"],
                "end_day":       r["end_day"],
                "days":          list(range(1, r["end_day"] - r["start_day"] + 2)),
            }
            for r in rows
        ]


    async def get_env_conditions(
        self, *, crop_name: str, main_stage: str,
        sub_stage_name: str, start_day: int, end_day: int,
    ) -> dict:
        """Return env conditions for stage; generate via Gemini on cache miss."""
        row = await self._repo.get_by_window(crop_name, sub_stage_name, start_day, end_day)
        if row and row.get("env_conditions"):
            cached = row["env_conditions"]
            return cached if isinstance(cached, dict) else {}

        logger.info("crop_stage_knowledge | env_conditions miss → calling Gemini | crop=%s stage=%s",
                    crop_name, sub_stage_name)
        env = await generate_env_conditions(
            crop_name=crop_name, main_stage=main_stage,
            sub_stage_name=sub_stage_name, start_day=start_day, end_day=end_day,
            api_key=self._api_key, model=self._model,
        )

        if row and row.get("uid"):
            try:
                await self._repo.upsert_env_conditions(row["uid"], env)
                logger.info("crop_stage_knowledge | env_conditions saved | uid=%s crop=%s stage=%s",
                            row["uid"], crop_name, sub_stage_name)
            except Exception as exc:
                logger.warning("crop_stage_knowledge | could not save env_conditions | error=%s", exc)

        return env

    async def ensure_crop_translations(self, crop_name: str, language_code: str) -> dict:
        """
        Ensure translations exist for ALL stored stages of a crop in `language_code`,
        generating + caching them via Gemini on a miss. Returns a mapping of
        knowledge_uid → translation dict (the same shape get_translations_for_crop returns).

        Used by the stages / jobs endpoints so localized output does not depend on a
        pest/disease call having been made first in that language.
        """
        if language_code == "en":
            return {}

        all_rows = await self._repo.get_all_for_crop(crop_name)
        if not all_rows:
            return {}

        existing = await self._repo.get_translations_for_crop(crop_name, language_code)
        if existing and all(r["uid"] in existing for r in all_rows):
            return existing

        logger.info("ensure_crop_translations | miss → translating %d stages | crop=%s lang=%s",
                    len(all_rows), crop_name, language_code)
        all_translations = await generate_all_translations(
            crop_name=crop_name, rows=all_rows, language_code=language_code,
            api_key=self._api_key, model=self._model,
        )
        if all_translations:
            try:
                await self._repo.bulk_upsert_translations(language_code, all_translations)
            except Exception as exc:
                logger.warning("ensure_crop_translations | bulk upsert failed | crop=%s lang=%s | error=%s",
                               crop_name, language_code, exc)

        return await self._repo.get_translations_for_crop(crop_name, language_code)

    async def get_translation(self, row: dict, language_code: str) -> dict:
        """
        Return localized version of a knowledge row.
        DB lookup first; Gemini on miss; cache result.
        Returns the translation dict merged with original row fields.
        """
        if language_code == "en":
            return row

        uid = row.get("uid", "")
        if uid:
            cached = await self._repo.get_translation(uid, language_code)
            if cached:
                return {**row, **cached}

        crop_name = row.get("crop_name", "")
        logger.info("crop_stage_translations | bulk miss → calling Gemini for ALL stages | crop=%s lang=%s",
                    crop_name, language_code)

        # 1. Fetch all existing English knowledge rows for this crop
        all_rows = await self._repo.get_all_for_crop(crop_name)
        if not all_rows:
            all_rows = [row]

        # 2. Bulk translate them all at once
        all_translations = await generate_all_translations(
            crop_name=crop_name,
            rows=all_rows,
            language_code=language_code,
            api_key=self._api_key,
            model=self._model,
        )

        target_translation = None
        if all_translations:
            # 3. Bulk save the translations
            try:
                await self._repo.bulk_upsert_translations(language_code, all_translations)
                logger.info("crop_stage_translations | bulk inserted %d translations | crop=%s lang=%s",
                            len(all_translations), crop_name, language_code)
            except Exception as exc:
                logger.warning("crop_stage_translations | bulk upsert failed | crop=%s lang=%s | error=%s",
                               crop_name, language_code, exc)

            # 4. Extract the translation for the currently requested row
            target_translation = next(
                (t for t in all_translations if t.get("knowledge_uid") == uid), 
                None
            )

        if target_translation:
            target_translation.pop("knowledge_uid", None)
            return {**row, **target_translation}

        # --- FALLBACK: translate just the requested stage ---
        logger.warning("crop_stage_translations | bulk translate returned no results, falling back to single translation | stage=%s", row.get("sub_stage_name"))

        translation = await translate_stage_knowledge(
            crop_name=crop_name,
            phase_name=row.get("main_stage", ""),
            stage_name=row.get("sub_stage_name", ""),
            susceptible_pests=row.get("susceptible_pests") or "",
            pest_risk_factors=row.get("pest_risk_factors") or "",
            pest_management=row.get("pest_management") or "",
            susceptible_diseases=row.get("susceptible_diseases") or "",
            disease_risk_factors=row.get("disease_risk_factors") or "",
            disease_management=row.get("disease_management") or "",
            language_code=language_code,
            api_key=self._api_key,
            model=self._model,
        )

        if uid:
            try:
                await self._repo.upsert_translation(uid, language_code, translation)
            except Exception as exc:
                logger.warning("crop_stage_translations | could not save single fallback | knowledge_uid=%s lang=%s | error=%s",
                               uid, language_code, exc)

        return {**row, **translation}

    # ── private ───────────────────────────────────────────────────────────────

    async def _generate_and_store(
        self, *, crop_name, main_stage, sub_stage_name, start_day, end_day,
        language_code: str = "en",
        all_stages: list[dict] | None = None,
    ) -> dict:
        """
        On any cache miss: generate ALL sub-stages for the crop in one Gemini call,
        bulk-insert them all, then return the specific stage that was requested.
        """
        from utils.crop_recommendations import get_crop_stages
        import os
        dashboard_path = os.environ.get(
            "CROP_DASHBOARD_PATH",
            str(__import__("pathlib").Path(__file__).parents[1] / "assets" / "crop_dashboard.csv"),
        )

        stages_info = get_crop_stages(crop_name, dashboard_path)
        if stages_info:
            # Crop is in CSV — use the full CSV stage list
            stages_input = [
                {
                    "main_stage":     phase["phase_name"],
                    "sub_stage_name": sub["name"],
                    "start_day":      sub["start_day"],
                    "end_day":        sub["end_day"],
                }
                for phase in stages_info["phases"]
                for sub in phase["sub_stages"]
            ]
        elif all_stages:
            # Crop NOT in CSV — use stages generated by Gemini 1st-call (passed from _resolve_flat_stages)
            stages_input = [
                {
                    "main_stage":     s["main_stage"],
                    "sub_stage_name": s["stage_name"],
                    "start_day":      s["start_day"],
                    "end_day":        s["end_day"],
                }
                for s in all_stages
            ]
            logger.info("crop_stage_knowledge | using %d Gemini-generated stages for bulk knowledge | crop=%s",
                        len(stages_input), crop_name)
        else:
            # No CSV and no satellite stages — call Gemini (1st call) to get the structure
            logger.info(
                "crop_stage_knowledge | no CSV / no satellite data — calling Gemini for stage structure | crop=%s",
                crop_name,
            )
            gemini_stages = await generate_crop_stages_structure(
                crop_name=crop_name, api_key=self._api_key, model=self._model,
            )
            if gemini_stages:
                stages_input = gemini_stages
                logger.info(
                    "crop_stage_knowledge | Gemini returned %d stages for crop structure | crop=%s",
                    len(stages_input), crop_name,
                )
            else:
                from fastapi import HTTPException
                raise HTTPException(
                    status_code=404,
                    detail=(
                        f"Could not determine stage structure for crop '{crop_name}'. "
                        "Gemini stage generation failed. Please try again later."
                    ),
                )

        logger.info("crop_stage_knowledge | cache miss → %d parallel Gemini calls | crop=%s",
                    len(stages_input), crop_name)

        all_stages = await generate_crop_knowledge_per_stage(
            crop_name=crop_name,
            stages=stages_input,
            api_key=self._api_key,
            model=self._model,
        )

        rows = [
            {
                "uid":            f"csk_{uuid4()}",
                "crop_name":      crop_name,
                "main_stage":     s["main_stage"],
                "sub_stage_name": s["sub_stage_name"],
                "start_day":      s["start_day"],
                "end_day":        s["end_day"],
                "data_source":    "llm",
                "env_conditions": s.get("env_conditions"),
                **{k: s.get(k) for k in (
                    "susceptible_pests", "pest_risk_factors", "pest_management",
                    "susceptible_diseases", "disease_risk_factors", "disease_management",
                )},
            }
            for s in all_stages
        ]

        try:
            await self._repo.bulk_upsert(rows)
            logger.info("crop_stage_knowledge | bulk inserted %d rows | crop=%s", len(rows), crop_name)
        except Exception as exc:
            logger.warning("crop_stage_knowledge | bulk upsert failed | crop=%s | error=%s", crop_name, exc)

        # Preemptively generate all translations for the requested language
        if language_code and language_code != "en":
            try:
                all_translations = await generate_all_translations(
                    crop_name=crop_name,
                    rows=rows,
                    language_code=language_code,
                    api_key=self._api_key,
                    model=self._model,
                )
                if all_translations:
                    await self._repo.bulk_upsert_translations(language_code, all_translations)
                    logger.info(
                        "crop_stage_translations | bulk inserted %d translations | crop=%s lang=%s",
                        len(all_translations), crop_name, language_code,
                    )
            except Exception as exc:
                logger.warning(
                    "crop_stage_translations | bulk upsert failed | crop=%s lang=%s | error=%s",
                    crop_name, language_code, exc,
                )

        # Return the specific stage that was originally requested
        target = next(
            (r for r in rows
             if r["sub_stage_name"].lower() == sub_stage_name.lower()
             and r["start_day"] == start_day and r["end_day"] == end_day),
            rows[0] if rows else {
                "uid": f"csk_{uuid4()}", "crop_name": crop_name,
                "main_stage": main_stage, "sub_stage_name": sub_stage_name,
                "start_day": start_day, "end_day": end_day, "data_source": "llm",
            },
        )
        return target
