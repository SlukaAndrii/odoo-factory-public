"""Factory configuration (factory.toml). Control zone."""
from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Config:
    root: Path
    data: dict = field(default_factory=dict)

    @classmethod
    def load(cls, root: Path, name: str = "factory.toml") -> "Config":
        root = Path(root).resolve()
        with open(root / name, "rb") as fh:
            return cls(root=root, data=tomllib.load(fh))

    def path(self, key: str) -> Path:
        return self.root / self.data["factory"][key]

    @property
    def limits(self) -> dict:
        return self.data["limits"]

    @property
    def agent(self) -> dict:
        return self.data["agent"]

    @property
    def review_passes(self) -> list[str]:
        return list(self.data.get("review", {}).get("passes", ["spec", "general"]))

    @property
    def docker(self) -> dict:
        return self.data.get("docker", {})

    @property
    def adapter(self) -> str:
        return self.data["factory"]["adapter"]
