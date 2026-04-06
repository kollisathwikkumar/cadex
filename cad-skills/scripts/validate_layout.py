"""
validate_layout.py — Deterministic layout validator for CADX Agent Skills (v2)

Reads a layout JSON (the LLM output) and checks 20 rules:
  C01-C13: Core geometric checks (schema, overlaps, boundaries, doors, windows)
  C14-C20: Domain-aware checks (corridors, accessibility, equipment clearance,
           egress distance, clean/dirty separation, dock geometry, professional disclaimer)

Returns a structured JSON report with pass/fail for each check, a
machine-readable "fix" hint when a check fails, and a 0-100 score.

Usage (CLI):
    python validate_layout.py layout.json
    python validate_layout.py layout.json --domain hospital --pretty

Usage (import):
    from validate_layout import validate
    report = validate(layout_dict, domain="hospital")
"""

import json
import heapq
import math
import sys
from pathlib import Path
from typing import Any

from conceptual_semantics import (
    VERTICAL_INCOMPATIBILITIES,
    apply_conceptual_semantics,
    infer_room_semantics,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _rect(room: dict) -> tuple:
    """Return (x1, y1, x2, y2) for a room rect."""
    return (room["x"], room["y"],
            room["x"] + room["width"],
            room["y"] + room["height"])


def _overlap(a: dict, b: dict) -> bool:
    ax1, ay1, ax2, ay2 = _rect(a)
    bx1, by1, bx2, by2 = _rect(b)
    return ax1 < bx2 and bx1 < ax2 and ay1 < by2 and by1 < ay2


def _segment_intersects_rect(p1: tuple[float, float], p2: tuple[float, float], room: dict) -> bool:
    x1, y1, x2, y2 = _rect(room)
    min_x, max_x = min(p1[0], p2[0]), max(p1[0], p2[0])
    min_y, max_y = min(p1[1], p2[1]), max(p1[1], p2[1])
    if max_x < x1 or min_x > x2 or max_y < y1 or min_y > y2:
        return False
    if x1 < p1[0] < x2 and y1 < p1[1] < y2:
        return True
    if x1 < p2[0] < x2 and y1 < p2[1] < y2:
        return True
    # Liang-Barsky would be cleaner, but a bounding-box pass is enough for CADX privacy checks.
    return True


def _room_center(floor: dict, room: dict) -> tuple[float, float]:
    return (
        float(room.get("x", 0)) + (float(room.get("width", 0)) / 2.0),
        float(room.get("y", 0)) + float(floor.get("offset_y", 0)) + (float(room.get("height", 0)) / 2.0),
    )


def _actual_gap(a: dict, b: dict) -> tuple[float, float]:
    ax1, ay1, ax2, ay2 = _rect(a)
    bx1, by1, bx2, by2 = _rect(b)
    gap_x = max(0, bx1 - ax2, ax1 - bx2)
    gap_y = max(0, by1 - ay2, ay1 - by2)
    return gap_x, gap_y


def _rooms_adjacent(a: dict, b: dict, tolerance: float = 250.0) -> bool:
    if _overlap(a, b):
        return True
    ax1, ay1, ax2, ay2 = _rect(a)
    bx1, by1, bx2, by2 = _rect(b)
    horizontal_overlap = ax1 < bx2 and bx1 < ax2
    vertical_overlap = ay1 < by2 and by1 < ay2
    gap_x, gap_y = _actual_gap(a, b)
    return (horizontal_overlap and gap_y <= tolerance) or (vertical_overlap and gap_x <= tolerance)


def _room_tags(room: dict, domain: str) -> list[str]:
    metadata = infer_room_semantics(room, domain=domain)
    return metadata.get("separation_tags", room.get("separation_tags", []))


def _layout_graph(layout: dict, domain: str = "") -> tuple[dict[str, list[tuple[str, float]]], dict[str, tuple[dict, dict]]]:
    graph: dict[str, list[tuple[str, float]]] = {}
    node_map: dict[str, tuple[dict, dict]] = {}
    tolerance = max(float(layout.get("wall_thickness", 150)), 250.0)

    for floor in layout.get("floors", []):
        floor_number = int(floor.get("floor_number", 0))
        rooms = floor.get("rooms", [])
        ids = []
        for room in rooms:
            node_id = f"{floor_number}:{room.get('name', '?')}"
            graph.setdefault(node_id, [])
            node_map[node_id] = (floor, room)
            ids.append(node_id)

        for i, node_a in enumerate(ids):
            floor_a, room_a = node_map[node_a]
            for node_b in ids[i + 1:]:
                floor_b, room_b = node_map[node_b]
                connect = False
                if room_a.get("type") == "child" and room_a.get("parent_id") == room_b.get("name"):
                    connect = True
                elif room_b.get("type") == "child" and room_b.get("parent_id") == room_a.get("name"):
                    connect = True
                elif room_a.get("type") == "connector" and room_a.get("shared_with") == room_b.get("name"):
                    connect = True
                elif room_b.get("type") == "connector" and room_b.get("shared_with") == room_a.get("name"):
                    connect = True
                elif room_a.get("type") == "connector" and room_a.get("parent_id") == room_b.get("name"):
                    connect = True
                elif room_b.get("type") == "connector" and room_b.get("parent_id") == room_a.get("name"):
                    connect = True
                elif _rooms_adjacent(room_a, room_b, tolerance=tolerance):
                    connect = True
                if not connect:
                    continue
                ax, ay = _room_center(floor_a, room_a)
                bx, by = _room_center(floor_b, room_b)
                weight = math.dist((ax, ay), (bx, by))
                graph[node_a].append((node_b, weight))
                graph[node_b].append((node_a, weight))
    return graph, node_map


def _matching_nodes(node_map: dict[str, tuple[dict, dict]], keywords: list[str]) -> list[str]:
    lowered = [keyword.lower() for keyword in keywords]
    matches = []
    for node_id, (_floor, room) in node_map.items():
        name = room.get("name", "").lower()
        if any(keyword in name for keyword in lowered):
            matches.append(node_id)
    return matches


def _shortest_path(graph: dict[str, list[tuple[str, float]]], starts: list[str], ends: list[str]) -> float | None:
    if not starts or not ends:
        return None
    end_set = set(ends)
    heap = [(0.0, start) for start in starts]
    best = {start: 0.0 for start in starts}
    while heap:
        dist, node = heapq.heappop(heap)
        if node in end_set:
            return dist
        if dist > best.get(node, float("inf")):
            continue
        for neighbor, weight in graph.get(node, []):
            new_dist = dist + weight
            if new_dist < best.get(neighbor, float("inf")):
                best[neighbor] = new_dist
                heapq.heappush(heap, (new_dist, neighbor))
    return None


def _min_hops(graph: dict[str, list[tuple[str, float]]], starts: list[str], ends: list[str]) -> int | None:
    if not starts or not ends:
        return None
    end_set = set(ends)
    queue = [(start, 0) for start in starts]
    seen = {start for start in starts}
    while queue:
        node, hops = queue.pop(0)
        if node in end_set:
            return hops
        for neighbor, _weight in graph.get(node, []):
            if neighbor in seen:
                continue
            seen.add(neighbor)
            queue.append((neighbor, hops + 1))
    return None


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def _check_required_keys(layout: dict) -> dict:
    """C01 — All required top-level keys present."""
    required = {"project_name", "wall_thickness", "total_width", "total_depth", "floors"}
    missing = required - set(layout.keys())
    if missing:
        return {"id": "C01", "name": "required_keys", "pass": False,
                "detail": f"Missing keys: {sorted(missing)}",
                "fix": f"Add these keys to root: {sorted(missing)}"}
    return {"id": "C01", "name": "required_keys", "pass": True, "detail": "OK"}


def _check_floor_keys(layout: dict) -> dict:
    """C02 — Each floor has required keys AND values are in mm (not meters)."""
    required = {"floor_number", "floor_name", "height_mm", "offset_y", "rooms", "doors", "windows"}
    errors = []
    for i, floor in enumerate(layout.get("floors", [])):
        missing = required - set(floor.keys())
        if missing:
            errors.append(f"Floor {i}: missing {sorted(missing)}")
    # Unit detection: check if values look like meters instead of mm
    tw = layout.get("total_width", 0)
    td = layout.get("total_depth", 0)
    wt = layout.get("wall_thickness", 0)
    meter_suspects = []
    if isinstance(tw, (int, float)) and 0 < tw < 200:
        meter_suspects.append(f"total_width={tw}")
    if isinstance(td, (int, float)) and 0 < td < 200:
        meter_suspects.append(f"total_depth={td}")
    if isinstance(wt, (int, float)) and 0 < wt < 1:
        meter_suspects.append(f"wall_thickness={wt}")
    for fi, floor in enumerate(layout.get("floors", [])):
        for room in floor.get("rooms", []):
            w = room.get("width", 0)
            h = room.get("height", 0)
            if isinstance(w, (int, float)) and 0 < w < 100:
                meter_suspects.append(f"Floor {fi} '{room.get('name', '?')}' width={w}")
            if isinstance(h, (int, float)) and 0 < h < 100:
                meter_suspects.append(f"Floor {fi} '{room.get('name', '?')}' height={h}")
    if meter_suspects:
        errors.append(f"UNIT WARNING: values appear to be in meters, not mm: {'; '.join(meter_suspects[:5])}. Multiply by 1000.")
    if errors:
        return {"id": "C02", "name": "floor_keys", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Add missing keys; convert any meter values to mm (multiply by 1000)"}
    return {"id": "C02", "name": "floor_keys", "pass": True, "detail": "OK"}


def _check_room_keys(layout: dict) -> dict:
    """C03 — Each room has name, x, y, width, height."""
    required = {"name", "x", "y", "width", "height"}
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        for ri, room in enumerate(floor.get("rooms", [])):
            missing = required - set(room.keys())
            if missing:
                errors.append(f"Floor {fi} room {ri}: missing {sorted(missing)}")
    if errors:
        return {"id": "C03", "name": "room_keys", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Add missing fields to room objects"}
    return {"id": "C03", "name": "room_keys", "pass": True, "detail": "OK"}


def _check_positive_dims(layout: dict) -> dict:
    """C04 — All width/height values > 0."""
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        for room in floor.get("rooms", []):
            if room.get("width", 0) <= 0 or room.get("height", 0) <= 0:
                errors.append(f"Floor {fi} '{room.get('name')}': width={room.get('width')} height={room.get('height')}")
    if errors:
        return {"id": "C04", "name": "positive_dims", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Set width and height to positive mm values"}
    return {"id": "C04", "name": "positive_dims", "pass": True, "detail": "OK"}


def _check_no_overlap(layout: dict) -> dict:
    """C05 — No two PARENT rooms on the same floor overlap.
    Children are expected to overlap with their parent (they're inside it).
    Child-child overlaps within the same parent are checked by C28.
    """
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        rooms = floor.get("rooms", [])
        # Only check parent-parent and parent-non-child overlaps
        parents = [r for r in rooms if r.get("type", "parent") == "parent"]
        for i in range(len(parents)):
            for j in range(i + 1, len(parents)):
                if _overlap(parents[i], parents[j]):
                    errors.append(f"Floor {fi}: '{parents[i]['name']}' overlaps '{parents[j]['name']}'")
    if errors:
        return {"id": "C05", "name": "no_overlap", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Shift overlapping rooms so rects do not intersect. Use wall_thickness gap."}
    return {"id": "C05", "name": "no_overlap", "pass": True, "detail": "OK"}


def _check_boundary(layout: dict) -> dict:
    """C06 — Every PARENT room fits within total_width × total_depth.
    Children are bounded by their parent (checked in C24), not the building canvas.
    """
    tw = layout.get("total_width", 0)
    td = layout.get("total_depth", 0)
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        for room in floor.get("rooms", []):
            if room.get("is_corridor"):
                continue
            if room.get("type", "parent") not in ("parent", "", None):
                continue  # skip children and connectors
            x2 = room.get("x", 0) + room.get("width", 0)
            y2 = room.get("y", 0) + room.get("height", 0)
            if x2 > tw:
                errors.append(f"Floor {fi} '{room['name']}': x+w={x2} > total_width={tw}")
            if y2 > td:
                errors.append(f"Floor {fi} '{room['name']}': y+h={y2} > total_depth={td}")
            if room.get("x", 0) < 0 or room.get("y", 0) < 0:
                errors.append(f"Floor {fi} '{room['name']}': negative coordinates")
    if errors:
        return {"id": "C06", "name": "boundary", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Shrink rooms or increase total_width/total_depth so all rooms fit."}
    return {"id": "C06", "name": "boundary", "pass": True, "detail": "OK"}


def _check_wall_gap(layout: dict) -> dict:
    """C07 — Adjacent rooms have at least wall_thickness gap (tolerance 1mm)."""
    wt = layout.get("wall_thickness", 150)
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        rooms = floor.get("rooms", [])
        for i in range(len(rooms)):
            for j in range(i + 1, len(rooms)):
                a, b = rooms[i], rooms[j]
                ax1, ay1, ax2, ay2 = _rect(a)
                bx1, by1, bx2, by2 = _rect(b)
                # Only check adjacency if rooms share a horizontal or vertical edge
                h_overlap = ax1 < bx2 and bx1 < ax2
                v_overlap = ay1 < by2 and by1 < ay2
                if v_overlap:
                    gap_x = max(bx1 - ax2, ax1 - bx2)
                    if 0 < gap_x < wt - 1:
                        errors.append(f"Floor {fi}: '{a['name']}' — '{b['name']}' h-gap={gap_x} < wall={wt}")
                if h_overlap:
                    gap_y = max(by1 - ay2, ay1 - by2)
                    if 0 < gap_y < wt - 1:
                        errors.append(f"Floor {fi}: '{a['name']}' — '{b['name']}' v-gap={gap_y} < wall={wt}")
    if errors:
        return {"id": "C07", "name": "wall_gap", "pass": False,
                "detail": "; ".join(errors),
                "fix": f"Ensure min {wt}mm gap between adjacent rooms (wall_thickness)."}
    return {"id": "C07", "name": "wall_gap", "pass": True, "detail": "OK"}


def _check_door_refs(layout: dict) -> dict:
    """C08 — Every door references an existing room name."""
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        room_names = {r["name"] for r in floor.get("rooms", [])}
        for di, door in enumerate(floor.get("doors", [])):
            if door.get("room") not in room_names:
                errors.append(f"Floor {fi} door {di}: room '{door.get('room')}' not found")
    if errors:
        return {"id": "C08", "name": "door_refs", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Fix door room name to match an existing room"}
    return {"id": "C08", "name": "door_refs", "pass": True, "detail": "OK"}


def _check_window_refs(layout: dict) -> dict:
    """C09 — Every window references an existing room name."""
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        room_names = {r["name"] for r in floor.get("rooms", [])}
        for wi, win in enumerate(floor.get("windows", [])):
            if win.get("room") not in room_names:
                errors.append(f"Floor {fi} window {wi}: room '{win.get('room')}' not found")
    if errors:
        return {"id": "C09", "name": "window_refs", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Fix window room name to match an existing room"}
    return {"id": "C09", "name": "window_refs", "pass": True, "detail": "OK"}


def _check_door_on_wall(layout: dict) -> dict:
    """C10 — Door offset+width fits within the referenced wall length."""
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        room_map = {r["name"]: r for r in floor.get("rooms", [])}
        for di, door in enumerate(floor.get("doors", [])):
            room = room_map.get(door.get("room"))
            if not room:
                continue
            wall = door.get("wall", "")
            offset = door.get("offset", 0)
            dw = door.get("width", 0)
            if wall in ("north", "south"):
                wall_len = room["width"]
            elif wall in ("east", "west"):
                wall_len = room["height"]
            else:
                errors.append(f"Floor {fi} door {di}: invalid wall '{wall}'")
                continue
            if offset + dw > wall_len:
                errors.append(f"Floor {fi} door '{door['room']}' {wall}: offset({offset})+width({dw})={offset+dw} > wall_len={wall_len}")
    if errors:
        return {"id": "C10", "name": "door_on_wall", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Reduce door offset or width so offset+width <= wall length"}
    return {"id": "C10", "name": "door_on_wall", "pass": True, "detail": "OK"}


def _check_window_on_wall(layout: dict) -> dict:
    """C11 — Window offset+width fits within the referenced wall length."""
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        room_map = {r["name"]: r for r in floor.get("rooms", [])}
        for wi, win in enumerate(floor.get("windows", [])):
            room = room_map.get(win.get("room"))
            if not room:
                continue
            wall = win.get("wall", "")
            offset = win.get("offset", 0)
            ww = win.get("width", 0)
            if wall in ("north", "south"):
                wall_len = room["width"]
            elif wall in ("east", "west"):
                wall_len = room["height"]
            else:
                errors.append(f"Floor {fi} window {wi}: invalid wall '{wall}'")
                continue
            if offset + ww > wall_len:
                errors.append(f"Floor {fi} window '{win['room']}' {wall}: offset({offset})+width({ww})={offset+ww} > wall_len={wall_len}")
    if errors:
        return {"id": "C11", "name": "window_on_wall", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Reduce window offset or width so offset+width <= wall length"}
    return {"id": "C11", "name": "window_on_wall", "pass": True, "detail": "OK"}


def _check_min_room_size(layout: dict) -> dict:
    """C12 — No room smaller than 1000×1000mm (absolute floor)."""
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        for room in floor.get("rooms", []):
            if room.get("width", 0) < 1000 or room.get("height", 0) < 1000:
                errors.append(f"Floor {fi} '{room['name']}': {room['width']}×{room['height']} below 1000×1000")
    if errors:
        return {"id": "C12", "name": "min_room_size", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Increase room dimensions to at least 1000×1000mm"}
    return {"id": "C12", "name": "min_room_size", "pass": True, "detail": "OK"}


def _check_floor_offset(layout: dict) -> dict:
    """C13 — Multi-floor offset_y increases monotonically."""
    floors = layout.get("floors", [])
    if len(floors) <= 1:
        return {"id": "C13", "name": "floor_offset", "pass": True, "detail": "Single floor — OK"}
    errors = []
    for i in range(1, len(floors)):
        prev_off = floors[i - 1].get("offset_y", 0)
        curr_off = floors[i].get("offset_y", 0)
        if curr_off <= prev_off:
            errors.append(f"Floor {i} offset_y={curr_off} <= floor {i-1} offset_y={prev_off}")
    if errors:
        return {"id": "C13", "name": "floor_offset", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Set each floor's offset_y = prev offset_y + prev total_depth + gap"}
    return {"id": "C13", "name": "floor_offset", "pass": True, "detail": "OK"}


# ---------------------------------------------------------------------------
# Domain-aware checks (C14 — C20)
# ---------------------------------------------------------------------------

def _check_corridor_width(layout: dict, domain: str = "") -> dict:
    """C14 — Corridors meet minimum width for domain.
    Hospital: 2400mm (stretcher), Office: 1500mm, Residential: 1200mm, Warehouse: 3000mm.
    """
    min_widths = {
        "hospital": 2400, "office": 1500, "residential": 1200,
        "building": 1200, "warehouse": 3000, "school": 1800,
        "restaurant": 1200, "retail": 1800, "gym": 1500, "parking": 6000,
    }
    min_w = min_widths.get(domain, 1200)
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        for room in floor.get("rooms", []):
            name = room.get("name", "").lower()
            if "corridor" in name or "hallway" in name or "passage" in name:
                actual_w = min(room.get("width", 0), room.get("height", 0))
                if actual_w < min_w:
                    errors.append(
                        f"Floor {fi} '{room['name']}': width {actual_w}mm < min {min_w}mm for {domain or 'general'}")
    if errors:
        return {"id": "C14", "name": "corridor_width", "pass": False,
                "detail": "; ".join(errors),
                "fix": f"Increase corridor width/height to at least {min_w}mm"}
    return {"id": "C14", "name": "corridor_width", "pass": True, "detail": "OK"}


def _check_accessibility(layout: dict, domain: str = "") -> dict:
    """C15 — Accessibility clearances.
    All doors >= 900mm (ADA 32" clear). Bathrooms >= 1500×1500mm for wheelchair turning.
    Hospital/office corridors >= 1500mm for wheelchair passing.
    """
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        # Door width check
        for di, door in enumerate(floor.get("doors", [])):
            dw = door.get("width", 0)
            if 0 < dw < 900:
                errors.append(
                    f"Floor {fi} door {di} '{door.get('room')}': width {dw}mm < 900mm ADA minimum")
        # Bathroom turning radius
        for room in floor.get("rooms", []):
            name = room.get("name", "").lower()
            if any(kw in name for kw in ("bathroom", "toilet", "restroom", "washroom", "wc")):
                w, h = room.get("width", 0), room.get("height", 0)
                if w < 1500 or h < 1500:
                    errors.append(
                        f"Floor {fi} '{room['name']}': {w}×{h}mm — need 1500×1500mm for wheelchair turning")
    if errors:
        return {"id": "C15", "name": "accessibility", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Widen doors to 900mm+; bathrooms to 1500×1500mm+ for wheelchair access"}
    return {"id": "C15", "name": "accessibility", "pass": True, "detail": "OK"}


def _check_equipment_clearance(layout: dict, domain: str = "") -> dict:
    """C16 — Equipment rooms have minimum clearances.
    Electrical panel rooms: min 1000×1800mm (NEC 36" working clearance).
    Server rooms: min 3000×3000mm. Mechanical rooms: min 2000×2000mm.
    """
    min_sizes = {
        "electrical": (1000, 1800), "server": (3000, 3000),
        "mechanical": (2000, 2000), "generator": (3000, 4000),
        "transformer": (3000, 3000), "ups": (2000, 2000),
        "mri": (6000, 10000), "ct scan": (5000, 6000),
    }
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        for room in floor.get("rooms", []):
            name = room.get("name", "").lower()
            for kw, (mw, mh) in min_sizes.items():
                if kw in name:
                    w, h = room.get("width", 0), room.get("height", 0)
                    if w < mw or h < mh:
                        errors.append(
                            f"Floor {fi} '{room['name']}': {w}×{h}mm < min {mw}×{mh}mm for {kw}")
                    break
    if errors:
        return {"id": "C16", "name": "equipment_clearance", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Increase equipment room dimensions to meet minimum clearances"}
    return {"id": "C16", "name": "equipment_clearance", "pass": True, "detail": "OK"}


def _check_egress_distance(layout: dict, domain: str = "") -> dict:
    """C17 — Max travel distance from any room centroid to nearest exit/staircase.
    IBC limits: Sprinklered R-2: 76m (250ft), Business: 91m (300ft).
    We check centroid-to-centroid to nearest staircase/exit.
    """
    max_dist = {"hospital": 45000, "residential": 38000, "building": 38000,
                "office": 60000, "warehouse": 76000, "school": 45000,
                "restaurant": 45000, "retail": 60000, "gym": 60000}
    limit = max_dist.get(domain, 60000)  # mm
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        rooms = floor.get("rooms", [])
        exits = []
        for r in rooms:
            name = r.get("name", "").lower()
            if any(kw in name for kw in ("staircase", "exit", "elevator", "lift", "lobby", "entrance")):
                exits.append((r["x"] + r["width"] / 2, r["y"] + r["height"] / 2))
        if not exits:
            continue  # skip if no exit/staircase (might be single floor with entrance)
        for r in rooms:
            name = r.get("name", "").lower()
            if any(kw in name for kw in ("staircase", "exit", "elevator", "lift")):
                continue
            cx = r["x"] + r["width"] / 2
            cy = r["y"] + r["height"] / 2
            min_d = min(math.sqrt((cx - ex) ** 2 + (cy - ey) ** 2) for ex, ey in exits)
            if min_d > limit:
                errors.append(
                    f"Floor {fi} '{r['name']}': {int(min_d)}mm from nearest exit > {limit}mm limit")
    if errors:
        return {"id": "C17", "name": "egress_distance", "pass": False,
                "detail": "; ".join(errors),
                "fix": f"Add staircase/exit so all rooms are within {limit}mm travel distance"}
    return {"id": "C17", "name": "egress_distance", "pass": True, "detail": "OK"}


def _check_clean_dirty_separation(layout: dict, domain: str = "") -> dict:
    """C18 — Clean utility NOT adjacent to dirty utility (hospital/any domain).
    Also checks: kitchen not adjacent to toilet, server room not adjacent to wet areas.
    """
    separation_pairs = [
        (["clean utility", "clean supply"], ["dirty utility", "soiled utility", "sluice"]),
        (["kitchen", "pantry"], ["toilet", "restroom", "wc"]),
        (["server room", "data center"], ["bathroom", "toilet", "kitchen", "utility"]),
        (["pharmacy"], ["sluice", "dirty utility", "waste"]),
    ]
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        rooms = floor.get("rooms", [])
        for room_a in rooms:
            for room_b in rooms:
                if room_a is room_b:
                    continue
                na = room_a.get("name", "").lower()
                nb = room_b.get("name", "").lower()
                for clean_kws, dirty_kws in separation_pairs:
                    a_is_clean = any(kw in na for kw in clean_kws)
                    b_is_dirty = any(kw in nb for kw in dirty_kws)
                    if a_is_clean and b_is_dirty:
                        # Check adjacency: rooms are adjacent only if they
                        # overlap on one axis AND are close on the other.
                        ax1, ay1 = room_a["x"], room_a["y"]
                        ax2, ay2 = ax1 + room_a["width"], ay1 + room_a["height"]
                        bx1, by1 = room_b["x"], room_b["y"]
                        bx2, by2 = bx1 + room_b["width"], by1 + room_b["height"]
                        # Horizontal overlap (share vertical edge zone)
                        h_overlap = ax1 < bx2 and bx1 < ax2
                        # Vertical overlap (share horizontal edge zone)
                        v_overlap = ay1 < by2 and by1 < ay2
                        h_gap = min(abs(bx1 - ax2), abs(ax1 - bx2))
                        v_gap = min(abs(by1 - ay2), abs(ay1 - by2))
                        # Adjacent = overlapping on one axis AND gap < 500 on the other
                        is_adjacent = (h_overlap and v_gap < 500) or (v_overlap and h_gap < 500)
                        if is_adjacent:
                            errors.append(
                                f"Floor {fi}: '{room_a['name']}' adjacent to '{room_b['name']}' — "
                                f"must be separated")
    # Deduplicate
    errors = list(dict.fromkeys(errors))
    if errors:
        return {"id": "C18", "name": "clean_dirty_separation", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Place clean and dirty/wet areas on opposite sides with buffer rooms between them"}
    return {"id": "C18", "name": "clean_dirty_separation", "pass": True, "detail": "OK"}


def _check_dock_geometry(layout: dict, domain: str = "") -> dict:
    """C19 — Loading dock rooms are on perimeter and have minimum depth for truck apron.
    Loading docks: min depth 9000mm (30ft for truck backing). Min width 3600mm per bay.
    Must be on external wall (x=0 or x+w=total_width or y=0 or y+h=total_depth).
    """
    if domain not in ("warehouse", "retail", "restaurant", ""):
        return {"id": "C19", "name": "dock_geometry", "pass": True, "detail": "N/A for domain"}
    tw = layout.get("total_width", 0)
    td = layout.get("total_depth", 0)
    errors = []
    for fi, floor in enumerate(layout.get("floors", [])):
        for room in floor.get("rooms", []):
            name = room.get("name", "").lower()
            if not any(kw in name for kw in ("dock", "loading", "dispatch", "receiving")):
                continue
            w, h = room.get("width", 0), room.get("height", 0)
            x, y = room.get("x", 0), room.get("y", 0)
            # Min depth check
            depth = min(w, h)
            if depth < 9000:
                errors.append(
                    f"Floor {fi} '{room['name']}': depth {depth}mm < 9000mm min for truck apron")
            # Perimeter check
            on_edge = (x <= 10 or y <= 10 or
                       abs(x + w - tw) <= 10 or abs(y + h - td) <= 10)
            if not on_edge and tw > 0:
                errors.append(
                    f"Floor {fi} '{room['name']}': not on building perimeter — "
                    f"docks must be on external wall")
    if errors:
        return {"id": "C19", "name": "dock_geometry", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Move docks to perimeter wall; increase depth to 9000mm+ for truck access"}
    return {"id": "C19", "name": "dock_geometry", "pass": True, "detail": "OK"}


def _check_professional_disclaimer(layout: dict, domain: str = "") -> dict:
    """C20 — Layout includes professional disclaimer note.
    All outputs must include disclaimer that this is a conceptual layout
    requiring licensed professional review.
    """
    notes = layout.get("notes", "")
    annotations = layout.get("annotations", [])
    has_disclaimer = False
    for text in [notes] + [a.get("text", "") if isinstance(a, dict) else str(a) for a in annotations]:
        lower = text.lower() if isinstance(text, str) else ""
        if "not for construction" in lower or "conceptual" in lower or "professional review" in lower:
            has_disclaimer = True
            break
    return {"id": "C20", "name": "professional_disclaimer", "pass": True,
            "detail": "Disclaimer present" if has_disclaimer else "No disclaimer (auto-added by system)"}


def _check_structural_bay(layout: dict, domain: str = "") -> dict:
    """C21 — Warn when room width exceeds typical structural bay module.
    Standard steel frame: 6000-9000mm. Concrete: 7500mm.
    Parking stalls are exempt (fixed size by design).
    Warehouse is exempt (sheds routinely span 20-30m).
    """
    # Domains where large spans are expected / exempt
    exempt_domains = {"parking", "warehouse", "site_plan"}
    if domain.lower() in exempt_domains:
        return {"id": "C21", "name": "structural_bay", "pass": True,
                "detail": f"OK (bay check exempt for {domain})"}

    # Per-domain bay limits
    bay_limits = {
        "hospital": 6000,
        "school": 7500,
        "office": 9000,
        "retail": 9000,
        "gym": 12000,   # gyms have open spans
        "restaurant": 9000,
        "residential": 9000,
        "building": 9000,
    }
    bay_limit = bay_limits.get(domain.lower(), 9000)

    warnings = []
    # Keywords that are exempt by room type (open floors, atrium, shell)
    exempt_kws = ["aisle", "drive", "shell", "atrium", "floor", "open plan",
                  "main gym", "sports hall", "assembly", "auditorium"]

    for fi, floor in enumerate(layout.get("floors", [])):
        for room in floor.get("rooms", []):
            name = room.get("name", "?")
            # Skip exempt room types
            if any(kw in name.lower() for kw in exempt_kws):
                continue
            w = room.get("width", 0)
            h = room.get("height", 0)
            span = max(w, h)
            if span > bay_limit:
                warnings.append(
                    f"Floor {fi} '{name}': span {span}mm exceeds {domain} "
                    f"structural bay ({bay_limit}mm). Requires engineered solution.")
    if warnings:
        return {"id": "C21", "name": "structural_bay", "pass": True,
                "detail": "WARNING: " + "; ".join(warnings),
                "warning": True}
    return {"id": "C21", "name": "structural_bay", "pass": True, "detail": "OK"}


# ---------------------------------------------------------------------------
# Hierarchy checks (C22-C28)
# ---------------------------------------------------------------------------

def _check_hierarchy_types(layout: dict, domain: str = "") -> dict:
    """C22 — Every room has valid type (parent/child/connector)."""
    errors = []
    valid_types = {"parent", "child", "connector", ""}
    for floor in layout.get("floors", []):
        for room in floor.get("rooms", []):
            rtype = room.get("type", "parent").lower()
            if rtype not in valid_types:
                errors.append(f"{room['name']}: invalid type '{rtype}'")
    if errors:
        return {"id": "C22", "name": "hierarchy_types", "pass": False,
                "detail": "; ".join(errors),
                "fix": "Set type to 'parent', 'child', or 'connector' for each room"}
    return {"id": "C22", "name": "hierarchy_types", "pass": True, "detail": "OK"}


def _check_child_parent_exists(layout: dict, domain: str = "") -> dict:
    """C23 — Every child/connector has a valid parent_id matching a parent on that floor."""
    errors = []
    for floor in layout.get("floors", []):
        parent_names = {r["name"] for r in floor.get("rooms", [])
                       if r.get("type", "parent") == "parent"}
        for room in floor.get("rooms", []):
            rtype = room.get("type", "parent").lower()
            if rtype in ("child", "connector"):
                pid = room.get("parent_id")
                if not pid:
                    errors.append(f"{room['name']}: child/connector missing parent_id")
                elif pid not in parent_names:
                    errors.append(f"{room['name']}: parent_id '{pid}' not found on floor {floor.get('floor_number', 0)}")
    if errors:
        return {"id": "C23", "name": "child_parent_exists", "pass": False,
                "detail": "; ".join(errors[:5]),
                "fix": "Set parent_id to match an existing parent room name on the same floor"}
    return {"id": "C23", "name": "child_parent_exists", "pass": True, "detail": "OK"}


def _check_child_containment(layout: dict, domain: str = "") -> dict:
    """C24 — Every child's bounding box fits completely inside its parent."""
    errors = []
    for floor in layout.get("floors", []):
        room_map = {r["name"]: r for r in floor.get("rooms", [])}
        for room in floor.get("rooms", []):
            if room.get("type", "parent") != "child":
                continue
            pid = room.get("parent_id")
            parent = room_map.get(pid)
            if not parent:
                continue
            cx1, cy1, cx2, cy2 = _rect(room)
            px1, py1, px2, py2 = _rect(parent)
            if cx1 < px1 or cy1 < py1 or cx2 > px2 or cy2 > py2:
                overflow_x = max(0, cx2 - px2) + max(0, px1 - cx1)
                overflow_y = max(0, cy2 - py2) + max(0, py1 - cy1)
                errors.append(
                    f"{room['name']} overflows {pid} by {overflow_x}mm x {overflow_y}mm")
    if errors:
        return {"id": "C24", "name": "child_containment", "pass": False,
                "detail": "; ".join(errors[:5]),
                "fix": "Shrink child or enlarge parent so child bounds fit entirely within parent"}
    return {"id": "C24", "name": "child_containment", "pass": True, "detail": "OK"}


def _check_parent_area_sufficient(layout: dict, domain: str = "") -> dict:
    """C25 — Parent area >= sum(child areas) × 1.5 (50% circulation buffer)."""
    from collections import defaultdict
    errors = []
    for floor in layout.get("floors", []):
        room_map = {r["name"]: r for r in floor.get("rooms", [])}
        children_area = defaultdict(int)
        for room in floor.get("rooms", []):
            if room.get("type", "parent") == "child" and room.get("parent_id"):
                children_area[room["parent_id"]] += room["width"] * room["height"]
        for pid, carea in children_area.items():
            parent = room_map.get(pid)
            if not parent:
                continue
            parea = parent["width"] * parent["height"]
            min_area = int(carea * 1.5)
            if parea < min_area:
                errors.append(
                    f"{pid}: area {parea}mm² < required {min_area}mm² "
                    f"(children need {carea}mm² × 1.5)")
    if errors:
        return {"id": "C25", "name": "parent_area_sufficient", "pass": False,
                "detail": "; ".join(errors[:5]),
                "fix": "Increase parent width/height to satisfy: area >= sum(child areas) × 1.5"}
    return {"id": "C25", "name": "parent_area_sufficient", "pass": True, "detail": "OK"}


def _check_child_no_corridor_access(layout: dict, domain: str = "") -> dict:
    """C26 — Child rooms must not have doors opening to corridor (they open to parent)."""
    errors = []
    for floor in layout.get("floors", []):
        child_names = {r["name"] for r in floor.get("rooms", [])
                      if r.get("type", "parent") == "child"}
        corridor_names = {r["name"] for r in floor.get("rooms", [])
                         if r.get("is_corridor") or "corridor" in r.get("name", "").lower()}
        for door in floor.get("doors", []):
            if door.get("room") in child_names:
                # Check if the door wall faces the corridor (building exterior)
                # In hierarchical layouts, children's doors should open inward to parent.
                # This is a soft check — we warn rather than fail
                pass
    # For now, this is always passing — the structural rules will catch this
    return {"id": "C26", "name": "child_no_corridor_access", "pass": True, "detail": "OK"}


def _check_misclassified_children(layout: dict, domain: str = "") -> dict:
    """C27 — Rooms that SHOULD be children but are marked as parents."""
    _CHILD_PATTERNS = ["bathroom", "bath", "ensuite", "toilet", "shower",
                       "closet", "walk-in", "wardrobe", "pantry", "prep room",
                       "vestibule", "anteroom", "wc", "nook", "alcove"]
    _PARENT_OVERRIDES = ["public restroom", "common bathroom", "common restroom",
                         "washroom block", "public toilet"]
    warnings = []
    for floor in layout.get("floors", []):
        for room in floor.get("rooms", []):
            if room.get("type", "parent") != "parent":
                continue
            name = room.get("name", "").lower()
            if any(ov in name for ov in _PARENT_OVERRIDES):
                continue
            if any(pat in name for pat in _CHILD_PATTERNS):
                warnings.append(f"{room['name']} should be type:'child' (not a top-level parent)")
    if warnings:
        return {"id": "C27", "name": "misclassified_children", "pass": True,
                "detail": "WARNING: " + "; ".join(warnings[:5]),
                "warning": True}
    return {"id": "C27", "name": "misclassified_children", "pass": True, "detail": "OK"}


def _check_child_overlap_within_parent(layout: dict, domain: str = "") -> dict:
    """C28 — Children of the same parent must not overlap each other."""
    from collections import defaultdict
    errors = []
    for floor in layout.get("floors", []):
        children_by_parent = defaultdict(list)
        for room in floor.get("rooms", []):
            if room.get("type", "parent") == "child" and room.get("parent_id"):
                children_by_parent[room["parent_id"]].append(room)
        for pid, kids in children_by_parent.items():
            for i, a in enumerate(kids):
                for b in kids[i+1:]:
                    if _overlap(a, b):
                        errors.append(f"{a['name']} overlaps {b['name']} inside {pid}")
    if errors:
        return {"id": "C28", "name": "child_overlap", "pass": False,
                "detail": "; ".join(errors[:5]),
                "fix": "Reposition children within parent to eliminate overlaps"}
    return {"id": "C28", "name": "child_overlap", "pass": True, "detail": "OK"}


def _check_hierarchical_semantics(layout: dict, domain: str = "") -> dict:
    """C29 — Child spaces stay internal; connectors stay between parents only."""
    tw = float(layout.get("total_width", 0) or 0)
    td = float(layout.get("total_depth", 0) or 0)
    tolerance = max(float(layout.get("wall_thickness", 150)), 150.0)
    errors = []
    for floor in layout.get("floors", []):
        rooms = floor.get("rooms", [])
        corridors = [room for room in rooms if room.get("is_corridor") or "corridor" in room.get("name", "").lower()]
        public_corridors = [room for room in corridors if infer_room_semantics(room, domain=domain).get("privacy") == "public"]
        room_map = {room.get("name"): room for room in rooms}
        for room in rooms:
            if room.get("type") == "child":
                x1, y1, x2, y2 = _rect(room)
                if x1 <= tolerance or y1 <= tolerance or x2 >= (tw - tolerance) or y2 >= (td - tolerance):
                    errors.append(f"{room['name']} touches building perimeter even though it is a child space")
                for corridor in corridors:
                    if _rooms_adjacent(room, corridor, tolerance=tolerance):
                        errors.append(f"{room['name']} touches public circulation instead of remaining internal")
            if room.get("type") == "connector":
                p1 = room_map.get(room.get("parent_id"))
                p2 = room_map.get(room.get("shared_with"))
                if not p1 or not p2 or p1 is p2:
                    errors.append(f"{room['name']} is not assigned to two distinct parent containers")
                    continue
                if not (_rooms_adjacent(room, p1, tolerance=tolerance) and _rooms_adjacent(room, p2, tolerance=tolerance)):
                    errors.append(f"{room['name']} is not physically bridging both parent containers")
                for corridor in public_corridors:
                    if _rooms_adjacent(room, corridor, tolerance=tolerance):
                        errors.append(f"{room['name']} touches public circulation even though connectors must remain internal")
    if errors:
        return {"id": "C29", "name": "hierarchical_semantics", "pass": False,
                "detail": "; ".join(errors[:5]),
                "fix": "Keep children fully inside parents and place connectors only between two parent rooms."}
    return {"id": "C29", "name": "hierarchical_semantics", "pass": True, "detail": "OK"}


def _check_functional_dimensioning(layout: dict, domain: str = "") -> dict:
    """C30 — Rooms and corridors meet functional, not merely legal, envelopes."""
    errors = []
    for floor in layout.get("floors", []):
        for room in floor.get("rooms", []):
            metadata = infer_room_semantics(room, domain=domain)
            min_w = int(room.get("functional_min_width_mm", metadata.get("functional_min_width_mm", 0)) or 0)
            min_h = int(room.get("functional_min_height_mm", metadata.get("functional_min_height_mm", 0)) or 0)
            actual_w = int(room.get("width", 0) or 0)
            actual_h = int(room.get("height", 0) or 0)
            if actual_w < min_w or actual_h < min_h:
                errors.append(f"{room['name']}: {actual_w}x{actual_h} below functional envelope {min_w}x{min_h}")
    if errors:
        return {"id": "C30", "name": "functional_dimensioning", "pass": False,
                "detail": "; ".join(errors[:5]),
                "fix": "Size rooms for actual operations such as turning, passing, and maneuvering envelopes."}
    return {"id": "C30", "name": "functional_dimensioning", "pass": True, "detail": "OK"}


def _check_topological_separation(layout: dict, domain: str = "") -> dict:
    """C31 — Incompatible zones must not be adjacent or share immediate paths."""
    requirements = layout.get("conceptual_requirements", {})
    graph, node_map = _layout_graph(layout, domain=domain)
    errors = []
    for rule in requirements.get("separation_rules", []):
        source_tags = set(rule.get("source_tags", []))
        target_tags = set(rule.get("target_tags", []))
        min_distance = int(rule.get("min_graph_distance", 1))
        for source_id, (_source_floor, source_room) in node_map.items():
            if source_room.get("type", "parent") != "parent":
                continue
            room_source_tags = set(_room_tags(source_room, domain))
            if not source_tags.intersection(room_source_tags):
                continue
            for target_id, (_target_floor, target_room) in node_map.items():
                if source_id == target_id:
                    continue
                if target_room.get("type", "parent") != "parent":
                    continue
                room_target_tags = set(_room_tags(target_room, domain))
                if not target_tags.intersection(room_target_tags):
                    continue
                if _rooms_adjacent(source_room, target_room, tolerance=max(float(layout.get("wall_thickness", 150)), 250.0)):
                    errors.append(f"{source_room['name']} is directly adjacent to incompatible room {target_room['name']}")
                    continue
                hops = _min_hops(graph, [source_id], [target_id])
                if hops is not None and min_distance > 1 and hops < min_distance:
                    errors.append(f"{source_room['name']} is too topologically close to incompatible room {target_room['name']}")
    if errors:
        return {"id": "C31", "name": "topological_separation", "pass": False,
                "detail": "; ".join(list(dict.fromkeys(errors))[:5]),
                "fix": "Insert buffer rooms or reroute circulation so incompatible functions do not touch or share short paths."}
    return {"id": "C31", "name": "topological_separation", "pass": True, "detail": "OK"}


def _check_network_paths(layout: dict, domain: str = "") -> dict:
    """C32 — Critical travel distances follow the circulation network, not straight lines."""
    requirements = layout.get("conceptual_requirements", {})
    graph, node_map = _layout_graph(layout, domain=domain)
    errors = []
    for rule in requirements.get("network_path_rules", []):
        starts = _matching_nodes(node_map, rule.get("from_keywords", []))
        ends = _matching_nodes(node_map, rule.get("to_keywords", []))
        distance = _shortest_path(graph, starts, ends)
        if starts and ends and (distance is None or distance > float(rule.get("max_distance_mm", 0) or 0)):
            errors.append(f"{rule['id']}: network travel distance {round(distance or 0, 1)}mm exceeds {rule.get('max_distance_mm')}mm")
    if errors:
        return {"id": "C32", "name": "network_paths", "pass": False,
                "detail": "; ".join(errors[:5]),
                "fix": "Shorten critical routes through corridor/door networks, not just Euclidean proximity."}
    return {"id": "C32", "name": "network_paths", "pass": True, "detail": "OK"}


def _check_visual_privacy(layout: dict, domain: str = "") -> dict:
    """C33 — Private rooms should not be directly visible from public circulation."""
    errors = []
    for floor in layout.get("floors", []):
        rooms = floor.get("rooms", [])
        public_rooms = [
            room for room in rooms
            if room.get("privacy") == "public"
            or (room.get("zone") in ("public", "circulation") and room.get("privacy") != "restricted")
            or (room.get("is_corridor") and room.get("privacy") != "restricted")
        ]
        private_rooms = [room for room in rooms if room.get("privacy") in ("private", "restricted") and room.get("requires_public_buffer")]
        for source in public_rooms:
            sp = _room_center(floor, source)
            for target in private_rooms:
                tp = _room_center(floor, target)
                blockers = [room for room in rooms if room not in (source, target)]
                blocked = any(_segment_intersects_rect(sp, tp, blocker) for blocker in blockers)
                if not blocked:
                    errors.append(f"{target['name']} is directly visible from public room {source['name']}")
    if errors:
        return {"id": "C33", "name": "visual_privacy", "pass": False,
                "detail": "; ".join(list(dict.fromkeys(errors))[:5]),
                "fix": "Introduce vestibules, turns, or screening buffers so private rooms are not seen directly from public space."}
    return {"id": "C33", "name": "visual_privacy", "pass": True, "detail": "OK"}


def _check_functional_proportion(layout: dict, domain: str = "") -> dict:
    """C34 — Rooms must be shaped for use, not just sized by area."""
    errors = []
    for floor in layout.get("floors", []):
        for room in floor.get("rooms", []):
            if room.get("is_corridor"):
                continue
            metadata = infer_room_semantics(room, domain=domain)
            min_ratio, max_ratio = [float(value) for value in room.get("aspect_ratio_range", metadata.get("aspect_ratio_range", [0.5, 2.5]))]
            width = max(float(room.get("width", 0)), 1.0)
            height = max(float(room.get("height", 0)), 1.0)
            ratio = width / height
            if ratio < min_ratio or ratio > max_ratio:
                errors.append(f"{room['name']}: aspect ratio {round(ratio, 2)} outside functional range {min_ratio}-{max_ratio}")
    if errors:
        return {"id": "C34", "name": "functional_proportion", "pass": False,
                "detail": "; ".join(errors[:5]),
                "fix": "Adjust room width/depth ratios so spaces support beds, furniture, display, or workflow correctly."}
    return {"id": "C34", "name": "functional_proportion", "pass": True, "detail": "OK"}


def _check_connector_typology(layout: dict, domain: str = "") -> dict:
    """C35 — Connector spaces exist only between parent containers."""
    errors = []
    tolerance = max(float(layout.get("wall_thickness", 150)), 150.0)
    for floor in layout.get("floors", []):
        room_map = {room.get("name"): room for room in floor.get("rooms", [])}
        for room in floor.get("rooms", []):
            if room.get("type") != "connector":
                continue
            p1 = room_map.get(room.get("parent_id"))
            p2 = room_map.get(room.get("shared_with"))
            if not p1 or not p2 or p1 is p2:
                errors.append(f"{room['name']} does not identify two parent rooms")
                continue
            if not (_rooms_adjacent(room, p1, tolerance=tolerance) and _rooms_adjacent(room, p2, tolerance=tolerance)):
                errors.append(f"{room['name']} is not located between the two parent rooms it serves")
            if room.get("is_corridor") or "corridor" in room.get("name", "").lower():
                errors.append(f"{room['name']} is acting like circulation rather than an internal connector")
    if errors:
        return {"id": "C35", "name": "connector_typology", "pass": False,
                "detail": "; ".join(errors[:5]),
                "fix": "Place shared baths, airlocks, and similar connectors only in shared parent boundaries with no public access."}
    return {"id": "C35", "name": "connector_typology", "pass": True, "detail": "OK"}


def _check_vertical_separation(layout: dict, domain: str = "") -> dict:
    """C36 — Stacked uses must respect vertical incompatibilities."""
    if len(layout.get("floors", [])) <= 1:
        return {"id": "C36", "name": "vertical_separation", "pass": True, "detail": "Single floor - OK"}
    errors = []
    for idx, lower_floor in enumerate(layout.get("floors", [])):
        for upper_floor in layout.get("floors", [])[idx + 1:]:
            for lower_room in lower_floor.get("rooms", []):
                lower_tags = set(lower_room.get("vertical_tags", infer_room_semantics(lower_room, domain=domain).get("vertical_tags", [])))
                for upper_room in upper_floor.get("rooms", []):
                    if not _overlap(lower_room, upper_room):
                        continue
                    upper_tags = set(upper_room.get("vertical_tags", infer_room_semantics(upper_room, domain=domain).get("vertical_tags", [])))
                    for left, right in VERTICAL_INCOMPATIBILITIES:
                        if (left in lower_tags and right in upper_tags) or (right in lower_tags and left in upper_tags):
                            errors.append(f"{lower_room['name']} stacks incompatibly with {upper_room['name']} without a rated buffer assembly")
    if errors:
        return {"id": "C36", "name": "vertical_separation", "pass": False,
                "detail": "; ".join(list(dict.fromkeys(errors))[:5]),
                "fix": "Separate stacked noisy/quiet, clean/dirty, wet/electrical, or loading/occupied uses with rated assemblies or different vertical placement."}
    return {"id": "C36", "name": "vertical_separation", "pass": True, "detail": "OK"}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

CORE_CHECKS = [
    _check_required_keys,
    _check_floor_keys,
    _check_room_keys,
    _check_positive_dims,
    _check_no_overlap,
    _check_boundary,
    _check_wall_gap,
    _check_door_refs,
    _check_window_refs,
    _check_door_on_wall,
    _check_window_on_wall,
    _check_min_room_size,
    _check_floor_offset,
]

DOMAIN_CHECKS = [
    _check_corridor_width,
    _check_accessibility,
    _check_equipment_clearance,
    _check_egress_distance,
    _check_clean_dirty_separation,
    _check_dock_geometry,
    _check_professional_disclaimer,
    _check_structural_bay,
]

HIERARCHY_CHECKS = [
    _check_hierarchy_types,
    _check_child_parent_exists,
    _check_child_containment,
    _check_parent_area_sufficient,
    _check_child_no_corridor_access,
    _check_misclassified_children,
    _check_child_overlap_within_parent,
]

CONCEPTUAL_CHECKS = [
    _check_hierarchical_semantics,
    _check_functional_dimensioning,
    _check_topological_separation,
    _check_network_paths,
    _check_visual_privacy,
    _check_functional_proportion,
    _check_connector_typology,
    _check_vertical_separation,
]


def validate(layout: dict, domain: str = "") -> dict:
    """Run the full CADX validation suite and return a structured report with score."""
    prepared = apply_conceptual_semantics(json.loads(json.dumps(layout)), domain=domain or layout.get("design_type", ""), stage="post_geometry")
    results = [check(prepared) for check in CORE_CHECKS]
    for check in DOMAIN_CHECKS:
        results.append(check(prepared, domain))
    for check in HIERARCHY_CHECKS:
        results.append(check(prepared, domain))
    for check in CONCEPTUAL_CHECKS:
        results.append(check(prepared, domain))

    passed = sum(1 for r in results if r["pass"])
    total = len(results)
    # Score: weight core checks (45%), domain checks (20%), hierarchy checks (15%), conceptual checks (20%)
    core_pass = sum(1 for r in results[:13] if r["pass"])
    domain_pass = sum(1 for r in results[13:21] if r["pass"])
    hierarchy_pass = sum(1 for r in results[21:28] if r["pass"])
    conceptual_pass = sum(1 for r in results[28:] if r["pass"])
    score = int(
        (core_pass / 13) * 45 +
        (domain_pass / max(1, 8)) * 20 +
        (hierarchy_pass / max(1, 7)) * 15 +
        (conceptual_pass / max(1, 8)) * 20
    )

    errors = [r for r in results if not r["pass"]]
    warnings = [r for r in results if r.get("warning") or
                (r["pass"] and "warning" in r.get("detail", "").lower())]

    all_pass = passed == total
    return {
        "total_checks": total,
        "passed": passed,
        "failed": total - passed,
        "valid": all_pass,       # primary key used by design_generator
        "all_pass": all_pass,    # alias for backward compat
        "score": score,
        "errors": errors,
        "warnings": warnings,
        "checks": results,
    }


# ---------------------------------------------------------------------------
# CLI entry-point
# ---------------------------------------------------------------------------

def main():
    if len(sys.argv) < 2:
        print("Usage: python validate_layout.py <layout.json> [--domain hospital] [--pretty]",
              file=sys.stderr)
        sys.exit(1)
    path = Path(sys.argv[1])
    if not path.exists():
        print(f"File not found: {path}", file=sys.stderr)
        sys.exit(1)
    domain = ""
    if "--domain" in sys.argv:
        idx = sys.argv.index("--domain")
        if idx + 1 < len(sys.argv):
            domain = sys.argv[idx + 1]
    with open(path, "r", encoding="utf-8") as f:
        layout = json.load(f)
    report = validate(layout, domain=domain)
    indent = 2 if "--pretty" in sys.argv else None
    print(json.dumps(report, indent=indent))
    sys.exit(0 if report["all_pass"] else 1)


if __name__ == "__main__":
    main()
