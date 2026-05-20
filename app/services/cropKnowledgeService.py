"""
DB-first lookup for crop stage pest/disease/env knowledge and translations.
Cache miss → Gemini → store → return.
"""

import logging
from uuid import uuid4

from managers.cropKnowledgeRepository import CropKnowledgeRepository
from services.llmService import (
    generate_env_conditions,
    generate_stage_knowledge,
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
    ) -> dict:
        """Return knowledge row, calling Gemini if not cached."""
        row = await self._repo.get_by_window(crop_name, sub_stage_name, start_day, end_day)
        if row:
            return row
        return await self._generate_and_store(
            crop_name=crop_name, main_stage=main_stage,
            sub_stage_name=sub_stage_name, start_day=start_day, end_day=end_day,
        )

    async def get_by_stage_name(self, *, crop_name: str, stage_name: str) -> dict | None:
        return await self._repo.get_by_stage_name(crop_name, stage_name)

    async def get_env_conditions(
        self, *, crop_name: str, main_stage: str,
        sub_stage_name: str, start_day: int, end_day: int,
    ) -> dict:
        """Return env conditions for stage; generate via Gemini on cache miss."""
        row = await self._repo.get_by_window(crop_name, sub_stage_name, start_day, end_day)
        if row and row.get("env_conditions"):
            cached = row["env_conditions"]
            return cached if isinstance(cached, dict) else {}

        logger.info("Env miss → Gemini: %s / %s", crop_name, sub_stage_name)
        env = await generate_env_conditions(
            crop_name=crop_name, main_stage=main_stage,
            sub_stage_name=sub_stage_name, start_day=start_day, end_day=end_day,
            api_key=self._api_key, model=self._model,
        )

        if row and row.get("uid"):
            try:
                await self._repo.upsert_env_conditions(row["uid"], env)
            except Exception as exc:
                logger.warning("Could not cache env_conditions: %s", exc)

        return env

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

        logger.info("Translation miss → Gemini: %s / %s → %s",
                    row.get("crop_name"), row.get("sub_stage_name"), language_code)

        pest_text    = f"{row.get('susceptible_pests', '')} | {row.get('pest_management', '')}"
        disease_text = f"{row.get('susceptible_diseases', '')} | {row.get('disease_management', '')}"
        env_raw      = row.get("env_conditions") or ""
        env_text     = env_raw if isinstance(env_raw, str) else str(env_raw)

        translation = await translate_stage_knowledge(
            crop_name=row.get("crop_name", ""),
            phase_name=row.get("main_stage", ""),
            stage_name=row.get("sub_stage_name", ""),
            pest_text=pest_text,
            disease_text=disease_text,
            env_text=env_text,
            language_code=language_code,
            api_key=self._api_key,
            model=self._model,
        )

        if uid:
            try:
                await self._repo.upsert_translation(uid, language_code, translation)
            except Exception as exc:
                logger.warning("Could not cache translation: %s", exc)

        return {**row, **translation}

    # ── private ───────────────────────────────────────────────────────────────

    async def _generate_and_store(
        self, *, crop_name, main_stage, sub_stage_name, start_day, end_day
    ) -> dict:
        logger.info("LLM miss → Gemini: %s / %s (day %s-%s)",
                    crop_name, sub_stage_name, start_day, end_day)
        llm = await generate_stage_knowledge(
            crop_name=crop_name, main_stage=main_stage,
            sub_stage_name=sub_stage_name, start_day=start_day, end_day=end_day,
            api_key=self._api_key, model=self._model,
        )
        new_row = {
            "uid":                f"csk_{uuid4()}",
            "crop_name":          crop_name,
            "main_stage":         main_stage,
            "sub_stage_name":     sub_stage_name,
            "start_day":          start_day,
            "end_day":            end_day,
            "data_source":        "llm",
            "env_conditions":     None,
            **llm,
        }
        try:
            await self._repo.upsert(new_row)
        except Exception as exc:
            logger.warning("Could not persist LLM knowledge: %s", exc)
        return new_row
