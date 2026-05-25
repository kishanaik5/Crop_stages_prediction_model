"""widen main_stage and sub_stage_name from VARCHAR(200) to TEXT

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-05-25
"""

from alembic import op

revision = "e5f6a7b8c9d0"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE crop_stage_knowledge ALTER COLUMN main_stage TYPE TEXT")
    op.execute("ALTER TABLE crop_stage_knowledge ALTER COLUMN sub_stage_name TYPE TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE crop_stage_knowledge ALTER COLUMN main_stage TYPE VARCHAR(200)")
    op.execute("ALTER TABLE crop_stage_knowledge ALTER COLUMN sub_stage_name TYPE VARCHAR(200)")
