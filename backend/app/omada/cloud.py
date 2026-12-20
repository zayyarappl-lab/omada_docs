"""Omada Cloud Portal account-level Open API helpers."""

from __future__ import annotations

from typing import Any

import httpx

from app.omada.client import OmadaAuthError, OmadaConnectionError, OmadaError
from app.services.settings_store import CLOUD_REGIONS


def region_host(region: str) -> str:
    host = CLOUD_REGIONS.get(region)
    if not host:
        raise OmadaError(f"Unknown Omada Cloud region '{region}'")
    return host


async def list_organizations(region: str, api_key: str, timeout: float = 20.0) -> list[dict[str, Any]]:
    if not api_key:
        raise OmadaAuthError("An Omada Cloud API key is required")
    host = region_host(region)
    url = f"https://{host}/v1/organizations"
    try:
        async with httpx.AsyncClient(timeout=timeout, headers={"Accept": "application/json"}) as client:
            resp = await client.get(url, params={"page": 1, "pageSize": 100},
                                    headers={"Authorization": f"Bearer {api_key}"})
    except httpx.TransportError as exc:
        raise OmadaConnectionError(f"Omada Cloud is not reachable: {exc.__class__.__name__}") from exc
    if resp.status_code in (401, 403):
        raise OmadaAuthError(f"Omada Cloud rejected the API key (HTTP {resp.status_code})")
    if resp.status_code >= 400:
        raise OmadaError(f"Omada Cloud organization list failed (HTTP {resp.status_code})")
    try:
        body = resp.json()
    except ValueError as exc:
        raise OmadaError("Omada Cloud returned a non-JSON organization list") from exc
    if not isinstance(body, dict) or body.get("errorCode", 0) != 0:
        msg = str((body or {}).get("msg") or "authentication failed")[:200]
        raise OmadaAuthError(f"Omada Cloud organization list failed: {msg}")
    result = body.get("result") or {}
    rows = result.get("data") if isinstance(result, dict) else result
    return list(rows or [])
