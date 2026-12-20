"""Topology direction from LLDP and export report completeness."""

from app.omada.parsers import parse_topology
from app.services.export.svg import topology_svg
from app.services.topology import build_topology, graph_from_omada

from .conftest import ADMIN
from .test_api import login


def test_lldp_draws_switch_above_access_point():
    dataset = {
        "device": [
            {"mac": "AA-AA-AA-AA-AA-01", "name": "Core", "type": "switch"},
            {"mac": "AA-AA-AA-AA-AA-02", "name": "Access", "type": "switch"},
            {"mac": "AA-AA-AA-AA-AA-03", "name": "Lobby AP", "type": "ap"},
        ],
        "switch_port": [
            {"switch_mac": "AA-AA-AA-AA-AA-02", "port": 1,
             "lldp": {"chassis_id": "AA-AA-AA-AA-AA-01", "port_id": "1/0/8"}},
            {"switch_mac": "AA-AA-AA-AA-AA-02", "port": 2,
             "lldp": {"chassis_id": "AA-AA-AA-AA-AA-03", "port_id": "AA-AA-AA-AA-AA-03"}},
            *[{"switch_mac": "AA-AA-AA-AA-AA-01", "port": n} for n in range(1, 9)],
            *[{"switch_mac": "AA-AA-AA-AA-AA-02", "port": n} for n in range(3, 6)],
        ],
    }
    topo = build_topology(dataset, None, {}, [], include_clients="none")
    edges = {(e["source"], e["target"], e["evidence"]) for e in topo["edges"]}
    assert ("device:AA-AA-AA-AA-AA-01", "device:AA-AA-AA-AA-AA-02", "lldp") in edges
    assert ("device:AA-AA-AA-AA-AA-02", "device:AA-AA-AA-AA-AA-03", "lldp") in edges
    unresolved = {u["name"] for u in topo["unresolved"]}
    assert "Lobby AP" not in unresolved
    assert "Access" not in unresolved
    svg = topology_svg(topo)
    assert "<path " in svg
    assert "Lobby AP" in svg


def test_omada_topology_keeps_controller_parent_order():
    payload = {"topologyArray": [{
        "type": "switch", "name": "SG2210P", "mac": "0C-EF-15-EF-C6-5C",
        "successors": [{
            "type": "switch", "name": "SG2428p", "mac": "A8-29-48-EA-FA-7B",
            "wiredUpInfo": {"port": {"port": "8"}, "upLinkPort": {"port": "1"}},
            "successors": [{
                "type": "ap", "name": "AP-2 no 2", "mac": "D8-44-89-16-FE-CE",
                "wiredUpInfo": {"upLinkPort": {"port": "5"}},
                "successors": [{
                    "type": "ap", "name": "Teacher", "mac": "14-EB-B6-7B-E2-42",
                    "wirelessUpInfo": {"rssi": -78},
                }],
            }],
        }],
    }]}
    record = parse_topology({"api": "v3", "payload": payload}, "site-1")
    graph = graph_from_omada(record, include_clients="none")
    edges = {(e["source"], e["target"], e["evidence"]) for e in graph["edges"]}
    assert ("device:0C-EF-15-EF-C6-5C", "device:A8-29-48-EA-FA-7B", "api") in edges
    assert ("device:A8-29-48-EA-FA-7B", "device:D8-44-89-16-FE-CE", "api") in edges
    assert ("device:D8-44-89-16-FE-CE", "device:14-EB-B6-7B-E2-42", "mesh") in edges


def test_export_includes_every_chapter_and_site_record(client, admin):
    login(client, ADMIN["username"], ADMIN["password"])
    options = client.get("/api/export/options").json()
    assert "clients" in options["default_chapters"]
    assert "review" in options["default_chapters"]
    assert "quality" in options["default_chapters"]
    html = client.get("/api/export?format=html&anonymize=false")
    assert html.status_code == 200, html.text[:300]
    text = html.text
    assert "Site and controller" in text
    assert "Device address list" in text
    assert "Controller IP" in text
    assert "Connection list" in text
    assert "Items to check" in text
    assert "Connected clients" in text
    assert "Switch ports" in text
    assert "DHCP reservations" in text
    assert "Synology NAS" in text
    assert "192.168.20.5" in text
    csv = client.get("/api/export?format=csv&table=inventory")
    assert csv.status_code == 200
    assert "role;name;ip;mac" in csv.text
    csv = client.get("/api/export?format=csv&table=connections")
    assert csv.status_code == 200
    assert "source;source_ip;target;target_ip;evidence" in csv.text
