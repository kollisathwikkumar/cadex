"""Shared semantic normalization for CADX conceptual layouts."""

from __future__ import annotations

import math

SEMANTIC_VERSION = "2026-04-03.1"

FUNCTIONAL_CORRIDOR_WIDTHS = {
    "hospital": 3000, "office": 1800, "warehouse": 3600, "school": 2400,
    "retail": 2100, "restaurant": 1800, "gym": 2100, "parking": 6000,
    "residential": 1500, "building": 1500, "site_plan": 3000, "custom": 1500,
    "laboratory": 3000,
}

SEPARATION_TEMPLATES = {
    "hospital": [
        {"id": "sep_clean_dirty", "source_tags": ["clean"], "target_tags": ["dirty"], "min_graph_distance": 2},
        {"id": "sep_public_patient", "source_tags": ["public"], "target_tags": ["patient", "private"], "min_graph_distance": 2},
    ],
    "office": [
        {"id": "sep_public_confidential", "source_tags": ["public"], "target_tags": ["confidential"], "min_graph_distance": 2},
    ],
    "warehouse": [
        {"id": "sep_cold_dry", "source_tags": ["cold"], "target_tags": ["dry_goods"], "min_graph_distance": 1},
        {"id": "sep_loading_office", "source_tags": ["loading", "forklift"], "target_tags": ["office", "confidential"], "min_graph_distance": 2},
    ],
    "building": [
        {"id": "sep_entry_private", "source_tags": ["public"], "target_tags": ["private"], "min_graph_distance": 2},
    ],
    "residential": [
        {"id": "sep_entry_private", "source_tags": ["public"], "target_tags": ["private"], "min_graph_distance": 2},
    ],
    "restaurant": [
        {"id": "sep_clean_dirty", "source_tags": ["clean"], "target_tags": ["dirty"], "min_graph_distance": 2},
    ],
    "retail": [
        {"id": "sep_public_secure", "source_tags": ["public"], "target_tags": ["secure"], "min_graph_distance": 2},
    ],
    "gym": [
        {"id": "sep_public_locker", "source_tags": ["public"], "target_tags": ["private"], "min_graph_distance": 2},
    ],
    "school": [
        {"id": "sep_public_confidential", "source_tags": ["public"], "target_tags": ["confidential"], "min_graph_distance": 2},
    ],
}

PATH_TEMPLATES = {
    "hospital": [
        {"id": "path_code_blue", "from_keywords": ["patient room", "icu", "ward"], "to_keywords": ["nurse station", "crash cart", "clean utility"], "max_distance_mm": 30000},
        {"id": "path_emergency_transfer", "from_keywords": ["emergency"], "to_keywords": ["icu", "ot", "operating", "theatre"], "max_distance_mm": 24000},
    ],
    "office": [
        {"id": "path_reception_meeting", "from_keywords": ["reception", "lobby"], "to_keywords": ["conference", "meeting", "workspace"], "max_distance_mm": 35000},
    ],
    "warehouse": [
        {"id": "path_receive_store", "from_keywords": ["receiving", "loading dock"], "to_keywords": ["storage", "warehouse", "staging"], "max_distance_mm": 70000},
        {"id": "path_dispatch_dock", "from_keywords": ["dispatch"], "to_keywords": ["loading dock"], "max_distance_mm": 25000},
    ],
    "building": [
        {"id": "path_private_exit", "from_keywords": ["bedroom", "study"], "to_keywords": ["entry", "foyer", "stair", "exit"], "max_distance_mm": 30000},
    ],
    "residential": [
        {"id": "path_private_exit", "from_keywords": ["bedroom", "master", "guest"], "to_keywords": ["entry", "foyer", "stair", "exit"], "max_distance_mm": 30000},
    ],
}

VERTICAL_INCOMPATIBILITIES = [
    ("noisy", "quiet"),
    ("dirty", "clean"),
    ("loading", "occupied"),
    ("hazardous", "occupied"),
    ("wet", "electrical"),
]


def _merge_unique(*groups: list[str]) -> list[str]:
    merged: list[str] = []
    for group in groups:
        for item in group:
            if item and item not in merged:
                merged.append(item)
    return merged


def _matches(name: str, keywords: list[str]) -> bool:
    return any(keyword in name for keyword in keywords)


def infer_room_semantics(room: dict, domain: str = "", all_rooms: list[dict] | None = None) -> dict:
    domain = (domain or room.get("design_type") or "building").lower()
    name = room.get("name", "").lower()
    all_names = " ".join((r.get("name", "").lower() for r in (all_rooms or [])))

    s = {
        "semantic_profile": "general_room",
        "type": room.get("type") or "parent",
        "zone": room.get("zone") or "public",
        "privacy": room.get("privacy") or "semi_private",
        "functional_min_width_mm": int(room.get("functional_min_width_mm", 3000) or 3000),
        "functional_min_height_mm": int(room.get("functional_min_height_mm", 3000) or 3000),
        "functional_min_area_sqm": float(room.get("functional_min_area_sqm", 9.0) or 9.0),
        "aspect_ratio_range": list(room.get("aspect_ratio_range", [0.5, 2.5])),
        "separation_tags": list(room.get("separation_tags", [])),
        "vertical_tags": list(room.get("vertical_tags", [])),
        "preferred_parents": list(room.get("preferred_parents", [])),
        "requires_public_buffer": bool(room.get("requires_public_buffer", False)),
    }

    if _matches(name, ["clean corridor", "sterile corridor"]):
        s.update({"semantic_profile": "controlled_clean_circulation", "type": "parent", "zone": "circulation", "privacy": "restricted",
                  "functional_min_width_mm": max(FUNCTIONAL_CORRIDOR_WIDTHS.get(domain, 1500), 3000),
                  "functional_min_height_mm": max(FUNCTIONAL_CORRIDOR_WIDTHS.get(domain, 1500), 3000),
                  "aspect_ratio_range": [0.12, 12.0], "separation_tags": _merge_unique(s["separation_tags"], ["clean", "circulation"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "clean"])})
        return s
    if _matches(name, ["dirty corridor", "soiled corridor", "decon corridor"]):
        s.update({"semantic_profile": "controlled_dirty_circulation", "type": "parent", "zone": "circulation", "privacy": "restricted",
                  "functional_min_width_mm": max(FUNCTIONAL_CORRIDOR_WIDTHS.get(domain, 1500), 3000),
                  "functional_min_height_mm": max(FUNCTIONAL_CORRIDOR_WIDTHS.get(domain, 1500), 3000),
                  "aspect_ratio_range": [0.12, 12.0], "separation_tags": _merge_unique(s["separation_tags"], ["dirty", "circulation"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "dirty"])})
        return s
    if _matches(name, ["corridor", "hallway", "passage", "hall", "aisle"]):
        s.update({"semantic_profile": "circulation", "type": "parent", "zone": "circulation", "privacy": "public",
                  "functional_min_width_mm": FUNCTIONAL_CORRIDOR_WIDTHS.get(domain, 1500),
                  "functional_min_height_mm": FUNCTIONAL_CORRIDOR_WIDTHS.get(domain, 1500),
                  "aspect_ratio_range": [0.12, 8.0], "separation_tags": _merge_unique(s["separation_tags"], ["public", "circulation"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied"])})
        return s
    if _matches(name, ["research lab", "biosafety lab", "bsl-3 lab", "containment lab"]):
        s.update({"semantic_profile": "research_lab", "zone": "clinical", "privacy": "restricted",
                  "functional_min_width_mm": 7000, "functional_min_height_mm": 7000, "functional_min_area_sqm": 50.0,
                  "aspect_ratio_range": [0.7, 2.2], "separation_tags": _merge_unique(s["separation_tags"], ["clean", "restricted", "clinical"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "clean"]), "requires_public_buffer": True})
        return s
    if _matches(name, ["animal holding", "vivarium", "animal room"]):
        s.update({"semantic_profile": "animal_holding", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 8000, "functional_min_height_mm": 8000, "functional_min_area_sqm": 65.0,
                  "aspect_ratio_range": [0.7, 2.0], "separation_tags": _merge_unique(s["separation_tags"], ["dirty", "hazardous"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "dirty", "hazardous"]), "requires_public_buffer": True})
        return s
    if _matches(name, ["cage wash"]):
        s.update({"semantic_profile": "cage_wash_station", "type": "child", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 1600, "functional_min_height_mm": 2000, "functional_min_area_sqm": 3.5,
                  "aspect_ratio_range": [0.6, 1.6], "separation_tags": _merge_unique(s["separation_tags"], ["dirty", "wet"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["wet", "dirty"]),
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["animal holding", "animal room", "vivarium"])})
        return s
    if _matches(name, ["vet exam", "veterinary exam"]):
        s.update({"semantic_profile": "vet_exam_nook", "type": "child", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 3200, "functional_min_height_mm": 3600, "functional_min_area_sqm": 12.0,
                  "aspect_ratio_range": [0.75, 1.8], "separation_tags": _merge_unique(s["separation_tags"], ["clinical", "private"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "quiet"]),
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["animal holding", "animal room", "vivarium"])})
        return s
    if _matches(name, ["biosafety cabinet alcove", "bsc alcove"]):
        s.update({"semantic_profile": "biosafety_cabinet_alcove", "type": "child", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 1800, "functional_min_height_mm": 1800, "functional_min_area_sqm": 3.2,
                  "aspect_ratio_range": [0.6, 1.6], "separation_tags": _merge_unique(s["separation_tags"], ["clean", "support"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied"]),
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["lab", "research lab", "biosafety"])})
        return s
    if _matches(name, ["sample prep niche", "sample prep"]):
        s.update({"semantic_profile": "sample_prep_niche", "type": "child", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 2200, "functional_min_height_mm": 2200, "functional_min_area_sqm": 5.0,
                  "aspect_ratio_range": [0.7, 1.8], "separation_tags": _merge_unique(s["separation_tags"], ["clean", "support"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "clean"]),
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["lab", "research lab", "biosafety"])})
        return s
    if _matches(name, ["emergency shower"]):
        s.update({"semantic_profile": "emergency_shower", "type": "child", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 2100, "functional_min_height_mm": 2400, "functional_min_area_sqm": 5.0,
                  "aspect_ratio_range": [0.6, 1.5], "separation_tags": _merge_unique(s["separation_tags"], ["wet"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["wet", "occupied"]),
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["lab", "research lab", "animal holding", "animal room"])})
        return s
    if _matches(name, ["autoclave vestibule", "autoclave transfer", "pass-through autoclave"]):
        s.update({"semantic_profile": "autoclave_vestibule", "type": "connector", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 3000, "functional_min_height_mm": 3000, "functional_min_area_sqm": 9.0,
                  "aspect_ratio_range": [0.5, 2.0], "separation_tags": _merge_unique(s["separation_tags"], ["connector", "buffer", "clean", "dirty"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["buffer"]), "requires_public_buffer": True,
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["corridor", "lab", "animal holding", "dirty corridor", "clean corridor"])})
        return s
    if _matches(name, ["stair", "elevator", "lift", "exit"]):
        s.update({"semantic_profile": "egress", "type": "parent", "zone": "circulation", "privacy": "public",
                  "functional_min_width_mm": 1800, "functional_min_height_mm": 1800,
                  "separation_tags": _merge_unique(s["separation_tags"], ["public", "circulation"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied"])})
        return s
    if _matches(name, ["jack-and-jill", "jack and jill", "shared bath", "shared bathroom", "airlock", "anteroom", "adjoining door", "connector"]):
        s.update({"semantic_profile": "connector_space", "type": "connector", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 1600, "functional_min_height_mm": 2200, "functional_min_area_sqm": 4.0,
                  "aspect_ratio_range": [0.5, 2.0], "separation_tags": _merge_unique(s["separation_tags"], ["connector", "buffer"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["buffer"]), "requires_public_buffer": True,
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["bedroom", "patient room", "office", "clean corridor", "dirty corridor", "lab", "animal holding", "corridor"])})
        return s
    if _matches(name, ["bathroom", "bath", "ensuite", "toilet", "wc", "washroom", "restroom", "shower"]):
        public_restroom = _matches(name, ["public restroom", "public toilet", "common restroom", "common bathroom"])
        s.update({"semantic_profile": "bathroom", "type": "parent" if public_restroom else "child", "zone": "service",
                  "privacy": "semi_private" if public_restroom else "private",
                  "functional_min_width_mm": 2100 if domain == "hospital" else 1800,
                  "functional_min_height_mm": 2400, "functional_min_area_sqm": 5.0 if domain == "hospital" else 4.5,
                  "aspect_ratio_range": [0.6, 1.8], "separation_tags": _merge_unique(s["separation_tags"], ["wet", "dirty"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["wet", "occupied"]),
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["bedroom", "patient room", "suite", "office", "locker", "room", "icu", "ot"]),
                  "requires_public_buffer": not public_restroom})
        return s
    if _matches(name, ["closet", "wardrobe", "walk-in", "pantry", "alcove", "nook", "linen", "storage nook", "utility closet", "phone booth", "focus pod", "fitting room", "trial room", "teacher prep", "reading nook", "family alcove", "family nook", "scrub", "prep room", "chemical storage", "service station"]):
        s.update({"semantic_profile": "nested_support_space", "type": "child", "zone": "service", "privacy": "private",
                  "functional_min_width_mm": 1200, "functional_min_height_mm": 1500, "functional_min_area_sqm": 2.0,
                  "aspect_ratio_range": [0.45, 2.2], "separation_tags": _merge_unique(s["separation_tags"], ["support"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied"]),
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["bedroom", "patient room", "office", "classroom", "lab", "kitchen", "ot", "suite", "locker", "workspace"]),
                  "requires_public_buffer": True})
        return s
    if _matches(name, ["reception", "lobby", "waiting", "foyer", "entry", "entrance"]):
        s.update({"semantic_profile": "public_entry", "zone": "public", "privacy": "public",
                  "functional_min_width_mm": 3000, "functional_min_height_mm": 3000,
                  "aspect_ratio_range": [0.6, 3.0], "separation_tags": _merge_unique(s["separation_tags"], ["public"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied"])})
        return s
    if _matches(name, ["clean utility", "sterile", "pharmacy"]):
        s.update({"semantic_profile": "clean_support", "zone": "clinical", "privacy": "restricted",
                  "functional_min_width_mm": 2800, "functional_min_height_mm": 3200, "functional_min_area_sqm": 10.0,
                  "aspect_ratio_range": [0.7, 2.0], "separation_tags": _merge_unique(s["separation_tags"], ["clean", "clinical"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "clean"])})
        return s
    if _matches(name, ["soiled utility", "dirty utility", "waste", "dishwash", "dishwashing"]):
        s.update({"semantic_profile": "dirty_support", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 2800, "functional_min_height_mm": 3200, "functional_min_area_sqm": 10.0,
                  "aspect_ratio_range": [0.7, 2.0], "separation_tags": _merge_unique(s["separation_tags"], ["dirty"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "dirty"])})
        return s
    if _matches(name, ["patient room", "ward"]):
        s.update({"semantic_profile": "patient_room", "zone": "clinical", "privacy": "private",
                  "functional_min_width_mm": 4200, "functional_min_height_mm": 5200, "functional_min_area_sqm": 22.0,
                  "aspect_ratio_range": [0.75, 1.6], "separation_tags": _merge_unique(s["separation_tags"], ["patient", "private", "clinical"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "quiet"]), "requires_public_buffer": True})
        return s
    if "icu" in name:
        s.update({"semantic_profile": "icu", "zone": "clinical", "privacy": "restricted",
                  "functional_min_width_mm": 4500, "functional_min_height_mm": 6000, "functional_min_area_sqm": 26.0,
                  "aspect_ratio_range": [0.75, 1.6], "separation_tags": _merge_unique(s["separation_tags"], ["patient", "restricted", "clinical"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "quiet"]), "requires_public_buffer": True})
        return s
    if _matches(name, ["ot", "operating", "theatre", "theater"]):
        s.update({"semantic_profile": "operating_room", "zone": "clinical", "privacy": "restricted",
                  "functional_min_width_mm": 7000, "functional_min_height_mm": 8500, "functional_min_area_sqm": 60.0,
                  "aspect_ratio_range": [0.75, 1.6], "separation_tags": _merge_unique(s["separation_tags"], ["clean", "restricted", "clinical"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "clean"]), "requires_public_buffer": True})
        return s
    if "emergency" in name:
        s.update({"semantic_profile": "emergency_room", "zone": "clinical", "privacy": "restricted",
                  "functional_min_width_mm": 6500, "functional_min_height_mm": 6500, "functional_min_area_sqm": 36.0,
                  "aspect_ratio_range": [0.8, 1.7], "separation_tags": _merge_unique(s["separation_tags"], ["clinical", "urgent"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "noisy"])})
        return s
    if _matches(name, ["consultation", "opd", "exam", "private office", "cabin", "manager", "hr", "finance", "legal"]):
        confidential = _matches(name, ["private office", "cabin", "manager", "hr", "finance", "legal"])
        s.update({"semantic_profile": "private_consult", "zone": "private" if confidential else "clinical",
                  "privacy": "restricted" if confidential else "private",
                  "functional_min_width_mm": 3200, "functional_min_height_mm": 3600, "functional_min_area_sqm": 12.0,
                  "aspect_ratio_range": [0.75, 1.8], "separation_tags": _merge_unique(s["separation_tags"], ["confidential" if confidential else "clinical", "private"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "quiet"]), "requires_public_buffer": True})
        return s
    if _matches(name, ["server room", "it room"]):
        s.update({"semantic_profile": "server_room", "zone": "service", "privacy": "restricted",
                  "functional_min_width_mm": 3000, "functional_min_height_mm": 3000, "functional_min_area_sqm": 9.0,
                  "aspect_ratio_range": [0.75, 1.8], "separation_tags": _merge_unique(s["separation_tags"], ["electrical"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["electrical"])})
        return s
    if _matches(name, ["conference", "meeting"]):
        s.update({"semantic_profile": "meeting_room", "zone": "work", "privacy": "semi_private",
                  "functional_min_width_mm": 3200, "functional_min_height_mm": 4200, "functional_min_area_sqm": 12.0,
                  "aspect_ratio_range": [0.7, 1.8], "separation_tags": _merge_unique(s["separation_tags"], ["office", "shared"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied"])})
        return s
    if _matches(name, ["open plan", "workspace"]):
        s.update({"semantic_profile": "open_workspace", "zone": "work", "privacy": "semi_private",
                  "functional_min_width_mm": 6000, "functional_min_height_mm": 9000, "functional_min_area_sqm": 45.0,
                  "aspect_ratio_range": [0.6, 2.4], "separation_tags": _merge_unique(s["separation_tags"], ["office", "occupied"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied"])})
        return s
    if _matches(name, ["loading dock", "receiving", "dispatch", "staging"]):
        s.update({"semantic_profile": "logistics_zone", "zone": "storage", "privacy": "restricted",
                  "functional_min_width_mm": 6000, "functional_min_height_mm": 9000, "functional_min_area_sqm": 42.0,
                  "aspect_ratio_range": [0.6, 2.8], "separation_tags": _merge_unique(s["separation_tags"], ["loading", "forklift"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["loading", "noisy"])})
        return s
    if _matches(name, ["cold storage", "freezer"]):
        s.update({"semantic_profile": "cold_storage", "zone": "storage", "privacy": "restricted",
                  "functional_min_width_mm": 6000, "functional_min_height_mm": 6000, "functional_min_area_sqm": 35.0,
                  "aspect_ratio_range": [0.7, 2.0], "separation_tags": _merge_unique(s["separation_tags"], ["cold", "storage"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied"])})
        return s
    if _matches(name, ["warehouse shell", "storage", "rack"]):
        s.update({"semantic_profile": "warehouse_storage", "zone": "storage", "privacy": "restricted",
                  "functional_min_width_mm": 12000, "functional_min_height_mm": 12000, "functional_min_area_sqm": 120.0,
                  "aspect_ratio_range": [0.5, 3.0], "separation_tags": _merge_unique(s["separation_tags"], ["storage", "dry_goods"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied"])})
        return s
    if "office" in name and _matches(all_names, ["warehouse", "storage", "shell"]):
        s.update({"semantic_profile": "mezzanine_office", "type": "child" if room.get("type", "") in ("", "parent") else room.get("type"),
                  "zone": "private", "privacy": "restricted", "functional_min_width_mm": 3200, "functional_min_height_mm": 3600,
                  "functional_min_area_sqm": 12.0, "aspect_ratio_range": [0.8, 1.8],
                  "separation_tags": _merge_unique(s["separation_tags"], ["office", "confidential"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "quiet"]),
                  "preferred_parents": _merge_unique(s["preferred_parents"], ["warehouse", "storage", "shell"]),
                  "requires_public_buffer": True})
        return s
    if _matches(name, ["bedroom", "master", "guest room", "nursery"]):
        s.update({"semantic_profile": "bedroom", "zone": "private", "privacy": "private",
                  "functional_min_width_mm": 3000, "functional_min_height_mm": 3600, "functional_min_area_sqm": 11.0,
                  "aspect_ratio_range": [0.75, 1.9], "separation_tags": _merge_unique(s["separation_tags"], ["private", "occupied"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "quiet"]), "requires_public_buffer": True})
        return s
    if _matches(name, ["living", "dining", "classroom", "lab", "sales", "showroom", "retail", "weights", "fitness", "studio"]):
        noisy = _matches(name, ["weights", "fitness", "studio"])
        public = _matches(name, ["sales", "showroom", "retail", "living", "dining"])
        s.update({"semantic_profile": "activity_space", "zone": "public" if public else "work",
                  "privacy": "public" if public else "semi_private",
                  "functional_min_width_mm": 4200, "functional_min_height_mm": 4800, "functional_min_area_sqm": 18.0,
                  "aspect_ratio_range": [0.6, 2.4], "separation_tags": _merge_unique(s["separation_tags"], ["public" if public else "occupied"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "noisy"] if noisy else ["occupied"])})
        return s
    if _matches(name, ["cash", "safe", "vault", "records", "security"]):
        s.update({"semantic_profile": "secure_room", "zone": "private", "privacy": "restricted",
                  "functional_min_width_mm": 2400, "functional_min_height_mm": 3000, "functional_min_area_sqm": 8.0,
                  "aspect_ratio_range": [0.7, 1.8], "separation_tags": _merge_unique(s["separation_tags"], ["secure", "confidential"]),
                  "vertical_tags": _merge_unique(s["vertical_tags"], ["occupied", "quiet"]), "requires_public_buffer": True})
        return s
    return s


def _assign_parent(parents: list[dict], child_name: str, preferred_keywords: list[str]) -> str | None:
    if not parents:
        return None
    digits = "".join(ch for ch in child_name if ch.isdigit())
    ranked = []
    for parent in parents:
        pname = parent.get("name", "").lower()
        score = 0
        if digits and digits in "".join(ch for ch in pname if ch.isdigit()):
            score += 4
        score += sum(2 for keyword in preferred_keywords if keyword in pname)
        ranked.append((score, parent.get("width", 0) * parent.get("height", 0), parent["name"]))
    ranked.sort(reverse=True)
    return ranked[0][2] if ranked else None


def _apply_aspect_ratio(room: dict, actions: list[str]) -> None:
    min_ratio, max_ratio = [float(v) for v in room.get("aspect_ratio_range", [0.5, 2.5])]
    width = max(int(room.get("width", 1000)), 1)
    height = max(int(room.get("height", 1000)), 1)
    ratio = width / height
    if ratio < min_ratio:
        new_width = int(math.ceil(height * min_ratio))
        if new_width != width:
            room["width"] = new_width
            actions.append(f"{room['name']}: widened to {new_width}mm for functional proportion")
    elif ratio > max_ratio:
        new_height = int(math.ceil(width / max_ratio))
        if new_height != height:
            room["height"] = new_height
            actions.append(f"{room['name']}: deepened to {new_height}mm for functional proportion")


def _apply_functional_dimensions(room: dict, domain: str, actions: list[str], resize: bool) -> None:
    if not resize:
        return
    width = int(room.get("width", 3000) or 3000)
    height = int(room.get("height", 3000) or 3000)
    min_width = int(room.get("functional_min_width_mm", width) or width)
    min_height = int(room.get("functional_min_height_mm", height) or height)
    min_area = float(room.get("functional_min_area_sqm", 0.0) or 0.0)
    if room.get("is_corridor") or room.get("semantic_profile") == "circulation":
        corridor_width = FUNCTIONAL_CORRIDOR_WIDTHS.get(domain, 1500)
        if width >= height:
            min_height = max(min_height, corridor_width)
        else:
            min_width = max(min_width, corridor_width)
    if width < min_width:
        room["width"] = min_width
        actions.append(f"{room['name']}: width increased to {min_width}mm for functional use")
        width = min_width
    if height < min_height:
        room["height"] = min_height
        actions.append(f"{room['name']}: height increased to {min_height}mm for functional use")
        height = min_height
    if min_area > 0 and ((width * height) / 1_000_000) < min_area:
        needed_height = int(math.ceil((min_area * 1_000_000) / max(width, 1)))
        if needed_height > height:
            room["height"] = needed_height
            actions.append(f"{room['name']}: height increased to {needed_height}mm for functional area")
    _apply_aspect_ratio(room, actions)


def _rooms_with_keywords(plan: dict, keywords: list[str]) -> bool:
    keywords = [keyword.lower() for keyword in keywords]
    for floor in plan.get("floors", []):
        for room in floor.get("rooms", []):
            if any(keyword in room.get("name", "").lower() for keyword in keywords):
                return True
    return False


def build_conceptual_requirements(plan: dict, domain: str = "") -> dict:
    domain = (domain or plan.get("design_type") or "building").lower()
    separation_rules = []
    for rule in SEPARATION_TEMPLATES.get(domain, []):
        if _rooms_with_keywords(plan, rule["source_tags"]) or _rooms_with_keywords(plan, rule["target_tags"]):
            separation_rules.append(dict(rule))
    path_rules = []
    for rule in PATH_TEMPLATES.get(domain, []):
        if _rooms_with_keywords(plan, rule["from_keywords"]) and _rooms_with_keywords(plan, rule["to_keywords"]):
            path_rules.append(dict(rule))
    privacy_rules = []
    connector_rules = []
    vertical_tags = set()
    for floor in plan.get("floors", []):
        for room in floor.get("rooms", []):
            if room.get("privacy") in ("private", "restricted"):
                privacy_rules.append({"room": room.get("name"), "privacy": room.get("privacy"), "requires_public_buffer": bool(room.get("requires_public_buffer", False))})
            if room.get("type") == "connector":
                connector_rules.append({"room": room.get("name"), "parent_id": room.get("parent_id"), "shared_with": room.get("shared_with"), "public_access_forbidden": True})
            vertical_tags.update(room.get("vertical_tags", []))
    vertical_rules = []
    if len(plan.get("floors", [])) > 1:
        for left, right in VERTICAL_INCOMPATIBILITIES:
            if left in vertical_tags and right in vertical_tags:
                vertical_rules.append({"source_tag": left, "target_tag": right, "requires_buffer_assembly": True})
    return {
        "semantic_version": SEMANTIC_VERSION,
        "domain": domain,
        "functional_corridor_width_mm": FUNCTIONAL_CORRIDOR_WIDTHS.get(domain, 1500),
        "separation_rules": separation_rules,
        "network_path_rules": path_rules,
        "privacy_rules": privacy_rules,
        "connector_rules": connector_rules,
        "vertical_rules": vertical_rules,
    }


def apply_conceptual_semantics(plan: dict, domain: str = "", stage: str = "pre_geometry") -> dict:
    domain = (domain or plan.get("design_type") or "building").lower()
    resize = stage == "pre_geometry"
    actions: list[str] = []
    plan.setdefault("design_type", domain)
    plan["semantic_version"] = SEMANTIC_VERSION

    semantic_room_count = 0
    for floor in plan.get("floors", []):
        rooms = floor.get("rooms", [])
        for room in rooms:
            semantics = infer_room_semantics(room, domain=domain, all_rooms=rooms)
            for key, value in semantics.items():
                if key in ("separation_tags", "vertical_tags", "preferred_parents"):
                    room[key] = _merge_unique(list(room.get(key, [])), list(value))
                elif key == "aspect_ratio_range":
                    room[key] = list(room.get(key, value))
                else:
                    room.setdefault(key, value)
            if room.get("is_corridor"):
                room["type"] = "parent"
                room["zone"] = "circulation"
                room["privacy"] = "public"
            _apply_functional_dimensions(room, domain, actions, resize=resize)
            semantic_room_count += 1

        parents = [room for room in rooms if room.get("type", "parent") == "parent" and not room.get("is_corridor")]
        parent_names = {room["name"] for room in parents}
        for room in rooms:
            if room.get("type") == "child":
                if resize and room.get("parent_id") not in parent_names:
                    assigned = _assign_parent(parents, room.get("name", "").lower(), room.get("preferred_parents", []))
                    if assigned:
                        room["parent_id"] = assigned
                        actions.append(f"{room['name']}: assigned to parent '{assigned}'")
                if resize:
                    room.setdefault("placement", {"anchor_wall": "south", "position": "rear_left"})
        if resize:
            for room in rooms:
                if room.get("type") != "connector":
                    continue
                candidates = [parent["name"] for parent in parents if any(keyword in parent["name"].lower() for keyword in room.get("preferred_parents", []))] or [parent["name"] for parent in parents]
                if room.get("parent_id") not in parent_names and candidates:
                    room["parent_id"] = candidates[0]
                    actions.append(f"{room['name']}: connector primary parent set to '{candidates[0]}'")
                if (room.get("shared_with") not in parent_names or room.get("shared_with") == room.get("parent_id")) and candidates:
                    for candidate in candidates:
                        if candidate != room.get("parent_id"):
                            room["shared_with"] = candidate
                            actions.append(f"{room['name']}: connector shared parent set to '{candidate}'")
                            break

    requirements = build_conceptual_requirements(plan, domain=domain)
    plan["conceptual_requirements"] = requirements
    plan["functional_corridor_width"] = max(int(plan.get("functional_corridor_width", 0) or 0), requirements["functional_corridor_width_mm"])

    unresolved_children = []
    unresolved_connectors = []
    for floor in plan.get("floors", []):
        parent_names = {room["name"] for room in floor.get("rooms", []) if room.get("type", "parent") == "parent" and not room.get("is_corridor")}
        for room in floor.get("rooms", []):
            if room.get("type") == "child" and room.get("parent_id") not in parent_names:
                unresolved_children.append(room.get("name", "unnamed child"))
            if room.get("type") == "connector" and (room.get("parent_id") not in parent_names or room.get("shared_with") not in parent_names or room.get("shared_with") == room.get("parent_id")):
                unresolved_connectors.append(room.get("name", "unnamed connector"))

    checks = [
        {"id": "P01", "name": "hierarchical_spatial_semantics", "pass": not unresolved_children, "detail": "Hierarchy semantics assigned" if not unresolved_children else f"Unresolved child spaces: {unresolved_children[:5]}"},
        {"id": "P02", "name": "functional_dimensioning", "pass": semantic_room_count > 0, "detail": f"Functional dimensions attached to {semantic_room_count} rooms"},
        {"id": "P03", "name": "topological_separation", "pass": True, "detail": f"Prepared {len(requirements['separation_rules'])} separation rules"},
        {"id": "P04", "name": "network_path_validation", "pass": True, "detail": f"Prepared {len(requirements['network_path_rules'])} circulation path rules"},
        {"id": "P05", "name": "visual_privacy_gradients", "pass": True, "detail": f"Prepared {len(requirements['privacy_rules'])} privacy rules"},
        {"id": "P06", "name": "functional_proportionality", "pass": True, "detail": "Applied room proportion envelopes"},
        {"id": "P07", "name": "connector_space_typology", "pass": not unresolved_connectors, "detail": "Connector rules assigned" if not unresolved_connectors else f"Unresolved connectors: {unresolved_connectors[:5]}"},
        {"id": "P08", "name": "vertical_separation_logic", "pass": True, "detail": f"Prepared {len(requirements['vertical_rules'])} vertical compatibility rules"},
    ]
    passed = sum(1 for check in checks if check["pass"])
    plan["conceptual_preflight"] = {
        "stage": stage,
        "total_checks": len(checks),
        "passed": passed,
        "failed": len(checks) - passed,
        "all_pass": passed == len(checks),
        "checks": checks,
        "actions": actions[:50],
    }
    return plan
