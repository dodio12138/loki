"""统一的监督样本：一种对话格式，三类能力，靠任务标签区分。

    A 结构理解   story.causes story.link story.belief story.order story.open  host.qa
    B 状态预测   story.next story.delta story.end story.bridge                            host.transition host.effect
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
from loki.narrative.stage import load_stage, parse
from loki.training.dataset import dumps, render_scene, split_of
from loki.training.story_data import load_traces
from loki.training.story_trace import EventType, StoryEvent, StoryTrace

SCHEMA = "loki-sft/5"  # 2：题目写明答案格式；3：先写依据再下判断，答案按题面格式的顺序写；4：因果题逐件核对，另加成对的因果题；5：先定结局再补中间
SYSTEM = "你是叙事导演的结构模型。按任务标签作答，只输出一个 JSON，引用只用输入里出现过的编号。"
GROUPS = {"understand": ["story.causes", "story.link", "story.belief", "story.order", "story.open", "host.qa"],
          "predict": ["story.next", "story.delta", "story.end", "story.bridge", "host.transition", "host.effect"],
          "direct": ["story.direct", "host.legal", "search.choose", "search.propose"]}
GROUP_OF = {t: g for g, ts in GROUPS.items() for t in ts}
FEW = 60  # 训练集里，一个家族的同一种介入最多取这么多，免得一两个舞台的招牌动作盖过别的
CAP = {"train": 150, "val": 60, "test": 60}  # 每个宿主家族、每个任务最多取这么多；故事样本全留
SPLIT_FILE = Path(__file__).with_name("story_splits.json")
SECRET = re.compile(r"truth\(|obs\(|claim\(|heard\(|decision\.vote|sway\(|concluded|\"Q\"|margin|teacher|salt|"
                    r"player_policy|seeker|wanderer|refuser")

# 怎样才算直接原因。前面的事六成以上都间接牵得到，只问“少了它会不会发生”分不开，还要问中间有没有隔着别的事
DIRECT = "少了它，{e} 就不会这样发生，而且中间没隔着别的事，才算直接"
LINKS = 12  # 每个故事最多取这么多对“是”和“否”
BRIDGES = 12  # 每个故事，“还缺一步”和“不缺了”各最多取这么多
KNOW = {"knows": "知道", "believes_false": "误信", "suspects": "怀疑", "unknown": "不知道"}
# 把状态拆成两步：他信没信，事情属不属实。只是把标注的状态说开，没有添新判断；起疑的事标注没说真假，就不写
STEPS = {"knows": {"belief": "信了", "fact": "属实"}, "believes_false": {"belief": "信了", "fact": "不属实"},
         "suspects": {"belief": "起疑"}, "unknown": {"belief": "没察觉"}}


# 写在每道题末尾。不写的话，没训练过的模型猜不到字段名，零样本对比就只是在比谁记住了格式
FORMAT = {
    "story.causes": '{"check":["从近到远，每件写编号加直接、间接或无关"],"causes":["编号"]}',
    "story.link": '{"direct":"是或否"}',
    "story.belief": '{"belief":"信了、起疑或没察觉","fact":"属实或不属实，信了才写","status":"状态"}',
    "story.order": '{"first":"编号"}',
    "story.open": '{"open":["编号"]}',
    "story.next": '{"certainty":"possible","event":{"type":"' + "、".join(get_args(EventType)) + ' 之一","actor":"谁或null","target":"对谁或null","text":"发生什么"},"because":["编号"],"closes":["收掉的悬念编号"],"opens":["新悬念"]}',
    "story.end": '{"steps":[{"closes":["收掉的悬念编号"],"text":"发生什么"}]}',
    "story.bridge": '{"have":["编号"],"lack":"是或否","event":{"type":"' + "、".join(get_args(EventType)) + ' 之一","actor":"谁或null","target":"对谁或null","text":"发生什么"}}，不缺就不写 event',
    "story.delta": '{"beliefs":[{"who":"谁","claim":"什么事","status":"知道、误信、怀疑或不知道"}],"closes":["悬念编号"],"opens":["新悬念"]}',
    "story.direct": '{"because":["编号"],"purpose":"setup、pressure、relief、reveal、payoff或space","verb":"动作","text":"安排什么","leaves":{"who":"谁来决定","choice":"一句话写有哪些选项"}}',
    "host.qa": '{"answer":"选项原文"}',
    "host.legal": '{"check":["逐条写要核对的状态=现在的值，局面里没有的写没列"],"legal":true或false,"reason":"可以执行，或不能执行的理由"}',
    "host.transition": '{"state":{"状态":变化后的值},"goals":{"目标名":"新状态"}}，只写变了的，没有变化就写空的 {}',
    "host.effect": '{"follow":"always、sometimes或never","goals":{"目标名，不带括号":["open、satisfied、failed 里可能的几种"]}}',
    "search.choose": '{"candidate_id":"编号","cites":["依据编号"],"reason_code":"字母","why":"理由","tradeoff":"代价"}',
    "search.propose": '{"why":"理由","verb":"动作","args":{"参数":"值"},"cites":["依据编号"],"tradeoff":"代价"}',
}


def answer(o: Any) -> str:
    """答案保持写入的先后。训练时模型从左往右写，依据必须排在判断前面，不能按字母重排。"""
    return json.dumps(o, ensure_ascii=False, separators=(",", ":"))


def row(task: str, split: str, family: str, source: str, prov: dict[str, Any], body: str, target: Any) -> dict[str, Any]:
    user = f"[{task}]\n{body}\n答案格式：{FORMAT[task]}"
    return {"id": "x_" + sha([task, family, user]), "schema": SCHEMA, "task": task, "group": GROUP_OF[task], "split": split,
            "family": family, "label_source": source, "provenance": prov,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user},
                         {"role": "assistant", "content": answer(target)}]}


# ---------------------------------------------------------------- 故事


class _Log:
    """一段事件表。编号按显示位置重排，否则标注里的 e1、e2 会直接说出真实先后。"""

    def __init__(self, t: StoryTrace, events: list[StoryEvent]):
        self.names = {a.id: a.name for a in t.actors}
        self.of = {e.id: f"E{i + 1}" for i, e in enumerate(events)}
        self.text = "\n".join(f"{self.of[e.id]} {e.summary}" for e in events)


def relation(at: dict[str, StoryEvent], x: str, e: str) -> str:
    """x 对 e 是直接、间接还是无关。直接照标注；间接是顺着标注的因果往上能走到，没有添新判断。"""
    todo, seen = [c.event for c in at[e].causes], set()
    if x in todo:
        return "直接"
    while todo:
        y = todo.pop()
        if y == x:
            return "间接"
        if y not in seen:
            seen.add(y)
            todo += [c.event for c in at[y].causes]
    return "无关"


def even_links(t: StoryTrace, at: dict[str, StoryEvent]) -> list[tuple[StoryEvent, StoryEvent]]:
    """隔得一样远的“是”和“否”取一样多。直接原因四成就是前一件事，不配平，模型只看远近就能蒙对。"""
    by: dict[int, tuple[list[Any], list[Any]]] = defaultdict(lambda: ([], []))
    for e in at.values():
        if e.causes and e.order >= 3:
            for x in at.values():
                if x.order < e.order:
                    by[e.order - x.order][relation(at, x.id, e.id) != "直接"].append((x, e))
    r, out = rng(t.story_id, "link"), []
    for d in sorted(by):
        yes, no = (sorted(v, key=lambda p: p[1].order) for v in by[d])
        n = min(len(yes), len(no))
        out += zip(r.sample(yes, n), r.sample(no, n))
    return [p for pair in r.sample(out, min(LINKS, len(out))) for p in pair]


def landing(t: StoryTrace, at: dict[str, StoryEvent], k: int) -> tuple[list[Any], list[tuple[StoryEvent, list[Any]]]]:
    """开头 k 件事留下的悬念，和它们在后面怎么收：按先后排的几件事，各收掉哪些。最后一件是全篇最后收悬念的事，即使它不收开头的。"""
    hang = [d for d in t.dependencies if at[d.opened].order <= k and (d.closed is None or at[d.closed].order > k)]
    shut: dict[str, list[Any]] = defaultdict(list)
    for d in hang:
        if d.closed:
            shut[d.closed].append(d)
    ends = [at[d.closed] for d in t.dependencies if d.closed and at[d.closed].order > k]
    if not shut or not ends:
        return hang, []
    last = max(ends, key=lambda e: e.order)
    return hang, [(at[i], shut.get(i, [])) for i in sorted({*shut, last.id}, key=lambda i: at[i].order)]


def backward(at: dict[str, StoryEvent], k: int, fixed: list[str]) -> list[tuple[list[StoryEvent], StoryEvent, list[str], StoryEvent | None]]:
    """从结局往回补。每一步看最早一件前因没齐的事，补上离它最近的那个缺的前因，直到都接上开头。

    返回每一步的（后面已定的事，正在问的事，已经有的直接原因，缺的那件或 None）。生成时走的就是同一条路。
    """
    front, tail, done, out = {i for i, e in at.items() if e.order <= k}, set(fixed), set(), []
    while todo := sorted((at[i] for i in tail - done), key=lambda e: e.order):
        e, seen = todo[0], sorted((at[i] for i in tail), key=lambda x: x.order)
        need = sorted((c.event for c in e.causes), key=lambda i: at[i].order)
        miss = [i for i in need if i not in front | tail]
        out.append((seen, e, [i for i in need if i not in miss], at[miss[-1]] if miss else None))
        if miss:
            tail.add(miss[-1])
        else:
            done.add(e.id)
    return out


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
            q, near = log.of[e.id], past[-2::-1]
            tie = {x.id: relation(at, x.id, e.id) for x in near}
            add("story.causes", f"已经发生：\n{log.text}\n问：{q} 的直接原因是哪几件？从近到远逐件核对前面的事。{DIRECT.format(e=q)}；要先引出别的事才牵到 {q}，是间接；两样都不是，是无关。最后只列直接的。",
                {"check": [log.of[x.id] + tie[x.id] for x in near], "causes": [log.of[x.id] for x in near if tie[x.id] == "直接"]})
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
    n, gaps = len(order), []
    for k in sorted({3, 4, 5, n // 3}):
        hang, steps = landing(t, at, k)
        if not steps or k > n - 3:
            continue
        log, dep = _Log(t, order[:k]), {d.id: f"D{i + 1}" for i, d in enumerate(hang)}
        todo = "\n".join(f"{dep[d.id]} {d.text}" for d in hang)
        add("story.end", f"开头：\n{log.text}\n还悬着：\n{todo}\n先定结局：这些悬念后来怎样收，故事停在哪里？按先后写几件关键的事，最后一件是结局。",
            {"steps": [{"closes": [dep[d.id] for d in ds], "text": e.summary} for e, ds in steps]})
        if k in (3, n // 3):
            for seen, e, have, miss in backward(at, k, [e.id for e, _ in steps]):
                name = {**log.of, **{x.id: f"F{i + 1}" for i, x in enumerate(seen)}}
                late = "\n".join(f"{name[x.id]} {x.summary}" for x in seen)
                gaps.append((miss is None, f"开头：\n{log.text}\n后面已定：\n{late}\n问：{name[e.id]} 要这样发生，直接的前因齐了吗？先列已经有的，再说缺不缺；缺就补上离它最近的一件。",
                             {"have": [name[i] for i in have], "lack": "否"} if miss is None else
                             {"have": [name[i] for i in have], "lack": "是", "event": {"type": miss.type, "actor": log.names.get(miss.actor or ""),
                                                                                    "target": log.names.get(miss.target or ""), "text": miss.summary}}))
    r = rng(t.story_id, "bridge")
    for full in (False, True):
        xs = [(b, a) for f, b, a in gaps if f is full]
        for b, a in r.sample(xs, min(BRIDGES, len(xs))):
            add("story.bridge", b, a)
    for x, e in even_links(t, at):
        log = _Log(t, order[:e.order])
        a, b = log.of[x.id], log.of[e.id]
        add("story.link", f"已经发生：\n{log.text}\n问：{a} 是不是 {b} 的直接原因？{DIRECT.format(e=b)}。",
            {"direct": "是" if relation(at, x.id, e.id) == "直接" else "否"})
    for m in t.moves:
        i = at[m.at].order
        log, hang = _Log(t, order[:i]), pending(i)
        add("story.direct", f"已经发生：\n{log.text}\n还悬着：\n" + ("\n".join(f"- {d.text}" for d in hang) or "无")
            + "\n你是导演，只能动环境、消息和场合，不能替角色决定。动作：hint 提示；recall 重提旧事；opportunity 环境变化或意外；invite 让人来到一处；floor 给人开口的场合；no_op 不介入。\n此刻怎么安排？",
            {"because": sorted((log.of[b] for b in m.because), key=lambda x: int(x[1:])), "purpose": m.purpose, "verb": m.verb, "text": m.text,
             "leaves": {"who": log.names.get(m.decider or ""), "choice": m.choice}})
    for k in t.knowledge:
        # 给全篇，问某一刻：一件事是不是误信，往往要到后文才揭晓，只给前文就是逼人瞎猜。角色按发生顺序，读者按讲述顺序
        aud = k.observer == "audience"
        log = _Log(t, told if aud else order)
        who, here = "读者" if aud else log.names[k.observer], log.of[k.after]
        add("story.belief", f"全篇（按{'讲述' if aud else '发生'}的先后）：\n{log.text}\n问：{f'讲完 {here} 时' if aud else f'{here} 刚发生后'}，{who}对「{k.claim}」是什么状态？"
            f"先说他信没信、事情属不属实，再下结论。状态只用：{'、'.join(KNOW.values())}",
            {**STEPS[k.status], "status": KNOW[k.status]})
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


# 这两种状态“否”和“没有”不是一回事：open=否 是关着，没有 open 是随便进；needs=否 是难处已经解决，不能再来一次
SAY_NO = ("open(", "needs(")
UNLISTED = "（没列的是 0、否或无；open 和 needs 是否的会写出来）"


def facts(state: dict[str, Any]) -> str:
    return "；".join(f"{k}={_v(v)}" for k, v in sorted(state.items()) if v not in (0, False, None, "") or (v is False and k.startswith(SAY_NO)))


def _v(v: Any) -> Any:
    return {True: "是", False: "否", None: "无"}.get(v, v) if isinstance(v, bool) or v is None else v


def scene(inp: dict[str, Any]) -> str:
    v = inp["view"]
    offers = "；".join(call(o["verb"], {k: x for k, x in o.items() if k in ("npc", "place", "clue")}) for o in v["offers"]) or "无"
    return short("\n".join([*render_scene(inp), f"生效中的提示：{'、'.join(v['hints']) or '无'}", f"没回应的邀请和场合：{offers}", f"局面{UNLISTED}：" + facts(inp["view"]["state"])]))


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


class Seen:
    """只凭题面文字能看到的局面。合法性题的依据和答案都从这里推，推不出来的题不出。"""

    def __init__(self, text: str):
        def line(head: str) -> str:
            m = re.search(rf"^{re.escape(head)}(.*)$", text, flags=re.M)
            return m.group(1) if m else ""
        self.state = dict(kv.rsplit("=", 1) for kv in line(f"局面{UNLISTED}：").split("；") if "=" in kv)
        self.hints = set(line("生效中的提示：").split("、"))
        self.used = set(line("用过的机会：").split("、"))
        self.offers = {m for m in re.findall(r"(invite|floor)\(.*?npc=([^,)]+)", line("没回应的邀请和场合："))}
        self.opp = {i: (w or "", d) for i, w, d in re.findall(r"^  ([^\s：]+)：.*?（(?:前提 (.*?)；)?作用 (.*?)）$", text, flags=re.M)}

    def get(self, key: str) -> str:
        return self.state.get(key, "没列")

    def holds(self, expr: str) -> bool:
        e = parse(expr)
        x: Any = self.get(f"{e.pred}({','.join(e.args)})")
        x = {"是": True, "否": False, "没列": None}.get(x, int(x) if re.fullmatch(r"-?\d+", x) else x)
        if e.op in ("=", "!="):
            return (x == e.value) == (e.op == "=")
        x = x or 0
        return {">=": x >= e.value, "<=": x <= e.value, ">": x > e.value, "<": x < e.value}[e.op]


def verdict(text: str, verb: str, args: dict[str, str]) -> tuple[list[str], str | None]:
    """按宿主的规矩逐条核对，返回（核对清单，拒绝理由）。清单列全，不在第一条不合格处停下。"""
    s, check, why = Seen(text), [], []

    def look(key: str) -> str:
        check.append(f"{key}={s.get(key)}")
        return s.get(key)

    def flag(name: str, on: bool) -> bool:
        check.append(f"{name}={'有' if on else '无'}")
        return on

    if verb == "hint":
        c = args["target"]
        if (look(f"hidden({c})") == "是") | (look(f"knows(player,{c})") == "是"):
            why.append("线索尚不可见，或玩家已经知道")
        place = look(f"where({c})")
        if place != "没列" and look(f"open({place})") == "否":
            why.append("线索在进不去的地方，玩家眼下接触不到")
        if flag(f"提示中({c})", c in s.hints):
            why.append("已经提示过，还没过期")
    elif verb == "recall":
        if flag(f"提示中({args['target']})", args["target"] in s.hints):
            why.append("已经提示过，还没过期")
    elif verb == "opportunity":
        when, do = s.opp[args["id"]]
        if flag(f"用过({args['id']})", args["id"] in s.used):
            why.append("这个机会已经用过")
        exprs = re.split(r",(?![^()]*\))", when) if when else []
        for x in exprs:
            e = parse(x)
            look(f"{e.pred}({','.join(e.args)})")
        if not all(map(s.holds, exprs)):
            why.append("机会的前提不成立")
        if any([look(x.split("=")[0]) != "没列" for x in re.split(r",(?![^()]*\))", do) if x.startswith("needs(")]):
            why.append("不能撤销或改写已经有过的难处")
    elif verb == "invite":
        if look(f"open({args['place']})") == "否":
            why.append("地点不存在或进不去")
        if look(f"at({args['npc']})") == args["place"]:
            why.append("他已经在那里")
        if flag(f"邀请中({args['npc']})", ("invite", args["npc"]) in s.offers):
            why.append("已有未回应的邀请")
    elif verb == "floor":
        if look(f"knows({args['npc']},{args['clue']})") != "是":
            why.append("他并不知道这条线索")
        if look(f"knows(player,{args['clue']})") == "是":
            why.append("玩家已经知道")
        if look(f"at({args['npc']})") != look("at(player)"):
            why.append("他不在玩家身边")
        if flag(f"开口中({args['npc']})", ("floor", args["npc"]) in s.offers):
            why.append("已经给过场合")
    return check, why[0] if why else None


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
    blind = 0  # 题面推不出宿主判定的，不出题，只记数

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
                add("host.transition", h.tick, f"第 {h.tick - 1} 刻的局面{UNLISTED}：{facts(sa)}\n目标：{'；'.join(f'{g} {s}' for g, s in done.items())}\n这一刻发生：\n{what}\n哪些状态变了？写变化后的值。",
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
                pair = []
                for ok in (True, False) if len(got) == 2 else ():
                    verb, args, err = got[ok]
                    text = f"{body}\n用过的机会：{'、'.join(sorted(h.used)) or '无'}\n{moves(fam)}\n提案：{call(verb, args)}\n先核对，再判断：现在能执行吗？"
                    check, why = verdict(text, verb, args)
                    if why == err:
                        pair.append((text, {"check": check, "legal": ok, "reason": err or "可以执行"}))
                if len(pair) == 2:  # 要出就成对出
                    for text, target in pair:
                        add("host.legal", h.tick, text, target)
                elif len(got) == 2:
                    blind += 1
            env.submit(behave.choose(req.model_copy(deep=True)), behave.name)
    return {"key": [fam, seed, player], "digest": env.digest(), "rows": out, "blind": blind}


def _read(d: Path, name: str) -> Iterable[dict[str, Any]]:
    with (d / f"{name}.jsonl").open(encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def recorded_rows(d: Path, choices_only: bool = False) -> list[dict[str, Any]]:
    """从已有数据转换：理解题、反事实后果、教师选择。补充数据只取教师选择。"""
    out = []
    for u in () if choices_only else _read(d, "understanding"):
        i = u["input"]
        out.append(row("host.qa", u["split"], u["family"], "host", u["provenance"],
                       "已经发生：\n" + "\n".join(i["log"]) + f"\n问：{i['question']}\n选项：{'、'.join(map(str, i['options']))}", {"answer": u["answer"]}))
    obs = {o["sample_id"]: o for o in _read(d, "observations")}
    runs: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for x in () if choices_only else _read(d, "rollouts"):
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
        by = {c["id"]: c for c in o["input"]["candidates"]}
        c = by[ans["candidate_id"]]
        prov = {"kind": "search_proxy", "sample_id": s["sample_id"], "also_ok": s["also_ok"], "verb": c["verb"],
                "also_calls": [[by[i]["verb"], {k: short(v) for k, v in by[i]["args"].items()}] for i in s["also_ok"]]}
        out.append(row("search.choose", s["split"], s["family"], "search_proxy", prov,
                       short(s["prompt"]) + "\n选一个。", {k: [short(x) for x in ans[k]] if k == "cites" else ans[k] for k in ("candidate_id", "cites", "reason_code", "why", "tradeoff")}))
        if s["family"].startswith("fog:"):  # 雾港没有公开的动作清单
            continue
        sc = scenes[s["sample_id"]]
        if all(re.search(rf"\b{short(x)}\b", sc) for x in [*ans["cites"], *(v for k, v in c["args"].items() if k == "event")]):  # 依据太旧、局面里已经看不到的不出题
            out.append(row("search.propose", s["split"], s["family"], "search_proxy", prov,
                           f"{sc}\n{moves(s['family'])}\n提一个动作，或者不干预。",
                           {"why": ans["why"], "verb": c["verb"], "args": {k: short(v) for k, v in c["args"].items()},
                            "cites": [short(x) for x in ans["cites"]], "tradeoff": ans["tradeoff"]}))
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


def even(xs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """训练集里的教师选择：介入的尽量都留，不干预的不超过介入的总数。

    教师八成时候选不干预，照原样训练，模型学会的就是永远不动。验证和测试不动，保持真实比例。
    """
    by: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for x in xs:
        by[x["provenance"]["verb"]].append(x)
    act = [x for v, ys in sorted(by.items()) if v != NO_OP for x in ys[:FEW]]
    return act + by[NO_OP][:max(len(act), 10)]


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
        xs = sorted(xs, key=lambda x: x["id"])
        if t.startswith("search.") and xs[0]["split"] == "train":
            got = even(xs)
        else:
            got = xs if fam.startswith("story.") else xs[:CAP[xs[0]["split"]]]
        out += got
        drop[f"{t}/封顶"] += len(xs) - len(got)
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
        cites = [*t.get("cites", []), *t.get("because", []), *t.get("closes", []), *t.get("open", []), *t.get("causes", []), *t.get("have", []), *(c for s in t.get("steps", []) for c in s["closes"]), *(re.sub(r"\D+$", "", c) for c in t.get("check", []) if x["task"] == "story.causes")]
        if "first" in t:
            cites.append(t["first"])
        bad += [f"{x['id']}：引用 {c} 不在输入里" for c in cites if not re.search(rf"(?<![A-Za-z0-9]){re.escape(c)}(?![0-9])", user)]
        new = [s["text"] for s in t.get("steps", [])] + ([t["event"]["text"]] if "event" in t else [])
        if any(y in user for y in new):
            bad.append(f"{x['id']}：答案已经写在输入里")
        keys = re.findall(r'"(\w+)":', FORMAT[x["task"]])
        if [k for k in keys if k in t] != list(t):
            bad.append(f"{x['id']}：答案的顺序和题面格式不一致")
        if x["task"] == "story.causes" and [c + "直接" for c in t["causes"]] != [c for c in t["check"] if c.endswith("直接")]:
            bad.append(f"{x['id']}：核对和结论对不上")
        if x["task"] == "host.legal":
            m = re.search(r"^提案：(\w+)\((.*)\)$", user, flags=re.M)
            check, why = verdict(user, m.group(1), dict(kv.split("=", 1) for kv in m.group(2).split(","))) if m else ([], "没有提案")
            if (check, why or "可以执行", why is None) != (t["check"], t["reason"], t["legal"]):
                bad.append(f"{x['id']}：只看题面推不出这个答案")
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

    def point(x: dict[str, Any]) -> str:
        """先写依据的题只比结论：依据每题不同，整条比就永远是 0，看不出能不能蒙对。"""
        ans = x["messages"][2]["content"]
        key = {"host.legal": "legal", "story.causes": "causes"}.get(x["task"])
        return str(json.loads(ans)[key]) if key else ans

    out = {}
    for t in sorted({x["task"] for x in rows}):
        tr, te = ([x for x in rows if x["task"] == t and x["split"] == s] for s in ("train", "test"))
        if not tr or not te:
            continue
        ans = Counter(map(point, tr))
        by: dict[str, Counter[str]] = defaultdict(Counter)
        for x in tr:
            by[cue(x)][point(x)] += 1
        top = ans.most_common(1)[0][0]
        hit = [point(x) == top for x in te]
        hit2 = [point(x) == (by[cue(x)] or ans).most_common(1)[0][0] for x in te]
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


def build(stories: str | Path, host: str | Path, workers: int = 8, more: str | Path | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    traces, bad = load_traces(stories)
    if bad:
        raise ValueError(f"故事标注不合格：{bad[0]}")
    split = frozen_splits([t.story_id for t in traces])
    rows = [x for t in traces for x in story_rows(t, split[t.story_id])]
    host = Path(host)
    gold = {(g["family"], g["provenance"]["seed"], g["provenance"]["player_policy"]): g["provenance"]["final_digest"]
            for g in _read(host, "gold") if not g["family"].startswith("fog:")}
    jobs = [{"family": f, "seed": s, "player": p} for f, s, p in sorted(gold)]
    blind = 0
    with ProcessPoolExecutor(workers) as ex:
        for r in ex.map(host_run, jobs, chunksize=8):
            if r["digest"] != gold[tuple(r["key"])]:
                raise ValueError(f"重跑和原数据对不上：{r['key']}")
            rows += r["rows"]
            blind += r["blind"]
    extra = recorded_rows(Path(more), choices_only=True) if more else []
    if any(x["split"] != "train" for x in extra):
        raise ValueError("补充数据只能是训练舞台")
    rows, drop = tidy(rows + recorded_rows(host) + extra)
    return rows, {"stories": len(traces), "host_runs": len(jobs), "extra_choices": len(extra), "legal_not_visible": blind, "dropped": drop}


def write(stories: str | Path, host: str | Path, out: str | Path, vocab: str | Path | None = None, workers: int = 8, more: str | Path | None = None) -> dict[str, Any]:
    rows, info = build(stories, host, workers, more)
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
           "families": {k: sorted(v) for k, v in sorted(fams.items())}, "cap": CAP, "verbs": {sp: dict(Counter(x["provenance"]["verb"] for x in rows if x["split"] == sp and x["task"] == "search.propose").most_common()) for sp in CAP}, **info, "guessing": guessing(rows), "tokens": size,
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
