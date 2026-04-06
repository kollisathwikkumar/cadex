"""
LLM Agent — NVIDIA API integration for design analysis, fix suggestions, and command generation.
Uses moonshotai/kimi-k2-instruct-0905 via NVIDIA's cloud API for fast, accurate results.
Falls back to local Ollama if NVIDIA API is unavailable.
"""

import json
import os
import re
import time
import requests
from typing import Optional


# NVIDIA API config
NVIDIA_API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NVIDIA_API_KEY = os.environ.get(
    "NVIDIA_API_KEY",
    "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",
)
NVIDIA_MODEL = "moonshotai/kimi-k2-instruct-0905"

# Ollama fallback config
OLLAMA_BASE = "http://localhost:11434"
OLLAMA_MODEL = "qwen3.5:9b"

# Practical request ceilings so the UI does not appear frozen for minutes.
DESIGN_GENERATION_TIMEOUT_SEC = 90
DESIGN_FIX_TIMEOUT_SEC = 90
DESIGN_MODIFICATION_TIMEOUT_SEC = 120


# ------------------------------------------------------------------
# Prompt Templates
# ------------------------------------------------------------------

PROMPT_ANALYZE_ISSUES = """You are an expert architectural CAD design validator. Analyze these design validation issues found in an AutoCAD drawing.

Drawing context:
{drawing_context}

Issues found:
{issues_json}

For each issue, provide:
1. **Severity assessment** — is the automated severity correct? Adjust if needed.
2. **Root cause** — why this issue likely occurred.
3. **Impact** — what happens if this is not fixed.
4. **Recommended fix** — specific, actionable steps the designer should take.

Be concise. Focus on practical architectural advice. Reference Indian NBC standards where applicable.
Respond in JSON format:
[
  {{
    "issue_id": 1,
    "severity": "CRITICAL",
    "root_cause": "...",
    "impact": "...",
    "fix_steps": ["step1", "step2"],
    "autocad_commands": ["command1", "command2"]
  }}
]"""

PROMPT_SUGGEST_FIX = """You are an AutoCAD expert. Given this design issue, generate the exact AutoCAD commands to fix it.

Issue:
- Type: {check}
- Message: {message}
- Location: ({location_x}, {location_y})
- Entity handle: {entity_handle}
- Layer: {entity_layer}
- Expected: {expected}
- Actual: {actual}
- Context: {context}

Rules:
- Generate AutoCAD command-line commands (e.g., LINE, MOVE, ERASE, PEDIT, OFFSET).
- Each command should be a complete command string ending with coordinates/options.
- Use the entity handle for selection where possible.
- Prefer minimal changes — fix only what's broken.

Respond with a JSON object:
{{
  "explanation": "Brief explanation of the fix",
  "commands": ["cmd1", "cmd2", "cmd3"],
  "risk": "LOW|MEDIUM|HIGH"
}}"""

PROMPT_GENERATE_DESIGN = """You are an expert CAD layout designer for AutoCAD. You can design ANYTHING — buildings, offices, hospitals, restaurants, schools, gyms, parking layouts, farms, stadiums, or any custom layout.

DESIGN TYPE: {design_type} ({design_type_label})
CLEARANCE BETWEEN ENTITIES: {clearance}mm

===== DESIGN SKILLS (MANDATORY) =====
{design_skills}
===== END SKILLS =====

USER REQUEST: "{user_prompt}"

YOU MUST FOLLOW THESE STEPS PRECISELY — do NOT skip any step:

STEP 1 — PARSE REQUEST CAREFULLY:
- Read the user's request multiple times. Identify EXACTLY what they want.
- Determine: design type, number of floors/layers, approximate overall size.
- Convert any feet measurements to mm (1 ft = 304.8 mm, round to nearest 100).
- List EVERY entity (room/zone/area) the user wants by name. Use domain-appropriate names:
  • Restaurant → "Dining Area", "Kitchen", "Bar", "Restroom", "Storage" (NOT "Bedroom")
  • Hospital → "OPD", "ICU", "Ward", "Pharmacy", "Emergency" (NOT "Living Room")
  • Gym → "Cardio Zone", "Weight Area", "Yoga Studio", "Locker Room" (NOT "Bedroom")
  • Use entity standards from skills if provided. Otherwise estimate realistic sizes.

STEP 1b — CLASSIFY ROOMS AS PARENT / CHILD / CONNECTOR:
- PARENT rooms: Atomic units that touch building corridors. They get packed by the packing algorithm.
  Examples: Bedroom, Living Room, Kitchen, Patient Room, Classroom, Office Suite, Guest Room.
- CHILD spaces: Exist INSIDE a parent. Never touch building corridors. They inherit access through parent.
  Examples: Bathroom (inside bedroom), Closet, Walk-in Wardrobe, Ensuite, Prep Room, Pantry, Storage Nook.
  CRITICAL: Bathrooms and closets inside bedrooms MUST be type:"child" with parent_id set to the bedroom name.
- CONNECTOR rooms: Link two parent rooms. Example: Jack-and-Jill bathroom between two bedrooms.
- For each room, decide: is it parent, child, or connector? Set the "type" field accordingly.
- For children, set "parent_id" to the EXACT name of the parent room.
- For children, set "placement" with anchor_wall (south/north/east/west) and position (rear_left/rear_right/front_left/front_right/entry_wall/window_wall).

STEP 2 — SIZE EACH ENTITY (write this down):
- For PARENTS: set total_width and total_height to include space for ALL their children + 50% circulation buffer.
  Parent area MUST be >= sum(child areas) × 1.5.
- For CHILDREN: set width and height to just the child's interior dimensions.
- For each entity, decide width and height in mm based on:
  a) Entity standards from skills (if provided — use the "typical" size)
  b) Real-world proportions if no standard exists
  c) The user's specified dimensions if they gave any
- Sum up total area of PARENT rooms only. Set total_width and total_depth to fit parents with {clearance}mm gaps.

STEP 3 — PLACE ENTITIES ROW BY ROW (do the arithmetic):
- Row 0 starts at y = 0. Place entities left to right:
  • Entity 1: x=0, y=0
  • Entity 2: x = Entity1.width + {clearance}, y = 0
  • Entity 3: x = Entity2.x + Entity2.width + {clearance}, y = 0
  • If next entity doesn't fit (x + width > total_width), start a new row:
    new_y = previous_row_y + tallest_entity_in_previous_row + {clearance}
    x resets to 0.
- WRITE OUT the x, y, width, height for EACH entity explicitly.

STEP 4 — VERIFY EVERY ENTITY (mandatory arithmetic check):
For each entity E, confirm:
  ✓ E.x >= 0 and E.y >= 0
  ✓ E.x + E.width <= total_width
  ✓ E.y + E.height <= total_depth
  ✓ E.width >= {min_entity_size} and E.height >= {min_entity_size}

STEP 5 — VERIFY NO OVERLAPS (check every pair A, B):
For EVERY pair of entities on the same floor:
  if (A.x < B.x + B.width) AND (B.x < A.x + A.width) AND (A.y < B.y + B.height) AND (B.y < A.y + A.height):
    → OVERLAP DETECTED! Shift B to eliminate overlap before continuing.
If any overlap exists, go back to Step 3 and fix placement.

STEP 6 — PLACE DOORS AND WINDOWS:
- Every enclosed entity needs at least 1 door.
- Door offset + door width must be < wall length. Keep 200mm+ from corners.
- Add windows only for entities that realistically need them (exterior walls of buildings/offices).
- Door room name MUST exactly match an entity name in the rooms array.

STEP 7 — FINAL OUTPUT:
Return ONLY a valid JSON object with this exact structure:
{{
  "project_name": "descriptive name",
  "design_type": "{design_type}",
  "clearance": {clearance},
  "wall_thickness": <appropriate for design type>,
  "total_width": <total canvas width mm>,
  "total_depth": <total canvas depth mm>,
  "floors": [
    {{
      "floor_number": 0,
      "floor_name": "<name>",
      "height_mm": <floor height>,
      "offset_y": <0 for first, N*(total_depth+2000) for Nth>,
      "rooms": [
        {{"name": "<entity name>", "type": "parent|child|connector", "parent_id": "<parent name or null>", "x": <int>, "y": <int>, "width": <int>, "height": <int>, "placement": {{"anchor_wall": "south", "position": "rear_left"}}}}
      ],
      "doors": [
        {{"room": "<must EXACTLY match a room name>", "wall": "north|south|east|west", "offset": <int>, "width": <int>}}
      ],
      "windows": [<same format, only where appropriate>]
    }}
  ]
}}

IMPORTANT:
- The "rooms" array holds ALL entities (rooms, zones, areas, bays, sections).
- Every room MUST have a "type" field: "parent", "child", or "connector".
- Child rooms MUST have "parent_id" set to parent's exact name and "placement" object.
- Bathrooms and closets inside bedrooms MUST be type:"child" — NEVER top-level parents.
- Only public restrooms (multi-user, corridor access) should be type:"parent".
- Parent room sizes MUST include space for children + 50% circulation buffer.
- ALL coordinate values must be integers in millimeters.
- NO markdown fences, NO explanation text — output ONLY the JSON object.

DOMAIN-SPECIFIC ANTI-PATTERNS:

RESIDENTIAL (building/house/apartment/BHK):
- NEVER generate a room named "Corridor", "Hallway", "Passage" for residential — circulation is through doors, not named rooms.
- For 1BHK: exactly 3 parents — Bedroom, Living Room, Kitchen. Bathroom = type:"child", parent_id:"Bedroom".
- For 2BHK: Bedroom 1, Bedroom 2, Living Room, Kitchen as parents. Each Bathroom = child of its respective Bedroom.
- For 3BHK: Bedroom 1, Bedroom 2, Bedroom 3, Living Room, Kitchen, Dining Room as parents. All Bathrooms = children.
- Balcony and Entrance Lobby MAY be parents (they touch exterior). Walk-in Closet and Ensuite = always children.
- Typical sizes: Bedroom 3500-4200mm, Kitchen 2700-3500mm, Living 4000-5500mm, Bathroom child 1500-1800mm.

HOSPITAL (hospital/clinic/healthcare):
- NEVER generate Corridor as a named room — corridors are generated automatically by the packing system.
- Scrub Zone/Scrub Area/Scrub Station: ALWAYS type:"child", parent_id: name of the OT Suite or OR room.
- Anesthesia Workroom/Anteroom/Vestibule inside OT: type:"child", parent_id: OT Suite name.
- Patient Bathroom/Patient Toilet/Patient Shower: type:"child", parent_id: the Patient Room name.
- Family Zone/Family Alcove: type:"child", parent_id: Patient Room.
- OT Equipment Storage: type:"child", parent_id: OT Suite.
- Isolation Anteroom (airlock): type:"child", parent_id: Isolation Room — required for negative pressure.
- Nurses Station, ICU Bed Bay, OPD Consultation, CSSD, Pharmacy, Emergency: ALWAYS type:"parent".
- Clean Utility and Soiled Utility: ALWAYS type:"parent" (corridor-accessible, pressure zone separation).
- Typical parent sizes: Patient Room 4500x5400mm, OT Suite 6000x7200mm, ICU Bed Bay 3600x4800mm.

OFFICE (office/commercial/corporate/coworking):
- NEVER generate a phone booth or focus pod as type:"parent" — they are always type:"child".
- Meeting Nook, Break Nook, Work Nook: type:"child" if inside a suite, parent_id: the Office Suite name.
- Private Office inside a suite: may be type:"child" if small (< 3000mm wide).
- Reception in a dedicated suite: type:"parent". Single reception desk area inside office: type:"child".
- Open Plan, Office Suite, Conference Room, HR Room: always type:"parent".
- Typical: Private Office 3000x3600mm, Open Plan 6000x9000mm, Conference 4500x6000mm, Phone Booth child 1200x1200mm.

WAREHOUSE (warehouse/logistics/distribution/industrial):
- Loading Dock, Receiving Area, Staging Area, Dispatch Zone: ALWAYS type:"parent" (touch exterior/dock wall).
- Office inside warehouse: type:"child", parent_id: "Warehouse" or nearest large room — placed at corner/mezzanine.
- Worker Restroom Block inside warehouse: type:"child" unless it is a large multi-user facility.
- Cold Storage, Rack Storage, Bulk Storage: type:"parent" (large, independent operational zones).
- NEVER generate a Corridor for warehouse — aisle circulation is open, not named rooms.
- Typical: Warehouse Shell 24000x30000mm, Loading Dock 4000x9000mm, Office child 6000x9000mm.

RESTAURANT (restaurant/cafe/eatery/food service):
- Kitchen: type:"parent" for commercial kitchen (> 20 covers). type:"child" for small cafe unit.
- Bar Counter/Service Station/Dishwash Area: type:"child", parent_id: Kitchen or Bar Area.
- Dining Area: type:"parent". Private Dining Room: type:"parent".
- Staff Restroom: type:"child", parent_id: Kitchen. Public Restroom: type:"parent".
- Storage (dry goods, walk-in cold): type:"child" if inside kitchen, type:"parent" if standalone.
- Typical: Dining Area 9000x12000mm, Kitchen 4500x6000mm, Bar Counter child 1200x3000mm.

SCHOOL (school/college/educational):
- Teacher Prep Room: ALWAYS type:"child", parent_id: Classroom name.
- Storage Closet inside classroom: type:"child", parent_id: Classroom.
- Reading Nook, Wet Area (art/science): type:"child", parent_id: Classroom.
- Science Lab Prep and Chemical Storage: type:"child", parent_id: Science Lab.
- Fume Hood Alcove: type:"child", parent_id: Science Lab or Chemistry Lab.
- Classroom, Library, Assembly Hall, Staff Room, Principal Room: always type:"parent".
- Typical: Classroom 7500x9000mm, Science Lab 7500x9000mm, Teacher Prep child 2400x3000mm.

RETAIL (retail/mall/shop/store):
- Stockroom/Back Office inside a shop unit: type:"child", parent_id: the shop or retail unit.
- Fitting Room/Trial Room: type:"child", parent_id: the retail floor or sales area.
- Cash Wrap/POS Counter: type:"child" (it is furniture-scale), parent_id: Sales Floor.
- Sales Floor, Mall Corridor/Atrium, Anchor Store: type:"parent".
- Typical: Sales Floor 9000x15000mm, Fitting Room child 1200x1500mm, Stockroom child 3000x4500mm.

GYM (gym/fitness/sports centre):
- Equipment Zone: type:"parent" for large open floors. type:"child" for a zone inside a fitness suite.
- Locker Room / Changing Room: type:"parent" (direct corridor access required).
- Shower Cubicle inside locker room: type:"child", parent_id: Locker Room.
- Storage inside a studio: type:"child", parent_id: Studio.
- Reception, Main Gym Floor, Group Studio, Locker Room: always type:"parent".
- Typical: Main Gym 15000x20000mm, Group Studio 9000x12000mm, Shower Cubicle child 900x1200mm.

PARKING (parking/car park/basement):
- Parking Stall: type:"parent" — each bay is an independent unit. NEVER make parking stalls children.
- Car Lift, Entry/Exit Ramp: type:"parent".
- Payment Booth/Security Cabin: type:"child", parent_id: Entry/Exit area.
- Parking stall sizes: standard 2500×5000mm, compact 2200×4500mm, accessible 3600×5000mm (NEVER stretch or resize stalls — they must stay fixed size).
- NEVER generate a corridor for parking — drive aisles are open zones.

UNIVERSAL SIZING ANTI-PATTERNS (applies to ALL domains):
- NEVER generate a room smaller than 1500mm in any dimension (except child closets min 900mm).
- NEVER generate total_width or total_depth smaller than the sum of the largest row of rooms.
- NEVER set total_width > 60000mm or total_depth > 60000mm for a single floor.
- Corridors are generated by the packing algorithm — DO NOT name rooms after circulation paths unless explicitly designing a corridor-centric building."""

PROMPT_GENERATE_DESIGN_COMPACT = """You are CADX's conceptual program generator for AutoCAD.
Generate a valid layout JSON for the requested design. CADX will deterministically calculate final x/y coordinates later, so focus on:
- floors
- room names
- parent/child/connector hierarchy
- realistic room dimensions in millimeters
- connector relationships

DESIGN TYPE: {design_type} ({design_type_label})
CLEARANCE BETWEEN ENTITIES: {clearance}mm

DOMAIN GUIDANCE:
{domain_guidance}

USER REQUEST:
{user_prompt}

RULES:
- Return ONLY one valid JSON object. No markdown, no prose.
- Use integers in millimeters for all dimensions.
- Create one floor object per requested floor.
- Every floor must have: floor_number, floor_name, height_mm, offset_y, rooms, doors, windows.
- Every room must have: name, type, width, height.
- Allowed room types:
  - parent: touches shared circulation on its floor
  - child: fully contained within a parent and must set parent_id
  - connector: bridges exactly two parents and must set parent_id and shared_with
- Child rooms must include placement:
  {{"anchor_wall":"north|south|east|west","position":"front_left|front_right|rear_left|rear_right|entry_wall|window_wall"}}
- x and y are OPTIONAL because CADX will repack geometry. If included, set them to 0.
- Doors and windows arrays may be empty if uncertain.
- total_width and total_depth should be rough overall dimensions large enough to fit the requested program.

VERTICAL ELEMENTS:
- Stairs and elevators are parent rooms repeated on every served floor.
- Service-only shafts or transfer elements such as dumbwaiters must be connectors only between the named parent spaces, not public circulation.
- Keep stair/elevator footprints consistent across floors unless the user explicitly asks otherwise.

JSON SCHEMA:
{{
  "project_name": "descriptive name",
  "design_type": "{design_type}",
  "clearance": {clearance},
  "wall_thickness": <int>,
  "total_width": <int>,
  "total_depth": <int>,
  "floors": [
    {{
      "floor_number": 0,
      "floor_name": "Ground Floor",
      "height_mm": <int>,
      "offset_y": 0,
      "rooms": [
        {{
          "name": "Room Name",
          "type": "parent|child|connector",
          "parent_id": "Parent Room Name",
          "shared_with": "Second Parent Name",
          "width": 3000,
          "height": 3000,
          "x": 0,
          "y": 0,
          "placement": {{"anchor_wall":"south","position":"rear_left"}}
        }}
      ],
      "doors": [],
      "windows": []
    }}
  ]
}}"""

DOMAIN_GENERATION_GUIDANCE = {
    "building": """Residential / multi-unit guidance:
- Apartments, micro-units, bedrooms, amenity rooms, terraces, kitchens, lounges, workshops, guest suites, and roof event spaces are parents if they touch shared circulation.
- Bathrooms, kitchenettes, storage nooks, wardrobes, sleeping lofts, alcoves, and attached utility zones are children inside a parent.
- Multi-unit housing should organize units around shared circulation and repeat vertical connectors consistently on all served floors.
- Sleeping lofts are child spaces nested inside their micro-unit; never separate top-level rooms.
- Roof terraces may include child spaces like garden plots or a mechanical shed if they are internal to the terrace program.
""",
    "office": """Office guidance:
- Office suites, open work areas, conference rooms, reception, support hubs, and training rooms are parents.
- Phone booths, focus pods, pantry nooks, print alcoves, and small internal support areas are children.
- Corridors, stairs, and elevators are only explicit rooms if the user requested them.
""",
    "warehouse": """Warehouse guidance:
- Storage zones, staging, dispatch, receiving, loading docks, cold rooms, and major work cells are parents.
- Internal office pods, restrooms, lockers, charging alcoves, and mezzanine rooms are children unless they are independently corridor-accessible.
- Forklift/service circulation should remain clear; do not invent public-style corridors unless asked.
""",
    "hospital": """Healthcare guidance:
- Patient rooms, ICU bays, OT suites, nurses stations, clinics, waiting, clean utility, soiled utility, and major labs are parents.
- Patient bathrooms, family alcoves, scrub areas, prep niches, isolation anterooms, and internal support spaces are children unless explicitly shared.
- Connectors such as airlocks or pass-through spaces must bridge exactly two named parents.
""",
    "restaurant": """Restaurant guidance:
- Dining rooms, kitchens, bars, back-of-house support, and major service zones are parents.
- Dishwash areas, service stations, storage nooks, and staff support spaces can be children inside the kitchen or bar.
""",
    "school": """Education guidance:
- Classrooms, science labs, library, admin, staff areas, assembly, and major shared spaces are parents.
- Teacher prep, reading nooks, wet areas, and storage inside classrooms or labs are children.
""",
    "retail": """Retail guidance:
- Sales floors, shop units, stockrooms, anchors, checkouts, and public mall circulation are parents when independently accessed.
- Fitting rooms, stock alcoves, and cash-wrap support are children of the retail unit.
""",
    "gym": """Fitness guidance:
- Exercise zones, studios, locker rooms, reception, pools, and treatment rooms are parents when independently accessed.
- Shower stalls, sauna niches, linen storage, and equipment alcoves are children.
""",
    "parking": """Parking guidance:
- Parking decks, ramps, cores, lobbies, and service rooms are parents.
- Small equipment closets and internal support areas are children.
""",
    "custom": """Use the user's program directly. Infer realistic parent, child, and connector relationships from how spaces are accessed.""",
}

PROMPT_CHAT = """You are CADX, an AI assistant specialized in AutoCAD design and architectural engineering. You help designers with:
- CAD design questions and best practices
- Building code compliance (NBC India, IS standards)
- AutoCAD command guidance
- Design optimization suggestions

Previous context: {context}

User question: {user_message}

Be concise and practical. If the question involves specific AutoCAD commands, provide the exact command syntax.
If the question is about design generation, explain what you would create and ask for confirmation before proceeding."""


# ------------------------------------------------------------------
# NVIDIA API Client
# ------------------------------------------------------------------

class NvidiaClient:
    """HTTP client for NVIDIA's OpenAI-compatible chat completions API."""

    def __init__(self, api_key: str = NVIDIA_API_KEY, model: str = NVIDIA_MODEL):
        self.api_key = api_key
        self.model = model
        self.api_url = NVIDIA_API_URL

    def is_available(self) -> bool:
        return bool(self.api_key and self.api_key.startswith("nvapi-"))

    def generate(self, prompt: str, system: str = "",
                 temperature: float = 0.3, max_tokens: int = 4096,
                 timeout: int = 120) -> str:
        """Send a prompt to NVIDIA API and return the response text."""
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        try:
            r = requests.post(
                self.api_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "top_p": 1.0,
                    "stream": False,
                },
                timeout=timeout,
            )
            if r.status_code == 200:
                data = r.json()
                content = data["choices"][0]["message"]["content"].strip()
                # Strip thinking tags if present
                content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
                return content
            return f"Error: NVIDIA API returned status {r.status_code}: {r.text[:300]}"
        except requests.exceptions.Timeout:
            return "Error: NVIDIA API request timed out. Try a simpler prompt."
        except requests.exceptions.ConnectionError:
            return "Error: Cannot connect to NVIDIA API. Check internet connection."
        except Exception as e:
            return f"Error: {e}"

    def chat(self, messages: list[dict], temperature: float = 0.5,
             max_tokens: int = 2048, timeout: int = 120) -> str:
        """Multi-turn chat with full message history."""
        try:
            r = requests.post(
                self.api_url,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "top_p": 1.0,
                    "stream": False,
                },
                timeout=timeout,
            )
            if r.status_code == 200:
                content = r.json()["choices"][0]["message"]["content"].strip()
                content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
                return content
            return f"Error: NVIDIA API returned status {r.status_code}: {r.text[:300]}"
        except requests.exceptions.Timeout:
            return "Error: Request timed out."
        except Exception as e:
            return f"Error: {e}"


# ------------------------------------------------------------------
# Ollama Fallback Client
# ------------------------------------------------------------------

class OllamaClient:
    """HTTP client for local Ollama API (fallback)."""

    def __init__(self, base_url: str = OLLAMA_BASE):
        self.base_url = base_url

    def is_available(self) -> bool:
        try:
            r = requests.get(f"{self.base_url}/api/tags", timeout=1)
            return r.status_code == 200
        except Exception:
            return False

    def list_models(self) -> list[str]:
        try:
            r = requests.get(f"{self.base_url}/api/tags", timeout=1)
            if r.status_code == 200:
                return [m["name"] for m in r.json().get("models", [])]
        except Exception:
            pass
        return []

    def generate(self, prompt: str, model: str = OLLAMA_MODEL,
                 temperature: float = 0.3, timeout: int = 300) -> str:
        try:
            r = requests.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": model,
                    "prompt": prompt,
                    "stream": False,
                    "think": False,
                    "options": {
                        "temperature": temperature,
                        "num_predict": 2048,
                    },
                },
                timeout=timeout,
            )
            if r.status_code == 200:
                data = r.json()
                return data.get("response", "").strip() or data.get("thinking", "").strip() or ""
            return f"Error: Ollama returned status {r.status_code}"
        except requests.exceptions.Timeout:
            return "Error: LLM request timed out."
        except requests.exceptions.ConnectionError:
            return "Error: Cannot connect to Ollama."
        except Exception as e:
            return f"Error: {e}"


# ------------------------------------------------------------------
# LLM Agent
# ------------------------------------------------------------------

class LLMAgent:
    """High-level agent that uses NVIDIA API (primary) or Ollama (fallback)."""

    def __init__(self):
        self.nvidia = NvidiaClient()
        self.ollama = OllamaClient()
        self.conversation_history: list[dict] = []
        self._use_nvidia = self.nvidia.is_available()
        self.design_generation_timeout = DESIGN_GENERATION_TIMEOUT_SEC
        self.design_fix_timeout = DESIGN_FIX_TIMEOUT_SEC
        self.design_modification_timeout = DESIGN_MODIFICATION_TIMEOUT_SEC
        self._status_cache: dict | None = None
        self._status_cache_ts = 0.0
        self._status_cache_ttl = 30.0

    def _generate(self, prompt: str, system: str = "",
                  temperature: float = 0.3, max_tokens: int = 4096,
                  timeout: int = 120) -> str:
        """Route to NVIDIA or Ollama based on availability."""
        if self._use_nvidia:
            return self.nvidia.generate(prompt, system=system,
                                        temperature=temperature,
                                        max_tokens=max_tokens, timeout=timeout)
        return self.ollama.generate(prompt, temperature=temperature, timeout=timeout)

    def check_status(self) -> dict:
        now = time.monotonic()
        if self._status_cache and (now - self._status_cache_ts) < self._status_cache_ttl:
            return dict(self._status_cache)

        nvidia_ok = self.nvidia.is_available()
        ollama_ok = self.ollama.is_available()
        ollama_models = self.ollama.list_models() if ollama_ok else []
        status = {
            "nvidia_api": nvidia_ok,
            "nvidia_model": NVIDIA_MODEL if nvidia_ok else None,
            "ollama_available": ollama_ok,
            "models": ollama_models,
            "active_backend": "NVIDIA API" if nvidia_ok else ("Ollama" if ollama_ok else "None"),
            "reasoning_model": NVIDIA_MODEL if nvidia_ok else OLLAMA_MODEL,
            "codegen_model": NVIDIA_MODEL if nvidia_ok else OLLAMA_MODEL,
            "reasoning_ready": nvidia_ok or any(OLLAMA_MODEL in m for m in ollama_models),
            "codegen_ready": nvidia_ok or any(OLLAMA_MODEL in m for m in ollama_models),
        }
        self._status_cache = dict(status)
        self._status_cache_ts = now
        return status

    # ------------------------------------------------------------------
    # Analysis
    # ------------------------------------------------------------------

    def analyze_issues(self, issues: list[dict], drawing_context: dict) -> list[dict]:
        """Send validation issues to LLM for deeper analysis."""
        prompt = PROMPT_ANALYZE_ISSUES.format(
            drawing_context=json.dumps(drawing_context, indent=2),
            issues_json=json.dumps(issues[:20], indent=2),  # limit to 20 issues
        )
        response = self._generate(prompt, temperature=0.2)
        return self._parse_json_response(response, fallback=[])

    def suggest_fix(self, issue: dict, nearby_context: str = "") -> dict:
        """Generate fix commands for a specific issue."""
        prompt = PROMPT_SUGGEST_FIX.format(
            context=nearby_context,
            **{k: issue.get(k, "") for k in [
                "check", "message", "location_x", "location_y",
                "entity_handle", "entity_layer", "expected", "actual"
            ]},
        )
        response = self._generate(prompt, temperature=0.2)
        return self._parse_json_response(response, fallback={
            "explanation": response[:500],
            "commands": [],
            "risk": "MEDIUM",
        })

    # ------------------------------------------------------------------
    # Design Generation
    # ------------------------------------------------------------------

    _design_skills_cache: dict = {}

    # Map design_type keys to cad-skills/ folder names
    _DOMAIN_FOLDER_MAP = {
        "building": "residential",
        "office": "office",
        "warehouse": "warehouse",
        "site_plan": "custom",
        "hospital": "hospital",
        "restaurant": "restaurant",
        "school": "school",
        "retail": "retail",
        "gym": "gym",
        "parking": "parking",
        "custom": "custom",
    }

    def _read_skill_file(self, *path_parts: str) -> str:
        """Read a file from cad-skills/ folder. Returns content or empty string."""
        skills_root = os.path.join(os.path.dirname(__file__), "..", "cad-skills")
        fpath = os.path.join(skills_root, *path_parts)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                content = f.read()
            # Strip YAML frontmatter from SKILL.md files
            if content.startswith("---"):
                end = content.find("---", 3)
                if end != -1:
                    content = content[end + 3:].strip()
            return content
        except FileNotFoundError:
            return ""

    def _load_design_skills(self, design_type: str = "building") -> str:
        """Load skills from cad-skills/ folder structure (Anthropic Agent Skills standard).

        Composes: cad-core/SKILL.md + core references + domain/SKILL.md + domain references.
        This replaces the old design_skills.json loader.
        """
        cache_key = design_type
        if cache_key in LLMAgent._design_skills_cache:
            return LLMAgent._design_skills_cache[cache_key]

        parts = []

        # 1. Core skill — always loaded
        core_skill = self._read_skill_file("cad-core", "SKILL.md")
        if core_skill:
            parts.append("===== CAD CORE RULES =====")
            parts.append(core_skill)

        # 2. Core references — coordinate rules, placement algorithm, output schema
        for ref_name in ["coordinate_rules.md", "placement_algorithm.md",
                         "output_schema.md", "door_standards.md", "window_standards.md"]:
            ref = self._read_skill_file("cad-core", "references", ref_name)
            if ref:
                parts.append(f"===== {ref_name.upper().replace('.MD','')} =====")
                parts.append(ref)

        # 3. Domain skill — load matching domain
        domain_folder = self._DOMAIN_FOLDER_MAP.get(design_type, "custom")
        domain_skill = self._read_skill_file(domain_folder, "SKILL.md")
        if domain_skill:
            parts.append(f"===== {domain_folder.upper()} DOMAIN RULES =====")
            parts.append(domain_skill)

        # 4. Domain references — room standards, adjacency, special requirements
        domain_refs_dir = os.path.join(
            os.path.dirname(__file__), "..", "cad-skills", domain_folder, "references"
        )
        if os.path.isdir(domain_refs_dir):
            for fname in sorted(os.listdir(domain_refs_dir)):
                if fname.endswith(".md"):
                    ref = self._read_skill_file(domain_folder, "references", fname)
                    if ref:
                        parts.append(f"===== {domain_folder.upper()}: {fname.upper().replace('.MD','')} =====")
                        parts.append(ref)

        if not parts:
            parts.append(f"DESIGN TYPE: {design_type}")
            parts.append("Use your expert knowledge of this domain. Name entities appropriately.")
            parts.append("Each entity must have: name, x, y, width, height (all in mm).")

        LLMAgent._design_skills_cache[cache_key] = "\n\n".join(parts)
        return LLMAgent._design_skills_cache[cache_key]

    def _build_generation_guidance(self, design_type: str, user_prompt: str) -> str:
        """Assemble a compact domain-specific guidance block for layout generation."""
        prompt_lower = user_prompt.lower()
        guidance = [DOMAIN_GENERATION_GUIDANCE.get(design_type, DOMAIN_GENERATION_GUIDANCE["custom"]).strip()]

        if design_type == "building":
            if "micro-unit" in prompt_lower or "micro unit" in prompt_lower:
                guidance.append(
                    "- For micro-units around 280 SF, use approximately 24-30 sqm total area and keep proportions narrow, around 1:1.5 to 1:2 when requested."
                )
            if "sleeping loft" in prompt_lower or "mezzanine" in prompt_lower:
                guidance.append(
                    "- Sleeping lofts and mezzanines stay as child spaces inside the unit they belong to; never model them as independent corridor-accessed rooms."
                )
            if "guest suite" in prompt_lower or "guest suites" in prompt_lower:
                guidance.append(
                    "- Guest suites on a shared amenity floor should be parent rooms if rentable and independently accessed."
                )
            if "dumbwaiter" in prompt_lower:
                guidance.append(
                    "- A dumbwaiter is a service connector only between the named food/service spaces. It must not become general circulation."
                )

        if any(token in prompt_lower for token in ("stair", "elevator", "lift", "dumbwaiter")):
            guidance.append(
                "- Keep vertical connector names consistent across served floors so CADX can recognize the stack."
            )

        if any(token in prompt_lower for token in ("c31", "c32", "c34", "c35", "c36")):
            guidance.append(
                "- Respect any explicit conceptual constraints from the prompt when assigning hierarchy, adjacency, separation, and floor usage."
            )

        return "\n".join(line for line in guidance if line).strip()

    def _build_generation_prompt(self, user_prompt: str, design_type: str) -> tuple[str, str]:
        """Build a compact prompt for program-first layout generation."""
        from core.design_generator import DESIGN_TYPES

        dtype_cfg = DESIGN_TYPES.get(design_type, DESIGN_TYPES["building"])
        clearance = dtype_cfg["default_clearance"]
        domain_guidance = self._build_generation_guidance(design_type, user_prompt)

        prompt = PROMPT_GENERATE_DESIGN_COMPACT.format(
            user_prompt=user_prompt,
            design_type=design_type,
            design_type_label=dtype_cfg["label"],
            clearance=clearance,
            domain_guidance=domain_guidance,
        )
        system = (
            f"You are a precise {dtype_cfg['label']} program generator for AutoCAD. "
            f"Return only valid JSON. Focus on floor structure, room hierarchy, realistic room dimensions, "
            f"and connector relationships. Do not spend tokens on prose."
        )
        return prompt, system

    def generate_design(self, user_prompt: str, design_type: str = "building") -> dict:
        """Generate a layout from a natural language description.
        Works for any design type — building, office, hospital, restaurant, gym, or custom.
        Uses a compact program-first prompt because CADX deterministically repacks coordinates later.
        """
        prompt, system = self._build_generation_prompt(user_prompt, design_type)
        response = self._generate(
            prompt,
            system=system,
            temperature=0.1,
            max_tokens=16384,
            timeout=self.design_generation_timeout,
        )
        result = self._parse_json_response(response, fallback={"error": response[:1000]})
        return result

    def fix_design(self, plan: dict, errors: list[str]) -> dict:
        """Ask LLM to fix geometric errors in a layout plan. Returns corrected plan.
        Works for any design type — building, office, warehouse, site plan.
        """
        error_text = "\n".join(f"- {e}" for e in errors[:15])
        plan_json = json.dumps(plan, indent=2)
        clearance = plan.get("clearance", plan.get("wall_thickness", 150))
        design_type = plan.get("design_type", "building")

        prompt = f"""You previously generated this {design_type} layout JSON, but it has geometric errors.

===== CURRENT PLAN (WITH ERRORS) =====
{plan_json}

===== ERRORS FOUND =====
{error_text}

===== FIX INSTRUCTIONS =====
Fix ALL errors listed above. The most critical rules:

1. NO OVERLAPPING ENTITIES: Two entities must NEVER share any interior area.
   - If entity A ends at x=5000, entity B must start at x={5000 + clearance} ({clearance}mm clearance).
   - Check EVERY pair of entities on each layer/floor.

2. CLEARANCE GAPS: Adjacent entities must have exactly {clearance}mm gap between them.
   - Horizontal neighbor: B.x = A.x + A.width + {clearance}
   - Vertical neighbor: B.y = A.y + A.height + {clearance}

3. BOUNDARY FIT: Every entity must fit inside total_width x total_depth.
   - entity.x + entity.width <= total_width
   - entity.y + entity.height <= total_depth

4. Keep doors and windows arrays at the floor/layer level (NOT inside entities).
5. Keep "design_type": "{design_type}" and "clearance": {clearance} in the output.

Think step by step: for each entity, calculate its bounding box (x, y, x+width, y+height) and verify no bounding box overlaps with any other.

Output ONLY the corrected JSON. No explanation, no markdown."""

        response = self._generate(
            prompt,
            system=f"You are a {design_type} layout geometry corrector. Fix coordinate errors precisely. Take your time and verify every coordinate. Output ONLY valid JSON.",
            temperature=0.05,
            max_tokens=16384,
            timeout=self.design_fix_timeout,
        )
        result = self._parse_json_response(response, fallback=None)
        if result and "floors" in result:
            return result
        return {"error": "Failed to fix design"}

    def modify_design(self, existing_plan: dict, user_instruction: str) -> dict:
        """Modify an existing design based on user instructions.
        Keeps unchanged parts intact, only adds/removes/resizes what the user asks.
        Returns the full updated plan JSON.
        """
        plan_json = json.dumps(existing_plan, indent=2)
        design_type = existing_plan.get("design_type", "building")
        clearance = existing_plan.get("clearance", existing_plan.get("wall_thickness", 150))

        from core.design_generator import DESIGN_TYPES
        dtype_cfg = DESIGN_TYPES.get(design_type, DESIGN_TYPES["building"])

        prompt = f"""You are an expert CAD layout modifier. The user has an EXISTING design already drawn in AutoCAD and wants to MODIFY it.

===== EXISTING DESIGN (JSON) =====
{plan_json}

===== USER'S MODIFICATION REQUEST =====
"{user_instruction}"

===== INSTRUCTIONS =====
1. KEEP all existing entities that the user did NOT ask to change. Do NOT remove or rename them unless the user explicitly asked.
2. APPLY the user's requested changes:
   - ADD new entities: pick coordinates that don't overlap with existing ones. Use {clearance}mm clearance.
   - REMOVE entities: only if the user explicitly asks to remove/delete something.
   - RESIZE entities: adjust width/height as requested. Shift neighbors if needed to prevent overlaps.
   - MOVE entities: change x/y as requested. Ensure no overlaps after moving.
   - RENAME entities: only if user asks.
3. If adding entities makes the layout exceed total_width or total_depth, EXPAND total_width/total_depth to fit.
4. After modifications, verify NO overlaps exist between any pair of entities on the same floor.
   - For each pair A, B: if A.x < B.x+B.width AND B.x < A.x+A.width AND A.y < B.y+B.height AND B.y < A.y+A.height → OVERLAP! Fix it.
5. All entities must fit: entity.x + entity.width <= total_width, entity.y + entity.height <= total_depth.
6. Update doors/windows: add doors for new entities, keep existing doors for unchanged entities. Remove doors for deleted entities.
7. Keep design_type as "{design_type}".

Output the COMPLETE modified plan JSON (all floors, all entities — both unchanged and changed).
Output ONLY valid JSON. No markdown, no explanation."""

        response = self._generate(
            prompt,
            system=f"You are a precise {dtype_cfg['label']} layout modifier for AutoCAD. Modify the existing design precisely as requested. Keep everything the user didn't ask to change. Take your time and verify all coordinates. Output ONLY valid JSON.",
            temperature=0.1,
            max_tokens=16384,
            timeout=self.design_modification_timeout,
        )
        result = self._parse_json_response(response, fallback=None)
        if result and "floors" in result:
            return result
        return {"error": "Failed to modify design: " + (response[:500] if response else "no response")}

    # ------------------------------------------------------------------
    # Chat
    # ------------------------------------------------------------------

    def chat(self, user_message: str) -> str:
        """General-purpose chat for CAD questions."""
        self.conversation_history.append({"role": "user", "content": user_message})

        if self._use_nvidia:
            # Build full message list for multi-turn chat
            system_msg = {"role": "system", "content": "You are CADX, an AI assistant for AutoCAD. Help with CAD design, building codes, and drawing analysis. Be concise and practical."}
            messages = [system_msg] + self.conversation_history[-10:]
            response = self.nvidia.chat(messages, temperature=0.5)
        else:
            context = ""
            if len(self.conversation_history) > 1:
                recent = self.conversation_history[-6:-1]
                context = "\n".join(
                    f"{'User' if m['role']=='user' else 'CADX'}: {m['content'][:200]}"
                    for m in recent
                )
            prompt = PROMPT_CHAT.format(context=context, user_message=user_message)
            response = self.ollama.generate(prompt, temperature=0.5)

        response = re.sub(r"<think>.*?</think>", "", response, flags=re.DOTALL).strip()
        self.conversation_history.append({"role": "assistant", "content": response})
        return response

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _parse_json_response(self, text: str, fallback=None):
        """Extract JSON from LLM response (handles markdown code blocks)."""
        # Remove thinking tags from deepseek-r1
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()

        # Try to find JSON in code blocks
        json_match = re.search(r"```(?:json)?\s*\n?(.*?)```", text, re.DOTALL)
        if json_match:
            text = json_match.group(1).strip()

        # Try direct parse
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # Try to find JSON array or object
        for pattern in [r"\[.*\]", r"\{.*\}"]:
            match = re.search(pattern, text, re.DOTALL)
            if match:
                try:
                    return json.loads(match.group())
                except json.JSONDecodeError:
                    continue

        return fallback
