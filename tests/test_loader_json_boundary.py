from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from canongraph.errors import ProjectLoadError
from canongraph.loader import load_definition_file


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        (
            "project:\n  value: !!set\n    beta: null\n    alpha: null\n",
            'value at $["project"]["value"] has unsupported type set',
        ),
        (
            "project:\n  value: !!binary |\n    SGVsbG8=\n",
            'value at $["project"]["value"] has unsupported type bytes',
        ),
        (
            "project:\n  value: 2026-08-20\n",
            'value at $["project"]["value"] has unsupported type date',
        ),
        (
            "project:\n  value: !!pairs\n    - alpha: 1\n",
            'value at $["project"]["value"][0] has unsupported type tuple',
        ),
        (
            "project:\n  value:\n    7: seven\n",
            'mapping key at $["project"]["value"] must be a string; got int',
        ),
    ],
)
def test_yaml_only_values_are_rejected_recursively(
    tmp_path: Path,
    document: str,
    expected: str,
) -> None:
    path = tmp_path / "invalid.yaml"
    path.write_text(document, encoding="utf-8")

    with pytest.raises(ProjectLoadError) as caught:
        load_definition_file(path)

    assert str(caught.value) == f"Invalid value in {path}: {expected}"


@pytest.mark.parametrize(
    ("suffix", "document", "number"),
    [
        (".json", '{"project":{"value":NaN}}', "NaN"),
        (".json", '{"project":{"value":Infinity}}', "Infinity"),
        (".json", '{"project":{"value":-Infinity}}', "-Infinity"),
        (".json", '{"project":{"value":1e999}}', "Infinity"),
        (".yaml", "project:\n  value: .nan\n", "NaN"),
        (".yaml", "project:\n  value: .inf\n", "Infinity"),
        (".yaml", "project:\n  value: -.inf\n", "-Infinity"),
    ],
)
def test_non_finite_numbers_are_rejected_as_non_standard_json(
    tmp_path: Path,
    suffix: str,
    document: str,
    number: str,
) -> None:
    path = tmp_path / f"invalid{suffix}"
    path.write_text(document, encoding="utf-8")

    with pytest.raises(ProjectLoadError) as caught:
        load_definition_file(path)

    assert str(caught.value) == (
        f'Invalid value in {path}: non-finite number at $["project"]["value"]: '
        f"{number}"
    )


def test_ordinary_yaml_json_data_model_is_preserved(tmp_path: Path) -> None:
    path = tmp_path / "valid.yaml"
    path.write_text(
        "project:\n"
        "  title: Canon\n"
        "  enabled: true\n"
        "  count: 2\n"
        "  ratio: 1.5\n"
        "  optional: null\n"
        "  values: [alpha, 3, false]\n",
        encoding="utf-8",
    )

    assert load_definition_file(path) == {
        "project": {
            "title": "Canon",
            "enabled": True,
            "count": 2,
            "ratio": 1.5,
            "optional": None,
            "values": ["alpha", 3, False],
        }
    }


def test_cyclic_yaml_alias_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "cyclic.yaml"
    path.write_text("project:\n  value: &loop [*loop]\n", encoding="utf-8")

    with pytest.raises(ProjectLoadError) as caught:
        load_definition_file(path)

    assert str(caught.value) == (
        f'Invalid value in {path}: cyclic container reference at '
        '$["project"]["value"][0]'
    )


def test_yaml_set_error_is_independent_of_python_hash_seed(tmp_path: Path) -> None:
    path = tmp_path / "set.yaml"
    path.write_text(
        "project:\n  value: !!set\n    beta: null\n    alpha: null\n",
        encoding="utf-8",
    )
    repository = Path(__file__).resolve().parents[1]
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "from canongraph.errors import ProjectLoadError\n"
        "from canongraph.loader import load_definition_file\n"
        "try:\n"
        "    load_definition_file(Path(sys.argv[1]))\n"
        "except ProjectLoadError as exc:\n"
        "    print(exc)\n"
    )
    outputs: list[str] = []
    for seed in ("1", "7", "8675309"):
        environment = os.environ.copy()
        environment["PYTHONHASHSEED"] = seed
        existing_pythonpath = environment.get("PYTHONPATH")
        environment["PYTHONPATH"] = os.pathsep.join(
            filter(None, (str(repository / "src"), existing_pythonpath))
        )
        completed = subprocess.run(
            [sys.executable, "-c", script, str(path)],
            check=True,
            capture_output=True,
            text=True,
            env=environment,
        )
        outputs.append(completed.stdout.strip())

    assert outputs == [outputs[0]] * len(outputs)
    assert outputs[0].endswith(
        'value at $["project"]["value"] has unsupported type set'
    )
