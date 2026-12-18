"""Loki 的分层记忆。

Canon     正典（来自 World Pack，只读）
Chronicle 编年史：只追加的事件日志（真相层）
Threads   线程账本：开着的伏笔/悬念/承诺，带"债务"
Plants    线索账本：埋下的线索，是公平诡计的基础
Dossiers  档案：对每个实体的印象笔记
Legends   传说：反思产出的高层叙事，允许失真
Agenda    议程：Loki 自己的长期意图

整份记忆跟着存档序列化（save/load）。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import re

from pydantic import BaseModel, Field

from loki.protocol import Event


class Thread(BaseModel):
    id: str
    desc: str
    opened_tick: int
    payoff_by_tick: int | None = None
    status: str = "open"  # open / closed / abandoned
    progress: list[str] = Field(default_factory=list)

    def debt(self, now: int) -> float:
        """债务 = 已开时长 / 预计回收时长。>= 1 表示到期。"""
        age = now - self.opened_tick
        if self.payoff_by_tick is None:
            return age / 240
        span = max(1, self.payoff_by_tick - self.opened_tick)
        return age / span


class Plant(BaseModel):
    id: str
    desc: str
    tick: int
    beat_id: str
    item_id: str = ""
    revealed: bool = False


class Legend(BaseModel):
    text: str
    about: list[str]
    sources: list[str]
    tick: int
    distortion: float = 0.0


class LokiMemory(BaseModel):
    chronicle: list[Event] = Field(default_factory=list)
    threads: dict[str, Thread] = Field(default_factory=dict)
    plants: dict[str, Plant] = Field(default_factory=dict)
    dossiers: dict[str, list[str]] = Field(default_factory=dict)
    legends: list[Legend] = Field(default_factory=list)
    agenda: list[str] = Field(default_factory=list)
    alarms: list[dict[str, Any]] = Field(default_factory=list)  # Loki 给自己定的闹钟
    reflected_until: int = 0  # 上次反思覆盖到的 tick

    # ---------------------------------------------------------- 写
    def record(self, events: list[Event]) -> None:
        self.chronicle.extend(events)

    def note(self, entity: str, text: str, tick: int, keep: int = 12) -> None:
        notes = self.dossiers.setdefault(entity, [])
        text = re.sub(r"^(\s*\[t\d+\]\s*)+", "", text)  # 模型常把看到的时间戳前缀抄回来
        notes.append(f"[t{tick}] {text}")
        del notes[:-keep]

    def open_threads(self) -> list[Thread]:
        return [t for t in self.threads.values() if t.status == "open"]

    # ---------------------------------------------------------- 检索
    def retrieve(self, now: int, focus: set[str], k: int = 8, exclude: set[str] | None = None) -> list[Event]:
        """Generative Agents 式检索：近因 × 重要性 × 相关性。

        相关性在 MVP 里用实体重叠计算（不需要 embedding）；以后可以换成向量检索。
        """
        exclude = exclude or set()
        scored = []
        for e in self.chronicle:
            if e.id in exclude or e.importance < 0.3:
                continue
            recency = math.exp(-(now - e.tick) / 72)  # 约 3 天衰减到 1/e
            ents = {e.actor, e.target, e.location} - {None}
            relevance = 1.0 if ents & focus else 0.2
            scored.append((0.6 * recency + 1.0 * e.importance + 0.9 * relevance, e))
        scored.sort(key=lambda x: -x[0])
        return [e for _, e in scored[:k]]

    def recent(self, n: int = 12, min_importance: float = 0.1) -> list[Event]:
        return [e for e in self.chronicle if e.importance >= min_importance][-n:]

    def since(self, tick: int) -> list[Event]:
        return [e for e in self.chronicle if e.tick > tick]

    # ---------------------------------------------------------- 持久化
    def save(self, path: str | Path) -> None:
        Path(path).write_text(self.model_dump_json(indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str | Path) -> "LokiMemory":
        return cls.model_validate(json.loads(Path(path).read_text(encoding="utf-8")))
