"""
Design Generator — Convert natural language prompts to AutoCAD drawings.
Uses LLM to generate floor plan JSON, then converts to AutoCAD commands via COM bridge.
Includes geometric validation + LLM self-correction loop to ensure accuracy.
Falls back to parametric templates for known building types.
"""

import json
import math
import time
from typing import Optional

from core.llm_agent import LLMAgent
from core.autocad_bridge import AutoCADBridge


# ------------------------------------------------------------------
# Parametric Templates (fallback when LLM output is unreliable)
# ------------------------------------------------------------------

TEMPLATES = {
    "duplex_3floor": {
        "project_name": "3-Floor Duplex House",
        "wall_thickness": 150,
        "total_width": 12000,
        "total_depth": 10000,
        "floors": [
            {
                "floor_number": 0,
                "floor_name": "Ground Floor",
                "height_mm": 3200,
                "offset_y": 0,
                "rooms": [
                    {"name": "Living Room",  "x": 0,    "y": 0,    "width": 5000, "height": 4000},
                    {"name": "Kitchen",      "x": 5150, "y": 0,    "width": 3500, "height": 3000},
                    {"name": "Dining",       "x": 5150, "y": 3150, "width": 3500, "height": 2850},
                    {"name": "Bedroom 1",    "x": 0,    "y": 4150, "width": 4000, "height": 3500},
                    {"name": "Bathroom 1",   "x": 4150, "y": 4150, "width": 2000, "height": 2000},
                    {"name": "Entrance",     "x": 8800, "y": 0,    "width": 3200, "height": 2500},
                    {"name": "Staircase",    "x": 8800, "y": 2650, "width": 3200, "height": 3500},
                    {"name": "Parking",      "x": 0,    "y": 7800, "width": 6000, "height": 2200},
                ],
                "doors": [
                    {"room": "Living Room",  "wall": "south", "offset": 2000, "width": 900},
                    {"room": "Kitchen",      "wall": "west",  "offset": 1000, "width": 900},
                    {"room": "Bedroom 1",    "wall": "south", "offset": 1500, "width": 900},
                    {"room": "Bathroom 1",   "wall": "south", "offset": 500,  "width": 750},
                    {"room": "Entrance",     "wall": "south", "offset": 1000, "width": 1200},
                ],
                "windows": [
                    {"room": "Living Room",  "wall": "west",  "offset": 1500, "width": 1200},
                    {"room": "Kitchen",      "wall": "north", "offset": 1000, "width": 1000},
                    {"room": "Bedroom 1",    "wall": "west",  "offset": 1200, "width": 1200},
                    {"room": "Bedroom 1",    "wall": "north", "offset": 1200, "width": 1000},
                ],
            },
            {
                "floor_number": 1,
                "floor_name": "First Floor",
                "height_mm": 3200,
                "offset_y": 12000,
                "rooms": [
                    {"name": "Master Bedroom", "x": 0,    "y": 0,    "width": 5000, "height": 4500},
                    {"name": "Bedroom 2",       "x": 5150, "y": 0,    "width": 3800, "height": 3500},
                    {"name": "Bedroom 3",       "x": 0,    "y": 4650, "width": 4000, "height": 3000},
                    {"name": "Bathroom 2",      "x": 5150, "y": 3650, "width": 2500, "height": 2500},
                    {"name": "Bathroom 3",      "x": 4150, "y": 4650, "width": 2000, "height": 2000},
                    {"name": "Balcony",         "x": 9000, "y": 0,    "width": 3000, "height": 2500},
                    {"name": "Staircase",       "x": 8800, "y": 2650, "width": 3200, "height": 3500},
                    {"name": "Hall",            "x": 0,    "y": 7800, "width": 12000,"height": 2200},
                ],
                "doors": [
                    {"room": "Master Bedroom", "wall": "east",  "offset": 2000, "width": 900},
                    {"room": "Bedroom 2",      "wall": "south", "offset": 1500, "width": 900},
                    {"room": "Bedroom 3",      "wall": "east",  "offset": 1200, "width": 900},
                    {"room": "Bathroom 2",     "wall": "west",  "offset": 800,  "width": 750},
                    {"room": "Bathroom 3",     "wall": "south", "offset": 500,  "width": 750},
                ],
                "windows": [
                    {"room": "Master Bedroom", "wall": "west",  "offset": 1800, "width": 1500},
                    {"room": "Master Bedroom", "wall": "north", "offset": 1500, "width": 1200},
                    {"room": "Bedroom 2",      "wall": "north", "offset": 1200, "width": 1200},
                    {"room": "Bedroom 3",      "wall": "west",  "offset": 1200, "width": 1200},
                    {"room": "Balcony",        "wall": "north", "offset": 500,  "width": 2000},
                ],
            },
            {
                "floor_number": 2,
                "floor_name": "Second Floor",
                "height_mm": 3200,
                "offset_y": 24000,
                "rooms": [
                    {"name": "Bedroom 4",    "x": 0,    "y": 0,    "width": 5000, "height": 4000},
                    {"name": "Study Room",   "x": 5150, "y": 0,    "width": 3500, "height": 3500},
                    {"name": "Terrace",      "x": 0,    "y": 4150, "width": 8800, "height": 5850},
                    {"name": "Bathroom 4",   "x": 5150, "y": 3650, "width": 2000, "height": 2000},
                    {"name": "Staircase",    "x": 8800, "y": 0,    "width": 3200, "height": 3500},
                    {"name": "Utility",      "x": 8800, "y": 3650, "width": 3200, "height": 2500},
                ],
                "doors": [
                    {"room": "Bedroom 4",  "wall": "east",  "offset": 1500, "width": 900},
                    {"room": "Study Room", "wall": "south", "offset": 1200, "width": 900},
                    {"room": "Bathroom 4", "wall": "south", "offset": 500,  "width": 750},
                    {"room": "Utility",    "wall": "west",  "offset": 1000, "width": 900},
                ],
                "windows": [
                    {"room": "Bedroom 4",  "wall": "west",  "offset": 1800, "width": 1500},
                    {"room": "Study Room", "wall": "north", "offset": 1000, "width": 1200},
                    {"room": "Terrace",    "wall": "west",  "offset": 3000, "width": 2000},
                ],
            },
        ],
    },
    "single_room": {
        "project_name": "Single Room",
        "wall_thickness": 150,
        "total_width": 5000,
        "total_depth": 4000,
        "floors": [
            {
                "floor_number": 0,
                "floor_name": "Ground Floor",
                "height_mm": 3200,
                "offset_y": 0,
                "rooms": [
                    {"name": "Room", "x": 0, "y": 0, "width": 5000, "height": 4000},
                ],
                "doors": [
                    {"room": "Room", "wall": "south", "offset": 2000, "width": 900},
                ],
                "windows": [
                    {"room": "Room", "wall": "east", "offset": 1200, "width": 1200},
                ],
            }
        ],
    },
}


# ------------------------------------------------------------------
# Supported Design Types (universal)
# ------------------------------------------------------------------

DESIGN_TYPES = {
    "building": {
        "label": "Residential / Commercial Building",
        "default_clearance": 150,
        "min_entity_size": 1000,
        "keywords": [
            "house", "home", "bhk", "bedroom", "apartment", "villa", "duplex",
            "bungalow", "residential", "floor plan", "storey", "story",
            "bathroom", "kitchen", "living room", "dining",
        ],
    },
    "office": {
        "label": "Office Layout",
        "default_clearance": 150,
        "min_entity_size": 1000,
        "keywords": [
            "office", "workspace", "workstation", "cubicle", "conference room",
            "meeting room", "coworking", "open plan", "reception", "cabin",
            "corporate", "startup", "it park",
        ],
    },
    "warehouse": {
        "label": "Warehouse / Industrial",
        "default_clearance": 3000,
        "min_entity_size": 2000,
        "keywords": [
            "warehouse", "factory", "storage", "logistics", "distribution",
            "loading dock", "manufacturing", "industrial", "plant", "rack",
            "assembly", "production",
        ],
    },
    "site_plan": {
        "label": "Site Plan / Campus",
        "default_clearance": 1000,
        "min_entity_size": 2000,
        "keywords": [
            "site plan", "campus", "master plan", "plot layout", "land use",
            "township", "complex", "compound", "setback", "landscape",
        ],
    },
    "hospital": {
        "label": "Hospital / Healthcare Facility",
        "default_clearance": 200,
        "min_entity_size": 1500,
        "keywords": [
            "hospital", "clinic", "healthcare", "medical", "icu", "ot",
            "operation theatre", "ward", "pharmacy", "emergency", "opd",
            "patient", "nursing", "diagnostic", "radiology", "lab",
        ],
    },
    "restaurant": {
        "label": "Restaurant / Food Service Layout",
        "default_clearance": 150,
        "min_entity_size": 1000,
        "keywords": [
            "restaurant", "cafe", "cafeteria", "food court", "canteen",
            "bar", "pub", "bakery", "kitchen layout", "dining area",
            "hotel restaurant", "banquet",
        ],
    },
    "school": {
        "label": "School / Educational Institution",
        "default_clearance": 200,
        "min_entity_size": 1500,
        "keywords": [
            "school", "classroom", "college", "university", "institute",
            "library", "auditorium", "laboratory", "staffroom", "principal",
            "playground", "education",
        ],
    },
    "retail": {
        "label": "Retail Store / Shopping Layout",
        "default_clearance": 150,
        "min_entity_size": 1000,
        "keywords": [
            "retail", "shop", "store", "mall", "showroom", "supermarket",
            "grocery", "boutique", "display", "checkout", "shopping",
        ],
    },
    "gym": {
        "label": "Gym / Fitness Center",
        "default_clearance": 200,
        "min_entity_size": 1000,
        "keywords": [
            "gym", "fitness", "workout", "exercise", "sports", "yoga",
            "swimming pool", "spa", "sauna", "locker", "training",
        ],
    },
    "parking": {
        "label": "Parking Layout",
        "default_clearance": 500,
        "min_entity_size": 2500,
        "keywords": [
            "parking", "garage", "car park", "parking lot", "vehicle",
            "multi-level parking", "basement parking", "two wheeler",
        ],
    },
    "custom": {
        "label": "Custom Layout",
        "default_clearance": 200,
        "min_entity_size": 1000,
        "keywords": [],
    },
}


# ------------------------------------------------------------------
# Design Generator
# ------------------------------------------------------------------

class DesignGenerator:
    """Converts NL prompts or templates into AutoCAD drawings.
    Supports multiple design domains: buildings, offices, warehouses, site plans.
    Uses a universal validate → LLM-fix → deterministic-fallback loop.
    """

    def __init__(self, bridge: AutoCADBridge, llm: LLMAgent):
        self.bridge = bridge
        self.llm = llm

    # ------------------------------------------------------------------
    # Design Type Detection
    # ------------------------------------------------------------------

    @staticmethod
    def detect_design_type(prompt: str) -> str:
        """Classify the user's design request into a domain type."""
        prompt_lower = prompt.lower()
        scores = {}
        for dtype, config in DESIGN_TYPES.items():
            if dtype == "custom":
                continue  # custom is the fallback, not scored
            score = sum(1 for kw in config["keywords"] if kw in prompt_lower)
            scores[dtype] = score
        best = max(scores, key=scores.get)
        return best if scores[best] > 0 else "custom"

    def detect_template(self, prompt: str) -> Optional[str]:
        """Match user prompt to a known template. Only match explicit requests."""
        prompt_lower = prompt.lower()
        # Only match "duplex" as explicit keyword — not just "3" + "floor"
        if "duplex" in prompt_lower and "3 floor" in prompt_lower:
            return "duplex_3floor"
        if "single room" in prompt_lower or "one room" in prompt_lower:
            return "single_room"
        return None

    def generate_from_prompt(self, prompt: str) -> dict:
        """Generate a design from a natural language prompt.
        Detects design type, uses template if matched, otherwise LLM with
        universal validation + self-correction loop.
        Returns the plan dict used.
        """
        template_key = self.detect_template(prompt)

        if template_key and template_key in TEMPLATES:
            plan = TEMPLATES[template_key]
        else:
            design_type = self.detect_design_type(prompt)
            print(f"[CADX] Detected design type: {design_type}")
            plan = self._generate_with_validation(prompt, design_type=design_type)

        # Clear old design before drawing new one
        try:
            self.bridge.clear_design_layers()
        except Exception as e:
            print(f"[CADX] Could not clear old design: {e}")

        self.draw_plan(plan)
        return plan

    def modify_from_prompt(self, existing_plan: dict, user_instruction: str) -> dict:
        """Modify an existing design based on user instruction.
        Sends existing plan + instruction to LLM, validates result,
        clears old drawing, and draws the updated plan.
        Returns the modified plan dict.
        """
        design_type = existing_plan.get("design_type", "building")
        print(f"[CADX] Modifying existing {design_type} design: {user_instruction[:80]}")

        plan = self.llm.modify_design(existing_plan, user_instruction)

        if not plan or "error" in plan:
            raise RuntimeError(plan.get("error", "LLM failed to modify design"))

        # Inject design metadata
        dtype_cfg = DESIGN_TYPES.get(design_type, DESIGN_TYPES["building"])
        plan.setdefault("design_type", design_type)
        plan.setdefault("clearance", dtype_cfg["default_clearance"])

        plan = self._sanitize_plan(plan)
        errors = self.validate_plan(plan)

        # Self-correction loop (same as generate)
        for attempt in range(2):
            if not errors:
                break
            print(f"[CADX] Modified design validation: {len(errors)} errors (attempt {attempt + 1}/2)")
            plan = self.llm.fix_design(plan, errors)
            if not plan or "error" in plan:
                break
            plan = self._sanitize_plan(plan)
            errors = self.validate_plan(plan)

        if errors:
            overlap_errors = [e for e in errors if "OVERLAP" in e]
            if overlap_errors:
                print(f"[CADX] {len(overlap_errors)} overlaps remain. Applying grid fix.")
                plan = self._resolve_overlaps(plan)
                plan = self._sanitize_plan(plan)

        # Clear old design and draw modified one
        try:
            self.bridge.clear_design_layers()
        except Exception as e:
            print(f"[CADX] Could not clear old design: {e}")

        self.draw_plan(plan)
        return plan

    # ------------------------------------------------------------------
    # Geometric Validation
    # ------------------------------------------------------------------

    @staticmethod
    def validate_plan(plan: dict) -> list[str]:
        """Universal geometric validator — works for any 2D layout design.
        Checks boundary violations, pairwise overlaps, clearance gaps,
        and sub-element references regardless of design domain.
        """
        errors = []
        tw = plan.get("total_width", 0)
        td = plan.get("total_depth", 0)
        clearance = plan.get("clearance", plan.get("wall_thickness", 150))
        dtype = plan.get("design_type", "building")
        dtype_cfg = DESIGN_TYPES.get(dtype, DESIGN_TYPES["building"])
        min_size = dtype_cfg.get("min_entity_size", 1000)

        if tw <= 0 or td <= 0:
            errors.append(f"Invalid canvas size: {tw}x{td}")
            return errors

        for floor in plan.get("floors", []):
            fn = floor.get("floor_name", f"Layer {floor.get('floor_number', '?')}")
            rooms = floor.get("rooms", [])

            # 1 — Boundary check: every entity must fit inside the canvas
            for r in rooms:
                rx, ry, rw, rh = r.get("x", 0), r.get("y", 0), r.get("width", 0), r.get("height", 0)
                name = r.get("name", "?")
                if rx < 0 or ry < 0:
                    errors.append(f"[{fn}] '{name}' has negative coords ({rx},{ry})")
                if rx + rw > tw:
                    errors.append(f"[{fn}] '{name}' exceeds canvas width: x({rx})+w({rw})={rx+rw} > {tw}")
                if ry + rh > td:
                    errors.append(f"[{fn}] '{name}' exceeds canvas depth: y({ry})+h({rh})={ry+rh} > {td}")
                if rw < min_size or rh < min_size:
                    errors.append(f"[{fn}] '{name}' too small: {rw}x{rh} (min {min_size})")

            # 2 — Pairwise overlap check (universal — works for any rect entities)
            for i in range(len(rooms)):
                for j in range(i + 1, len(rooms)):
                    a, b = rooms[i], rooms[j]
                    ax1, ay1, ax2, ay2 = a["x"], a["y"], a["x"] + a["width"], a["y"] + a["height"]
                    bx1, by1, bx2, by2 = b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"]
                    ox = max(0, min(ax2, bx2) - max(ax1, bx1))
                    oy = max(0, min(ay2, by2) - max(ay1, by1))
                    if ox > 0 and oy > 0:
                        errors.append(
                            f"[{fn}] OVERLAP: '{a['name']}' ({ax1},{ay1},{ax2},{ay2}) "
                            f"and '{b['name']}' ({bx1},{by1},{bx2},{by2}) "
                            f"overlap by {ox}x{oy}mm"
                        )

            # 3 — Clearance gap check (adjacent entities must have proper spacing)
            for i in range(len(rooms)):
                for j in range(i + 1, len(rooms)):
                    a, b = rooms[i], rooms[j]
                    ax1, ay1, ax2, ay2 = a["x"], a["y"], a["x"] + a["width"], a["y"] + a["height"]
                    bx1, by1, bx2, by2 = b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"]
                    # Horizontal adjacency
                    y_overlap = max(0, min(ay2, by2) - max(ay1, by1))
                    if y_overlap > 0:
                        gap = abs(ax2 - bx1) if bx1 >= ax2 else abs(bx2 - ax1) if ax1 >= bx2 else -1
                        if 0 < gap < clearance:
                            errors.append(
                                f"[{fn}] '{a['name']}' and '{b['name']}' have {gap}mm gap "
                                f"(should be {clearance}mm clearance)"
                            )
                    # Vertical adjacency
                    x_overlap = max(0, min(ax2, bx2) - max(ax1, bx1))
                    if x_overlap > 0:
                        gap = abs(ay2 - by1) if by1 >= ay2 else abs(by2 - ay1) if ay1 >= by2 else -1
                        if 0 < gap < clearance:
                            errors.append(
                                f"[{fn}] '{a['name']}' and '{b['name']}' have {gap}mm vertical gap "
                                f"(should be {clearance}mm clearance)"
                            )

            # 4 — Sub-element reference checks (doors, windows, connectors)
            room_names = {r["name"] for r in rooms}
            for door in floor.get("doors", []):
                if door.get("room") not in room_names:
                    errors.append(f"[{fn}] Door references unknown entity '{door.get('room')}'")
            for win in floor.get("windows", []):
                if win.get("room") not in room_names:
                    errors.append(f"[{fn}] Window references unknown entity '{win.get('room')}'")

        return errors

    # ------------------------------------------------------------------
    # Deterministic Overlap Resolver (fallback)
    # ------------------------------------------------------------------

    @staticmethod
    def _resolve_overlaps(plan: dict) -> dict:
        """Deterministically fix overlapping entities by re-laying them in a grid.
        Works for any design type — uses clearance from plan.
        """
        tw = plan.get("total_width", 12000)
        td = plan.get("total_depth", 10000)
        clearance = plan.get("clearance", plan.get("wall_thickness", 150))

        for floor in plan.get("floors", []):
            rooms = floor.get("rooms", [])
            if not rooms:
                continue

            # Sort entities by area (largest first) to place important ones first
            rooms_sorted = sorted(rooms, key=lambda r: r.get("width", 0) * r.get("height", 0), reverse=True)

            # Grid-based placement: place entities row by row
            placed = []
            cursor_x = 0
            cursor_y = 0
            row_max_h = 0

            for room in rooms_sorted:
                rw = min(room.get("width", 3000), tw)
                rh = min(room.get("height", 3000), td)

                # Check if entity fits in current row
                if cursor_x + rw > tw:
                    # Move to next row
                    cursor_x = 0
                    cursor_y += row_max_h + clearance
                    row_max_h = 0

                # Check if entity fits vertically
                if cursor_y + rh > td:
                    # Shrink height to fit
                    rh = max(1000, td - cursor_y)

                room["x"] = cursor_x
                room["y"] = cursor_y
                room["width"] = rw
                room["height"] = rh
                placed.append(room)

                cursor_x += rw + clearance
                row_max_h = max(row_max_h, rh)

            floor["rooms"] = placed

        return plan

    # ------------------------------------------------------------------
    # Generate with Validation + Self-Correction
    # ------------------------------------------------------------------

    def _generate_with_validation(self, prompt: str, design_type: str = "building",
                                    max_retries: int = 3) -> dict:
        """Generate design, validate, and ask LLM to fix errors. Falls back to deterministic fix.
        Works for any design type — building, office, warehouse, site plan.
        Uses 3 retries for maximum accuracy.
        """
        plan = self.llm.generate_design(prompt, design_type=design_type)

        if not plan or "error" in plan:
            return TEMPLATES.get("single_room", TEMPLATES["duplex_3floor"])

        # Inject design metadata
        dtype_cfg = DESIGN_TYPES.get(design_type, DESIGN_TYPES["building"])
        plan.setdefault("design_type", design_type)
        plan.setdefault("clearance", dtype_cfg["default_clearance"])

        plan = self._sanitize_plan(plan)
        errors = self.validate_plan(plan)

        # Self-correction loop: send errors back to LLM
        for attempt in range(max_retries):
            if not errors:
                break

            print(f"[CADX] Design validation found {len(errors)} errors (attempt {attempt + 1}/{max_retries})")
            for e in errors[:5]:
                print(f"  - {e}")

            # Ask LLM to fix the errors
            plan = self.llm.fix_design(plan, errors)
            if not plan or "error" in plan:
                break

            plan = self._sanitize_plan(plan)
            errors = self.validate_plan(plan)

        # If still has overlaps after retries, fix deterministically
        if errors:
            overlap_errors = [e for e in errors if "OVERLAP" in e]
            if overlap_errors:
                print(f"[CADX] {len(overlap_errors)} overlaps remain after LLM correction. Applying grid layout fix.")
                plan = self._resolve_overlaps(plan)
                plan = self._sanitize_plan(plan)

        return plan

    def _sanitize_plan(self, plan: dict) -> dict:
        """Validate and fix common LLM output issues before drawing.
        Universal — works for any design type.
        """
        plan.setdefault("wall_thickness", 150)
        plan.setdefault("total_width", 12000)
        plan.setdefault("total_depth", 10000)
        plan.setdefault("design_type", "custom")
        dtype = plan["design_type"]
        dtype_cfg = DESIGN_TYPES.get(dtype, DESIGN_TYPES["building"])
        plan.setdefault("clearance", dtype_cfg["default_clearance"])
        min_size = dtype_cfg.get("min_entity_size", 1000)

        tw = plan["total_width"]
        td = plan["total_depth"]

        for floor in plan.get("floors", []):
            floor.setdefault("offset_y", floor.get("floor_number", 0) * (td + 2000))
            floor.setdefault("height_mm", 3200)

            room_names = set()
            for room in floor.get("rooms", []):
                room_names.add(room["name"])
                # Clamp rooms to fit within building footprint
                room["x"] = max(0, min(int(room.get("x", 0)), tw - min_size))
                room["y"] = max(0, min(int(room.get("y", 0)), td - min_size))
                room["width"] = max(min_size, int(room.get("width", 3000)))
                room["height"] = max(min_size, int(room.get("height", 3000)))
                if room["x"] + room["width"] > tw:
                    room["width"] = max(min_size, tw - room["x"])
                if room["y"] + room["height"] > td:
                    room["height"] = max(min_size, td - room["y"])

            # Fix doors — ensure they reference valid rooms and fit on walls
            valid_doors = []
            for door in floor.get("doors", []):
                if door.get("room") not in room_names:
                    continue
                room = next(r for r in floor["rooms"] if r["name"] == door["room"])
                wall = door.get("wall", "south")
                wall_len = room["width"] if wall in ("north", "south") else room["height"]
                dw = min(int(door.get("width", 900)), wall_len - 400)
                offset = int(door.get("offset", 200))
                if offset + dw > wall_len - 200:
                    offset = max(200, wall_len - dw - 200)
                door["offset"] = offset
                door["width"] = max(600, dw)
                valid_doors.append(door)
            floor["doors"] = valid_doors

            # Fix windows — ensure they reference valid rooms and fit on walls
            valid_windows = []
            for window in floor.get("windows", []):
                if window.get("room") not in room_names:
                    continue
                room = next(r for r in floor["rooms"] if r["name"] == window["room"])
                wall = window.get("wall", "north")
                wall_len = room["width"] if wall in ("north", "south") else room["height"]
                ww = min(int(window.get("width", 1200)), wall_len - 600)
                offset = int(window.get("offset", 300))
                if offset + ww > wall_len - 300:
                    offset = max(300, wall_len - ww - 300)
                window["offset"] = offset
                window["width"] = max(600, ww)
                valid_windows.append(window)
            floor["windows"] = valid_windows

        return plan

    def draw_plan(self, plan: dict):
        """Route to the appropriate drawer based on design_type."""
        design_type = plan.get("design_type", "building")
        if design_type == "building":
            self._draw_building_plan(plan)
        else:
            self._draw_generic_plan(plan)

    def _draw_building_plan(self, plan: dict):
        """Draw a building floor plan — walls, doors, windows, room labels."""
        wt = plan.get("wall_thickness", 150)

        for floor in plan.get("floors", []):
            oy = floor.get("offset_y", 0)
            floor_name = floor.get("floor_name", f"Floor {floor.get('floor_number', 0)}")

            # Create layers for this floor
            self.bridge.ensure_layer("WALLS", 7)
            self.bridge.ensure_layer("DOORS", 3)
            self.bridge.ensure_layer("WINDOWS", 5)
            self.bridge.ensure_layer("ROOMS", 8)
            self.bridge.ensure_layer("TEXT", 7)
            self.bridge.ensure_layer("DIMENSIONS", 2)

            # -- Floor title --
            self.bridge.add_text(
                -2000, oy + plan.get("total_depth", 10000) / 2,
                floor_name, height=400, layer="TEXT"
            )

            # -- Draw rooms --
            room_lookup = {}
            for room in floor.get("rooms", []):
                rx = room["x"] + (floor.get("floor_offset_x", 0))
                ry = room["y"] + oy
                rw = room["width"]
                rh = room["height"]
                name = room["name"]
                room_lookup[name] = room

                self.bridge.draw_rectangle(rx, ry, rw, rh, layer="ROOMS")
                self._draw_walls(rx, ry, rw, rh, wt)
                self.bridge.add_text(
                    rx + rw / 2 - 500, ry + rh / 2,
                    name, height=150, layer="TEXT"
                )
                self.bridge.add_text(
                    rx + rw / 2 - 400, ry + rh / 2 - 300,
                    f"{rw}x{rh}", height=100, layer="DIMENSIONS"
                )
                time.sleep(0.05)  # let AutoCAD process before next entity
            for door in floor.get("doors", []):
                room = room_lookup.get(door.get("room", ""))
                if not room:
                    continue
                self._draw_door(
                    room["x"], room["y"] + oy,
                    room["width"], room["height"],
                    door["wall"], door["offset"], door["width"],
                )

            # -- Draw windows --
            for window in floor.get("windows", []):
                room = room_lookup.get(window.get("room", ""))
                if not room:
                    continue
                self._draw_window(
                    room["x"], room["y"] + oy,
                    room["width"], room["height"],
                    window["wall"], window["offset"], window["width"],
                )

            # -- Outer boundary --
            tw = plan.get("total_width", 12000)
            td = plan.get("total_depth", 10000)
            self.bridge.draw_rectangle(
                -wt, oy - wt, tw + 2 * wt, td + 2 * wt, layer="WALLS"
            )

        self.bridge.zoom_extents()
        self.bridge.regen()

    def _draw_generic_plan(self, plan: dict):
        """Draw a generic layout — works for offices, warehouses, site plans, etc.
        Draws: entity boundaries, labels, dimensions, openings (simplified doors),
        and an outer boundary. No wall lines or arc swings.
        """
        clearance = plan.get("clearance", plan.get("wall_thickness", 150))
        design_type = plan.get("design_type", "custom")

        # Colour scheme per design type
        entity_colour = {"office": 4, "warehouse": 6, "site_plan": 3}.get(design_type, 8)

        for floor in plan.get("floors", []):
            oy = floor.get("offset_y", 0)
            layer_name = floor.get("floor_name", f"Layer {floor.get('floor_number', 0)}")

            # Create layers
            self.bridge.ensure_layer("ZONES", entity_colour)
            self.bridge.ensure_layer("BOUNDARY", 7)
            self.bridge.ensure_layer("TEXT", 7)
            self.bridge.ensure_layer("DIMENSIONS", 2)
            self.bridge.ensure_layer("OPENINGS", 3)

            # -- Layer title --
            self.bridge.add_text(
                -3000, oy + plan.get("total_depth", 10000) / 2,
                layer_name, height=400, layer="TEXT"
            )

            # -- Draw entities --
            entity_lookup = {}
            for entity in floor.get("rooms", []):
                ex = entity["x"] + floor.get("floor_offset_x", 0)
                ey = entity["y"] + oy
                ew = entity["width"]
                eh = entity["height"]
                name = entity["name"]
                entity_lookup[name] = entity

                # Entity boundary rectangle
                self.bridge.draw_rectangle(ex, ey, ew, eh, layer="ZONES")

                # Diagonal cross for emphasis (warehouse racks, site buildings, etc.)
                if design_type in ("warehouse", "site_plan"):
                    self.bridge.draw_line(ex, ey, ex + ew, ey + eh, layer="ZONES")
                    self.bridge.draw_line(ex + ew, ey, ex, ey + eh, layer="ZONES")

                # Entity label
                self.bridge.add_text(
                    ex + ew / 2 - 500, ey + eh / 2,
                    name, height=150, layer="TEXT"
                )

                # Dimensions
                area_sqm = (ew * eh) / 1_000_000
                self.bridge.add_text(
                    ex + ew / 2 - 400, ey + eh / 2 - 300,
                    f"{ew}x{eh} ({area_sqm:.1f}sqm)", height=100, layer="DIMENSIONS"
                )
                time.sleep(0.05)  # let AutoCAD process before next entity
            for door in floor.get("doors", []):
                ent = entity_lookup.get(door.get("room", ""))
                if not ent:
                    continue
                self._draw_opening(
                    ent["x"], ent["y"] + oy,
                    ent["width"], ent["height"],
                    door.get("wall", "south"), door.get("offset", 0), door.get("width", 900),
                )

            # -- Outer boundary --
            tw = plan.get("total_width", 12000)
            td = plan.get("total_depth", 10000)
            self.bridge.draw_rectangle(
                -clearance, oy - clearance,
                tw + 2 * clearance, td + 2 * clearance,
                layer="BOUNDARY"
            )

        self.bridge.zoom_extents()
        self.bridge.regen()

    # ------------------------------------------------------------------
    # Drawing helpers
    # ------------------------------------------------------------------

    def _draw_walls(self, x: float, y: float, w: float, h: float, wt: float):
        """Draw 4 wall lines around a room."""
        # Bottom wall
        self.bridge.draw_line(x, y, x + w, y, layer="WALLS")
        # Top wall
        self.bridge.draw_line(x, y + h, x + w, y + h, layer="WALLS")
        # Left wall
        self.bridge.draw_line(x, y, x, y + h, layer="WALLS")
        # Right wall
        self.bridge.draw_line(x + w, y, x + w, y + h, layer="WALLS")

    def _draw_door(self, rx: float, ry: float, rw: float, rh: float,
                   wall: str, offset: float, width: float):
        """Draw a door symbol (gap in wall + arc swing)."""
        if wall == "south":
            dx = rx + offset
            dy = ry
            # Door swing arc (quarter circle inward)
            self.bridge.draw_arc(dx, dy, width, 0, math.pi / 2, layer="DOORS")
            self.bridge.draw_line(dx, dy, dx + width, dy, layer="DOORS")
        elif wall == "north":
            dx = rx + offset
            dy = ry + rh
            self.bridge.draw_arc(dx, dy, width, -math.pi / 2, 0, layer="DOORS")
            self.bridge.draw_line(dx, dy, dx + width, dy, layer="DOORS")
        elif wall == "west":
            dx = rx
            dy = ry + offset
            self.bridge.draw_arc(dx, dy, width, 0, math.pi / 2, layer="DOORS")
            self.bridge.draw_line(dx, dy, dx, dy + width, layer="DOORS")
        elif wall == "east":
            dx = rx + rw
            dy = ry + offset
            self.bridge.draw_arc(dx, dy, width, math.pi / 2, math.pi, layer="DOORS")
            self.bridge.draw_line(dx, dy, dx, dy + width, layer="DOORS")

    def _draw_window(self, rx: float, ry: float, rw: float, rh: float,
                     wall: str, offset: float, width: float):
        """Draw a window symbol (double line on wall)."""
        gap = 50  # visual gap for window symbol
        if wall == "south":
            wx = rx + offset
            wy = ry
            self.bridge.draw_line(wx, wy - gap, wx + width, wy - gap, layer="WINDOWS")
            self.bridge.draw_line(wx, wy + gap, wx + width, wy + gap, layer="WINDOWS")
            self.bridge.draw_line(wx, wy - gap, wx, wy + gap, layer="WINDOWS")
            self.bridge.draw_line(wx + width, wy - gap, wx + width, wy + gap, layer="WINDOWS")
        elif wall == "north":
            wx = rx + offset
            wy = ry + rh
            self.bridge.draw_line(wx, wy - gap, wx + width, wy - gap, layer="WINDOWS")
            self.bridge.draw_line(wx, wy + gap, wx + width, wy + gap, layer="WINDOWS")
            self.bridge.draw_line(wx, wy - gap, wx, wy + gap, layer="WINDOWS")
            self.bridge.draw_line(wx + width, wy - gap, wx + width, wy + gap, layer="WINDOWS")
        elif wall == "west":
            wx = rx
            wy = ry + offset
            self.bridge.draw_line(wx - gap, wy, wx - gap, wy + width, layer="WINDOWS")
            self.bridge.draw_line(wx + gap, wy, wx + gap, wy + width, layer="WINDOWS")
            self.bridge.draw_line(wx - gap, wy, wx + gap, wy, layer="WINDOWS")
            self.bridge.draw_line(wx - gap, wy + width, wx + gap, wy + width, layer="WINDOWS")
        elif wall == "east":
            wx = rx + rw
            wy = ry + offset
            self.bridge.draw_line(wx - gap, wy, wx - gap, wy + width, layer="WINDOWS")
            self.bridge.draw_line(wx + gap, wy, wx + gap, wy + width, layer="WINDOWS")
            self.bridge.draw_line(wx - gap, wy, wx + gap, wy, layer="WINDOWS")
            self.bridge.draw_line(wx - gap, wy + width, wx + gap, wy + width, layer="WINDOWS")

    def _draw_opening(self, rx: float, ry: float, rw: float, rh: float,
                      wall: str, offset: float, width: float):
        """Draw a simple opening symbol — a thick gap line on the entity wall.
        Used by the generic drawer for non-building designs.
        """
        if wall == "south":
            self.bridge.draw_line(rx + offset, ry, rx + offset + width, ry, layer="OPENINGS")
        elif wall == "north":
            self.bridge.draw_line(rx + offset, ry + rh, rx + offset + width, ry + rh, layer="OPENINGS")
        elif wall == "west":
            self.bridge.draw_line(rx, ry + offset, rx, ry + offset + width, layer="OPENINGS")
        elif wall == "east":
            self.bridge.draw_line(rx + rw, ry + offset, rx + rw, ry + offset + width, layer="OPENINGS")
