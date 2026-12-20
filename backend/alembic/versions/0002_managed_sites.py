"""managed sites, reviews, and per-site technical data

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20 17:50:00
"""
from __future__ import annotations

import json

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

OMADA_TABLES = (
    "omada_controller", "omada_sites", "omada_devices", "omada_networks", "omada_wans", "omada_wlans",
    "omada_switch_ports", "omada_clients", "omada_acl_rules", "omada_nat_rules", "omada_routes",
    "omada_vpns", "omada_ip_groups", "omada_port_profiles",
)
SCOPED_TABLES = OMADA_TABLES + (
    "manual_descriptions", "manual_documents", "sync_history", "config_snapshots", "change_log", "search_entries",
)
CHECKLIST = (
    "controller_reachable", "inventory_synced", "vlans_documented", "acl_reviewed", "topology_checked",
    "handover_notes",
)


def _setting(conn, key: str):
    row = conn.execute(sa.text("SELECT value, encrypted FROM app_settings WHERE key = :k"), {"k": key}).first()
    if row is None or row[0] is None:
        return None
    if row[1]:
        return row[0]
    try:
        return json.loads(row[0])
    except (TypeError, ValueError):
        return row[0]


def upgrade() -> None:
    op.create_table(
        "managed_sites",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("location", sa.String(length=255), nullable=True),
        sa.Column("contact", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("review_status", sa.String(length=16), nullable=False),
        sa.Column("review_notes", sa.Text(), nullable=True),
        sa.Column("reviewed_by", sa.String(length=64), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("host", sa.String(length=255), nullable=False),
        sa.Column("port", sa.Integer(), nullable=False),
        sa.Column("scheme", sa.String(length=8), nullable=False),
        sa.Column("client_id", sa.String(length=255), nullable=False),
        sa.Column("client_secret", sa.Text(), nullable=True),
        sa.Column("omadac_id", sa.String(length=128), nullable=False),
        sa.Column("api_version", sa.String(length=8), nullable=False),
        sa.Column("verify_ssl", sa.Boolean(), nullable=False),
        sa.Column("site_ids", sa.Text(), nullable=True),
        sa.Column("sync_interval", sa.String(length=16), nullable=False),
        sa.Column("request_timeout", sa.Float(), nullable=False),
        sa.Column("max_requests_per_second", sa.Float(), nullable=False),
        sa.Column("snapshot_retention", sa.Integer(), nullable=False),
        sa.Column("last_sync_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "site_review_items",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("managed_site_id", sa.Integer(), nullable=False),
        sa.Column("item_key", sa.String(length=64), nullable=False),
        sa.Column("done", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(["managed_site_id"], ["managed_sites.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("site_review_items", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_site_review_items_managed_site_id"), ["managed_site_id"], unique=False)

    for table in SCOPED_TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column("managed_site_id", sa.Integer(), nullable=True))
            batch_op.create_index(f"ix_{table}_managed_site_id", ["managed_site_id"], unique=False)

    for table in OMADA_TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_index(f"ix_{table}_site_key")
            batch_op.create_index(
                f"ix_{table}_managed_site_key", ["managed_site_id", "site_id", "object_key"], unique=True
            )

    with op.batch_alter_table("manual_descriptions", schema=None) as batch_op:
        batch_op.drop_constraint("uq_manual_desc_object", type_="unique")
        batch_op.create_unique_constraint(
            "uq_manual_desc_site_object", ["managed_site_id", "object_type", "object_key"]
        )

    conn = op.get_bind()
    host = _setting(conn, "controller.host") or ""
    has_data = conn.execute(sa.text("SELECT COUNT(*) FROM omada_sites")).scalar() or 0
    has_docs = conn.execute(sa.text("SELECT COUNT(*) FROM manual_documents")).scalar() or 0
    if host or has_data or has_docs or _setting(conn, "controller.client_id"):
        name_row = conn.execute(sa.text("SELECT name FROM omada_sites ORDER BY id LIMIT 1")).first()
        name = (name_row[0] if name_row and name_row[0] else None) or "Current site"
        site_ids = _setting(conn, "controller.site_ids") or []
        conn.execute(
            sa.text(
                """INSERT INTO managed_sites (
                    name, status, review_status, host, port, scheme, client_id, client_secret, omadac_id,
                    api_version, verify_ssl, site_ids, sync_interval, request_timeout, max_requests_per_second,
                    snapshot_retention, created_at, updated_at
                ) VALUES (
                    :name, 'live', 'not_reviewed', :host, :port, :scheme, :client_id, :secret, :omadac_id,
                    :api_version, :verify_ssl, :site_ids, :sync_interval, :timeout, :rps, :retention,
                    CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )"""
            ),
            {
                "name": name,
                "host": host,
                "port": int(_setting(conn, "controller.port") or 443),
                "scheme": _setting(conn, "controller.scheme") or "https",
                "client_id": _setting(conn, "controller.client_id") or "",
                "secret": _setting(conn, "client_secret"),
                "omadac_id": _setting(conn, "controller.omadac_id") or "",
                "api_version": _setting(conn, "controller.api_version") or "v1",
                "verify_ssl": 1 if _setting(conn, "controller.verify_ssl") in (None, True) else 0,
                "site_ids": json.dumps(site_ids),
                "sync_interval": _setting(conn, "controller.sync_interval") or "manual",
                "timeout": float(_setting(conn, "controller.request_timeout") or 20),
                "rps": float(_setting(conn, "controller.max_requests_per_second") or 5),
                "retention": int(_setting(conn, "controller.snapshot_retention") or 200),
            },
        )
        site_id = conn.execute(sa.text("SELECT id FROM managed_sites ORDER BY id LIMIT 1")).scalar()
        for table in SCOPED_TABLES:
            conn.execute(sa.text(f"UPDATE {table} SET managed_site_id = :sid WHERE managed_site_id IS NULL"),
                         {"sid": site_id})
        for key in CHECKLIST:
            conn.execute(
                sa.text(
                    "INSERT INTO site_review_items (managed_site_id, item_key, done, updated_at) "
                    "VALUES (:sid, :key, 0, CURRENT_TIMESTAMP)"
                ),
                {"sid": site_id, "key": key},
            )
        conn.execute(
            sa.text(
                """UPDATE managed_sites
                   SET last_sync_at = (
                     SELECT MAX(finished_at) FROM sync_history
                     WHERE managed_site_id = managed_sites.id
                       AND finished_at IS NOT NULL
                       AND status IN ('success', 'partial')
                   )
                   WHERE id = :sid AND last_sync_at IS NULL"""
            ),
            {"sid": site_id},
        )


def downgrade() -> None:
    with op.batch_alter_table("manual_descriptions", schema=None) as batch_op:
        batch_op.drop_constraint("uq_manual_desc_site_object", type_="unique")
        batch_op.create_unique_constraint("uq_manual_desc_object", ["object_type", "object_key"])
    for table in OMADA_TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_index(f"ix_{table}_managed_site_key")
            batch_op.create_index(f"ix_{table}_site_key", ["site_id", "object_key"], unique=True)
    for table in SCOPED_TABLES:
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_index(f"ix_{table}_managed_site_id")
            batch_op.drop_column("managed_site_id")
    op.drop_table("site_review_items")
    op.drop_table("managed_sites")
