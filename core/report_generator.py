"""
Report Generator — Creates HTML validation reports from analysis results.
"""

import html
import os
from datetime import datetime
from typing import Optional


def generate_html_report(
    summary: dict,
    issues: list[dict],
    drawing_context: dict,
    ai_analysis: Optional[list[dict]] = None,
    output_dir: str = "reports",
) -> str:
    """Generate an HTML validation report and save it to disk."""
    os.makedirs(output_dir, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"validation_report_{timestamp}.html"
    filepath = os.path.join(output_dir, filename)

    status_color = {
        "FAILED": "#e74c3c",
        "REVIEW": "#f39c12",
        "PASSED": "#27ae60",
    }
    severity_color = {
        "CRITICAL": "#e74c3c",
        "WARNING": "#f39c12",
        "INFO": "#3498db",
    }

    # Build AI analysis lookup
    ai_lookup = {}
    if ai_analysis:
        for item in ai_analysis:
            if isinstance(item, dict):
                ai_lookup[item.get("issue_id", 0)] = item

    issues_html = ""
    for issue in issues:
        sev = issue.get("severity", "INFO")
        sc = severity_color.get(sev, "#666")
        ai = ai_lookup.get(issue.get("id", 0), {})
        ai_section = ""
        if ai:
            fix_steps = ai.get("fix_steps", [])
            steps_html = "".join(f"<li>{html.escape(str(s))}</li>" for s in fix_steps)
            ai_section = f"""
            <div class="ai-analysis">
                <strong>AI Analysis:</strong><br>
                <em>Root cause:</em> {html.escape(str(ai.get('root_cause', 'N/A')))}<br>
                <em>Impact:</em> {html.escape(str(ai.get('impact', 'N/A')))}<br>
                <em>Fix steps:</em><ol>{steps_html}</ol>
            </div>"""

        issues_html += f"""
        <div class="issue-card" style="border-left: 4px solid {sc};">
            <div class="issue-header">
                <span class="severity" style="background:{sc};">{sev}</span>
                <span class="check-type">{html.escape(issue.get('check', ''))}</span>
                <span class="issue-id">#{issue.get('id', '')}</span>
            </div>
            <p class="issue-msg">{html.escape(issue.get('message', ''))}</p>
            <div class="issue-details">
                <span>Layer: <code>{html.escape(issue.get('entity_layer', 'N/A'))}</code></span>
                <span>Location: ({issue.get('location_x', 0):.0f}, {issue.get('location_y', 0):.0f})</span>
                <span>Handle: <code>{html.escape(issue.get('entity_handle', 'N/A'))}</code></span>
            </div>
            <div class="expected-actual">
                <span>Expected: {html.escape(str(issue.get('expected', '')))}</span>
                <span>Actual: {html.escape(str(issue.get('actual', '')))}</span>
            </div>
            <div class="suggested-fix">
                <strong>Suggested Fix:</strong> {html.escape(issue.get('suggested_fix', 'N/A'))}
            </div>
            {ai_section}
        </div>"""

    status = summary.get("status", "UNKNOWN")
    sc = status_color.get(status, "#666")
    layers_list = ", ".join(summary.get("layers_found", []))

    report_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>CADX Validation Report — {html.escape(summary.get('drawing', ''))}</title>
<style>
    * {{ margin: 0; padding: 0; box-sizing: border-box; }}
    body {{ font-family: 'Segoe UI', Tahoma, Geneva, sans-serif; background: #0d1117; color: #c9d1d9; padding: 24px; }}
    .container {{ max-width: 1000px; margin: 0 auto; }}
    h1 {{ color: #58a6ff; font-size: 24px; margin-bottom: 8px; }}
    h2 {{ color: #8b949e; font-size: 18px; margin: 24px 0 12px; }}
    .header {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 24px; margin-bottom: 24px; }}
    .status {{ display: inline-block; padding: 4px 16px; border-radius: 16px; color: white; font-weight: bold; background: {sc}; }}
    .summary-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 16px 0; }}
    .summary-card {{ background: #21262d; border: 1px solid #30363d; border-radius: 8px; padding: 16px; text-align: center; }}
    .summary-card .number {{ font-size: 32px; font-weight: bold; }}
    .summary-card .label {{ font-size: 12px; color: #8b949e; text-transform: uppercase; }}
    .critical .number {{ color: #e74c3c; }}
    .warning .number {{ color: #f39c12; }}
    .info .number {{ color: #3498db; }}
    .total .number {{ color: #58a6ff; }}
    .issue-card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 16px; margin-bottom: 12px; }}
    .issue-header {{ display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }}
    .severity {{ color: white; padding: 2px 10px; border-radius: 12px; font-size: 11px; font-weight: bold; }}
    .check-type {{ font-family: monospace; color: #8b949e; }}
    .issue-id {{ color: #484f58; margin-left: auto; }}
    .issue-msg {{ margin-bottom: 8px; font-size: 14px; }}
    .issue-details, .expected-actual {{ display: flex; gap: 16px; font-size: 12px; color: #8b949e; margin-bottom: 4px; }}
    .suggested-fix {{ margin-top: 8px; padding: 8px; background: #0d1117; border-radius: 4px; font-size: 13px; }}
    .ai-analysis {{ margin-top: 8px; padding: 8px; background: #1a1f29; border-left: 3px solid #58a6ff; border-radius: 4px; font-size: 13px; }}
    .ai-analysis ol {{ padding-left: 20px; margin-top: 4px; }}
    code {{ background: #0d1117; padding: 1px 6px; border-radius: 3px; font-size: 12px; }}
    .meta {{ font-size: 12px; color: #484f58; margin-top: 24px; text-align: center; }}
    .drawing-info {{ font-size: 13px; color: #8b949e; margin-top: 8px; }}
</style>
</head>
<body>
<div class="container">
    <div class="header">
        <h1>CADX Design Validation Report</h1>
        <div class="drawing-info">
            Drawing: <code>{html.escape(summary.get('drawing', 'N/A'))}</code> |
            Entities: {summary.get('entity_count', 0)} |
            Layers: {html.escape(layers_list)} |
            Checks: {summary.get('checks_run', 7)}
        </div>
        <div style="margin-top: 12px;">
            Status: <span class="status">{status}</span>
        </div>
    </div>

    <div class="summary-grid">
        <div class="summary-card total">
            <div class="number">{summary.get('total_issues', 0)}</div>
            <div class="label">Total Issues</div>
        </div>
        <div class="summary-card critical">
            <div class="number">{summary.get('critical', 0)}</div>
            <div class="label">Critical</div>
        </div>
        <div class="summary-card warning">
            <div class="number">{summary.get('warning', 0)}</div>
            <div class="label">Warning</div>
        </div>
        <div class="summary-card info">
            <div class="number">{summary.get('info', 0)}</div>
            <div class="label">Info</div>
        </div>
    </div>

    <h2>Issues ({summary.get('total_issues', 0)})</h2>
    {issues_html if issues_html else '<p style="color:#8b949e">No issues found. Design passed all checks.</p>'}

    <div class="meta">
        Generated by CADX — AI-Driven CAD Validation Agent |
        {datetime.now().strftime('%B %d, %Y at %H:%M:%S')}
    </div>
</div>
</body>
</html>"""

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(report_html)

    return filepath
