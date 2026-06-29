import sqlalchemy as db

from SharedBackend.managers import BaseSchema, GenericManager


class SeasonAdvisorPincodeSchema(BaseSchema):
    """
    One row per Indian pincode, holding the pre-computed 2026 season water
    outlook and crop recommendations.

    Crop lists and the "What This Means" insight pairs are stored as raw text
    exactly as authored in the source spreadsheet.  Parsing into the API
    response shape (crop name + water need, title/detail pairs) happens at the
    service layer so the on-the-wire response is unchanged from the original
    file-backed implementation.
    """
    __tablename__ = "season_advisor_pincode"

    pincode  = db.Column(db.String(6),   nullable=False, unique=True, index=True)
    district = db.Column(db.String(100), nullable=True)

    # ── water outlook header ────────────────────────────────────────────────
    water_outlook_tag     = db.Column(db.String(100), nullable=True)
    water_outlook_subtext = db.Column(db.Text,        nullable=True)

    # ── water metrics strip ─────────────────────────────────────────────────
    reservoir_level_current      = db.Column(db.String(50),  nullable=True)
    monsoon_forecast_vs_last_year = db.Column(db.String(50), nullable=True)
    monsoon_forecast_subtext     = db.Column(db.String(100), nullable=True)
    water_risk                   = db.Column(db.String(50),  nullable=True)
    water_risk_subtext           = db.Column(db.String(255), nullable=True)

    # ── crop recommendation lists (raw "Name (NNNmm), ..." strings) ─────────
    crops_to_grow  = db.Column(db.Text, nullable=True)
    crops_to_avoid = db.Column(db.Text, nullable=True)

    # ── "What This Means" insight cards ( ";"-separated, zipped pairwise) ────
    what_this_means_titles  = db.Column(db.Text, nullable=True)
    what_this_means_details = db.Column(db.Text, nullable=True)


class SeasonAdvisorPincodeManager(GenericManager[SeasonAdvisorPincodeSchema]):
    pass


class CropImageSchema(BaseSchema):
    """Crop name → image URL, used to decorate the crop cards in the response."""
    __tablename__ = "crop_image"

    crop_name = db.Column(db.String(150), nullable=False, unique=True, index=True)
    image_url = db.Column(db.Text,        nullable=False)


class CropImageManager(GenericManager[CropImageSchema]):
    pass


__all__ = [
    "SeasonAdvisorPincodeSchema",
    "SeasonAdvisorPincodeManager",
    "CropImageSchema",
    "CropImageManager",
]
