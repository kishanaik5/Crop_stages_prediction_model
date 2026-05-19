"""
DB-first lookup for crop stage pest/disease knowledge.
Cache miss → Gemini → store as flat text → return.
"""

import logging
from uuid import uuid4

from managers.cropKnowledgeRepository import CropKnowledgeRepository
from services.llmService import generate_stage_knowledge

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
        """Direct stage-name lookup (no LLM fallback — name must exist in DB)."""
        return await self._repo.get_by_stage_name(crop_name, stage_name)

    async def _generate_and_store(self, *, crop_name, main_stage,
                                   sub_stage_name, start_day, end_day) -> dict:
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
            **llm,
        }
        try:
            await self._repo.upsert(new_row)
        except Exception as exc:
            logger.warning("Could not persist LLM knowledge: %s", exc)
        return new_row
