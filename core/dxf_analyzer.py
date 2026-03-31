"""
DXF Analyzer — ezdxf-based validation engine.
Loads a DXF file, extracts entities by layer, runs geometric checks,
and returns a list of issues with locations, severities, and fix suggestions.
"""

import math
import re
from dataclasses import dataclass, field, asdict
from typing import Optional

import ezdxf
from ezdxf.math import Vec2
from shapely.geometry import Polygon, LineString, MultiLineString, box
from shapely.ops import unary_union

from core.rules import load_rules


# ------------------------------------------------------------------
# Data classes
# ------------------------------------------------------------------

@dataclass
class Issue:
    id: int
    check: str          # e.g. "UNCLOSED_POLYLINE"
    severity: str       # CRITICAL / WARNING / INFO
    message: str
    location_x: float = 0.0
    location_y: float = 0.0
    entity_handle: str = ""
    entity_layer: str = ""
    rule_key: str = ""
    expected: str = ""
    actual: str = ""
    suggested_fix: str = ""

    def to_dict(self):
        return asdict(self)


# ------------------------------------------------------------------
# Analyzer
# ------------------------------------------------------------------

class DXFAnalyzer:
    """Loads a DXF file and runs configurable validation checks."""

    def __init__(self, dxf_path: str, rules_path: str | None = None):
        self.dxf_path = dxf_path
        self.doc = ezdxf.readfile(dxf_path)
        self.msp = self.doc.modelspace()
        self.rules = load_rules(rules_path)
        self.scale = self.rules.get("unit_scale", 1.0)
        self.issues: list[Issue] = []
        self._issue_counter = 0

    def _next_id(self) -> int:
        self._issue_counter += 1
        return self._issue_counter

    # ------------------------------------------------------------------
    # Entity helpers
    # ------------------------------------------------------------------

    def _entities_on_layer(self, layer: str):
        """Yield entities whose layer matches (case-insensitive)."""
        for e in self.msp:
            if e.dxf.layer.upper() == layer.upper():
                yield e

    def _all_layers(self) -> list[str]:
        return [layer.dxf.name for layer in self.doc.layers]

    def _lwpolyline_to_shapely(self, pline) -> Optional[Polygon | LineString]:
        """Convert LWPOLYLINE to Shapely geometry."""
        try:
            pts = [(p[0], p[1]) for p in pline.get_points(format="xy")]
            if len(pts) < 2:
                return None
            if pline.closed and len(pts) >= 3:
                return Polygon(pts)
            return LineString(pts)
        except Exception:
            return None

    def _line_to_shapely(self, line) -> LineString:
        s = line.dxf.start
        e = line.dxf.end
        return LineString([(s.x, s.y), (e.x, e.y)])

    def _entity_midpoint(self, entity) -> tuple[float, float]:
        """Best-effort midpoint of an entity for issue location."""
        try:
            if entity.dxftype() == "LINE":
                s, e = entity.dxf.start, entity.dxf.end
                return ((s.x + e.x) / 2, (s.y + e.y) / 2)
            if entity.dxftype() == "LWPOLYLINE":
                pts = list(entity.get_points(format="xy"))
                if pts:
                    xs = [p[0] for p in pts]
                    ys = [p[1] for p in pts]
                    return (sum(xs) / len(xs), sum(ys) / len(ys))
            if entity.dxftype() == "CIRCLE":
                c = entity.dxf.center
                return (c.x, c.y)
            if entity.dxftype() == "INSERT":
                p = entity.dxf.insert
                return (p.x, p.y)
        except Exception:
            pass
        return (0.0, 0.0)

    def _to_mm(self, value: float) -> float:
        return value * self.scale

    def _to_sqm(self, area: float) -> float:
        return area * (self.scale ** 2) / 1e6  # mm² → m²

    # ------------------------------------------------------------------
    # Check 1: Unclosed polylines
    # ------------------------------------------------------------------

    def check_unclosed_polylines(self):
        """Detect polylines that should be closed (room boundaries) but aren't."""
        for entity in self.msp:
            if entity.dxftype() != "LWPOLYLINE":
                continue
            if entity.closed:
                continue
            pts = list(entity.get_points(format="xy"))
            if len(pts) < 3:
                continue
            # Check if start ≈ end (should be closed but flag is unset)
            dist = math.dist(pts[0], pts[-1])
            gap_threshold = 10.0 * self.scale  # 10mm tolerance
            if dist < gap_threshold:
                severity = "INFO"
                msg = f"Polyline nearly closed (gap={dist:.1f}). Consider closing it."
            else:
                severity = "WARNING"
                msg = f"Unclosed polyline on layer '{entity.dxf.layer}' — gap of {dist:.1f} units."

            mx, my = self._entity_midpoint(entity)
            self.issues.append(Issue(
                id=self._next_id(),
                check="UNCLOSED_POLYLINE",
                severity=severity,
                message=msg,
                location_x=mx, location_y=my,
                entity_handle=entity.dxf.handle,
                entity_layer=entity.dxf.layer,
                expected="Closed polyline",
                actual=f"Open (gap={dist:.1f})",
                suggested_fix=f"Close the polyline by connecting endpoint to start point.",
            ))

    # ------------------------------------------------------------------
    # Check 2: Overlapping / intersecting geometry
    # ------------------------------------------------------------------

    def check_overlapping_geometry(self):
        """Detect walls or major entities that overlap incorrectly."""
        wall_layers = ["WALLS", "WALL", "WALLS-EXT", "WALLS-INT", "A-WALL"]
        wall_geoms = []

        for entity in self.msp:
            if entity.dxf.layer.upper() not in [l.upper() for l in wall_layers]:
                continue
            geom = None
            if entity.dxftype() == "LINE":
                geom = self._line_to_shapely(entity)
            elif entity.dxftype() == "LWPOLYLINE":
                geom = self._lwpolyline_to_shapely(entity)
            if geom is not None:
                wall_geoms.append((entity, geom))

        # Pairwise intersection check (O(n²) but fine for typical drawings)
        for i in range(len(wall_geoms)):
            for j in range(i + 1, len(wall_geoms)):
                e1, g1 = wall_geoms[i]
                e2, g2 = wall_geoms[j]
                try:
                    if g1.intersects(g2) and not g1.touches(g2):
                        inter = g1.intersection(g2)
                        if inter.is_empty:
                            continue
                        # Only flag if overlap area/length is significant
                        if hasattr(inter, "area") and inter.area > 100:
                            cx, cy = inter.centroid.x, inter.centroid.y
                        elif hasattr(inter, "length") and inter.length > 50:
                            cx, cy = inter.centroid.x, inter.centroid.y
                        else:
                            continue
                        self.issues.append(Issue(
                            id=self._next_id(),
                            check="OVERLAPPING_GEOMETRY",
                            severity="CRITICAL",
                            message=f"Overlapping walls: {e1.dxf.handle} ↔ {e2.dxf.handle}",
                            location_x=cx, location_y=cy,
                            entity_handle=e1.dxf.handle,
                            entity_layer=e1.dxf.layer,
                            suggested_fix="Redraw one of the overlapping walls to remove the overlap.",
                        ))
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Check 3: Room area minimums
    # ------------------------------------------------------------------

    def check_room_areas(self):
        """Verify rooms meet minimum area requirements."""
        room_layers = ["ROOMS", "ROOM", "A-ROOM", "SPACE"]
        min_area = self.rules["min_room_area_sqm"]
        max_ratio = self.rules["max_room_aspect_ratio"]

        for entity in self.msp:
            if entity.dxf.layer.upper() not in [l.upper() for l in room_layers]:
                continue
            if entity.dxftype() != "LWPOLYLINE" or not entity.closed:
                continue

            poly = self._lwpolyline_to_shapely(entity)
            if poly is None or not isinstance(poly, Polygon):
                continue

            area_sqm = self._to_sqm(poly.area)
            mx, my = poly.centroid.x, poly.centroid.y
            bounds = poly.bounds  # (minx, miny, maxx, maxy)
            width = self._to_mm(bounds[2] - bounds[0]) / 1000  # m
            height = self._to_mm(bounds[3] - bounds[1]) / 1000

            if area_sqm < min_area:
                self.issues.append(Issue(
                    id=self._next_id(),
                    check="ROOM_TOO_SMALL",
                    severity="CRITICAL",
                    message=f"Room area {area_sqm:.1f} m² is below minimum {min_area} m²",
                    location_x=mx, location_y=my,
                    entity_handle=entity.dxf.handle,
                    entity_layer=entity.dxf.layer,
                    rule_key="min_room_area_sqm",
                    expected=f"≥ {min_area} m²",
                    actual=f"{area_sqm:.1f} m²",
                    suggested_fix=f"Increase room dimensions. Current deficit: {min_area - area_sqm:.1f} m².",
                ))

            if width > 0 and height > 0:
                ratio = max(width, height) / min(width, height)
                if ratio > max_ratio:
                    self.issues.append(Issue(
                        id=self._next_id(),
                        check="ROOM_ASPECT_RATIO",
                        severity="WARNING",
                        message=f"Room aspect ratio {ratio:.1f} exceeds max {max_ratio}",
                        location_x=mx, location_y=my,
                        entity_handle=entity.dxf.handle,
                        entity_layer=entity.dxf.layer,
                        rule_key="max_room_aspect_ratio",
                        expected=f"≤ {max_ratio}",
                        actual=f"{ratio:.1f}",
                        suggested_fix="Adjust room proportions to a more balanced width/length.",
                    ))

    # ------------------------------------------------------------------
    # Check 4: Wall thickness
    # ------------------------------------------------------------------

    def check_wall_thickness(self):
        """Check parallel wall pairs for thickness compliance."""
        wall_layers = ["WALLS", "WALL", "WALLS-EXT", "WALLS-INT", "A-WALL"]
        min_thick = self.rules["min_wall_thickness_mm"]
        max_thick = self.rules["max_wall_thickness_mm"]

        lines = []
        for entity in self.msp:
            if entity.dxf.layer.upper() not in [l.upper() for l in wall_layers]:
                continue
            if entity.dxftype() == "LINE":
                s = entity.dxf.start
                e = entity.dxf.end
                lines.append((entity, Vec2(s.x, s.y), Vec2(e.x, e.y)))

        # Find parallel line pairs and measure distance
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                e1, s1, end1 = lines[i]
                e2, s2, end2 = lines[j]

                d1 = end1 - s1
                d2 = end2 - s2
                len1 = d1.magnitude
                len2 = d2.magnitude
                if len1 < 1 or len2 < 1:
                    continue

                # Check if parallel (cross product ≈ 0)
                cross = abs(d1.x * d2.y - d1.y * d2.x)
                if cross / (len1 * len2) > 0.05:  # ~3° tolerance
                    continue

                # Distance between parallel lines
                mid2 = (s2 + end2) * 0.5
                # Project mid2 onto line1
                t = ((mid2 - s1).x * d1.x + (mid2 - s1).y * d1.y) / (len1 ** 2)
                if t < -0.1 or t > 1.1:
                    continue  # not overlapping region
                proj = s1 + d1 * t
                dist = (mid2 - proj).magnitude
                dist_mm = self._to_mm(dist)

                # Only flag pairs within plausible wall thickness range (< 600mm)
                if dist_mm > 600:
                    continue  # Too far apart to be wall pair — skip

                if dist_mm < min_thick and dist_mm > 10:  # ignore very close (same line)
                    mx = (s1.x + end2.x) / 2
                    my = (s1.y + end2.y) / 2
                    self.issues.append(Issue(
                        id=self._next_id(),
                        check="WALL_TOO_THIN",
                        severity="CRITICAL",
                        message=f"Wall thickness {dist_mm:.0f}mm < minimum {min_thick}mm",
                        location_x=mx, location_y=my,
                        entity_handle=e1.dxf.handle,
                        entity_layer=e1.dxf.layer,
                        rule_key="min_wall_thickness_mm",
                        expected=f"≥ {min_thick}mm",
                        actual=f"{dist_mm:.0f}mm",
                        suggested_fix=f"Increase wall thickness by moving one wall line outward by {min_thick - dist_mm:.0f}mm.",
                    ))
                elif dist_mm > max_thick:
                    mx = (s1.x + end2.x) / 2
                    my = (s1.y + end2.y) / 2
                    self.issues.append(Issue(
                        id=self._next_id(),
                        check="WALL_TOO_THICK",
                        severity="WARNING",
                        message=f"Wall thickness {dist_mm:.0f}mm > maximum {max_thick}mm",
                        location_x=mx, location_y=my,
                        entity_handle=e1.dxf.handle,
                        entity_layer=e1.dxf.layer,
                        rule_key="max_wall_thickness_mm",
                        expected=f"≤ {max_thick}mm",
                        actual=f"{dist_mm:.0f}mm",
                        suggested_fix="Verify wall thickness is intentional. Reduce if needed.",
                    ))

    # ------------------------------------------------------------------
    # Check 5: Layer naming conventions
    # ------------------------------------------------------------------

    def check_layer_naming(self):
        """Validate layer naming conventions and required layers."""
        existing = set(self._all_layers())
        pattern = self.rules.get("layer_name_pattern", "")
        required = self.rules.get("required_layers", [])

        # Check required layers exist
        for req in required:
            if req.upper() not in [l.upper() for l in existing]:
                self.issues.append(Issue(
                    id=self._next_id(),
                    check="MISSING_LAYER",
                    severity="WARNING",
                    message=f"Required layer '{req}' not found in drawing",
                    rule_key="required_layers",
                    expected=req,
                    actual="Missing",
                    suggested_fix=f"Create layer '{req}' and move relevant entities to it.",
                ))

        # Check naming pattern
        if pattern:
            for layer_name in existing:
                if layer_name == "0" or layer_name.startswith("CADX_"):
                    continue  # skip default and our validation layer
                if not re.match(pattern, layer_name):
                    self.issues.append(Issue(
                        id=self._next_id(),
                        check="LAYER_NAME_INVALID",
                        severity="INFO",
                        message=f"Layer '{layer_name}' doesn't match naming convention",
                        entity_layer=layer_name,
                        rule_key="layer_name_pattern",
                        expected=f"Pattern: {pattern}",
                        actual=layer_name,
                        suggested_fix=f"Rename layer to match convention (uppercase, no special chars).",
                    ))

    # ------------------------------------------------------------------
    # Check 6: Missing elements (rooms without doors/windows)
    # ------------------------------------------------------------------

    def check_missing_elements(self):
        """Check if rooms have associated doors and windows."""
        room_layers = ["ROOMS", "ROOM", "A-ROOM", "SPACE"]
        door_layers = ["DOORS", "DOOR", "A-DOOR"]
        window_layers = ["WINDOWS", "WINDOW", "A-WINDOW"]

        rooms = []
        for entity in self.msp:
            if entity.dxf.layer.upper() not in [l.upper() for l in room_layers]:
                continue
            if entity.dxftype() == "LWPOLYLINE" and entity.closed:
                poly = self._lwpolyline_to_shapely(entity)
                if poly and isinstance(poly, Polygon):
                    rooms.append((entity, poly))

        doors = []
        for entity in self.msp:
            if entity.dxf.layer.upper() not in [l.upper() for l in door_layers]:
                continue
            mx, my = self._entity_midpoint(entity)
            doors.append((mx, my))

        windows = []
        for entity in self.msp:
            if entity.dxf.layer.upper() not in [l.upper() for l in window_layers]:
                continue
            mx, my = self._entity_midpoint(entity)
            windows.append((mx, my))

        for entity, poly in rooms:
            # Buffer the room polygon slightly to catch doors/windows on walls
            buffered = poly.buffer(500 * self.scale)  # 500mm buffer

            has_door = any(buffered.contains(
                Polygon([(dx - 1, dy - 1), (dx + 1, dy - 1),
                          (dx + 1, dy + 1), (dx - 1, dy + 1)])
            ) for dx, dy in doors)

            has_window = any(buffered.contains(
                Polygon([(wx - 1, wy - 1), (wx + 1, wy - 1),
                          (wx + 1, wy + 1), (wx - 1, wy + 1)])
            ) for wx, wy in windows)

            cx, cy = poly.centroid.x, poly.centroid.y

            if not has_door and doors:  # only flag if doors layer exists
                self.issues.append(Issue(
                    id=self._next_id(),
                    check="ROOM_NO_DOOR",
                    severity="WARNING",
                    message=f"Room on layer '{entity.dxf.layer}' has no door nearby",
                    location_x=cx, location_y=cy,
                    entity_handle=entity.dxf.handle,
                    entity_layer=entity.dxf.layer,
                    suggested_fix="Add a door opening on one of the room's walls.",
                ))

            if not has_window and windows:  # only flag if windows layer exists
                self.issues.append(Issue(
                    id=self._next_id(),
                    check="ROOM_NO_WINDOW",
                    severity="INFO",
                    message=f"Room on layer '{entity.dxf.layer}' has no window nearby",
                    location_x=cx, location_y=cy,
                    entity_handle=entity.dxf.handle,
                    entity_layer=entity.dxf.layer,
                    suggested_fix="Add a window for ventilation (min 10% of floor area per NBC).",
                ))

    # ------------------------------------------------------------------
    # Check 7: Dimension consistency
    # ------------------------------------------------------------------

    def check_dimension_consistency(self):
        """Compare DIMENSION annotations against actual geometry measurements."""
        for entity in self.msp:
            if entity.dxftype() != "DIMENSION":
                continue
            try:
                # Read the dimension measurement
                measurement = entity.dxf.get("actual_measurement", None)
                text_override = entity.dxf.get("text", "")

                if measurement is None:
                    continue

                # If there's a text override, parse the number
                if text_override and text_override.strip() not in ("", "<>"):
                    try:
                        displayed = float(re.sub(r"[^\d.]", "", text_override))
                    except ValueError:
                        continue
                    # Check if displayed value matches actual
                    tolerance = max(measurement * 0.02, 1.0)  # 2% or 1 unit
                    if abs(displayed - measurement) > tolerance:
                        mx, my = self._entity_midpoint(entity)
                        self.issues.append(Issue(
                            id=self._next_id(),
                            check="DIMENSION_MISMATCH",
                            severity="CRITICAL",
                            message=f"Dimension shows {displayed} but actual is {measurement:.1f}",
                            location_x=mx, location_y=my,
                            entity_handle=entity.dxf.handle,
                            entity_layer=entity.dxf.layer,
                            expected=f"{measurement:.1f}",
                            actual=f"{displayed}",
                            suggested_fix="Update the dimension text to match actual geometry, or adjust the geometry.",
                        ))
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Run all checks
    # ------------------------------------------------------------------

    def validate(self) -> list[Issue]:
        """Run all validation checks and return issues."""
        self.issues.clear()
        self._issue_counter = 0

        self.check_unclosed_polylines()
        self.check_overlapping_geometry()
        self.check_room_areas()
        self.check_wall_thickness()
        self.check_layer_naming()
        self.check_missing_elements()
        self.check_dimension_consistency()

        return self.issues

    def get_summary(self) -> dict:
        """Return a summary of validation results."""
        critical = sum(1 for i in self.issues if i.severity == "CRITICAL")
        warning = sum(1 for i in self.issues if i.severity == "WARNING")
        info = sum(1 for i in self.issues if i.severity == "INFO")
        return {
            "total_issues": len(self.issues),
            "critical": critical,
            "warning": warning,
            "info": info,
            "status": "FAILED" if critical > 0 else ("REVIEW" if warning > 0 else "PASSED"),
            "drawing": self.dxf_path,
            "checks_run": 7,
            "layers_found": self._all_layers(),
            "entity_count": len(list(self.msp)),
        }

    def get_issues_as_dicts(self) -> list[dict]:
        return [i.to_dict() for i in self.issues]

    # ------------------------------------------------------------------
    # Drawing stats (useful for LLM context)
    # ------------------------------------------------------------------

    def get_drawing_context(self) -> dict:
        """Extract drawing metadata for LLM analysis."""
        entity_types = {}
        layer_entities = {}
        for e in self.msp:
            t = e.dxftype()
            entity_types[t] = entity_types.get(t, 0) + 1
            l = e.dxf.layer
            layer_entities[l] = layer_entities.get(l, 0) + 1

        return {
            "file": self.dxf_path,
            "entity_count": sum(entity_types.values()),
            "entity_types": entity_types,
            "layers": layer_entities,
            "drawing_units": self.doc.header.get("$INSUNITS", 0),
        }
