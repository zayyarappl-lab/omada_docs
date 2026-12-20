"""cloud access fields on managed sites

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-20 18:10:00
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("managed_sites", schema=None) as batch_op:
        batch_op.add_column(sa.Column("connection_mode", sa.String(length=16), nullable=False, server_default="local"))
        batch_op.add_column(sa.Column("cloud_device_id", sa.String(length=128), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("managed_sites", schema=None) as batch_op:
        batch_op.drop_column("cloud_device_id")
        batch_op.drop_column("connection_mode")
