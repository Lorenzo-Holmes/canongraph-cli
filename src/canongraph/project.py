from __future__ import annotations

import json
from pathlib import Path

import yaml

from .paths import ProjectPaths


def init_project(root: Path, name: str, force: bool = False) -> ProjectPaths:
    paths = ProjectPaths(root)
    paths.ensure()
    if any(paths.canon.iterdir()) and not force:
        raise FileExistsError(f"Canon directory is not empty: {paths.canon}")

    paths.config.write_text(
        f"[project]\nname = {json.dumps(name, ensure_ascii=False)}\nschema = \"canongraph/v0\"\n",
        encoding="utf-8",
    )
    files = {
        "project.yaml": {"schema_version": "canongraph/v0", "project": {"name": name}},
        "segments.yaml": {"segments": [{"id": "seg.main", "label": "Main continuity"}]},
        "worldlines.yaml": {"worldlines": [{"id": "main", "route": ["seg.main"]}]},
        "predicates.yaml": {
            "predicates": [
                {
                    "id": "located_at",
                    "subject_kinds": ["character"],
                    "value_type": "entity",
                    "value_kinds": ["location"],
                    "cardinality": "one",
                    "temporal": "state",
                }
            ]
        },
        "entities.yaml": {"entities": []},
        "events.yaml": {"events": [], "temporal_constraints": []},
        "claims.yaml": {"claims": []},
        "sources.yaml": {"sources": []},
    }
    for filename, payload in files.items():
        (paths.canon / filename).write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    paths.waivers.write_text("waivers: []\n", encoding="utf-8")
    return paths
