import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import pandas as pd
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query

from config import get_engine, get_settings
from managers.cropKnowledgeRepository import CropKnowledgeRepository
from managers.farmRepository import FarmRepository
from models.predictionModels import (
    ContributingFactor,
    CropPreferenceRequest,
    DiseaseDashboard,
    EnvConditions,
    EnvironmentDashboard,
    JobStartResponse,
    LanguagePreferenceRequest,
    ManagementPractices,
    PestDashboard,
    PhaseGroup,
    PredictionRequest,
    StagePreferenceRequest,
    StagesResponse,
    SubStageEntry,
    SusceptibilityItem,
)
from services.cropKnowledgeService import CropKnowledgeService
from services.s3Service import S3FarmDataService
from utils.crop_recommendations import (
    get_crop_stages,
    get_stage_timeline,
    list_supported_crops,
)
from utils.knowledge_parser import row_to_disease, row_to_pest

logger   = logging.getLogger(__name__)
settings = get_settings()
engine   = get_engine(settings.db_schema)
router   = APIRouter(prefix="/prediction")

_s3            = S3FarmDataService(
    base_url=settings.s3_base_url,
    bucket_name=settings.s3_bucket_name,
    aws_access_key_id=settings.aws_access_key_id,
    aws_secret_access_key=settings.aws_secret_access_key,
    aws_region=settings.region_name,
)
_farm_repo     = FarmRepository(engine)
_knowledge_svc = CropKnowledgeService(
    repo=CropKnowledgeRepository(engine),
    api_key=settings.gemini_api_key,
    model=settings.gemini_model,
)


# ── helpers ───────────────────────────────────────────────────────────────────

def _effective_lang(farm: dict, lang_param: str | None) -> str:
    # If lang is not sent (or empty/null), default to English — do not fall back
    # to the farm's saved preferred_language.
    return lang_param or "en"


def _parse_date(raw) -> date | None:
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw)
    if "T" in s:
        s = s.split("T")[0]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _phase_groups(flat: list[dict], translations: dict | None = None) -> list[PhaseGroup]:
    seen: dict[str, list] = {}
    for s in flat:
        seen.setdefault(s["main_stage"], []).append(s)
    total = len(seen)
    return [
        PhaseGroup(
            phase_name=(
                (translations or {}).get(
                    next((s.get("knowledge_uid") for s in subs if s.get("knowledge_uid")), ""),
                    {}
                ).get("phase_name_local") or phase
            ),
            phase_number=i,
            total_phases=total,
            sub_stages=[
                SubStageEntry(
                    stage_name=(
                        (translations or {}).get(s.get("knowledge_uid", ""), {}).get("stage_name_local")
                        or s["stage_name"]
                    ),
                    status="completed" if s["flag"] == 1 else ("current" if s["is_current"] else "upcoming"),
                    flag=s["flag"],
                    is_current=s["is_current"],
                    start_day=s["start_day"],
                    end_day=s["end_day"],
                    stage_start=s.get("stage_start"),
                    stage_end=s.get("stage_end"),
                )
                for s in subs
            ],
        )
        for i, (phase, subs) in enumerate(seen.items(), 1)
    ]


async def _attach_knowledge_uids(crop: str, flat: list[dict]) -> None:
    """
    Attach a `knowledge_uid` to each flat stage (in place) by matching it against the
    crop's DB knowledge rows. Needed so translations (keyed by knowledge_uid) can be
    applied to Gemini-generated stages that don't carry a uid of their own.

    Matching mirrors farm_stages' CSV logic:
      1. exact (sub_stage_name, start_day, end_day)
      2. same day-window, fuzzy substring name match
      3. single candidate for the day-window
    """
    if flat and all(s.get("knowledge_uid") for s in flat):
        return  # already resolved upstream (e.g. built from stored knowledge rows)

    all_rows = await CropKnowledgeRepository(engine).get_all_for_crop(crop)
    if not all_rows:
        return

    exact = {
        (r["sub_stage_name"].lower(), r["start_day"], r["end_day"]): r["uid"]
        for r in all_rows
    }
    window: dict[tuple[int, int], list[tuple[str, str]]] = {}
    for r in all_rows:
        window.setdefault((r["start_day"], r["end_day"]), []).append(
            (r["sub_stage_name"].lower(), r["uid"])
        )

    for s in flat:
        name = s["stage_name"].lower()
        uid = exact.get((name, s["start_day"], s["end_day"]))
        if not uid:
            candidates = window.get((s["start_day"], s["end_day"]), [])
            for db_name, u in candidates:
                if db_name in name or name in db_name:
                    uid = u
                    break
            if not uid and len(candidates) == 1:
                uid = candidates[0][1]
        s["knowledge_uid"] = uid or ""


def _crop_local(crop: str, translations: dict) -> str:
    """Pick a localized crop name from any translation entry, else the English crop."""
    return next(
        (t.get("crop_name_local") for t in translations.values() if t.get("crop_name_local")),
        crop,
    )


def _current_sub_stage(flat: list[dict], growth_stage_hint: str | None = None) -> dict | None:
    cur = next((s for s in flat if s["is_current"]), None)
    if cur:
        return cur
    if growth_stage_hint:
        hint = growth_stage_hint.lower().replace("_", " ").replace("-", " ")
        matched = next(
            (s for s in flat if hint in s["stage_name"].lower() or hint in s["main_stage"].lower()),
            None,
        )
        if matched:
            return matched
    return next((s for s in flat if s["flag"] == 0), None)


def _to_pest_response(
    row: dict, farm_id: str, crop: str | None,
    stage_entry: dict | None, lang: str,
) -> PestDashboard:
    parsed = row_to_pest(row)
    mgmt   = parsed["management"]
    return PestDashboard(
        farm_id=farm_id,
        crop=row.get("crop_name_local") or crop,
        current_sub_stage=row.get("stage_name_local") or (
            stage_entry["stage_name"] if stage_entry else row.get("sub_stage_name")
        ),
        phase=row.get("phase_name_local") or (
            stage_entry["main_stage"] if stage_entry else row.get("main_stage")
        ),
        duration=f"{(stage_entry or row)['start_day']}-{(stage_entry or row)['end_day']} Days",
        knowledge_source=row.get("data_source"),
        pest_susceptibility=[SusceptibilityItem(**p) for p in parsed["susceptibility"]],
        contributing_factors=[ContributingFactor(**f) for f in parsed["contributing_factors"]],
        climatic_triggers=parsed["climatic_triggers"],
        management_practices=ManagementPractices(**mgmt) if any(mgmt.values()) else None,
        language=lang if lang != "en" else None,
    )


def _to_disease_response(
    row: dict, farm_id: str, crop: str | None,
    stage_entry: dict | None, lang: str,
) -> DiseaseDashboard:
    parsed = row_to_disease(row)
    mgmt   = parsed["management"]
    return DiseaseDashboard(
        farm_id=farm_id,
        crop=row.get("crop_name_local") or crop,
        current_sub_stage=row.get("stage_name_local") or (
            stage_entry["stage_name"] if stage_entry else row.get("sub_stage_name")
        ),
        phase=row.get("phase_name_local") or (
            stage_entry["main_stage"] if stage_entry else row.get("main_stage")
        ),
        duration=f"{(stage_entry or row)['start_day']}-{(stage_entry or row)['end_day']} Days",
        knowledge_source=row.get("data_source"),
        disease_susceptibility=[SusceptibilityItem(**d) for d in parsed["susceptibility"]],
        contributing_factors=[ContributingFactor(**f) for f in parsed["contributing_factors"]],
        climatic_triggers=parsed["climatic_triggers"],
        management_practices=ManagementPractices(**mgmt) if any(mgmt.values()) else None,
        language=lang if lang != "en" else None,
    )


def _to_env_response(
    env: dict, row: dict, farm_id: str, crop: str | None,
    stage_entry: dict | None, lang: str,
) -> EnvironmentDashboard:
    return EnvironmentDashboard(
        farm_id=farm_id,
        knowledge_uid=row.get("uid"),
        crop=row.get("crop_name_local") or crop,
        current_sub_stage=row.get("stage_name_local") or (
            stage_entry["stage_name"] if stage_entry else row.get("sub_stage_name")
        ),
        phase=row.get("phase_name_local") or (
            stage_entry["main_stage"] if stage_entry else row.get("main_stage")
        ),
        duration=f"{(stage_entry or row)['start_day']}-{(stage_entry or row)['end_day']} Days",
        knowledge_source=row.get("data_source"),
        env_conditions=EnvConditions(**{k: v for k, v in env.items() if v is not None}),
        language=lang if lang != "en" else None,
    )


async def _resolve_flat_stages(farm: dict) -> list[dict] | None:
    """
    Build flat sub-stage list anchored on the farmer-provided sowing_date.
    Priority:
      1. CSV stage timeline (requires sowing_date set via POST /preference/stage)
      2. Gemini-generated stage structure for crops not in CSV
    VIE / satellite data is NOT used here — sowing_date is always from farms table.
    """
    crop = farm.get("crop")
    if not crop:
        return None

    sowing_date = _parse_date(farm.get("sowing_date"))
    today = datetime.now(timezone.utc).date()

    # ── 1. CSV ────────────────────────────────────────────────────────────────
    tl = get_stage_timeline(
        crop_name=crop,
        sowing_date=sowing_date,
        today=today,
        dashboard_path=settings.crop_dashboard_path,
    )
    if tl and tl.get("stages"):
        return tl["stages"]

    # ── 2. Already-stored knowledge rows (stable structure + uids) ────────────
    # For crops not in the CSV, the stage structure is generated by Gemini once and
    # persisted to crop_stage_knowledge. Reuse those rows so the structure stays
    # deterministic across calls AND carries knowledge_uid for translation lookups.
    db_rows = await CropKnowledgeRepository(engine).get_all_for_crop(crop)
    if db_rows:
        logger.info("_resolve_flat_stages | using %d stored knowledge rows | crop=%s", len(db_rows), crop)
        return _flatten_stage_structure(
            [
                {
                    "main_stage":     r["main_stage"],
                    "sub_stage_name": r["sub_stage_name"],
                    "start_day":      r["start_day"],
                    "end_day":        r["end_day"],
                    "knowledge_uid":  r["uid"],
                }
                for r in db_rows
            ],
            sowing_date, today,
        )

    # ── 3. Gemini stage structure for crops not in CSV (first time only) ──────
    from services.llmService import generate_crop_stages_structure
    logger.info("_resolve_flat_stages | crop not in CSV — calling Gemini | crop=%s", crop)
    gemini_stages = await generate_crop_stages_structure(
        crop_name=crop,
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
    )
    if not gemini_stages:
        return None

    flat = _flatten_stage_structure(gemini_stages, sowing_date, today)
    logger.info("_resolve_flat_stages | Gemini returned %d stages | crop=%s", len(flat), crop)
    return flat


def _flatten_stage_structure(
    stages: list[dict], sowing_date: date | None, today: date
) -> list[dict]:
    """
    Turn a list of {main_stage, sub_stage_name, start_day, end_day, [knowledge_uid]}
    into the flat sub-stage dicts used across the prediction endpoints, computing
    completed/current flags from sowing_date.
    """
    flat: list[dict] = []
    for s in stages:
        d_start = s.get("start_day", 0)
        d_end   = s.get("end_day", 30)
        if sowing_date:
            stage_end_date   = sowing_date + timedelta(days=d_end)
            stage_start_date = sowing_date + timedelta(days=d_start)
            flag       = 1 if today > stage_end_date else 0
            is_current = stage_start_date <= today <= stage_end_date
        else:
            flag       = 0
            is_current = False
        flat.append({
            "flag":         flag,
            "main_stage":   s.get("main_stage", "Growth"),
            "stage_name":   s.get("sub_stage_name", "Stage"),
            "knowledge_uid": s.get("knowledge_uid", ""),
            "start_day":    d_start,
            "end_day":      d_end,
            "stage_start":  (sowing_date + timedelta(days=d_start)).isoformat() if sowing_date else None,
            "stage_end":    (sowing_date + timedelta(days=d_end)).isoformat()   if sowing_date else None,
            "is_current":   is_current,
            "pest_susceptibility":    None,
            "pest_management":        None,
            "disease_susceptibility": None,
            "disease_management":     None,
        })

    if flat and not any(s["is_current"] for s in flat):
        flat[0]["is_current"] = True
    return flat


# ── background satellite fetch (data only — no VIE prediction) ───────────────

async def _run_data_fetch(
    job_uid: str,
    user_uid: str,
    farm_id: str,
    polygon_id: str,
    years: int,
) -> None:
    try:
        from services.agromonitoringService import AgromonitoringService
        agro     = AgromonitoringService()
        end_ts   = int(datetime.now(timezone.utc).timestamp())
        start_ts = end_ts - years * 365 * 24 * 3600

        # Step 1: fetch satellite imagery
        logger.info("[job=%s] [1/2] Fetching satellite data | farm=%s polygon=%s years=%s",
                    job_uid, farm_id, polygon_id, years)
        records = await agro.get_satellite_imagery_with_stats(polygon_id, start_ts, end_ts)

        if not records:
            logger.warning("[job=%s] No satellite records for farm=%s — marking failed", job_uid, farm_id)
            await _farm_repo.update_job_status(job_uid, "failed")
            return

        df = pd.DataFrame(records)
        if "cloud_coverage" in df.columns:
            df["cloud_coverage"] = pd.to_numeric(df["cloud_coverage"], errors="coerce").fillna(0)

        logger.info("[job=%s] [1/2] Satellite data fetched | %d records | farm=%s",
                    job_uid, len(records), farm_id)

        # Step 2: upload CSV to S3 — data stored, no stage prediction
        logger.info("[job=%s] [2/2] Uploading CSV to S3 | farm=%s", job_uid, farm_id)
        csv_str = df.to_csv(index=False)
        s3_url  = await _s3.upload_csv(csv_str, user_uid, farm_id)
        logger.info("[job=%s] [2/2] CSV uploaded | url=%s", job_uid, s3_url)

        result = {
            "satellite_records": len(records),
            "s3_csv_url":        s3_url,
        }
        await _farm_repo.save_fetch_result(job_uid, s3_url, result)
        logger.info("[job=%s] Pipeline complete | farm=%s | records=%s | s3=%s",
                    job_uid, farm_id, len(records), s3_url)

    except Exception as exc:
        logger.error("[job=%s] Pipeline failed | farm=%s | error=%s", job_uid, farm_id, exc, exc_info=True)
        await _farm_repo.update_job_status(job_uid, "failed")


# ── stage computation (direct, from sowing_date — no satellite / S3) ──────────

async def _build_stage_payload(farm: dict, farm_id: str, lang: str) -> dict:
    """
    Compute the crop-stage status for a farm directly from the farmer-provided
    sowing_date (set via POST /preference/stage). No satellite fetch / S3 involved.

    Returns a response dict. When stages cannot be computed (no sowing date or
    no stage data for the crop) the dict carries status="pending" and a message
    explaining what the farmer still needs to provide.
    """
    sowing_date = _parse_date(farm.get("sowing_date"))

    response = {
        "uid":               None,
        "farm_id":           farm_id,
        "status":            "success",
        "satellite_records": 0,
        "s3_csv_url":        None,
        "sowing_date":       sowing_date.isoformat() if sowing_date else None,
        "current_sub_stage": None,
        "days_since_sowing": None,
        "phases":            [],
    }

    if not sowing_date:
        response["status"]  = "pending"
        response["message"] = "No sowing date set. Use POST /preference/stage with your sowing date first."
        return response

    flat = await _resolve_flat_stages(farm)
    if not flat:
        response["status"]  = "pending"
        response["message"] = f"No stage data for crop '{farm.get('crop')}'."
        return response

    today = datetime.now(timezone.utc).date()
    translations: dict = {}
    if lang != "en" and farm.get("crop"):
        await _attach_knowledge_uids(farm["crop"], flat)
        translations = await _knowledge_svc.ensure_crop_translations(farm["crop"], lang)

    current = _current_sub_stage(flat, growth_stage_hint=farm.get("growth_stage"))
    current_label = current["stage_name"] if current else None
    if current and translations.get(current.get("knowledge_uid", "")):
        current_label = (
            translations[current["knowledge_uid"]].get("stage_name_local") or current_label
        )
    response["current_sub_stage"] = current_label
    response["days_since_sowing"] = (today - sowing_date).days
    response["phases"] = [p.dict() for p in _phase_groups(flat, translations)]
    return response


# ── POST /prediction/fetch-data ───────────────────────────────────────────────

@router.post("/fetch-data", response_model=JobStartResponse)
async def fetch_data(payload: PredictionRequest, background_tasks: BackgroundTasks):
    """
    Compute the crop-stage status for a farm directly from the farmer-provided
    sowing_date and persist it to prediction_jobs.

    NOTE: satellite (AgroMonitoring) collection and S3 upload are disabled —
    everything is derived from user input, so no s3_csv_url is stored.
    """
    farm     = await _farm_repo.get_farm(payload.farm_id)
    user_uid = farm["user_uid"]

    if payload.language:
        await _farm_repo.update_farm_language(payload.farm_id, payload.language)
        farm["preferred_language"] = payload.language

    response = await _build_stage_payload(farm, payload.farm_id, lang=payload.language or "en")

    job_uid = ""
    if response["status"] == "success":
        result = {
            "crop":              farm.get("crop"),
            "sowing_date":       response["sowing_date"],
            "current_sub_stage": response["current_sub_stage"],
            "days_since_sowing": response["days_since_sowing"],
            "phases":            response["phases"],
        }
        job_uid = await _farm_repo.save_stage_result(user_uid, payload.farm_id, result)

    return JobStartResponse(
        uid=job_uid,
        farm_id=payload.farm_id,
        user_id=payload.user_id,
        status=response["status"],
    )


# ── GET /prediction/jobs ──────────────────────────────────────────────────────

@router.get("/jobs")
async def get_job_status(
    user_id: str = Query(...),
    farm_id: str = Query(...),
    lang:    str = Query(default="en"),
):
    """
    Return the crop-stage status for a farm in the prod-compatible response shape.
    Computed directly from the farmer-provided sowing_date — no satellite / S3 involved.

    Response mirrors the original prod format:
      uid, farm_id, status, total_days, current_day, stage_name,
      stage_number, total_stage_number, stage_susceptibility {pest_alert, disease_alert}, language
    """
    farm     = await _farm_repo.get_farm(farm_id)
    user_uid = farm.get("user_uid") or user_id
    crop     = farm.get("crop")
    today    = datetime.now(timezone.utc).date()

    # ── pending: no sowing date ───────────────────────────────────────────────
    sowing_date = _parse_date(farm.get("sowing_date"))
    if not sowing_date:
        return {
            "uid":     None,
            "farm_id": farm_id,
            "status":  "pending",
            "message": "No sowing date set. Use POST /preference/stage with your sowing date first.",
        }

    # ── resolve flat stages ───────────────────────────────────────────────────
    flat = await _resolve_flat_stages(farm)
    if not flat:
        return {
            "uid":     None,
            "farm_id": farm_id,
            "status":  "pending",
            "message": f"No stage data for crop '{crop}'.",
        }

    # ── current sub-stage ─────────────────────────────────────────────────────
    current = _current_sub_stage(flat, growth_stage_hint=farm.get("growth_stage"))
    if not current:
        current = flat[0]

    # ── stage_number / total_stage_number (based on unique main phases) ───────
    phase_order: list[str] = []
    for s in flat:
        if s["main_stage"] not in phase_order:
            phase_order.append(s["main_stage"])

    total_stage_number = len(phase_order)
    stage_name         = current["main_stage"]
    try:
        stage_number = phase_order.index(stage_name) + 1
    except ValueError:
        stage_number = 1

    # ── total_days / current_day ──────────────────────────────────────────────
    total_days  = max((s["end_day"] for s in flat), default=0)
    current_day = max(0, (today - sowing_date).days)

    # ── susceptibility + translation ──────────────────────────────────────────
    pest_alert        = None
    disease_alert     = None
    stage_name_local  = stage_name   # will be overwritten below if lang != en

    knowledge_row = await _knowledge_svc.get_by_window(
        crop_name=crop,
        main_stage=current["main_stage"],
        sub_stage_name=current["stage_name"],
        start_day=current["start_day"],
        end_day=current["end_day"],
        language_code=lang,
        all_stages=flat,
    ) if crop else None

    if knowledge_row:
        if lang != "en":
            translated = await _knowledge_svc.get_translation(knowledge_row, lang)
            # phase_name_local  → translated main-stage / stage_name in response
            # susceptible_pests / susceptible_diseases are stored already-translated
            #   in crop_stage_translations (not as a separate _local field)
            stage_name_local  = (
                translated.get("phase_name_local")
                or translated.get("stage_name_local")
                or stage_name
            )
            pest_alert    = translated.get("susceptible_pests")    or knowledge_row.get("susceptible_pests")
            disease_alert = translated.get("susceptible_diseases") or knowledge_row.get("susceptible_diseases")
        else:
            pest_alert    = knowledge_row.get("susceptible_pests")
            disease_alert = knowledge_row.get("susceptible_diseases")

    # ── persist job record (store localized values when lang != en) ───────────
    result = {
        "crop":               crop,
        "sowing_date":        sowing_date.isoformat(),
        "current_sub_stage":  current["stage_name"],
        "days_since_sowing":  current_day,
        "stage_name":         stage_name_local,   # localized if lang != en
        "stage_number":       stage_number,
        "total_stage_number": total_stage_number,
        "total_days":         total_days,
        "language":           lang,
        "stage_susceptibility": {
            "pest_alert":    pest_alert,
            "disease_alert": disease_alert,
        },
    }
    job_uid = await _farm_repo.save_stage_result(user_uid, farm_id, result)

    # ── prod-compatible response ──────────────────────────────────────────────
    return {
        "uid":               job_uid,
        "farm_id":           farm_id,
        "status":            "success",
        "total_days":        total_days,
        "current_day":       current_day,
        "stage_name":        stage_name_local,    # localized if lang != en
        "stage_number":      stage_number,
        "total_stage_number": total_stage_number,
        "stage_susceptibility": {
            "pest_alert":    pest_alert,
            "disease_alert": disease_alert,
        },
        "language": lang,
    }


# ── GET /prediction/{farm_id}/stages ─────────────────────────────────────────

@router.get("/{farm_id}/stages", response_model=StagesResponse)
async def farm_stages(
    farm_id: str,
    lang: str = Query(default="en"),
):
    """
    Return the full sub-stage timeline for a farm's crop.
    Stages are computed mathematically from farms.sowing_date + crop CSV day ranges.
    No satellite/VIE prediction is used.
    """
    farm = await _farm_repo.get_farm(farm_id)
    crop = farm.get("crop")

    if not crop:
        raise HTTPException(status_code=422, detail="No crop set. Use POST /preference/crop first.")

    sowing_date = _parse_date(farm.get("sowing_date"))
    if not sowing_date:
        raise HTTPException(
            status_code=422,
            detail="No sowing date set. Use POST /preference/stage with your sowing date first.",
        )

    today = datetime.now(timezone.utc).date()
    tl = get_stage_timeline(
        crop_name=crop,
        sowing_date=sowing_date,
        today=today,
        dashboard_path=settings.crop_dashboard_path,
    )

    if not tl:
        # Crop not in CSV — use Gemini stage structure
        flat = await _resolve_flat_stages(farm)
        if not flat:
            raise HTTPException(
                status_code=404,
                detail=f"No stage data for '{crop}'. Check GET /prediction/supported-crops.",
            )

        crop_label    = crop
        current_label = next((s["stage_name"] for s in flat if s["is_current"]), None)
        translations: dict = {}
        if lang != "en":
            await _attach_knowledge_uids(crop, flat)
            translations = await _knowledge_svc.ensure_crop_translations(crop, lang)
            crop_label = _crop_local(crop, translations)
            cur = next((s for s in flat if s["is_current"]), None)
            if cur and translations.get(cur.get("knowledge_uid", "")):
                current_label = (
                    translations[cur["knowledge_uid"]].get("stage_name_local") or current_label
                )

        return StagesResponse(
            farm_id=farm_id,
            crop=crop_label,
            farm_type="unknown",
            current_sub_stage=current_label,
            days_since_sowing=(today - sowing_date).days,
            phases=_phase_groups(flat, translations),
        )

    # Attach knowledge_uid to each stage for translation lookup.
    # CSV stage names (from _clean_name) often differ from DB sub_stage_name, so we use
    # a two-tier lookup:
    #   1. Exact match on (stage_name, start_day, end_day)
    #   2. Fuzzy: match by (start_day, end_day) window, then pick the closest DB name
    all_en_rows = await CropKnowledgeRepository(engine).get_all_for_crop(crop)
    uid_map_exact = {
        (r["sub_stage_name"].lower(), r["start_day"], r["end_day"]): r["uid"]
        for r in all_en_rows
    }
    # Secondary index: (start_day, end_day) → list of (db_name_lower, uid)
    uid_map_window: dict[tuple[int, int], list[tuple[str, str]]] = {}
    for r in all_en_rows:
        key = (r["start_day"], r["end_day"])
        uid_map_window.setdefault(key, []).append((r["sub_stage_name"].lower(), r["uid"]))

    def _resolve_uid(stage_name: str, start_day: int, end_day: int) -> str:
        csv_name = stage_name.lower()
        # Tier 1: exact match
        exact = uid_map_exact.get((csv_name, start_day, end_day))
        if exact:
            return exact
        # Tier 2: same day-window, fuzzy name match (substring either direction)
        candidates = uid_map_window.get((start_day, end_day), [])
        for db_name, uid in candidates:
            if db_name in csv_name or csv_name in db_name:
                return uid
        # Tier 3: single candidate for this window — assume it's the same stage
        if len(candidates) == 1:
            return candidates[0][1]
        return ""

    for s in tl["stages"]:
        s["knowledge_uid"] = _resolve_uid(s["stage_name"], s["start_day"], s["end_day"])

    # Fetch translations if needed (generating them on demand when missing)
    translations: dict = {}
    if lang != "en":
        translations = await _knowledge_svc.ensure_crop_translations(crop, lang)

    current_sub_stage_label = tl["current_sub_stage"]
    if current_sub_stage_label and translations:
        for s in tl["stages"]:
            if s.get("stage_name", "").lower() == current_sub_stage_label.lower():
                uid = s.get("knowledge_uid", "")
                t = translations.get(uid, {})
                if t.get("stage_name_local"):
                    current_sub_stage_label = t["stage_name_local"]
                break

    return StagesResponse(
        farm_id=farm_id,
        crop=crop,
        farm_type="csv",
        current_sub_stage=current_sub_stage_label,
        days_since_sowing=tl["days_since_sowing"],
        phases=_phase_groups(tl["stages"], translations),
    )


# ── POST /prediction/preference/crop ─────────────────────────────────────────

@router.post("/preference/crop")
async def set_crop_preference(payload: CropPreferenceRequest):
    """Save the farmer's crop selection."""
    await _farm_repo.get_farm(payload.farm_id)
    await _farm_repo.update_farm_crop(payload.farm_id, payload.crop_name)
    return {"status": "ok", "farm_id": payload.farm_id, "crop": payload.crop_name}


# ── GET /prediction/preference/stage ─────────────────────────────────────────

@router.get("/preference/stage")
async def get_stage_options(
    crop_name:      Optional[str] = Query(default=None),
    stage_name:     Optional[str] = Query(default=None),
    sub_stage_name: Optional[str] = Query(default=None),
    lang:           str = Query(default="en"),
):
    """
    Returns stage entries for the stage-picker dropdown.
    All filters are optional — omit to get everything.
    """
    return await _knowledge_svc.get_stage_dropdown(
        crop_name=crop_name,
        stage_name=stage_name,
        sub_stage_name=sub_stage_name,
        lang=lang,
    )


# ── POST /prediction/preference/stage ────────────────────────────────────────

@router.post("/preference/stage")
async def set_stage_preference(payload: StagePreferenceRequest):
    """
    Set the farmer's sowing date directly.
    All stage flagging (completed / current / upcoming) is computed mathematically
    from this date + crop CSV day ranges — no satellite prediction involved.
    """
    await _farm_repo.get_farm(payload.farm_id)

    sowing_date = payload.sowing_date  # already a date, validated by Pydantic

    await _farm_repo.update_farm_sowing_date(payload.farm_id, sowing_date.isoformat())

    return {
        "status":       "ok",
        "user_id":      payload.user_id,
        "farm_id":      payload.farm_id,
        "sowing_date":  sowing_date.isoformat(),
    }


# ── POST /prediction/preference/language ─────────────────────────────────────

@router.post("/preference/language")
async def set_language_preference(payload: LanguagePreferenceRequest):
    """Save the farmer's preferred language."""
    await _farm_repo.get_farm(payload.farm_id)
    await _farm_repo.update_farm_language(payload.farm_id, payload.language_code)
    return {"status": "ok", "farm_id": payload.farm_id, "language": payload.language_code}


# ── GET /prediction/{farm_id}/pest ────────────────────────────────────────────

@router.get("/{farm_id}/pest", response_model=PestDashboard)
async def farm_pest(
    farm_id: str,
    stage: Optional[str] = Query(None),
    lang:  str = Query(default="en"),
):
    farm = await _farm_repo.get_farm(farm_id)
    crop = farm.get("crop")
    if not crop:
        raise HTTPException(status_code=422, detail="No crop set. Use POST /preference/crop first.")

    effective_lang = _effective_lang(farm, lang)

    if stage:
        row = await _knowledge_svc.get_by_stage_name(crop_name=crop, stage_name=stage)
        if not row:
            raise HTTPException(status_code=404, detail=f"No knowledge for stage '{stage}' ({crop}).")
        if effective_lang != "en":
            row = await _knowledge_svc.get_translation(row, effective_lang)
        return _to_pest_response(row, farm_id, crop, None, effective_lang)

    flat = await _resolve_flat_stages(farm)
    if not flat:
        raise HTTPException(
            status_code=422,
            detail="No sowing date set. Use POST /preference/stage with your sowing date first.",
        )

    current = _current_sub_stage(flat, growth_stage_hint=farm.get("growth_stage"))
    if not current:
        raise HTTPException(status_code=422, detail="Could not determine current sub-stage.")

    row = await _knowledge_svc.get_by_window(
        crop_name=crop, main_stage=current["main_stage"],
        sub_stage_name=current["stage_name"],
        start_day=current["start_day"], end_day=current["end_day"],
        language_code=effective_lang,
        all_stages=flat,
    )
    if effective_lang != "en":
        row = await _knowledge_svc.get_translation(row, effective_lang)
    return _to_pest_response(row, farm_id, crop, current, effective_lang)


# ── GET /prediction/{farm_id}/disease ─────────────────────────────────────────

@router.get("/{farm_id}/disease", response_model=DiseaseDashboard)
async def farm_disease(
    farm_id: str,
    stage: Optional[str] = Query(None),
    lang:  str = Query(default="en"),
):
    farm = await _farm_repo.get_farm(farm_id)
    crop = farm.get("crop")
    if not crop:
        raise HTTPException(status_code=422, detail="No crop set. Use POST /preference/crop first.")

    effective_lang = _effective_lang(farm, lang)

    if stage:
        row = await _knowledge_svc.get_by_stage_name(crop_name=crop, stage_name=stage)
        if not row:
            raise HTTPException(status_code=404, detail=f"No knowledge for stage '{stage}' ({crop}).")
        if effective_lang != "en":
            row = await _knowledge_svc.get_translation(row, effective_lang)
        return _to_disease_response(row, farm_id, crop, None, effective_lang)

    flat = await _resolve_flat_stages(farm)
    if not flat:
        raise HTTPException(
            status_code=422,
            detail="No sowing date set. Use POST /preference/stage with your sowing date first.",
        )

    current = _current_sub_stage(flat, growth_stage_hint=farm.get("growth_stage"))
    if not current:
        raise HTTPException(status_code=422, detail="Could not determine current sub-stage.")

    row = await _knowledge_svc.get_by_window(
        crop_name=crop, main_stage=current["main_stage"],
        sub_stage_name=current["stage_name"],
        start_day=current["start_day"], end_day=current["end_day"],
        language_code=effective_lang,
        all_stages=flat,
    )
    if effective_lang != "en":
        row = await _knowledge_svc.get_translation(row, effective_lang)
    return _to_disease_response(row, farm_id, crop, current, effective_lang)


# ── GET /prediction/{farm_id}/environment ─────────────────────────────────────

@router.get("/{farm_id}/environment", response_model=EnvironmentDashboard)
async def farm_environment(
    farm_id: str,
    stage:         Optional[str] = Query(None),
    knowledge_uid: Optional[str] = Query(None),
    lang:          str = Query(default="en"),
):
    farm = await _farm_repo.get_farm(farm_id)
    crop = farm.get("crop")
    if not crop:
        raise HTTPException(status_code=422, detail="No crop set. Use POST /preference/crop first.")

    effective_lang = _effective_lang(farm, lang)

    if knowledge_uid:
        row = await CropKnowledgeRepository(engine).get_by_uid(knowledge_uid)
        if not row:
            raise HTTPException(status_code=404, detail=f"No knowledge found for UID '{knowledge_uid}'.")
        env = await _knowledge_svc.get_env_conditions(
            crop_name=row.get("crop_name", crop), main_stage=row.get("main_stage", ""),
            sub_stage_name=row.get("sub_stage_name", ""),
            start_day=row.get("start_day", 0), end_day=row.get("end_day", 0),
        )
        return _to_env_response(env, row, farm_id, crop, None, effective_lang)

    if stage:
        row = await _knowledge_svc.get_by_stage_name(crop_name=crop, stage_name=stage)
        if not row:
            raise HTTPException(status_code=404, detail=f"No knowledge for stage '{stage}' ({crop}).")
        env = await _knowledge_svc.get_env_conditions(
            crop_name=crop, main_stage=row.get("main_stage", ""),
            sub_stage_name=row.get("sub_stage_name", stage),
            start_day=row.get("start_day", 0), end_day=row.get("end_day", 0),
        )
        return _to_env_response(env, row, farm_id, crop, None, effective_lang)

    flat = await _resolve_flat_stages(farm)
    if not flat:
        raise HTTPException(
            status_code=422,
            detail="No sowing date set. Use POST /preference/stage with your sowing date first.",
        )

    current = _current_sub_stage(flat, growth_stage_hint=farm.get("growth_stage"))
    if not current:
        raise HTTPException(status_code=422, detail="Could not determine current sub-stage.")

    row = await _knowledge_svc.get_by_window(
        crop_name=crop, main_stage=current["main_stage"],
        sub_stage_name=current["stage_name"],
        start_day=current["start_day"], end_day=current["end_day"],
        language_code="en",
        all_stages=flat,
    )
    env = await _knowledge_svc.get_env_conditions(
        crop_name=crop, main_stage=current["main_stage"],
        sub_stage_name=current["stage_name"],
        start_day=current["start_day"], end_day=current["end_day"],
    )
    return _to_env_response(env, row, farm_id, crop, current, effective_lang)


# ── GET /prediction/supported-crops ──────────────────────────────────────────

@router.get("/supported-crops")
async def supported_crops(
    lang: str = Query(default="en")
):
    LANG_MAP = {
        "hi": "lan_hin", "kn": "lan_kan", "mr": "lan_mar",
        "te": "lan_tel", "ta": "lan_tam", "gu": "lan_guj",
        "ur": "lan_urd", "ml": "lan_mal", "bn": "lan_ban", "or": "lan_ori",
    }
    from sqlalchemy import text
    col = LANG_MAP.get(lang, "crop_name")
    async with engine.connect() as conn:
        if col != "crop_name":
            query = text(f"SELECT uid, crop_name, {col} FROM crops")
        else:
            query = text("SELECT uid, crop_name, NULL FROM crops")
        rows = (await conn.execute(query)).fetchall()

    return {
        "crops": [
            {
                "crop_id":      r[0],
                "crop_name":    r[2] if r[2] else r[1],
                "crop_name_en": r[1],
            }
            for r in rows
        ]
    }


# ── GET /prediction/crop-stages/{crop_name} ──────────────────────────────────

@router.get("/crop-stages/{crop_name}")
async def crop_stage_list(crop_name: str):
    """Return nested phases and sub-stages for a crop (used for stage-picker dropdowns)."""
    data = get_crop_stages(crop_name, settings.crop_dashboard_path)
    if not data:
        raise HTTPException(
            status_code=404,
            detail=f"No stage data found for crop '{crop_name}'. "
                   f"Check GET /prediction/supported-crops for valid names.",
        )
    return data
