"""Collects everything needed for a documentation export into one structure."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import __version__
from app.models.manual import ManualDescription, ManualDocument, ManualRelationship
from app.models.sites import ManagedSite, SiteReviewItem
from app.models.system import ChangeLog, ConfigSnapshot, SyncHistory
from app.omada.parsers import norm_mac
from app.services.acl_analysis import analyze
from app.services.dataset import load_dataset
from app.services.quality import quality_report
from app.services.topology import resolve_topology

CHAPTERS = {
    "review": "Site and controller",
    "devices": "Device address list",
    "overview": "How devices are connected",
    "vlans": "Networks and VLANs",
    "wlans": "Wi-Fi networks",
    "ports": "Switch ports",
    "nat": "Internet, NAT and VPN",
    "acl": "Firewall rules",
    "matrix": "Who can talk to whom",
    "clients": "Connected clients",
    "manual": "DHCP reservations and notes",
    "quality": "Items to check",
    "changes": "Recent changes",
}
ROLE_LABELS = {
    "controller": "Controller",
    "gateway": "Gateway",
    "switch": "Switch",
    "ap": "Access point",
    "other": "Other device",
}
DEFAULT_CHAPTERS = list(CHAPTERS)


def _anon_mac(mac: str | None) -> str | None:
    if not mac:
        return mac
    parts = mac.split("-")
    return "-".join(parts[:3] + ["XX"] * (len(parts) - 3)) if len(parts) == 6 else "XX"


def _anon_ip(ip: str | None) -> str | None:
    if not ip or "." not in ip:
        return ip
    return ".".join(ip.split(".")[:3] + ["x"])


def _looks_like_ip(value: Any) -> bool:
    text = str(value or "")
    parts = text.split(".")
    return len(parts) == 4 and all(p.isdigit() and 0 <= int(p) <= 255 for p in parts)


def _remember(book: dict[str, dict[str, Any]], mac: Any, **fields: Any) -> None:
    key = norm_mac(mac) if mac else None
    if not key:
        return
    row = book.setdefault(key, {"mac": key})
    for name, value in fields.items():
        if value not in (None, "") and not row.get(name):
            row[name] = value


def _address_book(devices: list[dict[str, Any]], clients: list[dict[str, Any]],
                  networks: list[dict[str, Any]], topo: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    book: dict[str, dict[str, Any]] = {}
    for device in devices:
        _remember(book, device.get("mac"), name=device.get("name"), ip=device.get("ip"),
                  model=device.get("model"), status=device.get("status"), type=device.get("type"))
    for client in clients:
        _remember(book, client.get("mac"), name=client.get("name") or client.get("hostname"),
                  ip=client.get("ip"), type="client")
    for network in networks:
        for reservation in (network.get("dhcp") or {}).get("reservations") or []:
            _remember(book, reservation.get("mac"), name=reservation.get("name"), ip=reservation.get("ip"))
    for node in (topo or {}).get("nodes") or []:
        data = node.get("data") or {}
        _remember(book, data.get("mac"), name=node.get("label"), ip=data.get("ip"),
                  model=data.get("model"), status=data.get("status"), type=node.get("type"))
    return book


def _controller_ip(controller: dict[str, Any], managed: ManagedSite | None,
                   book: dict[str, dict[str, Any]], topo: dict[str, Any]) -> str | None:
    mac = norm_mac(controller.get("mac"))
    if mac and (book.get(mac) or {}).get("ip"):
        return book[mac]["ip"]
    for node in topo.get("nodes") or []:
        if node.get("type") == "controller" and (node.get("data") or {}).get("ip"):
            return node["data"]["ip"]
    host = (managed.host if managed else None) or controller.get("host")
    return host if _looks_like_ip(host) else None


def _fill_topology_ips(topo: dict[str, Any], book: dict[str, dict[str, Any]]) -> None:
    for node in topo.get("nodes") or []:
        data = node.setdefault("data", {})
        known = book.get(norm_mac(data.get("mac")) or "")
        if known:
            data["ip"] = data.get("ip") or known.get("ip")
            if (not data.get("model") or data.get("model") == "Unknown") and known.get("model"):
                data["model"] = known["model"]
            if node.get("label") in (None, data.get("mac")) and known.get("name"):
                node["label"] = known["name"]


def _inventory(controller: dict[str, Any], controller_ip: str | None, devices: list[dict[str, Any]],
               topo: dict[str, Any], book: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    parent = {}
    labels = {n["id"]: n for n in topo.get("nodes") or []}
    for edge in topo.get("edges") or []:
        parent[edge["target"]] = edge
    rows = [{
        "role": ROLE_LABELS["controller"],
        "type": "controller",
        "name": controller.get("name") or "Omada Controller",
        "ip": controller_ip,
        "mac": controller.get("mac"),
        "model": controller.get("model") or controller.get("controller_type"),
        "status": controller.get("status") or "online",
        "connected_to": None,
        "location": None,
    }]
    seen = {norm_mac(controller.get("mac"))} if controller.get("mac") else set()
    for device in devices:
        mac = norm_mac(device.get("mac"))
        seen.add(mac)
        known = book.get(mac) or {}
        rows.append({
            "role": ROLE_LABELS.get(device.get("type"), device.get("type") or "Device"),
            "type": device.get("type"),
            "name": (device.get("manual") or {}).get("display_name") or device.get("name"),
            "ip": device.get("ip") or known.get("ip"),
            "mac": mac,
            "model": device.get("model") or known.get("model"),
            "status": device.get("status"),
            "connected_to": device.get("report_uplink"),
            "location": (device.get("manual") or {}).get("location"),
        })
    for node in topo.get("nodes") or []:
        if node.get("type") not in ("controller", "other"):
            continue
        mac = norm_mac((node.get("data") or {}).get("mac"))
        if not mac or mac in seen:
            continue
        seen.add(mac)
        known = book.get(mac) or {}
        edge = parent.get(node["id"])
        source = labels.get(edge["source"]) if edge else None
        connected = None
        if source:
            connected = source.get("label")
            if edge.get("label"):
                connected += f" · {edge['label']}"
        rows.append({
            "role": ROLE_LABELS.get(node.get("type"), "Other device"),
            "type": node.get("type"),
            "name": known.get("name") or node.get("label") or mac,
            "ip": (node.get("data") or {}).get("ip") or known.get("ip"),
            "mac": mac,
            "model": (node.get("data") or {}).get("model") or known.get("model"),
            "status": (node.get("data") or {}).get("status"),
            "connected_to": connected,
            "location": None,
        })
    order = {"controller": 0, "gateway": 1, "switch": 2, "ap": 3, "other": 4}
    rows.sort(key=lambda r: (order.get(r.get("type"), 9), str(r.get("name") or "")))
    return rows


def build_report(db: Session, site_id: str | None, chapters: list[str] | None = None,
                 anonymize_clients: bool = True, change_days: int = 90,
                 managed_site_id: int | None = None) -> dict[str, Any]:
    chapters = [c for c in (chapters or DEFAULT_CHAPTERS) if c in CHAPTERS]
    ds = load_dataset(db, site_id, managed_site_id=managed_site_id)
    sites = ds.get("site", [])
    if site_id is None and sites:
        site_id = sites[0]["key"]
        ds = load_dataset(db, site_id, managed_site_id=managed_site_id)
    site = next((s for s in ds.get("site", []) if s["key"] == site_id), None)

    desc_stmt = select(ManualDescription)
    if managed_site_id is not None:
        desc_stmt = desc_stmt.where(ManualDescription.managed_site_id == managed_site_id)
    descs = {(m.object_type, m.object_key): m for m in db.scalars(desc_stmt).all()}

    def manual(kind: str, key: str) -> dict[str, Any]:
        m = descs.get((kind, str(key)))
        if not m:
            return {}
        return {"display_name": m.display_name, "description": m.description, "location": m.location,
                "responsible": m.responsible, "notes": m.notes, "tags": m.tags or []}

    for kind, items in ds.items():
        for e in items:
            e["manual"] = manual(kind, e.get("key"))

    clients = ds.get("client", [])
    address_clients = [{"mac": c.get("mac"), "ip": c.get("ip"), "name": c.get("name"),
                        "hostname": c.get("hostname")} for c in clients]
    if anonymize_clients:
        for c in clients:
            if not c["manual"]:
                c["name"] = c.get("vendor") and f"{c['vendor']} device" or "Client"
            c["mac"] = _anon_mac(c.get("mac"))
            c["ip"] = _anon_ip(c.get("ip"))
            c["hostname"] = None
        for p in ds.get("switch_port", []):
            for conn in p.get("connected") or []:
                if conn.get("type") == "client":
                    conn["mac"] = _anon_mac(conn.get("mac"))

    rels = [{"id": r.id, "relation": r.relation, "source_type": r.source_type, "source_key": r.source_key,
             "target_type": r.target_type, "target_key": r.target_key, "description": r.description}
            for r in db.scalars(select(ManualRelationship)).all()]
    topo = resolve_topology(ds, site_id, {k: manual(*k) for k in descs}, rels, include_clients="none")
    address_book = _address_book(ds.get("device", []), address_clients, ds.get("network", []), topo)
    _fill_topology_ips(topo, address_book)

    devices_by_mac = {d["mac"]: d for d in ds.get("device", []) if d.get("mac")}
    for port in ds.get("switch_port", []):
        connected = list(port.get("connected") or [])
        known = {norm_mac(c.get("mac")) for c in connected}
        chassis = norm_mac((port.get("lldp") or {}).get("chassis_id"))
        neighbor = devices_by_mac.get(chassis) if chassis else None
        if neighbor and neighbor["mac"] not in known and neighbor["mac"] != port.get("switch_mac"):
            connected.append({"mac": neighbor["mac"], "name": neighbor.get("name"), "type": neighbor.get("type"),
                              "source": "lldp", "relation": "neighbour"})
            port["connected"] = connected

    parent_of: dict[str, dict[str, Any]] = {}
    labels = {n["id"]: n["label"] for n in topo["nodes"]}
    for edge in topo["edges"]:
        if str(edge["target"]).startswith("device:") and str(edge["source"]).startswith("device:"):
            parent_of[edge["target"].split(":", 1)[1]] = edge
    for device in ds.get("device", []):
        edge = parent_of.get(device.get("mac"))
        if device.get("uplink_device_name"):
            device["report_uplink"] = (f"{device['uplink_device_name']}"
                                       + (f" port {device['uplink_port']}" if device.get("uplink_port") else ""))
        elif edge:
            device["report_uplink"] = labels.get(edge["source"], edge["source"])
            if edge.get("label"):
                device["report_uplink"] += f" · {edge['label']}"
            device["report_uplink_source"] = edge.get("evidence")
        elif device.get("type") == "gateway":
            device["report_uplink"] = "Internet / WAN"
        else:
            device["report_uplink"] = None
        if not device.get("ip"):
            device["ip"] = (address_book.get(norm_mac(device.get("mac")) or "") or {}).get("ip")
    analysis = analyze(ds, site_id) if site_id else {"rules": [], "matrix": {"segments": [], "cells": []},
                                                     "graph": {"nodes": [], "edges": []}}
    rule_info = {r["key"]: r for r in analysis["rules"]}
    acl_rules = []
    for r in sorted(ds.get("acl_rule", []), key=lambda r: (r.get("acl_type") or "", r.get("index") or 0)):
        acl_rules.append({**r, "analysis": rule_info.get(r["key"], {})})

    snap_stmt = select(ConfigSnapshot).where(ConfigSnapshot.source != "backup")
    sync_stmt = select(SyncHistory).where(SyncHistory.status.in_(("success", "partial")))
    if managed_site_id is not None:
        snap_stmt = snap_stmt.where(ConfigSnapshot.managed_site_id == managed_site_id)
        sync_stmt = sync_stmt.where(SyncHistory.managed_site_id == managed_site_id)
    snapshot = db.scalars(snap_stmt.order_by(ConfigSnapshot.id.desc()).limit(1)).first()
    last_sync = db.scalars(sync_stmt.order_by(SyncHistory.id.desc()).limit(1)).first()
    changes = []
    if "changes" in chapters:
        since = datetime.now(timezone.utc).timestamp() - change_days * 86400
        change_stmt = select(ChangeLog).order_by(ChangeLog.id.desc()).limit(2000)
        if managed_site_id is not None:
            change_stmt = change_stmt.where(ChangeLog.managed_site_id == managed_site_id)
        rows = db.scalars(change_stmt).all()
        changes = [{"ts": c.ts, "kind": c.kind, "object_type": c.object_type, "object_name": c.object_name or c.object_key,
                    "change_type": c.change_type, "field": c.field, "before": c.before, "after": c.after,
                    "username": c.username}
                   for c in rows if c.ts.timestamp() >= since and (c.site_id in (None, site_id))]

    docs = []
    dhcp_reservations = []
    if "manual" in chapters:
        doc_stmt = select(ManualDocument).order_by(ManualDocument.category, ManualDocument.title)
        if managed_site_id is not None:
            doc_stmt = doc_stmt.where(ManualDocument.managed_site_id == managed_site_id)
        for d in db.scalars(doc_stmt).all():
            docs.append({"id": d.id, "title": d.title, "category": d.category, "tags": d.tags or [], "body": d.body,
                         "created_at": d.created_at, "updated_at": d.updated_at, "updated_by": d.updated_by})
        for network in sorted(ds.get("network", []), key=lambda n: (n.get("vlan_id") or 0, n.get("name") or "")):
            for res in (network.get("dhcp") or {}).get("reservations") or []:
                dhcp_reservations.append({
                    "network": network.get("name"),
                    "vlan_id": network.get("vlan_id"),
                    "ip": res.get("ip"),
                    "mac": res.get("mac"),
                    "name": res.get("name"),
                    "description": res.get("description"),
                    "enabled": res.get("enabled"),
                })
        dhcp_reservations.sort(key=lambda r: (r.get("vlan_id") or 0, str(r.get("ip") or ""), str(r.get("mac") or "")))

    switches = [d for d in ds.get("device", []) if d.get("type") == "switch"]
    ports_by_switch = {s["mac"]: sorted([p for p in ds.get("switch_port", []) if p.get("switch_mac") == s["mac"]],
                                        key=lambda p: p.get("port") or 0) for s in switches}
    controller = dict((ds.get("controller") or [{}])[0])
    managed = db.get(ManagedSite, managed_site_id) if managed_site_id is not None else None
    controller_ip = _controller_ip(controller, managed, address_book, topo)
    controller["ip"] = controller_ip
    controller["lan_ip"] = controller_ip
    inventory = _inventory(controller, controller_ip, ds.get("device", []), topo, address_book)
    ctrl_row = next((row for row in inventory if row.get("type") == "controller"), None)
    ctrl_node = next((n for n in topo.get("nodes") or [] if n.get("type") == "controller"), None)
    if ctrl_row and ctrl_node:
        parent = next((e for e in topo.get("edges") or [] if e.get("target") == ctrl_node["id"]), None)
        if parent:
            source = next((n for n in topo["nodes"] if n["id"] == parent["source"]), None)
            ctrl_row["connected_to"] = (source or {}).get("label")
            if parent.get("label") and ctrl_row["connected_to"]:
                ctrl_row["connected_to"] += f" · {parent['label']}"
    summary = {
        "controller_ip": controller_ip,
        "gateways": sum(1 for d in ds.get("device", []) if d.get("type") == "gateway"),
        "switches": sum(1 for d in ds.get("device", []) if d.get("type") == "switch"),
        "access_points": sum(1 for d in ds.get("device", []) if d.get("type") == "ap"),
        "other_devices": sum(1 for row in inventory if row.get("type") == "other"),
        "networks": len(ds.get("network", [])),
        "wlans": len(ds.get("wlan", [])),
        "clients": len(clients),
    }
    checklist = []
    if managed is not None:
        checklist = [{"key": item.item_key, "done": item.done, "note": item.note, "updated_by": item.updated_by,
                      "updated_at": item.updated_at}
                     for item in db.scalars(select(SiteReviewItem).where(
                         SiteReviewItem.managed_site_id == managed.id).order_by(SiteReviewItem.id)).all()]
    quality = quality_report(db, site_id, managed_site_id) if "quality" in chapters else None
    site_name = (managed.name if managed else None) or (site or {}).get("name") or "Omada"
    connections = []
    nodes_by_id = {n["id"]: n for n in topo["nodes"]}
    for edge in topo["edges"]:
        source = nodes_by_id.get(edge["source"]) or {}
        target = nodes_by_id.get(edge["target"]) or {}
        connections.append({
            "source": source.get("label") or edge["source"],
            "source_ip": (source.get("data") or {}).get("ip"),
            "target": target.get("label") or edge["target"],
            "target_ip": (target.get("data") or {}).get("ip"),
            "evidence": edge.get("evidence"),
            "label": edge.get("label"),
        })
    return {
        "title": f"Network documentation – {site_name}",
        "generated_at": datetime.now(timezone.utc),
        "app_version": __version__,
        "chapters": chapters,
        "chapter_titles": {c: CHAPTERS[c] for c in chapters},
        "site": site,
        "site_manual": manual("site", site_id) if site_id else {},
        "managed_site": None if managed is None else {
            "id": managed.id, "name": managed.name, "location": managed.location, "contact": managed.contact,
            "status": managed.status, "review_status": managed.review_status, "review_notes": managed.review_notes,
            "reviewed_by": managed.reviewed_by, "reviewed_at": managed.reviewed_at,
            "connection_mode": managed.connection_mode, "host": managed.host,
            "last_sync_at": managed.last_sync_at,
        },
        "checklist": checklist,
        "quality": quality,
        "connections": connections,
        "port_profiles": ds.get("port_profile", []),
        "controller": controller,
        "controller_ip": controller_ip,
        "inventory": inventory,
        "summary": summary,
        "snapshot": {"id": snapshot.id, "created_at": snapshot.created_at, "checksum": snapshot.checksum[:12],
                     "source": snapshot.source} if snapshot else None,
        "last_sync": {"id": last_sync.id, "finished_at": last_sync.finished_at,
                      "status": last_sync.status} if last_sync else None,
        "anonymized": anonymize_clients,
        "devices": sorted(ds.get("device", []), key=lambda d: ({"gateway": 0, "switch": 1, "ap": 2}.get(d.get("type"), 3),
                                                              d.get("name") or "")),
        "networks": sorted(ds.get("network", []), key=lambda n: n.get("vlan_id") or 0),
        "wlans": ds.get("wlan", []),
        "wans": ds.get("wan", []),
        "switches": switches,
        "ports_by_switch": ports_by_switch,
        "acl_rules": acl_rules,
        "matrix": analysis["matrix"],
        "nat_rules": ds.get("nat_rule", []),
        "routes": ds.get("route", []),
        "vpns": ds.get("vpn", []),
        "ip_groups": ds.get("ip_group", []),
        "clients": sorted(clients, key=lambda c: (c.get("network_name") or "", c.get("name") or "")),
        "topology": topo,
        "documents": docs,
        "dhcp_reservations": dhcp_reservations,
        "changes": changes,
        "change_days": change_days,
    }
