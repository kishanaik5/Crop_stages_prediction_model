#!/usr/bin/env python3
"""
Import a crop_stage_knowledge CSV export directly into the DB.

Usage
-----
    python scripts/import_crop_knowledge_csv.py <path_to_csv>
    python scripts/import_crop_knowledge_csv.py --dry-run <path_to_csv>

The CSV must have these columns (same as the table):
  uid, crop_name, main_stage, sub_stage_name, start_day, end_day,
  susceptible_pests, pest_risk_factors, pest_management,
  susceptible_diseases, disease_risk_factors, disease_management,
  data_source
"""

import argparse
import asyncio
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "SharedBackend" / "src"))

from config import get_engine, get_settings          # noqa: E402
from managers.cropKnowledgeRepository import CropKnowledgeRepository  # noqa: E402

_TEXT_COLS = [
    "susceptible_pests", "pest_risk_factors", "pest_management",
    "susceptible_diseases", "disease_risk_factors", "disease_management",
]


def _read_csv(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    cleaned = []
    for r in rows:
        cleaned.append({
            "uid":                r.get("uid", "").strip() or None,
            "crop_name":          r["crop_name"].strip().lower(),
            "main_stage":         r["main_stage"].strip(),
            "sub_stage_name":     r["sub_stage_name"].strip(),
            "start_day":          int(r["start_day"]),
            "end_day":            int(r["end_day"]),
            "data_source":        r.get("data_source", "csv").strip() or "csv",
            **{col: (r.get(col) or "").strip() or None for col in _TEXT_COLS},
        })
    return cleaned


async def run(csv_path: str, dry_run: bool):
    rows = _read_csv(csv_path)
    print(f"Read {len(rows)} rows from {csv_path}")

    if dry_run:
        from collections import Counter
        crops = Counter(r["crop_name"] for r in rows)
        for crop, n in sorted(crops.items()):
            print(f"  {crop}: {n} sub-stages")
        print("[dry-run] No writes.")
        return

    settings = get_settings()
    repo     = CropKnowledgeRepository(get_engine(settings.db_schema))

    ok = skip = 0
    for row in rows:
        try:
            await repo.upsert(row)
            print(f"  OK  {row['crop_name']} / {row['sub_stage_name']} ({row['start_day']}-{row['end_day']}d)")
            ok += 1
        except Exception as e:
            print(f"  ERR {row['sub_stage_name']}: {e}")
            skip += 1

    print(f"\nDone — inserted/updated: {ok}  errors: {skip}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("csv_path", help="Path to the CSV file")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    asyncio.run(run(args.csv_path, args.dry_run))


if __name__ == "__main__":
    main()
