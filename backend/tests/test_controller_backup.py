"""Per-site controller backup download and save folder."""

from pathlib import Path

from .test_api import login


def test_site_controller_backup_saves_per_site_file(client, admin, tmp_path):
    folder = tmp_path / "omada-backups"
    saved = client.put("/api/settings/backup-folder", headers=admin, json={"folder": str(folder)})
    assert saved.status_code == 200, saved.text
    assert saved.json()["folder"] == str(folder)

    sites = client.get("/api/managed-sites").json()["items"]
    assert sites
    site_id = sites[0]["id"]
    backup = client.post(f"/api/managed-sites/{site_id}/controller-backup", headers=admin)
    assert backup.status_code == 200, backup.text
    assert backup.content == b"DEMO-OMADA-BACKUP"
    saved_path = Path(backup.headers["x-backup-path"])
    assert saved_path.is_file()
    assert saved_path.read_bytes() == b"DEMO-OMADA-BACKUP"
    assert folder.name in str(saved_path)

    listed = client.get(f"/api/managed-sites/{site_id}/controller-backups")
    assert listed.status_code == 200
    assert listed.json()["items"]
    name = listed.json()["items"][0]["filename"]
    again = client.get(f"/api/managed-sites/{site_id}/controller-backups/{name}")
    assert again.status_code == 200
    assert again.content == b"DEMO-OMADA-BACKUP"


def test_controller_backup_is_admin_only(client, admin):
    sites = client.get("/api/managed-sites").json()["items"]
    site_id = sites[0]["id"]
    client.post("/api/users", json={"username": "viewer", "password": "viewer-pass-1", "role": "viewer"},
                headers=admin)
    client.post("/api/auth/logout", headers=admin)
    headers = login(client, "viewer", "viewer-pass-1")
    assert client.post(f"/api/managed-sites/{site_id}/controller-backup", headers=headers).status_code == 403
    assert client.get("/api/settings/backup-folder").status_code == 403
