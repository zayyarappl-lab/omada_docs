"""Create and download Omada controller/site backup files.

The backup file is the native ``.cfg`` produced by the controller. It contains
Wi-Fi keys and other secrets, so it is written only to the configured folder
and returned to an administrator. The application never restores a backup.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.sites import ManagedSite
from app.omada.client import OmadaClient, OmadaError, OmadaUnsupportedError
from app.services.settings_store import get_value, load_controller_settings, set_value
from app.services.sync import SyncError, build_client

log = logging.getLogger(__name__)

SETTING_KEY = "backup.folder"
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_locks: dict[int, asyncio.Lock] = {}


class BackupError(Exception):
    pass


def default_backup_folder() -> Path:
    return Path.home() / "Documents" / "Omada Backups"


def backup_folder(db: Session) -> Path:
    raw = get_value(db, SETTING_KEY)
    path = Path(str(raw)).expanduser() if raw else default_backup_folder()
    if not path.is_absolute():
        raise BackupError("The backup folder must be an absolute path on this computer.")
    return path


def save_backup_folder(db: Session, folder: str) -> Path:
    path = Path(folder.strip()).expanduser()
    if not folder.strip() or not path.is_absolute():
        raise BackupError("Enter an absolute folder path, for example /Users/you/Documents/Omada Backups.")
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BackupError(f"The backup folder could not be created: {exc}") from exc
    if not path.is_dir():
        raise BackupError("The backup path is not a folder.")
    set_value(db, SETTING_KEY, str(path))
    return path


def _safe_name(value: str) -> str:
    text = SAFE_NAME.sub("-", value.strip()).strip("-._")
    return text or "site"


def site_backup_dir(db: Session, site: ManagedSite) -> Path:
    folder = backup_folder(db) / _safe_name(site.name)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def list_saved_backups(db: Session, site: ManagedSite) -> list[dict[str, Any]]:
    folder = backup_folder(db) / _safe_name(site.name)
    if not folder.is_dir():
        return []
    rows = []
    for path in sorted(folder.glob("*.cfg"), key=lambda p: p.stat().st_mtime, reverse=True):
        stat = path.stat()
        rows.append({
            "filename": path.name,
            "path": str(path),
            "size": stat.st_size,
            "saved_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        })
    return rows


def saved_backup_path(db: Session, site: ManagedSite, filename: str) -> Path:
    if "/" in filename or "\\" in filename or filename != Path(filename).name or not filename.endswith(".cfg"):
        raise BackupError("Invalid backup file name.")
    path = (backup_folder(db) / _safe_name(site.name) / filename).resolve()
    root = (backup_folder(db) / _safe_name(site.name)).resolve()
    if root not in path.parents:
        raise BackupError("Invalid backup file name.")
    if not path.is_file():
        raise BackupError("Backup file not found.")
    return path


def _lock_for(site_id: int) -> asyncio.Lock:
    return _locks.setdefault(site_id, asyncio.Lock())


async def _omada_site_id(client: OmadaClient, configured: list[str]) -> str:
    if configured:
        return configured[0]
    sites = await client.get_all("/sites")
    if not sites:
        raise BackupError("The controller did not report any sites to back up.")
    site_id = sites[0].get("siteId") or sites[0].get("id")
    if not site_id:
        raise BackupError("The controller site has no id.")
    return str(site_id)


def _transient(exc: Exception) -> bool:
    text = str(exc)
    return any(token in text for token in ("-51101", "-51102", "No response from the controller", "controller is offline"))


async def _retry(action, attempts: int = 8, delay: float = 3.0):
    last: Exception | None = None
    for _ in range(attempts):
        try:
            return await action()
        except OmadaError as exc:
            last = exc
            if not _transient(exc):
                raise
            await asyncio.sleep(delay)
    if last:
        raise last
    raise BackupError("The controller did not respond.")


async def _wait_until_idle(client: OmadaClient, path: str, timeout: float = 120.0) -> None:
    deadline = asyncio.get_event_loop().time() + timeout
    while True:
        result = await client.get(path) or {}
        status = result.get("status")
        if status != 1:
            return
        if asyncio.get_event_loop().time() >= deadline:
            raise BackupError("The controller backup is still running. Try again in a minute.")
        await asyncio.sleep(2)


def _files_from(result: Any) -> list[dict[str, Any]]:
    if isinstance(result, list):
        return [row for row in result if isinstance(row, dict)]
    if isinstance(result, dict):
        rows = result.get("data") or result.get("fileList") or result.get("files") or []
        return [row for row in rows if isinstance(row, dict)]
    return []


def _newest(files: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not files:
        return None
    return sorted(files, key=lambda row: int(row.get("backupTime") or 0), reverse=True)[0]


def _download_body(row: dict[str, Any]) -> dict[str, Any]:
    source = int(row.get("backupServerSource") if row.get("backupServerSource") is not None else 2)
    body: dict[str, Any] = {"backupServerSource": source}
    file_id = str(row.get("fileId") or row.get("backupId") or row.get("fileName") or "")
    file_name = str(row.get("fileName") or file_id)
    location = row.get("fileLocation") or ""
    if source == 0:
        body["fileSourceRequest"] = {
            "fileId": file_id, "protocol": row.get("protocol") or "", "fileLocation": location,
        }
    elif source == 3:
        body["cloudSourceRequest"] = {"fileId": file_id}
    else:
        body["selfSourceRequest"] = {"fileId": file_id, "fileName": file_name, "fileLocation": location}
    return body


async def _latest_site_file(client: OmadaClient, site_id: str) -> dict[str, Any] | None:
    try:
        listed = await client.get(f"/sites/{site_id}/maintenance/backup/file-list",
                                  {"page": 1, "pageSize": 20, "sorts.backupTime": "desc"})
        newest = _newest(_files_from(listed))
        if newest:
            return newest
    except OmadaUnsupportedError:
        pass
    listed = await client.get(f"/sites/{site_id}/maintenance/backup/files")
    return _newest(_files_from(listed))


async def _latest_controller_file(client: OmadaClient) -> dict[str, Any] | None:
    try:
        listed = await client.get("/maintenance/backup/file-list",
                                  {"page": 1, "pageSize": 20, "sorts.backupTime": "desc"})
        newest = _newest(_files_from(listed))
        if newest:
            return newest
    except OmadaUnsupportedError:
        pass
    listed = await client.get("/maintenance/backup/files")
    return _newest(_files_from(listed))


def _cloud_files(result: Any) -> list[dict[str, Any]]:
    rows = _files_from(result)
    if not rows and isinstance(result, dict):
        rows = [row for row in (result.get("files") or []) if isinstance(row, dict)]
    normalised = []
    for row in rows:
        item = dict(row)
        item["fileId"] = item.get("fileId") or item.get("backupId")
        item["backupServerSource"] = 3
        normalised.append(item)
    return normalised


async def _latest_cloud_file(client: OmadaClient) -> dict[str, Any] | None:
    listed = await _retry(lambda: client.get("/maintenance/cloud-backups"))
    return _newest(_cloud_files(listed))


async def _wait_for_file(fetch, timeout: float = 90.0, previous_id: str | None = None) -> dict[str, Any]:
    deadline = asyncio.get_event_loop().time() + timeout
    while True:
        try:
            row = await fetch()
        except OmadaError as exc:
            if not _transient(exc):
                raise
            row = None
        file_id = str((row or {}).get("fileId") or (row or {}).get("backupId") or "")
        if row and (previous_id is None or file_id != previous_id):
            return row
        if asyncio.get_event_loop().time() >= deadline:
            raise BackupError("The controller backup file is not ready yet. Try again in a minute.")
        await asyncio.sleep(2)


async def _download_row(client: OmadaClient, row: dict[str, Any]) -> tuple[bytes, str]:
    data, remote_name = await _retry(
        lambda: client.download("/files/maintenance/server/backup-file", _download_body(row))
    )
    name = remote_name or row.get("fileName") or "controller-backup.cfg"
    if not str(name).endswith(".cfg"):
        name = f"{name}.cfg"
    return data, str(name)


async def _create_site_file(client: OmadaClient, omada_site_id: str) -> dict[str, Any]:
    previous = await _latest_site_file(client, omada_site_id)
    previous_id = str((previous or {}).get("fileId") or "") or None
    await client.post("/sites/maintenance/multi-backup/self-server", {"siteIds": [omada_site_id]})
    await asyncio.sleep(1)
    await _wait_until_idle(client, f"/sites/{omada_site_id}/backup/result")
    return await _wait_for_file(lambda: _latest_site_file(client, omada_site_id), previous_id=previous_id)


async def _create_controller_file(client: OmadaClient) -> dict[str, Any]:
    previous = await _latest_controller_file(client)
    previous_id = str((previous or {}).get("fileId") or "") or None
    await client.post("/maintenance/backup/self-server", {"retainUser": True})
    await asyncio.sleep(1)
    await _wait_until_idle(client, "/maintenance/backup/result")
    return await _wait_for_file(lambda: _latest_controller_file(client), previous_id=previous_id)


async def _create_cloud_file(client: OmadaClient) -> dict[str, Any]:
    previous = None
    try:
        previous = await _latest_cloud_file(client)
    except OmadaUnsupportedError:
        previous = None
    previous_id = str((previous or {}).get("fileId") or (previous or {}).get("backupId") or "") or None
    await _retry(lambda: client.post("/maintenance/cloud-backups", {
        "retention": 7,
        "retainSetting": True,
        "retainUser": True,
        "retainAuthRecord": False,
        "retainFirmwareLog": False,
        "rollDelete": True,
    }))
    return await _wait_for_file(lambda: _latest_cloud_file(client), timeout=120.0, previous_id=previous_id)


async def _backup_and_download(client: OmadaClient, site: ManagedSite, cs) -> tuple[str, bytes, str]:
    omada_site_id = await _omada_site_id(client, cs.site_ids)
    cloud = bool(getattr(client, "cloud_device_id", "") or cs.connection_mode == "cloud")
    errors: list[str] = []

    if not cloud:
        try:
            row = await _create_site_file(client, omada_site_id)
            data, remote_name = await _download_row(client, row)
            return "site", data, remote_name
        except (OmadaUnsupportedError, OmadaError, BackupError) as exc:
            errors.append(str(exc))
            log.info("Site backup download unavailable for %s (%s)", site.name, exc)

    if cloud:
        try:
            row = await _create_cloud_file(client)
            data, remote_name = await _download_row(client, row)
            return "controller", data, remote_name
        except (OmadaUnsupportedError, OmadaError, BackupError) as exc:
            errors.append(str(exc))
            log.info("Cloud backup download unavailable for %s (%s)", site.name, exc)

    try:
        row = await _create_controller_file(client)
        data, remote_name = await _download_row(client, row)
        return "controller", data, remote_name
    except (OmadaUnsupportedError, OmadaError, BackupError) as exc:
        errors.append(str(exc))
        raise BackupError(errors[-1] if errors else str(exc)) from exc


async def create_site_backup(db: Session, site: ManagedSite) -> dict[str, Any]:
    cs = load_controller_settings(db, site.id)
    if not cs.configured and not get_settings().demo_mode:
        raise BackupError("The controller connection is not configured.")
    lock = _lock_for(site.id)
    if lock.locked():
        raise BackupError("A backup is already running for this site.")
    async with lock:
        try:
            async with build_client(cs) as client:
                client._http.timeout = 180.0
                await client.get_info()
                await client.authenticate()
                kind, data, remote_name = await _backup_and_download(client, site, cs)
        except SyncError as exc:
            raise BackupError(str(exc)) from exc
        except OmadaError as exc:
            raise BackupError(str(exc)) from exc

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    filename = f"{_safe_name(site.name)}-{kind}-{stamp}.cfg"
    folder = site_backup_dir(db, site)
    path = folder / filename
    path.write_bytes(data)
    return {
        "filename": filename,
        "path": str(path),
        "size": len(data),
        "kind": kind,
        "remote_name": remote_name,
        "content": data,
    }
