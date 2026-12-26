"""统一的监督样本：一种对话格式，三类能力，靠任务标签区分。

    A 结构理解   story.causes story.belief story.order story.open  host.qa
    B 状态预测   story.next story.delta                            host.transition host.effect
    C 导演提案   story.direct host.legal                                        search.choose search.propose

来源写在任务名的前半截，训练时可以按组取舍，不会混成一锅：
    story   公版作品的结构标注（模型标注，事实已对照原作）
    host    真实宿主的状态、转移、校验结果
    search  搜索教师的选择，是代理标签，单独的可选组

每行：{id, task, group, split, family, label_source, provenance, messages}。目标一律是紧凑 JSON，引用编号必须在输入里出现过。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, get_args

from loki.narrative.director import NO_OP
from loki.narrative.env import NarrativeEnv
from loki.narrative.host import rng, sha
from loki.narrative.policies import NoDirector, RandomDirector, RuleDirector, TEACHER_PLAYERS
from loki.narrative.project import SECRET as HIDDEN, public_state
from loki.narrative.stage import load_stage
from loki.training.dataset import dumps, render_scene, split_of
from loki.training.story_data import load_traces
from loki.training.story_trace import EventType, StoryEvent, StoryTrace

SCHEMA = "loki-sft/2"  # 2：题目写明答案格式
SYSTEM = "你是叙事导演的结构模型。按任务标签作答，只输出一个 JSON，引用只用输入里出现过的编号。"
GROUPS = {"understand": ["story.causes", "story.belief", "story.order", "story.open", "host.qa"],
          "predict": ["story.next", "story.delta", "host.transition", "host.effect"],
          "direct": ["story.direct", "host.legal", "search.choose", "search.propose"]}
GROUP_OF = {t: g for g, ts in GROUPS.items() for t in ts}
CAP = {"train": 150, "val": 60, "test": 60}  # 每个宿主家族、每个任务最多取这么多；故事样本全留
SPLIT_FILE = Path(__file__).with_name("story_splits.json")
SECRET = re.compile(r"truth\(|obs\(|claim\(|heard\(|decision\.vote|sway\(|concluded|\"Q\"|margin|teacher|salt|"
                    r"player_policy|seeker|wanderer|refuser")

ROLE = {"causes": "直接造成", "enables": "让它成为可能", "motivates": "给了动机"}
KNOW = {"knows": "知道", "believes_false": "误信", "suspects": "怀疑", "unknown": "不知道"}


# 写在每道题末尾。不写的话，没训练过的模型猜不到字段名，零样本对比就只是在比谁记住了格式
FORMAT = {
    "story.causes": '{"causes":[{"id":"编号","role":"作用"}]}',
    "story.belief": '{"status":"状态"}',
    "story.order": '{"first":"编号"}',
    "story.open": '{"open":["编号"]}',
    "story.next": '{"certainty":"possible","event":{"type":"' + "、".join(get_args(EventType)) + ' 之一","actor":"谁或null","target":"对谁或null","text":"发生什么"},"because":["编号"],"closes":["收掉的悬念编号"],"opens":["新悬念"]}',
    "story.delta": '{"beliefs":[{"who":"谁","claim":"什么事","status":"知道、误信、怀疑或不知道"}],"closes":["悬念编号"],"opens":["新悬念"]}',
    "story.direct": '{"verb":"动作","text":"安排什么","because":["编号"],"purpose":"setup、pressure、relief、reveal、payoff或space","leaves":{"who":"谁来决定","choice":"一句话写有哪些选项"}}',
    "host.qa": '{"answer":"选项原文"}',
    "host.legal": '{"legal":true或false,"reason":"可以执行，或不能执行的理由"}',
    "host.transition": '{"state":{"状态":变化后的值},"goals":{"目标名":"新状态"}}，只写变了的，没有变化就写空的 {}',
    "host.effect": '{"follow":"always、sometimes或never","goals":{"目标名，不带括号":["open、satisfied、failed 里可能的几种"]}}',
    "search.choose": '{"candidate_id":"编号","cites":["依据编号"],"reason_code":"字母","why":"理由","tradeoff":"代价"}',
    "search.propose": '{"verb":"动作","args":{"参数":"值"},"cites":["依据编号"],"why":"理由","tradeoff":"代价"}',
}


def row(task: str, split: str, family: str, source: str, prov: dict[str, Any], body: str, target: Any) -> dict[str, Any]:
    user = f"[{task}]\n{body}\n答案格式：{FORMAT[task]}"
    return {"id": "x_" + sha([task, family, user]), "schema": SCHEMA, "task": task, "group": GROUP_OF[task], "split": split,
            "family": family, "label_source": source, "provenance": prov,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user},
                         {"role": "assistant", "content": dumps(target)}]}


# ---------------------------------------------------------------- 故事


class _Log:
    """一段事件表。编号按显示位置重排，否则标注里的 e1、e2 会直接说出真实先后。"""

    def __init__(self, t: StoryTrace, events: list[StoryEvent]):
        self.names = {a.id: a.name for a in t.actors}
        self.of = {e.id: f"E{i + 1}" for i, e in enumerate(events)}
        self.text = "\n".join(f"{self.of[e.id]} {e.summary}" for e in events)


def story_rows(t: StoryTrace, split: str) -> list[dict[str, Any]]:
    fam, src = f"story.{t.story_id}", f"model:{t.annotator.name}"
    prov = {"kind": "story_trace", "work": t.source.work, "author": t.source.author, "facts": "checked_against_original"}
    order, told = sorted(t.events, key=lambda e: e.order), sorted(t.events, key=lambda e: e.told)
    at = {e.id: e for e in t.events}
    linear = all(e.order == e.told for e in t.events)
    out: list[dict[str, Any]] = []

    def add(task: str, body: str, target: Any) -> None:
        out.append(row(task, split, fam, src, prov, body, target))

    def pending(i: int) -> list[Any]:
        return [d for d in t.dependencies if at[d.opened].order <= i and (d.closed is None or at[d.closed].order > i)]

    for e in order:
        past = [x for x in order if x.order <= e.order]
        log = _Log(t, past)
        if e.causes and len(past) >= 3:
            add("story.causes", f"已经发生：\n{log.text}\n问：{log.of[e.id]} 由哪些事引起，各起什么作用？作用只用：{'、'.join(ROLE.values())}",
                {"causes": [{"id": log.of[c.event], "role": ROLE[c.kind]} for c in sorted(e.causes, key=lambda c: at[c.event].order)]})
        before = _Log(t, past[:-1])
        # 读者的认知按讲述顺序算，倒叙故事里和“刚发生的事”对不上，只在顺叙故事里用
        beliefs = [{"who": "读者" if k.observer == "audience" else log.names[k.observer], "claim": k.claim, "status": KNOW[k.status]}
                   for k in t.knowledge if k.after == e.id and (linear or k.observer != "audience")]
        opens = [d.text for d in t.dependencies if d.opened == e.id]
        shut = [d for d in t.dependencies if d.closed == e.id and d.opened != e.id]
        if len(past) < 4:
            continue
        hang = pending(e.order - 1)
        dep = {d.id: f"D{i + 1}" for i, d in enumerate(hang)}
        todo = "\n".join(f"{dep[d.id]} {d.text}" for d in hang) or "无"
        add("story.next", f"已经发生：\n{before.text}\n还悬着：\n{todo}\n接下来可能怎样发展？给出一种有来由的走向。",
            {"certainty": "possible", "event": {"type": e.type, "actor": log.names.get(e.actor or ""), "target": log.names.get(e.target or ""),
                                                "text": e.summary},
             "because": [before.of[c.event] for c in sorted(e.causes, key=lambda c: at[c.event].order)],
             "closes": [dep[d.id] for d in shut], "opens": opens})
        if beliefs or opens or shut:
            add("story.delta", f"已经发生：\n{before.text}\n还悬着：\n{todo}\n刚刚发生：{e.summary}\n这件事改变了什么？列出能确定的认知变化、收掉的和新开的悬念。",
                {"beliefs": beliefs, "closes": [dep[d.id] for d in shut], "opens": opens})
    for m in t.moves:
        i = at[m.at].order
        log, hang = _Log(t, order[:i]), pending(i)
        add("story.direct", f"已经发生：\n{log.text}\n还悬着：\n" + ("\n".join(f"- {d.text}" for d in hang) or "无")
            + "\n你是导演，只能动环境、消息和场合，不能替角色决定。动作：hint 提示；recall 重提旧事；opportunity 环境变化或意外；invite 让人来到一处；floor 给人开口的场合；no_op 不介入。\n此刻怎么安排？",
            {"verb": m.verb, "text": m.text, "because": sorted((log.of[b] for b in m.because), key=lambda x: int(x[1:])), "purpose": m.purpose,
             "leaves": {"who": log.names.get(m.decider or ""), "choice": m.choice}})
    for k in t.knowledge:
        # 角色按发生顺序，读者按讲述顺序
        seen = [e for e in told if e.told <= at[k.after].told] if k.observer == "audience" else [e for e in order if e.order <= at[k.after].order]
        log = _Log(t, seen)
        who = "读者" if k.observer == "audience" else log.names[k.observer]
        add("story.belief", f"{'讲到这里' if k.observer == 'audience' else '已经发生'}：\n{log.text}\n问：此刻{who}对「{k.claim}」是什么状态？只用：{'、'.join(KNOW.values())}",
            {"status": KNOW[k.status]})
    for i in sorted({len(order) // 3, len(order) // 2, 2 * len(order) // 3, len(order) - 1}):
        ds = [d for d in t.dependencies if at[d.opened].order <= i]
        live = {d.id for d in pending(i)}
        if 0 < len(live) < len(ds):
            rng(t.story_id, i, "open").shuffle(ds)
            log = _Log(t, order[:i])
            add("story.open", f"已经发生：\n{log.text}\n悬念：\n" + "\n".join(f"D{n + 1} {d.text}" for n, d in enumerate(ds)) + "\n问：哪些到现在还没有结果？",
                {"open": [f"D{n + 1}" for n, d in enumerate(ds) if d.id in live]})
    pairs = [(a, b) for i, a in enumerate(told) for b in told[i + 1:]]
    flip, keep = [p for p in pairs if p[0].order > p[1].order], [p for p in pairs if p[0].order < p[1].order]
    n = min(4, len(flip), len(keep))  # 倒叙和顺叙各取一样多，免得一律答“后讲的先发生”
    r, log = rng(t.story_id, "order"), _Log(t, told)
    for a, b in r.sample(flip, n) + r.sample(keep, n):
        x, y = log.of[a.id], log.of[b.id]
        add("story.order", f"按讲述的先后：\n{log.text}\n问：{x} 和 {y}，实际上哪件先发生？", {"first": x if a.order < b.order else y})
    return out


# ---------------------------------------------------------------- 宿主


def short(text: str) -> str:
    """actual:e0007 → e7。同一局里一一对应，提交前按局面里的事件表换回去。"""
    return re.sub(r"(?<![A-Za-z0-9_])[A-Za-z_]+:e0*(\d+)(?![0-9])", r"e\1", text)


def full_id(alias: str, view: dict[str, Any]) -> str | None:
    """把模型引用的 e7 换回宿主编号；局面里没有就是 None，不许猜。"""
    ids = [e["id"] for e in view["events"]] + [r for d in view["projection"]["D"] for r in d.get("refs", [])]
    return next((i for i in ids if short(i) == alias), None)


def facts(state: dict[str, Any]) -> str:
    return "；".join(f"{k}={_v(v)}" for k, v in sorted(state.items()) if v not in (0, False, None, ""))


def _v(v: Any) -> Any:
    return {True: "是", False: "否", None: "无"}.get(v, v) if isinstance(v, bool) or v is None else v


def scene(inp: dict[str, Any]) -> str:
    v = inp["view"]
    offers = "；".join(call(o["verb"], {k: x for k, x in o.items() if k in ("npc", "place", "clue")}) for o in v["offers"]) or "无"
    return short("\n".join([*render_scene(inp), f"生效中的提示：{'、'.join(v['hints']) or '无'}", f"没回应的邀请和场合：{offers}", "局面（没列的是 0、否或无）：" + facts(inp["view"]["state"])]))


@lru_cache(maxsize=None)
def moves(family: str) -> str:
    """这个舞台给导演的动作和能填的名字。是公开声明，不说眼下哪些合法。"""
    p = load_stage(family)
    who = "、".join(f"{a}({p.name(a)})" for a in sorted(p.actors) if a != "player")
    place = "、".join(f"{a}({p.name(a)})" for a in sorted(p.entities.get("place", {})))
    clue = "、".join(f"{c}({s.text})" for c, s in sorted(p.clues.items()))
    more = "、".join(f"{i}({p.name(i)})" for k in ("task", "res") for i in sorted(p.entities.get(k, {})))
    opp = "\n".join(f"  {o.id}：{o.text}（{'前提 ' + ','.join(o.when) + '；' if o.when else ''}作用 {','.join(o.do)}）" for o in sorted(p.opportunities, key=lambda o: o.id))
    return (f"角色：{who}\n地点：{place}\n" + (f"线索：{clue}\n" if clue else "") + (f"其他：{more}\n" if more else "")
            + "动作：hint(target) 提示；recall(event,target) 重提旧事；invite(npc,place) 捎话请人；floor(npc,clue) 给人开口的场合；opportunity(id) 机会；no_op() 不干预"
            + (f"\n机会：\n{opp}" if opp else ""))


def call(verb: str, args: dict[str, Any]) -> str:
    return short(f"{verb}({','.join(f'{k}={v}' for k, v in sorted(args.items()))})")


def _attempts(env: NarrativeEnv, view: dict[str, Any], r: Any) -> list[list[tuple[str, dict[str, str]]]]:
    """按动词分组的提案，名字都真实存在。乱写名字的反例太容易，不要。"""
    p = env.host.pack
    npcs, clues = [a for a in sorted(p.actors) if a != "player"], sorted(p.clues)
    seen = [e for e in view["events"] if e["actor"] in npcs or e["target"] in npcs]
    pools = [[("hint", {"target": c}) for c in clues], [("opportunity", {"id": o.id}) for o in p.opportunities],
             [("invite", {"npc": a, "place": b}) for a in npcs for b in sorted(p.entities.get("place", {}))],
             [("floor", {"npc": a, "clue": c}) for a in npcs for c in clues],
             [("recall", {"event": e["id"], "target": e["actor"] if e["actor"] in npcs else e["target"]}) for e in seen]]
    r.shuffle(pools)
    for x in pools:
        r.shuffle(x)
    return pools


# 这些理由从导演看得到的东西里推不出来（谁在场、会不会毁掉谜题），出成题就是教模型瞎猜
OPAQUE = ("玩家没有亲历过这件事", "会让还能解开的谜变成解不开")
RECIPES = {  # 对照实验各用哪些任务；search.* 是代理标签，单独一组
    "understand": GROUPS["understand"], "predict": GROUPS["predict"],
    "core": [*GROUPS["understand"], *GROUPS["predict"], "story.direct", "host.legal"],
    "core_search": [t for ts in GROUPS.values() for t in ts]}


def host_run(job: dict[str, Any]) -> dict[str, Any]:
    """照原样重跑一局（不做推演），逐 tick 记下转移，决策点记下提案是否合法。摘要必须和原数据一致。"""
    fam, seed, player = job["family"], job["seed"], job["player"]
    env = NarrativeEnv(fam, seed, player)
    behave = (NoDirector(), RandomDirector(seed), RuleDirector())[(seed + TEACHER_PLAYERS.index(player)) % 3]
    prov = {"kind": "host_trace", "seed": seed, "player_policy": player, "stage_hash": env.host.fingerprint()["stage_hash"]}
    out: list[dict[str, Any]] = []
    split = split_of(fam)

    def add(task: str, tick: int, body: str, target: Any) -> None:
        out.append(row(task, split, fam, "host", {**prov, "tick": tick}, body, target))

    h = env.host
    while not env.done:
        sa = public_state(h)
        done = {g: s for g, s in h.goal_status.items()}
        evs = env.tick()
        # 写到隐藏状态的事件（谁投了什么、猜对没有）不进题目
        if not any(k[0] in HIDDEN for e in evs for k, _ in h.scope.events[e.id].writes):
            sb = public_state(h)
            delta = {k: _v(sb.get(k)) for k in sorted({*sa, *sb}) if sa.get(k) != sb.get(k)}
            goals = {g: s for g, s in h.goal_status.items() if s != done[g]}
            acts = [e for e in evs if not e.type.startswith("goal_") and e.type != "curtain"]
            if acts:
                what = "\n".join(f"- {e.type} {e.actor or ''}>{e.target or ''} {e.data.get('text', '')}" for e in acts)
                add("host.transition", h.tick, f"第 {h.tick - 1} 刻的局面（没列的是 0、否或无）：{facts(sa)}\n目标：{'；'.join(f'{g} {s}' for g, s in done.items())}\n这一刻发生：\n{what}\n哪些状态变了？写变化后的值。",
                    {"state": delta, "goals": goals})
        if env.reasons:
            req = env.ask()
            r = rng(fam, seed, player, h.tick, "legal")
            if env.director.budget > 0:
                # 同一局面、同一动词，合法和不合法成对出：只看动词猜不出答案
                got: dict[bool, Any] = {}
                for pool in _attempts(env, req.view, r):
                    got = {}
                    for verb, args in pool:
                        err = h.precheck(verb, args)
                        if err not in OPAQUE:
                            got.setdefault(err is None, (verb, args, err))
                    if len(got) == 2:
                        break
                body = scene({"reasons": req.reasons, "budget": req.budget, "view": req.view})
                for ok in (True, False):
                    if len(got) == 2:
                        verb, args, err = got[ok]
                        add("host.legal", h.tick, f"{body}\n用过的机会：{'、'.join(sorted(h.used)) or '无'}\n{moves(fam)}\n提案：{call(verb, args)}\n现在能执行吗？",
                            {"legal": ok, "reason": err or "可以执行"})
            env.submit(behave.choose(req.model_copy(deep=True)), behave.name)
    return {"key": [fam, seed, player], "digest": env.digest(), "rows": out}


def _read(d: Path, name: str) -> Iterable[dict[str, Any]]:
    with (d / f"{name}.jsonl").open(encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def recorded_rows(d: Path) -> list[dict[str, Any]]:
    """从已有数据转换：理解题、反事实后果、教师选择。"""
    out = []
    for u in _read(d, "understanding"):
        i = u["input"]
        out.append(row("host.qa", u["split"], u["family"], "host", u["provenance"],
                       "已经发生：\n" + "\n".join(i["log"]) + f"\n问：{i['question']}\n选项：{'、'.join(map(str, i['options']))}", {"answer": u["answer"]}))
    obs = {o["sample_id"]: o for o in _read(d, "observations")}
    runs: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for x in _read(d, "rollouts"):
        runs[x["sample_id"], x["candidate"]].append(x)
    scenes = {sid: scene(o["input"]) for sid, o in obs.items()}
    # 局面和动作完全一样的推演并在一起：分支越多，“可能走向哪里”越准
    pooled: dict[str, tuple[dict[str, Any], list[str], list[Any]]] = {}
    for (sid, cid), rs in runs.items():
        o = obs[sid]
        c = next(c for c in o["input"]["candidates"] if c["id"] == cid)
        if c["verb"] == NO_OP:
            continue
        body = (f"{scenes[sid]}\n导演执行：{c['text']}  {call(c['verb'], c['args'])}{' 作用:' + ','.join(c['effects']) if c['effects'] else ''}"
                "\n往后 8 刻，不同的玩家会让它走向哪里？follow 是有没有人接（always、sometimes、never），goals 列出每个未决目标可能的状态。")
        _, sids, all_runs = pooled.setdefault(body, (o, [], []))
        sids.append(sid)
        all_runs += rs
    for body, (o, sids, rs) in pooled.items():
        lost = sum(x["wasted"] > 0 for x in rs)
        live = [v["goal"] for v in o["input"]["view"]["projection"]["V"] if v["status"] == "open"]
        out.append(row("host.effect", o["split"], o["family"], "host",
                       {"kind": "simulated_branch", "sample_ids": sorted(set(sids)), "branches": len(rs), "horizon": 8}, body,
                       {"follow": "never" if lost == len(rs) else "always" if lost == 0 else "sometimes",
                        "goals": {g: sorted({x["outcome"]["goals"][g] for x in rs}) for g in live}}))
    for s in _read(d, "sft"):
        o, ans = obs[s["sample_id"]], json.loads(s["completion"])
        prov = {"kind": "search_proxy", "sample_id": s["sample_id"], "also_ok": s["also_ok"]}
        c = next(c for c in o["input"]["candidates"] if c["id"] == ans["candidate_id"])
        out.append(row("search.choose", s["split"], s["family"], "search_proxy", prov,
                       short(s["prompt"]) + "\n选一个。", {**ans, "cites": [short(x) for x in ans["cites"]]}))
        if s["family"].startswith("fog:"):  # 雾港没有公开的动作清单
            continue
        sc = scenes[s["sample_id"]]
        if all(re.search(rf"\b{short(x)}\b", sc) for x in [*ans["cites"], *(v for k, v in c["args"].items() if k == "event")]):  # 依据太旧、局面里已经看不到的不出题
            out.append(row("search.propose", s["split"], s["family"], "search_proxy", prov,
                           f"{sc}\n{moves(s['family'])}\n提一个动作，或者不干预。",
                           {"verb": c["verb"], "args": {k: short(v) for k, v in c["args"].items()}, "cites": [short(x) for x in ans["cites"]],
                            "why": ans["why"], "tradeoff": ans["tradeoff"]}))
    return out


# ---------------------------------------------------------------- 总入口


def frozen_splits(ids: Iterable[str]) -> dict[str, str]:
    """故事划分只认登记表。加新故事不会让旧故事换集合；没登记就报错。"""
    reg = json.loads(SPLIT_FILE.read_text(encoding="utf-8"))
    missing = sorted(set(ids) - set(reg["stories"]))
    if missing:
        raise ValueError(f"故事没有登记划分：{'、'.join(missing)}")
    for host, story in reg["lineage"].items():
        if split_of(host) != reg["stories"][story]:
            raise ValueError(f"{host} 和 {story} 同源，却不在同一集合")
    return {i: reg["stories"][i] for i in ids}


def _claim(task: str, answer: str) -> str:
    """答案里真正作数的部分。提案只看动作和依据，理由措辞不同不算矛盾。"""
    if task != "search.propose":
        return answer
    a = json.loads(answer)
    return dumps([a.get("verb"), a.get("args"), a.get("cites")])


def tidy(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """去重；同一输入有两种答案的整组丢掉（信息不够，学不到东西）；宿主样本按家族封顶。"""
    same: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in rows:
        same[x["messages"][1]["content"]].append(x)
    drop: Counter[str] = Counter()
    kept: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for xs in same.values():
        t = xs[0]["task"]
        said = Counter(x["messages"][2]["content"] for x in xs)
        if len({_claim(t, a) for a in said}) > 1:
            drop[f"{t}/答案冲突"] += len(xs)
            continue
        drop[f"{t}/重复"] += len(xs) - 1
        top = min(said, key=lambda a: (-said[a], a))
        kept[t, xs[0]["family"]].append(next(x for x in xs if x["messages"][2]["content"] == top))
    out = []
    for (t, fam), xs in sorted(kept.items()):
        cap = len(xs) if fam.startswith("story.") else CAP[xs[0]["split"]]
        out += sorted(xs, key=lambda x: x["id"])[:cap]
        drop[f"{t}/封顶"] += max(0, len(xs) - cap)
    return out, {k: v for k, v in sorted(drop.items()) if v}


def problems(rows: list[dict[str, Any]]) -> list[str]:
    """能机器查的都在这里查。任何一条都不许带着出厂。"""
    bad: list[str] = []
    fam: dict[str, set[str]] = defaultdict(set)
    text: dict[str, set[str]] = defaultdict(set)
    for x in rows:
        user, ans = x["messages"][1]["content"], x["messages"][2]["content"]
        fam[x["family"]].add(x["split"])
        text[user].add(x["split"])
        try:
            t = json.loads(ans)
        except ValueError:
            bad.append(f"{x['id']}：目标不是 JSON")
            continue
        m = SECRET.search(user)
        if m:
            bad.append(f"{x['id']}：输入里出现 {m.group(0)}")
        cites = [*t.get("cites", []), *t.get("because", []), *t.get("closes", []), *t.get("open", []), *(c["id"] for c in t.get("causes", []))]
        if "first" in t:
            cites.append(t["first"])
        bad += [f"{x['id']}：引用 {c} 不在输入里" for c in cites if not re.search(rf"(?<![A-Za-z0-9]){re.escape(c)}(?![0-9])", user)]
        if x["task"] == "story.next" and t["event"]["text"] in user:
            bad.append(f"{x['id']}：答案已经写在输入里")
        if x["group"] != GROUP_OF[x["task"]]:
            bad.append(f"{x['id']}：任务和分组不符")
    bad += [f"{f} 跨了划分" for f, s in fam.items() if len(s) > 1]
    bad += ["同一输入跨了划分" for s in text.values() if len(s) > 1]
    return bad


def lengths(rows: list[dict[str, Any]], counts: list[int]) -> dict[str, dict[str, int]]:
    """counts 按 rows × 三条消息的顺序给出。写回每行，并按任务汇总。"""
    by: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for i, x in enumerate(rows):
        s, u, a = counts[3 * i:3 * i + 3]
        x["tokens"] = {"prompt": s + u, "target": a}
        by[x["task"]].append((s + u + a, a))
    out = {}
    for t, v in sorted(by.items()):
        whole, tgt = sorted(a for a, _ in v), sorted(b for _, b in v)
        out[t] = {"p50": whole[len(v) // 2], "p95": whole[int(len(v) * .95)], "max": whole[-1], "target_p50": tgt[len(v) // 2], "target_max": tgt[-1]}
    return out


def guessing(rows: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """不看题目能得多少分：always 是永远答训练集最常见的答案，cue 是只看一个表面特征。模型要明显高过它们才算学到东西。"""
    def cue(x: dict[str, Any]) -> str:
        u = x["messages"][1]["content"]
        if x["task"] in ("host.legal", "host.effect"):
            m = re.findall(r"(?:提案：|  )(hint|recall|invite|floor|opportunity)\(", u)
            return m[-1] if m else ""
        if x["task"] == "host.qa":
            return re.sub(r"E\d+|「.*?」", "", u.split("\n问：")[1].split("\n答案格式")[0])[-60:]
        if x["task"] == "story.belief":
            return "读者" if "讲到这里" in u else "角色"
        return ""

    out = {}
    for t in sorted({x["task"] for x in rows}):
        tr, te = ([x for x in rows if x["task"] == t and x["split"] == s] for s in ("train", "test"))
        if not tr or not te:
            continue
        ans = Counter(x["messages"][2]["content"] for x in tr)
        by: dict[str, Counter[str]] = defaultdict(Counter)
        for x in tr:
            by[cue(x)][x["messages"][2]["content"]] += 1
        top = ans.most_common(1)[0][0]
        hit = [x["messages"][2]["content"] == top for x in te]
        hit2 = [x["messages"][2]["content"] == (by[cue(x)] or ans).most_common(1)[0][0] for x in te]
        out[t] = {"always": round(sum(hit) / len(te), 3), "cue": round(sum(hit2) / len(te), 3)}
    return out


def count_tokens(job: tuple[str, list[str]]) -> list[int]:
    """只读词表，不加载权重。不含对话模板自己的十来个标记。"""
    import llama_cpp
    m = llama_cpp.Llama(job[0], vocab_only=True, verbose=False)
    memo: dict[str, int] = {}
    return [memo[s] if s in memo else memo.setdefault(s, len(m.tokenize(s.encode(), add_bos=False, special=False))) for s in job[1]]


def measure(texts: list[str], gguf: str | Path, workers: int) -> list[int]:
    n = max(1, -(-len(texts) // workers))
    with ProcessPoolExecutor(workers) as ex:
        return [k for part in ex.map(count_tokens, [(str(gguf), texts[i:i + n]) for i in range(0, len(texts), n)]) for k in part]


def build(stories: str | Path, host: str | Path, workers: int = 8) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    traces, bad = load_traces(stories)
    if bad:
        raise ValueError(f"故事标注不合格：{bad[0]}")
    split = frozen_splits([t.story_id for t in traces])
    rows = [x for t in traces for x in story_rows(t, split[t.story_id])]
    host = Path(host)
    gold = {(g["family"], g["provenance"]["seed"], g["provenance"]["player_policy"]): g["provenance"]["final_digest"]
            for g in _read(host, "gold") if not g["family"].startswith("fog:")}
    jobs = [{"family": f, "seed": s, "player": p} for f, s, p in sorted(gold)]
    with ProcessPoolExecutor(workers) as ex:
        for r in ex.map(host_run, jobs, chunksize=8):
            if r["digest"] != gold[tuple(r["key"])]:
                raise ValueError(f"重跑和原数据对不上：{r['key']}")
            rows += r["rows"]
    rows, drop = tidy(rows + recorded_rows(host))
    return rows, {"stories": len(traces), "host_runs": len(jobs), "dropped": drop}


def write(stories: str | Path, host: str | Path, out: str | Path, vocab: str | Path | None = None, workers: int = 8) -> dict[str, Any]:
    rows, info = build(stories, host, workers)
    bad = problems(rows)
    if bad:
        raise ValueError(f"{len(bad)} 处不合格，例如：{'；'.join(bad[:5])}")
    size = lengths(rows, measure([m["content"] for x in rows for m in x["messages"]], vocab, workers)) if vocab else None
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    files = {}
    for sp in ("train", "val", "test"):
        body = "".join(dumps(x) + "\n" for x in sorted((x for x in rows if x["split"] == sp), key=lambda x: x["id"]))
        (out / f"{sp}.jsonl").write_text(body, encoding="utf-8")
        files[sp] = {"rows": body.count("\n"), "sha256": hashlib.sha256(body.encode()).hexdigest()}
    table: dict[str, dict[str, int]] = defaultdict(lambda: {"train": 0, "val": 0, "test": 0})
    fams: dict[str, set[str]] = defaultdict(set)
    for x in rows:
        table[x["task"]][x["split"]] += 1
        fams[f"{'story' if x['family'].startswith('story.') else 'host'}/{x['split']}"].add(x["family"])
    man = {"schema": SCHEMA, "system": SYSTEM, "groups": GROUPS, "recipes": {k: {"tasks": v, "train_rows": sum(table[t]["train"] for t in v)} for k, v in RECIPES.items()}, "files": files, "tasks": dict(sorted(table.items())),
           "families": {k: sorted(v) for k, v in sorted(fams.items())}, "cap": CAP, **info, "guessing": guessing(rows), "tokens": size,
           "vocab": Path(vocab).name if vocab else None, "human_review": "pending",
           "not_blind": "测试家族在开发中看过汇总，不能当盲测"}
    (out / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return man


def samples(out: str | Path) -> str:
    """每个任务挑一条长度居中的训练样本，给人读。"""
    rows = list(_read(Path(out), "train"))
    s = ["# 训练样本小样", "", "每个任务一条，取训练集里长度居中的。由 `loki lab sft` 生成，不要手改。", "", f"系统提示：{SYSTEM}", ""]
    for g, ts in GROUPS.items():
        for t in ts:
            xs = sorted((x for x in rows if x["task"] == t), key=lambda x: (len(x["messages"][1]["content"]), x["id"]))
            if xs:
                x = xs[len(xs) // 2]
                s += [f"## {t}（{g}）", "", f"来源 `{x['label_source']}`，家族 `{x['family']}`", "", "```text", x["messages"][1]["content"], "```", "", "```json",
                      x["messages"][2]["content"], "```", ""]
    return "\n".join(s)
