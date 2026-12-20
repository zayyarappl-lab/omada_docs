"""Omada client, collector and parser behaviour against the simulated controller."""

from __future__ import annotations

import asyncio
import json

import pytest

from app.omada.client import OmadaAuthError, OmadaClient
from app.omada.collector import Collector
from app.omada.mock import SITE_ID, DemoController
from app.omada.parsers import normalize, sanitize


def collect(demo: DemoController, **kw) -> dict:
    async def go():
        async with OmadaClient("https://demo.local", demo.client_id, demo.client_secret,
                               transport=demo.transport(), max_requests_per_second=1000, **kw) as c:
            return await Collector(c).collect()

    return asyncio.run(go())


def test_sanitize_removes_secrets_recursively():
    data = {"name": "x", "psk": "p", "securityKey": "secret1", "radiusPwd": "r", "nested": {"password": "pw", "ok": 1,
                                                                    "list": [{"preSharedKey": "k", "v": 2}]}}
    assert sanitize(data) == {"name": "x", "nested": {"ok": 1, "list": [{"v": 2}]}}


def test_collect_and_normalize_demo_controller():
    demo = DemoController()
    raw = collect(demo)
    assert all(m == "GET" for m, p in demo.requests if p.startswith("/openapi/v1")), "API access must be read-only"
    entities = normalize(raw, "demo.local")
    for kind in ("device", "network", "wlan", "switch_port", "client", "acl_rule", "nat_rule", "ip_group"):
        assert entities[kind], kind
    dumped = json.dumps(entities)
    for secret in ("AT-demo-token", "RT-demo", "\"psk\"", "\"password\""):
        assert secret not in dumped
    nets = {n["key"]: n for n in entities["network"] if n["site_id"] == SITE_ID}
    assert nets["net-server"]["vlan_id"] == 20 and nets["net-server"]["subnet"] == "192.168.20.0/24"
    # ACL sides with empty references become "any"; NAT entries keep their own type field
    assert all(r["source"]["type"] for r in entities["acl_rule"])
    assert {n["nat_type"] for n in entities["nat_rule"]} <= {"port_forwarding", "one_to_one"}


def test_endpoint_failure_is_isolated():
    raw = collect(DemoController(fail_paths=("/lan-networks",)), max_retries=0)
    results = raw["endpoint_results"]
    assert any(r["endpoint"].startswith("lan") and r["status"] == "error" for r in results)
    assert any(r["status"] == "ok" for r in results)
    assert normalize(raw)["device"], "other endpoints must still be collected"


def test_unsupported_endpoints_on_old_controller():
    raw = collect(DemoController(pre_60=True))
    assert any(r["status"] == "unsupported" for r in raw["endpoint_results"])


def test_cloud_access_uses_bearer_key_and_cloud_path():
    seen: list[tuple[str, str]] = []

    def handler(request):
        seen.append((request.method, str(request.url)))
        assert request.headers.get("Authorization") == "Bearer AK-test-key"
        if request.url.path.endswith("/system/setting/controller-status"):
            return __import__("httpx").Response(200, json={"errorCode": 0, "result": {
                "name": "Demo Controller", "controllerVersion": "6.4.0.41", "model": "OC200 1.0",
            }})
        if request.url.path.endswith("/sites"):
            return __import__("httpx").Response(200, json={"errorCode": 0, "result": {
                "totalRows": 1, "data": [{"siteId": "site-1", "name": "Default"}],
            }})
        return __import__("httpx").Response(404, json={"errorCode": -1, "msg": "missing"})

    async def go():
        transport = __import__("httpx").MockTransport(handler)
        async with OmadaClient(
            "https://aps1-omada-northbound.tplinkcloud.com", "", "AK-test-key",
            omadac_id="demo-omadac-id", api_key="AK-test-key",
            cloud_device_id="DEVICE123", transport=transport, max_requests_per_second=1000,
        ) as client:
            info = await client.get_info()
            sites = await client.get_all("/sites")
            return info, sites

    info, sites = asyncio.run(go())
    assert info.controller_version == "6.4.0.41"
    assert sites[0]["name"] == "Default"
    assert all("/v1/cloudaccess/DEVICE123/openapi/v1/" in url for _, url in seen)
    assert all(method == "GET" for method, _ in seen)


def test_invalid_credentials_raise_auth_error():
    demo = DemoController()

    async def go():
        async with OmadaClient("https://demo.local", "wrong", "wrong", transport=demo.transport(),
                               max_requests_per_second=1000) as c:
            await c.authenticate()

    with pytest.raises(OmadaAuthError):
        asyncio.run(go())
