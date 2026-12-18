from datetime import datetime
from html import escape

from playwright.sync_api import sync_playwright


def html_report(snapshot):
    def h(value):
        return escape(str(value), quote=True)

    def rate(value):
        return "N/A" if value is None else f"{value:.1%}"

    summary = snapshot["summary"]
    counts = summary["counts"]
    display_states = ["passed", "failed", "errored", "skipped", "cancelled", "incomplete"]
    if counts["pending"]:
        display_states.append("pending")
    generated = datetime.fromisoformat(snapshot["generated_at"]).strftime("%d %b %Y, %H:%M %Z")
    cards = "".join(
        f"<div><strong>{h(counts[status])}</strong><span>{h(status)}</span></div>"
        for status in display_states
    )
    rows = "".join(
        f"<tr><td>{h(case['case_key'])}</td><td>{h(case['description'])}</td>"
        f"<td>{h(case['priority'])}</td><td>{h(case['status'])}</td></tr>"
        for case in snapshot["cases"]
    )
    sections = []
    reviewed = {"confirm": "confirmed", "reject": "rejected", "correct": "corrected"}
    for case in snapshot["cases"]:
        if finding := case.get("finding"):
            result = finding["result"]
            review = finding.get("review")
            label = reviewed[review["decision"]] if review else "awaiting review"
            category = (
                review.get("category") if review and review.get("category") else result["category"]
            )
            source_links = "".join(
                f"<li>{h(source['source_title'])} · v{h(source['version'])} · {h(source['anchor'])}</li>"
                for source in finding["citations"]
            )
            evidence = ", ".join(h(value) for value in result["evidence_ids"])
            sections.append(
                f"<section><h3>{h(case['case_key'])}</h3><p>{h(category)} · {h(label)}</p>"
                f"<p>{h(result['rationale'])}</p><p><strong>Evidence identifiers</strong><br>{evidence}</p>"
                f"{'<ul>' + source_links + '</ul>' if source_links else ''}</section>"
            )
    recommendations = "".join(
        f"<li><strong>{h(row['case_key'])}</strong> · {h(row['action'])}</li>"
        for row in snapshot["recommendations"]
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>QA execution report</title>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<style>
@page {{ size: A4; margin: 16mm; }}
body {{ font: 14px system-ui, sans-serif; line-height: 1.5; color: #14243a; margin: 0 auto;
        max-width: 960px; padding: 24px; }}
h1 {{ color: #143f68; font-size: 34px; margin-bottom: 0; }}
h2 {{ font-size: 20px; margin-top: 26px; }}
.meta {{ color: #4b6075; overflow-wrap: anywhere; }}
.counts {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px; margin: 16px 0; }}
.counts div {{ background: #edf4f8; padding: 8px 12px; min-width: 76px; border-radius: 6px; }}
.counts strong, .counts span {{ display: block; }}
.counts strong {{ font-size: 21px; }}
table {{ border-collapse: collapse; width: 100%; }}
td, th {{ border-bottom: 1px solid #d8e3ee; padding: 7px; text-align: left; vertical-align: top; }}
thead {{ display: table-header-group; }}
section, tr {{ break-inside: avoid; }}
@media print {{ body {{ padding: 0; }} }}
</style></head><body>
<h1>QA execution report</h1>
<p class="meta">Run {h(summary["run_id"])} · {h(summary["state"])}<br>Generated {h(generated)}</p>
<div class="counts">{cards}</div>
<p>Pass rate {rate(summary["pass_rate"])} · Failure rate {rate(summary["failure_rate"])}
<br>Requirements coverage {rate(summary["required_coverage"])} · Exercised coverage {rate(summary["exercised_coverage"])}</p>
<p><strong>Critical failures or errors</strong> {len(summary["critical_failures"])}</p>
<h2>Case outcomes</h2>
<table><thead><tr><th>Case</th><th>Description</th><th>Priority</th><th>Outcome</th></tr></thead>
<tbody>{rows}</tbody></table>
<h2>Failure analysis</h2>{"".join(sections) or "<p>No ready failure findings at the report cutoff.</p>"}
<h2>Recommended actions</h2>{"<ul>" + recommendations + "</ul>" if recommendations else "<p>No recorded recommendations.</p>"}
</body></html>"""


def render_pdf(html: str) -> bytes:
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, chromium_sandbox=True, timeout=12000)
        try:
            context = browser.new_context(
                offline=True, java_script_enabled=False, service_workers="block"
            )
            page = context.new_page()
            page.set_content(html, wait_until="domcontentloaded", timeout=8000)
            return page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
        finally:
            browser.close()
