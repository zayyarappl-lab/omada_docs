"""Managed site registry, per-site controller settings and review records."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crypto import decrypt, encrypt
from app.db.base import utcnow
from app.models.manual import ManualAttachment, ManualDescription, ManualDocument, ManualRelationship
from app.models.omada import ENTITY_MODELS, OmadaDevice
from app.models.sites import DEFAULT_CHECKLIST, REVIEW_STATUSES, SITE_STATUSES, ManagedSite, SiteReviewItem
from app.models.system import BackupImport, ChangeLog, ConfigSnapshot, SearchEntry, SyncHistory
from app.services.settings_store import SYNC_INTERVALS, ControllerSettings, load_controller_settings


def _site_ids(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [str(x) for x in value] if isinstance(value, list) else []


def controller_from_site(site: ManagedSite) -> ControllerSettings:
    secret = decrypt(site.client_secret) if site.client_secret else ""
    return ControllerSettings(
        host=site.host or "",
        port=site.port or 443,
        scheme=site.scheme or "https",
        client_id=site.client_id or "",
        client_secret=secret or "",
        omadac_id=site.omadac_id or "",
        api_version=site.api_version or "v1",
        verify_ssl=bool(site.verify_ssl),
        site_ids=_site_ids(site.site_ids),
        sync_interval=site.sync_interval or "manual",
        request_timeout=site.request_timeout or 20.0,
        max_requests_per_second=site.max_requests_per_second or 5.0,
        snapshot_retention=site.snapshot_retention or 200,
        connection_mode=site.connection_mode or "local",
        cloud_device_id=site.cloud_device_id or "",
    )


def apply_controller(site: ManagedSite, cs: ControllerSettings, secret: str | None = None) -> None:
    site.host = cs.host
    site.port = cs.port
    site.scheme = cs.scheme
    site.client_id = cs.client_id
    site.omadac_id = cs.omadac_id
    site.api_version = cs.api_version or "v1"
    site.verify_ssl = cs.verify_ssl
    site.site_ids = json.dumps(cs.site_ids or [])
    site.sync_interval = cs.sync_interval if cs.sync_interval in SYNC_INTERVALS else "manual"
    site.request_timeout = cs.request_timeout
    site.max_requests_per_second = cs.max_requests_per_second
    site.snapshot_retention = cs.snapshot_retention
    site.connection_mode = cs.connection_mode if cs.connection_mode in ("local", "cloud") else "local"
    site.cloud_device_id = cs.cloud_device_id or ""
    if secret:
        site.client_secret = encrypt(secret)
    site.updated_at = utcnow()


def ensure_checklist(db: Session, site: ManagedSite) -> None:
    existing = {r.item_key for r in db.scalars(select(SiteReviewItem).where(
        SiteReviewItem.managed_site_id == site.id)).all()}
    for key in DEFAULT_CHECKLIST:
        if key not in existing:
            db.add(SiteReviewItem(managed_site_id=site.id, item_key=key, done=False))
    db.flush()


def ensure_default_site(db: Session) -> ManagedSite:
    """Create the first managed site from legacy controller settings when none exist."""
    site = db.scalars(select(ManagedSite).order_by(ManagedSite.id)).first()
    if site is not None:
        ensure_checklist(db, site)
        return site
    cs = load_controller_settings(db, managed_site_id=None, fallback_legacy=True)
    site = ManagedSite(name="Current site", status="live" if cs.configured else "planned")
    apply_controller(site, cs, cs.client_secret or None)
    db.add(site)
    db.flush()
    ensure_checklist(db, site)
    db.commit()
    return site


def default_site_id(db: Session) -> int | None:
    site = db.scalars(select(ManagedSite).where(ManagedSite.status != "archived").order_by(ManagedSite.id)).first()
    if site is None:
        site = db.scalars(select(ManagedSite).order_by(ManagedSite.id)).first()
    return site.id if site else None


def get_site(db: Session, site_id: int) -> ManagedSite | None:
    return db.get(ManagedSite, site_id)


def list_sites(db: Session) -> list[ManagedSite]:
    return list(db.scalars(select(ManagedSite).order_by(ManagedSite.id)).all())


def site_dict(db: Session, site: ManagedSite, full: bool = False) -> dict[str, Any]:
    devices = db.scalar(select(func.count(OmadaDevice.id)).where(OmadaDevice.managed_site_id == site.id)) or 0
    cs = controller_from_site(site)
    out = {
        "id": site.id,
        "name": site.name,
        "location": site.location,
        "contact": site.contact,
        "status": site.status,
        "review_status": site.review_status,
        "review_notes": site.review_notes,
        "reviewed_by": site.reviewed_by,
        "reviewed_at": site.reviewed_at,
        "configured": cs.configured,
        "host": site.host,
        "last_sync_at": site.last_sync_at,
        "device_count": devices,
        "created_at": site.created_at,
        "updated_at": site.updated_at,
    }
    if full:
        out["controller"] = {**cs.public_dict(), "sync_intervals": list(SYNC_INTERVALS)}
        out["checklist"] = checklist_dict(db, site.id)
    return out


def checklist_dict(db: Session, site_id: int) -> list[dict[str, Any]]:
    rows = db.scalars(select(SiteReviewItem).where(SiteReviewItem.managed_site_id == site_id)
                      .order_by(SiteReviewItem.id)).all()
    return [{"id": r.id, "item_key": r.item_key, "done": r.done, "note": r.note,
             "updated_at": r.updated_at, "updated_by": r.updated_by} for r in rows]


def create_site(db: Session, data: dict[str, Any]) -> ManagedSite:
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("A site name is required.")
    status = data.get("status") or "planned"
    if status not in SITE_STATUSES:
        raise ValueError(f"Status must be one of: {', '.join(SITE_STATUSES)}")
    site = ManagedSite(
        name=name[:255],
        location=(str(data["location"]).strip()[:255] if data.get("location") else None),
        contact=(str(data["contact"]).strip()[:255] if data.get("contact") else None),
        status=status,
    )
    db.add(site)
    db.flush()
    ensure_checklist(db, site)
    return site


def update_site(db: Session, site: ManagedSite, data: dict[str, Any]) -> ManagedSite:
    if "name" in data and data["name"] is not None:
        name = str(data["name"]).strip()
        if not name:
            raise ValueError("A site name is required.")
        site.name = name[:255]
    if "location" in data:
        site.location = str(data["location"]).strip()[:255] if data.get("location") else None
    if "contact" in data:
        site.contact = str(data["contact"]).strip()[:255] if data.get("contact") else None
    if "status" in data and data["status"] is not None:
        if data["status"] not in SITE_STATUSES:
            raise ValueError(f"Status must be one of: {', '.join(SITE_STATUSES)}")
        site.status = data["status"]
    site.updated_at = utcnow()
    return site


def update_review(db: Session, site: ManagedSite, data: dict[str, Any], username: str) -> ManagedSite:
    if "review_status" in data and data["review_status"] is not None:
        if data["review_status"] not in REVIEW_STATUSES:
            raise ValueError(f"Review status must be one of: {', '.join(REVIEW_STATUSES)}")
        site.review_status = data["review_status"]
    if "review_notes" in data:
        site.review_notes = str(data["review_notes"])[:50_000] if data.get("review_notes") else None
    site.reviewed_by = username
    site.reviewed_at = utcnow()
    site.updated_at = utcnow()
    return site


def delete_site(db: Session, site: ManagedSite) -> None:
    """Remove a managed site and its app records. Does not contact Omada or delete cloud data."""
    remaining = db.scalar(select(func.count(ManagedSite.id))) or 0
    if remaining <= 1:
        raise ValueError("Keep at least one site in the app.")
    site_id = site.id
    docs = list(db.scalars(select(ManualDocument).where(ManualDocument.managed_site_id == site_id)).all())
    doc_ids = [str(d.id) for d in docs]
    attachments_dir = get_settings().attachments_dir
    for doc in docs:
        for attachment in db.scalars(select(ManualAttachment).where(ManualAttachment.document_id == doc.id)).all():
            path = (attachments_dir / attachment.stored_name).resolve()
            if path.parent == attachments_dir.resolve():
                path.unlink(missing_ok=True)
        db.delete(doc)
    if doc_ids:
        db.execute(delete(ManualRelationship).where(or_(
            (ManualRelationship.source_type == "document") & (ManualRelationship.source_key.in_(doc_ids)),
            (ManualRelationship.target_type == "document") & (ManualRelationship.target_key.in_(doc_ids)),
        )))
    db.execute(delete(ManualDescription).where(ManualDescription.managed_site_id == site_id))
    db.execute(delete(SearchEntry).where(SearchEntry.managed_site_id == site_id))
    db.execute(delete(ChangeLog).where(ChangeLog.managed_site_id == site_id))
    snapshot_ids = list(db.scalars(select(ConfigSnapshot.id).where(ConfigSnapshot.managed_site_id == site_id)).all())
    if snapshot_ids:
        db.execute(delete(BackupImport).where(BackupImport.snapshot_id.in_(snapshot_ids)))
    db.execute(delete(SyncHistory).where(SyncHistory.managed_site_id == site_id))
    db.execute(delete(ConfigSnapshot).where(ConfigSnapshot.managed_site_id == site_id))
    for model in ENTITY_MODELS.values():
        db.execute(delete(model).where(model.managed_site_id == site_id))
    db.execute(delete(SiteReviewItem).where(SiteReviewItem.managed_site_id == site_id))
    db.delete(site)
    db.flush()


def update_checklist_item(db: Session, site_id: int, item_key: str, done: bool | None, note: str | None,
                          username: str) -> SiteReviewItem:
    row = db.scalars(select(SiteReviewItem).where(SiteReviewItem.managed_site_id == site_id,
                                                  SiteReviewItem.item_key == item_key)).first()
    if row is None:
        raise LookupError("Checklist item not found")
    if done is not None:
        row.done = bool(done)
    if note is not None:
        row.note = note[:2000] or None
    row.updated_by = username
    row.updated_at = utcnow()
    return row
