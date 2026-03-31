"""
Live Analyzer — Real-time validation using AutoCAD COM data.
Reads entities directly from AutoCAD's drawing database (no DXF export).
This gives exact coordinates, live state, and zero export artifacts.
"""

import math
import re
from dataclasses import dataclass, asdict

from shapely.geometry import Polygon, LineString, Point
from core.rules import load_rules


@dataclass
class Issue:
    id: int
    check: str
    severity: str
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


class LiveAnalyzer:
    """Validates AutoCAD drawing in real-time using COM entity data."""

    def __init__(self, bridge, rules_path: str | None = None):
        self.bridge = bridge
        self.rules = load_rules(rules_path)
        self.scale = self.rules.get("unit_scale", 1.0)
        self.issues: list[Issue] = []
        self._issue_counter = 0
        self._entities: list[dict] = []
        self._layers: list[str] = []

    def _next_id(self) -> int:
        self._issue_counter += 1
        return self._issue_counter

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _to_mm(self, value: float) -> float:
        return value * self.scale

    def _to_sqm(self, area: float) -> float:
        return area * (self.scale ** 2) / 1e6

    def _entities_on_layers(self, layer_names: list[str]) -> list[dict]:
        upper = {l.upper() for l in layer_names}
        return [e for e in self._entities if e["layer"].upper() in upper]

    def _midpoint(self, ent: dict) -> tuple[float, float]:
        if "points" in ent and ent["points"]:
            pts = ent["points"]
            return (sum(p[0] for p in pts) / len(pts),
                    sum(p[1] for p in pts) / len(pts))
        if "start" in ent and "end" in ent:
            s, e = ent["start"], ent["end"]
            return ((s[0] + e[0]) / 2, (s[1] + e[1]) / 2)
        if "center" in ent:
            return ent["center"]
        return (0.0, 0.0)

    def _points_to_polygon(self, ent: dict):
        pts = ent.get("points", [])
        if len(pts) >= 3:
            try:
                return Polygon(pts)
            except Exception:
                pass
        return None

    def _to_linestring(self, ent: dict):
        if ent["type"] == "AcDbLine" and "start" in ent and "end" in ent:
            return LineString([ent["start"], ent["end"]])
        if "points" in ent and len(ent["points"]) >= 2:
            return LineString(ent["points"])
        return None

    # ------------------------------------------------------------------
    # Check 1: Unclosed polylines
    # ------------------------------------------------------------------

    def check_unclosed_polylines(self):
        pline_types = {"AcDbPolyline", "AcDb2dPolyline", "AcDb3dPolyline"}
        for ent in self._entities:
            if ent["type"] not in pline_types:
                continue
            if ent.get("closed", False):
                continue
            pts = ent.get("points", [])
            if len(pts) < 3:
                continue
            dist = math.dist(pts[0], pts[-1])
            gap_threshold = 10.0 * self.scale
            if dist < gap_threshold:
                severity, msg = "INFO", f"Polyline nearly closed (gap={dist:.1f}). Consider closing it."
            else:
                severity = "WARNING"
                msg = f"Unclosed polyline on layer '{ent['layer']}' — gap of {dist:.1f} units."
            mx, my = self._midpoint(ent)
            self.issues.append(Issue(
                id=self._next_id(), check="UNCLOSED_POLYLINE", severity=severity,
                message=msg, location_x=mx, location_y=my,
                entity_handle=ent["handle"], entity_layer=ent["layer"],
                expected="Closed polyline", actual=f"Open (gap={dist:.1f})",
                suggested_fix="Close the polyline by connecting endpoint to start point.",
            ))

    # ------------------------------------------------------------------
    # Check 2: Overlapping geometry
    # ------------------------------------------------------------------

    def check_overlapping_geometry(self):
        wall_layers = ["WALLS", "WALL", "WALLS-EXT", "WALLS-INT", "A-WALL"]
        wall_geoms = []
        for ent in self._entities_on_layers(wall_layers):
            geom = self._to_linestring(ent)
            if geom is None and ent.get("closed") and "points" in ent:
                geom = self._points_to_polygon(ent)
            if geom is not None:
                wall_geoms.append((ent, geom))

        for i in range(len(wall_geoms)):
            for j in range(i + 1, len(wall_geoms)):
                e1, g1 = wall_geoms[i]
                e2, g2 = wall_geoms[j]
                try:
                    if g1.intersects(g2) and not g1.touches(g2):
                        inter = g1.intersection(g2)
                        if inter.is_empty:
                            continue
                        if hasattr(inter, "area") and inter.area > 100:
                            cx, cy = inter.centroid.x, inter.centroid.y
                        elif hasattr(inter, "length") and inter.length > 50:
                            cx, cy = inter.centroid.x, inter.centroid.y
                        else:
                            continue
                        self.issues.append(Issue(
                            id=self._next_id(), check="OVERLAPPING_GEOMETRY",
                            severity="CRITICAL",
                            message=f"Overlapping walls: {e1['handle']} ↔ {e2['handle']}",
                            location_x=cx, location_y=cy,
                            entity_handle=e1["handle"], entity_layer=e1["layer"],
                            suggested_fix="Redraw one of the overlapping walls to remove the overlap.",
                        ))
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Check 3: Room area minimums
    # ------------------------------------------------------------------

    def check_room_areas(self):
        room_layers = ["ROOMS", "ROOM", "A-ROOM", "SPACE"]
        min_area = self.rules["min_room_area_sqm"]
        max_ratio = self.rules["max_room_aspect_ratio"]

        for ent in self._entities_on_layers(room_layers):
            if not ent.get("closed"):
                continue
            poly = self._points_to_polygon(ent)
            if poly is None:
                continue

            area_sqm = self._to_sqm(poly.area)
            mx, my = poly.centroid.x, poly.centroid.y
            bounds = poly.bounds
            width = self._to_mm(bounds[2] - bounds[0]) / 1000
            height = self._to_mm(bounds[3] - bounds[1]) / 1000

            if area_sqm < min_area:
                self.issues.append(Issue(
                    id=self._next_id(), check="ROOM_TOO_SMALL", severity="CRITICAL",
                    message=f"Room area {area_sqm:.1f} m² is below minimum {min_area} m²",
                    location_x=mx, location_y=my,
                    entity_handle=ent["handle"], entity_layer=ent["layer"],
                    rule_key="min_room_area_sqm",
                    expected=f"≥ {min_area} m²", actual=f"{area_sqm:.1f} m²",
                    suggested_fix=f"Increase room dimensions. Current deficit: {min_area - area_sqm:.1f} m².",
                ))

            if width > 0 and height > 0:
                ratio = max(width, height) / min(width, height)
                if ratio > max_ratio:
                    self.issues.append(Issue(
                        id=self._next_id(), check="ROOM_ASPECT_RATIO", severity="WARNING",
                        message=f"Room aspect ratio {ratio:.1f} exceeds max {max_ratio}",
                        location_x=mx, location_y=my,
                        entity_handle=ent["handle"], entity_layer=ent["layer"],
                        rule_key="max_room_aspect_ratio",
                        expected=f"≤ {max_ratio}", actual=f"{ratio:.1f}",
                        suggested_fix="Adjust room proportions to a more balanced width/length.",
                    ))

    # ------------------------------------------------------------------
    # Check 4: Wall thickness
    # ------------------------------------------------------------------

    def check_wall_thickness(self):
        wall_layers = ["WALLS", "WALL", "WALLS-EXT", "WALLS-INT", "A-WALL"]
        min_thick = self.rules["min_wall_thickness_mm"]
        max_thick = self.rules["max_wall_thickness_mm"]

        lines = []
        for ent in self._entities_on_layers(wall_layers):
            if ent["type"] == "AcDbLine" and "start" in ent and "end" in ent:
                s, e = ent["start"], ent["end"]
                lines.append((ent, s, e))

        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                e1, s1, end1 = lines[i]
                e2, s2, end2 = lines[j]

                d1 = (end1[0] - s1[0], end1[1] - s1[1])
                d2 = (end2[0] - s2[0], end2[1] - s2[1])
                len1 = math.hypot(*d1)
                len2 = math.hypot(*d2)
                if len1 < 1 or len2 < 1:
                    continue

                cross = abs(d1[0] * d2[1] - d1[1] * d2[0])
                if cross / (len1 * len2) > 0.05:
                    continue

                mid2 = ((s2[0] + end2[0]) / 2, (s2[1] + end2[1]) / 2)
                t_num = (mid2[0] - s1[0]) * d1[0] + (mid2[1] - s1[1]) * d1[1]
                t = t_num / (len1 ** 2)
                if t < -0.1 or t > 1.1:
                    continue
                proj = (s1[0] + d1[0] * t, s1[1] + d1[1] * t)
                dist = math.hypot(mid2[0] - proj[0], mid2[1] - proj[1])
                dist_mm = self._to_mm(dist)

                if dist_mm > 600:
                    continue

                mx = (s1[0] + end2[0]) / 2
                my = (s1[1] + end2[1]) / 2

                if dist_mm < min_thick and dist_mm > 10:
                    self.issues.append(Issue(
                        id=self._next_id(), check="WALL_TOO_THIN", severity="CRITICAL",
                        message=f"Wall thickness {dist_mm:.0f}mm < minimum {min_thick}mm",
                        location_x=mx, location_y=my,
                        entity_handle=e1["handle"], entity_layer=e1["layer"],
                        rule_key="min_wall_thickness_mm",
                        expected=f"≥ {min_thick}mm", actual=f"{dist_mm:.0f}mm",
                        suggested_fix=f"Increase wall thickness by moving one wall line outward by {min_thick - dist_mm:.0f}mm.",
                    ))
                elif dist_mm > max_thick:
                    self.issues.append(Issue(
                        id=self._next_id(), check="WALL_TOO_THICK", severity="WARNING",
                        message=f"Wall thickness {dist_mm:.0f}mm > maximum {max_thick}mm",
                        location_x=mx, location_y=my,
                        entity_handle=e1["handle"], entity_layer=e1["layer"],
                        rule_key="max_wall_thickness_mm",
                        expected=f"≤ {max_thick}mm", actual=f"{dist_mm:.0f}mm",
                        suggested_fix="Verify wall thickness is intentional. Reduce if needed.",
                    ))

    # ------------------------------------------------------------------
    # Check 5: Layer naming conventions
    # ------------------------------------------------------------------

    def check_layer_naming(self):
        existing = set(self._layers)
        pattern = self.rules.get("layer_name_pattern", "")
        required = self.rules.get("required_layers", [])

        for req in required:
            if req.upper() not in {l.upper() for l in existing}:
                self.issues.append(Issue(
                    id=self._next_id(), check="MISSING_LAYER", severity="WARNING",
                    message=f"Required layer '{req}' not found in drawing",
                    rule_key="required_layers", expected=req, actual="Missing",
                    suggested_fix=f"Create layer '{req}' and move relevant entities to it.",
                ))

        if pattern:
            for name in existing:
                if name == "0" or name.startswith("CADX_"):
                    continue
                if not re.match(pattern, name):
                    self.issues.append(Issue(
                        id=self._next_id(), check="LAYER_NAME_INVALID", severity="INFO",
                        message=f"Layer '{name}' doesn't match naming convention",
                        entity_layer=name, rule_key="layer_name_pattern",
                        expected=f"Pattern: {pattern}", actual=name,
                        suggested_fix="Rename layer to match convention (uppercase, no special chars).",
                    ))

    # ------------------------------------------------------------------
    # Check 6: Missing elements (rooms without doors/windows)
    # ------------------------------------------------------------------

    def check_missing_elements(self):
        room_layers = ["ROOMS", "ROOM", "A-ROOM", "SPACE"]
        door_layers = ["DOORS", "DOOR", "A-DOOR"]
        window_layers = ["WINDOWS", "WINDOW", "A-WINDOW"]

        rooms = []
        for ent in self._entities_on_layers(room_layers):
            if not ent.get("closed"):
                continue
            poly = self._points_to_polygon(ent)
            if poly:
                rooms.append((ent, poly))

        doors = [self._midpoint(e) for e in self._entities_on_layers(door_layers)]
        windows = [self._midpoint(e) for e in self._entities_on_layers(window_layers)]

        for ent, poly in rooms:
            buffered = poly.buffer(500 * self.scale)
            cx, cy = poly.centroid.x, poly.centroid.y

            has_door = any(buffered.contains(Point(dx, dy)) for dx, dy in doors)
            has_window = any(buffered.contains(Point(wx, wy)) for wx, wy in windows)

            if not has_door and doors:
                self.issues.append(Issue(
                    id=self._next_id(), check="ROOM_NO_DOOR", severity="WARNING",
                    message=f"Room on layer '{ent['layer']}' has no door nearby",
                    location_x=cx, location_y=cy,
                    entity_handle=ent["handle"], entity_layer=ent["layer"],
                    suggested_fix="Add a door opening on one of the room's walls.",
                ))
            if not has_window and windows:
                self.issues.append(Issue(
                    id=self._next_id(), check="ROOM_NO_WINDOW", severity="INFO",
                    message=f"Room on layer '{ent['layer']}' has no window nearby",
                    location_x=cx, location_y=cy,
                    entity_handle=ent["handle"], entity_layer=ent["layer"],
                    suggested_fix="Add a window for ventilation (min 10% of floor area per NBC).",
                ))

    # ------------------------------------------------------------------
    # Check 7: Dimension consistency
    # ------------------------------------------------------------------

    def check_dimension_consistency(self):
        dim_types = {"AcDbAlignedDimension", "AcDbRotatedDimension",
                     "AcDb3PointAngularDimension", "AcDbDiametricDimension",
                     "AcDbRadialDimension", "AcDbOrdinateDimension"}
        for ent in self._entities:
            if ent["type"] not in dim_types:
                continue
            measurement = ent.get("measurement")
            text = ent.get("text", "")
            if measurement is None:
                continue
            if not text or text.strip() in ("", "<>"):
                continue
            try:
                displayed = float(re.sub(r"[^\d.]", "", text))
            except ValueError:
                continue
            tolerance = max(measurement * 0.02, 1.0)
            if abs(displayed - measurement) > tolerance:
                mx, my = self._midpoint(ent)
                self.issues.append(Issue(
                    id=self._next_id(), check="DIMENSION_MISMATCH", severity="CRITICAL",
                    message=f"Dimension shows {displayed} but actual is {measurement:.1f}",
                    location_x=mx, location_y=my,
                    entity_handle=ent["handle"], entity_layer=ent["layer"],
                    expected=f"{measurement:.1f}", actual=f"{displayed}",
                    suggested_fix="Update the dimension text to match actual geometry, or adjust the geometry.",
                ))

    # ------------------------------------------------------------------
    # Run all checks
    # ------------------------------------------------------------------

    def validate(self) -> list[Issue]:
        """Read live from AutoCAD and run all 7 validation checks."""
        if not self.bridge.connect():
            raise RuntimeError("Cannot connect to AutoCAD")

        # Read all data from AutoCAD in one COM pass
        self._entities = self.bridge.get_all_entities()
        self._layers = self.bridge.get_all_layers()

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
        critical = sum(1 for i in self.issues if i.severity == "CRITICAL")
        warning = sum(1 for i in self.issues if i.severity == "WARNING")
        info = sum(1 for i in self.issues if i.severity == "INFO")
        return {
            "total_issues": len(self.issues),
            "critical": critical,
            "warning": warning,
            "info": info,
            "status": "FAILED" if critical > 0 else ("REVIEW" if warning > 0 else "PASSED"),
            "drawing": self.bridge.drawing_name,
            "checks_run": 7,
            "layers_found": self._layers,
            "entity_count": len(self._entities),
            "mode": "LIVE",  # indicates real-time COM mode
        }

    def get_issues_as_dicts(self) -> list[dict]:
        return [i.to_dict() for i in self.issues]

    def get_drawing_context(self) -> dict:
        entity_types = {}
        layer_entities = {}
        for e in self._entities:
            t = e["type"]
            entity_types[t] = entity_types.get(t, 0) + 1
            l = e["layer"]
            layer_entities[l] = layer_entities.get(l, 0) + 1
        return {
            "entity_count": len(self._entities),
            "entity_types": entity_types,
            "layers": layer_entities,
            "layer_count": len(self._layers),
            "drawing_name": self.bridge.drawing_name,
            "mode": "LIVE",
        }
