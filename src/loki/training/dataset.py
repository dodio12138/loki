"""从真实宿主推演生成三类数据。

    observations.jsonl   决策输入：授权视图 + 候选。学生只能看这个文件
    labels.jsonl         教师标签：各候选得分、偏好、平局、拿不准
    rollouts.jsonl       每条反事实轨迹的结果
    understanding.jsonl  结构理解题，答案由宿主状态直接得出
    gold.jsonl           每局的结构图（事件、因果、目标、认知、证据）
    manifest.json        划分、版本、规模、哈希

观察和标签分开存放，只靠 sample_id 对上。划分按故事家族，家族写死在 manifest 里。
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import mean
from typing import Any

from loki.narrative import SCHEMA
from loki.narrative.director import Choice, NO_OP, Request
from loki.narrative.env import NarrativeEnv
from loki.narrative.host import rng, sha
from loki.narrative.metrics import METRICS_VERSION, PROFILES
from loki.narrative.policies import (
    NoDirector, RandomDirector, RuleDirector, TEACHER_PLAYERS, noop, rollout_values,
)
from loki.narrative.stage import load_stage, similarity, structure_signature

DATASET = "narrative-lab/2"  # 2：候选写明机会的直接作用
SPLITS: dict[str, list[str]] = {
    "train": ["archive_room", "two_keys", "false_alibi", "melting_ice", "split_witness", "no_culprit", "sealed_letter",
              "chain_gift", "winter_loan", "proud_smith", "two_beds", "crossed_gifts", "bad_debt",
              "water_council", "jury_room", "bell_cat", "rope_team", "split_guild", "hidden_profile"],
    "val": ["echo_chamber", "ferry_wait", "lantern_fair", "long_haul", "captain_change"],
    "test": ["tide_cave", "orchard_truce", "loop_inn", "siege_bread", "exile_vote", "fog:lighthouse"],
}
MARGIN = 0.05  # 平均差超过这个数才算偏好
TIE = 0.02  # 不到这个数算平局；两者之间记“拿不准”
AGREE = 0.75  # 成对推演里方向一致的最低比例
TEACHER = {"kind": "search_proxy", "metrics": METRICS_VERSION, "horizon": 8, "salts": [101, 102],
           "players": list(TEACHER_PLAYERS), "followup": "none", "margin": MARGIN, "tie": TIE, "agree": AGREE}


def split_of(family: str) -> str:
    return next(s for s, fams in SPLITS.items() if family in fams)


def dumps(o: Any) -> str:
    return json.dumps(o, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# ---------------------------------------------------------------- 决策样本


def observation(req: Request, env: NarrativeEnv, sid: str, behavior: str, run: dict[str, Any]) -> dict[str, Any]:
    fp = env.host.fingerprint()
    return {
        "sample_id": sid, "schema": DATASET, "split": split_of(run["family"]), "family": run["family"],
        "provenance": {"kind": "simulated_branch", "host": SCHEMA, "source": "original", "stage": fp["stage"],
                       "stage_version": fp["version"], "stage_hash": fp["stage_hash"], "truth_mode": fp["truth_mode"],
                       "seed": run["seed"], "player_policy": run["player"], "behavior_policy": behavior,
                       "snapshot": req.state_digest, "tick": req.tick, "revision": req.revision},
        "input": {"reasons": req.reasons, "budget": req.budget, "view": req.view,
                  "candidates": [{"id": c.id, "verb": c.verb, "args": c.args, "authority": c.authority,
                                  "refs": c.refs, "cost": c.cost, "origin": c.origin, "text": c.text, "effects": c.effects}
                                 for c in req.candidates]},
    }


def _pair(a: str, b: str, vals: dict[str, Any], mech: str) -> dict[str, Any]:
    """比较两个候选。成对的推演用的是同一组（玩家、噪声），所以逐对相减。"""
    ra, rb = vals[a]["runs"], vals[b]["runs"]
    ds = [(x["player"], x["Q"] - y["Q"]) for x, y in zip(ra, rb) if x["Q"] is not None and y["Q"] is not None]
    out: dict[str, Any] = {"a": a, "b": b, "n": len(ds)}
    if len(ds) < 4:
        return {**out, "kind": "insufficient"}
    d = mean(x for _, x in ds)
    out["diff"] = round(d, 4)
    by = {p: mean(x for q, x in ds if q == p) for p in {q for q, _ in ds}}
    if min(by.values()) < -MARGIN and max(by.values()) > MARGIN:
        return {**out, "kind": "depends", "by_player": {k: round(v, 3) for k, v in sorted(by.items())}}
    if abs(d) <= TIE:
        return {**out, "kind": "tie"}
    agree = sum(1 for _, x in ds if x * d > 0) / len(ds)
    if abs(d) <= MARGIN + 1e-9 or agree < AGREE:
        return {**out, "kind": "uncertain", "agree": round(agree, 2)}
    w = PROFILES[mech]["w"]
    delta = {}
    for k in w:
        xs = [x["components"].get(k) for x in ra], [y["components"].get(k) for y in rb]
        both = [(p, q) for p, q in zip(*xs) if p is not None and q is not None]
        if both:
            delta[k] = round(w[k] * mean(p - q for p, q in both), 4)
    basis = [k for k, v in sorted(delta.items(), key=lambda kv: -abs(kv[1])) if abs(v) >= 0.01][:3]
    win, lose = (a, b) if d > 0 else (b, a)
    return {**out, "kind": "prefer", "chosen": win, "rejected": lose, "margin": round(abs(d), 4),
            "agree": round(agree, 2), "basis": basis or ["cost"], "cost_only": not basis}


def label(req: Request, vals: dict[str, Any], sid: str, mech: str) -> dict[str, Any]:
    ids = [c.id for c in req.candidates]
    pairs = [_pair(a, b, vals, mech) for i, a in enumerate(ids) for b in ids[i + 1:]]
    scored = {i: vals[i]["Q"] for i in ids if vals[i]["Q"] is not None}
    top = max(scored.values(), default=None)
    beaten = {p["rejected"] for p in pairs if p["kind"] == "prefer"}
    best = sorted(i for i, q in scored.items() if top is not None and top - q <= TIE and i not in beaten)
    return {"sample_id": sid, "source": TEACHER["kind"], "teacher": TEACHER, "scores": {i: vals[i]["Q"] for i in ids},
            "components": {i: {k: _avg([r["components"].get(k) for r in vals[i]["runs"]]) for k in PROFILES[mech]["w"]}
                           for i in ids},
            "best": best, "pairs": pairs, "human": None}


def _avg(xs: list[Any]) -> float | None:
    ok = [x for x in xs if x is not None]
    return round(mean(ok), 4) if ok else None


def one_run(job: dict[str, Any]) -> dict[str, list[Any]]:
    """一局：行为策略推进，每个决策点停下来推演全部候选。"""
    fam, seed, player = job["family"], job["seed"], job["player"]
    env = NarrativeEnv(fam, seed, player)
    # 行为策略轮换，让局面既有没人管的，也有被干预过的
    behave = (NoDirector(), RandomDirector(seed), RuleDirector())[(seed + TEACHER_PLAYERS.index(player)) % 3]
    out: dict[str, list[Any]] = {"obs": [], "labels": [], "rollouts": [], "rejected": []}
    while (req := env.next_decision()) is not None:
        if len(req.candidates) < 2:  # 干预次数用完，只剩 NO_OP：没有可学的选择
            env.submit(behave.choose(req.model_copy(deep=True)), behave.name)
            continue
        sid = "d_" + sha([fam, seed, player, req.tick, req.state_digest])
        vals = rollout_values(env, req, horizon=TEACHER["horizon"], salts=tuple(TEACHER["salts"]))
        out["obs"].append(observation(req, env, sid, behave.name, job))
        out["labels"].append(label(req, vals, sid, env.host.mechanism))
        for cid, v in vals.items():
            out["rollouts"] += [{"sample_id": sid, "candidate": cid, **r} for r in v["runs"]]
        out["rejected"] += illegal_examples(env, req, sid)
        env.submit(behave.choose(req.model_copy(deep=True)), behave.name)
    out["gold"] = [gold(env, job)]
    out["understanding"] = understanding(env, job)
    out["faults"] = [f"{fam}/{seed}/{player}: {f}" for f in env.host.faults]
    return out


def illegal_examples(env: NarrativeEnv, req: Request, sid: str) -> list[dict[str, Any]]:
    """非法提案的反例：真的交给宿主判，记下拒绝理由。只用于“能不能做”，不进偏好对。"""
    r = rng(env.host.seed, req.tick, "illegal")
    if r.random() > 0.3:
        return []
    pool = [("hint", {"target": "player"}), ("invite", {"npc": "player", "place": "nowhere"}),
            ("opportunity", {"id": "win_now"}), ("floor", {"npc": "player", "clue": "truth"}),
            ("steer_truth", {"solution": "any"})]
    verb, args = r.choice(pool)
    err = env.host.precheck(verb, args)
    return [{"sample_id": sid, "verb": verb, "args": args, "legal": err is None, "reason": err}]


# ---------------------------------------------------------------- Gold：结构图


def gold(env: NarrativeEnv, job: dict[str, Any]) -> dict[str, Any]:
    """一局的完整结构图。全部由宿主事件和证据导出，可机器核对；人工审核状态单独标。"""
    h = env.host
    chron = h.loki.memory.chronicle
    ids = {e.id for e in chron}
    ev = [{"id": e.id, "tick": e.tick, "type": e.type, "actor": e.actor, "target": e.target, "place": e.location,
           "causes": [c for c in e.causes if c in ids], "witnesses": e.witnesses, "by_director": e.by_loki,
           "exogenous": bool(e.data.get("exogenous")), "motive": e.data.get("motive"), "text": e.data.get("text", "")}
          for e in chron]
    rec: dict[str, Any] = {
        "gold_id": "g_" + sha([job["family"], job["seed"], job["player"]]), "schema": DATASET,
        "split": split_of(job["family"]), "family": job["family"],
        "provenance": {"kind": "host_trace", "source": "original", "seed": job["seed"], "player_policy": job["player"],
                       **h.fingerprint(), "final_digest": env.digest()},
        "events": ev, "outcome": h.outcome(), "trajectory": env.pulses,
        "motifs": [{"pattern": m.pattern, "bindings": m.bindings, "events": m.event_ids} for m in h.loki.sifter.completed],
        "review": {"machine_verified": True, "human": "pending"},
    }
    if hasattr(h, "scope"):
        rec["evidence"] = [{"id": x.id, "owner": x.owner, "source": x.source, "claim": f"{x.claim.key[0]}({','.join(x.claim.key[1])})",
                            "mode": x.mode} for x in h.scope.evidence.values()]
        rec["goals"] = [{"id": g, "owner": s.owner, "status": h.goal_status[g], "proof": h.scope.arcs[g].proof,
                         "stakes": s.stakes} for g, s in h.pack.goals.items()]
    return rec


# ---------------------------------------------------------------- Understanding：结构理解


def understanding(env: NarrativeEnv, job: dict[str, Any], per_task: int = 2) -> list[dict[str, Any]]:
    """从实录里出题，答案由宿主状态决定，不靠模型判断。"""
    h = env.host
    if not hasattr(h, "scope"):
        return []
    chron = h.loki.memory.chronicle
    ids = [e.id for e in chron]
    alias = {e: f"E{i + 1}" for i, e in enumerate(ids)}
    r = rng(job["family"], job["seed"], job["player"], "understanding")
    lines = [f"{alias[e.id]} [t{e.tick}] {e.data.get('text') or e.type}" for e in chron]
    out: list[dict[str, Any]] = []

    def add(task: str, q: str, answer: Any, options: list[Any], upto: int, basis: list[str]) -> None:
        if answer not in options or len(options) < 2:
            return
        opts = sorted(options, key=str)
        r.shuffle(opts)
        out.append({"item_id": "u_" + sha([job["family"], job["seed"], job["player"], task, q, upto]), "schema": DATASET,
                    "split": split_of(job["family"]), "family": job["family"], "task": task,
                    "provenance": {"kind": "host_trace", "seed": job["seed"], "player_policy": job["player"],
                                   "stage_hash": h.fingerprint()["stage_hash"], "basis": basis},
                    "input": {"log": lines[max(0, upto - 24):upto], "question": q, "options": opts}, "answer": answer})

    linked = [e for e in chron if len(e.causes) >= 1 and e.data.get("text") and not e.type.startswith(("hint", "recall"))]
    for e in r.sample(linked, min(per_task, len(linked))):
        i = ids.index(e.id)
        true = [c for c in e.causes if c in alias and ids.index(c) >= i - 20]
        wrong = [x.id for x in chron[max(0, i - 20):i] if x.id not in e.causes and x.data.get("text")]
        if true and wrong:
            pick = r.sample(wrong, min(3, len(wrong)))
            add("direct_cause", f"哪一件是 {alias[e.id]} 的直接原因？", alias[true[0]],
                [alias[true[0]], *(alias[x] for x in pick)], i + 1, [e.id, *true])
    by = {e.id: e for e in chron}
    seq = [e for e in chron if e.data.get("text")]
    combos = [(x, y, _ancestor(x.id, y.id, by)) for i, x in enumerate(seq) for y in seq[i + 1:] if x.tick < y.tick]
    want = r.random() < 0.5  # 两种答案各占一半，免得靠猜多数也能得分
    combos = [c for c in combos if c[2] == want]
    if combos:
        ea, eb, linked2 = r.choice(combos)
        add("cause_or_sequence", f"{alias[ea.id]} 是 {alias[eb.id]} 的原因之一，还是只是发生得更早？",
            "原因之一" if linked2 else "只是更早", ["原因之一", "只是更早"], ids.index(eb.id) + 1, [ea.id, eb.id])
    acts = [e for e in chron if e.actor and e.actor != "player" and str(e.data.get("motive", "")).startswith(("goal:", "relation", "reciprocity", "commitment", "self_need", "invitation", "opening"))]
    names = {"goal": "为了自己的目标", "relation": "出于交情", "reciprocity": "还人情", "commitment": "守承诺",
             "self_need": "自己急需", "invitation": "因为受到邀请", "opening": "因为有了开口的场合"}
    for e in r.sample(acts, min(1, len(acts))):
        m = names[e.data["motive"].split(":")[0]]
        others = r.sample([v for v in names.values() if v != m], 3)
        add("motive", f"{alias[e.id]} 里，{h._name(e.actor)}主要是为什么这么做？", m, [m, *others], ids.index(e.id) + 1, [e.id])
    clues = list(h.pack.clues)
    if clues:
        for yes in (True, False):
            pool = [(w, c) for w in h.pack.actors for c in clues if (h.val("knows", (w, c)) is True) == yes]
            if not pool:
                continue
            (who, c), known = r.choice(pool), yes
            add("who_knows", f"到最后，{h._name(who)}亲自确认过「{h._name(c)}」吗？", "是" if known else "否", ["是", "否"], len(ids),
                [x.source for x in h.scope.evidence.values() if x.owner == who and x.claim.key[1][-1:] == (c,)][:2])
    for g, s in list(h.pack.goals.items())[:2]:
        st = {"open": "没有定论", "satisfied": "达成", "failed": "落空"}[h.goal_status[g]]
        add("goal_status", f"{h._name(s.owner)}的目标「{s.text}」最后怎样？", st, ["达成", "落空", "没有定论"], len(ids),
            [x for x in [h.scope.arcs[g].proof] if x])
    deps = h.dependencies()
    owed = [d for d in deps if d["kind"] in ("favor", "promise", "breach")]
    pairs = [(a, b) for a in h.pack.actors for b in h.pack.actors if a != b]
    if owed:
        d = owed[0]
        a, b = d["entities"][:2]
        what = {"favor": "欠着人情", "promise": "答应了还没做到", "breach": "失了约还没补上"}[d["kind"]]
        wrong2 = [f"{h._name(x)}对{h._name(y)}" for x, y in pairs if (x, y) != (a, b)]
        ans = f"{h._name(a)}对{h._name(b)}"
        add("open_dependency", f"到最后，谁对谁{what}？", ans, [ans, *r.sample(wrong2, min(3, len(wrong2)))], len(ids), d["refs"])
    return out


def _ancestor(a: str, b: str, by: dict[str, Any]) -> bool:
    todo, seen = list(by[b].causes), set()
    while todo:
        x = todo.pop()
        if x == a:
            return True
        if x in by and x not in seen:
            seen.add(x)
            todo += by[x].causes
    return False


# ---------------------------------------------------------------- 导出训练格式


REASON = {"C": "让后面的事有来由", "A": "把主动权留给玩家", "I": "角色按自己的理由行动", "F": "让未了的事有下文",
          "P": "局面能往前走", "T": "松紧合适", "M": "保持推理公平", "cost": "没有必要的介入"}


def render_scene(inp: dict[str, Any]) -> list[str]:
    """局面部分，不含候选。"""
    v = inp["view"]
    p = v["projection"]
    lines = [f"机制 {v['stage']['mechanism']}｜第 {p['tick']} 刻，还剩 {p['left']}｜剩余干预 {inp['budget']}",
             "唤醒：" + "；".join(inp["reasons"]),
             "目标：" + "；".join(f"{x['goal']}({x['subject']}) {x['status']} 利害{x['stakes']}" + ("，有意等待" if x["intentional_wait"] else "") for x in p["V"]),
             "可达：" + ("；".join(f"{x['goal']} 独自{_n(x['alone'])} 合力{_n(x['together'])}" for x in p["R"]) or "无")]
    k = p["K"]
    if k["alive"] is not None:
        lines.append(f"玩家认知：剩 {k['alive']}/{k['initial']} 种可能；已知 {','.join(k['known']) or '无'}；可查 {','.join(k['leads']) or '无'}")
    if k["holders"]:
        lines.append("知情：" + "；".join(f"{x['npc']}知道{x['clue']}{'（在场）' if x['here'] else ''}" for x in k["holders"]))
    lines.append("未了：" + ("；".join(f"{d['id']} 已{d['age']}刻{'，到期' if d['overdue'] else ''}" for d in p["D"]) or "无"))
    lines.append("近事：" + "；".join(f"{e['id']} t{e['tick']} {e['type']} {e['actor'] or ''}>{e['target'] or ''}" for e in v["events"][-10:]))
    return lines


def render_prompt(inp: dict[str, Any]) -> str:
    """学生输入的唯一来源。只接受 observation 里的 input，碰不到标签文件。"""
    lines = [*render_scene(inp), "候选："]
    lines += [f"  {c['id']} [{c['authority'] or '-'}] {c['text']}{' 作用:' + ','.join(c['effects']) if c['effects'] else ''} 依据:{','.join(c['refs']) or '无'}" for c in inp["candidates"]]
    return "\n".join(lines)


def _n(x: Any) -> str:
    return "走不通" if x is None else f"≥{x}步"


def sft_row(o: dict[str, Any], lb: dict[str, Any]) -> dict[str, Any] | None:
    """监督样本：只在有明确偏好时出。并列最优全部保留，不硬选一个当唯一答案。"""
    c = {x["id"]: x for x in o["input"]["candidates"]}
    wins = {i: [p for p in lb["pairs"] if p["kind"] == "prefer" and p["chosen"] == i] for i in lb["best"]}
    able = [i for i in lb["best"] if wins[i]]
    if not able:
        return None
    # 并列最优里：能不介入就不介入，否则取赢得最多的；再并列就按编号（编号本来就是打乱的）
    pick = min(able, key=lambda i: (c[i]["verb"] != NO_OP, -len(wins[i]), i))
    count = Counter(b for p in wins[pick] for b in p["basis"])
    if c[pick]["verb"] != NO_OP and len(count) > 1:
        count.pop("cost", None)  # “没必要介入”是不介入的理由，不能拿来解释一次介入
    basis = [b for b, _ in count.most_common(2)]
    why = [REASON[b] for b in basis] if c[pick]["verb"] == NO_OP or basis != ["cost"] else ["代价最小的一种介入"]
    ans = {"candidate_id": pick, "cites": c[pick]["refs"][:3], "reason_code": basis[0], "why": "、".join(why),
           "tradeoff": "不花干预次数" if c[pick]["verb"] == NO_OP else "花掉一次干预"}
    return {"sample_id": o["sample_id"], "family": o["family"], "split": o["split"], "prompt": render_prompt(o["input"]),
            "completion": dumps(ans), "also_ok": [i for i in lb["best"] if i != pick], "label_source": lb["source"]}


def preference_rows(o: dict[str, Any], lb: dict[str, Any]) -> list[dict[str, Any]]:
    c = {x["id"]: x for x in o["input"]["candidates"]}
    prompt = render_prompt(o["input"])
    out = []
    for p in lb["pairs"]:
        if p["kind"] in ("insufficient", "uncertain"):
            continue
        base = {"sample_id": o["sample_id"], "family": o["family"], "split": o["split"], "prompt": prompt,
                "label_source": lb["source"], "kind": p["kind"]}
        if p["kind"] == "prefer":
            out.append({**base, "chosen": p["chosen"], "rejected": p["rejected"], "margin": p["margin"],
                        "agree": p["agree"], "basis": p["basis"], "cost_only": p["cost_only"],
                        "noop_side": "chosen" if c[p["chosen"]]["verb"] == NO_OP else
                        "rejected" if c[p["rejected"]]["verb"] == NO_OP else "none"})
        else:
            out.append({**base, "a": p["a"], "b": p["b"], **({"by_player": p["by_player"]} if p["kind"] == "depends" else {})})
    return out


# ---------------------------------------------------------------- 总入口


SIMILAR = 0.65  # 抹名后的结构特征重合到这个程度，就不许分在两个集合


def close_pairs(fams: list[str], at_least: float) -> list[dict[str, Any]]:
    """跨划分最相像的家族。雾港是另一套宿主，不参与比较。"""
    packs = {f: load_stage(f) for f in fams if not f.startswith("fog:")}
    out = [{"a": a, "b": b, "splits": [split_of(a), split_of(b)], "similarity": similarity(packs[a], packs[b])}
           for i, a in enumerate(packs) for b in list(packs)[i + 1:] if split_of(a) != split_of(b)]
    return sorted((x for x in out if x["similarity"] >= at_least), key=lambda x: (-x["similarity"], x["a"], x["b"]))


def generate(out: str | Path, seeds: int, seed0: int = 0, workers: int = 8, families: list[str] | None = None) -> dict[str, Any]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    fams = families or [f for fs in SPLITS.values() for f in fs]
    jobs = [{"family": f, "seed": s, "player": p} for f in fams for s in range(seed0, seed0 + seeds) for p in TEACHER_PLAYERS]
    t0 = time.time()
    with ProcessPoolExecutor(workers) as ex:
        runs = list(ex.map(one_run, jobs, chunksize=2))
    obs, seen, dropped = [], set(), 0
    keep: set[str] = set()
    for r in runs:
        for o in r["obs"]:
            sig = sha([o["family"], o["input"]])  # 同家族里一模一样的输入只留一份
            if sig in seen:
                dropped += 1
                continue
            seen.add(sig)
            keep.add(o["sample_id"])
            obs.append(o)
    labels = {x["sample_id"]: x for r in runs for x in r["labels"] if x["sample_id"] in keep}
    sft = [x for o in obs if (x := sft_row(o, labels[o["sample_id"]]))]
    pref = [x for o in obs for x in preference_rows(o, labels[o["sample_id"]])]
    und = list({u["item_id"]: u for r in runs for u in r["understanding"]}.values())
    files = {
        "observations": obs, "labels": [labels[o["sample_id"]] for o in obs],
        "rollouts": [x for r in runs for x in r["rollouts"] if x["sample_id"] in keep],
        "rejected": [x for r in runs for x in r["rejected"] if x["sample_id"] in keep],
        "understanding": und, "gold": [g for r in runs for g in r["gold"]], "sft": sft, "preferences": pref,
    }
    meta = {}
    for name, rows in files.items():
        body = "\n".join(map(dumps, rows)) + ("\n" if rows else "")
        (out / f"{name}.jsonl").write_text(body, encoding="utf-8")
        meta[name] = {"rows": len(rows), "sha256": hashlib.sha256(body.encode()).hexdigest()}
    man = {
        "dataset": DATASET, "host": SCHEMA, "teacher": TEACHER, "splits": {k: [f for f in v if f in fams] for k, v in SPLITS.items()},
        "seeds": [seed0, seed0 + seeds], "players": list(TEACHER_PLAYERS), "files": meta, "duplicates_dropped": dropped,
        "near_duplicates": close_pairs(fams, SIMILAR), "closest_across_splits": close_pairs(fams, 0.0)[:8],
        "structures": {f: structure_signature(load_stage(f)) for f in fams if not f.startswith("fog:")},
        "license": "项目自创舞台，随仓库 MIT 许可", "human_labels": 0, "faults": [f for r in runs for f in r["faults"]],
        "seconds": round(time.time() - t0, 1),
    }
    (out / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    return man


__all__ = ["Choice", "generate", "noop", "render_prompt", "SPLITS"]
