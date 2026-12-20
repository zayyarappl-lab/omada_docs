"""store the controller topology tree

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-20 18:30:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "omada_topologies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("managed_site_id", sa.Integer(), nullable=True),
        sa.Column("site_id", sa.String(length=64), nullable=True),
        sa.Column("object_key", sa.String(length=255), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("controller_id", sa.String(length=128), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("validation_status", sa.String(length=16), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("omada_topologies", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_omada_topologies_managed_site_id"), ["managed_site_id"], unique=False)
        batch_op.create_index(batch_op.f("ix_omada_topologies_site_id"), ["site_id"], unique=False)
        batch_op.create_index("ix_omada_topologies_managed_site_key",
                              ["managed_site_id", "site_id", "object_key"], unique=True)


def downgrade() -> None:
    with op.batch_alter_table("omada_topologies", schema=None) as batch_op:
        batch_op.drop_index("ix_omada_topologies_managed_site_key")
        batch_op.drop_index(batch_op.f("ix_omada_topologies_site_id"))
        batch_op.drop_index(batch_op.f("ix_omada_topologies_managed_site_id"))
    op.drop_table("omada_topologies")
