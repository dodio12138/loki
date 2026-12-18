"""Story Sifter：从事件流里增量识别"有故事性"的模式（参考 Felt / Winnow）。

模式由若干步骤组成。每一步按字段匹配事件，字段值可以是字面量，也可以是
"?变量"（第一次出现时绑定，之后必须一致）。sifter 维护部分匹配，所以
Loki 能在一个故事"走到一半"时就看见它，并决定要不要推一把。
"""

from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel, Field

from loki.protocol import Event, SifterHit

Where = Callable[[Event, dict[str, str]], bool]


class Step(BaseModel):
    types: list[str]
    match: dict[str, str] = Field(default_factory=dict)  # 字段 -> 字面量或 ?var
    min_gap: int = 0  # 距上一步至少多少 tick

    def try_match(self, e: Event, bindings: dict[str, str], last_tick: int | None) -> dict[str, str] | None:
        if e.type not in self.types:
            return None
        if last_tick is not None and e.tick - last_tick < self.min_gap:
            return None
        new = dict(bindings)
        for field, want in self.match.items():
            got = getattr(e, field, None)
            if got is None:
                return None
            if want.startswith("?"):
                bound = new.get(want)
                if bound is None:
                    new[want] = got
                elif bound != got:
                    return None
            elif got != want:
                return None
        return new


class Pattern(BaseModel):
    name: str
    description: str
    steps: list[Step]
    window: int = 24 * 10  # 整个模式必须在多少 tick 内完成
    notify_at: int = 2  # 部分匹配进行到第几步时开始通报


class Partial(BaseModel):
    pattern: str
    bindings: dict[str, str]
    event_ids: list[str]
    start_tick: int
    last_tick: int


class Sifter:
    def __init__(self, patterns: list[Pattern]):
        self.patterns = {p.name: p for p in patterns}
        self.partials: list[Partial] = []
        self.completed: list[SifterHit] = []

    def feed(self, events: list[Event]) -> list[SifterHit]:
        """喂入新事件，返回本次新产生的通报（推进到通报线的部分匹配 + 完成的匹配）。"""
        hits: list[SifterHit] = []
        for e in events:
            if e.by_loki and e.type in ("whisper", "item_placed", "rumor_planted"):
                continue
            advanced: list[Partial] = []
            for part in list(self.partials):
                pat = self.patterns[part.pattern]
                if e.tick - part.start_tick > pat.window:
                    self.partials.remove(part)
                    continue
                step = pat.steps[len(part.event_ids)]
                b = step.try_match(e, part.bindings, part.last_tick)
                if b is None:
                    continue
                # 推进（原地推进，避免组合爆炸）
                part.bindings, part.last_tick = b, e.tick
                part.event_ids.append(e.id)
                advanced.append(part)
            for part in advanced:
                pat = self.patterns[part.pattern]
                n = len(part.event_ids)
                if n == len(pat.steps):
                    self.partials.remove(part)
                    hit = self._hit(pat, part, complete=True)
                    self.completed.append(hit)
                    hits.append(hit)
                elif n >= pat.notify_at:
                    hits.append(self._hit(pat, part, complete=False))
            # 新的起点
            for pat in self.patterns.values():
                b = pat.steps[0].try_match(e, {}, None)
                if b is None:
                    continue
                if any(p.pattern == pat.name and p.bindings == b for p in self.partials):
                    continue
                if any(p.pattern == pat.name and e.id in p.event_ids for p in self.partials):
                    continue
                part = Partial(pattern=pat.name, bindings=b, event_ids=[e.id],
                               start_tick=e.tick, last_tick=e.tick)
                if len(pat.steps) == 1:
                    hit = self._hit(pat, part, complete=True)
                    self.completed.append(hit)
                    hits.append(hit)
                else:
                    self.partials.append(part)
        return hits

    def open_partials(self) -> list[SifterHit]:
        out = []
        for part in self.partials:
            pat = self.patterns[part.pattern]
            if len(part.event_ids) >= pat.notify_at:
                out.append(self._hit(pat, part, complete=False))
        return out

    @staticmethod
    def _hit(pat: Pattern, part: Partial, complete: bool) -> SifterHit:
        return SifterHit(
            pattern=pat.name, description=pat.description,
            progress=f"{len(part.event_ids)}/{len(pat.steps)}", complete=complete,
            bindings={k.lstrip("?"): v for k, v in part.bindings.items()},
            event_ids=list(part.event_ids),
        )

    # ---------------------------------------------------------- 持久化
    def state(self) -> dict[str, Any]:
        return {"partials": [p.model_dump() for p in self.partials],
                "completed": [h.model_dump() for h in self.completed]}

    def restore(self, state: dict[str, Any]) -> None:
        self.partials = [Partial.model_validate(p) for p in state.get("partials", [])]
        self.completed = [SifterHit.model_validate(h) for h in state.get("completed", [])]


def patterns_from_pack(raw: list[dict[str, Any]]) -> list[Pattern]:
    return [Pattern.model_validate(p) for p in raw]
