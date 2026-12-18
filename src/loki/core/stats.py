"""一局的量化指标：用于不同后端 / 面具 / 模型之间对比。"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any


def run_stats(run_dir: str | Path) -> dict[str, Any]:
    d = Path(run_dir)
    wakes = [json.loads(line) for line in (d / "wakes.jsonl").read_text(encoding="utf-8").splitlines()]
    state = json.loads((d / "loki_state.json").read_text(encoding="utf-8"))
    mem = state["memory"]
    ticks = [w["tick"] for w in wakes]
    span_h = (max(ticks) - min(ticks) + 1) if ticks else 0

    llm = [w for w in wakes if w["tier"] != "T0"]
    backends = Counter(w["backend"].split("(")[0] if not w["backend"].startswith("mock(降级") else "mock(降级)"
                       for w in llm)
    fallbacks = [w for w in llm if "降级" in w["backend"]]
    usage = [w["usage"] for w in llm if w.get("usage")]
    secs = [u["seconds"] for u in usage if u.get("seconds") is not None]
    tin = sum(u.get("input_tokens") or 0 for u in usage)
    tout = sum(u.get("output_tokens") or 0 for u in usage)

    proposed = kept = 0
    kinds: Counter[str] = Counter()
    rejections: Counter[str] = Counter()
    verbs_ok = verbs_fail = 0
    whispers = 0
    for w in wakes:
        dec = w.get("decision")
        if not dec:
            continue
        kept += len(dec["beats"])
        kinds.update(b["kind"] for b in dec["beats"])
        rej = w.get("rejections") or []
        dropped = [r for r in rej if r.startswith("丢弃 Beat")]
        proposed += len(dec["beats"]) + len(dropped)
        for r in rej:
            rejections[r.split("：")[1].split(" ")[0] if "：" in r else r[:20]] += 1
        for r in w.get("receipts") or []:
            if r["ok"]:
                verbs_ok += 1
            else:
                verbs_fail += 1
        whispers += bool(dec.get("whisper"))

    plants = mem["plants"].values()
    threads = mem["threads"].values()
    return {
        "游戏小时": span_h,
        "唤醒": dict(Counter(w["tier"] for w in wakes)),
        "LLM 唤醒": len(llm),
        "后端": dict(backends),
        "降级到 Mock": len(fallbacks),
        "降级原因（前 3）": [w["backend"][:90] for w in fallbacks[:3]],
        "平均延迟 s": round(sum(secs) / len(secs), 1) if secs else None,
        "最大延迟 s": max(secs) if secs else None,
        "token 输入/输出": [tin, tout],
        "每游戏日 token": round((tin + tout) / max(1, span_h / 24)),
        "Beat 提议/保留": [proposed, kept],
        "Beat 保留率": round(kept / proposed, 2) if proposed else None,
        "Beat 类型": dict(kinds),
        "校验意见": dict(rejections.most_common(6)),
        "动词回执 成功/失败": [verbs_ok, verbs_fail],
        "低语次数": whispers,
        "线索 埋下/揭示": [len(list(plants)), sum(p["revealed"] for p in mem["plants"].values())],
        "线程 开/关/弃": [len(list(threads)), sum(t["status"] == "closed" for t in mem["threads"].values()),
                       sum(t["status"] == "abandoned" for t in mem["threads"].values())],
        "传说": len(mem["legends"]),
    }
