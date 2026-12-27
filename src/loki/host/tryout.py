"""真模型试跑：花钱，所以有上限。跑完用 rehearse.audit 查账，并把每句台词和它的依据并排列出来给人读。

    python -m loki.host.tryout --seeds 21 --cap 3
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path
from typing import Any

from loki.backends.base import BackendError
from loki.backends.deepseek import DeepSeekBackend
from loki.host.rehearse import audit
from loki.host.render import render
from loki.host.session import RunConfig, Session

PRICE = (0.30 * 7.3, 1.20 * 7.3)  # deepseek-flash 每百万 token，高峰价折人民币；不算缓存折扣，宁可算多


class Spent(RuntimeError):
    """到上限了。不是 BackendError，不会被当成普通失败换成假模型接着跑。"""


class CappedDeepSeek(DeepSeekBackend):
    def __init__(self, purse: Path, cap: float, soft: bool = False):
        super().__init__("deepseek-flash", thinking=False)
        self.purse, self.cap = purse, cap
        self.soft = soft  # 有人在玩：到上限就换假模型接着玩，不把局打断
        purse.parent.mkdir(parents=True, exist_ok=True)
        self.cost = sum(json.loads(x)["cost"] for x in purse.read_text(encoding="utf-8").splitlines()) if purse.exists() else 0.0

    def _post(self, body: dict) -> dict:
        if self.cost >= self.cap and self.soft:
            raise BackendError(f"到花费上限了（约 {self.cost:.2f} 元）")
        if self.cost >= self.cap:
            raise Spent(f"已经花了约 {self.cost:.2f} 元")
        for n in range(3):
            try:
                r = super()._post(body)
                break
            except OSError as e:
                if n == 2:
                    raise BackendError(f"网络断开：{e}") from e
                time.sleep(2 * n + 1)
        u = r.get("usage") or {}
        c = (u.get("prompt_tokens", 0) * PRICE[0] + u.get("completion_tokens", 0) * PRICE[1]) / 1e6
        self.cost += c
        with self.purse.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"cost": c, "in": u.get("prompt_tokens"), "out": u.get("completion_tokens")}) + "\n")
        return r


def read_through(s: Session) -> list[str]:
    """玩家看到的整局，台词后面附上依据，方便人核对。"""
    led, w, out = s.loki.ledger, s.world, []
    assert led is not None
    for e in s.loki.memory.chronicle:
        line = render(w, e)
        if not line or e.type in ("npc_arrives", "weather", "wait"):
            continue
        note = ""
        if e.data.get("mode"):
            m = led.memo(e.data.get("basis") or "")
            note = f"   〔{e.data['mode']}" + (f" {m.id} {m.text}" if m else "") + "〕"
        out.append(f"t{e.tick} {line}{note}")
    out += ["", f"真相 {w.case.favorite}，结局 {w.case.ending}" if w.case else "", *s.epilogue(), "", "线程："]
    out += [f"[{t.status}] {t.id} {t.desc} | {' / '.join(t.progress)}" for t in s.loki.memory.threads.values()]
    out += ["新事实："] + [f"{f.id} {f.text}（{f.known_by}，{f.thread or f.item}，{'收于 ' + f.settled if f.settled else '没收'}）" for f in led.facts.values()]
    return out


def play(seed: int, out: Path, cap: float) -> dict[str, Any]:
    b = CappedDeepSeek(out / "spent.jsonl", cap)
    d = out / f"s{seed}"
    s = Session(RunConfig(seed=seed, case="lighthouse", grounded=True, backend="deepseek"), d, backends={"T1": b, "T2": b, "T3": b})
    while not s.over and s.ticks_done < 200:
        s.step()
    s.finish()
    bad, n = audit(s)
    recs = [json.loads(x) for x in (d / "wakes.jsonl").read_text(encoding="utf-8").splitlines()]
    outs = [json.loads(x) for x in (d / "journal.jsonl").read_text(encoding="utf-8").splitlines()]
    outs = [x for x in outs if x["k"] == "model"]
    asked = sum(x.get("drafted", 0) for x in outs)  # 初稿里的台词
    kept = sum(v["verb"] == "npc_say" for r in recs for y in (r.get("decision") or {}).get("beats", []) for v in y["verbs"])
    (d / "read.txt").write_text("\n".join(read_through(s)), encoding="utf-8")
    return {"seed": seed, "bad": bad, "n": dict(n), "ending": s.world.case.ending if s.world.case else "", "backends": dict(Counter(x["backend"][:40] for x in outs)),
            "lines_proposed": asked, "lines_kept": kept, "rejections": [x for r in recs for x in r.get("rejections", [])], "cost": round(b.cost, 3), "dir": str(d)}


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--seeds", required=True, help="逗号分隔")
    a.add_argument("--cap", type=float, default=3.0, help="这个目录累计最多花几元")
    a.add_argument("--out", default="runs/tryout")
    q = a.parse_args()
    out = Path(q.out)
    out.mkdir(parents=True, exist_ok=True)
    for seed in map(int, q.seeds.split(",")):
        r = play(seed, out, q.cap)
        (out / f"s{seed}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v for k, v in r.items() if k != "rejections"}, ensure_ascii=False))
        for x in r["rejections"]:
            print("   退回", x[:150])


if __name__ == "__main__":
    main()
