"""
Season Advisor – Pydantic response models.

The endpoint  GET /api/v1/season-advisor?lat=...&long=...
returns a payload that drives the "Season Advisor" UI screen.
It carries three zones of information:
  1. Water Availability header  (status, metrics)
  2. Crop recommendation lists  (grow / avoid, each with image_url)
  3. Key Insights accordion     (title + detail pairs)
"""

from typing import Optional
from pydantic import BaseModel


# ── Crop card inside "What to grow?" / "What not to grow?" ──────────────────

class CropCard(BaseModel):
    crop_name: str
    water_need_mm: Optional[int] = None   # e.g. 300 from "Sweet Sorghum (300mm)"
    image_url: Optional[str] = None       # resolved from my_crops_user_preferences CSV


# ── Key Insight accordion entry ──────────────────────────────────────────────

class KeyInsight(BaseModel):
    title: str
    detail: str


# ── Water metrics strip ──────────────────────────────────────────────────────

class WaterMetrics(BaseModel):
    reservoir_level: str               # e.g. "50%" or "N/A (rainfed)"
    forecast: str                      # e.g. "Normal" / "Above Normal" / "Deficit"
    risk: str                          # e.g. "High" / "Medium" / "Low"
    risk_subtext: Optional[str] = None # e.g. "Critical - very limited water"


# ── Top-level Season Advisor response ────────────────────────────────────────

class SeasonAdvisorResponse(BaseModel):
    # Location info
    location: str                      # e.g. "Bengaluru, KA"
    pincode: str                       # resolved from lat/long via Google Maps

    # Water availability header block
    water_outlook_tag: str             # e.g. "Good Water Availability"
    water_outlook_subtext: str         # descriptive sentence
    water_metrics: WaterMetrics

    # Crop recommendation lists (top-3 shown in UI, full list in grow_all/avoid_all)
    crops_to_grow: list[CropCard]      # ordered highest→lowest water need (from xlsx)
    crops_to_avoid: list[CropCard]     # ordered highest→lowest water need (from xlsx)

    # Key Insights section
    key_insights: list[KeyInsight]


__all__ = [
    "CropCard",
    "KeyInsight",
    "WaterMetrics",
    "SeasonAdvisorResponse",
]
