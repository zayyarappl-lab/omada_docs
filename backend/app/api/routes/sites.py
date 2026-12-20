"""Managed sites: registry, per-site controller connection, sync and review."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import client_ip, get_current_user, require_admin
from app.api.routes.admin import ControllerSettingsIn
from app.core.config import get_settings
from app.db.session import get_db
from app.models.system import User
from app.services import controller_backup, scheduler, sync
from app.services import sites as site_svc
from app.services.manual import audit
from app.omada.client import OmadaError
from app.omada.cloud import list_organizations
from app.services.settings_store import CLOUD_REGIONS, load_controller_settings, save_controller_settings

log = logging.getLogger(__name__)
router = APIRouter(prefix="/managed-sites", tags=["sites"])
_background: set[asyncio.Task] = set()


class SiteIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    location: str | None = Field(default=None, max_length=255)
    contact: str | None = Field(default=None, max_length=255)
    status: Literal["planned", "deploying", "live", "archived"] = "planned"


class SitePatch(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    location: str | None = Field(default=None, max_length=255)
    contact: str | None = Field(default=None, max_length=255)
    status: Literal["planned", "deploying", "live", "archived"] | None = None


class SiteDeleteIn(BaseModel):
    confirm: str = Field(min_length=1, max_length=32)


class ReviewIn(BaseModel):
    review_status: Literal["not_reviewed", "in_review", "approved", "needs_changes"] | None = None
    review_notes: str | None = Field(default=None, max_length=50_000)


class ChecklistIn(BaseModel):
    done: bool | None = None
    note: str | None = Field(default=None, max_length=2000)


class CloudDiscoverIn(BaseModel):
    region: Literal["aps", "euw", "use"] = "aps"
    api_key: str | None = Field(default=None, max_length=128)
    site_id: int | None = None


def _site(db: Session, site_id: int):
    site_svc.ensure_default_site(db)
    site = site_svc.get_site(db, site_id)
    if site is None:
        raise HTTPException(404, "Site not found")
    return site


@router.post("/cloud/organizations")
async def discover_cloud_organizations(body: CloudDiscoverIn, db: Session = Depends(get_db),
                                       _: User = Depends(require_admin)) -> dict:
    api_key = (body.api_key or "").strip()
    if not api_key and body.site_id is not None:
        api_key = load_controller_settings(db, body.site_id).client_secret
    if not api_key:
        raise HTTPException(400, "An Omada Cloud API key is required.")
    try:
        orgs = await list_organizations(body.region, api_key)
    except OmadaError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "region": body.region,
        "host": CLOUD_REGIONS[body.region],
        "items": [{
            "name": o.get("orgName"),
            "online": o.get("online"),
            "omadac_id": o.get("omadacId"),
            "device_id": o.get("deviceId"),
            "version": o.get("orgVersion"),
            "device_type": o.get("deviceType"),
            "server_host": o.get("serverHost"),
        } for o in orgs],
    }


@router.get("")
def list_managed_sites(db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    site_svc.ensure_default_site(db)
    items = [site_svc.site_dict(db, s) for s in site_svc.list_sites(db)]
    return {"items": items, "default": site_svc.default_site_id(db)}


@router.post("")
def create_managed_site(body: SiteIn, request: Request, db: Session = Depends(get_db),
                        admin: User = Depends(require_admin)) -> dict:
    try:
        site = site_svc.create_site(db, body.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    audit(db, admin, "site.create", "managed_site", str(site.id), {"name": site.name}, client_ip(request))
    db.commit()
    return site_svc.site_dict(db, site, full=True)


@router.get("/{site_id}")
def get_managed_site(site_id: int, db: Session = Depends(get_db), _: User = Depends(get_current_user)) -> dict:
    return site_svc.site_dict(db, _site(db, site_id), full=True)


@router.put("/{site_id}")
def update_managed_site(site_id: int, body: SitePatch, request: Request, db: Session = Depends(get_db),
                        admin: User = Depends(require_admin)) -> dict:
    site = _site(db, site_id)
    try:
        site_svc.update_site(db, site, body.model_dump(exclude_unset=True))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    audit(db, admin, "site.update", "managed_site", str(site.id), body.model_dump(exclude_unset=True),
          client_ip(request))
    db.commit()
    return site_svc.site_dict(db, site, full=True)


@router.delete("/{site_id}")
def delete_managed_site(site_id: int, body: SiteDeleteIn, request: Request, db: Session = Depends(get_db),
                        admin: User = Depends(require_admin)) -> dict:
    if body.confirm != "DELETE":
        raise HTTPException(400, 'Type DELETE to confirm removing this site from the app.')
    site = _site(db, site_id)
    if sync.is_running():
        raise HTTPException(409, "A synchronisation is running. Wait until it finishes, then remove the site.")
    name = site.name
    try:
        site_svc.delete_site(db, site)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    audit(db, admin, "site.delete", "managed_site", str(site_id),
          {"name": name, "scope": "app-only"}, client_ip(request))
    db.commit()
    scheduler.reschedule()
    return {"ok": True, "id": site_id, "default": site_svc.default_site_id(db)}


@router.put("/{site_id}/controller")
def put_site_controller(site_id: int, body: ControllerSettingsIn, request: Request, db: Session = Depends(get_db),
                        admin: User = Depends(require_admin)) -> dict:
    _site(db, site_id)
    data = body.model_dump()
    if not data.get("client_secret"):
        data.pop("client_secret")
    cs = save_controller_settings(db, data, managed_site_id=site_id)
    audit(db, admin, "site.controller", "managed_site", str(site_id),
          {k: v for k, v in data.items() if k != "client_secret"} | {"client_secret_changed": bool(body.client_secret)},
          client_ip(request))
    db.commit()
    scheduler.reschedule()
    return {**cs.public_dict(), "next_run": scheduler.next_run()}


@router.post("/{site_id}/controller/test")
async def test_site_controller(site_id: int, request: Request, db: Session = Depends(get_db),
                               admin: User = Depends(require_admin)) -> dict:
    _site(db, site_id)
    cs = load_controller_settings(db, site_id)
    if not cs.configured and not get_settings().demo_mode:
        raise HTTPException(400, "The controller connection is not configured.")
    result = await sync.test_connection(cs)
    audit(db, admin, "site.test_connection", "managed_site", str(site_id), {"ok": result.get("ok")},
          client_ip(request))
    db.commit()
    return result


@router.get("/{site_id}/controller-backups")
def list_site_controller_backups(site_id: int, db: Session = Depends(get_db),
                                 _: User = Depends(require_admin)) -> dict:
    site = _site(db, site_id)
    try:
        folder = controller_backup.backup_folder(db)
        items = controller_backup.list_saved_backups(db, site)
    except controller_backup.BackupError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"folder": str(folder), "site_folder": str(folder / controller_backup._safe_name(site.name)),
            "items": items}


@router.get("/{site_id}/controller-backups/{filename}")
def download_saved_site_backup(site_id: int, filename: str, db: Session = Depends(get_db),
                               _: User = Depends(require_admin)):
    site = _site(db, site_id)
    try:
        path = controller_backup.saved_backup_path(db, site, filename)
    except controller_backup.BackupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(path.read_bytes(), media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{path.name}"'})


@router.post("/{site_id}/controller-backup")
async def create_site_controller_backup(site_id: int, request: Request, db: Session = Depends(get_db),
                                        admin: User = Depends(require_admin)):
    site = _site(db, site_id)
    try:
        result = await controller_backup.create_site_backup(db, site)
    except controller_backup.BackupError as exc:
        raise HTTPException(400, str(exc)) from exc
    audit(db, admin, "backup.controller_download", "managed_site", str(site.id),
          {"filename": result["filename"], "path": result["path"], "size": result["size"], "kind": result["kind"]},
          client_ip(request))
    db.commit()
    return Response(
        result["content"],
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{result["filename"]}"',
            "X-Backup-Path": result["path"],
            "X-Backup-Kind": result["kind"],
        },
    )


@router.post("/{site_id}/sync")
async def sync_managed_site(site_id: int, request: Request, db: Session = Depends(get_db),
                            admin: User = Depends(require_admin)) -> dict:
    site = _site(db, site_id)
    cs = load_controller_settings(db, site_id)
    if not cs.configured and not get_settings().demo_mode:
        raise HTTPException(400, "The controller connection is not configured.")
    if sync.is_running():
        raise HTTPException(409, "A synchronisation is already running.")
    audit(db, admin, "site.sync", "managed_site", str(site.id), None, client_ip(request))
    db.commit()

    async def runner() -> None:
        try:
            await sync.run_sync("manual", site_id)
        except sync.SyncError as exc:
            log.info("Site synchronisation not started: %s", exc)
        except Exception:  # noqa: BLE001
            log.exception("Site synchronisation crashed")

    task = asyncio.create_task(runner())
    _background.add(task)
    task.add_done_callback(_background.discard)
    await asyncio.sleep(0)
    return {"started": True}


@router.put("/{site_id}/review")
def update_review(site_id: int, body: ReviewIn, request: Request, db: Session = Depends(get_db),
                  admin: User = Depends(require_admin)) -> dict:
    site = _site(db, site_id)
    try:
        site_svc.update_review(db, site, body.model_dump(exclude_unset=True), admin.username)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    audit(db, admin, "site.review", "managed_site", str(site.id), body.model_dump(exclude_unset=True),
          client_ip(request))
    db.commit()
    return site_svc.site_dict(db, site, full=True)


@router.put("/{site_id}/checklist/{item_key}")
def update_checklist(site_id: int, item_key: str, body: ChecklistIn, request: Request, db: Session = Depends(get_db),
                     admin: User = Depends(require_admin)) -> dict:
    _site(db, site_id)
    try:
        site_svc.update_checklist_item(db, site_id, item_key, body.done, body.note, admin.username)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    audit(db, admin, "site.checklist", "managed_site", str(site_id), {"item": item_key, "done": body.done},
          client_ip(request))
    db.commit()
    return {"items": site_svc.checklist_dict(db, site_id)}
