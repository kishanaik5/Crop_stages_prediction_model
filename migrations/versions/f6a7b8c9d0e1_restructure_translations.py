"""restructure crop stage translations to mirror english

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-05-25
"""

from alembic import op

revision = "f6a7b8c9d0e1"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None

def upgrade() -> None:
    # Drop old columns (ignore if missing)
    op.execute("ALTER TABLE crop_stage_translations DROP COLUMN IF EXISTS pest_data_local")
    op.execute("ALTER TABLE crop_stage_translations DROP COLUMN IF EXISTS disease_data_local")
    op.execute("ALTER TABLE crop_stage_translations DROP COLUMN IF EXISTS env_data_local")

    # Add new granular columns
    op.execute("ALTER TABLE crop_stage_translations ADD COLUMN IF NOT EXISTS susceptible_pests TEXT")
    op.execute("ALTER TABLE crop_stage_translations ADD COLUMN IF NOT EXISTS pest_risk_factors TEXT")
    op.execute("ALTER TABLE crop_stage_translations ADD COLUMN IF NOT EXISTS pest_management TEXT")
    op.execute("ALTER TABLE crop_stage_translations ADD COLUMN IF NOT EXISTS susceptible_diseases TEXT")
    op.execute("ALTER TABLE crop_stage_translations ADD COLUMN IF NOT EXISTS disease_risk_factors TEXT")
    op.execute("ALTER TABLE crop_stage_translations ADD COLUMN IF NOT EXISTS disease_management TEXT")

def downgrade() -> None:
    pass
