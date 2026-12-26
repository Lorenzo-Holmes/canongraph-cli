from __future__ import annotations

import json
import sqlite3
import webbrowser
from datetime import date
from pathlib import Path
from typing import Annotated, NoReturn

import typer
from rich.console import Console
from rich.table import Table

from .api import audit_project
from .build import diff_builds, finalize_build_hash, write_build
from .compiler import compile_project
from .errors import CanonGraphError
from .project import init_project
from .proposals import decide_candidate, list_candidates, run_mock_extraction
from .rules import run_rules
from .waivers import append_waiver, apply_waivers, load_waivers


app = typer.Typer(
    name="canon",
    help="Branch-aware, evidence-linked continuity compiler.",
    no_args_is_help=True,
    pretty_exceptions_show_locals=False,
)
console = Console()


COMMAND_ERRORS = (CanonGraphError, OSError, sqlite3.Error, ValueError, TypeError, KeyError)


def _command_error(label: str, exc: BaseException) -> NoReturn:
    console.print(f"[red]{label} failed:[/red] {exc}")
    raise typer.Exit(2) from exc


def _root(value: Path) -> Path:
    return value.expanduser().resolve()


def _evaluation_date(as_of: str | None) -> date | None:
    try:
        return date.fromisoformat(as_of) if as_of else None
    except ValueError as exc:
        raise typer.BadParameter("--as-of must use YYYY-MM-DD") from exc


def _compile(root: Path, as_of: str | None = None):
    return audit_project(_root(root), as_of=_evaluation_date(as_of))


@app.command()
def init(
    path: Annotated[Path, typer.Argument(help="Directory to initialize")] = Path("."),
    name: Annotated[str, typer.Option("--name", "-n")] = "Untitled Canon",
    force: Annotated[bool, typer.Option(help="Overwrite starter Canon files")] = False,
) -> None:
    """Create a minimal local-first CanonGraph project."""
    try:
        paths = init_project(_root(path), name=name, force=force)
    except FileExistsError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(2) from exc
    console.print(f"[green]Initialized[/green] {paths.root}")


@app.command()
def validate(
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    as_of: Annotated[str | None, typer.Option(help="Explicit YYYY-MM-DD waiver evaluation date")] = None,
) -> None:
    """Load authoring files and validate project structure."""
    try:
        root = _root(project)
        graph = compile_project(root)
        structural_codes = {
            "CG001_INVALID_REFERENCE",
            "CG002_TYPE_MISMATCH",
            "CG003_TEMPORAL_CYCLE",
            "CG009_INVALID_EVIDENCE",
        }
        graph.diagnostics = [
            item for item in run_rules(graph) if item.code in structural_codes
        ]
        evaluation_date = _evaluation_date(as_of)
        apply_waivers(
            graph.diagnostics,
            load_waivers(root / "waivers.yaml"),
            as_of=evaluation_date,
        )
        if as_of:
            graph.normalized["_build"] = {"waiver_as_of": as_of}
        finalize_build_hash(graph)
    except COMMAND_ERRORS as exc:
        _command_error("Validation", exc)
    _print_summary(graph)
    if graph.error_count:
        raise typer.Exit(1)


@app.command("build")
def build_command(
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    as_of: Annotated[str | None, typer.Option(help="Explicit YYYY-MM-DD waiver evaluation date")] = None,
) -> None:
    """Compile Canon files and write immutable build artifacts."""
    try:
        graph = _compile(project, as_of)
        target = write_build(graph)
    except COMMAND_ERRORS as exc:
        _command_error("Build", exc)
    _print_summary(graph)
    console.print(f"Build: [bold]{target}[/bold]")


@app.command()
def check(
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    write: Annotated[bool, typer.Option("--write/--no-write")] = True,
    as_of: Annotated[str | None, typer.Option(help="Explicit YYYY-MM-DD waiver evaluation date")] = None,
) -> None:
    """Run continuity rules and fail when active errors exist."""
    try:
        graph = _compile(project, as_of)
        target = write_build(graph) if write else None
    except COMMAND_ERRORS as exc:
        _command_error("Check", exc)
    _print_diagnostics(graph)
    _print_summary(graph)
    if target:
        console.print(f"Build: {target}")
    if graph.error_count:
        raise typer.Exit(1)


@app.command()
def report(
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    open_report: Annotated[bool, typer.Option("--open")] = False,
    as_of: Annotated[str | None, typer.Option(help="Explicit YYYY-MM-DD waiver evaluation date")] = None,
) -> None:
    """Build and optionally open the static HTML report."""
    try:
        graph = _compile(project, as_of)
        target = write_build(graph) / "report.html"
    except COMMAND_ERRORS as exc:
        _command_error("Report", exc)
    console.print(str(target))
    if open_report:
        webbrowser.open(target.as_uri())


@app.command("diff")
def diff_command(
    left: Annotated[Path, typer.Argument(help="Build directory or graph.json")],
    right: Annotated[Path, typer.Argument(help="Build directory or graph.json")],
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Compare entities, events, claims, worldlines and segments."""
    try:
        result = diff_builds(_root(left), _root(right))
    except COMMAND_ERRORS as exc:
        _command_error("Diff", exc)
    if json_output:
        console.print_json(json.dumps(result, ensure_ascii=False))
        return
    table = Table("Section", "Added", "Removed", "Changed")
    for section, values in result["sections"].items():
        table.add_row(
            section,
            ", ".join(values["added"]) or "—",
            ", ".join(values["removed"]) or "—",
            ", ".join(values["changed"]) or "—",
        )
    console.print(table)


@app.command()
def timeline(
    worldline: Annotated[str, typer.Option("--worldline", "-w")],
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
) -> None:
    """Show events visible on one worldline without inventing an order for unknown times."""
    try:
        graph = _compile(project)
    except COMMAND_ERRORS as exc:
        _command_error("Timeline", exc)
    route = next((item.route for item in graph.definition.worldlines if item.id == worldline), None)
    if route is None:
        console.print(f"[red]Unknown worldline: {worldline}[/red]")
        raise typer.Exit(2)
    events = [item for item in graph.definition.events if item.segment in route]
    events.sort(key=lambda item: (item.time.at is None, item.time.at or 0, item.id))
    table = Table("Time", "Event", "Kind", "Label", "Segment")
    for event in events:
        time_value = event.time.label or (str(event.time.at) if event.time.at is not None else "unordered")
        table.add_row(time_value, event.id, event.kind, event.label, event.segment)
    console.print(table)


@app.command("entity")
def entity_command(
    entity_id: Annotated[str, typer.Argument(help="Entity ID")],
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    worldline: Annotated[str | None, typer.Option("--worldline", "-w")] = None,
) -> None:
    """Show an entity and its accepted claims, optionally scoped to a worldline."""
    try:
        graph = _compile(project)
    except COMMAND_ERRORS as exc:
        _command_error("Entity query", exc)
    entity = next((item for item in graph.definition.entities if item.id == entity_id), None)
    if entity is None:
        console.print(f"[red]Unknown entity: {entity_id}[/red]")
        raise typer.Exit(2)
    route: list[str] | None = None
    if worldline:
        route = next((item.route for item in graph.definition.worldlines if item.id == worldline), None)
        if route is None:
            console.print(f"[red]Unknown worldline: {worldline}[/red]")
            raise typer.Exit(2)
    console.print(f"[bold]{entity.name}[/bold] ({entity.kind}, {entity.id})")
    table = Table("Predicate", "Value", "Segment", "From", "To", "Mode")
    claims = [item for item in graph.definition.claims if item.subject == entity_id]
    if route is not None:
        claims = [item for item in claims if item.segment in route]
    for claim in sorted(claims, key=lambda item: (item.predicate, item.id)):
        table.add_row(
            claim.predicate,
            json.dumps(claim.value, ensure_ascii=False),
            claim.segment,
            claim.valid.from_event or "—",
            claim.valid.to_event or "—",
            claim.assertion_mode,
        )
    console.print(table)


@app.command()
def conflicts(
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    worldline: Annotated[str | None, typer.Option("--worldline", "-w")] = None,
    as_of: Annotated[str | None, typer.Option(help="Explicit YYYY-MM-DD waiver evaluation date")] = None,
) -> None:
    """List active continuity errors and warnings."""
    try:
        graph = _compile(project, as_of)
    except COMMAND_ERRORS as exc:
        _command_error("Conflict query", exc)
    if worldline is not None:
        if not any(item.id == worldline for item in graph.definition.worldlines):
            console.print(f"[red]Unknown worldline: {worldline}[/red]")
            raise typer.Exit(2)
        graph.diagnostics = [item for item in graph.diagnostics if item.worldline in {None, worldline}]
    graph.diagnostics = [item for item in graph.diagnostics if not item.waived]
    _print_diagnostics(graph)


@app.command()
def why(
    identifier: Annotated[str, typer.Argument(help="Diagnostic fingerprint or code")],
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    as_of: Annotated[str | None, typer.Option(help="Explicit YYYY-MM-DD waiver evaluation date")] = None,
) -> None:
    """Explain a diagnostic and show its provenance."""
    try:
        graph = _compile(project, as_of)
    except COMMAND_ERRORS as exc:
        _command_error("Diagnostic query", exc)
    matches = [item for item in graph.diagnostics if item.fingerprint == identifier or item.code == identifier]
    if not matches:
        console.print(f"[yellow]No diagnostic matches {identifier!r}[/yellow]")
        raise typer.Exit(1)
    for diagnostic in matches:
        console.print(f"[bold]{diagnostic.code}[/bold] {diagnostic.message}")
        console.print(f"Fingerprint: {diagnostic.fingerprint}")
        if diagnostic.proof:
            console.print_json(json.dumps(diagnostic.proof, ensure_ascii=False))
        for span_id in diagnostic.evidence:
            span = graph.evidence_spans.get(span_id)
            if span:
                console.print(f"  {span.source_id}:{span.line_start}-{span.line_end}: {span.text.strip()}")


@app.command()
def waive(
    fingerprint: Annotated[str, typer.Argument(help="Exact diagnostic fingerprint")],
    reason: Annotated[str, typer.Option(help="Why this diagnostic is intentionally retained")],
    owner: Annotated[str, typer.Option(help="Person responsible for the waiver")],
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    expires: Annotated[str | None, typer.Option(help="Optional YYYY-MM-DD expiry")] = None,
) -> None:
    """Add an auditable, fingerprint-specific diagnostic waiver."""
    root = _root(project)
    try:
        graph = _compile(root)
    except COMMAND_ERRORS as exc:
        _command_error("Waiver", exc)
    if not any(item.fingerprint == fingerprint for item in graph.diagnostics):
        console.print(f"[red]Unknown diagnostic fingerprint: {fingerprint}[/red]")
        raise typer.Exit(2)
    try:
        append_waiver(root / "waivers.yaml", fingerprint, reason, owner, expires)
    except ValueError as exc:
        console.print(f"[red]Invalid waiver:[/red] {exc}")
        raise typer.Exit(2) from exc
    console.print(f"[green]Waived[/green] {fingerprint}")


@app.command()
def ingest(
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    fixture: Annotated[Path | None, typer.Option(help="Deterministic mock provider JSON fixture")] = None,
) -> None:
    """Run the provider-neutral proposal path with a deterministic mock provider."""
    try:
        target = run_mock_extraction(_root(project), _root(fixture) if fixture else None)
    except COMMAND_ERRORS as exc:
        _command_error("Ingest", exc)
    console.print(f"Proposal run: {target}")


@app.command()
def review(
    project: Annotated[Path, typer.Option("--project", "-p")] = Path("."),
    accept: Annotated[str | None, typer.Option(help="Accept one candidate ID")] = None,
    reject: Annotated[str | None, typer.Option(help="Reject one candidate ID")] = None,
    reviewer: Annotated[str, typer.Option()] = "local-user",
    note: Annotated[str, typer.Option()] = "",
) -> None:
    """List, accept or reject AI-generated candidates."""
    root = _root(project)
    if accept and reject:
        console.print("[red]Choose either --accept or --reject.[/red]")
        raise typer.Exit(2)
    if accept or reject:
        candidate_id = accept or reject
        assert candidate_id is not None
        decision = "accepted" if accept else "rejected"
        try:
            record = decide_candidate(root, candidate_id, decision, reviewer, note)
        except COMMAND_ERRORS as exc:
            _command_error("Review", exc)
        console.print_json(json.dumps(record, ensure_ascii=False))
        return

    try:
        candidates = list_candidates(root)
    except COMMAND_ERRORS as exc:
        _command_error("Review", exc)
    table = Table("ID", "Decision", "Kind", "Subject", "Predicate")
    for candidate in candidates:
        payload = candidate.get("payload", candidate)
        table.add_row(
            str(candidate["candidate_id"]),
            str(candidate["decision"]),
            str(candidate.get("kind", "claim")),
            str(payload.get("subject", "")),
            str(payload.get("predicate", "")),
        )
    console.print(table)


def _print_diagnostics(graph) -> None:
    table = Table()
    table.add_column("Severity", width=8, no_wrap=True)
    table.add_column("Code", no_wrap=True)
    table.add_column("Worldline", no_wrap=True)
    table.add_column("Message", overflow="fold")
    table.add_column("Fingerprint", width=12, no_wrap=True)
    for item in graph.diagnostics:
        severity = "waived" if item.waived else item.severity
        style = {"error": "red", "warning": "yellow", "note": "cyan", "waived": "dim"}[severity]
        table.add_row(
            f"[{style}]{severity}[/{style}]",
            item.code,
            item.worldline or "—",
            item.message,
            item.fingerprint[:12],
        )
    console.print(table)


def _print_summary(graph) -> None:
    console.print(
        f"[bold]CanonGraph {graph.build_hash[:12]}[/bold] — "
        f"[red]{graph.error_count} errors[/red], "
        f"[yellow]{graph.warning_count} warnings[/yellow], "
        f"{sum(item.waived for item in graph.diagnostics)} waived"
    )
