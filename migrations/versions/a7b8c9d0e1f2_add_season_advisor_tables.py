"""add season advisor tables (+ seed from bundled assets)

Creates:
  * season_advisor_pincode  – one row per pincode (2026 water outlook + crops)
  * crop_image              – crop name → image URL

The tables are seeded in the same upgrade by reading the spreadsheet / CSV
bundled under app/assets/season_advisor.  Running `alembic upgrade head` on
any environment therefore both creates the schema and loads the data, so the
season-advisor endpoint no longer reads files at request time and the data can
be refreshed via a follow-up migration without a redeploy.

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-06-29
"""

import re
import uuid
from pathlib import Path

import pandas as pd
from alembic import op
import sqlalchemy as sa

revision = "a7b8c9d0e1f2"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


# migrations/versions/<this> → parents[2] == repo root
_ASSETS = Path(__file__).resolve().parents[2] / "app" / "assets" / "season_advisor"
_XLSX = _ASSETS / "Crop_Recommendation_AllPincodes_2026 (1).xlsx"
_CSV = _ASSETS / "my_crops_user_preferences_202606291509.csv"

# Spreadsheet column (normalised) → table column
_PINCODE_COL_MAP = {
    "Pincode": "pincode",
    "District": "district",
    "Water Outlook Tag": "water_outlook_tag",
    "Water Outlook Subtext": "water_outlook_subtext",
    "Reservoir Level (current)": "reservoir_level_current",
    "Monsoon Forecast (vs last year)": "monsoon_forecast_vs_last_year",
    "Monsoon Forecast Subtext": "monsoon_forecast_subtext",
    "Water Risk": "water_risk",
    "Water Risk Subtext": "water_risk_subtext",
    "CROPS TO GROW (highest water need first)": "crops_to_grow",
    "CROPS TO AVOID": "crops_to_avoid",
    "What This Means - Titles": "what_this_means_titles",
    "What This Means - Details": "what_this_means_details",
}


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", str(name).strip())


def _clean(value):
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none"):
        return None
    return text


def _pincode_rows() -> list[dict]:
    df = pd.read_excel(_XLSX, dtype={"Pincode": str})
    df.columns = [_norm(c) for c in df.columns]
    rows = []
    for _, row in df.iterrows():
        pincode = _clean(row.get("Pincode"))
        if not pincode:
            continue
        record = {"uid": f"season_advisor_pincode_{uuid.uuid4()}"}
        for src, dest in _PINCODE_COL_MAP.items():
            record[dest] = _clean(row.get(src))
        record["pincode"] = pincode
        rows.append(record)
    return rows


def _crop_image_rows() -> list[dict]:
    df = pd.read_csv(_CSV, dtype=str)
    rows, seen = [], set()
    for _, row in df.iterrows():
        name = _clean(row.get("crop_name"))
        url = _clean(row.get("image_url"))
        if not name or not url:
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        rows.append({
            "uid": f"crop_image_{uuid.uuid4()}",
            "crop_name": name,
            "image_url": url,
        })
    return rows


def upgrade() -> None:
    pincode_table = op.create_table(
        "season_advisor_pincode",
        sa.Column("uid", sa.String(), nullable=False, primary_key=True),
        sa.Column("pincode", sa.String(6), nullable=False),
        sa.Column("district", sa.String(100), nullable=True),
        sa.Column("water_outlook_tag", sa.String(100), nullable=True),
        sa.Column("water_outlook_subtext", sa.Text(), nullable=True),
        sa.Column("reservoir_level_current", sa.String(50), nullable=True),
        sa.Column("monsoon_forecast_vs_last_year", sa.String(50), nullable=True),
        sa.Column("monsoon_forecast_subtext", sa.String(100), nullable=True),
        sa.Column("water_risk", sa.String(50), nullable=True),
        sa.Column("water_risk_subtext", sa.String(255), nullable=True),
        sa.Column("crops_to_grow", sa.Text(), nullable=True),
        sa.Column("crops_to_avoid", sa.Text(), nullable=True),
        sa.Column("what_this_means_titles", sa.Text(), nullable=True),
        sa.Column("what_this_means_details", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), onupdate=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("pincode", name="uq_season_advisor_pincode"),
    )
    op.create_index("idx_season_advisor_pincode", "season_advisor_pincode", ["pincode"])

    crop_image_table = op.create_table(
        "crop_image",
        sa.Column("uid", sa.String(), nullable=False, primary_key=True),
        sa.Column("crop_name", sa.String(150), nullable=False),
        sa.Column("image_url", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), onupdate=sa.func.now()),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("crop_name", name="uq_crop_image_name"),
    )
    op.create_index("idx_crop_image_name", "crop_image", ["crop_name"])

    # ── seed from the bundled asset files ───────────────────────────────────
    pincode_rows = _pincode_rows()
    if pincode_rows:
        op.bulk_insert(pincode_table, pincode_rows)

    crop_rows = _crop_image_rows()
    if crop_rows:
        op.bulk_insert(crop_image_table, crop_rows)


def downgrade() -> None:
    op.drop_index("idx_crop_image_name", table_name="crop_image")
    op.drop_table("crop_image")
    op.drop_index("idx_season_advisor_pincode", table_name="season_advisor_pincode")
    op.drop_table("season_advisor_pincode")
