"""
LLM Agent — NVIDIA API integration for design analysis, fix suggestions, and command generation.
Uses qwen/qwen3-coder-480b-a35b-instruct via NVIDIA's cloud API for fast, accurate results.
Falls back to local Ollama if NVIDIA API is unavailable.
"""

import json
import os
import re
import requests
from typing import Optional


# NVIDIA API config
NVIDIA_API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NVIDIA_API_KEY = os.environ.get(
    "NVIDIA_API_KEY",
    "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",
)
NVIDIA_MODEL = "qwen/qwen3-coder-480b-a35b-instruct"

# Ollama fallback config
OLLAMA_BASE = "http://localhost:11434"
OLLAMA_MODEL = "qwen3.5:9b"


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

STEP 2 — SIZE EACH ENTITY (write this down):
- For each entity, decide width and height in mm based on:
  a) Entity standards from skills (if provided — use the "typical" size)
  b) Real-world proportions if no standard exists
  c) The user's specified dimensions if they gave any
- Sum up total area needed. Set total_width and total_depth to fit everything with {clearance}mm gaps.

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
        {{"name": "<entity name>", "x": <int>, "y": <int>, "width": <int>, "height": <int>}}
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
- ALL coordinate values must be integers in millimeters.
- NO markdown fences, NO explanation text — output ONLY the JSON object."""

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
            r = requests.get(f"{self.base_url}/api/tags", timeout=5)
            return r.status_code == 200
        except Exception:
            return False

    def list_models(self) -> list[str]:
        try:
            r = requests.get(f"{self.base_url}/api/tags", timeout=5)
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
        nvidia_ok = self.nvidia.is_available()
        ollama_ok = self.ollama.is_available()
        ollama_models = self.ollama.list_models() if ollama_ok else []
        return {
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

    def _load_design_skills(self, design_type: str = "building") -> str:
        """Load design skills from skills/design_skills.json for the given design type."""
        cache_key = design_type
        if cache_key in LLMAgent._design_skills_cache:
            return LLMAgent._design_skills_cache[cache_key]

        skills_path = os.path.join(os.path.dirname(__file__), "..", "skills", "design_skills.json")
        try:
            with open(skills_path, "r", encoding="utf-8") as f:
                skills = json.load(f)

            parts = []

            # Universal coordinate rules
            parts.append("COORDINATE RULES:\n" + "\n".join(f"- {r}" for r in skills["coordinate_system"]["rules"]))
            if "placement_algorithm" in skills["coordinate_system"]:
                parts.append("\nPLACEMENT ALGORITHM:\n" + "\n".join(f"- {r}" for r in skills["coordinate_system"]["placement_algorithm"]))

            # Domain-specific entity standards
            domain = skills.get("domains", {}).get(design_type, {})
            if domain and "entity_standards" in domain:
                parts.append(f"\nENTITY STANDARDS ({design_type.upper()}):")
                for ename, edata in domain["entity_standards"].items():
                    parts.append(f"  {ename}: min {edata.get('min_width','?')}x{edata.get('min_depth','?')}, typical {edata.get('typical','?')}")
                if "layout_principles" in domain:
                    parts.append(f"\nLAYOUT PRINCIPLES ({design_type.upper()}):\n" + "\n".join(f"- {r}" for r in domain["layout_principles"]))
                if "connection_rules" in domain:
                    parts.append(f"\nOPENING/CONNECTION RULES:\n" + "\n".join(f"- {r}" for r in domain["connection_rules"]))
                # NO example plan — zero layout bias. The LLM decides layout freely.
            elif design_type == "building":
                # Building-specific: load room/door/window standards
                if "room_standards" in skills:
                    parts.append("\nENTITY STANDARDS (BUILDING):")
                    for rname, rdata in skills["room_standards"]["rooms"].items():
                        parts.append(f"  {rname}: min {rdata.get('min_width','?')}x{rdata.get('min_depth','?')}, typical {rdata.get('typical','?')}")
                if "door_standards" in skills:
                    parts.append("\nDOOR RULES:\n" + "\n".join(f"- {r}" for r in skills["door_standards"]["placement_rules"]))
                if "window_standards" in skills:
                    parts.append("\nWINDOW RULES:\n" + "\n".join(f"- {r}" for r in skills["window_standards"]["placement_rules"]))
                if "layout_principles" in skills:
                    parts.append("\nLAYOUT ZONING:\n" + "\n".join(f"- {r}" for r in skills["layout_principles"]["zoning"]))
                    parts.append("\nADJACENCY:\n" + "\n".join(f"- {r}" for r in skills["layout_principles"]["adjacency"]))
                # NO example plan for buildings either.
            else:
                # Custom / unknown type — give the LLM freedom to decide entities
                parts.append(f"\nDESIGN TYPE: {design_type}")
                parts.append("You must determine appropriate entity names, sizes, and layout for this design type.")
                parts.append("Use your expert knowledge of this domain. Name entities appropriately (NOT 'bedroom', 'kitchen' etc. unless it's actually a building).")
                parts.append("Estimate reasonable entity sizes based on real-world dimensions for this type of space.")
                parts.append("Each entity must have: name, x, y, width, height (all in mm).")
                parts.append("Place doors/openings where they make sense. Windows only for enclosed spaces that need them.")

            # Universal validation checklist
            if "validation_checklist" in skills:
                parts.append("\nVALIDATION CHECKLIST:\n" + "\n".join(f"- {r}" for r in skills["validation_checklist"]))

            LLMAgent._design_skills_cache[cache_key] = "\n".join(parts)
        except Exception as e:
            LLMAgent._design_skills_cache[cache_key] = f"(Skills file not found: {e})"
        return LLMAgent._design_skills_cache[cache_key]

    def generate_design(self, user_prompt: str, design_type: str = "building") -> dict:
        """Generate a layout from a natural language description.
        Works for any design type — building, office, hospital, restaurant, gym, or custom.
        Uses low temperature and high token budget for precise, accurate output.
        """
        LLMAgent._design_skills_cache = {}  # bust cache so skills reload
        skills_text = self._load_design_skills(design_type)

        # Resolve design type metadata
        from core.design_generator import DESIGN_TYPES
        dtype_cfg = DESIGN_TYPES.get(design_type, DESIGN_TYPES["building"])
        clearance = dtype_cfg["default_clearance"]
        min_entity_size = dtype_cfg.get("min_entity_size", 1000)

        prompt = PROMPT_GENERATE_DESIGN.format(
            user_prompt=user_prompt,
            design_skills=skills_text,
            design_type=design_type,
            design_type_label=dtype_cfg["label"],
            clearance=clearance,
            min_entity_size=min_entity_size,
        )
        response = self._generate(
            prompt,
            system=(
                f"You are a precise {dtype_cfg['label']} layout generator for AutoCAD. "
                f"You design EXACTLY what the user asks for — nothing more, nothing less. "
                f"Think carefully about dimensions and coordinates. Every number must be correct. "
                f"Take your time — accuracy is more important than speed. "
                f"Verify all coordinates before outputting. Output ONLY valid JSON."
            ),
            temperature=0.15,
            max_tokens=16384,
            timeout=300,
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
            timeout=300,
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
            timeout=300,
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
