"""
Constraint-driven option generator for pilot CADX domains.

This module moves the design pipeline away from "one LLM plan + repair loop"
toward deterministic generation of multiple scored layout options for the
highest-value pilot domains: hospital, office, and warehouse.
"""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import os
import re
from dataclasses import dataclass
from typing import Callable


_MODULE_CACHE: dict[str, object] = {}


def _load_module(module_name: str, file_path: str):
    cached = _MODULE_CACHE.get(module_name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module from {file_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _MODULE_CACHE[module_name] = module
    return module


_SCRIPTS_DIR = os.path.join(os.path.dirname(__file__), "..", "cad-skills", "scripts")
_PACK_MODULE = _load_module("cadx_pack_rooms", os.path.join(_SCRIPTS_DIR, "pack_rooms.py"))

skill_pack = getattr(_PACK_MODULE, "pack")


CASE_STUDY_DIR = os.path.join(os.path.dirname(__file__), "..", "knowledge", "case_studies")


@dataclass(frozen=True)
class ProfileSpec:
    option_id: str
    label: str
    description: str
    wall_thickness_mm: int
    corridor_width_mm: int
    bay_module_mm: int
    target_position: float


class ConstraintOptionEngine:
    """Generate deterministic, scored layout options for pilot domains."""

    SUPPORTED_DOMAINS = {"hospital", "office", "warehouse"}

    def __init__(
        self,
        sanitize_fn: Callable[[dict], dict],
        validate_fn: Callable[[dict, str], dict],
    ):
        self._sanitize_fn = sanitize_fn
        self._validate_fn = validate_fn
        self._case_study_cache: dict[str, dict] = {}

    def supports(self, domain: str) -> bool:
        return domain.lower() in self.SUPPORTED_DOMAINS

    def seed_plan_from_prompt(self, prompt: str, domain: str) -> dict:
        """Build a deterministic seed program when the LLM path is unavailable."""
        domain = domain.lower()
        if not self.supports(domain):
            raise ValueError(f"Unsupported seed domain: {domain}")

        case_study = self._load_case_study(domain)
        plan = {
            "project_name": self._seed_project_name(prompt, domain),
            "design_type": domain,
            "wall_thickness": 150,
            "clearance": 150,
            "total_width": 12000,
            "total_depth": 10000,
            "floors": [{
                "floor_number": 0,
                "floor_name": "Ground Floor",
                "height_mm": 3200,
                "offset_y": 0,
                "rooms": self._seed_rooms_for_domain(prompt, domain, case_study),
                "doors": [],
                "windows": [],
            }],
            "generation_warning": (
                "Generated from deterministic pilot-domain fallback because the AI layout "
                "service was unavailable. Review room program and dimensions carefully."
            ),
            "generation_source": "deterministic_prompt_fallback",
        }
        return self._sanitize_fn(plan)

    def optimize_plan(self, base_plan: dict) -> dict:
        """Generate and score Pareto-screened options for a supported domain."""
        domain = base_plan.get("design_type", "custom").lower()
        if not self.supports(domain):
            sanitized = self._sanitize_fn(copy.deepcopy(base_plan))
            report = self._validate_fn(sanitized, domain=domain)
            sanitized["validation_summary"] = self._validation_summary(report)
            return {
                "selected_plan": sanitized,
                "selected_report": report,
                "options": [],
                "pareto_option_ids": [],
            }

        case_study = self._load_case_study(domain)
        candidates = []
        for profile in self._profiles_for(case_study):
            candidate_plan = self._build_candidate(base_plan, domain, case_study, profile)
            report = self._validate_fn(candidate_plan, domain=domain)
            candidate_plan["validation_summary"] = self._validation_summary(report)
            raw_metrics = self._raw_metrics(candidate_plan, report, case_study, profile)
            candidates.append({
                "option_id": profile.option_id,
                "label": profile.label,
                "description": profile.description,
                "plan": candidate_plan,
                "report": report,
                "raw_metrics": raw_metrics,
            })

        pareto_ids = self._pareto_frontier(candidates)
        self._attach_scores(candidates, pareto_ids)
        selected = self._select_candidate(candidates)

        summaries = []
        alternatives = []
        for candidate in candidates:
            summary = self._option_summary(candidate, selected["option_id"])
            summaries.append(summary)
            alternatives.append({
                "option_id": candidate["option_id"],
                "label": candidate["label"],
                "description": candidate["description"],
                "pareto_optimal": candidate["option_id"] in pareto_ids,
                "plan": self._strip_runtime_metadata(copy.deepcopy(candidate["plan"])),
            })

        selected_plan = self._strip_runtime_metadata(copy.deepcopy(selected["plan"]))
        selected_plan["generated_options"] = summaries
        selected_plan["alternative_plans"] = alternatives
        selected_plan["selected_option"] = next(
            summary for summary in summaries if summary["option_id"] == selected["option_id"]
        )
        selected_plan["constraint_engine"] = {
            "domain": domain,
            "source_type": case_study.get("source_type", "seed_priors"),
            "pareto_option_ids": pareto_ids,
            "selected_option_id": selected["option_id"],
            "strategy": "deterministic_constraint_engine",
        }
        return {
            "selected_plan": selected_plan,
            "selected_report": selected["report"],
            "options": summaries,
            "pareto_option_ids": pareto_ids,
        }

    def _build_candidate(
        self,
        base_plan: dict,
        domain: str,
        case_study: dict,
        profile: ProfileSpec,
    ) -> dict:
        candidate = copy.deepcopy(base_plan)
        candidate["design_type"] = domain
        candidate["wall_thickness"] = profile.wall_thickness_mm
        candidate["clearance"] = profile.wall_thickness_mm

        for floor in candidate.get("floors", []):
            rooms = [room for room in floor.get("rooms", []) if not room.get("is_corridor")]
            for room in rooms:
                self._apply_room_prior(room, case_study, profile)
            floor["rooms"] = rooms

        candidate = self._repack(candidate, domain, profile)
        candidate = self._sanitize_fn(candidate)

        disclaimer = (
            "Constraint-driven option generated from pilot case-study priors. "
            "Conceptual layout only; licensed professional review required before construction."
        )
        notes = candidate.get("notes", "")
        if disclaimer not in notes:
            candidate["notes"] = (notes + " " + disclaimer).strip()
        candidate["layout_strategy"] = "deterministic_constraint_engine"
        candidate["option_profile"] = profile.option_id
        return candidate

    def _apply_room_prior(self, room: dict, case_study: dict, profile: ProfileSpec):
        prior = self._match_prior(room.get("name", ""), case_study)
        if not prior:
            room["width"] = max(1000, int(room.get("width", 3000)))
            room["height"] = max(1000, int(room.get("height", 3000)))
            return

        room.setdefault("zone", prior.get("zone"))
        room_type = room.get("type")
        if not room_type or room_type == "":
            room["type"] = prior.get("type", "parent")
        elif prior.get("type") == "child" and room_type == "parent" and not room.get("parent_id"):
            room["type"] = "child"

        current_width = max(1000, int(room.get("width", prior.get("min_width_mm", 3000))))
        current_height = max(1000, int(room.get("height", prior.get("min_height_mm", 3000))))
        current_area = max((current_width * current_height) / 1_000_000, 1.0)

        low, high = prior.get("optimal_area_sqm", [current_area, current_area])
        target_area = low + ((high - low) * profile.target_position)
        target_area = max(target_area, prior.get("legal_min_area_sqm", target_area))
        requested_area = float(room.get("requested_area_sqm", 0) or 0)
        if requested_area > 0:
            target_area = max(target_area, requested_area)

        scale = math.sqrt(target_area / current_area)
        scaled_width = max(int(round(current_width * scale)), int(prior.get("min_width_mm", current_width)))
        scaled_height = max(int(round(current_height * scale)), int(prior.get("min_height_mm", current_height)))
        scaled_area = (scaled_width * scaled_height) / 1_000_000
        if scaled_area < target_area:
            scaled_height = int(math.ceil((target_area * 1_000_000) / max(scaled_width, 1)))

        room["width"] = scaled_width
        room["height"] = max(scaled_height, int(prior.get("min_height_mm", current_height)))
        room.setdefault("case_study_basis", prior.get("keywords", ["custom"])[0])

    def _repack(self, plan: dict, domain: str, profile: ProfileSpec) -> dict:
        max_width = 0
        max_depth = 0

        for floor in plan.get("floors", []):
            rooms = [room for room in floor.get("rooms", []) if not room.get("is_corridor")]
            room_input = []
            for room in rooms:
                entry = {
                    "name": room["name"],
                    "width": max(1000, int(room.get("width", 3000))),
                    "height": max(1000, int(room.get("height", 3000))),
                }
                for key in ("zone", "type", "parent_id", "placement", "shared_with"):
                    if room.get(key) is not None:
                        entry[key] = room[key]
                room_input.append(entry)

            packed = skill_pack(
                room_input,
                total_width=0,
                total_depth=0,
                wall=profile.wall_thickness_mm,
                corridor_width=max(int(plan.get("functional_corridor_width", 0) or 0), profile.corridor_width_mm),
                bay_module=profile.bay_module_mm,
                domain=domain,
            )

            packed_map = {room["name"]: room for room in packed.get("rooms", [])}
            repacked_rooms = []
            for room in rooms:
                updated = packed_map.get(room["name"])
                if updated:
                    room["x"] = int(updated.get("x", room.get("x", 0) or 0))
                    room["y"] = int(updated.get("y", room.get("y", 0) or 0))
                    room["width"] = int(updated.get("width", room.get("width", 3000) or 3000))
                    room["height"] = int(updated.get("height", room.get("height", 3000) or 3000))
                    for key in ("zone", "type", "parent_id", "shared_with", "placement"):
                        if key in updated and updated[key] not in (None, ""):
                            room[key] = updated[key]
                else:
                    room.setdefault("x", 0)
                    room.setdefault("y", 0)
                    room["width"] = int(room.get("width", 3000) or 3000)
                    room["height"] = int(room.get("height", 3000) or 3000)
                repacked_rooms.append(room)

            corridor = packed.get("corridor")
            if corridor and profile.corridor_width_mm > 0:
                repacked_rooms.append({
                    "name": corridor["name"],
                    "x": corridor["x"],
                    "y": corridor["y"],
                    "width": corridor["width"],
                    "height": corridor["height"],
                    "is_corridor": True,
                    "type": "parent",
                    "zone": "circulation",
                })

            floor["rooms"] = repacked_rooms
            max_width = max(max_width, packed.get("total_width", 0), packed.get("actual_width", 0))
            max_depth = max(max_depth, packed.get("total_depth", 0), packed.get("actual_depth", 0))

        plan["total_width"] = max(max_width, int(plan.get("total_width", 0) or 0), 1000)
        plan["total_depth"] = max(max_depth, int(plan.get("total_depth", 0) or 0), 1000)
        for floor in plan.get("floors", []):
            floor_number = int(floor.get("floor_number", 0))
            floor["offset_y"] = floor_number * (plan["total_depth"] + 2000)
            floor.setdefault("height_mm", 3200)
        return plan

    def _raw_metrics(
        self,
        plan: dict,
        report: dict,
        case_study: dict,
        profile: ProfileSpec,
    ) -> dict:
        total_area = 0.0
        corridor_area = 0.0
        prioritized_rooms = []
        bay_module = max(profile.bay_module_mm, 1)
        alignment_deltas = []
        flexibility_samples = []
        peak_occupancy = 0.0
        corridors = []

        for floor in plan.get("floors", []):
            for room in floor.get("rooms", []):
                area_sqm = (room.get("width", 0) * room.get("height", 0)) / 1_000_000
                name = room.get("name", "")
                prior = self._match_prior(name, case_study)

                if room.get("is_corridor"):
                    corridor_area += area_sqm
                    corridors.append(room)
                    continue
                if room.get("type", "parent") != "child":
                    total_area += area_sqm

                if prior:
                    peak_occupancy += area_sqm / max(prior.get("sqm_per_person", 10), 0.5)
                    if prior.get("daylight_priority"):
                        prioritized_rooms.append((room, prior))
                    low, _ = prior.get("optimal_area_sqm", [area_sqm, area_sqm])
                    if low > 0 and room.get("type", "parent") != "child":
                        flexibility_samples.append(min(1.0, area_sqm / low))
                if room.get("type", "parent") != "child":
                    span = max(room.get("width", 0), room.get("height", 0))
                    alignment_deltas.append(min(span % bay_module, (bay_module - (span % bay_module)) % bay_module))

        workflow_distance, workflow_score = self._workflow_metrics(plan, case_study)
        daylight_score = self._daylight_score(plan, prioritized_rooms)
        flexibility_score = self._flexibility_score(alignment_deltas, flexibility_samples)
        behavior_score = self._behavior_score(plan, case_study, peak_occupancy, corridors)

        wall_factor = max(profile.wall_thickness_mm - 150, 0) / 100.0
        cost_index = total_area + (corridor_area * 1.25) + (total_area * wall_factor * 0.08)
        validation_score = float(report.get("score", 0))

        return {
            "hard_failures": float(report.get("failed", 0)),
            "validation_score": validation_score,
            "workflow_distance_mm": workflow_distance,
            "workflow_score": workflow_score,
            "cost_index": cost_index,
            "daylight_score": daylight_score,
            "flexibility_score": flexibility_score,
            "behavior_score": behavior_score,
            "total_area_sqm": total_area,
            "corridor_area_sqm": corridor_area,
            "warning_count": float(len(report.get("warnings", []))),
        }

    def _workflow_metrics(self, plan: dict, case_study: dict) -> tuple[float, float]:
        weighted_distance = 0.0
        weighted_score = 0.0
        total_weight = 0.0
        for pair in case_study.get("workflow_pairs", []):
            distance = self._nearest_match_distance(plan, pair.get("from", []), pair.get("to", []))
            if distance is None:
                continue
            weight = float(pair.get("weight", 1.0))
            max_distance = max(float(pair.get("max_distance_mm", 1)), 1.0)
            weighted_distance += distance * weight
            weighted_score += max(0.0, 1.0 - min(distance / max_distance, 1.0)) * 100.0 * weight
            total_weight += weight
        if total_weight <= 0:
            return 0.0, 100.0
        return weighted_distance / total_weight, weighted_score / total_weight

    def _daylight_score(self, plan: dict, prioritized_rooms: list[tuple[dict, dict]]) -> float:
        if not prioritized_rooms:
            return 100.0
        total = 0
        touches_edge = 0
        width = max(float(plan.get("total_width", 0)), 1.0)
        depth = max(float(plan.get("total_depth", 0)), 1.0)
        tolerance = max(float(plan.get("wall_thickness", 150)), 100.0)
        for room, _prior in prioritized_rooms:
            total += 1
            x = float(room.get("x", 0))
            y = float(room.get("y", 0))
            w = float(room.get("width", 0))
            h = float(room.get("height", 0))
            if x <= tolerance or y <= tolerance or (x + w) >= (width - tolerance) or (y + h) >= (depth - tolerance):
                touches_edge += 1
        return (touches_edge / total) * 100.0 if total else 100.0

    def _flexibility_score(self, alignment_deltas: list[float], flexibility_samples: list[float]) -> float:
        if alignment_deltas:
            max_delta = max(alignment_deltas) or 1.0
            alignment_score = 100.0 - (sum(alignment_deltas) / len(alignment_deltas)) / max_delta * 100.0
        else:
            alignment_score = 100.0
        if flexibility_samples:
            surplus_score = min(sum(flexibility_samples) / len(flexibility_samples), 1.35) / 1.35 * 100.0
        else:
            surplus_score = 70.0
        return (alignment_score * 0.55) + (surplus_score * 0.45)

    def _behavior_score(
        self,
        plan: dict,
        case_study: dict,
        peak_occupancy: float,
        corridors: list[dict],
    ) -> float:
        scenario_scores = []
        for scenario in case_study.get("behavior_scenarios", []):
            distance = self._nearest_match_distance(plan, scenario.get("from", []), scenario.get("to", []))
            if distance is None:
                continue
            max_distance = max(float(scenario.get("max_distance_mm", 1)), 1.0)
            scenario_scores.append(max(0.0, 1.0 - min(distance / max_distance, 1.0)) * 100.0)
        scenario_score = sum(scenario_scores) / len(scenario_scores) if scenario_scores else 80.0

        if corridors:
            capacity = 0.0
            for corridor in corridors:
                clear_width = min(float(corridor.get("width", 0)), float(corridor.get("height", 0)))
                corridor_length = max(float(corridor.get("width", 0)), float(corridor.get("height", 0)))
                capacity += max(clear_width / 900.0, 1.0) * max(corridor_length / 12000.0, 1.0) * 12.0
            crowding_ratio = peak_occupancy / max(capacity, 1.0)
            crowding_score = max(0.0, 100.0 - (crowding_ratio * 35.0))
        else:
            crowding_score = 65.0

        return (scenario_score * 0.7) + (crowding_score * 0.3)

    def _nearest_match_distance(self, plan: dict, from_keywords: list[str], to_keywords: list[str]) -> float | None:
        from_rooms = self._rooms_matching(plan, from_keywords)
        to_rooms = self._rooms_matching(plan, to_keywords)
        if not from_rooms or not to_rooms:
            return None
        best = None
        for floor_a, room_a in from_rooms:
            ax, ay = self._center(floor_a, room_a)
            for floor_b, room_b in to_rooms:
                bx, by = self._center(floor_b, room_b)
                distance = math.dist((ax, ay), (bx, by))
                best = distance if best is None else min(best, distance)
        return best

    def _rooms_matching(self, plan: dict, keywords: list[str]) -> list[tuple[dict, dict]]:
        matches = []
        lowered = [keyword.lower() for keyword in keywords]
        for floor in plan.get("floors", []):
            for room in floor.get("rooms", []):
                name = room.get("name", "").lower()
                if any(keyword in name for keyword in lowered):
                    matches.append((floor, room))
        return matches

    def _center(self, floor: dict, room: dict) -> tuple[float, float]:
        return (
            float(room.get("x", 0)) + (float(room.get("width", 0)) / 2.0),
            float(room.get("y", 0)) + float(floor.get("offset_y", 0)) + (float(room.get("height", 0)) / 2.0),
        )

    def _attach_scores(self, candidates: list[dict], pareto_ids: list[str]):
        if not candidates:
            return

        minimize_keys = ["hard_failures", "workflow_distance_mm", "cost_index", "warning_count"]
        maximize_keys = ["validation_score", "workflow_score", "daylight_score", "flexibility_score", "behavior_score"]

        bounds = {}
        for key in minimize_keys + maximize_keys:
            values = [candidate["raw_metrics"][key] for candidate in candidates]
            bounds[key] = (min(values), max(values))

        for candidate in candidates:
            normalized = {}
            for key in minimize_keys:
                low, high = bounds[key]
                value = candidate["raw_metrics"][key]
                if math.isclose(low, high):
                    normalized[key] = 100.0
                else:
                    normalized[key] = (high - value) / (high - low) * 100.0
            for key in maximize_keys:
                low, high = bounds[key]
                value = candidate["raw_metrics"][key]
                if math.isclose(low, high):
                    normalized[key] = 100.0
                else:
                    normalized[key] = (value - low) / (high - low) * 100.0

            composite = (
                normalized["validation_score"] * 0.20 +
                normalized["workflow_score"] * 0.20 +
                normalized["daylight_score"] * 0.12 +
                normalized["flexibility_score"] * 0.16 +
                normalized["behavior_score"] * 0.16 +
                normalized["cost_index"] * 0.10 +
                normalized["hard_failures"] * 0.06
            )

            candidate["normalized"] = normalized
            candidate["pareto_optimal"] = candidate["option_id"] in pareto_ids
            candidate["composite_score"] = round(composite, 1)
            candidate["objective_vector"] = (
                candidate["raw_metrics"]["hard_failures"],
                candidate["raw_metrics"]["workflow_distance_mm"],
                candidate["raw_metrics"]["cost_index"],
                -candidate["raw_metrics"]["daylight_score"],
                -candidate["raw_metrics"]["flexibility_score"],
                -candidate["raw_metrics"]["behavior_score"],
            )

    def _pareto_frontier(self, candidates: list[dict]) -> list[str]:
        frontier = []
        for idx, candidate in enumerate(candidates):
            a = (
                candidate["raw_metrics"]["hard_failures"],
                candidate["raw_metrics"]["workflow_distance_mm"],
                candidate["raw_metrics"]["cost_index"],
                -candidate["raw_metrics"]["daylight_score"],
                -candidate["raw_metrics"]["flexibility_score"],
                -candidate["raw_metrics"]["behavior_score"],
            )
            dominated = False
            for jdx, other in enumerate(candidates):
                if idx == jdx:
                    continue
                b = (
                    other["raw_metrics"]["hard_failures"],
                    other["raw_metrics"]["workflow_distance_mm"],
                    other["raw_metrics"]["cost_index"],
                    -other["raw_metrics"]["daylight_score"],
                    -other["raw_metrics"]["flexibility_score"],
                    -other["raw_metrics"]["behavior_score"],
                )
                if self._dominates(b, a):
                    dominated = True
                    break
            if not dominated:
                frontier.append(candidate["option_id"])
        return frontier

    @staticmethod
    def _dominates(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
        return all(av <= bv for av, bv in zip(a, b)) and any(av < bv for av, bv in zip(a, b))

    def _select_candidate(self, candidates: list[dict]) -> dict:
        priority = {"efficient": 0, "robust": 1, "cost": 2}

        def sort_key(item: dict):
            return (
                item["raw_metrics"]["hard_failures"],
                priority.get(item["option_id"], 99),
                -item.get("composite_score", 0.0),
                -item["raw_metrics"]["validation_score"],
            )

        pareto_valid = [
            candidate
            for candidate in candidates
            if candidate["pareto_optimal"] and candidate["report"].get("all_pass")
        ]
        if pareto_valid:
            return sorted(pareto_valid, key=sort_key)[0]

        valid = [candidate for candidate in candidates if candidate["report"].get("all_pass")]
        if valid:
            return sorted(valid, key=sort_key)[0]

        return sorted(candidates, key=sort_key)[0]

    def _option_summary(self, candidate: dict, selected_option_id: str) -> dict:
        metrics = candidate["raw_metrics"]
        report = candidate["report"]
        validation_summary = candidate["plan"].get("validation_summary", self._validation_summary(report))
        return {
            "option_id": candidate["option_id"],
            "label": candidate["label"],
            "description": candidate["description"],
            "selected": candidate["option_id"] == selected_option_id,
            "pareto_optimal": candidate.get("pareto_optimal", False),
            "composite_score": candidate.get("composite_score", 0.0),
            "validation": {
                "all_pass": report.get("all_pass", False),
                "score": report.get("score", 0),
                "failed": report.get("failed", 0),
                "warning_count": len(report.get("warnings", [])),
                "conceptual": validation_summary.get("conceptual", {}),
            },
            "performance": {
                "workflow_distance_mm": round(metrics["workflow_distance_mm"], 1),
                "workflow_score": round(metrics["workflow_score"], 1),
                "daylight_score": round(metrics["daylight_score"], 1),
                "flexibility_score": round(metrics["flexibility_score"], 1),
                "behavior_score": round(metrics["behavior_score"], 1),
                "cost_index": round(metrics["cost_index"], 2),
                "total_area_sqm": round(metrics["total_area_sqm"], 1),
                "corridor_area_sqm": round(metrics["corridor_area_sqm"], 1),
            },
        }

    def _validation_summary(self, report: dict) -> dict:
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

    def _seed_project_name(self, prompt: str, domain: str) -> str:
        cleaned = " ".join(prompt.strip().split())
        labels = {
            "office": "Office Layout",
            "hospital": "Hospital Layout",
            "warehouse": "Warehouse Layout",
        }
        if not cleaned:
            return labels.get(domain, "Concept Layout")
        return cleaned[:60].title()

    def _seed_rooms_for_domain(self, prompt: str, domain: str, case_study: dict) -> list[dict]:
        if domain == "office":
            return self._seed_office_rooms(prompt, case_study)
        if domain == "hospital":
            return self._seed_hospital_rooms(prompt, case_study)
        if domain == "warehouse":
            return self._seed_warehouse_rooms(prompt, case_study)
        return []

    def _seed_office_rooms(self, prompt: str, case_study: dict) -> list[dict]:
        people = self._extract_first_int(
            prompt,
            [r"(\d+)\s*(?:people|persons|employees|staff|workers|seats|workstations?)"],
            default=24,
        )
        workspace_count = max(1, math.ceil(people / 20))
        people_remaining = people
        rooms = [
            self._seed_room("Reception", case_study, requested_area=max(12.0, min(people * 0.25, 24.0))),
            self._seed_room("Conference Room", case_study, requested_area=max(18.0, min(people * 0.55, 36.0))),
            self._seed_room("Breakout Lounge", case_study, requested_area=max(14.0, min(people * 0.35, 32.0))),
            self._seed_room("IT Room", case_study, requested_area=max(10.0, min(people * 0.12, 18.0))),
            self._seed_room("Restroom", case_study, requested_area=max(6.0, min(people * 0.18, 12.0))),
        ]

        if people >= 18:
            rooms.append(self._seed_room("Manager Cabin", case_study, requested_area=12.0))

        for idx in range(workspace_count):
            assigned_people = math.ceil(people_remaining / max(workspace_count - idx, 1))
            people_remaining -= assigned_people
            room_name = "Open Plan Workspace" if idx == 0 else f"Open Plan Workspace {idx + 1}"
            rooms.append(self._seed_room(
                room_name,
                case_study,
                requested_area=max(60.0, assigned_people * 6.0),
            ))

        booth_count = max(0, min(4, people // 12))
        parent_workspace = next((room["name"] for room in rooms if "Workspace" in room["name"]), "Open Plan Workspace")
        for idx in range(booth_count):
            rooms.append(self._seed_room(
                f"Phone Booth {idx + 1}",
                case_study,
                room_type="child",
                parent_id=parent_workspace,
                requested_area=2.0,
            ))
        return rooms

    def _seed_hospital_rooms(self, prompt: str, case_study: dict) -> list[dict]:
        lowered = prompt.lower()
        patient_room_count = self._extract_first_int(
            prompt,
            [r"(\d+)\s*(?:patient rooms?|inpatient rooms?|wards?)", r"(\d+)\s*beds?"],
            default=6,
        )
        consultation_count = self._extract_first_int(
            prompt,
            [r"(\d+)\s*(?:consultation rooms?|opd rooms?|exam rooms?)"],
            default=2,
        )
        icu_count = self._extract_first_int(prompt, [r"(\d+)\s*icu"], default=1 if "icu" in lowered else 0)
        ot_count = self._extract_first_int(
            prompt,
            [r"(\d+)\s*(?:ot|or|operating theatres?|operating rooms?)"],
            default=1 if any(token in lowered for token in ["ot", "operating", "theatre", "theater"]) else 0,
        )

        rooms = [
            self._seed_room("Reception & Waiting", case_study, requested_area=max(24.0, patient_room_count * 3.0)),
            self._seed_room("Emergency", case_study, requested_area=42.0 if "emergency" in lowered else 32.0),
            self._seed_room("Nurse Station", case_study, requested_area=max(16.0, patient_room_count * 2.0)),
            self._seed_room("Clean Utility", case_study, requested_area=12.0),
            self._seed_room("Soiled Utility", case_study, requested_area=10.0),
        ]

        for idx in range(max(consultation_count, 1)):
            rooms.append(self._seed_room(
                "OPD Consultation" if idx == 0 else f"OPD Consultation {idx + 1}",
                case_study,
                requested_area=15.0,
            ))

        for idx in range(max(patient_room_count, 1)):
            patient_name = "Patient Room" if patient_room_count == 1 else f"Patient Room {idx + 1}"
            rooms.append(self._seed_room(patient_name, case_study, requested_area=22.0))
            rooms.append(self._seed_room(
                f"{patient_name} Bathroom",
                case_study,
                room_type="child",
                parent_id=patient_name,
                requested_area=4.0,
            ))

        for idx in range(icu_count):
            rooms.append(self._seed_room(
                "ICU" if idx == 0 else f"ICU {idx + 1}",
                case_study,
                requested_area=28.0,
            ))

        for idx in range(ot_count):
            ot_name = "OT Suite" if idx == 0 else f"OT Suite {idx + 1}"
            rooms.append(self._seed_room(ot_name, case_study, requested_area=64.0))
            rooms.append(self._seed_room(
                f"{ot_name} Scrub",
                case_study,
                room_type="child",
                parent_id=ot_name,
                requested_area=7.0,
            ))
            rooms.append(self._seed_room(
                f"{ot_name} Anteroom",
                case_study,
                room_type="child",
                parent_id=ot_name,
                requested_area=6.0,
            ))
        return rooms

    def _seed_warehouse_rooms(self, prompt: str, case_study: dict) -> list[dict]:
        lowered = prompt.lower()
        dock_count = self._extract_first_int(
            prompt,
            [r"(\d+)\s*(?:loading docks?|dock doors?|docks?)"],
            default=2,
        )
        rooms = [
            self._seed_room("Receiving", case_study, requested_area=80.0),
            self._seed_room("Staging", case_study, requested_area=90.0),
            self._seed_room("Warehouse Storage", case_study, requested_area=320.0),
            self._seed_room("Dispatch", case_study, requested_area=80.0),
        ]

        for idx in range(max(dock_count, 1)):
            dock_name = "Loading Dock" if dock_count == 1 else f"Loading Dock {idx + 1}"
            rooms.append(self._seed_room(dock_name, case_study, requested_area=42.0))

        if "cold storage" in lowered:
            rooms.append(self._seed_room("Cold Storage", case_study, requested_area=90.0))

        rooms.append(self._seed_room(
            "Admin Office",
            case_study,
            room_type="child",
            parent_id="Warehouse Storage",
            requested_area=24.0,
        ))
        rooms.append(self._seed_room(
            "Warehouse Restroom",
            case_study,
            room_type="child",
            parent_id="Warehouse Storage",
            requested_area=6.0,
        ))
        return rooms

    def _seed_room(
        self,
        name: str,
        case_study: dict,
        room_type: str | None = None,
        parent_id: str | None = None,
        requested_area: float | None = None,
    ) -> dict:
        prior = self._match_prior(name, case_study) or {}
        width = int(prior.get("min_width_mm", 3000))
        height = int(prior.get("min_height_mm", 3000))
        low, high = prior.get("optimal_area_sqm", [None, None])
        area_target = requested_area
        if area_target is None and low is not None and high is not None:
            area_target = (float(low) + float(high)) / 2.0
        if area_target:
            width, height = self._dims_for_area(width, height, float(area_target))

        room = {
            "name": name,
            "width": width,
            "height": height,
            "type": room_type or prior.get("type", "parent"),
            "zone": prior.get("zone", "program"),
        }
        if requested_area:
            room["requested_area_sqm"] = round(float(requested_area), 2)
        if parent_id:
            room["parent_id"] = parent_id
        if room["type"] == "child" and parent_id:
            room["placement"] = {"anchor_wall": "east", "position": "rear_right"}
        return room

    @staticmethod
    def _dims_for_area(base_width: int, base_height: int, target_area_sqm: float) -> tuple[int, int]:
        target_area_mm2 = max(target_area_sqm, 1.0) * 1_000_000
        current_area = max(base_width * base_height, 1)
        scale = math.sqrt(target_area_mm2 / current_area)
        width = max(base_width, int(round((base_width * scale) / 100.0) * 100))
        height = max(base_height, int(round((base_height * scale) / 100.0) * 100))
        while (width * height) < target_area_mm2:
            height += 100
        return width, height

    @staticmethod
    def _extract_first_int(prompt: str, patterns: list[str], default: int) -> int:
        lowered = prompt.lower()
        for pattern in patterns:
            match = re.search(pattern, lowered)
            if match:
                try:
                    return max(int(match.group(1)), 1)
                except Exception:
                    continue
        return default

    def _profiles_for(self, case_study: dict) -> list[ProfileSpec]:
        profiles = []
        for option_id, config in case_study.get("profiles", {}).items():
            profiles.append(ProfileSpec(
                option_id=option_id,
                label=config["label"],
                description=config["description"],
                wall_thickness_mm=int(config["wall_thickness_mm"]),
                corridor_width_mm=int(config["corridor_width_mm"]),
                bay_module_mm=int(config["bay_module_mm"]),
                target_position=float(config["target_position"]),
            ))
        return profiles

    def _load_case_study(self, domain: str) -> dict:
        cached = self._case_study_cache.get(domain)
        if cached is not None:
            return cached
        path = os.path.join(CASE_STUDY_DIR, f"{domain}.json")
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        self._case_study_cache[domain] = data
        return data

    @staticmethod
    def _match_prior(room_name: str, case_study: dict) -> dict | None:
        lower_name = room_name.lower()
        for prior in case_study.get("room_priors", []):
            if any(keyword in lower_name for keyword in prior.get("keywords", [])):
                return prior
        return None

    @staticmethod
    def _strip_runtime_metadata(plan: dict) -> dict:
        plan.pop("generated_options", None)
        plan.pop("alternative_plans", None)
        plan.pop("selected_option", None)
        plan.pop("constraint_engine", None)
        return plan
