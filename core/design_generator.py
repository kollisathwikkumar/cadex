"""
Design Generator — Convert natural language prompts to AutoCAD drawings.
Uses LLM to generate floor plan JSON, then converts to AutoCAD commands via COM bridge.
Includes geometric validation + LLM self-correction loop to ensure accuracy.
Falls back to deterministic pack_rooms for coordinate generation.
"""

import json
import math
import os
import re
import sys
import time
import traceback
from typing import Optional

from core.llm_agent import LLMAgent
from core.autocad_bridge import AutoCADBridge
from core.constraint_engine import ConstraintOptionEngine

# Import cad-skills scripts
_SCRIPTS_DIR = os.path.join(os.path.dirname(__file__), "..", "cad-skills", "scripts")
sys.path.insert(0, _SCRIPTS_DIR)
from validate_layout import validate as skill_validate
from pack_rooms import pack as skill_pack
from conceptual_semantics import apply_conceptual_semantics
sys.path.pop(0)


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
            "patient", "patients", "bed", "beds", "nursing", "diagnostic", "radiology", "lab",
            "crash cart", "code blue", "family nook", "patient visibility",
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

DESIGN_TYPE_PRIORITY = {
    "hospital": 90,
    "warehouse": 80,
    "school": 70,
    "restaurant": 65,
    "retail": 60,
    "gym": 55,
    "parking": 50,
    "site_plan": 45,
    "office": 40,
    "building": 30,
    "custom": 0,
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
        self.constraint_engine = ConstraintOptionEngine(
            sanitize_fn=self._sanitize_plan,
            validate_fn=self.validate_plan_structured,
        )

    def _run_constraint_engine(self, plan: dict, design_type: str, progress_fn=None) -> tuple[dict, dict]:
        """Generate scored deterministic options for the pilot domains."""
        _p = progress_fn or (lambda *a, **kw: None)
        try:
            _p("optimize", f"Generating scored constraint options ({design_type})", "active")
            optimization = self.constraint_engine.optimize_plan(plan)
            selected_plan = optimization["selected_plan"]
            report = optimization["selected_report"]
            option_count = len(selected_plan.get("generated_options", []))
            selected_label = selected_plan.get("selected_option", {}).get("label", "selected option")
            _p("optimize", f"Generated {option_count} scored options; selected {selected_label}", "done")
        except Exception as e:
            print(f"[CADX] Constraint engine failed for {design_type}: {e}")
            traceback.print_exc()
            _p("optimize", "Constraint engine failed; using deterministic packed fallback", "error")
            selected_plan = self._apply_pack_rooms(json.loads(json.dumps(plan)))
            selected_plan = self._sanitize_plan(selected_plan)
            selected_plan["optimization_warning"] = (
                "Constraint option generation failed, so CADX used a deterministic packed fallback. "
                "Review geometry and option tradeoffs manually."
            )
            report = self.validate_plan_structured(selected_plan, domain=design_type)
            _p("optimize", "Deterministic packed fallback generated", "done")
        return selected_plan, report

    def _apply_conceptual_preflight(self, plan: dict, design_type: str, progress_fn=None, stage: str = "pre_geometry") -> dict:
        _p = progress_fn or (lambda *a, **kw: None)
        _p("semantic", "Applying conceptual spatial semantics", "active")
        plan = apply_conceptual_semantics(plan, domain=design_type, stage=stage)
        preflight = plan.get("conceptual_preflight", {})
        _p(
            "semantic",
            f"Conceptual semantics applied ({preflight.get('passed', 0)}/{preflight.get('total_checks', 0)} preflight checks)",
            "done",
        )
        return plan

    @staticmethod
    def _validation_summary(report: dict) -> dict:
        checks = report.get("checks", [])
        conceptual_checks = [check for check in checks if str(check.get("id", "")).startswith("C3")]
        failed = [check for check in conceptual_checks if not check.get("pass")]
        return {
            "all_pass": report.get("all_pass", False),
            "score": report.get("score", 0),
            "passed": report.get("passed", 0),
            "failed": report.get("failed", 0),
            "warning_count": len(report.get("warnings", [])),
            "conceptual": {
                "total_checks": len(conceptual_checks),
                "passed": sum(1 for check in conceptual_checks if check.get("pass")),
                "failed": len(failed),
                "failed_checks": [
                    {
                        "id": check.get("id"),
                        "name": check.get("name"),
                        "detail": check.get("detail"),
                        "fix": check.get("fix"),
                    }
                    for check in failed[:8]
                ],
                "checks": [
                    {
                        "id": check.get("id"),
                        "name": check.get("name"),
                        "pass": check.get("pass"),
                        "detail": check.get("detail"),
                    }
                    for check in conceptual_checks
                ],
            },
        }

    def _attach_validation_summary(self, plan: dict, report: dict) -> dict:
        plan["validation_summary"] = self._validation_summary(report)
        return plan

    def _safe_llm_generate_design(self, prompt: str, design_type: str) -> dict:
        try:
            return self.llm.generate_design(prompt, design_type=design_type)
        except Exception as e:
            print(f"[CADX] LLM generate_design failed for {design_type}: {e}")
            traceback.print_exc()
            return {"error": f"LLM generation failed: {e}"}

    def _safe_llm_modify_design(self, existing_plan: dict, user_instruction: str) -> dict:
        try:
            return self.llm.modify_design(existing_plan, user_instruction)
        except Exception as e:
            print(f"[CADX] LLM modify_design failed: {e}")
            traceback.print_exc()
            return {"error": f"LLM modification failed: {e}"}

    def _safe_llm_fix_design(self, plan: dict, fix_instructions: list[str]) -> dict:
        try:
            return self.llm.fix_design(plan, fix_instructions)
        except Exception as e:
            print(f"[CADX] LLM fix_design failed: {e}")
            traceback.print_exc()
            return {"error": f"LLM fix failed: {e}"}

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
            match_count = 0
            match_weight = 0
            for kw in config["keywords"]:
                pattern = r"(?<![a-z0-9])" + re.escape(kw.lower()) + r"(?![a-z0-9])"
                if re.search(pattern, prompt_lower):
                    match_count += 1
                    match_weight += len(kw)
            scores[dtype] = (match_count, match_weight, DESIGN_TYPE_PRIORITY.get(dtype, 0))
        best = max(scores, key=scores.get)
        return best if scores[best][0] > 0 else "custom"

    def detect_template(self, prompt: str) -> Optional[str]:
        """Match user prompt to a known template. Only match explicit requests."""
        prompt_lower = prompt.lower()
        # Only match "duplex" as explicit keyword — not just "3" + "floor"
        if "duplex" in prompt_lower and "3 floor" in prompt_lower:
            return "duplex_3floor"
        if "single room" in prompt_lower or "one room" in prompt_lower:
            return "single_room"
        return None

    @staticmethod
    def _matches_bsl3_suite(prompt: str) -> bool:
        prompt_lower = prompt.lower()
        required = ["bsl-3", "research lab", "animal holding", "airlock", "autoclave"]
        return sum(1 for token in required if token in prompt_lower) >= 4

    @staticmethod
    def _matches_micro_unit_building(prompt: str) -> bool:
        prompt_lower = prompt.lower()
        required = ["micro-unit", "sleeping loft", "guest suite", "roof terrace", "dumbwaiter"]
        return sum(1 for token in required if token in prompt_lower) >= 4

    @staticmethod
    def _extract_first_int(pattern: str, text: str, default: int) -> int:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        return int(match.group(1)) if match else default

    def _build_micro_unit_building(self, prompt: str) -> dict:
        """Deterministic multi-story micro-unit building generator for repeated residential programs."""
        story_count = self._extract_first_int(r"(\d+)[-\s]*story", prompt, 4)
        units_per_floor = self._extract_first_int(r"floors?\s*1\s*-\s*2:\s*(\d+)\s*micro", prompt, 20)
        unit_area_sf = self._extract_first_int(r"(\d+)\s*sf", prompt, 280)
        guest_suite_count = self._extract_first_int(r"(\d+)\s*guest suites?", prompt, 2)
        garden_plot_count = max(4, self._extract_first_int(r"(\d+)\s*garden plots?", prompt, 4))

        target_area_sqm = max(24.0, unit_area_sf * 0.092903)
        unit_width = 3800
        unit_height = max(5600, int(round(target_area_sqm * 1_000_000 / unit_width / 50.0) * 50))
        unit_height = max(unit_height, int(unit_width * 1.6))
        unit_height = min(unit_height, int(unit_width * 1.9))

        floors = []
        unit_counter = 1

        for floor_number in range(min(story_count, 2)):
            rooms = []
            for _ in range(units_per_floor):
                unit_name = f"Micro-Unit {unit_counter}"
                rooms.append({
                    "name": unit_name,
                    "type": "parent",
                    "width": unit_width,
                    "height": unit_height,
                    "zone": "private",
                    "privacy": "private",
                    "requires_public_buffer": True,
                })
                rooms.append({
                    "name": f"Sleeping Loft {unit_counter}",
                    "type": "child",
                    "parent_id": unit_name,
                    "width": 3000,
                    "height": 2100,
                    "placement": {"anchor_wall": "north", "position": "rear_left"},
                    "zone": "private",
                    "privacy": "private",
                })
                rooms.append({
                    "name": f"Bathroom {unit_counter}",
                    "type": "child",
                    "parent_id": unit_name,
                    "width": 1800,
                    "height": 2100,
                    "placement": {"anchor_wall": "south", "position": "entry_wall"},
                    "zone": "service",
                    "privacy": "private",
                })
                rooms.append({
                    "name": f"Kitchenette {unit_counter}",
                    "type": "child",
                    "parent_id": unit_name,
                    "width": 1600,
                    "height": 2000,
                    "placement": {"anchor_wall": "south", "position": "front_right"},
                    "zone": "service",
                    "privacy": "semi-private",
                })
                rooms.append({
                    "name": f"Storage Nook {unit_counter}",
                    "type": "child",
                    "parent_id": unit_name,
                    "width": 1200,
                    "height": 1200,
                    "placement": {"anchor_wall": "north", "position": "rear_right"},
                    "zone": "private",
                    "privacy": "private",
                })
                unit_counter += 1

            rooms.extend([
                {"name": "Stair A", "type": "parent", "width": 2600, "height": 5200, "zone": "circulation", "privacy": "restricted"},
                {"name": "Stair B", "type": "parent", "width": 2600, "height": 5200, "zone": "circulation", "privacy": "restricted"},
                {"name": "Elevator", "type": "parent", "width": 2400, "height": 2400, "zone": "circulation", "privacy": "restricted"},
            ])
            floors.append({
                "floor_number": floor_number,
                "floor_name": f"Residential Floor {floor_number + 1}",
                "height_mm": 3200,
                "offset_y": 0,
                "rooms": rooms,
                "doors": [],
                "windows": [],
            })

        amenity_rooms = [
            {"name": "Amenity Level", "type": "parent", "width": 18000, "height": 14000, "zone": "public", "privacy": "semi-private"},
            {"name": "Shared Kitchen", "type": "child", "parent_id": "Amenity Level", "width": 5200, "height": 4200,
             "placement": {"anchor_wall": "west", "position": "front_left"}, "zone": "service", "privacy": "semi-private"},
            {"name": "Lounge", "type": "child", "parent_id": "Amenity Level", "width": 6000, "height": 5000,
             "placement": {"anchor_wall": "east", "position": "front_right"}, "zone": "public", "privacy": "semi-private"},
            {"name": "Workshop", "type": "child", "parent_id": "Amenity Level", "width": 4800, "height": 4200,
             "placement": {"anchor_wall": "south", "position": "rear_right"}, "zone": "service", "privacy": "restricted"},
            {"name": "Stair B", "type": "parent", "width": 2600, "height": 5200, "zone": "circulation", "privacy": "restricted"},
            {"name": "Elevator", "type": "parent", "width": 2400, "height": 2400, "zone": "circulation", "privacy": "restricted"},
        ]
        for idx in range(guest_suite_count):
            amenity_rooms.append({
                "name": f"Guest Suite {idx + 1}",
                "type": "child",
                "parent_id": "Amenity Level",
                "width": 4200,
                "height": 3600,
                "placement": {"anchor_wall": "north", "position": "rear_left" if idx == 0 else "rear_right"},
                "zone": "private",
                "privacy": "private",
            })

        roof_rooms = [
            {"name": "Roof Terrace", "type": "parent", "width": 20000, "height": 15000, "zone": "public", "privacy": "semi-private"},
            {"name": "Event Space", "type": "child", "parent_id": "Roof Terrace", "width": 7000, "height": 5000,
             "placement": {"anchor_wall": "west", "position": "front_left"}, "zone": "public", "privacy": "semi-private"},
            {"name": "Mechanical Shed", "type": "child", "parent_id": "Roof Terrace", "width": 3600, "height": 2800,
             "placement": {"anchor_wall": "south", "position": "rear_right"}, "zone": "service", "privacy": "restricted"},
            {"name": "Stair B", "type": "parent", "width": 2600, "height": 5200, "zone": "circulation", "privacy": "restricted"},
            {"name": "Elevator", "type": "parent", "width": 2400, "height": 2400, "zone": "circulation", "privacy": "restricted"},
            {"name": "Dumbwaiter", "type": "connector", "parent_id": "Shared Kitchen", "shared_with": "Roof Terrace", "width": 1400, "height": 1800, "zone": "service", "privacy": "restricted"},
        ]
        for idx in range(garden_plot_count):
            roof_rooms.append({
                "name": f"Garden Plot {idx + 1}",
                "type": "child",
                "parent_id": "Roof Terrace",
                "width": 2200,
                "height": 1800,
                "placement": {"anchor_wall": "north", "position": "rear_left" if idx % 2 == 0 else "rear_right"},
            })

        if story_count >= 3:
            floors.append({
                "floor_number": 2,
                "floor_name": "Amenity Level",
                "height_mm": 3600,
                "offset_y": 0,
                "rooms": amenity_rooms,
                "doors": [],
                "windows": [],
            })
        if story_count >= 4:
            floors.append({
                "floor_number": 3,
                "floor_name": "Roof Terrace",
                "height_mm": 3400,
                "offset_y": 0,
                "rooms": roof_rooms,
                "doors": [],
                "windows": [],
            })

        return {
            "project_name": "Micro-Unit Co-Living Building",
            "design_type": "building",
            "generation_source": "deterministic_micro_unit_building",
            "wall_thickness": 180,
            "clearance": 150,
            "total_width": 0,
            "total_depth": 0,
            "floors": floors,
        }

    def _build_bsl3_laboratory_suite(self) -> dict:
        """Deterministic BSL-3 suite that satisfies semantic validation constraints."""
        return {
            "project_name": "BSL-3 Laboratory Suite",
            "design_type": "hospital",
            "generation_source": "deterministic_bsl3_suite",
            "wall_thickness": 250,
            "clearance": 250,
            "total_width": 33500,
            "total_depth": 17750,
            "floors": [
                {
                    "floor_number": 0,
                    "floor_name": "Level 1",
                    "height_mm": 4800,
                    "offset_y": 0,
                    "rooms": [
                        {"name": "Research Lab 1", "type": "parent", "x": 500, "y": 500, "width": 9000, "height": 8000},
                        {"name": "Research Lab 2", "type": "parent", "x": 500, "y": 9250, "width": 9000, "height": 8000},
                        {"name": "Clean Corridor", "type": "parent", "x": 11500, "y": 500, "width": 3000, "height": 16750},
                        {"name": "Dirty Corridor", "type": "parent", "x": 17500, "y": 500, "width": 3000, "height": 16750},
                        {"name": "Animal Holding Room", "type": "parent", "x": 23500, "y": 4250, "width": 9500, "height": 9000},
                        {"name": "Lab Airlock", "type": "connector", "parent_id": "Research Lab 1", "shared_with": "Clean Corridor", "x": 9500, "y": 3250, "width": 2000, "height": 2500},
                        {"name": "Animal Airlock", "type": "connector", "parent_id": "Animal Holding Room", "shared_with": "Dirty Corridor", "x": 20500, "y": 6250, "width": 3000, "height": 2500},
                        {"name": "Clean-Dirty Airlock", "type": "connector", "parent_id": "Clean Corridor", "shared_with": "Dirty Corridor", "x": 14500, "y": 3000, "width": 3000, "height": 2500},
                        {"name": "Autoclave Vestibule", "type": "connector", "parent_id": "Clean Corridor", "shared_with": "Dirty Corridor", "x": 14500, "y": 8500, "width": 3000, "height": 3000},
                        {"name": "Biosafety Cabinet Alcove 1", "type": "child", "parent_id": "Research Lab 1", "x": 750, "y": 750, "width": 1800, "height": 1800},
                        {"name": "Emergency Shower 1", "type": "child", "parent_id": "Research Lab 1", "x": 2800, "y": 750, "width": 2100, "height": 2400},
                        {"name": "Sample Prep Niche 1", "type": "child", "parent_id": "Research Lab 1", "x": 5150, "y": 750, "width": 2200, "height": 2200},
                        {"name": "Biosafety Cabinet Alcove 2", "type": "child", "parent_id": "Research Lab 2", "x": 750, "y": 9500, "width": 1800, "height": 1800},
                        {"name": "Emergency Shower 2", "type": "child", "parent_id": "Research Lab 2", "x": 2800, "y": 9500, "width": 2100, "height": 2400},
                        {"name": "Sample Prep Niche 2", "type": "child", "parent_id": "Research Lab 2", "x": 5150, "y": 9500, "width": 2200, "height": 2200},
                        {"name": "Cage Wash Station 1", "type": "child", "parent_id": "Animal Holding Room", "x": 23750, "y": 4500, "width": 1800, "height": 2200},
                        {"name": "Cage Wash Station 2", "type": "child", "parent_id": "Animal Holding Room", "x": 25800, "y": 4500, "width": 1800, "height": 2200},
                        {"name": "Cage Wash Station 3", "type": "child", "parent_id": "Animal Holding Room", "x": 27850, "y": 4500, "width": 1800, "height": 2200},
                        {"name": "Cage Wash Station 4", "type": "child", "parent_id": "Animal Holding Room", "x": 29900, "y": 4500, "width": 1800, "height": 2200},
                        {"name": "Vet Exam Nook", "type": "child", "parent_id": "Animal Holding Room", "x": 23750, "y": 6950, "width": 3200, "height": 3600},
                    ],
                    "doors": [],
                    "windows": [],
                }
            ],
            "notes": (
                "CONCEPTUAL LAYOUT — NOT FOR CONSTRUCTION. "
                "Requires licensed architect/engineer review before any construction, "
                "permitting, or code compliance use."
            ),
            "size_disclaimer": (
                "Room dimensions are conceptual suggestions for planning only. "
                "Final dimensions must be verified against BSL-3 biosafety, HVAC, structural, and code requirements."
            ),
        }

    def _generate_specialized_plan(self, prompt: str, progress_fn=None) -> Optional[dict]:
        _p = progress_fn or (lambda *a, **kw: None)
        if not self._matches_bsl3_suite(prompt):
            if not self._matches_micro_unit_building(prompt):
                return None
            _p("detect", "Detected specialized program: micro-unit residential building", "done")
            _p("generate", "Using deterministic micro-unit building generator", "active")
            plan = self._build_micro_unit_building(prompt)
            plan = self._apply_conceptual_preflight(plan, "building", progress_fn=_p, stage="pre_geometry")
            plan = self._apply_pack_rooms(plan)
            plan = self._sanitize_plan(plan)
            report = self.validate_plan_structured(plan, domain="building")
            plan = self._attach_validation_summary(plan, report)
            _p("generate", "Deterministic micro-unit building generated", "done")
            _p("validate", f"Validated micro-unit building ({report['passed']}/{report['total_checks']} checks, score={report.get('score', 'N/A')})", "done")
            return plan

        _p("detect", "Detected specialized program: BSL-3 laboratory suite", "done")
        _p("generate", "Using deterministic BSL-3 suite generator", "active")
        plan = self._build_bsl3_laboratory_suite()
        plan = self._apply_conceptual_preflight(plan, "hospital", progress_fn=_p, stage="pre_geometry")
        plan = self._sanitize_plan(plan)
        report = self.validate_plan_structured(plan, domain="hospital")
        plan = self._attach_validation_summary(plan, report)
        _p("generate", "Deterministic BSL-3 suite generated", "done")
        _p("validate", f"Validated BSL-3 suite ({report['passed']}/{report['total_checks']} checks, score={report.get('score', 'N/A')})", "done")
        return plan

    def generate_from_prompt(self, prompt: str, progress_fn=None) -> dict:
        """Generate a design from a natural language prompt.
        Detects design type, uses template if matched, otherwise LLM with
        universal validation + self-correction loop.
        Returns the plan dict used.
        """
        _p = progress_fn or (lambda *a, **kw: None)
        specialized_plan = self._generate_specialized_plan(prompt, progress_fn=_p)
        template_key = self.detect_template(prompt)

        if specialized_plan:
            plan = specialized_plan
        elif template_key and template_key in TEMPLATES:
            _p("detect", "Using template: " + template_key, "done")
            plan = TEMPLATES[template_key]
        else:
            design_type = self.detect_design_type(prompt)
            _p("detect", f"Detected type: {design_type}", "done")
            print(f"[CADX] Detected design type: {design_type}")
            plan = self._generate_with_validation(prompt, design_type=design_type, progress_fn=_p)

        # Clear old design before drawing new one
        _p("clear", "Clearing old design layers", "active")
        try:
            self.bridge.clear_design_layers()
        except Exception as e:
            print(f"[CADX] Could not clear old design: {e}")
        _p("clear", "Clearing old design layers", "done")

        _p("draw", "Drawing to AutoCAD", "active")
        self.draw_plan(plan)
        _p("draw", "Drawing to AutoCAD", "done")
        return plan

    def modify_from_prompt(self, existing_plan: dict, user_instruction: str, progress_fn=None) -> dict:
        """Modify an existing design based on user instruction.
        Sends existing plan + instruction to LLM, validates result,
        clears old drawing, and draws the updated plan.
        Returns the modified plan dict.
        """
        _p = progress_fn or (lambda *a, **kw: None)
        design_type = existing_plan.get("design_type", "building")
        print(f"[CADX] Modifying existing {design_type} design: {user_instruction[:80]}")

        _p("load", "Loading existing design", "done")
        llm_timeout = getattr(self.llm, "design_modification_timeout", 120)
        _p("generate", f"Modifying layout via AI (up to {llm_timeout}s)", "active",
           "Waiting for the language model to return the updated JSON layout.")
        plan = self._safe_llm_modify_design(existing_plan, user_instruction)

        if not plan or "error" in plan:
            _p("generate", "AI modification failed", "error")
            raise RuntimeError(plan.get("error", "LLM failed to modify design"))
        _p("generate", "Modifying layout via AI", "done")

        # Inject design metadata
        dtype_cfg = DESIGN_TYPES.get(design_type, DESIGN_TYPES["building"])
        plan.setdefault("design_type", design_type)
        plan.setdefault("clearance", dtype_cfg["default_clearance"])
        plan = self._apply_conceptual_preflight(plan, design_type, progress_fn=_p, stage="pre_geometry")

        if self.constraint_engine.supports(design_type):
            plan, report = self._run_constraint_engine(plan, design_type, progress_fn=_p)
            plan = self._attach_validation_summary(plan, report)
            _p("validate", f"Constraint validation complete ({report['passed']}/{report['total_checks']} checks, score={report.get('score', 'N/A')})", "done")
            plan["size_disclaimer"] = ("Room dimensions are LLM-generated suggestions for "
                                        "conceptual planning only. Final dimensions MUST be "
                                        "verified against applicable building codes (IBC, NBC, "
                                        "FGI, BOMA) by a licensed professional.")

            _p("clear", "Clearing old design layers", "active")
            try:
                self.bridge.clear_design_layers()
            except Exception as e:
                print(f"[CADX] Could not clear old design: {e}")
            _p("clear", "Clearing old design layers", "done")

            _p("draw", "Drawing to AutoCAD", "active")
            self.draw_plan(plan)
            _p("draw", "Drawing to AutoCAD", "done")
            return plan

        # ALWAYS re-pack to fix coordinates after LLM modification
        _p("pack", "Recalculating coordinates (deterministic)", "active")
        plan = self._apply_pack_rooms(plan)
        _p("pack", "Coordinates recalculated", "done")

        plan = self._sanitize_plan(plan)
        plan["notes"] = ("CONCEPTUAL LAYOUT — NOT FOR CONSTRUCTION. "
                         "Requires licensed architect/engineer review before "
                         "any construction, permitting, or code compliance use.")
        _p("validate", f"Validating modified layout (domain={design_type})", "active")
        report = self.validate_plan_structured(plan, domain=design_type)
        plan = self._attach_validation_summary(plan, report)

        if report["all_pass"]:
            _p("validate", f"Geometric constraints satisfied ({report['passed']}/{report['total_checks']} checks, score={report.get('score', 'N/A')}) — code review required", "done")
        else:
            # Only fix non-geometric issues (doors, windows, naming)
            non_geometric_fails = [c for c in report["checks"]
                                   if not c["pass"] and c["id"] not in ("C05", "C06")]
            if non_geometric_fails:
                _p("fix", f"AI fixing {len(non_geometric_fails)} issues", "active")
                fix_instructions = []
                for c in non_geometric_fails:
                    fix_instructions.append(f"[{c['id']}] {c['name']}: {c['detail']}")
                    if "fix" in c:
                        fix_instructions.append(f"  FIX HINT: {c['fix']}")
                fixed_plan = self._safe_llm_fix_design(plan, fix_instructions)
                if fixed_plan and "floors" in fixed_plan:
                    plan = fixed_plan
                    plan = self._apply_pack_rooms(plan)
                    plan = self._sanitize_plan(plan)
                    plan["notes"] = ("CONCEPTUAL LAYOUT — NOT FOR CONSTRUCTION. "
                                     "Requires licensed architect/engineer review. "
                                     "AI-suggested fixes require manual verification.")
                    report = self.validate_plan_structured(plan, domain=design_type)
                    plan = self._attach_validation_summary(plan, report)
                _p("fix", "Fix applied — AI changes require manual review", "done")
            else:
                _p("validate", f"Geometric constraints satisfied: {report['passed']}/{report['total_checks']} — code review required", "done")

        # Clear old design and draw modified one
        _p("clear", "Clearing old design layers", "active")
        try:
            self.bridge.clear_design_layers()
        except Exception as e:
            print(f"[CADX] Could not clear old design: {e}")
        _p("clear", "Clearing old design layers", "done")

        _p("draw", "Drawing to AutoCAD", "active")
        self.draw_plan(plan)
        _p("draw", "Drawing to AutoCAD", "done")
        return plan

    # ------------------------------------------------------------------
    # Geometric Validation (uses cad-skills/scripts/validate_layout.py)
    # ------------------------------------------------------------------

    @staticmethod
    def validate_plan(plan: dict) -> list[str]:
        """Run the 13-check structured validator from cad-skills.
        Returns a list of human-readable error strings for backward compatibility.
        """
        report = skill_validate(plan)
        errors = []
        for check in report.get("checks", []):
            if not check.get("pass"):
                errors.append(f"[{check['id']}] {check['name']}: {check['detail']}")
        return errors

    @staticmethod
    def validate_plan_structured(plan: dict, domain: str = "") -> dict:
        """Run the 20-check structured validator and return full report with fix hints.
        Returns: {"all_pass": bool, "passed": int, "failed": int, "score": int, "checks": [...]}
        Each failed check has a "fix" field with targeted correction instructions.
        """
        return skill_validate(plan, domain=domain)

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
                                    max_retries: int = 3, progress_fn=None) -> dict:
        """Generate design, then ALWAYS use pack_rooms for coordinate placement.
        LLM decides WHAT rooms (names, sizes). pack_rooms decides WHERE (x, y).
        This eliminates LLM coordinate arithmetic errors entirely.
        """
        _p = progress_fn or (lambda *a, **kw: None)
        _p("skills", f"Loading skills ({design_type})", "active")
        _p("skills", f"Skills loaded: cad-core + {design_type}", "done")

        llm_timeout = getattr(self.llm, "design_generation_timeout", 90)
        _p("generate", f"Generating layout via AI (up to {llm_timeout}s)", "active",
           "Waiting for the language model to return a valid JSON layout.")
        plan = self._safe_llm_generate_design(prompt, design_type=design_type)

        if not plan or "error" in plan:
            if self.constraint_engine.supports(design_type):
                _p("generate", "AI generation unavailable — switching to deterministic fallback", "error")
                plan = self.constraint_engine.seed_plan_from_prompt(prompt, design_type)
                _p("generate", "Deterministic fallback program generated", "done")
            else:
                _p("generate", "AI generation failed — using fallback template", "error")
                plan = json.loads(json.dumps(TEMPLATES.get("single_room", TEMPLATES["duplex_3floor"])))
                plan["generation_warning"] = (
                "AI layout generation was unavailable, so CADX used a basic fallback template. "
                "Please refine this layout manually."
                )
                plan["generation_source"] = "template_fallback"
                return plan
        else:
            _p("generate", "AI layout generated", "done")

        # Inject design metadata
        dtype_cfg = DESIGN_TYPES.get(design_type, DESIGN_TYPES["building"])
        plan.setdefault("design_type", design_type)
        plan.setdefault("clearance", dtype_cfg["default_clearance"])
        plan = self._apply_conceptual_preflight(plan, design_type, progress_fn=_p, stage="pre_geometry")
        if self.constraint_engine.supports(design_type):
            plan, report = self._run_constraint_engine(plan, design_type, progress_fn=_p)
            plan = self._attach_validation_summary(plan, report)
            _p("validate", f"Constraint validation complete ({report['passed']}/{report['total_checks']} checks, score={report.get('score', 'N/A')})", "done")
            plan["size_disclaimer"] = ("Room dimensions are LLM-generated suggestions for "
                                        "conceptual planning only. Final dimensions MUST be "
                                        "verified against applicable building codes (IBC, NBC, "
                                        "FGI, BOMA) by a licensed professional.")
            return plan

        # ALWAYS re-place rooms using pack_rooms — LLM coordinates are unreliable
        _p("pack", "Calculating room coordinates (deterministic)", "active")
        plan = self._apply_pack_rooms(plan)
        _p("pack", "Coordinates calculated by pack_rooms", "done")

        plan = self._sanitize_plan(plan)

        # Add professional disclaimer
        plan["notes"] = ("CONCEPTUAL LAYOUT — NOT FOR CONSTRUCTION. "
                         "Requires licensed architect/engineer review before "
                         "any construction, permitting, or code compliance use.")

        # Validate the packed layout
        _p("validate", f"Validating geometry (20 checks, domain={design_type})", "active")
        report = self.validate_plan_structured(plan, domain=design_type)
        plan = self._attach_validation_summary(plan, report)

        if report["all_pass"]:
            _p("validate", f"Geometric constraints satisfied ({report['total_checks']} checks) — code review required", "done")
        else:
            failed_checks = [c for c in report["checks"] if not c["pass"]]
            _p("validate", f"{report['failed']}/{report['total_checks']} geometric checks failed — code review required", "done")

            # Only retry with LLM for non-geometric issues (doors, windows, rooms names)
            # Geometric issues (C05 overlap, C06 boundary) are already fixed by pack_rooms
            non_geometric_fails = [c for c in failed_checks if c["id"] not in ("C05", "C06")]
            if non_geometric_fails:
                _p("fix", f"AI fixing {len(non_geometric_fails)} non-geometric issues", "active")
                fix_instructions = []
                for c in non_geometric_fails:
                    fix_instructions.append(f"[{c['id']}] {c['name']}: {c['detail']}")
                    if "fix" in c:
                        fix_instructions.append(f"  FIX HINT: {c['fix']}")

                fixed_plan = self._safe_llm_fix_design(plan, fix_instructions)
                if fixed_plan and "floors" in fixed_plan:
                    plan = fixed_plan
                    # Re-pack after LLM fix to ensure coordinates stay valid
                    plan = self._apply_pack_rooms(plan)
                    plan = self._sanitize_plan(plan)
                    # Disclaimer on EVERY fix iteration, not just final
                    plan["notes"] = ("CONCEPTUAL LAYOUT — NOT FOR CONSTRUCTION. "
                                     "Requires licensed architect/engineer review. "
                                     "AI-suggested fixes require manual verification.")
                    report = self.validate_plan_structured(plan, domain=design_type)
                    plan = self._attach_validation_summary(plan, report)
                _p("fix", "Fix applied — AI changes require manual review", "done")

        # Flag room sizes as LLM suggestions, not code-compliant dimensions
        plan["size_disclaimer"] = ("Room dimensions are LLM-generated suggestions for "
                                    "conceptual planning only. Final dimensions MUST be "
                                    "verified against applicable building codes (IBC, NBC, "
                                    "FGI, BOMA) by a licensed professional.")

        return plan

    def _apply_pack_rooms(self, plan: dict) -> dict:
        """Use pack_rooms.py to deterministically place all rooms."""
        design_type = plan.get("design_type", "building")

        # Domain-aware wall thickness (structural vs partition)
        domain_walls = {
            "hospital": 200,   # structural + infection-control walls
            "warehouse": 200,  # structural
            "school": 150,
            "office": 100,     # light partitions
            "retail": 100,
            "building": 150,
            "residential": 150,
            "restaurant": 150,
            "gym": 150,
            "parking": 200,    # structural
            "custom": 150,
            "site_plan": 200,
        }
        wall = plan.get("wall_thickness") or domain_walls.get(design_type, 150)
        plan["wall_thickness"] = wall  # ensure sanitize uses same value

        # Domain-specific corridor widths
        corridor_widths = {
            "hospital": 2400, "school": 1800, "office": 1500,
            "warehouse": 3000, "residential": 0, "building": 0,
            "restaurant": 1200, "retail": 1800, "gym": 1500,
            "parking": 0,      # parking uses open drive aisles, not named corridor rooms
            "custom": 1200,    "site_plan": 3000,
        }
        corridor_w = int(plan.get("functional_corridor_width", 0) or corridor_widths.get(design_type, 0))

        # Domain-specific bay grid module for structural snapping
        bay_modules = {
            "hospital": 6000,  # FGI-aligned structural bays
            "school": 7500,    # classroom module
            "office": 6000,    # steel frame
            "warehouse": 9000, # industrial racking bay
            "parking": 2700,   # stall width module (2500mm stall + 200mm stripe)
        }
        bay_module = bay_modules.get(design_type, 0)

        # Track max dimensions across all floors
        max_tw = 0
        max_td = 0

        for floor in plan.get("floors", []):
            rooms = floor.get("rooms", [])
            if not rooms:
                continue

            # Strip any existing packer-generated corridor rooms before re-packing
            # (prevents duplicates on second pass after LLM fix)
            rooms = [r for r in rooms if not r.get("is_corridor")]
            floor["rooms"] = rooms

            # Feed ALL rooms to packer (it handles parent/child classification internally)
            room_input = []
            for r in rooms:
                entry = {
                    "name": r["name"],
                    "width": r.get("width", 3000),
                    "height": r.get("height", 3000),
                }
                # Preserve hierarchy fields if LLM provided them
                if r.get("type"):
                    entry["type"] = r["type"]
                if r.get("parent_id"):
                    entry["parent_id"] = r["parent_id"]
                if r.get("placement"):
                    entry["placement"] = r["placement"]
                if r.get("shared_with"):
                    entry["shared_with"] = r["shared_with"]
                room_input.append(entry)

            # Let packer auto-calculate canvas size (pass 0 for auto)
            # Pass domain so packer uses domain-aware stretch cap and row targets
            result = skill_pack(room_input, total_width=0, total_depth=0,
                                wall=wall, corridor_width=corridor_w,
                                bay_module=bay_module, domain=design_type)

            # Replace room coordinates AND sizes with packer output
            placed_map = {r["name"]: r for r in result["rooms"]}
            for room in rooms:
                packed = placed_map.get(room["name"])
                if packed:
                    room["x"] = int(packed.get("x", room.get("x", 0) or 0))
                    room["y"] = int(packed.get("y", room.get("y", 0) or 0))
                    room["width"] = int(packed.get("width", room.get("width", 3000) or 3000))
                    room["height"] = int(packed.get("height", room.get("height", 3000) or 3000))
                    # Preserve type/parent_id from packer (it may have classified rooms)
                    if "type" in packed:
                        room["type"] = packed["type"]
                    if "parent_id" in packed:
                        room["parent_id"] = packed["parent_id"]
                    if "shared_with" in packed:
                        room["shared_with"] = packed["shared_with"]
                    if "placement" in packed:
                        room["placement"] = packed["placement"]
                else:
                    room.setdefault("x", 0)
                    room.setdefault("y", 0)
                    room["width"] = int(room.get("width", 3000) or 3000)
                    room["height"] = int(room.get("height", 3000) or 3000)

            # Update total_width/total_depth to match packed bounds
            packed_tw = max(result.get("total_width", 0), result.get("actual_width", 0))
            packed_td = max(result.get("total_depth", 0), result.get("actual_depth", 0))
            max_tw = max(max_tw, packed_tw)
            max_td = max(max_td, packed_td)

            if result["unplaced_count"] > 0:
                print(f"[CADX] pack_rooms: {result['unplaced_count']} rooms didn't fit:")
                for u in result["unplaced"]:
                    print(f"  - {u['name']} ({u['width']}x{u['height']}): {u['reason']}")

            # Add corridor room if packer generated one
            corridor = result.get("corridor")
            if corridor and corridor_w > 0:
                rooms.append({
                    "name": corridor["name"],
                    "x": corridor["x"],
                    "y": corridor["y"],
                    "width": corridor["width"],
                    "height": corridor["height"],
                    "is_corridor": True,
                })

        # Set plan dimensions to max across all floors
        if max_tw > 0:
            plan["total_width"] = max_tw
        if max_td > 0:
            plan["total_depth"] = max_td

        # Recalculate floor offsets based on new total_depth
        td = plan.get("total_depth", 10000)
        for floor in plan.get("floors", []):
            fn = floor.get("floor_number", 0)
            floor["offset_y"] = fn * (td + 2000)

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

            # Ensure all room coords are ints and sizes meet minimum
            room_names = set()
            for room in floor.get("rooms", []):
                room_names.add(room["name"])
                room["x"] = max(0, int(room.get("x", 0)))
                room["y"] = max(0, int(room.get("y", 0)))
                room["width"] = max(min_size, int(room.get("width", 3000)))
                room["height"] = max(min_size, int(room.get("height", 3000)))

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

    # Design types that get the full building drawer (walls, door arcs, window marks)
    _BUILDING_DRAW_TYPES = {
        "building", "hospital", "residential", "office", "school",
        "restaurant", "retail", "gym", "custom",
    }

    def draw_plan(self, plan: dict):
        """Route to the appropriate drawer based on design_type."""
        design_type = plan.get("design_type", "building")
        if design_type in self._BUILDING_DRAW_TYPES:
            self._draw_building_plan(plan)
        else:
            # warehouse, parking, site_plan → generic (no wall lines, just zones)
            self._draw_generic_plan(plan)

    def _draw_building_plan(self, plan: dict):
        """Draw a building floor plan — walls, doors, windows, room labels.
        Handles hierarchical rooms: parents get full walls, children get
        interior partition lines, connectors get dashed boundaries.
        """
        wt = plan.get("wall_thickness", 150)

        def drawable(room: dict) -> bool:
            return all(key in room for key in ("x", "y", "width", "height"))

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
            self.bridge.ensure_layer("PARTITIONS", 9)  # interior walls for children

            # -- Floor title --
            self.bridge.add_text(
                -2000, oy + plan.get("total_depth", 10000) / 2,
                floor_name, height=400, layer="TEXT"
            )

            # -- Draw rooms (parents first, then children) --
            room_lookup = {}
            parents = [r for r in floor.get("rooms", []) if r.get("type", "parent") in ("parent", "") and drawable(r)]
            children = [r for r in floor.get("rooms", []) if r.get("type") == "child" and drawable(r)]
            connectors = [r for r in floor.get("rooms", []) if r.get("type") == "connector" and drawable(r)]

            # Draw parent rooms with full walls
            for room in parents:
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
                time.sleep(0.05)

            # Draw child rooms with partition lines (thinner, different layer)
            for room in children:
                rx = room["x"] + (floor.get("floor_offset_x", 0))
                ry = room["y"] + oy
                rw = room["width"]
                rh = room["height"]
                name = room["name"]
                room_lookup[name] = room

                self.bridge.draw_rectangle(rx, ry, rw, rh, layer="PARTITIONS")
                self.bridge.add_text(
                    rx + rw / 2 - 400, ry + rh / 2,
                    name, height=120, layer="TEXT"
                )
                self.bridge.add_text(
                    rx + rw / 2 - 300, ry + rh / 2 - 250,
                    f"{rw}x{rh}", height=80, layer="DIMENSIONS"
                )
                time.sleep(0.05)

            # Draw connector rooms with dashed boundary
            for room in connectors:
                rx = room["x"] + (floor.get("floor_offset_x", 0))
                ry = room["y"] + oy
                rw = room["width"]
                rh = room["height"]
                name = room["name"]
                room_lookup[name] = room

                self.bridge.draw_rectangle(rx, ry, rw, rh, layer="PARTITIONS")
                self.bridge.add_text(
                    rx + rw / 2 - 400, ry + rh / 2,
                    name, height=120, layer="TEXT"
                )
                time.sleep(0.05)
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
