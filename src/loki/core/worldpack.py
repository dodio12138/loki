"""World Pack：一个世界的设定、基调、母题、故事模式和 T0 规则。换 Pack 就换世界观。"""

from __future__ import annotations

import json
from importlib import resources
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class LoreEntry(BaseModel):
    keys: list[str]
    text: str


class Rule(BaseModel):
    name: str
    when: list[list[Any]]
    do: list[dict[str, Any]] = Field(default_factory=list)
    escalate: str | None = None
    note: str = ""


class WorldPack(BaseModel):
    id: str
    title: str
    tone: str
    canon: list[str]
    motifs: list[str]
    lore: list[LoreEntry]
    sifter_patterns: list[dict[str, Any]]
    rules: list[Rule]

    def lore_for(self, text_or_ids: set[str], budget: int = 4) -> list[str]:
        """Lorebook 式按需注入：命中关键词的条目才进上下文。"""
        hits = []
        for entry in self.lore:
            if any(any(k in s for s in text_or_ids) for k in entry.keys):
                hits.append(entry.text)
        return hits[:budget]

    @classmethod
    def load(cls, name_or_path: str) -> "WorldPack":
        p = Path(name_or_path)
        if p.exists():
            raw = p.read_text(encoding="utf-8")
        else:
            raw = resources.files("loki.packs").joinpath(f"{name_or_path}.json").read_text(encoding="utf-8")
        return cls.model_validate(json.loads(raw))
