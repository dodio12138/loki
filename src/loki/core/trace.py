"""因果追溯：从一个事件沿 causes 往回走，直到世界自己的根因。

事件 --causes--> 事件 / beat_id / wake_id
beat_id ----> 所属的唤醒（wake）
wake --caused_by--> 触发它的事件、完成的故事模式包含的事件

这是 SimGrammar「causal why-query」的地基：回答"为什么"时，每一句都能指到日志里的记录。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class Tracer:
    def __init__(self, run_dir: str | Path):
        d = Path(run_dir)
        state = json.loads((d / "loki_state.json").read_text(encoding="utf-8"))
        self.events: dict[str, dict[str, Any]] = {e["id"]: e for e in state["memory"]["chronicle"]}
        self.wakes: dict[str, dict[str, Any]] = {}
        self.beats: dict[str, tuple[str, dict[str, Any]]] = {}
        wakes_path = d / "wakes.jsonl"
        if wakes_path.exists():
            for line in wakes_path.read_text(encoding="utf-8").splitlines():
                rec = json.loads(line)
                self.wakes[rec["wake_id"]] = rec
                for b in (rec.get("decision") or {}).get("beats", []):
                    self.beats[b["id"]] = (rec["wake_id"], b)
        self.names: dict[str, str] = {}
        world_path = d / "world.json"
        if world_path.exists():
            w = json.loads(world_path.read_text(encoding="utf-8"))
            self.names = {k: v["name"] for k, v in {**w["npcs"], **w["locations"]}.items()}
            self.names.update({k: v["name"] for k, v in w["clocks"].items()})
            self.names["player"] = "玩家"

    def n(self, eid: str | None) -> str:
        return self.names.get(eid or "", eid or "")

    def find_last(self, type: str | None = None, by_loki: bool | None = None) -> str | None:
        for e in reversed(list(self.events.values())):
            if type and e["type"] != type:
                continue
            if by_loki is not None and bool(e.get("by_loki")) != by_loki:
                continue
            return e["id"]
        return None

    def describe_event(self, e: dict[str, Any]) -> str:
        day, hour = e["tick"] // 24 + 1, e["tick"] % 24
        bits = [f"{e['id']} 第{day}天{hour:02d}时 {e['type']}"]
        if e.get("actor"):
            bits.append(f"行动者={self.n(e['actor'])}")
        if e.get("target"):
            bits.append(f"对象={self.n(e['target'])}")
        data = e.get("data") or {}
        for k in ("line", "rumor", "content", "text", "reason", "desc", "name"):
            if k in data:
                bits.append(f"「{str(data[k])[:40]}」")
                break
        if e.get("by_loki"):
            bits.append("[Loki]")
        return " ".join(bits)

    def trace(self, start: str, max_depth: int = 12) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()

        def walk(node: str, depth: int) -> None:
            pad = "  " * depth + ("← " if depth else "")
            if node in seen:
                out.append(f"{pad}{node}（见上）")
                return
            if depth > max_depth:
                out.append(f"{pad}…")
                return
            seen.add(node)
            if node in self.events:
                e = self.events[node]
                out.append(pad + self.describe_event(e))
                for c in e.get("causes", []):
                    walk(c, depth + 1)
            elif node in self.beats:
                wake_id, b = self.beats[node]
                out.append(f"{pad}Beat {node} [{b['kind']}] {b['summary']}")
                walk(wake_id, depth + 1)
            elif node in self.wakes:
                r = self.wakes[node]
                trig = ", ".join(t["type"] + (f"({t['ref']})" if t.get("ref") else "") for t in r["triggers"])
                intent = (r.get("decision") or {}).get("intent", "")
                out.append(f"{pad}唤醒 {node} [{r['tier']}·{r['backend']}] 触发：{trig}" + (f" → 意图：{intent}" if intent else ""))
                for c in r.get("caused_by", []):
                    walk(c, depth + 1)
            else:
                out.append(f"{pad}{node}（日志里找不到）")

        walk(start, 0)
        return out
