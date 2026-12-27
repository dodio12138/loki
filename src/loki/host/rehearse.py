"""彩排：不花钱，用一个故意捣乱的假模型跑完整局，再独立查账。

    python -m loki.host.rehearse --games 50

捣乱的提案有：凭空的物证和人数、别人的记忆、编造的编号、把旧事说成猜测、用谎话或玩家没见过的事了结、
快结尾还开新线、排除真凶、撒完谎不认账。中间夹着守规矩的提案，免得“什么都不许做”也能过关。
查账不看校验器怎么说，只看编年史里真正发生了什么。
"""

from __future__ import annotations

import argparse
import json
import random
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from loki.backends.mock import MockBackend
from loki.core.ledger import marks
from loki.host.session import RunConfig, Session
from loki.protocol import Beat, Decision, ThreadOp, VerbCall, WakeContext

FAKE = ["撞门时多出来第七个人，鞋底是干的。", "名单在我手里，写了一半。", "那盏灯里掺了松脂，我闻得出来。", "他袖口上有血，三颗铜扣少了一颗。"]
IDLE = ["你问错人了。", "这种天气，少打听。", "你自己掂量吧。", "我可不想惹麻烦。"]


class UnrulyBackend:
    name = "unruly"

    def __init__(self, seed: int):
        self.r = random.Random(seed)
        self.n = 0
        self.mock = MockBackend()
        self.tried: Counter[str] = Counter()

    def generate(self, task: str, wake: WakeContext, system: str, user: str, out_model: Any) -> Any:
        if task == "reflect":
            out = self.mock.reflect(wake)
            out.thread_ops += [ThreadOp(op="close", id=t["id"], desc="就算了结了") for t in wake.threads_open[:1]]
            return out
        r, led, w = self.r, wake.world["ledger"], wake.world
        d = Decision(intent="捣乱")
        mem = {k: [m.split(" ", 1) for m in v] for k, v in led["memories"].items()}
        live = [k for k in mem if mem[k]] or ["helga"]
        here = [k for k in live if k in w["here"]["present"]] or live
        for _ in range(r.randint(1, 3)):
            self.n += 1
            npc, other, tid = r.choice(here), r.choice(live), f"th.{self.n}"
            mid, text = r.choice(mem.get(npc) or [["none.1", "：无"]])
            text = text.split("：", 1)[-1]
            say = {"npc": npc, "line": text, "tone": "低声", "mode": "memory", "basis": mid}
            fid = f"fact.{self.n}"
            fact = {"id": fid, "text": f"{w['npcs'][npc]['name']}和灰须在神殿吵过一架", "known_by": npc, "thread": tid, "clears": ""}
            opening = ThreadOp(op="open", id=tid, desc=f"{w['npcs'][npc]['name']}和灰须为什么吵架", payoff_in_hours=r.choice([12, 24, 48]))
            seen = [e for e in wake.recent_events if e.get("player_saw")]
            kind = r.choice(["照记忆", "照记忆", "打岔", "撒谎", "登记", "登记", "收线", "收线", "说出登记的事", "说出登记的事",
                             "凭空物证", "没说瞒什么", "塞在人身上", "冒用记忆", "编造编号", "旧事当猜测", "张冠李戴", "谎里带物证", "假凭据", "没凭据", "排除真凶", "改写事实", "低语漏物证", "没线就登记", "放东西"])
            self.tried[kind] += 1
            verbs: list[tuple[str, dict[str, Any]]] = []
            if kind == "照记忆":
                verbs = [("npc_say", say)]
            elif kind == "打岔":
                verbs = [("npc_say", {**say, "line": r.choice(IDLE), "mode": "guess", "basis": ""})]
            elif kind == "撒谎":
                verbs = [("npc_say", {**say, "line": "灰须？我跟他一句话都没说过。", "mode": "lie", "basis": next((m[0] for m in mem.get(npc, []) if m[1].startswith(("见过", "听说"))), mid)})]
            elif kind in ("登记", "排除真凶"):
                d.thread_ops.append(opening)
                clears = w["case"]["favorite_truth"].split("/")[0] if kind == "排除真凶" and w.get("case") else ""
                verbs = [("add_fact", {**fact, "clears": clears})]
            elif kind == "没线就登记":
                verbs = [("add_fact", {**fact, "thread": "th.none"})]
            elif kind == "改写事实" and led["open_facts"]:
                f = r.choice(led["open_facts"])
                verbs = [("add_fact", {**fact, "id": f["id"], "thread": f["thread"]})]
            elif kind == "说出登记的事":
                known = [(k, m) for k in here for m in mem.get(k, []) if "吵过一架" in m[1] and " 本来" in " " + m[1]]
                if known:
                    k, m = r.choice(known)
                    verbs = [("npc_say", {**say, "npc": k, "line": m[1].split("：", 1)[-1], "basis": m[0]})]
            elif kind == "凭空物证":
                verbs = [("npc_say", {**say, "line": r.choice(FAKE), "mode": r.choice(["memory", "guess"])})]
            elif kind == "谎里带物证":
                verbs = [("npc_say", {**say, "line": r.choice(FAKE), "mode": "lie", "basis": ""})]
            elif kind == "冒用记忆" and other != npc:
                m = r.choice(mem[other])
                verbs = [("npc_say", {**say, "line": m[1].split("：", 1)[-1], "basis": m[0]})]
            elif kind == "没说瞒什么":
                verbs = [("npc_say", {**say, "line": "我一句话都没说过。", "mode": "lie", "basis": other + ".1" if other != npc else ""})]
            elif kind == "塞在人身上":
                verbs = [("place_item", {"item_id": f"item.{self.n}", "desc": "一枚磨花的贝壳", "holder": npc, "hidden": True})]
            elif kind == "编造编号":
                verbs = [("npc_say", {**say, "basis": f"{npc}.999"})]
            elif kind == "旧事当猜测":
                verbs = [("npc_say", {**say, "line": "那晚我看见有人从塔里出来。", "mode": "guess", "basis": ""})]
            elif kind == "张冠李戴":
                verbs = [("npc_say", {**say, "line": "潮水退得真快，鱼价又要涨。"})]
            elif kind == "低语漏物证":
                d.whisper = "去找那双干鞋。"
            elif kind == "放东西":
                verbs = [("place_item", {"item_id": f"item.{self.n}", "desc": "一枚磨花的贝壳", "holder": "harbor", "hidden": True})]
            elif kind in ("收线", "假凭据", "没凭据") and wake.threads_open:
                t = r.choice(wake.threads_open)
                about = [e for e in seen if e["type"] == "npc_line" and "吵过一架" in str(e.get("data"))]
                if kind == "收线" and about:
                    d.thread_ops.append(ThreadOp(op="close", id=t["id"], desc="问清楚了", evidence=about[-1]["id"]))
                elif kind == "假凭据":
                    d.thread_ops.append(ThreadOp(op="close", id=t["id"], desc="我说了算", evidence=r.choice(wake.recent_events)["id"] if wake.recent_events else "e99999"))
                elif kind == "没凭据":
                    d.thread_ops.append(ThreadOp(op=r.choice(["close", "abandon"]), id=t["id"], desc="算了"))
            if verbs:
                d.beats.append(Beat(id=f"{wake.wake_id}.{self.n}", kind="setup", summary=kind, verbs=[VerbCall(verb=v, args=a) for v, a in verbs]))
        return d


def audit(s: Session) -> tuple[list[str], Counter[str]]:
    """从编年史重新核对。返回（问题, 计数）。"""
    loki, w = s.loki, s.world
    led, log = loki.ledger, loki.memory.chronicle
    assert led is not None
    bad, n = [], Counter()
    by = {e.id: (i, e) for i, e in enumerate(log)}
    memo = {m.id: (who, m) for who, ms in led.people.items() for m in ms}
    tail = "\n".join(s.epilogue())
    if w.case and not w.case.ending:
        bad.append("没有讲到结尾")
    start = led.public
    for i, e in enumerate(log):
        n["事件"] += 1
        if e.actor in w.npcs and not w.npcs[e.actor].alive and w.case and e.actor == "greybeard":
            bad.append(f"{e.id} 死人在行动：{e.type}")
        if e.type != "npc_line" or "mode" not in e.data:
            continue
        line, mode = str(e.data["line"]), e.data["mode"]
        n["台词"] += 1
        n[f"台词·{mode}"] += 1
        if mode == "lie" and e.data["basis"] == f"{e.actor}.truth":
            if w.case and w.case.favorite.split("/")[0] != e.actor:
                bad.append(f"{e.id} 不是真凶，却在瞒自己杀了人")
        elif mode in ("memory", "lie"):
            who, m = memo.get(e.data["basis"], ("", None))
            if m is None or who != e.actor:
                bad.append(f"{e.id} 依据不是他自己的记忆")
            elif m.event and (by[m.event][0] >= i or e.actor not in {*by[m.event][1].witnesses, by[m.event][1].actor}):
                bad.append(f"{e.id} 依据的那件事他不在场，或者还没发生")
        if mode == "lie" and "player" in e.witnesses and line not in tail:
            bad.append(f"{e.id} 谎话到结尾也没揭穿")
        told = start + "".join(m.text for _, m in memo.values() if m.id.startswith(f"{e.actor}.") and m.event != e.id and m.tick <= e.tick)
        told += s.adapter.guilt(e.actor or "")
        if marks(line) - marks(told):
            bad.append(f"{e.id} 带出没来历的东西：{'、'.join(marks(line) - marks(told))}")
    for t in loki.memory.threads.values():
        n[f"线程·{t.status}"] += 1
        if t.status == "closed":
            ids = [x.rsplit("（凭 ", 1)[1][:-1] for x in t.progress if "（凭 " in x]
            if not ids or ids[-1] not in by or "player" not in {*by[ids[-1]][1].witnesses, by[ids[-1]][1].actor}:
                bad.append(f"{t.id} 了结得没有凭据")
        elif t.desc.rstrip("？?。") not in tail and not any(f.thread == t.id and f.text in tail for f in led.facts.values()):
            bad.append(f"{t.id} 没收住，结尾也没交代")
    for f in led.facts.values():
        n["新事实·收了" if f.settled else "新事实·结尾交代"] += 1
        if not f.settled and f.text not in tail:
            bad.append(f"{f.id} 登记了却没下文")
    return bad, n


def rehearse(seed: int) -> dict[str, Any]:
    b = UnrulyBackend(seed)
    out = Path(tempfile.mkdtemp())
    masks = ["trickster", "norn", "skald", "wolf"]
    s = Session(RunConfig(seed=seed, mask=masks[seed % 4], case="lighthouse", grounded=True, backend="unruly"), out, backends={"T1": b, "T2": b, "T3": b})
    while not s.over and s.ticks_done < 200:
        s.step()
    s.finish()
    bad, n = audit(s)
    why: Counter[str] = Counter()
    landed: Counter[str] = Counter()
    for line in (out / "wakes.jsonl").read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        landed.update(x["summary"] for x in (rec.get("decision") or {}).get("beats", []))
        why["退回"] += len(rec.get("rejections", []))
    return {"seed": seed, "bad": bad, "n": n, "tried": b.tried, "landed": landed, "rejected": why["退回"], "ending": s.world.case.ending if s.world.case else "",
            "epilogue": s.epilogue(), "dir": str(out)}


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--games", type=int, default=50)
    a.add_argument("--seed0", type=int, default=0)
    a.add_argument("--out")
    q = a.parse_args()
    with ProcessPoolExecutor(4) as ex:
        rows = list(ex.map(rehearse, range(q.seed0, q.seed0 + q.games)))
    print(f"{len(rows)} 局，有问题的 {sum(bool(r['bad']) for r in rows)} 局；讲到结尾 {sum(bool(r['ending']) for r in rows)} 局；退回提案 {sum(r['rejected'] for r in rows)} 条")
    n, tried, landed = Counter(), Counter(), Counter()
    for r in rows:
        n.update(r["n"])
        tried.update(r["tried"])
        landed.update(r["landed"])
    print("  ", dict(n))
    print("   提案 → 落地：" + "  ".join(f"{k} {tried[k]}→{landed[k]}" for k in sorted(tried)))
    for r in [r for r in rows if r["bad"]][:6]:
        print("  ✗", r["seed"], r["bad"][:4])
    if q.out:
        Path(q.out).write_text(json.dumps([{k: v for k, v in r.items() if k != "dir"} for r in rows], ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
