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
from utils.vegetation_engine import VegetationIntelligenceEngine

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
    """Resolve language: URL param > farm preference > 'en'."""
    return lang_param or farm.get("preferred_language") or "en"


def _parse_date(raw) -> date | None:
    """Parse a date from a Python date, plain ISO date string, or full ISO datetime string."""
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, date):
        return raw
    s = str(raw)
    # Strip time component if present: '2026-02-16T09:08:35.609Z' → '2026-02-16'
    if "T" in s:
        s = s.split("T")[0]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _sowing_from_windows(stage_windows: dict | None) -> date | None:
    if not stage_windows:
        return None
    try:
        return date.fromisoformat(stage_windows["windows"]["sowing"]["start"])
    except (KeyError, TypeError, ValueError):
        return None


def _phase_groups(flat: list[dict], translations: dict | None = None) -> list[PhaseGroup]:
    """
    Group flat sub-stages by phase.
    `translations` is an optional {knowledge_uid: {phase_name_local, stage_name_local}} map.
    """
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


def _current_sub_stage(flat: list[dict], growth_stage_hint: str | None = None) -> dict | None:
    # Prefer the stage today falls inside
    cur = next((s for s in flat if s["is_current"]), None)
    if cur:
        return cur
    # If farm.growth_stage is set (e.g. "sowing"), try to match it to a sub-stage
    if growth_stage_hint:
        hint = growth_stage_hint.lower().replace("_", " ").replace("-", " ")
        matched = next(
            (s for s in flat if hint in s["stage_name"].lower() or hint in s["main_stage"].lower()),
            None,
        )
        if matched:
            return matched
    # Fallback: first uncompleted stage (flag == 0)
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
    Build flat sub-stage list for a farm's crop. Priority:
      1. Local CSV stage timeline (sowing_date set when user verifies via POST /preference/stage)
      2. Gemini 1st-call: generate stage structure for any crop not in CSV
    Satellite data in prediction_jobs.result is unverified until confirmed by the user
    and is therefore NOT used here to drive knowledge generation.
    Returns None only if both CSV and Gemini fail.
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

    # ── 2. Gemini 1st call: generate stage structure for any crop ─────────────
    from services.llmService import generate_crop_stages_structure
    logger.info("_resolve_flat_stages | no CSV data — calling Gemini for stage structure | crop=%s", crop)
    gemini_stages = await generate_crop_stages_structure(
        crop_name=crop,
        api_key=settings.gemini_api_key,
        model=settings.gemini_model,
    )
    if not gemini_stages:
        return None

    flat = []
    for s in gemini_stages:
        d_start = s.get("start_day", 0)
        d_end   = s.get("end_day", 30)
        if sowing_date:
            stage_end_date = sowing_date + timedelta(days=d_end)
            flag = 1 if today > stage_end_date else 0
        else:
            flag = 0
        is_current = sowing_date is not None and (
            (sowing_date + timedelta(days=d_start)) <= today <= (sowing_date + timedelta(days=d_end))
        )
        flat.append({
            "flag": flag,
            "main_stage": s.get("main_stage", "Growth"),
            "stage_name": s.get("sub_stage_name", "Stage"),
            "start_day":  d_start,
            "end_day":    d_end,
            "stage_start": (sowing_date + timedelta(days=d_start)).isoformat() if sowing_date else None,
            "stage_end":   (sowing_date + timedelta(days=d_end)).isoformat()   if sowing_date else None,
            "is_current":  is_current,
            "pest_susceptibility": None, "pest_management": None,
            "disease_susceptibility": None, "disease_management": None,
        })

    if flat and not any(s["is_current"] for s in flat):
        flat[0]["is_current"] = True

    logger.info("_resolve_flat_stages | Gemini returned %d stages | crop=%s", len(flat), crop)
    return flat




# ── background data-fetch task ────────────────────────────────────────────────

async def _run_data_fetch(
    job_uid: str,
    user_uid: str,
    farm_id: str,
    polygon_id: str,
    years: int,
) -> None:
    try:
        from services.agromonitoringService import AgromonitoringService  # inside try — import errors are caught
        agro     = AgromonitoringService()
        end_ts   = int(datetime.now(timezone.utc).timestamp())
        start_ts = end_ts - years * 365 * 24 * 3600

        # ── Step 1: fetch satellite imagery ───────────────────────────────────
        logger.info("[job=%s] [1/5] Fetching satellite data | farm=%s polygon=%s years=%s",
                    job_uid, farm_id, polygon_id, years)
        records = await agro.get_satellite_imagery_with_stats(polygon_id, start_ts, end_ts)

        if not records:
            logger.warning("[job=%s] No satellite records returned for farm=%s — marking failed",
                           job_uid, farm_id)
            await _farm_repo.update_job_status(job_uid, "failed")
            return

        df = pd.DataFrame(records)
        if "cloud_coverage" in df.columns:
            df["cloud_coverage"] = pd.to_numeric(df["cloud_coverage"], errors="coerce").fillna(0)

        logger.info("[job=%s] [1/5] Satellite data fetched | %d image records | farm=%s",
                    job_uid, len(records), farm_id)

        # ── Step 2: upload CSV to S3 ──────────────────────────────────────────
        logger.info("[job=%s] [2/5] Uploading CSV to S3 | farm=%s", job_uid, farm_id)
        csv_str = df.to_csv(index=False)
        s3_url  = await _s3.upload_csv(csv_str, user_uid, farm_id)
        logger.info("[job=%s] [2/5] CSV uploaded to S3 | url=%s", job_uid, s3_url)

        # ── Step 3: run VegetationIntelligenceEngine ──────────────────────────
        logger.info("[job=%s] [3/5] VegetationIntelligenceEngine started | farm=%s", job_uid, farm_id)
        loop    = asyncio.get_event_loop()
        insight = None
        try:
            veg     = await loop.run_in_executor(None, lambda: VegetationIntelligenceEngine(df))
            insight = await loop.run_in_executor(None, veg.generate_insight)
            logger.info("[job=%s] [3/5] VIE complete | farm_type=%s current_stage=%s",
                        job_uid,
                        insight.get("farm_type", "unknown"),
                        insight.get("current_stage", "unknown"))
        except Exception as vie_exc:
            logger.warning("[job=%s] [3/5] VIE failed (non-fatal) | farm=%s | reason=%s",
                           job_uid, farm_id, vie_exc)

        stage_windows   = insight.get("stage_windows") if insight else None
        farm_type       = insight.get("farm_type", "unknown") if insight else "unknown"
        total_days      = 0
        sowing_date_str = None

        if stage_windows:
            windows = stage_windows.get("windows", {})
            try:
                sowing_start    = date.fromisoformat(windows["sowing"]["start"])
                harvest_end     = date.fromisoformat(windows["harvest"]["end"])
                total_days      = (harvest_end - sowing_start).days
                sowing_date_str = sowing_start.isoformat()
                logger.info("[job=%s] [3/5] Stage windows computed | sowing=%s harvest=%s total_days=%s",
                            job_uid, sowing_date_str, windows["harvest"]["end"], total_days)
            except (KeyError, TypeError, ValueError):
                logger.warning("[job=%s] [3/5] Could not extract sowing/harvest dates from stage_windows",
                               job_uid)

        # Always persist VIE-computed sowing_date — overwrites old system timestamps
        if sowing_date_str:
            await _farm_repo.update_farm_sowing_date(farm_id, sowing_date_str)
            logger.info("[job=%s] sowing_date=%s saved to farms | farm=%s",
                        job_uid, sowing_date_str, farm_id)

        # ── Step 4: stage info + crop knowledge ──────────────────────────────
        farm = await _farm_repo.get_farm(farm_id)
        crop = farm.get("crop")
        preferred_lang = farm.get("preferred_language") or "en"
        logger.info("[job=%s] [4/5] Computing stage info | farm=%s crop=%s sowing=%s lang=%s",
                    job_uid, farm_id, crop, sowing_date_str, preferred_lang)

        stage_name         = None
        sub_stage_name_val = None
        stage_number       = 1
        total_stage_number = 1
        current_day_at_run = 0
        stage_start_day    = 0
        stage_end_day      = 0
        pest_alert         = None
        disease_alert      = None

        sowing_date_obj = _parse_date(sowing_date_str or farm.get("sowing_date"))
        growth_stage_hint = farm.get("growth_stage")
        if crop:
            today_run = datetime.now(timezone.utc).date()
            current_day_at_run = max(0, (today_run - sowing_date_obj).days) if sowing_date_obj else 0
            tl = get_stage_timeline(crop, sowing_date_obj, today_run, settings.crop_dashboard_path)
            if tl:
                cur = _current_sub_stage(tl["stages"], growth_stage_hint=growth_stage_hint)
                if cur:
                    stage_name         = cur["main_stage"]
                    sub_stage_name_val = cur["stage_name"]
                    stage_start_day    = cur["start_day"]
                    stage_end_day      = cur["end_day"]

                    phases_info = get_crop_stages(crop, settings.crop_dashboard_path)
                    if phases_info:
                        phase_names        = [p["phase_name"] for p in phases_info["phases"]]
                        total_stage_number = len(phase_names)
                        try:
                            stage_number = phase_names.index(stage_name) + 1
                        except ValueError:
                            pass

                    try:
                        k_row = await _knowledge_svc.get_by_window(
                            crop_name=crop,
                            main_stage=stage_name,
                            sub_stage_name=sub_stage_name_val,
                            start_day=stage_start_day,
                            end_day=stage_end_day,
                            language_code=preferred_lang,
                        )
                        if k_row:
                            pest_alert    = k_row.get("susceptible_pests")
                            disease_alert = k_row.get("susceptible_diseases")
                            logger.info("[job=%s] [4/5] Crop knowledge added | stage=%s sub=%s | farm=%s",
                                        job_uid, stage_name, sub_stage_name_val, farm_id)
                    except Exception as k_exc:
                        logger.warning("[job=%s] [4/5] Knowledge lookup failed | reason=%s", job_uid, k_exc)

        # ── Step 5: save result ───────────────────────────────────────────────
        logger.info("[job=%s] [5/5] Saving result to prediction_jobs | farm=%s", job_uid, farm_id)
        result = {
            "total_days":        total_days,
            "current_day":       current_day_at_run,
            "stage_name":        stage_name,
            "stage_number":      stage_number,
            "total_stage_number": total_stage_number,
            "stage_susceptibility": {
                "pest_alert":    pest_alert,
                "disease_alert": disease_alert,
            },
            # internal fields kept for pipeline debugging
            "sowing_date":   sowing_date_str,
            "s3_csv_url":    s3_url,
            "farm_type":     farm_type,
            "stage_windows": stage_windows,
        }
        await _farm_repo.save_fetch_result(job_uid, s3_url, result)
        logger.info(
            "[job=%s] [5/5] Pipeline complete | farm=%s | crop=%s | "
            "total_days=%s current_day=%s stage=%s | s3=%s",
            job_uid, farm_id, crop, total_days, current_day_at_run, stage_name, s3_url,
        )

    except Exception as exc:
        logger.error("[job=%s] Pipeline failed | farm=%s | error=%s",
                     job_uid, farm_id, exc, exc_info=True)
        await _farm_repo.update_job_status(job_uid, "failed")


# ── POST /prediction/fetch-data ───────────────────────────────────────────────

@router.post("/fetch-data", response_model=JobStartResponse)
async def fetch_data(payload: PredictionRequest, background_tasks: BackgroundTasks):
    """
    Kick off satellite-data collection for a farm.
    Returns immediately with job_id; poll GET /jobs/{job_id} for completion.
    """
    farm       = await _farm_repo.get_farm(payload.farm_id)
    user_uid   = farm["user_uid"]
    polygon_id = farm.get("agromonitoring_id")

    if not polygon_id:
        raise HTTPException(
            status_code=422,
            detail="Farm has no AgroMonitoring polygon ID configured.",
        )

    if payload.language:
        await _farm_repo.update_farm_language(payload.farm_id, payload.language)

    job_uid = await _farm_repo.create_prediction_job(user_uid, payload.farm_id)
    background_tasks.add_task(
        _run_data_fetch, job_uid, user_uid, payload.farm_id, polygon_id, payload.years
    )

    return JobStartResponse(
        uid=job_uid,
        farm_id=payload.farm_id,
        user_id=payload.user_id,
        status="processing",
    )


# ── GET /prediction/jobs ──────────────────────────────────────────────────────

@router.get("/jobs")
async def get_job_status(
    background_tasks: BackgroundTasks,
    user_id: str = Query(..., description="User ID"),
    farm_id: str = Query(..., description="Farm ID"),
    lang:    str = Query(..., description="Language code: hi, gu, ta, te, kn, mr, pa, bn, ml, or, en"),
):
    """
    Poll the latest fetch-data job for a farm.
    - No job found  → auto-triggers fetch-data pipeline and returns processing
    - processing    → job is still running
    - failed        → retry with POST /fetch-data
    - success       → full stage + susceptibility snapshot
    """
    farm = await _farm_repo.get_farm(farm_id)
    effective_lang = _effective_lang(farm, lang)

    job = await _farm_repo.get_latest_job_with_result(farm_id)
    if not job:
        polygon_id = farm.get("agromonitoring_id")
        if not polygon_id:
            raise HTTPException(
                status_code=422,
                detail="No prediction data found and farm has no AgroMonitoring polygon — cannot auto-start fetch.",
            )
        user_uid = farm["user_uid"]
        if lang:
            await _farm_repo.update_farm_language(farm_id, lang)
        job_uid = await _farm_repo.create_prediction_job(user_uid, farm_id)
        background_tasks.add_task(
            _run_data_fetch, job_uid, user_uid, farm_id, polygon_id, 3
        )
        logger.info("GET /jobs | no job found — auto-started fetch | farm=%s job=%s", farm_id, job_uid)
        return {
            "uid":     job_uid,
            "farm_id": farm_id,
            "status":  "processing",
            "message": "No existing data found. Fetch started automatically — poll this endpoint again in a few minutes.",
        }

    status = job["status"]

    if status == "processing":
        # If stuck (no update after 30 min) fall back to the last successful job
        from datetime import timedelta
        created_at = job.get("created_at")
        is_stale = False
        if created_at:
            if not created_at.tzinfo:
                from datetime import timezone as _tz
                created_at = created_at.replace(tzinfo=_tz.utc)
            is_stale = (datetime.now(timezone.utc) - created_at) > timedelta(minutes=30)

        if is_stale:
            # Fall back to last successful job
            success_job = await _farm_repo.get_latest_completed_job(farm_id)
            if success_job:
                job = await _farm_repo.get_job(success_job["uid"])
                status = "success"
            else:
                return {
                    "uid": job["uid"], "farm_id": farm_id, "status": "failed",
                    "message": "Fetch timed out. Call POST /prediction/fetch-data to retry.",
                }
        else:
            return {"uid": job["uid"], "farm_id": farm_id, "status": "processing"}

    if status != "success":
        return {
            "uid":     job["uid"],
            "farm_id": farm_id,
            "status":  status,
            "message": "Data fetch failed. Call POST /prediction/fetch-data to retry.",
        }

    # ── success: build rich response ──────────────────────────────────────────
    result = job.get("result") or {}
    crop   = farm.get("crop")          # falls back to farms.crop column automatically
    today  = datetime.now(timezone.utc).date()

    logger.info("GET /jobs | farm=%s crop=%s job=%s", farm_id, crop, job["uid"])

    # total_days — new format has it directly; old format derives from stage_windows
    total_days = result.get("total_days", 0)
    if not total_days:
        try:
            windows    = result.get("stage_windows", {}).get("windows", {})
            sow_start  = date.fromisoformat(windows["sowing"]["start"])
            harv_end   = date.fromisoformat(windows["harvest"]["end"])
            total_days = (harv_end - sow_start).days
        except (KeyError, TypeError, ValueError):
            total_days = 0

    # current_day — always computed fresh from today so it stays accurate
    raw_sd = farm.get("sowing_date") or result.get("sowing_date")
    sowing_date = _parse_date(raw_sd)
    current_day = max(0, (today - sowing_date).days) if sowing_date else 0

    logger.info("GET /jobs | sowing_date=%s current_day=%s total_days=%s | farm=%s",
                sowing_date, current_day, total_days, farm_id)

    # stage info — read from stored result (new format) or compute live (old format)
    stage_name         = result.get("stage_name")
    stage_number       = result.get("stage_number", 1)
    total_stage_number = result.get("total_stage_number", 1)
    stored_suscept     = result.get("stage_susceptibility") or {}
    pest_alert         = stored_suscept.get("pest_alert")
    disease_alert      = stored_suscept.get("disease_alert")
    knowledge_row      = None

    if not stage_name and crop and sowing_date:
        # old result format — compute stage dynamically
        tl = get_stage_timeline(crop, sowing_date, today, settings.crop_dashboard_path)
        if tl:
            current = _current_sub_stage(tl["stages"])
            if current:
                stage_name = current["main_stage"]
                phases_info = get_crop_stages(crop, settings.crop_dashboard_path)
                if phases_info:
                    phase_names        = [p["phase_name"] for p in phases_info["phases"]]
                    total_stage_number = len(phase_names)
                    try:
                        stage_number = phase_names.index(stage_name) + 1
                    except ValueError:
                        stage_number = 1
                knowledge_row = await _knowledge_svc.get_by_window(
                    crop_name=crop,
                    main_stage=current["main_stage"],
                    sub_stage_name=current["stage_name"],
                    start_day=current["start_day"],
                    end_day=current["end_day"],
                    language_code=effective_lang,
                )
                pest_alert    = knowledge_row.get("susceptible_pests")    if knowledge_row else None
                disease_alert = knowledge_row.get("susceptible_diseases") if knowledge_row else None

    logger.info("GET /jobs | stage=%s stage_number=%s/%s | farm=%s",
                stage_name, stage_number, total_stage_number, farm_id)

    # translation — re-fetch knowledge row if lang != en (needs uid for cache lookup)
    if effective_lang != "en" and crop and sowing_date:
        if not knowledge_row:
            tl = get_stage_timeline(crop, sowing_date, today, settings.crop_dashboard_path)
            if tl:
                cur = _current_sub_stage(tl["stages"])
                if cur:
                    knowledge_row = await _knowledge_svc.get_by_window(
                        crop_name=crop,
                        main_stage=cur["main_stage"],
                        sub_stage_name=cur["stage_name"],
                        start_day=cur["start_day"],
                        end_day=cur["end_day"],
                        language_code=effective_lang,
                    )
        if knowledge_row:
            translated    = await _knowledge_svc.get_translation(knowledge_row, effective_lang)
            pest_alert    = translated.get("pest_data_local")    or pest_alert
            disease_alert = translated.get("disease_data_local") or disease_alert

    return {
        "uid":               job["uid"],
        "farm_id":           farm_id,
        "status":            "success",
        "total_days":        total_days,
        "current_day":       current_day,
        "stage_name":        stage_name,
        "stage_number":      stage_number,
        "total_stage_number": total_stage_number,
        "stage_susceptibility": {
            "pest_alert":    pest_alert,
            "disease_alert": disease_alert,
        },
        "language": effective_lang,
    }


# ── GET /prediction/{farm_id}/stages ─────────────────────────────────────────

@router.get("/{farm_id}/stages", response_model=StagesResponse)
async def farm_stages(
    farm_id: str,
    lang: str = Query(default="en", description="Language code, e.g. en, hi, kn"),
):
    """
    Run VegetationIntelligenceEngine on the farm's satellite CSV and return
    the full sub-stage timeline grouped by phase.
    Requires a completed fetch-data job.
    """
    farm = await _farm_repo.get_farm(farm_id)
    crop = farm.get("crop")

    job = await _farm_repo.get_latest_completed_job(farm_id)
    if not job:
        raise HTTPException(
            status_code=422,
            detail="No completed data-fetch job found. Call POST /prediction/fetch-data first.",
        )

    s3_url = job["s3_csv_url"]
    df     = await _s3.fetch_from_url(s3_url)

    loop = asyncio.get_event_loop()
    try:
        veg     = await loop.run_in_executor(None, lambda: VegetationIntelligenceEngine(df))
        insight = await loop.run_in_executor(None, veg.generate_insight)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"Engine error: {exc}")

    stage_windows = insight.get("stage_windows")
    farm_type     = insight.get("farm_type", "unknown")

    # Determine sowing date: manual farm override wins over VIE prediction
    raw_sd = farm.get("sowing_date")
    if raw_sd:
        sowing_date = _parse_date(raw_sd)
    else:
        sowing_date = _sowing_from_windows(stage_windows)
        if sowing_date:
            # Persist VIE-computed sowing_date so pest/disease/env endpoints are fast
            await _farm_repo.update_farm_sowing_date(farm_id, sowing_date.isoformat())

    today = datetime.now(timezone.utc).date()
    tl    = None
    if crop and sowing_date:
        tl = get_stage_timeline(
            crop_name=crop,
            sowing_date=sowing_date,
            today=today,
            dashboard_path=settings.crop_dashboard_path,
        )

    # ── Attach knowledge_uid to each flat stage for translation lookup ────────
    if tl:
        all_en_rows = await CropKnowledgeRepository(engine).get_all_for_crop(crop or "")
        uid_map = {
            (r["sub_stage_name"].lower(), r["start_day"], r["end_day"]): r["uid"]
            for r in all_en_rows
        }
        for s in tl["stages"]:
            s["knowledge_uid"] = uid_map.get(
                (s["stage_name"].lower(), s["start_day"], s["end_day"]), ""
            )

    # ── Fetch translations if language is not English ─────────────────────────
    translations: dict = {}
    if lang != "en" and crop and tl:
        translations = await CropKnowledgeRepository(engine).get_translations_for_crop(
            crop_name=crop, language_code=lang
        )
        logger.info("/stages | lang=%s crop=%s | %d translation rows fetched", lang, crop, len(translations))

    # ── Translate current_sub_stage label ─────────────────────────────────────
    current_sub_stage_label = tl["current_sub_stage"] if tl else None
    if current_sub_stage_label and translations and tl:
        # Find the stage row whose English name matches current_sub_stage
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
        farm_type=farm_type,
        current_sub_stage=current_sub_stage_label,
        days_since_sowing=tl["days_since_sowing"] if tl else None,
        phases=_phase_groups(tl["stages"], translations) if tl else [],
    )


# ── POST /prediction/preference/crop ─────────────────────────────────────────

@router.post("/preference/crop")
async def set_crop_preference(payload: CropPreferenceRequest):
    """Save the farmer's crop selection."""
    await _farm_repo.get_farm(payload.farm_id)  # 404 guard
    await _farm_repo.update_farm_crop(payload.farm_id, payload.crop_name)
    return {"status": "ok", "farm_id": payload.farm_id, "crop": payload.crop_name}


# ── GET /prediction/preference/stage ─────────────────────────────────────────

@router.get("/preference/stage")
async def get_stage_options(
    crop_name:      Optional[str] = Query(default=None),
    stage_name:     Optional[str] = Query(default=None),
    sub_stage_name: Optional[str] = Query(default=None),
    lang:           str = Query(default="en", description="Language code: hi, gu, ta, te, kn, mr, pa, bn, ml, or, en"),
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
    Manually set the current growth stage using a knowledge_uid from GET /preference/stage.
    Computes sowing_date = today - (start_day + day_in_stage) and saves to the farm.
    Also syncs and updates the latest prediction job's results so UI components are updated.
    """
    import json
    from sqlalchemy import text

    farm = await _farm_repo.get_farm(payload.farm_id)  # 404 guard

    stage_row = await CropKnowledgeRepository(engine).get_by_uid(payload.knowledge_uid)
    if not stage_row:
        raise HTTPException(
            status_code=404,
            detail=f"No stage found for knowledge_uid '{payload.knowledge_uid}'.",
        )

    today       = datetime.now(timezone.utc).date()
    sowing_date = today - timedelta(days=stage_row["start_day"] + payload.day_in_stage)
    await _farm_repo.update_farm_sowing_date(payload.farm_id, sowing_date.isoformat())

    # Update local farm dict representation to resolve new timeline correctly
    farm["sowing_date"] = sowing_date.isoformat()
    resolved_stages = await _resolve_flat_stages(farm)

    if resolved_stages:
        job = await _farm_repo.get_latest_job_with_result(payload.farm_id)
        if job and job.get("result"):
            result = job["result"]

            # Map to predicted stages list structure
            updated_stages = []
            for s in resolved_stages:
                updated_stages.append({
                    "flag": s["flag"],
                    "stage_name": s["stage_name"].lower().replace(" & ", "_").replace(" ", "_"),
                    "stage_start": s["stage_start"],
                    "stage_end": s["stage_end"]
                })

            current_stage_name = next(
                (s["stage_name"].lower().replace(" & ", "_").replace(" ", "_")
                 for s in resolved_stages if s.get("is_current")),
                "fallow"
            )

            # Rebuild windows dictionary
            windows = {}
            for s in resolved_stages:
                k = s["stage_name"].lower().replace(" & ", "_").replace(" ", "_")
                # map basic stages if matching standard key names, else use slug
                windows[k] = {
                    "start": s["stage_start"],
                    "end": s["stage_end"]
                }

            result["current_stage"] = current_stage_name
            result["stages"] = updated_stages
            result["stage_windows"] = {
                "season_year": today.year,
                "sowing": sowing_date.isoformat(),
                "windows": windows
            }

            # Persist updated VIE results to prediction_jobs table
            async with engine.begin() as conn:
                await conn.execute(
                    text("UPDATE prediction_jobs SET result = cast(:res AS json), updated_at = now() WHERE uid = :uid"),
                    {"res": json.dumps(result), "uid": job["uid"]}
                )

    return {
        "status":               "ok",
        "user_id":              payload.user_id,
        "farm_id":              payload.farm_id,
        "knowledge_uid":        payload.knowledge_uid,
        "crop_name":            stage_row["crop_name"],
        "crop_stage":           stage_row["main_stage"],
        "crop_substage":        stage_row["sub_stage_name"],
        "day_in_stage":         payload.day_in_stage,
        "computed_sowing_date": sowing_date.isoformat(),
    }



# ── POST /prediction/preference/language ─────────────────────────────────────

@router.post("/preference/language")
async def set_language_preference(payload: LanguagePreferenceRequest):
    """Save the farmer's preferred language for pest/disease/env responses."""
    await _farm_repo.get_farm(payload.farm_id)  # 404 guard
    await _farm_repo.update_farm_language(payload.farm_id, payload.language_code)
    return {"status": "ok", "farm_id": payload.farm_id, "language": payload.language_code}


# ── GET /prediction/{farm_id}/pest ────────────────────────────────────────────

@router.get("/{farm_id}/pest", response_model=PestDashboard)
async def farm_pest(
    farm_id: str,
    stage: Optional[str] = Query(None, description="Sub-stage name. Defaults to current stage."),
    lang:  str = Query(default="en", description="Language code: hi, gu, ta, te, kn, mr, pa, bn, ml, or, en"),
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
            status_code=404,
            detail=f"No stage data found for crop '{crop}'. Check GET /prediction/supported-crops.",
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
    stage: Optional[str] = Query(None, description="Sub-stage name. Defaults to current stage."),
    lang:  str = Query(default="en", description="Language code: hi, gu, ta, te, kn, mr, pa, bn, ml, or, en"),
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
            status_code=404,
            detail=f"No stage data found for crop '{crop}'. Check GET /prediction/supported-crops.",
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
    stage: Optional[str] = Query(None, description="Sub-stage name. Defaults to current stage."),
    knowledge_uid: Optional[str] = Query(None, description="Directly query via knowledge uid"),
    lang:  str = Query(default="en", description="Language code: hi, gu, ta, te, kn, mr, pa, bn, ml, or, en"),
):
    farm = await _farm_repo.get_farm(farm_id)
    crop = farm.get("crop")
    if not crop:
        raise HTTPException(status_code=422, detail="No crop set. Use POST /preference/crop first.")

    effective_lang = _effective_lang(farm, lang)

    if knowledge_uid:
        from managers.cropKnowledgeRepository import CropKnowledgeRepository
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
            status_code=404,
            detail=f"No stage data found for crop '{crop}'. Check GET /prediction/supported-crops.",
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
    lang: str = Query(default="en", description="Language code: hi, gu, ta, te, kn, mr, pa, bn, ml, or, en")
):
    from sqlalchemy import text
    
    LANG_MAP = {
        "hi": "lan_hin",
        "kn": "lan_kan",
        "mr": "lan_mar",
        "te": "lan_tel",
        "ta": "lan_tam",
        "gu": "lan_guj",
        "ur": "lan_urd",
        "ml": "lan_mal",
        "bn": "lan_ban",
        "or": "lan_ori"
    }
    
    col = LANG_MAP.get(lang, "crop_name")
    
    async with engine.connect() as conn:
        if col != "crop_name":
            query = text(f"SELECT uid, crop_name, {col} FROM crops")
        else:
            query = text("SELECT uid, crop_name, NULL FROM crops")
            
        rows = (await conn.execute(query)).fetchall()
        
    results = []
    for r in rows:
        crop_id = r[0]
        crop_name_en = r[1]
        trans_name = r[2]
        
        display_name = trans_name if trans_name else crop_name_en
        
        results.append({
            "crop_id": crop_id,
            "crop_name": display_name,
            "crop_name_en": crop_name_en
        })
        
    return {"crops": results}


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
