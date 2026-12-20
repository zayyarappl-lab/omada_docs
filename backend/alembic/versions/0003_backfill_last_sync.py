"""backfill managed site last sync timestamps

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-20 18:00:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            """UPDATE managed_sites
               SET last_sync_at = (
                 SELECT MAX(finished_at) FROM sync_history
                 WHERE managed_site_id = managed_sites.id
                   AND finished_at IS NOT NULL
                   AND status IN ('success', 'partial')
               )
               WHERE last_sync_at IS NULL"""
        )
    )


def downgrade() -> None:
    pass
