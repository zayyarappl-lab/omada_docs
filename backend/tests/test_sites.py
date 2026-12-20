"""Managed sites keep separate inventory, documentation and review records."""

from __future__ import annotations

from app.models.omada import OmadaDevice
from app.models.sites import ManagedSite
from app.services import sites as site_svc
from app.services import sync as sync_service
from app.services.dataset import load_dataset
from sqlalchemy import func, select

from .conftest import run


def test_second_site_sync_does_not_replace_first(db):
    first = site_svc.ensure_default_site(db)
    run(sync_service.run_sync("manual", first.id))
    db.expire_all()
    first_devices = db.scalar(select(func.count(OmadaDevice.id)).where(OmadaDevice.managed_site_id == first.id))
    assert first_devices and first_devices > 0

    second = site_svc.create_site(db, {"name": "Branch office", "status": "planned"})
    db.commit()
    run(sync_service.run_sync("manual", second.id))
    db.expire_all()
    assert db.scalar(select(func.count(OmadaDevice.id)).where(OmadaDevice.managed_site_id == first.id)) == first_devices
    assert db.scalar(select(func.count(OmadaDevice.id)).where(OmadaDevice.managed_site_id == second.id)) == first_devices
    assert len(load_dataset(db, managed_site_id=first.id)["device"]) == first_devices
    assert len(load_dataset(db, managed_site_id=second.id)["device"]) == first_devices


def test_review_and_checklist_persist(client, admin):
    created = client.post("/api/managed-sites", json={"name": "Warehouse", "location": "Yangon"}, headers=admin)
    assert created.status_code == 200, created.text
    site_id = created.json()["id"]
    review = client.put(f"/api/managed-sites/{site_id}/review",
                        json={"review_status": "in_review", "review_notes": "Check ACL before handover"},
                        headers=admin)
    assert review.status_code == 200, review.text
    assert review.json()["review_status"] == "in_review"
    check = client.put(f"/api/managed-sites/{site_id}/checklist/acl_reviewed", json={"done": True}, headers=admin)
    assert check.status_code == 200, check.text
    detail = client.get(f"/api/managed-sites/{site_id}").json()
    assert detail["review_notes"] == "Check ACL before handover"
    assert any(i["item_key"] == "acl_reviewed" and i["done"] for i in detail["checklist"])


def test_descriptions_are_scoped_to_managed_site(client, admin):
    a = client.post("/api/managed-sites", json={"name": "Site A"}, headers=admin).json()["id"]
    b = client.post("/api/managed-sites", json={"name": "Site B"}, headers=admin).json()["id"]
    saved = client.put("/api/manual/descriptions/device/shared-key",
                       json={"description": "Only A", "managed_site_id": a}, headers=admin)
    assert saved.status_code == 200, saved.text
    keys_a = {d["object_key"] for d in client.get("/api/manual/descriptions", params={"managed_site_id": a}).json()}
    keys_b = {d["object_key"] for d in client.get("/api/manual/descriptions", params={"managed_site_id": b}).json()}
    assert "shared-key" in keys_a
    assert "shared-key" not in keys_b


def test_documents_are_scoped_to_managed_site(client, admin):
    a = client.post("/api/managed-sites", json={"name": "Site A"}, headers=admin).json()["id"]
    b = client.post("/api/managed-sites", json={"name": "Site B"}, headers=admin).json()["id"]
    doc = client.post("/api/manual/documents", json={"title": "Site A notes", "body": "Only A", "managed_site_id": a},
                      headers=admin)
    assert doc.status_code == 200, doc.text
    titles_a = {d["title"] for d in client.get("/api/manual/documents", params={"managed_site_id": a}).json()}
    titles_b = {d["title"] for d in client.get("/api/manual/documents", params={"managed_site_id": b}).json()}
    assert "Site A notes" in titles_a
    assert "Site A notes" not in titles_b


def test_dashboard_only_shows_selected_managed_site(client, admin):
    from app.services.sync import run_sync

    first = client.get("/api/managed-sites").json()["default"]
    second = client.post("/api/managed-sites", json={"name": "Branch office"}, headers=admin).json()["id"]
    run(run_sync("manual", first))
    run(run_sync("manual", second))
    client.post("/api/manual/documents", json={"title": "First site notes", "body": "Only first", "managed_site_id": first},
                headers=admin)
    dash_first = client.get("/api/dashboard", params={"managed_site_id": first}).json()
    dash_second = client.get("/api/dashboard", params={"managed_site_id": second}).json()
    assert dash_first["managed_site_id"] == first
    assert dash_second["managed_site_id"] == second
    assert dash_first["sync"]["last"]["managed_site_id"] == first
    assert dash_second["sync"]["last"]["managed_site_id"] == second
    assert dash_first["counts"]["device"] > 0
    assert dash_second["counts"]["device"] > 0
    assert any(c["object_name"] == "First site notes" for c in dash_first["recent_changes"])
    assert all(c["object_name"] != "First site notes" for c in dash_second["recent_changes"])
    empty = client.post("/api/managed-sites", json={"name": "Empty site"}, headers=admin).json()["id"]
    dash_empty = client.get("/api/dashboard", params={"managed_site_id": empty}).json()
    assert dash_empty["counts"]["device"] == 0
    assert dash_empty["sync"]["last"] is None
    assert dash_empty["recent_changes"] == []


def test_migrated_default_site_exists(db):
    site_svc.ensure_default_site(db)
    assert db.scalar(select(func.count(ManagedSite.id))) >= 1
    listed = site_svc.list_sites(db)
    assert listed[0].name


def test_delete_site_requires_delete_confirm_and_stays_in_app(client, admin):
    from .test_api import login

    keep = client.get("/api/managed-sites").json()["default"]
    created = client.post("/api/managed-sites", json={"name": "Unwanted site"}, headers=admin)
    assert created.status_code == 200, created.text
    site_id = created.json()["id"]
    doc = client.post("/api/manual/documents", json={"title": "Unwanted notes", "body": "remove me", "managed_site_id": site_id},
                      headers=admin)
    assert doc.status_code == 200, doc.text

    denied = client.request("DELETE", f"/api/managed-sites/{site_id}", json={"confirm": "delete"}, headers=admin)
    assert denied.status_code == 400
    assert client.get(f"/api/managed-sites/{site_id}").status_code == 200

    removed = client.request("DELETE", f"/api/managed-sites/{site_id}", json={"confirm": "DELETE"}, headers=admin)
    assert removed.status_code == 200, removed.text
    assert client.get(f"/api/managed-sites/{site_id}").status_code == 404
    titles = {d["title"] for d in client.get("/api/manual/documents", params={"managed_site_id": keep}).json()}
    assert "Unwanted notes" not in titles
    assert client.get("/api/managed-sites").json()["items"]

    last = client.get("/api/managed-sites").json()["items"]
    if len(last) == 1:
        blocked = client.request("DELETE", f"/api/managed-sites/{last[0]['id']}", json={"confirm": "DELETE"}, headers=admin)
        assert blocked.status_code == 400

    client.post("/api/users", json={"username": "viewer", "password": "viewer-pass-1", "role": "viewer"}, headers=admin)
    client.post("/api/auth/logout", headers=admin)
    headers = login(client, "viewer", "viewer-pass-1")
    leftover = client.get("/api/managed-sites").json()["items"][0]["id"]
    assert client.request("DELETE", f"/api/managed-sites/{leftover}", json={"confirm": "DELETE"},
                          headers=headers).status_code == 403
