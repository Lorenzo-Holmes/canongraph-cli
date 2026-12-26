from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProjectPaths:
    root: Path

    @property
    def config(self) -> Path:
        return self.root / "canon.toml"

    @property
    def canon(self) -> Path:
        return self.root / "canon"

    @property
    def sources(self) -> Path:
        return self.root / "sources"

    @property
    def proposals(self) -> Path:
        return self.root / "proposals"

    @property
    def work(self) -> Path:
        return self.root / ".canongraph"

    @property
    def builds(self) -> Path:
        return self.root / "build"

    @property
    def waivers(self) -> Path:
        return self.root / "waivers.yaml"

    def ensure(self) -> None:
        for path in (self.canon, self.sources, self.proposals, self.work, self.builds):
            path.mkdir(parents=True, exist_ok=True)
