"""
Validation Rules — Load JSON rule configs and match against entities.
"""

import json
import os
from typing import Any

DEFAULT_RULES = {
    "min_room_area_sqm": 9.5,
    "min_wall_thickness_mm": 150,
    "max_wall_thickness_mm": 300,
    "min_door_width_mm": 750,
    "max_door_width_mm": 1200,
    "min_window_area_sqm": 0.5,
    "ventilation_pct_of_floor": 10,
    "max_stair_riser_mm": 160,
    "min_stair_tread_mm": 250,
    "min_ceiling_height_m": 2.7,
    "setback_front_m": 4.5,
    "setback_side_m": 1.0,
    "setback_rear_m": 2.0,
    "required_layers": ["WALLS", "DOORS", "WINDOWS", "STAIRS", "ROOMS", "DIMENSIONS"],
    "layer_name_pattern": "^[A-Z][A-Z0-9_-]*$",
    "min_room_width_m": 2.4,
    "min_room_length_m": 3.0,
    "max_room_aspect_ratio": 3.0,
    "unit_scale": 1.0,  # multiplier to convert drawing units to mm
}


def load_rules(rules_path: str | None = None) -> dict[str, Any]:
    """Load rules from a JSON file, merged with defaults."""
    rules = dict(DEFAULT_RULES)
    if rules_path and os.path.isfile(rules_path):
        with open(rules_path, "r", encoding="utf-8") as f:
            overrides = json.load(f)
        rules.update(overrides)
    return rules


def get_rule_description(rule_key: str) -> str:
    """Human-readable description for a rule."""
    desc = {
        "min_room_area_sqm": "Minimum room area in square meters",
        "min_wall_thickness_mm": "Minimum wall thickness in millimeters",
        "max_wall_thickness_mm": "Maximum wall thickness in millimeters",
        "min_door_width_mm": "Minimum door opening width in millimeters",
        "min_window_area_sqm": "Minimum window area in square meters",
        "ventilation_pct_of_floor": "Minimum ventilation area as % of floor area",
        "max_stair_riser_mm": "Maximum stair riser height in millimeters",
        "min_stair_tread_mm": "Minimum stair tread depth in millimeters",
        "min_ceiling_height_m": "Minimum floor-to-ceiling height in meters",
        "setback_front_m": "Minimum front setback from property line",
        "setback_side_m": "Minimum side setback from property line",
        "required_layers": "Layers that must be present in the drawing",
        "min_room_width_m": "Minimum room width in meters",
        "max_room_aspect_ratio": "Maximum room length-to-width ratio",
    }
    return desc.get(rule_key, rule_key)
