from __future__ import annotations

import shutil
from pathlib import Path

from typer.testing import CliRunner

from canongraph.cli import app


ROOT = Path(__file__).parents[1]
HARBOR = ROOT / "examples" / "harbor-9"
runner = CliRunner()


def test_cli_init_validate_and_build_clean_project(tmp_path: Path) -> None:
    project = tmp_path / "clean"
    result = runner.invoke(app, ["init", str(project), "--name", "Clean"])
    assert result.exit_code == 0, result.output
    assert runner.invoke(app, ["validate", "--project", str(project)]).exit_code == 0
    build = runner.invoke(app, ["build", "--project", str(project)])
    assert build.exit_code == 0, build.output
    assert (project / "build" / "LATEST").exists()


def test_cli_separates_structural_validation_from_continuity_check(tmp_path: Path) -> None:
    project = tmp_path / "harbor"
    shutil.copytree(HARBOR, project, ignore=shutil.ignore_patterns("build", ".canongraph"))
    validate = runner.invoke(app, ["validate", "--project", str(project)])
    check = runner.invoke(app, ["check", "--project", str(project), "--no-write"])
    assert validate.exit_code == 0, validate.output
    assert check.exit_code == 1
    assert "5 errors" in check.output


def test_cli_rejects_implicit_or_invalid_waiver_dates() -> None:
    result = runner.invoke(
        app,
        ["validate", "--project", str(HARBOR), "--as-of", "today"],
    )
    assert result.exit_code == 2
    assert "YYYY-MM-DD" in result.output


def test_query_commands_report_normal_input_errors_without_tracebacks(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    invocations = [
        ["report", "--project", str(missing)],
        ["timeline", "--worldline", "main", "--project", str(missing)],
        ["diff", str(missing / "left"), str(missing / "right")],
    ]
    for arguments in invocations:
        result = runner.invoke(app, arguments)
        assert result.exit_code == 2, result.output
        assert "failed:" in result.output
        assert "Traceback" not in result.output

    left = tmp_path / "left.json"
    right = tmp_path / "right.json"
    left.write_text("[]\n", encoding="utf-8")
    right.write_text("{}\n", encoding="utf-8")
    malformed = runner.invoke(app, ["diff", str(left), str(right)])
    assert malformed.exit_code == 2, malformed.output
    assert "Build graph must be a JSON object" in malformed.output
    assert "Traceback" not in malformed.output
