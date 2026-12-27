"""分级大脑：T0 规则 → T1/T2 LLM 决策 → T3 后台反思。任何 LLM 失败都降级到 Mock。"""

from __future__ import annotations

from typing import Any, Callable

from pydantic import BaseModel

from loki.backends.base import Backend, BackendError
from loki.backends.mock import MockBackend
from loki.core import judge
from loki.core.journal import Journal, ReplaySource
from loki.core.masks import Mask
from loki.core.prompts import GROUNDED_RULES, system_prompt, system_prompt_small, user_prompt, user_prompt_small
from loki.core.rules import match_rule
from loki.core.worldpack import WorldPack
from loki.protocol import Beat, Decision, Reflection, VerbCall, WakeContext, llm_to_decision


class BrainResult(BaseModel):
    tier_used: str
    backend: str
    decision: Decision | None = None
    reflection: Reflection | None = None
    note: str = ""
    usage: dict[str, Any] | None = None
    verdicts: dict[str, str] = {}  # 审稿退回的：键见 judge.items


class Brain:
    def __init__(self, backends: dict[str, Backend], pack: WorldPack, mask: Mask,
                 llm_decision_model: type[BaseModel], journal: Journal | None = None,
                 replay: ReplaySource | None = None, grounded: bool = False):
        self.backends = backends
        self.pack = pack
        self.llm_model = llm_decision_model
        self.mock = MockBackend()
        self.journal = journal
        self.replay = replay
        self.grounded = grounded
        self.precheck: Callable[[dict[str, Any]], str | None] | None = None  # 程序那一关，改写前先问一遍
        self.judge_context: Callable[[Any], str] | None = None  # 记账模式下由 Loki 给：谁记得什么、真的发生过什么
        self.set_mask(mask)

    def set_mask(self, mask: Mask) -> None:
        self.mask = mask
        extra = "\n" + GROUNDED_RULES if self.grounded else ""
        self.system = system_prompt(mask, self.pack) + extra
        self.system_small = system_prompt_small(mask, self.pack) + extra

    def _backend(self, tier: str) -> Backend:
        return self.backends.get(tier) or self.mock

    def run(self, wake: WakeContext, facts: dict[str, Any]) -> BrainResult:
        tier = wake.tier
        note = ""
        if tier == "T0":
            trig = wake.triggers[0].type
            rule = match_rule(self.pack.rules, {**facts, "trigger": trig})
            if rule is None:
                return BrainResult(tier_used="T0", backend="rules", decision=Decision(intent="无规则命中"))
            if not rule.escalate:
                d = Decision(intent=rule.note, beats=[Beat(
                    id=f"{wake.wake_id}.r", kind="setup", summary=f"规则 {rule.name}",
                    verbs=[VerbCall(**c) for c in rule.do])] if rule.do else [])
                return BrainResult(tier_used="T0", backend=f"rule:{rule.name}", decision=d)
            tier = rule.escalate
            wake.tier = tier  # type: ignore[assignment]
            note = f"规则 {rule.name} 升级到 {tier}"

        if tier == "T3":
            return self._call(wake, "reflect", Reflection, note)
        return self._call(wake, "decide", self.llm_model, note)

    def _call(self, wake: WakeContext, task: str, out_model: type[BaseModel], note: str) -> BrainResult:
        kind = Reflection if task == "reflect" else Decision
        usage: dict[str, Any] | None = None
        if self.replay and self.replay.active(wake.tick):
            # 重放：不调用任何模型，直接用记录下来的输出
            rec = self.replay.model(wake.wake_id, wake.tick, task)
            result: BaseModel = kind.model_validate(rec["output"])
            used = rec["backend"]
            usage = rec.get("usage")
            verdicts, drafted = rec.get("verdicts") or {}, rec.get("drafted", 0)
            shown = f"replay({used})"
        else:
            backend = self._backend(wake.tier)
            # 提示词风格：full = 规则 + JSON 上下文；compact = 规则 + 文本行上下文（省 token）；
            # small = 精简规则 + 示例 + 文本行（本地小模型）
            style = getattr(backend, "prompt_style", None) or ("small" if getattr(backend, "compact_prompt", False) else "full")
            system = self.system_small if style == "small" else self.system
            user = (user_prompt if style == "full" else user_prompt_small)(wake, reflect=(task == "reflect"))
            try:
                out = backend.generate(task, wake, system, user, out_model)  # type: ignore[arg-type]
                used = backend.name
            except BackendError as e:
                out = self.mock.generate(task, wake, system, user, out_model)  # type: ignore[arg-type]
                used = f"mock(降级：{e})"
            usage = getattr(backend, "last_usage", None)
            if isinstance(out, kind):
                result = out
            elif task == "reflect":
                result = Reflection.model_validate(out.model_dump())
            else:
                result = llm_to_decision(out)
            shown = used
            drafted = len(judge.speech(result)) if self.grounded else 0
            verdicts = self._judge(backend, wake, result) if used == backend.name else {}
            verdicts = self._rewrite(backend, wake, result, verdicts)
        # 在校验之前记录：重放时校验器会在同一份输入上重新跑一遍
        if self.journal:
            self.journal.write("model", tick=wake.tick, wake_id=wake.wake_id, task=task,
                               tier=wake.tier, backend=used, usage=usage, output=result.model_dump(),
                               **({"verdicts": verdicts} if verdicts else {}), **({"drafted": drafted} if drafted else {}))
        if task == "reflect":
            return BrainResult(tier_used=wake.tier, backend=shown, reflection=result, note=note,  # type: ignore[arg-type]
                               usage=usage, verdicts=verdicts)
        return BrainResult(tier_used=wake.tier, backend=shown, decision=result, note=note,  # type: ignore[arg-type]
                           usage=usage, verdicts=verdicts)

    def _judge(self, backend: Backend, wake: WakeContext, result: Any, only: set[str] | None = None) -> dict[str, str]:
        """记账模式：再问一次模型，只挑没来历的。后端不会审（假模型）就跳过。"""
        todo = judge.items(result, only) if self.grounded else []
        if not todo or self.judge_context is None or not getattr(backend, "can_judge", False):
            return {}
        try:
            out = backend.generate("judge", wake, judge.SYSTEM, judge.prompt(todo, self.judge_context(result)), judge.Faults)  # type: ignore[arg-type]
            return judge.verdicts(todo, judge.Faults.model_validate(out.model_dump()))
        except BackendError as e:
            return {key: f"没审成（{str(e)[:30]}）" for key, _, _ in todo}

    def _rewrite(self, backend: Backend, wake: WakeContext, result: Any, verdicts: dict[str, str]) -> dict[str, str]:
        """被退的台词给一次改写的机会，改完再审。就地改 result，返回最后的退回名单。"""
        if not getattr(backend, "can_judge", False) or self.precheck is None or self.judge_context is None or not self.grounded:
            return verdicts
        says = judge.speech(result)
        back = [(k, a, why) for k, a in says.items() if (why := verdicts.get(k) or self.precheck(a))]
        if not back:
            return verdicts
        asked = "；".join(t.detail for t in wake.triggers if t.type == "player_probe")
        try:
            out = backend.generate("rewrite", wake, judge.REWRITE, judge.rewrite_prompt(back, self.judge_context(result), asked), judge.Lines)  # type: ignore[arg-type]
            new = {back[x.n - 1][0]: x for x in judge.Lines.model_validate(out.model_dump()).lines if 1 <= x.n <= len(back) and x.line.strip()}
        except (BackendError, ValueError):
            return verdicts
        for k, x in new.items():
            says[k].update(line=x.line, tone=x.tone, mode=x.mode, basis=x.basis)
        left = {k: v for k, v in verdicts.items() if k not in new}
        return {**left, **(self._judge(backend, wake, result, set(new)) if new else {})}
