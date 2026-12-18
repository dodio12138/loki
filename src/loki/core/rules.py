"""T0 规则层（参考 Valve 的动态对话系统）：事实表 + 条件匹配，最具体的规则胜出。

不调用 LLM，确定、便宜、可预测。处理掉大部分例行唤醒。
"""

from __future__ import annotations

from typing import Any

from loki.core.worldpack import Rule


def _test(fact: Any, op: str, value: Any) -> bool:
    if fact is None:
        return False
    try:
        if op == "==":
            return fact == value
        if op == "!=":
            return fact != value
        if op == ">=":
            return fact >= value
        if op == "<=":
            return fact <= value
        if op == ">":
            return fact > value
        if op == "<":
            return fact < value
        if op == "in":
            return fact in value
        if op == "mod":
            m, r = value
            return fact % m == r
    except TypeError:
        return False
    raise ValueError(f"未知运算符 {op}")


def match_rule(rules: list[Rule], facts: dict[str, Any]) -> Rule | None:
    best: Rule | None = None
    for rule in rules:
        if all(_test(facts.get(k), op, v) for k, op, v in rule.when):
            if best is None or len(rule.when) > len(best.when):
                best = rule
    return best
