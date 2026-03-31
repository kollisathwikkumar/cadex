"""
CADX FastAPI Backend — Orchestrates AutoCAD bridge, DXF analysis, LLM agent, and design generation.
Run: uvicorn app:app --reload --port 8000
"""

import os
import tempfile
import traceback

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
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

app = FastAPI(title="CADX", description="AI-Driven CAD Validation Agent", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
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


# ------------------------------------------------------------------
# Endpoints
# ------------------------------------------------------------------

@app.get("/")
async def root():
    return {"name": "CADX", "version": "1.0.0", "status": "running"}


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
async def validate(req: ValidateRequest):
    """Run validation on current AutoCAD drawing.
    
    Default: LIVE mode — reads entities directly from AutoCAD via COM.
    Fallback: DXF mode — if dxf_path is provided, uses file-based analysis.
    """
    global _last_issues, _last_summary, _last_context

    try:
        rules_path = os.path.join(RULES_DIR, req.rules_file)

        if req.dxf_path:
            # DXF file mode (fallback)
            dxf_path = req.dxf_path
            if not os.path.isfile(dxf_path):
                raise HTTPException(404, f"DXF file not found: {dxf_path}")
            analyzer = DXFAnalyzer(dxf_path, rules_path)
            issues = analyzer.validate()
            summary = analyzer.get_summary()
            context = analyzer.get_drawing_context()
        else:
            # LIVE mode — read directly from AutoCAD COM
            if not bridge.connect():
                raise HTTPException(500, "Cannot connect to AutoCAD")
            live = LiveAnalyzer(bridge, rules_path)
            issues = live.validate()
            summary = live.get_summary()
            context = live.get_drawing_context()

            _last_issues = live.get_issues_as_dicts()
            _last_summary = summary
            _last_context = context

            # Highlight issues in AutoCAD
            try:
                bridge.clear_validation_layer()
                for issue in issues:
                    bridge.highlight_issue(
                        issue.location_x, issue.location_y,
                        issue.message, issue.severity
                    )
                bridge.regen()
            except Exception as highlight_err:
                print(f"[CADX] AutoCAD highlighting skipped: {highlight_err}")

            return {"summary": summary, "issues": _last_issues}

        # DXF path branch
        _last_issues = analyzer.get_issues_as_dicts()
        _last_summary = summary
        _last_context = context

        try:
            if bridge.connect():
                bridge.clear_validation_layer()
                for issue in issues:
                    bridge.highlight_issue(
                        issue.location_x, issue.location_y,
                        issue.message, issue.severity
                    )
                bridge.regen()
        except Exception as highlight_err:
            print(f"[CADX] AutoCAD highlighting skipped: {highlight_err}")

        return {"summary": summary, "issues": _last_issues}

    except HTTPException:
        raise
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Validation failed: {e}")


@app.get("/issues")
async def get_issues():
    """Return the last validation results."""
    return {"summary": _last_summary, "issues": _last_issues}


@app.post("/analyze")
async def analyze_with_ai():
    """Send validation issues to LLM for deeper analysis."""
    if not _last_issues:
        raise HTTPException(400, "No validation results. Run /validate first.")

    analysis = llm.analyze_issues(_last_issues, _last_context)
    return {"analysis": analysis}


@app.post("/fix")
async def fix_issue(req: FixRequest):
    """Generate and optionally apply a fix for a specific issue."""
    issue = next((i for i in _last_issues if i["id"] == req.issue_id), None)
    if not issue:
        raise HTTPException(404, f"Issue #{req.issue_id} not found")

    fix = llm.suggest_fix(issue)

    # Apply commands to AutoCAD if bridge is connected
    commands = fix.get("commands", [])
    applied = False
    if commands and bridge.doc:
        try:
            bridge.send_commands(commands)
            applied = True
        except Exception as e:
            fix["apply_error"] = str(e)

    return {"issue_id": req.issue_id, "fix": fix, "applied": applied}


@app.post("/fix-all")
async def fix_all():
    """Attempt to fix all issues."""
    if not _last_issues:
        raise HTTPException(400, "No validation results. Run /validate first.")

    results = []
    for issue in _last_issues:
        if issue["severity"] != "INFO":  # skip info-level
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

    return {"fixed": results}


@app.post("/chat")
async def chat(req: ChatRequest):
    """General-purpose AI chat for CAD questions."""
    response = llm.chat(req.message)
    return {"response": response}


@app.post("/clear-plan")
async def clear_plan():
    """Clear the stored plan and LLM conversation history (New Chat)."""
    global _last_plan
    _last_plan = {}
    llm.conversation_history.clear()
    return {"status": "cleared"}


@app.post("/design")
def generate_design(req: DesignRequest):
    """Generate a design from a natural language prompt."""
    global _last_plan
    if not bridge.connect():
        raise HTTPException(500, "Cannot connect to AutoCAD")

    try:
        plan = generator.generate_from_prompt(req.prompt)
        _last_plan = plan
        return {"status": "success", "plan": plan}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Design generation failed: {e}")


@app.post("/modify")
def modify_design(req: ModifyRequest):
    """Modify the last generated design based on user instruction."""
    global _last_plan
    if not bridge.connect():
        raise HTTPException(500, "Cannot connect to AutoCAD")
    if not _last_plan:
        raise HTTPException(400, "No existing design to modify. Generate a design first.")

    try:
        plan = generator.modify_from_prompt(_last_plan, req.instruction)
        _last_plan = plan
        return {"status": "success", "plan": plan}
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"Design modification failed: {e}")


@app.get("/last-plan")
async def get_last_plan():
    """Return the last generated/modified design plan."""
    if not _last_plan:
        return {"plan": None}
    return {"plan": _last_plan}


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
