"""Table / JSON / Markdown / self-contained HTML renderers."""
from __future__ import annotations

import html
import json

from .diff import BREAKING, INFO, WARNING, Report

_ICON = {BREAKING: "✗", WARNING: "!", INFO: "·"}


def _summary(r: Report) -> dict:
    c = r.counts()
    return {
        "verdict": r.verdict,
        "risk_score": r.risk_score,
        "grade": r.grade,
        "suggested_version_bump": r.suggested_bump,
        "counts": c,
        "old": {"title": r.old_title, "version": r.old_version,
                "operations": r.operations_old},
        "new": {"title": r.new_title, "version": r.new_version,
                "operations": r.operations_new},
    }


def to_json(r: Report) -> str:
    data = _summary(r)
    data["findings"] = [
        {"code": f.code, "severity": f.severity, "location": f.location,
         "message": f.message, "migration_hint": f.hint,
         "operation": f.operation}
        for f in r.findings
    ]
    data["migration_guide"] = migration_guide(r)
    return json.dumps(data, indent=2)


def migration_guide(r: Report) -> list[str]:
    """Deduplicated, client-facing migration steps from breaking/warning hints."""
    steps, seen = [], set()
    for f in r.findings:
        if f.severity == INFO or not f.hint:
            continue
        key = (f.code, f.hint)
        if key in seen:
            continue
        seen.add(key)
        steps.append(f"[{f.code}] {f.location}: {f.message}. {f.hint}")
    return steps


def to_table(r: Report) -> str:
    c = r.counts()
    lines = [
        f"API Contract Guardian — {r.old_title or 'API'} "
        f"{r.old_version} -> {r.new_version}",
        f"Verdict: {r.verdict}   Risk: {r.risk_score}/100 (grade {r.grade})   "
        f"Suggested bump: {r.suggested_bump}",
        f"Operations: {r.operations_old} -> {r.operations_new}   "
        f"Breaking: {c[BREAKING]}  Warnings: {c[WARNING]}  Info: {c[INFO]}",
        "",
    ]
    if not r.findings:
        lines.append("No contract changes detected. Safe to ship.")
        return "\n".join(lines)
    for f in r.findings:
        lines.append(f"{_ICON[f.severity]} [{f.severity.upper():8}] "
                     f"{f.code} {f.location} — {f.message}")
        if f.hint and f.severity != INFO:
            lines.append(f"    ↳ {f.hint}")
    guide = migration_guide(r)
    if guide:
        lines += ["", "Migration guide for clients:"]
        lines += [f"  {i}. {s}" for i, s in enumerate(guide, 1)]
    return "\n".join(lines)


def to_markdown(r: Report) -> str:
    c = r.counts()
    lines = [
        f"# API contract report — {r.old_title or 'API'} "
        f"{r.old_version} → {r.new_version}",
        "",
        f"**Verdict: {r.verdict}** · Risk **{r.risk_score}/100** "
        f"(grade {r.grade}) · Suggested version bump: **{r.suggested_bump}**",
        "",
        f"Operations {r.operations_old} → {r.operations_new} · "
        f"Breaking {c[BREAKING]} · Warnings {c[WARNING]} · Info {c[INFO]}",
        "",
    ]
    if r.findings:
        lines += ["| Severity | Rule | Location | Change | Migration hint |",
                  "|---|---|---|---|---|"]
        for f in r.findings:
            esc = lambda s: str(s).replace("|", "\\|")
            lines.append(f"| {_ICON[f.severity]} {f.severity} | {f.code} | "
                         f"`{esc(f.location)}` | {esc(f.message)} | {esc(f.hint)} |")
        guide = migration_guide(r)
        if guide:
            lines += ["", "## Migration guide for clients", ""]
            lines += [f"{i}. {s}" for i, s in enumerate(guide, 1)]
    else:
        lines.append("No contract changes detected. Safe to ship.")
    return "\n".join(lines) + "\n"


def to_html(r: Report) -> str:
    c = r.counts()
    color = {"BREAKING": "#c0392b", "CAUTION": "#d4850a", "SAFE": "#1e8449"}[r.verdict]
    rows = []
    for f in r.findings:
        rows.append(
            f'<tr data-sev="{f.severity}">'
            f'<td><span class="badge {f.severity}">{f.severity}</span></td>'
            f"<td><code>{html.escape(f.code)}</code></td>"
            f"<td><code>{html.escape(f.location)}</code></td>"
            f"<td>{html.escape(f.message)}"
            + (f'<div class="hint">↳ {html.escape(f.hint)}</div>' if f.hint else "")
            + "</td></tr>")
    guide = migration_guide(r)
    guide_html = ""
    if guide:
        items = "".join(f"<li>{html.escape(s)}</li>" for s in guide)
        guide_html = f"<h2>Migration guide for clients</h2><ol>{items}</ol>"
    body_rows = "".join(rows) or \
        '<tr><td colspan="4">No contract changes detected. Safe to ship.</td></tr>'
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>API contract report — {html.escape(r.old_title or 'API')}</title>
<style>
body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:2rem auto;
max-width:1000px;padding:0 1rem;color:#1a1a2e;background:#fafafa}}
h1{{font-size:1.4rem}} .cards{{display:flex;gap:1rem;flex-wrap:wrap;margin:1rem 0}}
.card{{background:#fff;border:1px solid #e2e2e2;border-radius:10px;padding:1rem 1.25rem;
min-width:130px}} .card b{{font-size:1.5rem;display:block}}
.card span{{color:#666;font-size:.8rem;text-transform:uppercase;letter-spacing:.05em}}
.verdict{{color:{color}}} .bar{{height:12px;background:#e8e8e8;border-radius:6px;overflow:hidden}}
.bar i{{display:block;height:100%;width:{r.risk_score}%;background:{color}}}
table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e2e2e2}}
th,td{{text-align:left;padding:.55rem .7rem;border-bottom:1px solid #eee;vertical-align:top;
font-size:.92rem}} code{{font-size:.85em;background:#f2f2f7;padding:.1em .3em;border-radius:4px}}
.badge{{padding:.15em .55em;border-radius:99px;color:#fff;font-size:.78rem;font-weight:600}}
.badge.breaking{{background:#c0392b}} .badge.warning{{background:#d4850a}}
.badge.info{{background:#7f8c8d}} .hint{{color:#555;margin-top:.25rem}}
.filters button{{margin-right:.4rem;padding:.35rem .8rem;border:1px solid #ccc;
border-radius:99px;background:#fff;cursor:pointer}} .filters button.on{{background:#1a1a2e;color:#fff}}
</style></head><body>
<h1>API contract report — {html.escape(r.old_title or 'API')}
{html.escape(r.old_version)} → {html.escape(r.new_version)}</h1>
<div class="cards">
<div class="card"><b class="verdict">{r.verdict}</b><span>verdict</span></div>
<div class="card"><b>{r.risk_score}/100</b><span>risk · grade {r.grade}</span></div>
<div class="card"><b>{c[BREAKING]}</b><span>breaking</span></div>
<div class="card"><b>{c[WARNING]}</b><span>warnings</span></div>
<div class="card"><b>{c[INFO]}</b><span>info</span></div>
<div class="card"><b>{r.suggested_bump}</b><span>suggested bump</span></div>
<div class="card"><b>{r.operations_old} → {r.operations_new}</b><span>operations</span></div>
</div>
<div class="bar"><i></i></div>
<p class="filters">
<button class="on" onclick="flt(this,'all')">All</button>
<button onclick="flt(this,'breaking')">Breaking</button>
<button onclick="flt(this,'warning')">Warnings</button>
<button onclick="flt(this,'info')">Info</button></p>
<table><thead><tr><th>Severity</th><th>Rule</th><th>Location</th><th>Change</th></tr></thead>
<tbody>{body_rows}</tbody></table>
{guide_html}
<p style="color:#888;font-size:.85rem">Generated by API Contract Guardian.</p>
<script>
function flt(btn,sev){{document.querySelectorAll('.filters button').forEach(b=>b.classList.remove('on'));
btn.classList.add('on');document.querySelectorAll('tbody tr').forEach(tr=>{{
tr.style.display=(sev==='all'||tr.dataset.sev===sev)?'':'none';}});}}
</script></body></html>
"""
