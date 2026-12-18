"""事件溯源日志（参考 SimGrammar 的 event-sourced-sim-runtime 赌注）。

一局游戏里只有两种东西是非确定性的：
  1. 玩家的输入（交互式玩家；脚本玩家虽然确定，也照样记录，方便核对）
  2. 模型的输出（LLM 每次回答都可能不同）
其余一切（规则、RNG、校验、提交）都是确定性代码。所以只要把这两类输入按顺序
写进只追加的 journal，再加上每个 tick 的状态摘要，就能：
  - 重放：不调用任何模型，逐 tick 重建世界，并逐 tick 核对摘要
  - 分叉：从任意 tick 开始换面具、换后端、换玩家，继续往下跑
  - 回归：改了 Validator / 规则后，用同一批模型输出重放，看世界从哪一刻开始不同

记录格式（每行一个 JSON）：
  {"k":"header", ...运行参数}
  {"k":"player","tick":..,"fn":"choose"|"spare_or_kill","value":..}
  {"k":"model","tick":..,"wake_id":..,"task":"decide"|"reflect","backend":..,"output":{..}}
  {"k":"tick","tick":..,"world":<摘要>,"loki":<摘要>}
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from pathlib import Path
from typing import Any


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class Divergence(RuntimeError):
    """重放时发现与记录不一致。"""

    def __init__(self, tick: int, what: str):
        super().__init__(f"t{tick}: {what}")
        self.tick = tick
        self.what = what


class Journal:
    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None
        self.count = 0
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text("", encoding="utf-8")

    def write(self, kind: str, **data: Any) -> None:
        self.count += 1
        if self.path:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"k": kind, **data}, ensure_ascii=False, separators=(",", ":")) + "\n")

    @staticmethod
    def read(path: str | Path) -> list[dict[str, Any]]:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]


class ReplaySource:
    """从 journal 里按顺序吐出记录过的玩家输入和模型输出。

    until：只重放到这个 tick（含）。之后 active() 为 False，调用方切回实时。
    """

    def __init__(self, entries: list[dict[str, Any]], until: int | None = None):
        self.header = next((e for e in entries if e["k"] == "header"), {})
        self.player = deque(e for e in entries if e["k"] == "player")
        self.models = {e["wake_id"]: e for e in entries if e["k"] == "model"}
        self.ticks = {e["tick"]: e for e in entries if e["k"] == "tick"}
        self.last_tick = max(self.ticks) if self.ticks else 0
        self.until = self.last_tick if until is None else min(until, self.last_tick)
        self.models_used = 0
        self.players_used = 0

    def active(self, tick: int) -> bool:
        return tick <= self.until

    def next_player(self, tick: int, fn: str) -> Any:
        if not self.player:
            raise Divergence(tick, f"玩家输入已耗尽（需要 {fn}）")
        e = self.player.popleft()
        if e["tick"] != tick or e["fn"] != fn:
            raise Divergence(tick, f"玩家输入错位：记录是 t{e['tick']} {e['fn']}，实际需要 {fn}")
        self.players_used += 1
        return e["value"]

    def model(self, wake_id: str, tick: int, task: str) -> dict[str, Any]:
        e = self.models.get(wake_id)
        if e is None:
            raise Divergence(tick, f"没有 {wake_id} 的模型输出记录（唤醒序列已经分叉）")
        if e["tick"] != tick or e["task"] != task:
            raise Divergence(tick, f"{wake_id} 错位：记录是 t{e['tick']} {e['task']}，实际是 t{tick} {task}")
        self.models_used += 1
        return e

    def expected(self, tick: int) -> dict[str, Any] | None:
        return self.ticks.get(tick)
