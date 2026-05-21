"""stub for previously applied translation migration

This revision was applied directly via psql in a prior session.
The file was lost in a git merge conflict. This stub re-anchors the chain.

Revision ID: d4e5f6a7b8c9
Revises: b2c3d4e5f6a7
Create Date: 2026-05-20
"""

from alembic import op

revision = "d4e5f6a7b8c9"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE farms ADD COLUMN IF NOT EXISTS preferred_language VARCHAR(10)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS crop_stage_translations (
            uid                VARCHAR PRIMARY KEY,
            knowledge_uid      VARCHAR NOT NULL,
            language_code      VARCHAR(10) NOT NULL,
            crop_name_local    TEXT,
            phase_name_local   TEXT,
            stage_name_local   TEXT,
            pest_data_local    TEXT,
            disease_data_local TEXT,
            env_data_local     TEXT,
            created_at         TIMESTAMP
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_cst_knowledge_lang
        ON crop_stage_translations (knowledge_uid, language_code)
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS idx_cst_knowledge_lang")
    op.execute("DROP TABLE IF EXISTS crop_stage_translations")
    op.execute("ALTER TABLE farms DROP COLUMN IF EXISTS preferred_language")
