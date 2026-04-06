"""
CADX AI Agent — Floating Sidebar Panel for AutoCAD
===================================================
A modern dark-themed panel that floats alongside AutoCAD,
providing AI-powered validation, chat, and design generation.

Run:  python panel.py
(Requires the CADX FastAPI backend running on port 8000)
"""

import threading
import json
import tkinter as tk
from tkinter import scrolledtext, messagebox
import urllib.request
import urllib.error

# ─── Config ───
API_BASE = "http://localhost:8001"
PANEL_WIDTH = 400
PANEL_HEIGHT = 850

# ─── Colors (AutoCAD-dark theme) ───
BG = "#1e1e1e"
BG2 = "#252526"
BG3 = "#2d2d2d"
BG_INPUT = "#3c3c3c"
TEXT = "#cccccc"
TEXT_DIM = "#858585"
TEXT_WHITE = "#ffffff"
ACCENT = "#0078d4"
ACCENT_HOVER = "#1a8cff"
BORDER = "#404040"
RED = "#f14c4c"
YELLOW = "#cca700"
GREEN = "#89d185"
BLUE = "#3794ff"
USER_BG = "#264f78"


def api_call(endpoint, method="GET", body=None):
    """Synchronous HTTP call to the CADX backend."""
    try:
        url = API_BASE + endpoint
        data = json.dumps(body).encode() if body else None
        req = urllib.request.Request(
            url, data=data, method=method,
            headers={"Content-Type": "application/json"} if data else {}
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode()).get("detail", str(e))
        except Exception:
            detail = str(e)
        return {"error": detail}
    except Exception as e:
        return {"error": str(e)}


class CadxPanel(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CADX AI Agent")
        self.configure(bg=BG)
        self.attributes("-topmost", True)
        self.resizable(True, True)

        # Position panel on right side of screen
        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        x = screen_w - PANEL_WIDTH - 20
        y = max(40, (screen_h - PANEL_HEIGHT) // 2)
        self.geometry(f"{PANEL_WIDTH}x{PANEL_HEIGHT}+{x}+{y}")

        # Set icon title
        self.iconname("CADX")

        self._issues = []
        self._current_plan = {}
        self._design_options = []
        self._build_ui()
        self._check_status()
        self._auto_status()

    # ─── UI Construction ───

    def _build_ui(self):
        # Header
        header = tk.Frame(self, bg=BG2, padx=12, pady=10)
        header.pack(fill="x")

        icon_frame = tk.Frame(header, bg=ACCENT, width=28, height=28)
        icon_frame.pack(side="left", padx=(0, 10))
        icon_frame.pack_propagate(False)
        tk.Label(icon_frame, text="⬡", bg=ACCENT, fg="white",
                 font=("Segoe UI", 14)).pack(expand=True)

        title_frame = tk.Frame(header, bg=BG2)
        title_frame.pack(side="left", fill="x")
        tk.Label(title_frame, text="CADX AI Agent", bg=BG2, fg=TEXT_WHITE,
                 font=("Segoe UI", 12, "bold"), anchor="w").pack(fill="x")
        tk.Label(title_frame, text="Design Intelligence", bg=BG2, fg=TEXT_DIM,
                 font=("Segoe UI", 9), anchor="w").pack(fill="x")

        # Status indicators
        status_frame = tk.Frame(header, bg=BG2)
        status_frame.pack(side="right")
        tk.Label(status_frame, text="CAD", bg=BG2, fg=TEXT_DIM,
                 font=("Segoe UI", 8)).grid(row=0, column=0)
        self.dot_acad = tk.Canvas(status_frame, width=10, height=10,
                                   bg=BG2, highlightthickness=0)
        self.dot_acad.grid(row=0, column=1, padx=2)
        self.dot_acad.create_oval(1, 1, 9, 9, fill=TEXT_DIM, outline="", tags="dot")

        tk.Label(status_frame, text="AI", bg=BG2, fg=TEXT_DIM,
                 font=("Segoe UI", 8)).grid(row=0, column=2, padx=(6, 0))
        self.dot_llm = tk.Canvas(status_frame, width=10, height=10,
                                  bg=BG2, highlightthickness=0)
        self.dot_llm.grid(row=0, column=3, padx=2)
        self.dot_llm.create_oval(1, 1, 9, 9, fill=TEXT_DIM, outline="", tags="dot")

        # Separator
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")

        # ─── Quick Actions ───
        actions = tk.Frame(self, bg=BG, padx=8, pady=8)
        actions.pack(fill="x")
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)

        self._make_btn(actions, "🔍 Validate", self._do_validate,
                       primary=True).grid(row=0, column=0, padx=3, pady=3, sticky="ew")
        self._make_btn(actions, "🔧 Fix All", self._do_fix_all
                       ).grid(row=0, column=1, padx=3, pady=3, sticky="ew")
        self._make_btn(actions, "📐 Design", self._do_design_prompt
                       ).grid(row=1, column=0, padx=3, pady=3, sticky="ew")
        self._make_btn(actions, "📄 Report", self._do_report
                       ).grid(row=1, column=1, padx=3, pady=3, sticky="ew")

        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")

        self.option_section = tk.Frame(self, bg=BG, padx=8, pady=8)
        self.option_section.pack(fill="x")
        self.option_title = tk.Label(
            self.option_section,
            text="Constraint-Scored Options",
            bg=BG,
            fg=TEXT_WHITE,
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.option_title.pack(fill="x")
        self.option_hint = tk.Label(
            self.option_section,
            text="Generate a hospital, office, or warehouse plan to compare efficient, robust, and cost options.",
            bg=BG,
            fg=TEXT_DIM,
            font=("Segoe UI", 8),
            justify="left",
            anchor="w",
            wraplength=PANEL_WIDTH - 36,
        )
        self.option_hint.pack(fill="x", pady=(3, 6))
        self.option_buttons = tk.Frame(self.option_section, bg=BG)
        self.option_buttons.pack(fill="x")

        # ─── Validation Summary Bar ───
        self.val_bar = tk.Frame(self, bg=BG2, padx=8, pady=6)
        self.val_crit = tk.Label(self.val_bar, text="", bg=BG2, fg=RED,
                                  font=("Segoe UI", 10, "bold"))
        self.val_crit.pack(side="left", padx=4)
        self.val_warn = tk.Label(self.val_bar, text="", bg=BG2, fg=YELLOW,
                                  font=("Segoe UI", 10, "bold"))
        self.val_warn.pack(side="left", padx=4)
        self.val_info = tk.Label(self.val_bar, text="", bg=BG2, fg=BLUE,
                                  font=("Segoe UI", 10, "bold"))
        self.val_info.pack(side="left", padx=4)
        self.val_status = tk.Label(self.val_bar, text="", bg=BG2,
                                    font=("Segoe UI", 9, "bold"))
        self.val_status.pack(side="right", padx=4)
        # Hidden initially
        self.val_bar_sep = tk.Frame(self, bg=BORDER, height=1)

        # ─── Chat Area ───
        chat_frame = tk.Frame(self, bg=BG)
        chat_frame.pack(fill="both", expand=True, padx=0, pady=0)

        self.chat = scrolledtext.ScrolledText(
            chat_frame, wrap="word", bg=BG, fg=TEXT,
            font=("Segoe UI", 10), relief="flat", borderwidth=0,
            state="disabled", cursor="arrow", padx=12, pady=8,
            insertbackground=TEXT
        )
        self.chat.pack(fill="both", expand=True)

        # Configure text tags for styling
        self.chat.tag_configure("ai_name", foreground=ACCENT, font=("Segoe UI", 10, "bold"))
        self.chat.tag_configure("user_name", foreground="#569cd6", font=("Segoe UI", 10, "bold"))
        self.chat.tag_configure("ai_text", foreground=TEXT, font=("Segoe UI", 10))
        self.chat.tag_configure("user_text", foreground="#d4d4d4", font=("Segoe UI", 10))
        self.chat.tag_configure("dim", foreground=TEXT_DIM, font=("Segoe UI", 9))
        self.chat.tag_configure("error", foreground=RED, font=("Segoe UI", 10))
        self.chat.tag_configure("success", foreground=GREEN, font=("Segoe UI", 10))
        self.chat.tag_configure("bold", font=("Segoe UI", 10, "bold"))
        self.chat.tag_configure("critical", foreground=RED, font=("Segoe UI", 10, "bold"))
        self.chat.tag_configure("warning", foreground=YELLOW, font=("Segoe UI", 10, "bold"))
        self.chat.tag_configure("info_sev", foreground=BLUE, font=("Segoe UI", 10, "bold"))

        # Welcome message
        self._add_ai_msg(
            "Welcome to CADX AI Agent\n\n"
            "I can help you with your AutoCAD designs:\n"
            "  • Validate — Check your drawing for issues\n"
            "  • Fix — Auto-fix detected problems\n"
            "  • Design — Generate designs from descriptions\n"
            "  • Ask — Any CAD or architecture question\n\n"
            'Try: "design me a 3 floor duplex house"'
        )

        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")

        # ─── Input Area ───
        input_frame = tk.Frame(self, bg=BG2, padx=10, pady=8)
        input_frame.pack(fill="x")

        self.input_var = tk.StringVar()
        self.input_entry = tk.Entry(
            input_frame, textvariable=self.input_var,
            bg=BG_INPUT, fg=TEXT_WHITE, insertbackground=TEXT_WHITE,
            font=("Segoe UI", 11), relief="flat", borderwidth=0
        )
        self.input_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
        self.input_entry.bind("<Return>", lambda e: self._send_message())
        self.input_entry.insert(0, "")
        # Placeholder
        self.input_entry.insert(0, "Ask CADX anything...")
        self.input_entry.config(fg=TEXT_DIM)
        self.input_entry.bind("<FocusIn>", self._on_focus_in)
        self.input_entry.bind("<FocusOut>", self._on_focus_out)

        self.send_btn = tk.Button(
            input_frame, text="➤", bg=ACCENT, fg="white",
            font=("Segoe UI", 13), relief="flat", borderwidth=0,
            command=self._send_message, cursor="hand2",
            activebackground=ACCENT_HOVER, activeforeground="white",
            width=3
        )
        self.send_btn.pack(side="right")

        # Footer
        tk.Frame(self, bg=BORDER, height=1).pack(fill="x")
        footer = tk.Frame(self, bg=BG2, pady=4)
        footer.pack(fill="x")
        tk.Label(footer, text="CADX v1.0 — Powered by Ollama (qwen3.5)",
                 bg=BG2, fg=TEXT_DIM, font=("Segoe UI", 8)).pack()

    # ─── Helpers ───

    def _make_btn(self, parent, text, command, primary=False):
        bg = ACCENT if primary else BG3
        fg = "white" if primary else TEXT
        btn = tk.Button(
            parent, text=text, bg=bg, fg=fg,
            font=("Segoe UI", 10), relief="flat", borderwidth=0,
            command=command, cursor="hand2", pady=6,
            activebackground=ACCENT_HOVER if primary else BG_INPUT,
            activeforeground="white" if primary else TEXT_WHITE
        )
        return btn

    def _on_focus_in(self, event):
        if self.input_entry.get() == "Ask CADX anything...":
            self.input_entry.delete(0, "end")
            self.input_entry.config(fg=TEXT_WHITE)

    def _on_focus_out(self, event):
        if not self.input_entry.get().strip():
            self.input_entry.insert(0, "Ask CADX anything...")
            self.input_entry.config(fg=TEXT_DIM)

    def _add_msg(self, name, text, name_tag, text_tag):
        self.chat.config(state="normal")
        self.chat.insert("end", f"\n{name}\n", name_tag)
        self.chat.insert("end", f"{text}\n", text_tag)
        self.chat.config(state="disabled")
        self.chat.see("end")

    def _add_ai_msg(self, text):
        self._add_msg("⬡ CADX", text, "ai_name", "ai_text")

    def _add_user_msg(self, text):
        self._add_msg("👤 You", text, "user_name", "user_text")

    def _add_status(self, text, tag="dim"):
        self.chat.config(state="normal")
        self.chat.insert("end", f"\n{text}\n", tag)
        self.chat.config(state="disabled")
        self.chat.see("end")

    def _summarize_plan(self, plan, heading, redraw_hint):
        floors = plan.get("floors", [])
        rooms = sum(len(f.get("rooms", [])) for f in floors)
        name = plan.get("project_name", "Custom Design")
        selected = plan.get("selected_option", {})
        semantic_lines = self._semantic_summary_lines(plan)
        option_line = ""
        if selected:
            score = selected.get("composite_score", 0)
            option_line = (
                f"  ? Option: {selected.get('label', selected.get('option_id', 'Selected'))} "
                f"(score {score:.0f})\n"
            )
        return (
            f"{heading}: {name}\n\n"
            f"  ? Floors: {len(floors)}\n"
            f"  ? Rooms: {rooms}\n"
            f"{option_line}"
            f"  ? Size: {plan.get('total_width', 0)}mm ? {plan.get('total_depth', 0)}mm\n\n"
            f"{semantic_lines}"
            f"{redraw_hint}"
        )

    def _semantic_summary_lines(self, plan):
        validation_summary = plan.get("validation_summary", {})
        conceptual = validation_summary.get("conceptual", {})
        preflight = plan.get("conceptual_preflight", {})
        total_preflight = preflight.get("total_checks", 0)
        total_conceptual = conceptual.get("total_checks", 0)
        if not total_preflight and not total_conceptual:
            return ""

        lines = [
            "  ? Semantic checks:",
            f"    - Preflight {preflight.get('passed', 0)}/{total_preflight or 0}",
            f"    - Conceptual {conceptual.get('passed', 0)}/{total_conceptual or 0}",
            f"    - Validation score {validation_summary.get('score', 0):.0f}",
        ]

        failed_checks = conceptual.get("failed_checks", [])
        if failed_checks:
            names = ", ".join(
                check.get("name", check.get("id", "semantic rule"))
                for check in failed_checks[:3]
            )
            lines.append(f"    - Needs attention: {names}")
        elif total_conceptual:
            lines.append("    - Status: semantic validation passed")

        actions = preflight.get("actions", [])
        if actions:
            lines.append(f"    - Pre-geometry action: {actions[0]}")

        return "\n".join(lines) + "\n\n"

    def _set_current_plan(self, plan):
        self._current_plan = plan or {}
        self._design_options = list(self._current_plan.get("generated_options", []))
        self._render_option_buttons()

    def _render_option_buttons(self):
        for child in self.option_buttons.winfo_children():
            child.destroy()

        if not self._design_options:
            self.option_hint.config(
                text="Generate a hospital, office, or warehouse plan to compare efficient, robust, and cost options."
            )
            return

        selected = self._current_plan.get("selected_option", {})
        selected_label = selected.get("label", selected.get("option_id", "Selected option"))
        selected_semantic = self._option_semantic_text(selected)
        semantic_hint = f" Semantic status: {selected_semantic}." if selected_semantic else ""
        self.option_hint.config(
            text=f"Current option: {selected_label}.{semantic_hint} Click a button below to redraw a different alternative."
        )

        for idx, option in enumerate(self._design_options):
            score = option.get("composite_score", 0)
            flags = []
            if option.get("selected"):
                flags.append("selected")
            if option.get("pareto_optimal"):
                flags.append("pareto")
            suffix = f" [{', '.join(flags)}]" if flags else ""
            label = option.get("label", option.get("option_id", "Option"))
            button_text = f"{label}\nScore {score:.0f}{suffix}"
            semantic_line = self._option_semantic_text(option)
            if semantic_line:
                button_text += f"\n{semantic_line}"
            is_selected = option.get("selected", False)
            btn = tk.Button(
                self.option_buttons,
                text=button_text,
                bg=ACCENT if is_selected else BG3,
                fg="white" if is_selected else TEXT,
                font=("Segoe UI", 9),
                relief="flat",
                borderwidth=0,
                cursor="hand2",
                pady=8,
                command=lambda oid=option.get("option_id", ""): self._apply_option(oid),
                activebackground=ACCENT_HOVER if is_selected else BG_INPUT,
                activeforeground="white",
                justify="center",
                wraplength=110,
            )
            btn.grid(row=0, column=idx, padx=3, sticky="ew")
            self.option_buttons.columnconfigure(idx, weight=1)

    def _option_semantic_text(self, option):
        validation = option.get("validation", {})
        conceptual = validation.get("conceptual", {})
        total = conceptual.get("total_checks", 0)
        if not total:
            return ""
        failed = conceptual.get("failed", 0)
        if failed:
            return f"Semantic {conceptual.get('passed', 0)}/{total} ({failed} fail)"
        return f"Semantic {conceptual.get('passed', 0)}/{total}"

    def _show_val_bar(self, summary):
        c = summary.get("critical", 0)
        w = summary.get("warning", 0)
        i = summary.get("info", 0)
        status = summary.get("status", "")

        self.val_crit.config(text=f"🔴 {c}")
        self.val_warn.config(text=f"🟡 {w}")
        self.val_info.config(text=f"🔵 {i}")

        colors = {"FAILED": RED, "REVIEW": YELLOW, "PASSED": GREEN}
        self.val_status.config(text=status, fg=colors.get(status, TEXT))

        self.val_bar.pack(fill="x", before=self.chat.master)
        self.val_bar_sep.pack(fill="x", before=self.chat.master)

    # ─── Background task runner ───

    def _run_async(self, fn):
        """Run fn in a background thread, keeping UI responsive."""
        threading.Thread(target=fn, daemon=True).start()

    # ─── Actions ───

    def _do_validate(self):
        self._add_user_msg("Validate my drawing")
        self._add_status("⏳ Running validation...", "dim")

        def task():
            d = api_call("/validate", "POST", {"rules_file": "residential.json"})
            self.after(0, lambda: self._on_validate_done(d))

        self._run_async(task)

    def _on_validate_done(self, d):
        if d.get("error"):
            self._add_status(f"❌ {d['error']}", "error")
            return

        s = d.get("summary", {})
        issues = d.get("issues", [])
        self._issues = issues
        self._show_val_bar(s)

        text = f"Validation Complete — {len(issues)} issues found\n"
        for iss in issues:
            sev = iss.get("severity", "")
            icon = {"CRITICAL": "🔴", "WARNING": "🟡", "INFO": "🔵"}.get(sev, "•")
            text += f"\n  {icon} [{sev}] {iss.get('check', '')}\n"
            text += f"     {iss.get('message', '')}\n"
            fix = iss.get("suggested_fix", "")
            if fix:
                text += f"     💡 {fix}\n"

        self._add_ai_msg(text)

    def _do_fix_all(self):
        self._add_user_msg("Fix all issues")
        self._add_status("⏳ Generating and applying fixes...", "dim")

        def task():
            d = api_call("/fix-all", "POST")
            self.after(0, lambda: self._on_fix_all_done(d))

        self._run_async(task)

    def _on_fix_all_done(self, d):
        if d.get("error"):
            self._add_status(f"❌ {d['error']}", "error")
            return
        fixed = d.get("fixed", [])
        applied = sum(1 for f in fixed if f.get("applied"))
        self._add_ai_msg(f"Fix All Results — {applied}/{len(fixed)} fixes applied to AutoCAD.")

    def _do_design_prompt(self):
        self.input_entry.delete(0, "end")
        self.input_entry.config(fg=TEXT_WHITE)
        self.input_entry.insert(0, "design me a 3 floor duplex house")
        self.input_entry.focus_set()

    def _apply_option(self, option_id):
        if not option_id:
            return
        option = next((opt for opt in self._design_options if opt.get("option_id") == option_id), {})
        label = option.get("label", option_id)
        self._add_user_msg(f"Apply the {label} option")
        self._add_status("? Applying selected option...", "dim")

        def task():
            d = api_call("/select-option", "POST", {"option_id": option_id})
            self.after(0, lambda: self._on_option_done(d))

        self._run_async(task)

    def _do_report(self):
        self._add_user_msg("Generate validation report")
        self._add_status("⏳ Generating report...", "dim")

        def task():
            d = api_call("/report")
            self.after(0, lambda: self._on_report_done(d))

        self._run_async(task)

    def _on_report_done(self, d):
        if d.get("error"):
            self._add_status(f"❌ {d['error']}", "error")
            return
        self._add_ai_msg("Report generated!\nOpen in browser: http://localhost:8000/report/view")
        # Auto-open in browser
        import webbrowser
        webbrowser.open("http://localhost:8000/report/view")

    # ─── Chat / Design ───

    def _send_message(self):
        text = self.input_entry.get().strip()
        if not text or text == "Ask CADX anything...":
            return

        self.input_entry.delete(0, "end")
        self._add_user_msg(text)
        self._add_status("⏳ Thinking...", "dim")

        # Detect design intent
        design_kw = ["design", "draw", "create", "generate", "make", "build", "plan"]
        is_design = any(k in text.lower() for k in design_kw)

        def task():
            if is_design:
                d = api_call("/design", "POST", {"prompt": text})
                self.after(0, lambda: self._on_design_done(d))
            else:
                d = api_call("/chat", "POST", {"message": text})
                self.after(0, lambda: self._on_chat_done(d))

        self._run_async(task)

    def _on_design_done(self, d):
        if d.get("error"):
            self._add_status(f"? {d['error']}", "error")
            return
        plan = d.get("plan", {})
        self._set_current_plan(plan)
        self._add_ai_msg(self._summarize_plan(
            plan,
            "? Design Generated",
            "Switch to AutoCAD and type ZOOM E to view the drawing."
        ))

    def _on_option_done(self, d):
        if d.get("error"):
            self._add_status(f"? {d['error']}", "error")
            return
        plan = d.get("plan", {})
        self._set_current_plan(plan)
        self._add_ai_msg(self._summarize_plan(
            plan,
            "? Option Applied",
            "The selected alternative has been redrawn in AutoCAD."
        ))

    def _on_chat_done(self, d):
        if d.get("error"):
            self._add_status(f"❌ {d['error']}", "error")
            return
        resp = d.get("response", "No response")
        self._add_ai_msg(resp)

    # ─── Status Polling ───

    def _check_status(self):
        def task():
            d = api_call("/status")
            self.after(0, lambda: self._update_status(d))

        self._run_async(task)

    def _update_status(self, d):
        if d.get("error"):
            self.dot_acad.itemconfig("dot", fill=RED)
            self.dot_llm.itemconfig("dot", fill=RED)
            return

        acad_ok = d.get("autocad_connected", False)
        self.dot_acad.itemconfig("dot", fill=GREEN if acad_ok else RED)

        llm = d.get("llm", {})
        llm_ok = llm.get("ollama_available", False)
        self.dot_llm.itemconfig("dot", fill=GREEN if llm_ok else RED)

    def _auto_status(self):
        """Poll status every 15 seconds."""
        self._check_status()
        self.after(15000, self._auto_status)


if __name__ == "__main__":
    app = CadxPanel()
    app.mainloop()
