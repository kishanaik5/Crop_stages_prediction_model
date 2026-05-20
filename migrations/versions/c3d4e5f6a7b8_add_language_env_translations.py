"""add preferred_language, sowing_date, env_conditions, crop_stage_translations

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-05-20
"""

from alembic import op
import sqlalchemy as sa

revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Use raw SQL with IF NOT EXISTS to be idempotent
    op.execute("ALTER TABLE farms ADD COLUMN IF NOT EXISTS preferred_language VARCHAR(10)")
    op.execute("ALTER TABLE farms ADD COLUMN IF NOT EXISTS sowing_date DATE")

    op.execute(
        "ALTER TABLE crop_stage_knowledge ADD COLUMN IF NOT EXISTS env_conditions TEXT"
    )

    op.execute("""
        CREATE TABLE IF NOT EXISTS crop_stage_translations (
            uid              VARCHAR PRIMARY KEY,
            knowledge_uid    VARCHAR NOT NULL,
            language_code    VARCHAR(10) NOT NULL,
            data             TEXT NOT NULL,
            created_at       TIMESTAMP,
            updated_at       TIMESTAMP
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_cst_knowledge_lang
        ON crop_stage_translations (knowledge_uid, language_code)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_cst_knowledge_lang")
    op.execute("DROP TABLE IF EXISTS crop_stage_translations")
    op.execute("ALTER TABLE crop_stage_knowledge DROP COLUMN IF EXISTS env_conditions")
    op.execute("ALTER TABLE farms DROP COLUMN IF EXISTS sowing_date")
    op.execute("ALTER TABLE farms DROP COLUMN IF EXISTS preferred_language")
