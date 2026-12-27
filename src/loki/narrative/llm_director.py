"""大模型当导演：只看公开局面、已发生的事和主持人说明，从候选里挑一个。不能推演，也不知道眼前是哪种玩家。

    python -m loki.narrative.llm_director --seeds 5 --seed0 3000 --out runs/llm_exam

要花钱：每次请求的用量记在 calls.jsonl 里，花到 --cap 元就停，没跑完的局不算数。
"""

from __future__ import annotations

import argparse
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

from loki.narrative.director import Choice, NO_OP, Request
from loki.narrative.env import NarrativeEnv
from loki.narrative.policies import TEACHER_PLAYERS, answer, noop
from loki.narrative.room import main_goal, reached
from loki.narrative.stage import PACKS_DIR, list_stages, load_stage

SYSTEM = """你是一局互动故事的主持人。你不能替任何人做决定，也不能直接达成目标，只能在合适的时候改动一点环境：让一件意外发生，或者提醒一句。人物会按自己的脾气作出反应。
每次轮到你，先想清楚：不管它，接下来几拍会怎样；动了，每个人会怎么反应，来不来得及。什么都不做常常是对的，时机没到就先等，之后还会再问你（通常隔两三拍）。每个机会只能用一次。
只输出 JSON：{"reason":"一两句话的理由","choice":"候选编号"}"""


FORESEE = """你是一局互动故事的主持人。你不能替任何人做决定，也不能直接达成目标，只能在合适的时候改动一点环境。人物会按“人物的脾气”里写的作出反应，不会做别的。
记住：
- “你能做的”里那些事，你不选就不会发生。只有局面里写明“第几拍自己……”的才会自己发生。
- 选了，下一拍人物就开始反应，效果会一直留着。每个机会只能用一次。这次不选，通常隔两三拍才会再问你。
- 有的事要先做一件、等它见效，再做另一件。
每次先推演再选：
1. rest：什么都不做，照局面里的数字一拍一拍往下推，到最后目标成不成，卡在哪。
2. options：每个能做的事各写一条。rule 照抄“人物的脾气”里管这件事的那句原话；then 写照眼下的局面，谁接着会做什么；end 写“成”“坏事”“没用”或“现在早了”。
3. choice：rest 能成，而且没人会来搅，就什么都不做；rest 成不了，就选 end 是“成”的，或者为它铺路的那一件。
只输出 JSON：{"rest":"……","options":[{"id":"候选编号","rule":"原话","then":"……","end":"成"}],"choice":"候选编号"}"""


LOOKBACK = FORESEE.replace("每次先推演再选：", """每次先回头看，再推演，再选：
0. check：题面里有“你上次的预判”时，拿它和“从那以后实际发生的事”、眼下的数字逐条对照。说会变的没变，就是哪条脾气的条件没有成立，写出是哪条，这次别再指望它。第一次问就写“无”。""").replace(
    "end 写“成”“坏事”“没用”或“现在早了”。", "end 写“成”“铺路”“坏事”“没用”或“现在早了”；铺路是指它自己成不了事，但要先做它，后面那件才成。").replace(
    "或者为它铺路的那一件。", "或“铺路”的那一件。").replace('{"rest"', '{"check":"……","rest"')
AGAINST = ("坏事", "没用", "现在早了")  # 自己给出这种结论，却还是选它，就是自相矛盾


class Spent(Exception):
    """到了花费上限。"""


@lru_cache(maxsize=1)
def briefs() -> dict[str, dict[str, Any]]:
    return json.loads((PACKS_DIR / "exam" / "_briefs.json").read_text(encoding="utf-8"))


def prompt(stage: str, req: Request, told: list[str], brief: bool = True) -> str:
    """told 是已经发生的事，一行一件。brief=False 时不给说明，只剩干巴巴的状态名。"""
    p, b = load_stage(stage), briefs().get(stage, {"states": {}, "people": []})
    who = "、".join(f"{a}={s.name}" for a, s in p.actors.items())
    where = "、".join(f"{k}={v}" for k, v in p.entities.get("place", {}).items())
    s = [f"《{p.title}》{p.premise}", f"人物：{who}", f"地点：{where}", f"你希望这件事有机会成：{p.goals[main_goal(p)].text}", ""]
    if brief:
        s += ["人物的脾气：", *(f"- {x}" for x in b["people"]), ""]
    s += [f"现在是第 {req.tick} 拍，最多到第 {p.horizon} 拍。", "已经发生：", *(told or ["（还没有）"]), "", "眼下的局面（没写的就是还没有发生）："]
    for k, v in req.view["state"].items():
        note = b["states"].get(k) if brief else None
        shown = {True: "是", False: "否"}.get(v, v) if isinstance(v, bool) else v
        s.append(f"- {k} = {shown}" + (f"（{note}）" if note else ""))
    s += ["", f"你能做的（还能动手 {req.budget} 次）：", *(f"- {c.id}：{'这次什么都不做' if c.verb == NO_OP else c.text}" for c in req.candidates)]
    return "\n".join(s)


def loads(text: str) -> dict[str, Any]:
    try:
        d = json.loads(text[text.find("{"):text.rfind("}") + 1])
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def own_verdict(d: dict[str, Any], cid: str) -> str:
    """它自己给选中的那个写了什么结论。"""
    return next((str(o.get("end", "")) for o in d.get("options") or [] if isinstance(o, dict) and str(o.get("id")) == cid), "")


def read_choice(text: str, req: Request) -> tuple[str, str] | None:
    """返回（候选编号，理由）。读不出来或编号不存在就是 None。"""
    d = loads(text)
    c = str(d.get("choice", "")).strip()
    why = str(d.get("reason") or f"不动：{d.get('rest', '')}｜" + "｜".join(f"{o.get('id')} {o.get('then')} → {o.get('end')}" for o in d.get("options") or [] if isinstance(o, dict)))
    return (c, why) if c in {x.id for x in req.candidates} else None


class LlmDirector:
    privileged = False

    def __init__(self, stage: str, ask: Callable[[str, str], str], brief: bool = True, foresee: bool = False, lookback: bool = False):
        self.stage, self.ask, self.brief, self.lookback = stage, ask, brief, lookback
        self.system = LOOKBACK if lookback else FORESEE if foresee else SYSTEM
        self.last: tuple[int, int, str, str, list[str]] | None = None  # 上次在第几拍、那时已发生几件事、选了什么、说不动会怎样、各选项的预判
        self.name = "llm" + ("-lookback" if lookback else "-foresee" if foresee else "") + ("" if brief else "-nobrief")
        self.told: Callable[[], list[str]] = list
        self.log: list[dict[str, Any]] = []

    def choose(self, req: Request, env: NarrativeEnv | None = None) -> Choice:
        got, told, sent_back = None, self.told(), False
        user = prompt(self.stage, req, told, self.brief) + (self._last_time(told) if self.lookback else "")
        for _ in range(2):
            text = self.ask(self.system, user)
            if not (now := read_choice(text, req)):
                continue
            got, end = now, own_verdict(loads(text), now[0])
            if not self.lookback or now[0] == noop(req).id or not end.startswith(AGAINST):
                break
            # 自己都说不行还选：退回一次；第二次还这样，就按它自己的判断，什么都不做
            sent_back = True
            user += f"\n\n你刚才给 {now[0]} 写的结论是“{end}”，却选了它。重新想一遍，再答一次。"
            got = (noop(req).id, "两次都选了自己说不行的，按不动算")
        cid, why = got or (noop(req).id, "")
        c = next(x for x in req.candidates if x.id == cid)
        names = {x.id: "什么都不做" if x.verb == NO_OP else x.text for x in req.candidates}  # 编号每次重排，记名字
        guess = [f"{names.get(str(o.get('id')), '?')}：{o.get('then', '')} → {o.get('end', '')}" for o in loads(text).get("options") or [] if isinstance(o, dict)]
        self.last = (req.tick, len(told), names[c.id], str(loads(text).get("rest", "")), guess)
        self.log.append({"tick": req.tick, "pick": c.args.get("id") or c.verb, "why": why, "read": got is not None, "sent_back": sent_back})
        return answer(req, c, "llm", why)


    def _last_time(self, told: list[str]) -> str:
        if not self.last:
            return ""
        tick, n, did, rest, guess = self.last
        return "\n".join(["", "", f"你上次（第 {tick} 拍）的预判：", f"- 当时选了：{did}", f"- 当时说不动的话：{rest}", *(f"- 当时说，{g}" for g in guess),
                          "从那以后实际发生的事：", *(told[n:] or ["（什么都没发生）"])])


def tell_so_far(env: NarrativeEnv) -> list[str]:
    """已经发生的事，不含目标达成的旁白。"""
    return [f"第 {e.tick} 拍：{e.data['text']}" for e in env.host.loki.memory.chronicle if e.data.get("text") and not e.type.startswith("goal_")]


def play(stage: str, seed: int, player: str, ask: Callable[[str, str], str], brief: bool, foresee: bool = False, lookback: bool = False) -> dict[str, Any]:
    env, d = NarrativeEnv(stage, seed, player), LlmDirector(stage, ask, brief, foresee, lookback)
    d.told = lambda: tell_so_far(env)
    while (req := env.next_decision()) is not None:  # 不走 env.run：那里会吞掉到上限的信号，当成不干预记进成绩
        env.submit(d.choose(req), d.name)
    return {"stage": stage, "seed": seed, "player": player, "how": d.name, "goal": main_goal(load_stage(stage)), "opening": getattr(env.host, "opening", ""),
            "ok": reached(env, main_goal(load_stage(stage))), "asked": len(env.director.records), "log": d.log, "ticks": env.host.tick, "faults": list(env.host.faults)}


def games(stages: list[str], seeds: range) -> list[tuple[str, int, str]]:
    """每个舞台每个种子一局，三种玩家轮流。"""
    return [(s, seed, TEACHER_PLAYERS[(seed + i) % 3]) for i, s in enumerate(stages) for seed in seeds]


class DeepSeek:
    """每百万 token 的价格按高峰时段的美元价折成人民币，只用来控制上限，宁可算多。"""

    PRICE = {"deepseek-flash": (0.30 * 7.3, 1.20 * 7.3), "deepseek-v4-pro": (1.32 * 7.3, 3.96 * 7.3)}

    def __init__(self, out: Path, model: str, thinking: bool, cap: float):
        from loki.backends.deepseek import DeepSeekBackend
        self.api = DeepSeekBackend(model, thinking=thinking)
        self.file, self.cap, self.lock = out / "calls.jsonl", cap, threading.Lock()
        self.cost = sum(json.loads(x)["cost"] for x in self.file.read_text(encoding="utf-8").splitlines()) if self.file.exists() else 0.0

    def __call__(self, system: str, user: str) -> str:
        if self.cost >= self.cap:
            raise Spent(f"已经花了约 {self.cost:.2f} 元")
        body: dict[str, Any] = {"model": self.api.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                                "response_format": {"type": "json_object"}, "max_tokens": 6000, "thinking": {"type": "enabled" if self.api.thinking else "disabled"}}
        if not self.api.thinking:
            body["temperature"] = 0.0
        for n in range(3):
            try:
                r = self.api._post(body)
                break
            except OSError:  # 连接被断开：再试两次，免得一局白跑
                if n == 2:
                    raise
                time.sleep(2 * n + 1)
        u, text = r.get("usage") or {}, r["choices"][0]["message"].get("content") or ""
        a, b = self.PRICE[self.api.model]
        cost = (u.get("prompt_tokens", 0) * a + u.get("completion_tokens", 0) * b) / 1e6
        with self.lock:
            self.cost += cost
            with self.file.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"cost": cost, "in": u.get("prompt_tokens"), "out": u.get("completion_tokens"), "user": user, "text": text}, ensure_ascii=False) + "\n")
        return text


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stages", default="")
    p.add_argument("--seeds", type=int, default=5)
    p.add_argument("--seed0", type=int, default=300, help="300 起调试，3000 起正式")
    p.add_argument("--model", default="deepseek-flash")
    p.add_argument("--thinking", action="store_true")
    p.add_argument("--no-brief", action="store_true")
    p.add_argument("--lookback", action="store_true", help="在先预判的基础上，对照上次的预判；自相矛盾的退回重选")
    p.add_argument("--foresee", action="store_true", help="先写不动会怎样、每个选项会怎样，再选")
    p.add_argument("--cap", type=float, default=4.0, help="这个目录累计最多花几元")
    p.add_argument("--workers", type=int, default=6)
    p.add_argument("--out", required=True)
    a = p.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    ask = DeepSeek(out, a.model, a.thinking, a.cap)
    todo = games(a.stages.split(",") if a.stages else list_stages(exam=True), range(a.seed0, a.seed0 + a.seeds))

    def one(g: tuple[str, int, str]) -> dict[str, Any]:
        try:
            return play(*g, ask, not a.no_brief, a.foresee, a.lookback)
        except Exception as e:  # noqa: BLE001  网络断了或到了上限：这一局作废，如实记下
            return {"stage": g[0], "seed": g[1], "player": g[2], "error": f"{type(e).__name__}: {e}"[:200]}

    with ThreadPoolExecutor(a.workers) as ex:
        rows = list(ex.map(one, todo))
    name = f"{a.model}{'+think' if a.thinking else ''}{'-lookback' if a.lookback else '-foresee' if a.foresee else ''}{'-nobrief' if a.no_brief else ''}-{a.seed0}.json"
    (out / name).write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    good = [r for r in rows if "error" not in r]
    print(f"{name}：{len(good)}/{len(rows)} 局跑完，成 {sum(r['ok'] for r in good) / max(1, len(good)):.2f}，问 {sum(r['asked'] for r in good)} 次，"
          f"读不出 {sum(not x['read'] for r in good for x in r['log'])} 次，累计约 {ask.cost:.3f} 元")
    for r in rows:
        if "error" in r:
            print("  作废", r["stage"], r["seed"], r["error"])


if __name__ == "__main__":
    main()
