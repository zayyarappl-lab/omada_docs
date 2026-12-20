"""Network overview graph.

Edges are only created from positive evidence:
* ``api``    – uplink reported by the controller (device uplinkDeviceMac / client switch port / AP)
* ``lldp``   – LLDP neighbour information on a switch port
* ``manual`` – a manual "connected_to" relationship
* ``derived``– logical relations computed from configuration (e.g. VLAN ↔ SSID, gateway ↔ WAN)

Devices without such evidence are listed as unresolved – connections are never guessed.
"""

from __future__ import annotations

from typing import Any

from app.omada.parsers import norm_mac

ROLE_CATEGORIES = {
    "server": ("server", "nas", "synology", "qnap", "proxmox", "esxi", "unraid", "truenas", "iobroker",
               "home assistant", "pi-hole", "pihole", "web server"),
    "camera": ("camera", "cam ", "reolink", "hikvision", "dahua", "axis", "doorbell"),
    "iot": ("shelly", "tasmota", "sonoff", "thermostat", "tado", "hue", "plug", "sensor", "vacuum", "roborock",
            "esp", "iot"),
}


def client_role(c: dict[str, Any], manual: dict[str, Any] | None = None) -> str | None:
    """Rough role classification used only for icons/grouping (marked as derived)."""
    text = " ".join(str(x or "") for x in (c.get("name"), c.get("vendor"), c.get("hostname"), c.get("network_name"),
                                           (manual or {}).get("display_name"),
                                           " ".join((manual or {}).get("tags") or []))).lower()
    for role, needles in ROLE_CATEGORIES.items():
        if any(n in text for n in needles):
            return role
    return None


def build_topology(dataset: dict[str, list[dict[str, Any]]], site_id: str | None,
                   manual: dict[tuple[str, str], dict[str, Any]], relationships: list[dict[str, Any]],
                   include_clients: str = "important") -> dict[str, Any]:
    """Return {nodes, edges, unresolved, notes}.

    include_clients: ``none`` | ``important`` (wired clients and documented/classified clients) | ``all``.
    """

    def items(kind: str) -> list[dict[str, Any]]:
        return [e for e in dataset.get(kind, []) if site_id is None or e.get("site_id") == site_id]

    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    notes: list[str] = []

    def add_node(nid: str, ntype: str, label: str, **data: Any) -> None:
        nodes.setdefault(nid, {"id": nid, "type": ntype, "label": label, "data": data})

    def add_edge(src: str, dst: str, source: str, label: str | None = None, **data: Any) -> None:
        if src in nodes and dst in nodes:
            eid = f"{src}->{dst}:{source}"
            if not any(e["id"] == eid for e in edges):
                edges.append({"id": eid, "source": src, "target": dst, "evidence": source, "label": label,
                              "data": data})

    devices = items("device")
    by_mac = {d["mac"]: d for d in devices if d.get("mac")}
    wans = items("wan")
    gateways = [d for d in devices if d.get("type") == "gateway"]

    if wans or gateways:
        add_node("internet", "internet", "Internet", wans=[{"name": w.get("name"), "status": w.get("status"),
                                                            "type": w.get("type"), "isp": w.get("isp")} for w in wans])
    for d in devices:
        m = manual.get(("device", d["mac"])) or {}
        add_node(f"device:{d['mac']}", d.get("type") or "device", m.get("display_name") or d.get("name") or d["mac"],
                 mac=d["mac"], model=d.get("model"), ip=d.get("ip"), status=d.get("status"),
                 location=m.get("location"), key=d["mac"])

    for g in gateways:
        if wans:
            up = [w for w in wans if w.get("status") == "connected"]
            add_edge("internet", f"device:{g['mac']}", "derived",
                     ", ".join(w.get("name") or "WAN" for w in (up or wans)),
                     note="WAN ports configured on the gateway")

    for d in devices:
        if d.get("type") == "gateway":
            continue
        up = d.get("uplink_device_mac")
        if up and up in by_mac:
            add_edge(f"device:{up}", f"device:{d['mac']}", "api",
                     f"Port {d['uplink_port']}" if d.get("uplink_port") else None,
                     speed=d.get("uplink_speed"), port=d.get("uplink_port"))
        elif up:
            unresolved.append({"object_type": "device", "object_key": d["mac"], "name": d.get("name"),
                               "reason": f"Uplink device {up} is not part of the collected data"})
        else:
            unresolved.append({"object_type": "device", "object_key": d["mac"], "name": d.get("name"),
                               "reason": "The controller does not report an uplink for this device"})

    # LLDP neighbours on switch ports that point to known devices.
    # The switch that reports the neighbour is the local side of the cable. Direction follows
    # device role so the diagram reads gateway → switch → access point.
    port_counts: dict[str, int] = {}
    for p in items("switch_port"):
        mac = p.get("switch_mac")
        if mac:
            port_counts[mac] = port_counts.get(mac, 0) + 1

    def lldp_ends(local: dict[str, Any], neighbor: dict[str, Any], port: Any) -> tuple[str, str]:
        local_id, neigh_id = f"device:{local['mac']}", f"device:{neighbor['mac']}"
        local_type, neigh_type = local.get("type"), neighbor.get("type")
        if neigh_type == "gateway" and local_type != "gateway":
            return neigh_id, local_id
        if local_type == "gateway" and neigh_type != "gateway":
            return local_id, neigh_id
        if local_type == "switch" and neigh_type == "ap":
            return local_id, neigh_id
        if local_type == "ap" and neigh_type == "switch":
            return neigh_id, local_id
        if local_type == "switch" and neigh_type == "switch":
            local_ports, neigh_ports = port_counts.get(local["mac"], 0), port_counts.get(neighbor["mac"], 0)
            if local_ports and neigh_ports and local_ports != neigh_ports:
                # The larger switch is treated as the upstream device.
                return (local_id, neigh_id) if local_ports > neigh_ports else (neigh_id, local_id)
            try:
                port_num = int(port)
            except (TypeError, ValueError):
                port_num = 99
            # Port 1 is the usual uplink when both switches report the same size.
            return (neigh_id, local_id) if port_num <= 1 else (local_id, neigh_id)
        return local_id, neigh_id

    for p in items("switch_port"):
        lldp = p.get("lldp") or {}
        chassis = norm_mac(lldp.get("chassis_id"))
        switch_mac = norm_mac(p.get("switch_mac")) or p.get("switch_mac")
        if chassis and chassis in by_mac and switch_mac in by_mac and chassis != switch_mac:
            src, dst = lldp_ends(by_mac[switch_mac], by_mac[chassis], p.get("port"))
            if not any({e["source"], e["target"]} == {src, dst} for e in edges):
                remote = lldp.get("port_id")
                add_edge(src, dst, "lldp", f"Port {p.get('port')}", port=p.get("port"), remote_port=remote)

    clients = items("client")
    if include_clients != "none":
        for c in clients:
            m = manual.get(("client", c["mac"])) or {}
            role = client_role(c, m)
            wired = c.get("connection_type") == "wired"
            if include_clients == "important" and not (wired or role or m):
                continue
            add_node(f"client:{c['mac']}", "client", m.get("display_name") or c.get("name") or c["mac"],
                     mac=c["mac"], ip=c.get("ip"), role=role, role_source="derived" if role else None,
                     network=c.get("network_name"), vlan_id=c.get("vlan_id"), wireless=not wired,
                     ssid=c.get("ssid"), key=c["mac"])
            parent = c.get("connected_device_mac")
            if parent and parent in by_mac:
                label = f"Port {c['port']}" if wired and c.get("port") is not None else (c.get("ssid") or None)
                add_edge(f"device:{parent}", f"client:{c['mac']}", "api", label, wireless=not wired)

    # manual connections
    for r in relationships:
        if r.get("relation") != "connected_to":
            continue
        def nid(t: str, k: str) -> str | None:
            if t in ("device", "client"):
                return f"{t}:{k}"
            if t == "location":
                add_node(f"location:{k}", "location", k)
                return f"location:{k}"
            return None
        a, b = nid(r["source_type"], r["source_key"]), nid(r["target_type"], r["target_key"])
        if a and b and a in nodes and b in nodes:
            add_edge(a, b, "manual", r.get("description"), relationship_id=r["id"])

    # logical VLAN segmentation
    networks = items("network")
    segmentation = []
    for n in networks:
        m = manual.get(("network", n["key"])) or {}
        segmentation.append({
            "id": n["key"], "name": m.get("display_name") or n.get("name"), "vlan_id": n.get("vlan_id"),
            "subnet": n.get("subnet"), "gateway": n.get("gateway"),
            "guest": any(w.get("guest") and w.get("network_id") == n["key"] for w in items("wlan")),
            "ssids": [w.get("ssid") for w in items("wlan") if w.get("network_id") == n["key"]],
            "client_count": sum(1 for c in clients if c.get("network_id") == n["key"]),
            "description": m.get("description"),
        })

    # Cloud controllers often omit uplinkDeviceMac. When the site has one gateway and a
    # switch still has no upstream device, attach that switch to the gateway as a derived
    # site-LAN link so the diagram stays connected. The note records that this is inferred.
    if len(gateways) == 1:
        gateway_id = f"device:{gateways[0]['mac']}"
        parented = {e["target"] for e in edges}
        inferred = []
        for d in devices:
            if d.get("type") != "switch":
                continue
            nid = f"device:{d['mac']}"
            if nid not in parented:
                add_edge(gateway_id, nid, "derived", "Site LAN",
                         note="No uplink was reported; attached to the only gateway on this site")
                inferred.append(d.get("name") or d["mac"])
        if inferred:
            notes.append("These switches had no reported uplink and were attached to the only gateway on the site: "
                         + ", ".join(inferred) + ". Confirm the physical cabling.")

    parents = {e["target"] for e in edges if str(e["source"]).startswith(("device:", "internet"))}
    linked = set()
    for e in edges:
        for end in (e["source"], e["target"]):
            if str(end).startswith("device:"):
                linked.add(end)
    kept = []
    for u in unresolved:
        nid = f"device:{u['object_key']}"
        if nid in parents:
            continue
        if nid in linked:
            u = {**u, "reason": "Downstream neighbours were found via LLDP, but the controller does not report "
                                "this device's uplink"}
        kept.append(u)
    unresolved = kept

    if unresolved:
        notes.append("Some devices have no reported uplink. Their physical connection is unknown and is therefore "
                     "not drawn.")
    notes.append("Lines show logical connections reported by the controller (uplinks, client attachment points). "
                 "The physical cabling may differ, e.g. when unmanaged switches are in between.")
    return {"nodes": list(nodes.values()), "edges": edges, "unresolved": unresolved, "notes": notes,
            "segmentation": segmentation}


_DEVICE_TYPES = {"gateway", "switch", "ap"}


def _node_id(node: dict[str, Any]) -> str:
    mac = node.get("mac") or "unknown"
    kind = node.get("type") or "device"
    if kind in _DEVICE_TYPES:
        return f"device:{mac}"
    if kind == "clientGroup":
        return f"clients:{mac}"
    if kind == "omada controller":
        return f"controller:{mac}"
    return f"{kind}:{mac}"


def graph_from_omada(record: dict[str, Any], include_clients: str = "important",
                     manual: dict[tuple[str, str], dict[str, Any]] | None = None) -> dict[str, Any]:
    """Turn the controller topology tree into the Network Overview graph."""
    manual = manual or {}
    nodes: dict[str, dict[str, Any]] = {}
    edges: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []

    def add_node(node: dict[str, Any]) -> str:
        nid = _node_id(node)
        kind = node.get("type") or "device"
        mac = node.get("mac")
        documented = manual.get(("device", mac)) or {}
        if kind == "clientGroup":
            label = f"{node.get('client_count') or 0} clients"
            ntype = "client"
        elif kind == "omada controller":
            label = documented.get("display_name") or node.get("name") or "Omada Controller"
            ntype = "controller"
        elif kind == "other":
            label = documented.get("display_name") or node.get("name") or mac
            ntype = "other"
        else:
            label = documented.get("display_name") or node.get("name") or mac
            ntype = kind if kind in _DEVICE_TYPES else "device"
        status = "offline" if node.get("disconnected") else "online"
        nodes[nid] = {"id": nid, "type": ntype, "label": label, "data": {
            "mac": mac, "model": node.get("model"), "ip": node.get("ip"), "status": status,
            "client_count": node.get("client_count"), "key": mac, "location": documented.get("location"),
        }}
        return nid

    def walk(node: dict[str, Any], parent_id: str | None) -> None:
        kind = node.get("type")
        if kind == "clientGroup" and include_clients == "none":
            return
        nid = add_node(node)
        if parent_id:
            if node.get("wireless"):
                label = f"Mesh {node['rssi']} dBm" if node.get("rssi") is not None else "Mesh"
                evidence = "mesh"
            else:
                parent_port, device_port = node.get("uplink_port"), node.get("device_port")
                if parent_port and device_port:
                    label = f"Port {parent_port} → {device_port}"
                elif parent_port or device_port:
                    label = f"Port {parent_port or device_port}"
                else:
                    label = None
                evidence = "api"
            edges.append({"id": f"{parent_id}->{nid}:{evidence}", "source": parent_id, "target": nid,
                          "evidence": evidence, "label": label, "data": {}})
        device_children = [c for c in node.get("successors") or [] if c.get("type") != "clientGroup"]
        if parent_id is None and kind in _DEVICE_TYPES and kind != "gateway" and not device_children:
            unresolved.append({"object_type": "device", "object_key": node.get("mac"), "name": node.get("name"),
                               "reason": "The Omada topology does not place this device under an uplink"})
        for child in node.get("successors") or []:
            walk(child, nid)

    for root in record.get("roots") or []:
        walk(root, None)

    notes = ["This diagram is the topology reported by the Omada controller."]
    if any(e["evidence"] == "mesh" for e in edges):
        notes.append("Dashed links marked Mesh are wireless uplinks between access points.")
    if unresolved:
        notes.append("Devices shown without an uplink are listed by the controller outside the main tree.")
    return {"nodes": list(nodes.values()), "edges": edges, "unresolved": unresolved, "notes": notes}


def resolve_topology(dataset: dict[str, list[dict[str, Any]]], site_id: str | None,
                     manual: dict[tuple[str, str], dict[str, Any]], relationships: list[dict[str, Any]],
                     include_clients: str = "important") -> dict[str, Any]:
    """Prefer the controller topology collected during synchronisation."""
    fallback = build_topology(dataset, site_id, manual, relationships, include_clients)
    records = [t for t in dataset.get("topology", []) if site_id is None or t.get("site_id") == site_id]
    if not records or not any(r.get("roots") for r in records):
        return fallback
    nodes, edges, unresolved, notes = [], [], [], []
    for record in records:
        graph = graph_from_omada(record, include_clients, manual)
        nodes.extend(graph["nodes"])
        edges.extend(graph["edges"])
        unresolved.extend(graph["unresolved"])
        notes.extend(graph["notes"])
    # Keep one copy of the shared notes when several controller sites are merged.
    unique_notes = list(dict.fromkeys(notes))
    return {"nodes": nodes, "edges": edges, "unresolved": unresolved, "notes": unique_notes,
            "segmentation": fallback["segmentation"]}
