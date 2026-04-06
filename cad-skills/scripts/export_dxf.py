"""
export_dxf.py — DXF exporter for CADX Agent Skills

Takes a validated layout JSON and produces a .dxf file using ezdxf.
Draws walls as rectangles, doors as arcs, windows as dashed lines,
and labels each room with centered text.

Usage (CLI):
    python export_dxf.py layout.json output.dxf
    python export_dxf.py layout.json output.dxf --scale 1

Usage (import):
    from export_dxf import export
    export(layout_dict, "output.dxf")

Requires: pip install ezdxf
"""

import json
import math
import sys
from pathlib import Path
from typing import Any

try:
    import ezdxf
    from ezdxf.enums import TextEntityAlignment
except ImportError:
    print("ERROR: ezdxf not installed. Run: pip install ezdxf", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

LAYER_WALLS = "WALLS"
LAYER_DOORS = "DOORS"
LAYER_WINDOWS = "WINDOWS"
LAYER_TEXT = "TEXT"
LAYER_DIMS = "DIMENSIONS"

WALL_COLOR = 7   # white
DOOR_COLOR = 3   # green
WINDOW_COLOR = 5 # blue
TEXT_COLOR = 2   # yellow


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_wall_point(room: dict, wall: str, offset: float) -> tuple:
    """Return the (x, y) origin of a door/window on a given wall."""
    x, y, w, h = room["x"], room["y"], room["width"], room["height"]
    if wall == "south":
        return (x + offset, y)
    elif wall == "north":
        return (x + offset, y + h)
    elif wall == "west":
        return (x, y + offset)
    elif wall == "east":
        return (x + w, y + offset)
    return (x, y)


def _draw_room(msp: Any, room: dict, wt: float):
    """Draw a room rectangle with wall thickness."""
    x, y, w, h = room["x"], room["y"], room["width"], room["height"]
    # Outer rectangle
    points = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    msp.add_lwpolyline(points, dxfattribs={"layer": LAYER_WALLS, "color": WALL_COLOR})
    # Room label (centered)
    cx = x + w / 2
    cy = y + h / 2
    text_height = min(w, h) * 0.06
    text_height = max(150, min(text_height, 500))
    msp.add_text(
        room["name"],
        height=text_height,
        dxfattribs={"layer": LAYER_TEXT, "color": TEXT_COLOR},
    ).set_placement((cx, cy), align=TextEntityAlignment.MIDDLE_CENTER)


def _draw_door(msp: Any, door: dict, room_map: dict):
    """Draw a door as an arc (swing indicator) + gap in wall."""
    room = room_map.get(door.get("room"))
    if not room:
        return
    wall = door.get("wall", "south")
    offset = door.get("offset", 0)
    dw = door.get("width", 900)

    px, py = _get_wall_point(room, wall, offset)

    # Door swing arc
    radius = dw
    if wall == "south":
        msp.add_arc(
            center=(px, py), radius=radius,
            start_angle=0, end_angle=90,
            dxfattribs={"layer": LAYER_DOORS, "color": DOOR_COLOR})
    elif wall == "north":
        msp.add_arc(
            center=(px, py), radius=radius,
            start_angle=180, end_angle=270,
            dxfattribs={"layer": LAYER_DOORS, "color": DOOR_COLOR})
    elif wall == "west":
        msp.add_arc(
            center=(px, py), radius=radius,
            start_angle=270, end_angle=360,
            dxfattribs={"layer": LAYER_DOORS, "color": DOOR_COLOR})
    elif wall == "east":
        msp.add_arc(
            center=(px, py), radius=radius,
            start_angle=90, end_angle=180,
            dxfattribs={"layer": LAYER_DOORS, "color": DOOR_COLOR})


def _draw_window(msp: Any, window: dict, room_map: dict):
    """Draw a window as a triple-line mark on the wall."""
    room = room_map.get(window.get("room"))
    if not room:
        return
    wall = window.get("wall", "south")
    offset = window.get("offset", 0)
    ww = window.get("width", 1200)

    px, py = _get_wall_point(room, wall, offset)

    if wall in ("south", "north"):
        # Horizontal window
        gap = 60
        for dy in (-gap, 0, gap):
            msp.add_line(
                (px, py + dy), (px + ww, py + dy),
                dxfattribs={"layer": LAYER_WINDOWS, "color": WINDOW_COLOR})
    else:
        # Vertical window
        gap = 60
        for dx in (-gap, 0, gap):
            msp.add_line(
                (px + dx, py), (px + dx, py + ww),
                dxfattribs={"layer": LAYER_WINDOWS, "color": WINDOW_COLOR})


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def export(layout: dict, output_path: str, scale: float = 1.0):
    """Export layout dict to a DXF file."""
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()

    # Create layers
    doc.layers.add(LAYER_WALLS, color=WALL_COLOR)
    doc.layers.add(LAYER_DOORS, color=DOOR_COLOR)
    doc.layers.add(LAYER_WINDOWS, color=WINDOW_COLOR)
    doc.layers.add(LAYER_TEXT, color=TEXT_COLOR)

    wt = layout.get("wall_thickness", 150) * scale

    for floor in layout.get("floors", []):
        offset_y = floor.get("offset_y", 0) * scale
        room_map = {}

        # Apply scale and floor offset
        for room in floor.get("rooms", []):
            scaled = {
                "name": room["name"],
                "x": room["x"] * scale,
                "y": room["y"] * scale + offset_y,
                "width": room["width"] * scale,
                "height": room["height"] * scale,
            }
            room_map[room["name"]] = scaled
            _draw_room(msp, scaled, wt)

        for door in floor.get("doors", []):
            scaled_door = {
                "room": door["room"],
                "wall": door["wall"],
                "offset": door.get("offset", 0) * scale,
                "width": door.get("width", 900) * scale,
            }
            _draw_door(msp, scaled_door, room_map)

        for window in floor.get("windows", []):
            scaled_win = {
                "room": window["room"],
                "wall": window["wall"],
                "offset": window.get("offset", 0) * scale,
                "width": window.get("width", 1200) * scale,
            }
            _draw_window(msp, scaled_win, room_map)

    doc.saveas(output_path)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    import argparse
    parser = argparse.ArgumentParser(description="Export CADX layout to DXF")
    parser.add_argument("layout_json", help="Path to layout JSON file")
    parser.add_argument("output_dxf", help="Output DXF file path")
    parser.add_argument("--scale", type=float, default=1.0, help="Scale factor (default 1.0)")
    args = parser.parse_args()

    path = Path(args.layout_json)
    if not path.exists():
        print(f"File not found: {path}", file=sys.stderr)
        sys.exit(1)
    with open(path, "r", encoding="utf-8") as f:
        layout = json.load(f)

    export(layout, args.output_dxf, scale=args.scale)
    print(f"Exported: {args.output_dxf}")


if __name__ == "__main__":
    main()
