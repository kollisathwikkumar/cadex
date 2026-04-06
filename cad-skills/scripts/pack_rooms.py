"""
pack_rooms.py — Deterministic room packer for CADX Agent Skills (v3)

Production-grade packer with:
- Hierarchical parent/child/connector room support
- Only PARENT rooms participate in building-level packing
- Children placed inside parents using anchor_wall/position rules
- Corridor generation (central corridor connecting rooms)
- Structural bay grid snapping (configurable bay module)
- Zone-aware grouping (public/private/service/clinical)
- Domain-specific clearances (warehouse 3000mm vs residential 150mm)

Usage (CLI):
    python pack_rooms.py --width 9000 --depth 12000 --wall 150 rooms.json
    python pack_rooms.py --width 0 --depth 0 --wall 150 rooms.json --corridor 1500 --bay 3000
    python pack_rooms.py rooms.json --auto --pretty

Usage (import):
    from pack_rooms import pack
    result = pack(rooms, total_width=0, total_depth=0, wall=150,
                  corridor_width=1200, bay_module=0)
"""

import json
import math
import sys
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Zone ordering — determines spatial layout priority
# ---------------------------------------------------------------------------
ZONE_ORDER = {
    "public": 0,      # reception, lobby, waiting — near entrance
    "clinical": 1,    # consultation, OPD — after public
    "work": 1,        # open workspace, cabins — main area
    "private": 2,     # bedrooms, study — away from entrance
    "service": 3,     # kitchen, utility, restrooms — clustered
    "storage": 3,     # warehouse storage zones
    "circulation": 4, # stairs, corridors, elevators
}


def _snap_to_grid(value: int, grid: int) -> int:
    """Snap a dimension up to the nearest grid module."""
    if grid <= 0:
        return value
    return int(math.ceil(value / grid) * grid)


def _zone_of(room: dict) -> str:
    """Determine zone from room dict or name heuristics."""
    if "zone" in room:
        return room["zone"].lower()
    name = room.get("name", "").lower()
    public_kw = ["reception", "lobby", "waiting", "entrance", "foyer", "lounge"]
    private_kw = ["bedroom", "master", "study", "nursery", "guest"]
    service_kw = ["kitchen", "bathroom", "toilet", "utility", "laundry",
                  "restroom", "pantry", "server", "electrical", "mechanical"]
    clinical_kw = ["ot", "icu", "opd", "consultation", "ward", "lab",
                   "pharmacy", "emergency", "radiology", "cssd", "scrub"]
    storage_kw = ["storage", "rack", "dock", "staging", "cold", "dispatch"]
    circulation_kw = ["staircase", "corridor", "elevator", "lift", "hallway"]
    for kw in circulation_kw:
        if kw in name:
            return "circulation"
    for kw in public_kw:
        if kw in name:
            return "public"
    for kw in clinical_kw:
        if kw in name:
            return "clinical"
    for kw in private_kw:
        if kw in name:
            return "private"
    for kw in service_kw:
        if kw in name:
            return "service"
    for kw in storage_kw:
        if kw in name:
            return "storage"
    return "public"


def _preserve_room_metadata(room: dict) -> dict:
    """Keep semantic metadata while replacing geometry during packing."""
    return {
        key: value for key, value in room.items()
        if key not in ("x", "y", "width", "height")
    }


# ---------------------------------------------------------------------------
# Child room classification and placement
# ---------------------------------------------------------------------------

# Room name patterns that should always be children (not top-level parents)
# Covers all domains: residential, hospital, office, school, restaurant, retail, gym, warehouse, parking
_CHILD_NAME_PATTERNS = [
    # Residential
    "bathroom", "bath", "ensuite", "toilet", "shower", "wc",
    "closet", "walk-in", "wardrobe", "cupboard", "linen",
    "nook", "alcove", "storage nook", "utility closet",
    # Hospital — nested zones inside clinical rooms
    "scrub zone", "scrub area", "scrub station",
    "anesthesia workroom", "anesthesia alcove",
    "anteroom", "airlock", "vestibule",
    "ot equipment", "ot storage",
    "patient toilet", "patient bathroom", "patient shower",
    "family zone", "family alcove",
    "prep room",  # lab/OT prep rooms
    # Office — nested pods inside suites
    "phone booth", "focus pod", "meeting nook", "work nook", "break nook",
    # School — nested areas inside classrooms
    "teacher prep", "reading nook", "wet area", "fume hood", "chemical storage",
    # Restaurant — nested areas inside kitchen/bar
    "bar counter", "service station", "dishwash", "dishwashing",
    # Retail — nested areas inside sales floor
    "fitting room", "trial room", "cash wrap",
    # Gym — nested areas inside locker rooms
    "shower cubicle", "shower stall",
    # General
    "pantry", "linen room",
]

# These are exceptions — even though they match patterns above, they are parents
_PARENT_OVERRIDE_PATTERNS = [
    "public restroom", "common restroom", "common bathroom",
    "public toilet", "washroom block",
]


def _is_child_by_name(name: str) -> bool:
    """Heuristically determine if a room should be a child based on its name."""
    lower = name.lower()
    for pat in _PARENT_OVERRIDE_PATTERNS:
        if pat in lower:
            return False
    for pat in _CHILD_NAME_PATTERNS:
        if pat in lower:
            return True
    return False


def _classify_rooms(rooms: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """Split rooms into parents, children, and connectors.
    
    Classification priority:
    1. Explicit `type` field from LLM output
    2. Name-based heuristics (_is_child_by_name)
    3. Default to parent
    """
    parents = []
    children = []
    connectors = []
    
    for room in rooms:
        rtype = room.get("type", "").lower()
        if rtype == "connector":
            connectors.append(room)
        elif rtype == "child" or (rtype == "" and room.get("parent_id")):
            room["type"] = "child"
            children.append(room)
        elif rtype == "parent":
            parents.append(room)
        elif _is_child_by_name(room.get("name", "")):
            room["type"] = "child"
            children.append(room)
        else:
            room["type"] = "parent"
            parents.append(room)
    
    return parents, children, connectors


def _auto_assign_parents(parents: list[dict], children: list[dict]) -> None:
    """For children without a parent_id, find the best parent by domain heuristics."""
    parent_names = [p["name"] for p in parents]
    
    for child in children:
        if child.get("parent_id") and child["parent_id"] in parent_names:
            continue  # already assigned
        
        child_name = child.get("name", "").lower()
        best_parent = None
        
        import re
        child_nums = re.findall(r'\d+', child.get("name", ""))

        # Bathroom/toilet/shower — residential→bedroom, hospital→patient room
        if any(kw in child_name for kw in ("bath", "toilet", "ensuite", "shower", "wc",
                                            "patient toilet", "patient bathroom")):
            bedroom_kws = ("bed", "master", "guest", "patient", "room")
            # First try: match by number
            if child_nums:
                for p in parents:
                    p_nums = re.findall(r'\d+', p["name"])
                    if p_nums and p_nums[0] == child_nums[0]:
                        if any(kw in p["name"].lower() for kw in bedroom_kws):
                            best_parent = p["name"]; break
            # Second try: first unoccupied bedroom-like parent
            if not best_parent:
                assigned = {c.get("parent_id") for c in children if c.get("parent_id")}
                for p in parents:
                    if any(kw in p["name"].lower() for kw in bedroom_kws):
                        if p["name"] not in assigned:
                            best_parent = p["name"]; break

        # Closet/wardrobe — residential/hotel→bedroom or suite
        elif any(kw in child_name for kw in ("closet", "wardrobe", "walk-in", "linen")):
            if child_nums:
                for p in parents:
                    p_nums = re.findall(r'\d+', p["name"])
                    if p_nums and p_nums[0] == child_nums[0]:
                        best_parent = p["name"]; break
            if not best_parent:
                for p in parents:
                    if any(kw in p["name"].lower() for kw in ("bed", "master", "guest", "suite")):
                        best_parent = p["name"]; break

        # Hospital scrub zone/anesthesia → OT / Operating Theatre
        elif any(kw in child_name for kw in ("scrub", "anesthesia", "anaesthesia",
                                              "ot equipment", "ot storage")):
            for p in parents:
                if any(kw in p["name"].lower() for kw in ("ot", "operating", "theatre", "theater", "or suite")):
                    best_parent = p["name"]; break

        # Hospital anteroom/airlock/vestibule → isolation room
        elif any(kw in child_name for kw in ("anteroom", "airlock", "vestibule")):
            for p in parents:
                if any(kw in p["name"].lower() for kw in ("isolation", "negative", "icu", "ot")):
                    best_parent = p["name"]; break

        # Hospital family zone → patient room
        elif any(kw in child_name for kw in ("family zone", "family alcove")):
            for p in parents:
                if "patient" in p["name"].lower():
                    best_parent = p["name"]; break

        # Prep room — hospital lab prep, school teacher prep, OT prep
        elif "prep" in child_name:
            # Teacher prep → classroom
            for p in parents:
                if "classroom" in p["name"].lower() or "lab" in p["name"].lower():
                    best_parent = p["name"]; break
            # Lab prep / OT prep → kitchen or OT
            if not best_parent:
                for p in parents:
                    if any(kw in p["name"].lower() for kw in ("kitchen", "ot", "operating")):
                        best_parent = p["name"]; break

        # Fume hood / chemical storage → science/chemistry lab
        elif any(kw in child_name for kw in ("fume hood", "chemical")):
            for p in parents:
                if any(kw in p["name"].lower() for kw in ("science", "chemistry", "lab")):
                    best_parent = p["name"]; break

        # Office: phone booth / focus pod / meeting nook → office suite or open plan
        elif any(kw in child_name for kw in ("phone booth", "focus pod", "meeting nook",
                                              "work nook", "break nook")):
            for p in parents:
                if any(kw in p["name"].lower() for kw in ("suite", "open plan", "office")):
                    best_parent = p["name"]; break

        # Restaurant: bar counter / service station / dishwash → kitchen or bar
        elif any(kw in child_name for kw in ("bar counter", "service station",
                                              "dishwash", "dishwashing")):
            for p in parents:
                if any(kw in p["name"].lower() for kw in ("kitchen", "bar")):
                    best_parent = p["name"]; break

        # Retail: fitting room / cash wrap → sales floor
        elif any(kw in child_name for kw in ("fitting", "trial room", "cash wrap")):
            for p in parents:
                if any(kw in p["name"].lower() for kw in ("sales", "retail", "floor", "store")):
                    best_parent = p["name"]; break

        # Gym: shower cubicle → locker room
        elif any(kw in child_name for kw in ("shower cubicle", "shower stall")):
            for p in parents:
                if any(kw in p["name"].lower() for kw in ("locker", "changing")):
                    best_parent = p["name"]; break

        # Pantry → kitchen
        elif "pantry" in child_name:
            for p in parents:
                if "kitchen" in p["name"].lower():
                    best_parent = p["name"]; break

        # Warehouse office → warehouse shell or nearest large room
        elif any(kw in child_name for kw in ("office",)) and any(
                "warehouse" in p["name"].lower() or "storage" in p["name"].lower()
                for p in parents):
            for p in parents:
                if any(kw in p["name"].lower() for kw in ("warehouse", "storage", "shell")):
                    best_parent = p["name"]; break

        # Fallback: assign to largest parent by area
        if not best_parent and parents:
            best_parent = max(parents, key=lambda p: p.get("width", 0) * p.get("height", 0))["name"]

        if best_parent:
            child["parent_id"] = best_parent


def _ensure_parent_sizes(parents: list[dict], children: list[dict], wall: int) -> None:
    """Ensure each parent is large enough to contain all its children + circulation."""
    from collections import defaultdict
    children_by_parent = defaultdict(list)
    for c in children:
        pid = c.get("parent_id")
        if pid:
            children_by_parent[pid].append(c)
    
    for parent in parents:
        kids = children_by_parent.get(parent["name"], [])
        if not kids:
            continue
        
        total_child_area = sum(k.get("width", 1000) * k.get("height", 1000) for k in kids)
        min_parent_area = int(total_child_area * 1.5)
        parent_area = parent.get("width", 3000) * parent.get("height", 3000)
        
        if parent_area < min_parent_area:
            # Scale up parent proportionally
            scale = (min_parent_area / parent_area) ** 0.5
            parent["width"] = int(parent["width"] * scale)
            parent["height"] = int(parent["height"] * scale)
        
        # Ensure parent is wide enough for widest child + circulation
        max_child_w = max(k.get("width", 0) for k in kids)
        if parent["width"] < max_child_w + 900:
            parent["width"] = max_child_w + 900 + wall


def _place_children(parents: list[dict], children: list[dict], wall: int) -> list[dict]:
    """Position children inside their parents using anchor_wall/position rules.
    
    Returns the list of children with absolute x, y coordinates set.
    """
    parent_map = {p["name"]: p for p in parents}
    placed_children = []
    
    for child in children:
        pid = child.get("parent_id")
        parent = parent_map.get(pid)
        if not parent:
            # Orphaned child — skip (validator will catch this)
            placed_children.append(child)
            continue
        
        px, py = parent["x"], parent["y"]
        pw, ph = parent["width"], parent["height"]
        cw = min(child.get("width", 1000), pw - wall)
        ch = min(child.get("height", 1000), ph - wall)
        child["width"] = max(cw, 500)
        child["height"] = max(ch, 500)
        
        placement = child.get("placement", {})
        anchor = placement.get("anchor_wall", "east")
        position = placement.get("position", "rear_right")

        # Inset children 1 wall-thickness from parent edges to avoid coincident lines
        inset = wall

        # Calculate child position based on anchor wall and position
        if anchor == "south" or position in ("rear_left", "rear_right"):
            if "right" in position:
                child["x"] = px + pw - child["width"] - inset
                child["y"] = py + inset
            else:  # left or default
                child["x"] = px + inset
                child["y"] = py + inset
        elif anchor == "north" or position in ("front_left", "front_right"):
            if "right" in position:
                child["x"] = px + pw - child["width"] - inset
                child["y"] = py + ph - child["height"] - inset
            else:
                child["x"] = px + inset
                child["y"] = py + ph - child["height"] - inset
        elif anchor == "east" or position == "entry_wall":
            child["x"] = px + pw - child["width"] - inset
            child["y"] = py + inset
        elif anchor == "west" or position == "window_wall":
            child["x"] = px + inset
            child["y"] = py + inset
        else:
            # Default: bottom-right corner (away from main door)
            child["x"] = px + pw - child["width"] - inset
            child["y"] = py + inset
        
        # Resolve overlaps between children of the same parent
        for prev in placed_children:
            if prev.get("parent_id") != pid:
                continue
            # Check overlap
            if (child["x"] < prev["x"] + prev["width"] and
                prev["x"] < child["x"] + child["width"] and
                child["y"] < prev["y"] + prev["height"] and
                prev["y"] < child["y"] + child["height"]):
                # Shift child to next available position
                child["x"] = prev["x"] + prev["width"] + wall
                if child["x"] + child["width"] > px + pw:
                    child["x"] = px
                    child["y"] = prev["y"] + prev["height"] + wall
        
        placed_children.append(child)
    
    return placed_children


def _connector_dimensions(conn: dict) -> tuple[int, int]:
    """Return safe connector dimensions even when the source plan is incomplete."""
    width = max(int(conn.get("width", 1800) or 1800), 600)
    height = max(int(conn.get("height", 2400) or 2400), 600)
    conn["width"] = width
    conn["height"] = height
    return width, height


def _resolve_connector_target(name: str | None, parent_map: dict[str, dict], corridor: dict | None) -> dict | None:
    """Resolve connector references, allowing corridor-like names to bind to generated corridor geometry."""
    if name and name in parent_map:
        return parent_map[name]
    if corridor and isinstance(name, str):
        lowered = name.lower()
        if any(token in lowered for token in ("corridor", "hall", "hallway", "passage", "aisle")):
            return corridor
    return None


def _place_connector(conn: dict, p1: dict | None, p2: dict | None, wall: int,
                     fallback_x: int, fallback_y: int) -> None:
    """Always assign geometry to connectors so validation can fail gracefully instead of crashing."""
    width, height = _connector_dimensions(conn)

    if p1 and p2:
        p1x1, p1y1 = p1["x"], p1["y"]
        p1x2, p1y2 = p1["x"] + p1["width"], p1["y"] + p1["height"]
        p2x1, p2y1 = p2["x"], p2["y"]
        p2x2, p2y2 = p2["x"] + p2["width"], p2["y"] + p2["height"]

        overlap_y = min(p1y2, p2y2) - max(p1y1, p2y1)
        overlap_x = min(p1x2, p2x2) - max(p1x1, p2x1)

        if overlap_y > 0 and (p1x2 <= p2x1 or p2x2 <= p1x1):
            left, right = sorted((p1, p2), key=lambda room: room["x"])
            gap = max(0, right["x"] - (left["x"] + left["width"]))
            conn["width"] = max(width, gap + (wall * 2))
            conn["x"] = left["x"] + left["width"] - wall
            available_top = max(left["y"], right["y"])
            available_bottom = min(left["y"] + left["height"], right["y"] + right["height"])
            if available_bottom - available_top >= conn["height"]:
                conn["y"] = int(available_top + ((available_bottom - available_top - conn["height"]) / 2))
            else:
                conn["y"] = int(((left["y"] + right["y"]) / 2))
            return

        if overlap_x > 0 and (p1y2 <= p2y1 or p2y2 <= p1y1):
            top, bottom = sorted((p1, p2), key=lambda room: room["y"])
            gap = max(0, bottom["y"] - (top["y"] + top["height"]))
            conn["height"] = max(height, gap + (wall * 2))
            conn["y"] = top["y"] + top["height"] - wall
            available_left = max(top["x"], bottom["x"])
            available_right = min(top["x"] + top["width"], bottom["x"] + bottom["width"])
            if available_right - available_left >= conn["width"]:
                conn["x"] = int(available_left + ((available_right - available_left - conn["width"]) / 2))
            else:
                conn["x"] = int(((top["x"] + bottom["x"]) / 2))
            return

        p1_cx = p1x1 + (p1["width"] / 2.0)
        p1_cy = p1y1 + (p1["height"] / 2.0)
        p2_cx = p2x1 + (p2["width"] / 2.0)
        p2_cy = p2y1 + (p2["height"] / 2.0)
        dx = p2_cx - p1_cx
        dy = p2_cy - p1_cy
        conn["x"] = int(p1x1 + ((p1["width"] - conn["width"]) / 2))
        conn["y"] = int(p1y1 + ((p1["height"] - conn["height"]) / 2))
        if abs(dx) >= abs(dy):
            conn["x"] = p1x2 - wall if dx >= 0 else p1x1 - conn["width"] + wall
        else:
            conn["y"] = p1y2 - wall if dy >= 0 else p1y1 - conn["height"] + wall
        return

    anchor = p1 or p2
    if anchor:
        conn["x"] = int(anchor["x"] + wall)
        conn["y"] = int(anchor["y"] + wall)
        return

    conn["x"] = int(fallback_x)
    conn["y"] = int(fallback_y)


# Domain-specific auto-width row targets (how many parents per row)
_DOMAIN_ROW_TARGETS = {
    "hospital": 3,    # many medium rooms → 3+ per row
    "school": 3,      # classrooms are wide, need 3 per row
    "office": 3,
    "retail": 3,
    "restaurant": 2,
    "warehouse": 2,   # large spans → 2 per row
    "parking": 6,     # stalls are narrow → many per row
    "gym": 2,
    "building": 2,    # residential default
    "residential": 2,
    "custom": 2,
    "site_plan": 2,
}

# Domain-specific stretch caps — how much the last room in a row can expand
# Parking: 0% (fixed stall sizes); Hospital: 10% (FGI sizes); others: 25%
_DOMAIN_STRETCH_CAPS = {
    "parking": 0.0,
    "hospital": 0.10,
    "school": 0.15,
    "warehouse": 0.15,
    "office": 0.20,
    "residential": 0.25,
    "building": 0.25,
}


def pack(
    rooms: list[dict],
    total_width: int = 0,
    total_depth: int = 0,
    wall: int = 150,
    corridor_width: int = 0,
    bay_module: int = 0,
    domain: str = "",
) -> dict:
    """
    Pack rooms into a bounding box using hierarchical zone-aware row packing.
    
    Only PARENT rooms participate in building-level packing.
    CHILD rooms are placed inside their parents after parent positioning.
    CONNECTOR rooms are placed between their linked parents.

    Args:
        rooms: List of {"name", "width", "height", optional "zone", "type",
               "parent_id", "placement"}
        total_width: Canvas width in mm (0 = auto-calculate)
        total_depth: Canvas depth in mm (0 = auto-calculate)
        wall: Wall thickness / gap between rooms in mm
        corridor_width: If > 0, insert a central corridor.
        bay_module: If > 0, snap parent room widths to this grid module.

    Returns:
        Dict with total_width, total_depth, actual_width, actual_depth,
        wall_thickness, corridor, rooms[], unplaced[], placed_count, etc.
    """
    if not rooms:
        return {"total_width": total_width or 1000, "total_depth": total_depth or 1000,
                "wall_thickness": wall, "placed_count": 0, "unplaced_count": 0,
                "rooms": [], "unplaced": [], "actual_width": 0, "actual_depth": 0,
                "corridor": None}

    # --- Step 1: Classify rooms into parents, children, connectors ---
    parents, children, connectors = _classify_rooms(rooms)
    
    # --- Step 2: Auto-assign orphaned children to parents ---
    _auto_assign_parents(parents, children)
    
    # --- Step 3: Ensure parents are large enough for their children ---
    _ensure_parent_sizes(parents, children, wall)

    # --- Bay grid snapping (parents only) ---
    if bay_module > 0:
        for r in parents:
            r["width"] = _snap_to_grid(r["width"], bay_module)

    # --- Sort PARENT rooms by zone priority then area descending ---
    sorted_parents = sorted(parents, key=lambda r: (
        ZONE_ORDER.get(_zone_of(r), 2),
        -(r["width"] * r["height"]),
    ))

    # --- Auto-calculate canvas width (from parents only) ---
    if total_width <= 0:
        widths = [r["width"] for r in sorted_parents]
        total_area = sum(r["width"] * r["height"] for r in sorted_parents)
        n = len(sorted_parents)
        avg_w = sum(widths) / n if widths else 3000
        # Use domain-aware rows-per-target for auto-width
        rows_target = _DOMAIN_ROW_TARGETS.get(domain.lower() if domain else "", 2)
        target_width = int(avg_w * rows_target + wall * (rows_target + 1))
        # Also compute sqrt-area fallback for proportional layout
        sqrt_width = int(math.sqrt(total_area * 1.3))
        # Use the larger of the two so we don't create impossible-narrow canvases
        total_width = max(
            max(widths) + wall * 2,
            min(target_width, max(sqrt_width, target_width)),
        )

    # Domain-specific stretch cap for row packing
    stretch_cap = _DOMAIN_STRETCH_CAPS.get(domain.lower() if domain else "", 0.25)
    # Preserve exact bay-module snapping when a structural grid is requested.
    # Stretching the last room in a row can silently break snapped spans.
    if bay_module > 0:
        stretch_cap = 0.0

    # --- Corridor mode: split parents into two bands ---
    corridor_entry = None
    if corridor_width > 0:
        result = _pack_with_corridor(sorted_parents, total_width, total_depth,
                                      wall, corridor_width, stretch_cap)
    else:
        # --- Standard row packing (no corridor) ---
        result = _pack_rows(sorted_parents, total_width, total_depth, wall, stretch_cap)

    # --- Step 4: Place children inside their packed parents ---
    # Update parent positions from pack result
    packed_parent_map = {r["name"]: r for r in result["rooms"]}
    corridor_entry = result.get("corridor")
    if corridor_entry:
        packed_parent_map[corridor_entry["name"]] = corridor_entry
    for p in parents:
        packed = packed_parent_map.get(p["name"])
        if packed:
            p["x"] = packed["x"]
            p["y"] = packed["y"]
            p["width"] = packed["width"]
            p["height"] = packed["height"]
    
    placed_children = _place_children(parents, children, wall)
    
    # --- Step 5: Place connectors between their linked parents ---
    fallback_x = max(result.get("actual_width", 0), result.get("total_width", 0)) + wall
    for index, conn in enumerate(connectors):
        pid = conn.get("parent_id")
        shared = conn.get("shared_with")
        p1 = _resolve_connector_target(pid, packed_parent_map, corridor_entry)
        p2 = _resolve_connector_target(shared, packed_parent_map, corridor_entry) if shared else None
        _place_connector(conn, p1, p2, wall, fallback_x=fallback_x, fallback_y=index * 3000)
    
    # Merge all room types into result
    all_rooms = result["rooms"] + placed_children + connectors
    result["rooms"] = all_rooms
    result["placed_count"] = len(all_rooms)
    if all_rooms:
        max_x = max((room.get("x", 0) + room.get("width", 0)) for room in all_rooms)
        max_y = max((room.get("y", 0) + room.get("height", 0)) for room in all_rooms)
        result["actual_width"] = max(result.get("actual_width", 0), max_x)
        result["actual_depth"] = max(result.get("actual_depth", 0), max_y)
        result["total_width"] = max(result.get("total_width", 0), result["actual_width"])
        result["total_depth"] = max(result.get("total_depth", 0), result["actual_depth"])
    
    return result


def _pack_rows(sorted_rooms: list[dict], total_width: int, total_depth: int,
               wall: int, stretch_cap: float = 0.25) -> dict:
    """Row-based packing: left-to-right, row-by-row."""
    placed: list[dict] = []
    unplaced: list[dict] = []
    rows: list[tuple[int, int, list[dict]]] = []
    cursor_x = 0
    cursor_y = 0
    row_height = 0
    current_row_rooms: list[dict] = []

    for room in sorted_rooms:
        w = min(room["width"], total_width)
        h = room["height"]

        if cursor_x + w <= total_width:
            entry = {**_preserve_room_metadata(room),
                     "x": cursor_x, "y": cursor_y, "width": w, "height": h}
            placed.append(entry)
            current_row_rooms.append(entry)
            row_height = max(row_height, h)
            cursor_x += w + wall
        else:
            if current_row_rooms:
                rows.append((cursor_y, row_height, current_row_rooms))
            cursor_y += row_height + wall
            cursor_x = 0
            row_height = h
            current_row_rooms = []
            entry = {**_preserve_room_metadata(room),
                     "x": 0, "y": cursor_y, "width": w, "height": h}
            placed.append(entry)
            current_row_rooms.append(entry)
            cursor_x = w + wall

    if current_row_rooms:
        rows.append((cursor_y, row_height, current_row_rooms))

    # Stretch rooms to fill row height
    for row_y, rh, row_rooms in rows:
        for rm in row_rooms:
            if rm["height"] < rh:
                rm["height"] = rh

    # Stretch last room in each row to fill horizontal gap.
    # Cap is domain-specific (parking=0%, hospital=10%, residential=25%)
    for row_y, rh, row_rooms in rows:
        if row_rooms:
            last = row_rooms[-1]
            remaining = total_width - (last["x"] + last["width"])
            max_stretch = int(last["width"] * stretch_cap)
            if 0 < remaining <= max_stretch:
                last["width"] += remaining

    actual_width = max((r["x"] + r["width"] for r in placed), default=0)
    actual_depth = max((r["y"] + r["height"] for r in placed), default=0)

    if total_depth <= 0:
        total_depth = actual_depth

    final_placed = []
    for r in placed:
        if r["y"] + r["height"] > total_depth + wall:
            unplaced.append({"name": r["name"], "width": r["width"],
                             "height": r["height"], "reason": "Exceeds total_depth"})
        else:
            final_placed.append(r)

    return {
        "total_width": max(total_width, actual_width),
        "total_depth": max(total_depth, actual_depth),
        "actual_width": actual_width,
        "actual_depth": actual_depth,
        "wall_thickness": wall,
        "placed_count": len(final_placed),
        "unplaced_count": len(unplaced),
        "rooms": final_placed,
        "unplaced": unplaced,
        "corridor": None,
    }


def _pack_with_corridor(sorted_rooms: list[dict], total_width: int,
                         total_depth: int, wall: int,
                         corridor_width: int, stretch_cap: float = 0.25) -> dict:
    """
    Pack rooms in two bands separated by a central corridor.
    Top band = public/clinical/work zones, Bottom band = private/service.
    Corridor runs east-west through the middle.
    """
    top_rooms = []
    bottom_rooms = []

    for room in sorted_rooms:
        zone = _zone_of(room)
        if zone in ("public", "clinical", "work", "circulation"):
            top_rooms.append(room)
        else:
            bottom_rooms.append(room)

    # Balance: if one band is empty, split evenly
    if not top_rooms:
        half = len(sorted_rooms) // 2
        top_rooms = sorted_rooms[:half]
        bottom_rooms = sorted_rooms[half:]
    if not bottom_rooms:
        half = len(sorted_rooms) // 2
        top_rooms = sorted_rooms[:half]
        bottom_rooms = sorted_rooms[half:]

    # Pack each band
    top_result = _pack_rows(top_rooms, total_width, 0, wall, stretch_cap)
    bottom_result = _pack_rows(bottom_rooms, total_width, 0, wall, stretch_cap)

    # Calculate corridor position
    top_depth = top_result["actual_depth"]
    corridor_y = top_depth + wall
    bottom_y = corridor_y + corridor_width + wall

    # Offset bottom rooms
    for room in bottom_result["rooms"]:
        room["y"] += bottom_y

    all_rooms = top_result["rooms"] + bottom_result["rooms"]
    all_unplaced = top_result.get("unplaced", []) + bottom_result.get("unplaced", [])

    actual_width = max(top_result["actual_width"], bottom_result["actual_width"])
    actual_depth = bottom_y + bottom_result["actual_depth"]

    if total_width <= 0:
        total_width = actual_width
    if total_depth <= 0:
        total_depth = actual_depth

    corridor_entry = {
        "name": "Corridor",
        "x": 0,
        "y": corridor_y,
        "width": max(total_width, actual_width),
        "height": corridor_width,
        "is_corridor": True,
    }

    return {
        "total_width": max(total_width, actual_width),
        "total_depth": max(total_depth, actual_depth),
        "actual_width": actual_width,
        "actual_depth": actual_depth,
        "wall_thickness": wall,
        "placed_count": len(all_rooms),
        "unplaced_count": len(all_unplaced),
        "rooms": all_rooms,
        "unplaced": all_unplaced,
        "corridor": corridor_entry,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Deterministic room packer v2")
    parser.add_argument("rooms_json", help="Path to rooms JSON file")
    parser.add_argument("--width", type=int, default=0, help="Total width in mm (0=auto)")
    parser.add_argument("--depth", type=int, default=0, help="Total depth in mm (0=auto)")
    parser.add_argument("--wall", type=int, default=150, help="Wall thickness in mm")
    parser.add_argument("--corridor", type=int, default=0,
                        help="Central corridor width in mm (0=none, 1200=residential, 2400=hospital)")
    parser.add_argument("--bay", type=int, default=0,
                        help="Bay module grid in mm (0=none, 6000=steel, 7500=concrete)")
    parser.add_argument("--auto", action="store_true", help="Auto-detect all dimensions")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print output")
    args = parser.parse_args()

    path = Path(args.rooms_json)
    if not path.exists():
        print(f"File not found: {path}", file=sys.stderr)
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        rooms = json.load(f)

    result = pack(rooms, total_width=args.width, total_depth=args.depth,
                  wall=args.wall, corridor_width=args.corridor, bay_module=args.bay)
    indent = 2 if args.pretty else None
    print(json.dumps(result, indent=indent))
    sys.exit(0 if result["unplaced_count"] == 0 else 1)


if __name__ == "__main__":
    main()
