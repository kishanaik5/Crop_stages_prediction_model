"""
Season Advisor Router
======================
GET /api/v1/season-advisor

Query Parameters
----------------
lat   : float  – Latitude of the location.
long  : float  – Longitude of the location.
date  : str    – (optional) ISO date string, e.g. "2026-06-29". Reserved for future use.

Response
--------
200  SeasonAdvisorResponse  – Full season advice JSON for the resolved pincode.
404  Not Found              – Coordinates resolved to a pincode with no data in our dataset.
422  Unprocessable Entity   – Geocoding failed (Google Maps could not resolve the location).
"""

import logging
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from config import get_engine, get_settings
from managers.seasonAdvisorManager import CropImageManager, SeasonAdvisorPincodeManager
from models.seasonAdvisorModels import SeasonAdvisorResponse
from services.geocoder import get_pincode_from_lat_long
from services.seasonAdvisorService import build_season_advisor_response

logger   = logging.getLogger(__name__)
settings = get_settings()
engine   = get_engine(settings.db_schema)

_pincode_manager = SeasonAdvisorPincodeManager(engine)
_image_manager   = CropImageManager(engine)

router = APIRouter(prefix="/season-advisor", tags=["Season Advisor"])


@router.get("", response_model=SeasonAdvisorResponse, summary="Get season crop advice for a location")
async def get_season_advisor(
    lat:  float           = Query(..., description="Latitude of the field / location"),
    long: float           = Query(..., description="Longitude of the field / location"),
    lang: str             = Query(default="en", description="Language code for the response (e.g. en, hi, kn). Defaults to English."),
    date: Optional[str]   = Query(None, description="Optional ISO date (YYYY-MM-DD). Reserved for future seasonal filters."),
):
    """
    Accepts a GPS coordinate (**lat**, **long**) and returns a rich Season Advisor
    payload that tells the farmer:

    * Overall **water availability** status (Good / Moderate / Poor) based on
      the nearest reservoir level and monsoon forecast for the resolved pincode.
    * **Crops to grow** – ordered highest to lowest water need.
    * **Crops to avoid** – water-intensive crops not suitable this season.
    * **Key Insights** – expandable cards explaining the water situation.

    The endpoint resolves the coordinates to an Indian postal code via the
    Google Maps Geocoding API and looks up the pre-computed 2026 season data
    for that pincode.

    **Raises 404** if the resolved pincode is not present in the 2026 dataset
    (i.e., the area has no season data loaded yet).
    """
    # ── Step 1: Reverse-geocode lat/long → pincode + location name ────────
    logger.info("SeasonAdvisor: geocoding lat=%.6f long=%.6f", lat, long)
    pincode, location = await get_pincode_from_lat_long(lat, long)

    if not pincode:
        raise HTTPException(
            status_code=422,
            detail=(
                "Unable to resolve the provided coordinates to an Indian pincode. "
                "Please verify the latitude and longitude values."
            ),
        )

    logger.info("SeasonAdvisor: resolved pincode=%s location=%s", pincode, location)

    # ── Step 2: Look up the pre-computed data for this pincode in the DB ──
    response = await build_season_advisor_response(
        pincode=pincode,
        location=location or "Unknown Location",
        lang=lang,
        pincode_manager=_pincode_manager,
        image_manager=_image_manager,
    )

    if response is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"No season advisor data found for pincode {pincode}. "
                "This area may not be covered in the current 2026 dataset. "
                "Please try a nearby location or contact support."
            ),
        )

    return response
