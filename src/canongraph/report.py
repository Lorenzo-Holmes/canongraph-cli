from __future__ import annotations

import html
import json
from collections import Counter
from typing import Iterable

from .models import CompiledGraph, Diagnostic, EvidenceSpan


def render_html(graph: CompiledGraph) -> str:
    """Render a deterministic, dependency-free continuity report."""

    title = str(graph.definition.project.get("name", "CanonGraph report"))
    diagnostics = "".join(_diagnostic_card(graph, item) for item in graph.diagnostics)
    if not diagnostics:
        diagnostics = '<p class="empty">No continuity diagnostics.</p>'
    worldlines = "".join(_worldline_section(graph, item.id, item.route) for item in graph.definition.worldlines)
    severity_counts = Counter(
        "waived" if item.waived else item.severity for item in graph.diagnostics
    )
    embedded = json.dumps(
        {
            "build_hash": graph.build_hash,
            "diagnostics": [item.model_dump(mode="json") for item in graph.diagnostics],
        },
        ensure_ascii=False,
        sort_keys=True,
        allow_nan=False,
    ).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{_e(title)} · CanonGraph</title>
  <style>
    :root {{ color-scheme: light dark; --bg:#0d1117; --panel:#161b22; --line:#30363d; --text:#e6edf3; --muted:#8b949e; --red:#ff7b72; --yellow:#d29922; --blue:#58a6ff; --green:#3fb950; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; background:var(--bg); color:var(--text); font:15px/1.55 system-ui,-apple-system,Segoe UI,sans-serif; }}
    header,main {{ width:min(1180px,calc(100% - 32px)); margin:auto; }}
    header {{ padding:42px 0 24px; }}
    h1 {{ margin:0 0 6px; font-size:clamp(28px,5vw,48px); letter-spacing:-.04em; }}
    h2 {{ margin-top:34px; }} h3 {{ margin:0; font-size:17px; }}
    code {{ font-family:ui-monospace,SFMono-Regular,Consolas,monospace; }}
    .muted {{ color:var(--muted); }}
    .summary {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; margin:22px 0; }}
    .metric,.card,.timeline {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; }}
    .metric {{ padding:16px; }} .metric strong {{ display:block; font-size:27px; }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:14px; }}
    .card {{ padding:17px; margin:12px 0; }}
    .card.error {{ border-left:4px solid var(--red); }} .card.warning {{ border-left:4px solid var(--yellow); }} .card.note {{ border-left:4px solid var(--blue); }} .card.waived {{ opacity:.66; border-left:4px solid var(--muted); }}
    .badge {{ display:inline-block; padding:2px 8px; margin-right:6px; border-radius:999px; background:#21262d; font-size:12px; }}
    .proof {{ margin-top:10px; padding:10px; overflow:auto; background:#0d1117; border-radius:8px; color:var(--muted); font-size:12px; }}
    .evidence {{ margin:10px 0 0; padding:0; list-style:none; }} .evidence li {{ padding:8px 0; border-top:1px solid var(--line); }}
    .quote {{ white-space:pre-wrap; margin-top:4px; }}
    .timeline {{ padding:8px 16px; }} .event {{ display:grid; grid-template-columns:110px 1fr; gap:12px; padding:10px 0; border-bottom:1px solid var(--line); }} .event:last-child {{ border-bottom:0; }}
    .time {{ color:var(--blue); font-family:ui-monospace,SFMono-Regular,Consolas,monospace; }}
    footer {{ padding:42px 0 60px; color:var(--muted); }}
    @media (prefers-color-scheme:light) {{ :root {{ --bg:#f6f8fa; --panel:#fff; --line:#d0d7de; --text:#1f2328; --muted:#656d76; }} .proof {{ background:#f6f8fa; }} }}
  </style>
</head>
<body>
  <header>
    <div class="muted">CanonGraph deterministic continuity build</div>
    <h1>{_e(title)}</h1>
    <code>{_e(graph.build_hash)}</code>
    <div class="summary">
      <div class="metric"><strong>{graph.error_count}</strong><span>active errors</span></div>
      <div class="metric"><strong>{graph.warning_count}</strong><span>active warnings</span></div>
      <div class="metric"><strong>{severity_counts['waived']}</strong><span>waived</span></div>
      <div class="metric"><strong>{len(graph.definition.claims)}</strong><span>accepted claims</span></div>
      <div class="metric"><strong>{len(graph.evidence_spans)}</strong><span>evidence spans</span></div>
      <div class="metric"><strong>{len(graph.definition.worldlines)}</strong><span>worldlines</span></div>
    </div>
  </header>
  <main>
    <h2>Diagnostics</h2>
    {diagnostics}
    <h2>Worldline timelines</h2>
    <div class="grid">{worldlines}</div>
  </main>
  <footer><main>Generated from accepted Canon only. AI proposals are excluded until reviewed.</main></footer>
  <script type="application/json" id="canongraph-data">{embedded}</script>
</body>
</html>
"""


def _diagnostic_card(graph: CompiledGraph, diagnostic: Diagnostic) -> str:
    status = "waived" if diagnostic.waived else diagnostic.severity
    evidence = "".join(_evidence_item(graph, span_id) for span_id in diagnostic.evidence)
    if not evidence:
        evidence = '<li class="muted">No resolved evidence span.</li>'
    proof = _e(
        json.dumps(
            diagnostic.proof,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
    )
    worldline = diagnostic.worldline or "all"
    waiver = (
        f'<p class="muted">Waiver: {_e(diagnostic.waiver_reason or "Waived")}</p>'
        if diagnostic.waived
        else ""
    )
    return f"""
    <article class="card {status}" id="{_e(diagnostic.fingerprint)}">
      <h3>{_e(diagnostic.message)}</h3>
      <p><span class="badge">{_e(status)}</span><span class="badge">{_e(diagnostic.code)}</span><span class="badge">{_e(worldline)}</span></p>
      {waiver}
      <ul class="evidence">{evidence}</ul>
      <details><summary>Proof and fingerprint</summary><pre class="proof">{proof}\n{_e(diagnostic.fingerprint)}</pre></details>
    </article>"""


def _evidence_item(graph: CompiledGraph, span_id: str) -> str:
    span = graph.evidence_spans.get(span_id)
    if not span:
        return f'<li><code>{_e(span_id)}</code> <span class="muted">unresolved</span></li>'
    revision = graph.source_revisions.get(span.source_id)
    path = revision.path if revision else span.source_id
    validity = "" if span.valid else f' · invalid: {_e(span.issue or "unknown")}'
    return f"""<li>
      <code>{_e(path)}:{span.line_start}-{span.line_end}</code><span class="muted">{validity}</span>
      <div class="quote">{_e(span.text)}</div>
    </li>"""


def _worldline_section(graph: CompiledGraph, worldline_id: str, route: Iterable[str]) -> str:
    visible = set(route)
    events = [item for item in graph.definition.events if item.segment in visible]
    events.sort(key=lambda item: (item.time.at is None, item.time.at or 0, item.id))
    rows = []
    for event in events:
        time_value = event.time.label or (str(event.time.at) if event.time.at is not None else "unordered")
        rows.append(
            f'<div class="event"><div class="time">{_e(time_value)}</div><div><strong>{_e(event.label)}</strong><br><code>{_e(event.id)}</code><span class="muted"> · {_e(event.segment)}</span></div></div>'
        )
    return f'<section><h3>{_e(worldline_id)}</h3><div class="timeline">{"".join(rows)}</div></section>'


def _e(value: object) -> str:
    return html.escape(str(value), quote=True)


__all__ = ["render_html"]
