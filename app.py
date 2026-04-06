"""
CADX FastAPI Backend — Orchestrates AutoCAD bridge, DXF analysis, LLM agent, and design generation.
Run: uvicorn app:app --reload --port 8000
"""

import copy
import math
import os
import tempfile
import threading
import time
import traceback

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from core.autocad_bridge import AutoCADBridge
from core.dxf_analyzer import DXFAnalyzer
from core.live_analyzer import LiveAnalyzer
from core.llm_agent import LLMAgent
from core.design_generator import DesignGenerator
from core.report_generator import generate_html_report
from core.rules import load_rules

# ------------------------------------------------------------------
# App init
# ------------------------------------------------------------------

BACKEND_API_VERSION = "2026-04-03.3"

app = FastAPI(title="CADX", description="AI-Driven CAD Validation Agent", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def local_reliability_headers(request, call_next):
    """Favor reliable local-loopback behavior over keep-alive connection reuse."""
    response = await call_next(request)
    response.headers["Connection"] = "close"
    response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, exc: Exception):
    """Return JSON for unexpected failures so embedded UIs never see raw HTML 500 pages."""
    traceback.print_exc()
    return JSONResponse(
        status_code=500,
        content={"detail": f"Internal server error: {exc}"},
    )

# Serve static files (panel HTML, etc.)
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
os.makedirs(STATIC_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# Singletons
bridge = AutoCADBridge()
llm = LLMAgent()
generator = DesignGenerator(bridge, llm)

RULES_DIR = os.path.join(os.path.dirname(__file__), "rules")
REPORTS_DIR = os.path.join(os.path.dirname(__file__), "reports")
TEMP_DIR = tempfile.mkdtemp(prefix="cadx_")

# State
_last_issues: list[dict] = []
_last_summary: dict = {}
_last_context: dict = {}
_last_plan: dict = {}
_last_plan_updated_at: float = 0.0
_progress_steps: list[dict] = []       # live task tracker
_progress_lock = threading.Lock()


def _emit_progress(step_id: str, label: str, status: str = "active", detail: str = ""):
    """Push a progress event for the live task tracker.
    status: 'pending' | 'active' | 'done' | 'error' | 'skipped'
    """
    with _progress_lock:
        # Update existing step or append new one
        for s in _progress_steps:
            if s["id"] == step_id:
                s["status"] = status
                s["label"] = label
                if detail:
                    s["detail"] = detail
                s["ts"] = time.time()
                return
        _progress_steps.append({
            "id": step_id,
            "label": label,
            "status": status,
            "detail": detail,
            "ts": time.time(),
        })


# ------------------------------------------------------------------
# Models
# ------------------------------------------------------------------

class ValidateRequest(BaseModel):
    dxf_path: str | None = None  # if None, export from AutoCAD
    rules_file: str = "residential.json"

class FixRequest(BaseModel):
    issue_id: int

class ChatRequest(BaseModel):
    message: str

class DesignRequest(BaseModel):
    prompt: str

class ModifyRequest(BaseModel):
    instruction: str

class SelectOptionRequest(BaseModel):
    option_id: str


def _apply_selected_option(plan: dict, option_id: str) -> dict:
    """Return a copy of the stored plan with a different generated option selected."""
    alternatives = plan.get("alternative_plans", [])
    generated_options = plan.get("generated_options", [])
    if not alternatives or not generated_options:
        raise HTTPException(400, "No generated design options are available for the current plan.")

    selected_plan = None
    for alternative in alternatives:
        if alternative.get("option_id") == option_id:
            selected_plan = copy.deepcopy(alternative.get("plan", {}))
            break
    if not selected_plan:
        raise HTTPException(404, f"Design option not found: {option_id}")

    selected_summary = None
    refreshed_options = copy.deepcopy(generated_options)
    for option in refreshed_options:
        option["selected"] = option.get("option_id") == option_id
        if option["selected"]:
            selected_summary = copy.deepcopy(option)
    if not selected_summary:
        raise HTTPException(404, f"Design option summary not found: {option_id}")

    refreshed_alternatives = copy.deepcopy(alternatives)
    for alternative in refreshed_alternatives:
        alternative["selected"] = alternative.get("option_id") == option_id

    selected_plan["generated_options"] = refreshed_options
    selected_plan["alternative_plans"] = refreshed_alternatives
    selected_plan["selected_option"] = selected_summary

    constraint_engine = copy.deepcopy(plan.get("constraint_engine", {}))
    if constraint_engine:
        constraint_engine["selected_option_id"] = option_id
        selected_plan["constraint_engine"] = constraint_engine

    return selected_plan


def _store_last_plan(plan: dict):
    global _last_plan, _last_plan_updated_at
    _last_plan = plan
    _last_plan_updated_at = time.time()


def _json_safe(value):
    """Convert nested data to JSON-safe primitives for API responses."""
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def _client_plan(plan: dict | None) -> dict | None:
    """Trim server-only metadata before sending plans to client UIs."""
    if not plan:
        return None
    client_plan = copy.deepcopy(plan)
    client_plan.pop("alternative_plans", None)
    return _json_safe(client_plan)


def _semantic_snapshot(plan: dict) -> dict:
    """Return compact conceptual validation data for sidebar UIs."""
    validation_summary = copy.deepcopy(plan.get("validation_summary", {}))
    conceptual = validation_summary.get("conceptual", {})
    preflight = copy.deepcopy(plan.get("conceptual_preflight", {}))
    return _json_safe({
        "preflight": {
            "passed": preflight.get("passed", 0),
            "failed": preflight.get("failed", 0),
            "total_checks": preflight.get("total_checks", 0),
            "checks": preflight.get("checks", []),
            "actions": preflight.get("actions", []),
        },
        "validation": {
            "score": validation_summary.get("score", 0),
            "all_pass": validation_summary.get("all_pass", False),
            "warning_count": validation_summary.get("warning_count", 0),
            "conceptual": {
                "passed": conceptual.get("passed", 0),
                "failed": conceptual.get("failed", 0),
                "total_checks": conceptual.get("total_checks", 0),
                "failed_checks": conceptual.get("failed_checks", []),
                "checks": conceptual.get("checks", []),
            },
        },
    })


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------

@app.get("/")
async def root():
    return {"name": "CADX", "version": "1.0.0", "status": "running"}


@app.get("/health")
async def health():
    """Lightweight process heartbeat for plugin/browser readiness checks."""
    return {"status": "ok", "api_version": BACKEND_API_VERSION}


@app.get("/status")
async def status():
    """Check system status: AutoCAD connection, Ollama, etc."""
    # IMPORTANT: Do NOT access any COM object (bridge.doc, bridge.acad) here.
    # This runs on the async event loop thread. Touching COM objects created
    # in the threadpool thread corrupts the STA apartment and kills drawing.
    # Use only plain Python cached fields.
    llm_status = llm.check_status()
    return {
        "autocad_connected": bridge._connected,
        "autocad_drawing": bridge._drawing_name,
        "llm": llm_status,
    }


@app.post("/validate")
def validate(req: ValidateRequest):
    """Run validation on current AutoCAD drawing.
    
    Default: LIVE mode — reads entities directly from AutoCAD via COM.
    Fallback: DXF mode — if dxf_path is provided, uses file-based analysis.
    """
    global _last_issues, _last_summary, _last_context
    with _progress_lock:
        _progress_steps.clear()

    try:
        rules_path = os.path.join(RULES_DIR, req.rules_file)

        if req.dxf_path:
            _emit_progress("connect", "Loading DXF file", "active")
            dxf_path = req.dxf_path
            if not os.path.isfile(dxf_path):
                _emit_progress("connect", "DXF file not found", "error")
                raise HTTPException(404, f"DXF file not found: {dxf_path}")
            analyzer = DXFAnalyzer(dxf_path, rules_path)
            _emit_progress("connect", "DXF file loaded", "done")

            _emit_progress("read", "Reading drawing entities", "active")
            issues = analyzer.validate()
            summary = analyzer.get_summary()
            context = analyzer.get_drawing_context()
            _emit_progress("read", f"Read {len(issues)} entities", "done")
        else:
            _emit_progress("connect", "Connecting to AutoCAD", "active")
            if not bridge.connect():
                _emit_progress("connect", "Cannot connect to AutoCAD", "error")
                raise HTTPException(500, "Cannot connect to AutoCAD")
            _emit_progress("connect", f"Connected to {bridge._drawing_name or 'AutoCAD'}", "done")

            _emit_progress("read", "Reading drawing entities via COM", "active")
            live = LiveAnalyzer(bridge, rules_path)
            _emit_progress("read", "Entities loaded from AutoCAD", "done")

            _emit_progress("validate", "Running validation rules", "active")
            issues = live.validate()
            summary = live.get_summary()
            context = live.get_drawing_context()

            crit = summary.get("critical", 0)
            warn = summary.get("warning", 0)
            info_count = summary.get("info", 0)
            _emit_progress("validate", f"Found {len(issues)} issues ({crit} critical, {warn} warnings, {info_count} info)", "done",
                           f"Status: {summary.get('status', 'UNKNOWN')}")

            _last_issues = live.get_issues_as_dicts()
            _last_summary = summary
            _last_context = context

            # Highlight issues in AutoCAD
            _emit_progress("highlight", f"Highlighting {len(issues)} issues in AutoCAD", "active")
            try:
                bridge.clear_validation_layer()
                for issue in issues:
                    bridge.highlight_issue(
                        issue.location_x, issue.location_y,
                        issue.message, issue.severity
                    )
                bridge.regen()
                _emit_progress("highlight", f"Highlighted {len(issues)} issues in drawing", "done")
            except Exception as highlight_err:
                print(f"[CADX] AutoCAD highlighting skipped: {highlight_err}")
                _emit_progress("highlight", "Highlighting skipped (AutoCAD busy)", "skipped")

            _emit_progress("complete", "Validation complete", "done")
            return {"summary": summary, "issues": _last_issues}

        # DXF path branch
        _emit_progress("validate", "Running validation rules", "active")
        _last_issues = analyzer.get_issues_as_dicts()
        _last_summary = summary
        _last_context = context
        _emit_progress("validate", f"Found {len(issues)} issues", "done")

        _emit_progress("highlight", "Highlighting issues in AutoCAD", "active")
        try:
            if bridge.connect():
                bridge.clear_validation_layer()
                for issue in issues:
                    bridge.highlight_issue(
                        issue.location_x, issue.location_y,
                        issue.message, issue.severity
                    )
                bridge.regen()
                _emit_progress("highlight", f"Highlighted {len(issues)} issues", "done")
            else:
                _emit_progress("highlight", "AutoCAD not connected — skipped", "skipped")
        except Exception as highlight_err:
            print(f"[CADX] AutoCAD highlighting skipped: {highlight_err}")
            _emit_progress("highlight", "Highlighting skipped", "skipped")

        _emit_progress("complete", "Validation complete", "done")
        return {"summary": summary, "issues": _last_issues}

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        _emit_progress("error", f"Validation failed: {e}", "error")
        raise HTTPException(500, f"Validation failed: {e}")


@app.get("/issues")
async def get_issues():
    """Return the last validation results."""
    return {"summary": _last_summary, "issues": _last_issues}


@app.post("/analyze")
def analyze_with_ai():
    """Send validation issues to LLM for deeper analysis."""
    if not _last_issues:
        raise HTTPException(400, "No validation results. Run /validate first.")
    with _progress_lock:
        _progress_steps.clear()

    _emit_progress("load", f"Loaded {len(_last_issues)} issues for analysis", "done")
    _emit_progress("analyze", "AI analyzing validation results", "active", f"Sending {len(_last_issues)} issues to Kimi-K2")
    analysis = llm.analyze_issues(_last_issues, _last_context)
    _emit_progress("analyze", "AI analysis complete", "done")
    _emit_progress("complete", "Analysis complete", "done")
    return {"analysis": analysis}


@app.post("/fix")
def fix_issue(req: FixRequest):
    """Generate and optionally apply a fix for a specific issue."""
    issue = next((i for i in _last_issues if i["id"] == req.issue_id), None)
    if not issue:
        raise HTTPException(404, f"Issue #{req.issue_id} not found")
    with _progress_lock:
        _progress_steps.clear()

    _emit_progress("analyze", f"Generating fix for issue #{req.issue_id}", "active", issue.get("message", "")[:80])
    fix = llm.suggest_fix(issue)
    _emit_progress("analyze", "Fix generated by AI", "done")

    # Apply commands to AutoCAD if bridge is connected
    commands = fix.get("commands", [])
    applied = False
    if commands and bridge.doc:
        _emit_progress("apply", f"Applying {len(commands)} commands to AutoCAD", "active")
        try:
            bridge.send_commands(commands)
            applied = True
            _emit_progress("apply", f"Applied {len(commands)} commands", "done")
        except Exception as e:
            fix["apply_error"] = str(e)
            _emit_progress("apply", f"Apply failed: {e}", "error")
    else:
        _emit_progress("apply", "No commands to apply", "skipped")

    _emit_progress("complete", "Fix complete" if applied else "Fix generated (not applied)", "done")
    return {"issue_id": req.issue_id, "fix": fix, "applied": applied}


@app.post("/fix-all")
def fix_all():
    """Attempt to fix all issues."""
    if not _last_issues:
        raise HTTPException(400, "No validation results. Run /validate first.")
    with _progress_lock:
        _progress_steps.clear()

    fixable = [i for i in _last_issues if i["severity"] != "INFO"]
    skipped = len(_last_issues) - len(fixable)
    _emit_progress("scan", f"Found {len(fixable)} fixable issues ({skipped} info skipped)", "done")

    results = []
    for idx, issue in enumerate(fixable):
        step_id = f"fix_{idx}"
        _emit_progress(step_id, f"Fixing #{issue['id']}: {issue.get('check', 'issue')[:40]}", "active",
                       issue.get("message", "")[:60])
        fix = llm.suggest_fix(issue)
        commands = fix.get("commands", [])
        applied = False
        if commands and bridge.doc:
            try:
                bridge.send_commands(commands)
                applied = True
            except Exception:
                pass
        results.append({"issue_id": issue["id"], "fix": fix, "applied": applied})
        status = "done" if applied else "error"
        label = f"Fixed #{issue['id']}" if applied else f"Could not fix #{issue['id']}"
        _emit_progress(step_id, label, status)

    applied_count = sum(1 for r in results if r["applied"])
    _emit_progress("complete", f"Fix all complete: {applied_count}/{len(results)} applied", "done")
    return {"fixed": results}


@app.post("/chat")
def chat(req: ChatRequest):
    """General-purpose AI chat for CAD questions."""
    response = llm.chat(req.message)
    return {"response": response}


@app.post("/clear-plan")
async def clear_plan():
    """Clear the stored plan and LLM conversation history (New Chat)."""
    global _last_plan, _last_plan_updated_at
    _last_plan = {}
    _last_plan_updated_at = 0.0
    llm.conversation_history.clear()
    return {"status": "cleared"}


@app.get("/progress")
async def get_progress():
    """Return current progress steps for the live task tracker."""
    with _progress_lock:
        return {"steps": list(_progress_steps)}


@app.post("/progress/clear")
async def clear_progress():
    """Clear progress steps."""
    with _progress_lock:
        _progress_steps.clear()
    return {"status": "cleared"}


@app.post("/design")
def generate_design(req: DesignRequest):
    """Generate a design from a natural language prompt."""
    global _last_plan
    with _progress_lock:
        _progress_steps.clear()
    if not bridge.connect():
        raise HTTPException(500, "Cannot connect to AutoCAD")

    try:
        plan = generator.generate_from_prompt(req.prompt, progress_fn=_emit_progress)
        _store_last_plan(plan)
        _emit_progress("complete", "Design complete", "done")
        return {"status": "success", "plan": _client_plan(plan), "updated_at": _last_plan_updated_at}
    except Exception as e:
        traceback.print_exc()
        _emit_progress("error", f"Failed: {e}", "error")
        raise HTTPException(500, f"Design generation failed: {e}")


@app.post("/modify")
def modify_design(req: ModifyRequest):
    """Modify the last generated design based on user instruction."""
    global _last_plan
    with _progress_lock:
        _progress_steps.clear()
    if not bridge.connect():
        raise HTTPException(500, "Cannot connect to AutoCAD")
    if not _last_plan:
        raise HTTPException(400, "No existing design to modify. Generate a design first.")

    try:
        plan = generator.modify_from_prompt(_last_plan, req.instruction, progress_fn=_emit_progress)
        _store_last_plan(plan)
        _emit_progress("complete", "Modification complete", "done")
        return {"status": "success", "plan": _client_plan(plan), "updated_at": _last_plan_updated_at}
    except Exception as e:
        traceback.print_exc()
        _emit_progress("error", f"Failed: {e}", "error")
        raise HTTPException(500, f"Design modification failed: {e}")


@app.post("/select-option")
def select_design_option(req: SelectOptionRequest):
    """Apply one of the generated design alternatives and redraw it in AutoCAD."""
    global _last_plan
    with _progress_lock:
        _progress_steps.clear()
    if not bridge.connect():
        raise HTTPException(500, "Cannot connect to AutoCAD")
    if not _last_plan:
        raise HTTPException(400, "No existing design to update. Generate a design first.")

    try:
        selected_plan = _apply_selected_option(_last_plan, req.option_id)
        selected_label = selected_plan.get("selected_option", {}).get("label", req.option_id)

        _emit_progress("select", f"Selecting option: {selected_label}", "done")

        _emit_progress("clear", "Clearing old design layers", "active")
        try:
            bridge.clear_design_layers()
        except Exception as clear_err:
            print(f"[CADX] Could not clear old design: {clear_err}")
        _emit_progress("clear", "Clearing old design layers", "done")

        _emit_progress("draw", "Drawing selected option to AutoCAD", "active")
        generator.draw_plan(selected_plan)
        _emit_progress("draw", "Drawing selected option to AutoCAD", "done")

        _store_last_plan(selected_plan)
        _emit_progress("complete", f"Applied option: {selected_label}", "done")
        return {"status": "success", "plan": _client_plan(selected_plan), "updated_at": _last_plan_updated_at}
    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        _emit_progress("error", f"Failed: {e}", "error")
        raise HTTPException(500, f"Design option selection failed: {e}")


@app.get("/last-plan")
async def get_last_plan():
    """Return the last generated/modified design plan."""
    if not _last_plan:
        return {"plan": None, "updated_at": 0.0}
    return {"plan": _client_plan(_last_plan), "updated_at": _last_plan_updated_at}


@app.get("/plan-summary")
async def plan_summary():
    """Return a compact summary of the current design for the UI."""
    if not _last_plan:
        return {"summary": None}
    plan = _last_plan
    floors = plan.get("floors", [])
    rooms = []
    for f in floors:
        for r in f.get("rooms", []):
            rooms.append({
                "name": r["name"],
                "floor": f.get("floor_number", 0),
                "width": r["width"],
                "height": r["height"],
                "area_sqm": round(r["width"] * r["height"] / 1_000_000, 1),
            })
    return {
        "summary": {
            "project_name": plan.get("project_name", "Untitled"),
            "design_type": plan.get("design_type", "custom"),
            "total_width": plan.get("total_width", 0),
            "total_depth": plan.get("total_depth", 0),
            "floor_count": len(floors),
            "room_count": len(rooms),
            "door_count": sum(len(f.get("doors", [])) for f in floors),
            "window_count": sum(len(f.get("windows", [])) for f in floors),
            "selected_option": _json_safe(plan.get("selected_option")),
            "option_count": len(plan.get("generated_options", [])),
            "generated_options": _json_safe(plan.get("generated_options", [])),
            "semantic_summary": _semantic_snapshot(plan),
            "rooms": rooms,
        },
        "updated_at": _last_plan_updated_at,
    }


@app.post("/export-dxf")
def export_dxf():
    """Export current AutoCAD drawing as DXF file."""
    if not bridge.connect():
        raise HTTPException(500, "Cannot connect to AutoCAD")
    try:
        dxf_path = bridge.export_dxf_copy(TEMP_DIR)
        if os.path.isfile(dxf_path):
            return FileResponse(dxf_path, media_type="application/dxf",
                                filename=os.path.basename(dxf_path))
        raise HTTPException(500, "DXF export completed but file not found")
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"DXF export failed: {e}")


@app.get("/report")
async def generate_report():
    """Generate and return an HTML validation report."""
    if not _last_summary:
        raise HTTPException(400, "No validation results. Run /validate first.")

    # Skip AI analysis in report generation for speed — use /analyze separately
    filepath = generate_html_report(
        _last_summary, _last_issues, _last_context,
        ai_analysis=None,
        output_dir=REPORTS_DIR,
    )
    return FileResponse(filepath, media_type="text/html", filename=os.path.basename(filepath))


@app.get("/report/view")
async def view_report():
    """View the latest report in browser."""
    reports = sorted(
        [f for f in os.listdir(REPORTS_DIR) if f.endswith(".html")],
        reverse=True,
    ) if os.path.isdir(REPORTS_DIR) else []

    if not reports:
        raise HTTPException(404, "No reports generated yet")

    filepath = os.path.join(REPORTS_DIR, reports[0])
    with open(filepath, "r", encoding="utf-8") as f:
        content = f.read()
    return HTMLResponse(content)


@app.get("/panel")
async def panel():
    """Serve the CADX AI sidebar panel (for AutoCAD palette or browser)."""
    panel_path = os.path.join(STATIC_DIR, "panel.html")
    if not os.path.isfile(panel_path):
        raise HTTPException(404, "Panel HTML not found")
    with open(panel_path, "r", encoding="utf-8") as f:
        content = f.read()
    # X-UA-Compatible header forces IE11 edge mode in the WinForms WebBrowser
    # control embedded in AutoCAD's PaletteSet
    return HTMLResponse(content, headers={"X-UA-Compatible": "IE=edge"})


# ------------------------------------------------------------------
# Run
# ------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="0.0.0.0", port=8001, reload=True)
