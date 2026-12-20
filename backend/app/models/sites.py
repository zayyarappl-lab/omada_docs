"""Managed deployment sites: one record per controller/site with its own docs and review."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, UTCDateTime, utcnow

SITE_STATUSES = ("planned", "deploying", "live", "archived")
REVIEW_STATUSES = ("not_reviewed", "in_review", "approved", "needs_changes")
DEFAULT_CHECKLIST = (
    "controller_reachable",
    "inventory_synced",
    "vlans_documented",
    "acl_reviewed",
    "topology_checked",
    "handover_notes",
)


class ManagedSite(Base):
    __tablename__ = "managed_sites"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    location: Mapped[str | None] = mapped_column(String(255))
    contact: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default="planned")
    review_status: Mapped[str] = mapped_column(String(16), default="not_reviewed")
    review_notes: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[str | None] = mapped_column(String(64))
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    host: Mapped[str] = mapped_column(String(255), default="")
    port: Mapped[int] = mapped_column(Integer, default=443)
    scheme: Mapped[str] = mapped_column(String(8), default="https")
    client_id: Mapped[str] = mapped_column(String(255), default="")
    client_secret: Mapped[str | None] = mapped_column(Text)  # encrypted
    omadac_id: Mapped[str] = mapped_column(String(128), default="")
    api_version: Mapped[str] = mapped_column(String(8), default="v1")
    verify_ssl: Mapped[bool] = mapped_column(Boolean, default=True)
    site_ids: Mapped[str | None] = mapped_column(Text)  # JSON list
    sync_interval: Mapped[str] = mapped_column(String(16), default="manual")
    request_timeout: Mapped[float] = mapped_column(Float, default=20.0)
    max_requests_per_second: Mapped[float] = mapped_column(Float, default=5.0)
    snapshot_retention: Mapped[int] = mapped_column(Integer, default=200)
    connection_mode: Mapped[str] = mapped_column(String(16), default="local")  # local | cloud
    cloud_device_id: Mapped[str] = mapped_column(String(128), default="")
    last_sync_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class SiteReviewItem(Base):
    __tablename__ = "site_review_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    managed_site_id: Mapped[int] = mapped_column(ForeignKey("managed_sites.id", ondelete="CASCADE"), index=True)
    item_key: Mapped[str] = mapped_column(String(64))
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    note: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
    updated_by: Mapped[str | None] = mapped_column(String(64))
