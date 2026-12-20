"""Persistent application settings. Secrets are encrypted at rest and never returned to clients."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.core.crypto import decrypt, encrypt
from app.models.system import AppSetting

SYNC_INTERVALS: dict[str, int | None] = {
    "manual": None,
    "5m": 5 * 60,
    "15m": 15 * 60,
    "30m": 30 * 60,
    "1h": 60 * 60,
    "1d": 24 * 60 * 60,
}

CLOUD_REGIONS: dict[str, str] = {
    "aps": "aps1-omada-northbound.tplinkcloud.com",
    "euw": "euw1-omada-northbound.tplinkcloud.com",
    "use": "use1-omada-northbound.tplinkcloud.com",
}
CLOUD_MAX_REQUESTS_PER_SECOND = 1.5

SECRET_KEYS = {"client_secret"}


@dataclass
class ControllerSettings:
    host: str = ""
    port: int = 443
    scheme: str = "https"
    client_id: str = ""
    client_secret: str = ""
    omadac_id: str = ""  # auto-detected via /api/info when empty
    api_version: str = "v1"
    verify_ssl: bool = True
    site_ids: list[str] = field(default_factory=list)  # empty = all sites
    sync_interval: str = "manual"
    request_timeout: float = 20.0
    max_requests_per_second: float = 5.0
    snapshot_retention: int = 200
    connection_mode: str = "local"  # local | cloud
    cloud_device_id: str = ""

    @property
    def configured(self) -> bool:
        if self.connection_mode == "cloud":
            return bool(self.host and self.client_secret and self.omadac_id and self.cloud_device_id)
        return bool(self.host and self.client_id and self.client_secret)

    @property
    def base_url(self) -> str:
        default = (self.scheme == "https" and self.port == 443) or (self.scheme == "http" and self.port == 80)
        return f"{self.scheme}://{self.host}" + ("" if default else f":{self.port}")

    def public_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("client_secret")
        data["client_secret_set"] = bool(self.client_secret)
        data["configured"] = self.configured
        data["cloud_regions"] = CLOUD_REGIONS
        return data


def _get(db: Session, key: str) -> Any:
    row = db.get(AppSetting, key)
    if row is None or row.value is None:
        return None
    if row.encrypted:
        return decrypt(row.value)
    return json.loads(row.value)


def _set(db: Session, key: str, value: Any) -> None:
    row = db.get(AppSetting, key) or AppSetting(key=key)
    if key in SECRET_KEYS:
        row.value = encrypt(value) if value else None
        row.encrypted = True
    else:
        row.value = json.dumps(value)
        row.encrypted = False
    db.add(row)


def load_controller_settings(db: Session, managed_site_id: int | None = None,
                             fallback_legacy: bool = False) -> ControllerSettings:
    if not fallback_legacy:
        from app.models.sites import ManagedSite
        from app.services.sites import controller_from_site, default_site_id

        site_id = managed_site_id if managed_site_id is not None else default_site_id(db)
        if site_id is not None:
            site = db.get(ManagedSite, site_id)
            if site is not None:
                return controller_from_site(site)
    cs = ControllerSettings()
    for name in cs.__dataclass_fields__:
        value = _get(db, f"controller.{name}" if name not in SECRET_KEYS else name)
        if value is not None:
            setattr(cs, name, value)
    return cs


def save_controller_settings(db: Session, updates: dict[str, Any],
                             managed_site_id: int | None = None) -> ControllerSettings:
    current = load_controller_settings(db, managed_site_id)
    secret = updates.get("client_secret")
    for name, value in updates.items():
        if name not in current.__dataclass_fields__:
            continue
        if name in SECRET_KEYS:
            if value:  # empty value = keep existing secret
                setattr(current, name, value)
                _set(db, name, value)
            continue
        setattr(current, name, value)
        _set(db, f"controller.{name}", value)
    from app.models.sites import ManagedSite
    from app.services.sites import apply_controller, default_site_id, ensure_default_site

    site_id = managed_site_id if managed_site_id is not None else default_site_id(db)
    site = db.get(ManagedSite, site_id) if site_id is not None else None
    if site is None:
        site = ensure_default_site(db)
    apply_controller(site, current, secret if secret else None)
    db.commit()
    return load_controller_settings(db, site.id)


def get_value(db: Session, key: str, default: Any = None) -> Any:
    value = _get(db, key)
    return default if value is None else value


def set_value(db: Session, key: str, value: Any) -> None:
    _set(db, key, value)
    db.commit()
