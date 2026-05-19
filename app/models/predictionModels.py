from typing import Optional
from pydantic import BaseModel


class PredictionRequest(BaseModel):
    user_id: str
    farm_id: str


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


__all__ = [
    "PredictionRequest",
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
]
from pydantic import BaseModel
    
class PredictionRequest(BaseModel):
    user_uid: str
    farm_id: str
    n_years: int = 3


__all__ = ["PredictionRequest"]
