from typing import Optional
from pydantic import BaseModel


class PredictionRequest(BaseModel):
    user_id: str
    farm_id: str
    years: int = 3      # years of AgroMonitoring data to fetch (1–10)
    language: Optional[str] = None  # e.g. "hi", "gu", "ta" — saved to farm preferred_language


class JobStartResponse(BaseModel):
    uid: str
    farm_id: str
    user_id: str
    status: str         # always "processing" on first return


class CropPreferenceRequest(BaseModel):
    farm_id: str
    crop_name: str


class StagePreferenceRequest(BaseModel):
    user_id: str
    farm_id: str
    knowledge_uid: str  # uid from crop_stage_knowledge (e.g. csk_...)
    day_in_stage: int   # which day within that sub-stage the farmer is currently on


class LanguagePreferenceRequest(BaseModel):
    farm_id: str
    language_code: str  # e.g. "hi", "gu", "ta", "te", "kn", "mr", "pa", "bn", "ml", "or", "en"


# ── /analyze response ─────────────────────────────────────────────────────────

class StageDetail(BaseModel):
    flag: int
    stage_name: str
    stage_start: Optional[str] = None
    stage_end: Optional[str] = None


class PredictionResponse(BaseModel):
    user_id: str
    farm_id: str
    crop: Optional[str] = None
    farm_type: str
    current_stage: str
    stages: list[StageDetail]
    prediction_job_id: Optional[str] = None
    analyzed_at: str


# ── /stages response ──────────────────────────────────────────────────────────

class SubStageEntry(BaseModel):
    stage_name: str
    status: str                         # "completed" | "current" | "upcoming"
    flag: int
    is_current: bool
    start_day: int
    end_day: int
    stage_start: Optional[str] = None
    stage_end: Optional[str] = None


class PhaseGroup(BaseModel):
    phase_name: str
    phase_number: int
    total_phases: int
    sub_stages: list[SubStageEntry]


class StagesResponse(BaseModel):
    farm_id: str
    crop: Optional[str] = None
    farm_type: str
    current_sub_stage: Optional[str] = None
    days_since_sowing: Optional[int] = None
    phases: list[PhaseGroup]


# ── Pest / Disease shared building blocks ─────────────────────────────────────

class SusceptibilityItem(BaseModel):
    name: str
    severity: str                       # critical | high | moderate | low
    monitoring_note: str


class ContributingFactor(BaseModel):
    title: str
    description: str


class ManagementPractices(BaseModel):
    cultural_ecological: list[str]
    biological_mechanical: list[str]
    judicious_chemical: list[str]


# ── /pest response ────────────────────────────────────────────────────────────

class PestDashboard(BaseModel):
    farm_id: str
    crop: Optional[str] = None
    current_sub_stage: Optional[str] = None
    phase: Optional[str] = None
    duration: Optional[str] = None      # e.g. "35-45 Days"
    knowledge_source: Optional[str] = None
    pest_susceptibility: list[SusceptibilityItem] = []
    contributing_factors: list[ContributingFactor] = []
    climatic_triggers: Optional[str] = None
    management_practices: Optional[ManagementPractices] = None
    language: Optional[str] = None
    localized_content: Optional[str] = None


# ── /disease response ─────────────────────────────────────────────────────────

class DiseaseDashboard(BaseModel):
    farm_id: str
    crop: Optional[str] = None
    current_sub_stage: Optional[str] = None
    phase: Optional[str] = None
    duration: Optional[str] = None
    knowledge_source: Optional[str] = None
    disease_susceptibility: list[SusceptibilityItem] = []
    contributing_factors: list[ContributingFactor] = []
    climatic_triggers: Optional[str] = None
    management_practices: Optional[ManagementPractices] = None
    language: Optional[str] = None
    localized_content: Optional[str] = None


# ── /environment response ─────────────────────────────────────────────────────

class EnvConditions(BaseModel):
    irrigation_mm: Optional[str] = None
    temp_min_c: Optional[str] = None
    temp_max_c: Optional[str] = None
    optimal_temp_c: Optional[str] = None
    avg_yield_kg_ha: Optional[str] = None
    soil_moisture_pct: Optional[str] = None
    rel_humidity_pct: Optional[str] = None
    uv_index: Optional[str] = None
    soil_temp_c: Optional[str] = None
    photoperiod: Optional[str] = None
    harvest_index_pct: Optional[str] = None


class EnvironmentDashboard(BaseModel):
    farm_id: str
    crop: Optional[str] = None
    current_sub_stage: Optional[str] = None
    phase: Optional[str] = None
    duration: Optional[str] = None
    knowledge_source: Optional[str] = None
    env_conditions: EnvConditions = EnvConditions()
    language: Optional[str] = None
    localized_content: Optional[str] = None


__all__ = [
    "PredictionRequest",
    "JobStartResponse",
    "CropPreferenceRequest",
    "StagePreferenceRequest",
    "LanguagePreferenceRequest",
    "StageDetail",
    "PredictionResponse",
    "SubStageEntry",
    "PhaseGroup",
    "StagesResponse",
    "SusceptibilityItem",
    "ContributingFactor",
    "ManagementPractices",
    "PestDashboard",
    "DiseaseDashboard",
    "EnvConditions",
    "EnvironmentDashboard",
]
