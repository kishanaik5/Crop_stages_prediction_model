"""switch crop_stage_knowledge from JSONB to TEXT columns

Revision ID: b2c3d4e5f6a7
Revises: 41aa4424bbe0
Create Date: 2026-05-19
"""

from alembic import op
import sqlalchemy as sa

revision = "b2c3d4e5f6a7"
down_revision = "41aa4424bbe0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Drop the JSONB columns from the initial migration
    op.drop_column("crop_stage_knowledge", "pest_data")
    op.drop_column("crop_stage_knowledge", "disease_data")

    # Add flat TEXT columns matching the CSV / LLM output format
    op.add_column("crop_stage_knowledge", sa.Column("susceptible_pests",    sa.Text, nullable=True))
    op.add_column("crop_stage_knowledge", sa.Column("pest_risk_factors",    sa.Text, nullable=True))
    op.add_column("crop_stage_knowledge", sa.Column("pest_management",      sa.Text, nullable=True))
    op.add_column("crop_stage_knowledge", sa.Column("susceptible_diseases", sa.Text, nullable=True))
    op.add_column("crop_stage_knowledge", sa.Column("disease_risk_factors", sa.Text, nullable=True))
    op.add_column("crop_stage_knowledge", sa.Column("disease_management",   sa.Text, nullable=True))

    # idx_csk_crop_days already exists from the pre-migration DB state; skip.


def downgrade() -> None:
    from sqlalchemy.dialects.postgresql import JSONB


    op.drop_column("crop_stage_knowledge", "disease_management")
    op.drop_column("crop_stage_knowledge", "disease_risk_factors")
    op.drop_column("crop_stage_knowledge", "susceptible_diseases")
    op.drop_column("crop_stage_knowledge", "pest_management")
    op.drop_column("crop_stage_knowledge", "pest_risk_factors")
    op.drop_column("crop_stage_knowledge", "susceptible_pests")

    op.add_column("crop_stage_knowledge", sa.Column("pest_data",    JSONB, nullable=True))
    op.add_column("crop_stage_knowledge", sa.Column("disease_data", JSONB, nullable=True))
