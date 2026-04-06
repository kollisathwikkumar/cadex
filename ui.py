"""
CADX Streamlit UI — Chat interface + validation dashboard.
Run: streamlit run ui.py
"""

import json
import time
import requests
import streamlit as st

API_BASE = "http://localhost:8001"

# ------------------------------------------------------------------
# Page config
# ------------------------------------------------------------------

st.set_page_config(
    page_title="CADX — AI CAD Validator",
    page_icon="🏗️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Custom CSS
st.markdown("""
<style>
    .stApp { background-color: #0d1117; }
    .block-container { padding-top: 1rem; }
    .severity-critical { color: #e74c3c; font-weight: bold; }
    .severity-warning { color: #f39c12; font-weight: bold; }
    .severity-info { color: #3498db; font-weight: bold; }
    .issue-card {
        background: #161b22;
        border: 1px solid #30363d;
        border-radius: 8px;
        padding: 12px;
        margin-bottom: 8px;
    }
    .status-badge {
        display: inline-block;
        padding: 4px 12px;
        border-radius: 12px;
        color: white;
        font-weight: bold;
        font-size: 14px;
    }
    .metric-card {
        background: #161b22;
        border: 1px solid #30363d;
        border-radius: 8px;
        padding: 16px;
        text-align: center;
    }
</style>
""", unsafe_allow_html=True)


# ------------------------------------------------------------------
# Session state init
# ------------------------------------------------------------------

if "messages" not in st.session_state:
    st.session_state.messages = []
if "issues" not in st.session_state:
    st.session_state.issues = []
if "summary" not in st.session_state:
    st.session_state.summary = {}
if "system_status" not in st.session_state:
    st.session_state.system_status = {}
if "current_plan" not in st.session_state:
    st.session_state.current_plan = {}


# ------------------------------------------------------------------
# API helpers
# ------------------------------------------------------------------

def api_get(endpoint: str):
    try:
        r = requests.get(f"{API_BASE}{endpoint}", timeout=30)
        return r.json() if r.status_code == 200 else {"error": r.text}
    except requests.exceptions.ConnectionError:
        return {"error": "Cannot connect to CADX backend. Is the server running?"}
    except Exception as e:
        return {"error": str(e)}


def api_post(endpoint: str, data: dict = None):
    try:
        r = requests.post(f"{API_BASE}{endpoint}", json=data or {}, timeout=120)
        return r.json() if r.status_code == 200 else {"error": r.text}
    except requests.exceptions.ConnectionError:
        return {"error": "Cannot connect to CADX backend. Is the server running?"}
    except Exception as e:
        return {"error": str(e)}


def option_label(option: dict) -> str:
    label = option.get("label", option.get("option_id", "option"))
    score = option.get("composite_score", 0)
    conceptual = option.get("validation", {}).get("conceptual", {})
    tags = []
    if option.get("selected"):
        tags.append("selected")
    if option.get("pareto_optimal"):
        tags.append("pareto")
    if conceptual.get("total_checks"):
        failed = conceptual.get("failed", 0)
        if failed:
            tags.append(f"{failed} semantic fail")
        else:
            tags.append(f"semantic {conceptual.get('passed', 0)}/{conceptual.get('total_checks', 0)}")
    suffix = f" [{' / '.join(tags)}]" if tags else ""
    return f"{label} - score {score:.0f}{suffix}"


def semantic_summary(source: dict) -> dict:
    if not source:
        return {"preflight": {}, "validation": {"conceptual": {}}}
    if source.get("semantic_summary"):
        return source["semantic_summary"]

    validation_summary = source.get("validation_summary", {})
    return {
        "preflight": source.get("conceptual_preflight", {}),
        "validation": {
            "score": validation_summary.get("score", 0),
            "all_pass": validation_summary.get("all_pass", False),
            "warning_count": validation_summary.get("warning_count", 0),
            "conceptual": validation_summary.get("conceptual", {}),
        },
    }


def format_semantic_markdown(source: dict) -> str:
    summary = semantic_summary(source)
    preflight = summary.get("preflight", {})
    validation = summary.get("validation", {})
    conceptual = validation.get("conceptual", {})
    if not preflight.get("total_checks") and not conceptual.get("total_checks"):
        return ""

    lines = [
        f"- Preflight: **{preflight.get('passed', 0)}/{preflight.get('total_checks', 0)}**",
        f"- Conceptual validation: **{conceptual.get('passed', 0)}/{conceptual.get('total_checks', 0)}**",
        f"- Validation score: **{validation.get('score', 0):.0f}**",
    ]

    failed_checks = conceptual.get("failed_checks", [])
    if failed_checks:
        names = ", ".join(
            check.get("name", check.get("id", "semantic rule"))
            for check in failed_checks[:3]
        )
        lines.append(f"- Needs attention: {names}")
    elif conceptual.get("total_checks"):
        lines.append("- Status: semantic validation passed")

    actions = preflight.get("actions", [])
    if actions:
        lines.append(f"- Pre-geometry action: {actions[0]}")

    return "\n".join(lines)


# ------------------------------------------------------------------
# Sidebar
# ------------------------------------------------------------------

with st.sidebar:
    st.image("https://img.icons8.com/fluency/48/engineering.png", width=40)
    st.title("CADX")
    st.caption("AI-Driven CAD Validation Agent")

    st.divider()

    # System Status
    if st.button("🔄 Check System Status", use_container_width=True):
        st.session_state.system_status = api_get("/status")

    status = st.session_state.system_status
    if status:
        if status.get("error"):
            st.error(f"Backend: {status['error']}")
        else:
            autocad = status.get("autocad_connected", False)
            llm_data = status.get("llm", {})
            st.markdown(f"**AutoCAD**: {'✅ Connected' if autocad else '❌ Disconnected'}")
            if autocad:
                st.caption(f"Drawing: {status.get('autocad_drawing', 'N/A')}")
            st.markdown(f"**Ollama**: {'✅ Running' if llm_data.get('ollama_available') else '❌ Offline'}")
            if llm_data.get("models"):
                st.caption(f"Models: {', '.join(llm_data['models'][:5])}")

    st.divider()

    # Rules selection
    rules_file = st.selectbox("Validation Rules", ["residential.json", "general.json"])

    st.divider()

    # Quick actions
    st.subheader("Quick Actions")

    if st.button("🔍 Validate Drawing", use_container_width=True, type="primary"):
        with st.spinner("Validating..."):
            result = api_post("/validate", {"rules_file": rules_file})
            if "error" in result:
                st.error(result["error"])
            else:
                st.session_state.issues = result.get("issues", [])
                st.session_state.summary = result.get("summary", {})
                st.success(f"Found {len(st.session_state.issues)} issues")

    if st.button("🤖 AI Analysis", use_container_width=True):
        with st.spinner("Analyzing with AI..."):
            result = api_post("/analyze")
            if "error" in result:
                st.error(result["error"])
            else:
                st.session_state.ai_analysis = result.get("analysis", [])
                st.success("AI analysis complete")

    if st.button("🔧 Fix All Issues", use_container_width=True):
        with st.spinner("Applying fixes..."):
            result = api_post("/fix-all")
            if "error" in result:
                st.error(result["error"])
            else:
                fixed = result.get("fixed", [])
                applied = sum(1 for f in fixed if f.get("applied"))
                st.success(f"Applied {applied}/{len(fixed)} fixes")

    if st.button("📄 Generate Report", use_container_width=True):
        with st.spinner("Generating report..."):
            try:
                r = requests.get(f"{API_BASE}/report", timeout=60)
                if r.status_code == 200:
                    st.download_button(
                        "⬇️ Download Report",
                        data=r.content,
                        file_name="cadx_report.html",
                        mime="text/html",
                        use_container_width=True,
                    )
                else:
                    st.error("Report generation failed")
            except Exception as e:
                st.error(str(e))


    st.divider()

    st.subheader("Design Options")
    current_plan = st.session_state.current_plan or {}
    generated_options = current_plan.get("generated_options", [])
    if generated_options:
        option_lookup = {option["option_id"]: option for option in generated_options}
        option_ids = list(option_lookup.keys())
        selected_id = current_plan.get("selected_option", {}).get("option_id", option_ids[0])
        if selected_id not in option_ids:
            selected_id = option_ids[0]

        chosen_option_id = st.radio(
            "Available alternatives",
            options=option_ids,
            index=option_ids.index(selected_id),
            format_func=lambda option_id: option_label(option_lookup[option_id]),
            key="sidebar_option_choice",
        )

        chosen_option = option_lookup[chosen_option_id]
        performance = chosen_option.get("performance", {})
        st.caption(
            f"Workflow {performance.get('workflow_score', 0):.0f} • "
            f"Behavior {performance.get('behavior_score', 0):.0f} • "
            f"Cost {performance.get('cost_index', 0):.0f}"
        )
        semantic_text = format_semantic_markdown(current_plan)
        if semantic_text:
            st.markdown("**Semantic checks**")
            st.markdown(semantic_text)

        if st.button("Apply Selected Option", use_container_width=True):
            with st.spinner("Redrawing selected option..."):
                result = api_post("/select-option", {"option_id": chosen_option_id})
                if "error" in result:
                    st.error(result["error"])
                else:
                    plan = result.get("plan", {})
                    st.session_state.current_plan = plan
                    applied = plan.get("selected_option", {}).get("label", chosen_option_id)
                    st.session_state.messages.append({
                        "role": "assistant",
                        "content": f"Applied **{applied}** and redrew it in AutoCAD.",
                    })
                    st.success(f"Applied {applied}")
    else:
        st.caption("Generate a hospital, office, or warehouse design to compare scored alternatives here.")


# ------------------------------------------------------------------
# Main content
# ------------------------------------------------------------------

tab1, tab2, tab3 = st.tabs(["💬 Chat & Design", "📊 Validation Results", "📋 Issue Details"])


# -- Tab 1: Chat & Design --
with tab1:
    st.subheader("AI Assistant")
    st.caption("Ask CAD questions, request designs, or get help with issues.")

    # Chat messages
    for msg in st.session_state.messages:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])

    # Chat input
    if prompt := st.chat_input("Type a message... (e.g., 'design me a 3 floor duplex')"):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        # Detect if it's a design request
        design_keywords = ["design", "draw", "create", "generate", "make", "build"]
        is_design = any(kw in prompt.lower() for kw in design_keywords)

        with st.chat_message("assistant"):
            if is_design:
                with st.spinner("Generating design in AutoCAD..."):
                    result = api_post("/design", {"prompt": prompt})
                    if "error" in result:
                        response = f"❌ {result['error']}"
                    else:
                        plan = result.get("plan", {})
                        floors = plan.get("floors", [])
                        room_count = sum(len(f.get("rooms", [])) for f in floors)
                        selected_option = plan.get("selected_option", {})
                        option_line = ""
                        if selected_option:
                            option_line = (
                                f"- Selected option: {selected_option.get('label', selected_option.get('option_id', 'Selected'))} "
                                f"(score {selected_option.get('composite_score', 0):.0f})\n"
                            )
                        response = (
                            f"✅ Design generated: **{plan.get('project_name', 'Custom Design')}**\n\n"
                            f"- Floors: {len(floors)}\n"
                            f"- Total rooms: {room_count}\n"
                            f"{option_line}"
                            f"- Dimensions: {plan.get('total_width', 0)}mm × {plan.get('total_depth', 0)}mm\n\n"
                            f"The design has been drawn in AutoCAD. Switch to AutoCAD to see it."
                        )
                        semantic_text = format_semantic_markdown(plan)
                        if semantic_text:
                            response += f"\n\n**Semantic checks**\n{semantic_text}"
            else:
                with st.spinner("Thinking..."):
                    result = api_post("/chat", {"message": prompt})
                    response = result.get("response", result.get("error", "No response"))

            st.markdown(response)
            st.session_state.messages.append({"role": "assistant", "content": response})


# -- Tab 2: Validation Results --
with tab2:
    summary = st.session_state.summary

    if not summary:
        st.info("No validation results yet. Click **Validate Drawing** in the sidebar.")
    else:
        # Status badge
        status = summary.get("status", "UNKNOWN")
        color_map = {"FAILED": "red", "REVIEW": "orange", "PASSED": "green"}
        st.markdown(
            f'<span class="status-badge" style="background:{color_map.get(status, "gray")}">'
            f'{status}</span>',
            unsafe_allow_html=True,
        )

        # Metrics row
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Total Issues", summary.get("total_issues", 0))
        col2.metric("Critical", summary.get("critical", 0), delta=None)
        col3.metric("Warning", summary.get("warning", 0), delta=None)
        col4.metric("Info", summary.get("info", 0), delta=None)

        st.divider()

        # Drawing info
        with st.expander("Drawing Information"):
            st.json({
                "file": summary.get("drawing", ""),
                "entity_count": summary.get("entity_count", 0),
                "layers": summary.get("layers_found", []),
                "checks_run": summary.get("checks_run", 0),
            })

        # Issues summary table
        if st.session_state.issues:
            st.subheader("Issues Overview")
            for issue in st.session_state.issues:
                sev = issue.get("severity", "INFO")
                sev_emoji = {"CRITICAL": "🔴", "WARNING": "🟡", "INFO": "🔵"}.get(sev, "⚪")
                with st.expander(f"{sev_emoji} #{issue['id']} — {issue['check']}: {issue['message'][:80]}"):
                    col_a, col_b = st.columns(2)
                    col_a.markdown(f"**Severity:** {sev}")
                    col_a.markdown(f"**Layer:** `{issue.get('entity_layer', 'N/A')}`")
                    col_a.markdown(f"**Location:** ({issue.get('location_x', 0):.0f}, {issue.get('location_y', 0):.0f})")
                    col_b.markdown(f"**Expected:** {issue.get('expected', 'N/A')}")
                    col_b.markdown(f"**Actual:** {issue.get('actual', 'N/A')}")
                    col_b.markdown(f"**Handle:** `{issue.get('entity_handle', 'N/A')}`")
                    st.markdown(f"**Suggested Fix:** {issue.get('suggested_fix', 'N/A')}")

                    # Fix button for this issue
                    if st.button(f"🔧 Fix Issue #{issue['id']}", key=f"fix_{issue['id']}"):
                        with st.spinner("Generating fix..."):
                            result = api_post("/fix", {"issue_id": issue["id"]})
                            if "error" in result:
                                st.error(result["error"])
                            else:
                                fix = result.get("fix", {})
                                st.success(fix.get("explanation", "Fix applied"))
                                if result.get("applied"):
                                    st.info("Commands sent to AutoCAD")
                                if fix.get("commands"):
                                    st.code("\n".join(fix["commands"]), language="text")


# -- Tab 3: Issue Details / JSON view --
with tab3:
    if not st.session_state.issues:
        st.info("No issues to display.")
    else:
        st.subheader("Raw Issue Data")
        st.json(st.session_state.issues)

        if hasattr(st.session_state, "ai_analysis") and st.session_state.ai_analysis:
            st.subheader("AI Analysis")
            st.json(st.session_state.ai_analysis)
