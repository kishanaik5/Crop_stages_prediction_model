import asyncio
from datetime import date, datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from config import get_engine, get_settings
from managers.cropKnowledgeRepository import CropKnowledgeRepository
from managers.farmRepository import FarmRepository
from models.predictionModels import (
    ContributingFactor,
    DiseaseDashboard,
    ManagementPractices,
    PestDashboard,
    PhaseGroup,
    PredictionRequest,
    PredictionResponse,
    StageDetail,
    StagesResponse,
    SubStageEntry,
    SusceptibilityItem,
)
from services.cropKnowledgeService import CropKnowledgeService
from services.s3Service import S3FarmDataService
from utils.crop_recommendations import get_stage_timeline, list_supported_crops
from utils.knowledge_parser import row_to_disease, row_to_pest
from utils.vegetation_engine import VegetationIntelligenceEngine

settings = get_settings()
engine   = get_engine(settings.db_schema)
router   = APIRouter(prefix="/prediction")

_s3            = S3FarmDataService(base_url=settings.s3_base_url)
_farm_repo     = FarmRepository(engine)
_knowledge_svc = CropKnowledgeService(
    repo=CropKnowledgeRepository(engine),
    api_key=settings.gemini_api_key,
    model=settings.gemini_model,
)

_STAGE_ORDER = ["sowing", "emergence", "vegetative", "flowering", "grain_filling", "harvest_ready"]
_WINDOW_KEY  = {
    "sowing": "sowing", "emergence": "emergence", "vegetative": "vegetative",
    "flowering": "flowering", "grain_filling": "grain_fill", "harvest_ready": "harvest",
}


# ── helpers ───────────────────────────────────────────────────────────────────

def _sowing_date(stage_windows: dict | None) -> date | None:
    if not stage_windows:
        return None
    try:
        return date.fromisoformat(stage_windows["windows"]["sowing"]["start"])
    except (KeyError, TypeError, ValueError):
        return None


def _build_stages(current_stage: str, stage_windows: dict | None) -> list[StageDetail]:
    try:
        idx = _STAGE_ORDER.index(current_stage)
    except ValueError:
        idx = -1
    windows = (stage_windows or {}).get("windows", {})
    return [
        StageDetail(
            flag=1 if i < idx else 0,
            stage_name=name,
            stage_start=windows.get(_WINDOW_KEY.get(name, name), {}).get("start"),
            stage_end=windows.get(_WINDOW_KEY.get(name, name), {}).get("end"),
        )
        for i, name in enumerate(_STAGE_ORDER)
    ]


def _phase_groups(flat: list[dict]) -> list[PhaseGroup]:
    seen: dict[str, list] = {}
    for s in flat:
        seen.setdefault(s["main_stage"], []).append(s)
    total = len(seen)
    return [
        PhaseGroup(
            phase_name=phase,
            phase_number=i,
            total_phases=total,
            sub_stages=[
                SubStageEntry(
                    stage_name=s["stage_name"],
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


def _to_pest_response(row: dict, farm_id: str, crop: str | None,
                       current: dict | None) -> PestDashboard:
    parsed = row_to_pest(row)
    mgmt   = parsed["management"]
    return PestDashboard(
        farm_id=farm_id,
        crop=crop,
        current_sub_stage=current["stage_name"] if current else row.get("sub_stage_name"),
        phase=current["main_stage"] if current else row.get("main_stage"),
        duration=f"{(current or row)['start_day']}-{(current or row)['end_day']} Days",
        knowledge_source=row.get("data_source"),
        pest_susceptibility=[SusceptibilityItem(**p) for p in parsed["susceptibility"]],
        contributing_factors=[ContributingFactor(**f) for f in parsed["contributing_factors"]],
        climatic_triggers=parsed["climatic_triggers"],
        management_practices=ManagementPractices(**mgmt) if any(mgmt.values()) else None,
    )


def _to_disease_response(row: dict, farm_id: str, crop: str | None,
                          current: dict | None) -> DiseaseDashboard:
    parsed = row_to_disease(row)
    mgmt   = parsed["management"]
    return DiseaseDashboard(
        farm_id=farm_id,
        crop=crop,
        current_sub_stage=current["stage_name"] if current else row.get("sub_stage_name"),
        phase=current["main_stage"] if current else row.get("main_stage"),
        duration=f"{(current or row)['start_day']}-{(current or row)['end_day']} Days",
        knowledge_source=row.get("data_source"),
        disease_susceptibility=[SusceptibilityItem(**d) for d in parsed["susceptibility"]],
        contributing_factors=[ContributingFactor(**f) for f in parsed["contributing_factors"]],
        climatic_triggers=parsed["climatic_triggers"],
        management_practices=ManagementPractices(**mgmt) if any(mgmt.values()) else None,
    )


async def _resolve(farm_id: str) -> tuple[str | None, str, dict | None, list[dict] | None]:
    """(crop, farm_type, stage_windows, flat_stages) from latest prediction job."""
    farm   = await _farm_repo.get_farm(farm_id)
    crop   = farm.get("crop")
    latest = await _farm_repo.get_latest_prediction_result(farm_id)
    if not latest:
        raise HTTPException(
            status_code=422,
            detail="No analysis found for this farm. Call POST /prediction/analyze first.",
        )
    stage_windows = latest.get("stage_windows")
    flat_stages   = None
    if crop:
        tl = get_stage_timeline(
            crop_name=crop,
            sowing_date=_sowing_date(stage_windows),
            today=datetime.now(timezone.utc).date(),
            dashboard_path=settings.crop_dashboard_path,
        )
        flat_stages = tl["stages"] if tl else None
    return crop, latest.get("farm_type", "unknown"), stage_windows, flat_stages


def _current_sub_stage(flat: list[dict]) -> dict | None:
    return (
        next((s for s in flat if s["is_current"]), None)
        or next((s for s in flat if s["flag"] == 0), None)
    )


# ── POST /prediction/analyze ──────────────────────────────────────────────────

@router.post("/analyze", response_model=PredictionResponse)
async def analyze_farm(payload: PredictionRequest):
    """Run full pipeline: S3 → vegetation engine → persist. Call once per farm."""
    farm            = await _farm_repo.get_farm(payload.farm_id)
    user_uid        = farm["user_uid"]
    crop_name       = farm.get("crop")
    db_growth_stage = farm.get("growth_stage")

    s3_url = await _farm_repo.get_latest_s3_url(payload.farm_id) or \
              _s3.build_url(user_uid=user_uid, farm_id=payload.farm_id)

    job_uid = await _farm_repo.create_prediction_job(
        user_uid=user_uid, farm_id=payload.farm_id, s3_csv_url=s3_url,
    )

    try:
        df = await _s3.fetch_from_url(s3_url)
    except HTTPException:
        await _farm_repo.update_prediction_job(
            job_uid, "failed", {"error": f"Could not fetch CSV from {s3_url}"}
        )
        raise

    loop   = asyncio.get_event_loop()
    insight = engine_error = None
    try:
        veg = await loop.run_in_executor(None, lambda: VegetationIntelligenceEngine(df))
        insight = await loop.run_in_executor(None, veg.generate_insight)
    except ValueError as e:
        engine_error = str(e)
    except Exception as e:
        engine_error = f"Engine error: {e}"

    if insight and insight["current_stage"] != "no_crop_detected":
        current_stage = insight["current_stage"]
        farm_type     = insight["farm_type"]
        stage_windows = insight.get("stage_windows")
    else:
        current_stage = db_growth_stage or "no_crop_detected"
        farm_type     = "unknown"
        stage_windows = None
        engine_error  = engine_error or "No growth cycles detected"

    stages      = _build_stages(current_stage, stage_windows)
    analyzed_at = datetime.now(timezone.utc).isoformat()

    await _farm_repo.update_prediction_job(
        job_uid,
        "success" if not engine_error else "partial",
        {
            "farm_type": farm_type, "current_stage": current_stage,
            "stages": [s.model_dump() for s in stages],
            "stage_windows": stage_windows,
            "multi_cycle_predictions": insight.get("multi_cycle_predictions") if insight else None,
            "missing_years": insight.get("missing_years", []) if insight else [],
            "fallback_used": engine_error is not None,
            "engine_note": engine_error, "analyzed_at": analyzed_at,
        },
    )

    return PredictionResponse(
        user_id=payload.user_id, farm_id=payload.farm_id, crop=crop_name,
        farm_type=farm_type, current_stage=current_stage, stages=stages,
        prediction_job_id=job_uid, analyzed_at=analyzed_at,
    )


# ── GET /prediction/{farm_id}/stages ─────────────────────────────────────────

@router.get("/{farm_id}/stages", response_model=StagesResponse)
async def farm_stages(farm_id: str):
    """Full sub-stage timeline grouped by phase."""
    crop, farm_type, stage_windows, flat = await _resolve(farm_id)
    if not flat:
        return StagesResponse(farm_id=farm_id, crop=crop, farm_type=farm_type, phases=[])

    tl = get_stage_timeline(
        crop_name=crop, sowing_date=_sowing_date(stage_windows),
        today=datetime.now(timezone.utc).date(),
        dashboard_path=settings.crop_dashboard_path,
    )
    return StagesResponse(
        farm_id=farm_id, crop=crop, farm_type=farm_type,
        current_sub_stage=tl["current_sub_stage"] if tl else None,
        days_since_sowing=tl["days_since_sowing"] if tl else None,
        phases=_phase_groups(flat),
    )


# ── GET /prediction/{farm_id}/pest ────────────────────────────────────────────

@router.get("/{farm_id}/pest", response_model=PestDashboard)
async def farm_pest(
    farm_id: str,
    stage: Optional[str] = Query(None, description="Sub-stage name (e.g. 'Tillering'). Defaults to current stage."),
):
    """
    Pest dashboard for the current sub-stage.
    Pass ?stage=<name> to query any specific sub-stage directly.
    """
    crop, _, _, flat = await _resolve(farm_id)
    if not crop:
        raise HTTPException(status_code=422, detail="No crop set for this farm.")

    if stage:
        row = await _knowledge_svc.get_by_stage_name(crop_name=crop, stage_name=stage)
        if not row:
            raise HTTPException(status_code=404, detail=f"No knowledge found for stage '{stage}' ({crop}).")
        return _to_pest_response(row, farm_id, crop, None)

    if not flat:
        raise HTTPException(status_code=422, detail="No stage data available. Run /analyze first.")

    current = _current_sub_stage(flat)
    if not current:
        raise HTTPException(status_code=422, detail="Could not determine current sub-stage.")

    row = await _knowledge_svc.get_by_window(
        crop_name=crop, main_stage=current["main_stage"],
        sub_stage_name=current["stage_name"],
        start_day=current["start_day"], end_day=current["end_day"],
    )
    return _to_pest_response(row, farm_id, crop, current)


# ── GET /prediction/{farm_id}/disease ────────────────────────────────────────

@router.get("/{farm_id}/disease", response_model=DiseaseDashboard)
async def farm_disease(
    farm_id: str,
    stage: Optional[str] = Query(None, description="Sub-stage name (e.g. 'Tillering'). Defaults to current stage."),
):
    """
    Disease dashboard for the current sub-stage.
    Pass ?stage=<name> to query any specific sub-stage directly.
    """
    crop, _, _, flat = await _resolve(farm_id)
    if not crop:
        raise HTTPException(status_code=422, detail="No crop set for this farm.")

    if stage:
        row = await _knowledge_svc.get_by_stage_name(crop_name=crop, stage_name=stage)
        if not row:
            raise HTTPException(status_code=404, detail=f"No knowledge found for stage '{stage}' ({crop}).")
        return _to_disease_response(row, farm_id, crop, None)

    if not flat:
        raise HTTPException(status_code=422, detail="No stage data available. Run /analyze first.")

    current = _current_sub_stage(flat)
    if not current:
        raise HTTPException(status_code=422, detail="Could not determine current sub-stage.")

    row = await _knowledge_svc.get_by_window(
        crop_name=crop, main_stage=current["main_stage"],
        sub_stage_name=current["stage_name"],
        start_day=current["start_day"], end_day=current["end_day"],
    )
    return _to_disease_response(row, farm_id, crop, current)


# ── GET /prediction/supported-crops ──────────────────────────────────────────

@router.get("/supported-crops")
async def supported_crops():
    return {"crops": list_supported_crops(settings.crop_dashboard_path)}
