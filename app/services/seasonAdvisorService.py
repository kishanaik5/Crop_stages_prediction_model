"""
Season Advisor Service
======================
DB-backed builder for the Season Advisor response.

Data lives in two tables (seeded by Alembic from the source spreadsheet/CSV):
  * season_advisor_pincode – one row per pincode (water outlook + crop lists)
  * crop_image             – crop name → image URL

The crop lists and "What This Means" insights are stored as raw text and parsed
here into the API response shape, so the on-the-wire response is identical to
the original file-backed implementation.

Crop list format example:
  "Sweet Sorghum (300mm), Horse Gram (200mm), Wheat (50mm)"
"""

import re
import logging
from typing import Optional

from managers.seasonAdvisorManager import (
    CropImageManager,
    SeasonAdvisorPincodeManager,
)
from models.seasonAdvisorModels import (
    CropCard,
    KeyInsight,
    SeasonAdvisorResponse,
    WaterMetrics,
)

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Parsing helpers
# ─────────────────────────────────────────────────────────────────────────────

# Regex: "Crop Name (NNNmm)" or "Crop Name" (no water need)
_CROP_RE = re.compile(r"^(.+?)(?:\s*\((\d+)mm\))?$")


def _parse_crop_list(raw: Optional[str]) -> list[tuple[str, Optional[int]]]:
    """
    Parse a comma-separated crop string like
      "Sweet Sorghum (300mm), Horse Gram (200mm), Wheat (50mm)"
    into a list of (crop_name, water_need_mm_or_None).
    """
    if not isinstance(raw, str) or not raw.strip():
        return []
    # Sentinel meaning "no crops in this list" (e.g. "None - all crops fit").
    # Treat as an empty list so the UI doesn't render a bogus crop card.
    if raw.strip().lower().startswith("none"):
        return []
    results = []
    for part in raw.split(","):
        part = part.strip()
        m = _CROP_RE.match(part)
        if not m:
            continue
        crop_name = m.group(1).strip()
        water_mm = int(m.group(2)) if m.group(2) else None
        results.append((crop_name, water_mm))
    return results


def _parse_insights(titles_raw: Optional[str], details_raw: Optional[str]) -> list[KeyInsight]:
    """Both fields use ";" as separator.  Zip them pairwise into KeyInsight objects."""
    if not isinstance(titles_raw, str) or not isinstance(details_raw, str):
        return []
    titles = [t.strip() for t in titles_raw.split(";") if t.strip()]
    details = [d.strip() for d in details_raw.split(";") if d.strip()]
    insights = [KeyInsight(title=t, detail=d) for t, d in zip(titles, details)]
    # If titles outnumber details, keep the extra titles with empty detail (graceful)
    for title in titles[len(insights):]:
        insights.append(KeyInsight(title=title, detail=""))
    return insights


def _image_url_for(crop_name: str, image_index: dict[str, str]) -> Optional[str]:
    """
    Case-insensitive lookup.  Falls back to a CDN pattern if not found in the
    index so the UI always gets something useful.
    """
    key = crop_name.lower().strip()
    if key in image_index:
        return image_index[key]

    # Partial match (handles "Sweet Sorghum" → "sorghum" etc.)
    for csv_name, url in image_index.items():
        if key in csv_name or csv_name in key:
            return url

    # Last-resort: construct a predictable CDN URL from the crop name slug
    slug = re.sub(r"[^a-z0-9]+", "_", key).strip("_")
    return f"https://cdn.kissansampurna.com/crops/{slug}.png"


def _clean(value: Optional[str], default: str = "") -> str:
    text = (value or "").strip()
    if not text or text.lower() in ("nan", "none"):
        return default
    return text


# ─────────────────────────────────────────────────────────────────────────────
# Public interface
# ─────────────────────────────────────────────────────────────────────────────

async def _load_image_index(image_manager: CropImageManager) -> dict[str, str]:
    """Build a {crop_name_lower: image_url} dict from the crop_image table."""
    records = await image_manager.fetch_all()
    return {
        row.crop_name.lower().strip(): row.image_url
        for row in records.items
        if row.crop_name and row.image_url
    }


async def build_season_advisor_response(
    pincode: str,
    location: str,
    *,
    lang: str = "en",
    pincode_manager: SeasonAdvisorPincodeManager,
    image_manager: CropImageManager,
) -> Optional[SeasonAdvisorResponse]:
    """
    Core builder.  Returns None if the pincode is not present in the DB.

    ``lang`` selects the response language (ISO code, default "en").  Only
    English data exists today, so non-English requests currently return the
    English content unchanged; translation will be wired in later.
    """
    pin = _clean(pincode)
    if not pin:
        logger.warning("SeasonAdvisorService: invalid pincode '%s'", pincode)
        return None

    matches = await pincode_manager.fetch_all(filters={"pincode": pin})
    if not matches.items:
        logger.info("SeasonAdvisorService: pincode %s not found in data", pin)
        return None
    row = matches.items[0]

    image_index = await _load_image_index(image_manager)

    # ── Water metrics ────────────────────────────────────────────────────────
    reservoir_level = _clean(row.reservoir_level_current, "N/A")

    forecast = _clean(row.monsoon_forecast_subtext)
    if not forecast:
        forecast = _clean(row.monsoon_forecast_vs_last_year, "N/A")

    risk_sub = _clean(row.water_risk_subtext)
    water_metrics = WaterMetrics(
        reservoir_level=reservoir_level,
        forecast=forecast,
        risk=_clean(row.water_risk, "Unknown"),
        risk_subtext=risk_sub or None,
    )

    # ── Crop lists ─────────────────────────────────────────────────────────
    crops_to_grow = [
        CropCard(crop_name=name, water_need_mm=mm, image_url=_image_url_for(name, image_index))
        for name, mm in _parse_crop_list(row.crops_to_grow)
    ]
    crops_to_avoid = [
        CropCard(crop_name=name, water_need_mm=mm, image_url=_image_url_for(name, image_index))
        for name, mm in _parse_crop_list(row.crops_to_avoid)
    ]

    # ── Key insights ─────────────────────────────────────────────────────────
    key_insights = _parse_insights(row.what_this_means_titles, row.what_this_means_details)

    return SeasonAdvisorResponse(
        location=location,
        pincode=pin,
        water_outlook_tag=_clean(row.water_outlook_tag),
        water_outlook_subtext=_clean(row.water_outlook_subtext),
        water_metrics=water_metrics,
        crops_to_grow=crops_to_grow,
        crops_to_avoid=crops_to_avoid,
        key_insights=key_insights,
    )
