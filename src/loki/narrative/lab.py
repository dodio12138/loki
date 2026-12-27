"""Narrative Lab 命令行：看舞台、跑一局、重放、同起点分岔对比、跑基线、造数据、审数据。"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean
from typing import Any

from loki.narrative.director import NO_OP
from loki.narrative.env import NarrativeEnv, replay
from loki.narrative.metrics import agency_probe, measure
from loki.narrative.policies import POLICIES, rollout_values
from loki.narrative.stage import list_stages, load_stage, stage_hash


# ---------------------------------------------------------------- 表现：只读，可换


def _text(host: Any, e: Any) -> str:
    if e.data.get("text"):
        return e.data["text"]
    if hasattr(host, "w"):
        from loki.host.render import render
        return render(host.w, e) or ""
    return ""


def timeline(env: NarrativeEnv, view: str = "player") -> str:
    """时间轴。player 只显示玩家看得到的事；research 加上因果和导演记录。"""
    h, out = env.host, []
    recs = {}
    for r in env.director.records:
        recs.setdefault(r.tick, []).append(r)
    last = -1
    for e in h.loki.memory.chronicle:
        if view == "player" and ("player" not in e.witnesses or e.by_loki and e.type in ("invite", "floor")):
            continue
        t = _text(h, e)
        if view == "research":
            for tick in range(last + 1, e.tick):
                out += [_rec(r) for r in recs.pop(tick, [])]
            last = max(last, e.tick - 1)
            t = f"{t or e.type}   ⟵ {'、'.join(e.causes) or '—'}   ({e.id})"
        if t:
            out.append(f"t{e.tick:>3} {t}")
    if view == "research":
        out += [_rec(r) for t in sorted(recs) for r in recs[t]]
    return "\n".join(out)


def _rec(r: Any) -> str:
    what = "不干预" if r.verb == NO_OP else f"{r.verb} {json.dumps(r.args, ensure_ascii=False)}"
    tail = f"✗ {r.reject}" if r.status == "rejected" else "→ " + ("、".join(r.receipt_events) or "无事件")
    return f"     ⟨{'；'.join(r.reasons)}⟩ {what} [{r.reason_code}] {tail}{' 回退' if r.fallback else ''}"


def graph(env: NarrativeEnv, view: str = "player") -> str:
    """关系图：信任、人情、承诺。和时间轴读的是同一份状态。"""
    h = env.host
    if not hasattr(h, "scope"):
        return "\n".join(f"{n.name} —态度 {n.attitude('player'):+.2f}→ 你" for n in h.w.npcs.values() if n.alive)
    out = []
    for (p, a), v in sorted(h.scope.facts.items(), key=str):
        if view == "player" and "player" not in a:
            continue
        if p == "trust" and v:
            out.append(f"{h._name(a[0])} —信任 {v:+d}→ {h._name(a[1])}")
        elif p == "owes" and v:
            out.append(f"{h._name(a[0])} —欠人情→ {h._name(a[1])}")
        elif p == "promise" and v:
            out.append(f"{h._name(a[0])} —承诺:{v}→ {h._name(a[1])}")
    return "\n".join(out) or "（还没有关系变化）"


VIEWS = {"timeline": timeline, "graph": graph}


def trajectory(env: NarrativeEnv) -> str:
    rows = [f"{'t':>3} {'假说':>4} {'已知':>4} {'未了':>4}  目标"]
    for p in env.pulses:
        rows.append(f"{p['tick']:>3} {p['alive'] if p['alive'] is not None else '—':>4} {p['known']:>4} {len(p['deps']):>4}  "
                    + " ".join(f"{g}:{s}" for g, s in p["goals"].items()))
    return "\n".join(rows)


# ---------------------------------------------------------------- 命令


def _policy(name: str, seed: int) -> Any:
    return POLICIES[name](seed) if name == "random" else POLICIES[name]()


def cmd_stages(a: argparse.Namespace) -> None:
    for s in list_stages():
        p = load_stage(s)
        print(f"{s:16s} {p.mechanism:12s} {p.title}  —— {p.premise}")
    print(f"{'fog:lighthouse':16s} {'mystery':12s} 灯塔密室（真实雾港宿主，固定真相）")


def cmd_run(a: argparse.Namespace) -> None:
    out = Path(a.out) / f"{a.stage.replace(':', '_')}-s{a.seed}-{a.player}-{a.director}.jsonl"
    env = NarrativeEnv(a.stage, a.seed, a.player, budget=a.budget, journal=out).run(_policy(a.director, a.seed))
    print(VIEWS[a.format](env, a.view))
    if a.trajectory:
        print("\n" + trajectory(env))
    m = measure(env)
    print("\n结局：" + json.dumps(env.host.outcome(), ensure_ascii=False))
    if a.view == "research":
        print("指标：" + "  ".join(f"{k}={v['score']}" for k, v in m["components"].items())
              + f"  介入 {m['interventions']} 次，其中 {m['wasted']} 次没有后续  Q={m['Q']}")
    print(f"记录：{out}")


def cmd_replay(a: argparse.Namespace) -> None:
    env = replay(a.journal, a.until)
    print(f"✓ 重放到 t{env.host.tick}，逐 tick 摘要全部一致；导演决策 {len(env.director.records)} 次，没有调用任何策略或模型")
    if a.show:
        print(VIEWS[a.format](env, "research"))


def cmd_fork(a: argparse.Namespace) -> None:
    """从第 n 个决策点出发，逐个候选推演并排比较。"""
    env = NarrativeEnv(a.stage, a.seed, a.player)
    pol = _policy(a.director, a.seed)
    req = None
    for i in range(a.decision):
        req = env.next_decision()
        if req is None:
            sys.exit(f"这一局只有 {i} 个决策点")
        if i < a.decision - 1:
            env.submit(pol.choose(req, env if pol.privileged else None), pol.name)
    assert req is not None
    before = env.digest()
    vals = rollout_values(env, req, horizon=a.horizon)
    print(f"t{req.tick} 唤醒：{'；'.join(req.reasons)}   快照 {req.state_digest}")
    for c in sorted(req.candidates, key=lambda c: -(vals[c.id]["Q"] or -9)):
        runs = vals[c.id]["runs"]
        comp = {k: [r["components"][k] for r in runs if r["components"].get(k) is not None] for k in runs[0]["components"]}
        print(f"  Q={vals[c.id]['Q']}  {c.text}   " + " ".join(f"{k}={mean(v):.2f}" for k, v in comp.items() if v))
    print(f"主世界摘要未变：{env.digest() == before}")


def _one(job: tuple[str, str, int, str]) -> dict[str, Any]:
    stage, pol, seed, player = job
    env = NarrativeEnv(stage, seed, player).run(_policy(pol, seed))
    m = measure(env)
    return {"stage": stage, "policy": pol, "mechanism": env.host.mechanism, "Q": m["Q"],
            "components": {k: v["score"] for k, v in m["components"].items()}, "interventions": m["interventions"],
            "wasted": m["wasted"], "wakes": len(env.director.records),
            "rejected": sum(r.status == "rejected" for r in env.director.records),
            "fallback": sum(r.fallback for r in env.director.records),
            "goals": env.host.outcome()["goals"], "faults": len(env.host.faults)}


def cmd_baseline(a: argparse.Namespace) -> None:
    stages = a.stages.split(",") if a.stages else [*list_stages(), "fog:lighthouse"]
    pols = a.policies.split(",")
    jobs = [(s, p, seed, pl) for s in stages for p in pols for seed in range(a.seed0, a.seed0 + a.seeds)
            for pl in ("seeker", "wanderer", "refuser")]
    with ProcessPoolExecutor(a.workers) as ex:
        rows = list(ex.map(_one, jobs, chunksize=2))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    print("| 机制 | 策略 | 局数 | C | I | P | F | A | T | M | 介入/局 | 无后续/局 | 目标达成 | 拒绝 | Q |")
    print("|---|---|---:|" + "---:|" * 12)
    for mech in ("mystery", "reciprocity", "collective"):
        for p in pols:
            x = [r for r in rows if r["mechanism"] == mech and r["policy"] == p]
            if not x:
                continue

            def avg(k: str) -> str:
                v = [r["components"].get(k) for r in x if r["components"].get(k) is not None]
                return f"{mean(v):.2f}" if v else "NA"

            done = [s == "satisfied" for r in x for s in r["goals"].values()]
            print(f"| {mech} | {p} | {len(x)} | " + " | ".join(avg(k) for k in "CIPFATM") +
                  f" | {mean(r['interventions'] for r in x):.2f} | {mean(r['wasted'] for r in x):.2f} | {mean(done):.0%} | "
                  f"{sum(r['rejected'] for r in x)} | {mean(r['Q'] for r in x if r['Q'] is not None):.3f} |")
    print(f"引擎错误：{sum(r['faults'] for r in rows)}")


def cmd_agency(a: argparse.Namespace) -> None:
    env, hits = NarrativeEnv(a.stage, a.seed, a.player), []
    while not env.done:
        p = agency_probe(env)
        if p["matters"] is not None:
            hits.append(p["matters"])
        env.tick()
    print(f"{a.stage}：{sum(hits)}/{len(hits)} 个时刻里，玩家换一种做法会带来不同的后果")


def cmd_data(a: argparse.Namespace) -> None:
    from loki.training.dataset import generate
    man = generate(a.out, a.seeds, a.seed0, workers=a.workers, families=a.families.split(",") if a.families else None)
    print(json.dumps({k: v["rows"] for k, v in man["files"].items()}, ensure_ascii=False), f"{man['seconds']}s")


def cmd_audit(a: argparse.Namespace) -> None:
    from loki.training.audit import audit
    rep = audit(a.path, a.replay, a.workers)
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    sys.exit(0 if rep["ok"] else 1)


def cmd_stories(a: argparse.Namespace) -> None:
    from loki.training.story_data import write
    print(json.dumps(write(a.src, a.out), ensure_ascii=False, indent=1))


def cmd_sft(a: argparse.Namespace) -> None:
    from loki.training.sft import samples, write
    man = write(a.stories, a.host, a.out, a.vocab, a.workers, a.more)
    if a.samples:
        Path(a.samples).write_text(samples(a.out), encoding="utf-8")
    print(json.dumps({k: man[k] for k in ("files", "tasks", "dropped", "tokens")}, ensure_ascii=False, indent=1))


def cmd_check(a: argparse.Namespace) -> None:
    from loki.narrative.check import run, show
    rows = run(a.stages.split(",") if a.stages else list_stages(blind=a.blind), a.workers, a.blind)
    if a.summary:  # 盲测舞台只报总数，不泄露内容
        ok = [r for r in rows if r["ok"]]
        print(f"{len(ok)}/{len(rows)} 合格；平均空间 {mean(r['room'] for r in rows):.3f}，决策 {mean(r['decisions'] for r in rows):.1f}/局")
    else:
        print(show(rows))
    sys.exit(0 if all(r["ok"] for r in rows) else 1)


def cmd_room(a: argparse.Namespace) -> None:
    from loki.narrative import room
    stages = a.stages.split(",") if a.stages else list_stages(exam=True)
    rows = room.summary(room.run(stages, a.seeds, a.seed0, a.workers))
    whole = room.overall(rows)
    print(room.show(rows), json.dumps(whole, ensure_ascii=False), sep="\n")
    if a.out:
        Path(a.out).write_text(json.dumps({"seeds": [a.seed0, a.seed0 + a.seeds - 1], "stage_hash": {s: stage_hash(load_stage(s)) for s in stages},
                                           "overall": whole, "stages": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    sys.exit(0 if not any(r["problems"] for r in rows) else 1)


def cmd_review(a: argparse.Namespace) -> None:
    from loki.training.review import write
    print(f"{write(a.path, a.out, a.n)} 个局面 → {a.out}")


def cmd_score(a: argparse.Namespace) -> None:
    from loki.training.frozen import score, table
    print(table([r for sp in a.splits.split(",") for r in score(a.path, sp)]))


def main(argv: list[str]) -> None:
    p = argparse.ArgumentParser(prog="loki lab", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(s: argparse.ArgumentParser) -> None:
        s.add_argument("stage")
        s.add_argument("--seed", type=int, default=1)
        s.add_argument("--player", default="seeker", choices=["seeker", "wanderer", "refuser", "talker"])
        s.add_argument("--director", default="rule", choices=sorted(POLICIES))

    sub.add_parser("stages", help="列出舞台").set_defaults(fn=cmd_stages)
    s = sub.add_parser("run", help="跑一局并显示")
    common(s)
    s.add_argument("--budget", type=int, default=4)
    s.add_argument("--format", default="timeline", choices=sorted(VIEWS))
    s.add_argument("--view", default="player", choices=["player", "research"])
    s.add_argument("--trajectory", action="store_true")
    s.add_argument("--out", default="runs/lab")
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("replay", help="按记录重放并逐 tick 核对")
    s.add_argument("journal")
    s.add_argument("--until", type=int)
    s.add_argument("--show", action="store_true")
    s.add_argument("--format", default="timeline", choices=sorted(VIEWS))
    s.set_defaults(fn=cmd_replay)
    s = sub.add_parser("fork", help="同一决策点，逐个候选推演对比")
    common(s)
    s.add_argument("--decision", type=int, default=2)
    s.add_argument("--horizon", type=int, default=8)
    s.set_defaults(fn=cmd_fork)
    s = sub.add_parser("baseline", help="各基线在各舞台的分项指标")
    s.add_argument("--stages")
    s.add_argument("--policies", default="none,random,rule,search")
    s.add_argument("--seeds", type=int, default=2)
    s.add_argument("--seed0", type=int, default=0)
    s.add_argument("--workers", type=int, default=8)
    s.add_argument("--out")
    s.set_defaults(fn=cmd_baseline)
    s = sub.add_parser("agency", help="能动性探针")
    common(s)
    s.set_defaults(fn=cmd_agency)
    s = sub.add_parser("data", help="生成三类数据")
    s.add_argument("--out", required=True)
    s.add_argument("--seeds", type=int, default=2)
    s.add_argument("--seed0", type=int, default=0, help="从第几个种子开始；补数据时接着原来的往后排")
    s.add_argument("--families")
    s.add_argument("--workers", type=int, default=8)
    s.set_defaults(fn=cmd_data)
    s = sub.add_parser("audit", help="审计数据集")
    s.add_argument("path")
    s.add_argument("--replay", type=int, default=24)
    s.add_argument("--workers", type=int, default=8)
    s.add_argument("--out")
    s.set_defaults(fn=cmd_audit)
    s = sub.add_parser("stories", help="把 Story Trace 转成训练样本")
    s.add_argument("src")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_stories)
    s = sub.add_parser("sft", help="把故事标注和宿主数据合成统一的监督样本")
    s.add_argument("--stories", required=True)
    s.add_argument("--host", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--vocab", help="GGUF 文件，只读词表，用来量长度")
    s.add_argument("--more", help="补充的训练舞台数据，只取里面的教师选择")
    s.add_argument("--samples", help="另写一份给人读的小样")
    s.add_argument("--workers", type=int, default=8)
    s.set_defaults(fn=cmd_sft)
    s = sub.add_parser("room", help="考场合格没有：看结局，选对选错差多少")
    s.add_argument("stages", nargs="?", default="", help="逗号隔开；不写就是全部考场舞台")
    s.add_argument("--seeds", type=int, default=6)
    s.add_argument("--seed0", type=int, default=300, help="300 起是调试种子，1000 起留给验收")
    s.add_argument("--workers", type=int, default=5)
    s.add_argument("--out")
    s.set_defaults(fn=cmd_room)
    s = sub.add_parser("check", help="舞台质检：可解、不重复、留给导演的空间")
    s.add_argument("stages", nargs="?", help="逗号分隔；省略则查全部")
    s.add_argument("--blind", action="store_true", help="查封存的盲测舞台")
    s.add_argument("--summary", action="store_true", help="只报总数")
    s.add_argument("--workers", type=int, default=8)
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("review", help="导出人工审核小样")
    s.add_argument("path")
    s.add_argument("--out", required=True)
    s.add_argument("-n", type=int, default=24)
    s.set_defaults(fn=cmd_review)
    s = sub.add_parser("score", help="冻结局面评测：各策略与教师标签的差距")
    s.add_argument("path")
    s.add_argument("--splits", default="train,val,test")
    s.set_defaults(fn=cmd_score)
    a = p.parse_args(argv)
    a.fn(a)
