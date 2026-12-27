from __future__ import annotations

from typing import Any, Literal, Protocol

from pydantic import BaseModel

from loki.protocol import WakeContext

Task = Literal["decide", "reflect", "judge", "rewrite"]


class BackendError(RuntimeError):
    pass


class Backend(Protocol):
    name: str

    def generate(
        self, task: Task, wake: WakeContext, system: str, user: str, out_model: type[BaseModel]
    ) -> BaseModel: ...


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """把 $defs/$ref 展开成内联结构（非递归 schema）。小模型和语法约束解码器更好处理。"""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].split("/")[-1]
                return walk(defs[name])
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(x) for x in node]
        return node

    return walk(schema)


def lenient_decision(data: dict[str, Any]):
    """严格 schema 校验失败时的退路：逐个 Beat、逐个字段地收，坏的丢掉，好的留下。
    动词名写错的 Beat 仍会进来，由校验器按 Beat 丢弃并记一条意见——不再因为一个错字整次作废。"""
    from pydantic import ValidationError

    from loki.protocol import Beat, Decision, DossierNote, ScheduleItem, ThreadOp

    def items(key: str, model: type[BaseModel]) -> list:
        out = []
        for x in data.get(key) or []:
            try:
                out.append(model.model_validate(x))
            except ValidationError:
                pass
        return out

    beats = []
    for b in data.get("beats") or []:
        if isinstance(b, dict):
            b = {"plants": [], "uses_plants": [], "summary": "", **b}
            try:
                beats.append(Beat.model_validate(b))
            except ValidationError:
                pass
    return Decision(
        intent=str(data.get("intent", "")), beats=beats, whisper=str(data.get("whisper", "") or ""),
        thread_ops=items("thread_ops", ThreadOp), dossier_notes=items("dossier_notes", DossierNote),
        agenda=[str(a) for a in data.get("agenda") or []], schedule=items("schedule", ScheduleItem),
        rationale=str(data.get("rationale", "")),
    )
