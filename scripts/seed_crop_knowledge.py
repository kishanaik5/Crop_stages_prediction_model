#!/usr/bin/env python3
"""
One-time seeder: reads the crop dashboard CSV and populates
crop_stage_knowledge.  Rows whose pest/disease cells are empty
in the CSV are filled by calling the LLM (Claude).

Usage
-----
    # From repo root:
    python scripts/seed_crop_knowledge.py

    # Dry-run (CSV parse only, no DB writes, no LLM calls):
    python scripts/seed_crop_knowledge.py --dry-run

    # Limit to specific crops:
    python scripts/seed_crop_knowledge.py --crops Rice Potato

    # Re-enrich LLM rows (overwrite existing llm rows):
    python scripts/seed_crop_knowledge.py --refill-llm

Environment variables required (or set in .env):
    DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME, DB_DIALECT, DB_DRIVER
    GEMINI_API_KEY
    CROP_DASHBOARD_PATH  (optional — defaults to app/assets/crop_dashboard.csv)
"""

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import uuid4

# ── path setup ────────────────────────────────────────────────────────────────
ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "SharedBackend" / "src"))

from config import get_engine, get_settings  # noqa: E402
from managers.cropKnowledgeRepository import CropKnowledgeRepository  # noqa: E402
from services.llmService import generate_stage_knowledge  # noqa: E402
from utils.crop_recommendations import _load  # noqa: E402


# ── helpers ───────────────────────────────────────────────────────────────────

def _has_content(value) -> bool:
    return bool(value and value.strip())


async def _process_crop(
    crop_name: str,
    crop_data: dict,
    repo: CropKnowledgeRepository,
    settings,
    dry_run: bool,
    refill_llm: bool,
) -> tuple[int, int, int]:
    """
    Process one crop.  Returns (llm_count, skip_count).
    """
    llm_count = skip_count = 0

    for main_stage in crop_data["main_stages"]:
        for sub in main_stage["sub_stages"]:
            sub_name  = sub["name"]
            start_day = sub["start_day"]
            end_day   = sub["end_day"]

            # ── skip if already in DB (unless --refill-llm) ───────────────────
            if not dry_run:
                existing = await repo.get_sub_stage(
                    crop_name=crop_name,
                    sub_stage_name=sub_name,
                    start_day=start_day,
                    end_day=end_day,
                )
                if existing and not refill_llm:
                    skip_count += 1
                    continue

            # Always call LLM; pass CSV text as context for accuracy
            csv_pest    = sub.get("pest_susceptibility")
            csv_disease = sub.get("disease_susceptibility")
            data_source = "llm"

            print(f"  [LLM]  {crop_name} / {sub_name} ({start_day}-{end_day}d)  ← calling Gemini…")
            if dry_run:
                print("         (skipped — dry-run)")
                llm_count += 1
                continue

            llm = await generate_stage_knowledge(
                crop_name=crop_name,
                main_stage=main_stage["name"],
                sub_stage_name=sub_name,
                start_day=start_day,
                end_day=end_day,
                api_key=settings.gemini_api_key,
                model=settings.gemini_model,
                csv_pest=csv_pest,
                csv_disease=csv_disease,
            )
            llm_count += 1

            if dry_run:
                continue

            row = {
                "uid":            f"csk_{uuid4()}",
                "crop_name":      crop_name,
                "main_stage":     main_stage["name"],
                "sub_stage_name": sub_name,
                "start_day":      start_day,
                "end_day":        end_day,
                "pest_data":      llm["pest"],
                "disease_data":   llm["disease"],
                "data_source":    data_source,
            }
            await repo.upsert(row)

    return csv_count, llm_count, skip_count


async def seed(args):
    settings = get_settings()
    engine   = get_engine(settings.db_schema)
    repo     = CropKnowledgeRepository(engine)

    print(f"Loading CSV from: {settings.crop_dashboard_path}")
    all_data = _load(settings.crop_dashboard_path)

    crops = args.crops or list(all_data.keys())
    missing = [c for c in crops if c not in all_data]
    if missing:
        print(f"WARNING: crops not found in CSV: {missing}")

    total_llm = total_skip = 0

    for crop_name in crops:
        if crop_name not in all_data:
            continue
        crop_data = all_data[crop_name]
        if not crop_data["main_stages"]:
            print(f"[SKIP] {crop_name} — no sub-stage data")
            continue

        print(f"\n── {crop_name} ──")
        l, s = await _process_crop(
            crop_name=crop_name,
            crop_data=crop_data,
            repo=repo,
            settings=settings,
            dry_run=args.dry_run,
            refill_llm=args.refill_llm,
        )
        total_llm  += l
        total_skip += s

    print(
        f"\n{'[DRY RUN] ' if args.dry_run else ''}Done. "
        f"LLM={total_llm}  Skipped={total_skip}"
    )


def main():
    parser = argparse.ArgumentParser(description="Seed crop_stage_knowledge from CSV + LLM")
    parser.add_argument("--dry-run",    action="store_true", help="Parse only, no writes")
    parser.add_argument("--refill-llm", action="store_true", help="Re-generate rows already filled by LLM")
    parser.add_argument("--crops",      nargs="*",           help="Limit to these crop names")
    args = parser.parse_args()

    asyncio.run(seed(args))


if __name__ == "__main__":
    main()
