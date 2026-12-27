"""让训练好的结构模型从一个开头写出故事结构。两种写法，用来对比：

    next   一次接一件事，悬念账本由程序照它的回答更新
    plan   先定结局（开头的每个悬念怎么收），再从结局往回问“要这样发生，还缺哪一步”，直到接上开头

    python sft_write.py --model Qwen/Qwen3-0.6B --adapter RUN/best --out story.jsonl

用的就是训练里的题，不加别的提示。读不出来、或和已有的事几乎一样的回答会重抽，两种写法一个标准，抽了几次如实记下。
这是给人看的样品，不是评测。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Callable

SYSTEM = "你是叙事导演的结构模型。按任务标签作答，只输出一个 JSON，引用只用输入里出现过的编号。"
TYPES = "act、help、harm、promise、keep、break、ask、tell、lie、refuse、discover、decide、vote、persuade、cooperate、betray、repay、sacrifice、arrive、leave、accident、reveal、wait、fail、succeed"
SHAPE = ('{"certainty":"possible","event":{"type":"' + TYPES + ' 之一","actor":"谁或null","target":"对谁或null","text":"发生什么"},'
         '"because":["编号"],"closes":["收掉的悬念编号"],"opens":["新悬念"]}')

END_SHAPE = '{"steps":[{"closes":["收掉的悬念编号"],"text":"发生什么"}]}'
GAP_SHAPE = ('{"have":["编号"],"lack":"是或否","event":{"type":"' + TYPES + ' 之一","actor":"谁或null","target":"对谁或null","text":"发生什么"}}'
             "，不缺就不写 event")
TRIES = 6

OPENINGS: dict[str, dict[str, list[str]]] = {
    "灯塔": {
        "events": ["暴风夜，守塔人老秦死在灯室里，门从里面反锁，唯一的钥匙还在他口袋中。",
                   "岛上只剩四人：老秦的女儿秦晚、医生方舟、渔商贺三，以及前来避雨的测绘员林默。",
                   "秦晚翻看父亲的值班日志，发现当晚那一页被人撕掉了。"],
        "open": ["谁杀了老秦，又怎样离开反锁的灯室？", "被撕掉的那一页写了什么？"]},
    "当铺": {
        "events": ["荒年里，当铺掌柜沈九收下寡妇阿芸典当的一只旧木匣，答应三个月内替她保管，不打开。",
                   "县令派人来铺里打听一只木匣，愿出高价，沈九推说没有见过。",
                   "学徒小满夜里偷偷打开木匣，看见里面是一份盖着官印的赈粮账册。"],
        "open": ["沈九能不能守住对阿芸的承诺？", "小满会把看到的账册告诉谁？"]},
    "飞船": {
        "events": ["远航船“归鸟号”的氧气循环坏了，剩下的氧只够三个人撑到港口，船上却有四个人。",
                   "船长韩青独自算出这个结果，对其他人只说航程会晚几天。",
                   "机械师陆遥检修时发现，循环泵的阀门是被人拧松的。"],
        "open": ["韩青什么时候会说出氧气不够？", "是谁拧松了阀门？"]},
    "戏班": {
        "events": ["戏班开演前夜，头牌青衣柳月突然哑了嗓子，班主赵叔急得满院子找人顶替。",
                   "打杂的丫头阿梨会唱全本，她告诉赵叔，自己愿意戴着面具替柳月登台。",
                   "柳月在自己的茶碗底下发现了没化开的药渣。"],
        "open": ["阿梨替唱会不会被台下认出来？", "谁在柳月的茶里下了药？"]},
    "水坝": {
        "events": ["连下了九天雨，水文员方禾测出水坝撑不过三天，向镇长何平报告。",
                   "何平担心影响后天的庆典，让方禾先不要声张。",
                   "方禾的弟弟就住在坝下的村子里，正忙着筹备婚礼。"],
        "open": ["方禾会不会把危险告诉村里人？", "水坝垮掉之前，村里人能不能撤走？"]},
    "借据": {
        "events": ["老木匠陈伯去世，儿子陈舟在工具箱里翻出一张二十年前的借据，欠债人是镇上首富罗家。",
                   "陈舟拿着借据上门，罗家老爷罗成说这笔钱早就还清了。",
                   "罗成的女儿罗英认出，借据上的见证人是自己失踪多年的母亲。"],
        "open": ["这笔钱到底还了没有？", "罗英的母亲当年为什么失踪？"]},
    "棋局": {
        "events": ["两国议和，约定由各自的棋手下一盘棋，输的一方让出边城。",
                   "北国棋手顾言抵达后，发现对手是自己失散多年的师妹沈棠。",
                   "南国使臣暗中告诉沈棠，她若输了，师父就会被处死。"],
        "open": ["顾言和沈棠谁会赢下这盘棋？", "沈棠的师父能不能活下来？"]},
    "药方": {
        "events": ["山村闹瘟疫，游医苏问带来一张药方，治好了第一个病人。",
                   "药方里缺一味只长在禁山上的草，村规不许任何人上山。",
                   "村长的孙子也病倒了，村长却仍然不准开山。"],
        "open": ["苏问能不能拿到禁山上的草？", "村长为什么宁愿孙子病着也不开山？"]},
    "画像": {
        "events": ["修复师温宁受托修一幅旧画像，委托人许砚要求她只修脸，别碰背景。",
                   "温宁清洗时发现，背景下面还藏着另一个人。",
                   "许砚当晚打来电话，问她有没有看见不该看的东西。"],
        "open": ["画像里被盖住的人是谁？", "温宁会不会按许砚的要求停手？"]},
    "渡船": {
        "events": ["摆渡人老于每晚只渡一趟，今晚来了两个客人：逃婚的姑娘梅朵和追她的哥哥桑吉。",
                   "两人都不知道对方也在等船，老于看出他们眉眼相像。",
                   "河水正在上涨，船一次只能载一个客人。"],
        "open": ["老于会先渡谁过河？", "梅朵能不能逃掉这门婚事？"]},
}


def question(events: list[str], open_: dict[str, str]) -> str:
    return "\n".join(["[story.next]", "已经发生：", *(f"E{i} {x}" for i, x in enumerate(events, 1)),
                      "还悬着：", *(f"{k} {v}" for k, v in open_.items()),
                      "接下来可能怎样发展？给出一种有来由的走向。", "答案格式：" + SHAPE])


def ask_end(events: list[str], open_: dict[str, str]) -> str:
    return "\n".join(["[story.end]", "开头：", *(f"E{i} {x}" for i, x in enumerate(events, 1)), "还悬着：", *(f"{k} {v}" for k, v in open_.items()),
                      "先定结局：这些悬念后来怎样收，故事停在哪里？按先后写几件关键的事，最后一件是结局。", "答案格式：" + END_SHAPE])


def ask_gap(events: list[str], tail: list[str], i: int) -> str:
    return "\n".join(["[story.bridge]", "开头：", *(f"E{n} {x}" for n, x in enumerate(events, 1)), "后面已定：", *(f"F{n} {x}" for n, x in enumerate(tail, 1)),
                      f"问：F{i + 1} 要这样发生，直接的前因齐了吗？先列已经有的，再说缺不缺；缺就补上离它最近的一件。", "答案格式：" + GAP_SHAPE])


def same(a: str, b: str) -> bool:
    """两件事写得几乎一样：相邻两字的重合超过六成。"""
    x, y = ({t[i:i + 2] for i in range(len(t) - 1)} for t in (a, b))
    return bool(x | y) and len(x & y) / len(x | y) > 0.6


def fresh(text: Any, events: list[str]) -> bool:
    return isinstance(text, str) and bool(text.strip()) and not any(same(text.strip(), e) for e in events)


def words(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def parse_end(text: str, events: list[str]) -> list[dict[str, Any]] | None:
    try:
        xs = json.loads(text)["steps"]
        seen = list(events)
        for x in xs:
            if not fresh(x["text"], seen) or not words(x["closes"]):
                return None
            seen.append(x["text"].strip())
        return xs or None
    except (ValueError, KeyError, TypeError):
        return None


def parse_gap(text: str, events: list[str]) -> dict[str, Any] | None:
    try:
        a = json.loads(text)
        if not words(a["have"]) or a["lack"] not in ("是", "否"):
            return None
        return a if a["lack"] == "否" or fresh(a["event"]["text"], events) else None
    except (ValueError, KeyError, TypeError):
        return None


def parse(text: str, events: list[str]) -> dict[str, Any] | None:
    """能用的回答：是 JSON，写了新的事，新悬念是字符串。"""
    try:
        a = json.loads(text)
        ok = fresh(a["event"]["text"], events)
        return a if ok and all(isinstance(x, str) for x in [*a["because"], *a["closes"], *a["opens"]]) else None
    except (ValueError, KeyError, TypeError):
        return None


class Story:
    def __init__(self, opening: dict[str, list[str]]):
        self.events = list(opening["events"])
        self.open = {f"D{i}": x for i, x in enumerate(opening["open"], 1)}
        self.made = len(self.open)
        self.log: list[dict[str, Any]] = []

    def take(self, a: dict[str, Any], tries: int) -> None:
        known = {f"E{i}" for i in range(1, len(self.events) + 1)}
        bad = [x for x in a["because"] if x not in known] + [x for x in a["closes"] if x not in self.open]
        closed = [self.open.pop(x) for x in dict.fromkeys(a["closes"]) if x in self.open]
        for x in a["opens"]:
            self.made += 1
            self.open[f"D{self.made}"] = x
        self.events.append(a["event"]["text"].strip())
        self.log.append({**a, "id": f"E{len(self.events)}", "closed": closed, "bad_refs": bad, "tries": tries})


def draw(say: Callable[[str], str], q: str, read: Callable[[str], Any], junk: list[str]) -> Any:
    """问到能用为止，最多 TRIES 次。不能用的留着，给人看。"""
    for _ in range(TRIES):
        text = say(q)
        if (got := read(text)) is not None:
            return got
        junk.append(text)
    return None


def write_next(say: Callable[[str], str], opening: dict[str, list[str]], n: int) -> dict[str, Any]:
    s, junk = Story(opening), []
    for _ in range(n):
        before = len(junk)
        got = draw(say, question(s.events, s.open), lambda t: parse(t, s.events), junk)
        if got is None:
            break
        s.take(got, len(junk) - before + 1)
    return {"events": s.events, "open": list(s.open.values()), "log": s.log, "junk": junk}


def write_plan(say: Callable[[str], str], opening: dict[str, list[str]], n: int) -> dict[str, Any]:
    """先定结局，再往回补，总共最多添 n 件事。补到额度用完还没接上的，记在 loose 里。"""
    front, open_, junk, log = opening["events"], {f"D{i}": x for i, x in enumerate(opening["open"], 1)}, [], []
    end = draw(say, ask_end(front, open_), lambda t: parse_end(t, front), junk)
    if end is None:
        return {"events": front, "open": list(open_.values()), "log": log, "junk": junk, "loose": []}
    tail = [{"text": x["text"].strip(), "ok": False} for x in end[-n:]]
    shut = {c for x in end for c in x["closes"]}
    log.append({"end": end})
    while todo := [i for i, x in enumerate(tail) if not x["ok"]]:
        i, texts = todo[0], [x["text"] for x in tail]
        got = draw(say, ask_gap(front, texts, i), lambda t: parse_gap(t, [*front, *texts]), junk)
        log.append({"for": texts[i], **(got or {"lack": "答不出"})})
        if got and got["lack"] == "是" and len(tail) < n:
            tail.insert(i, {"text": got["event"]["text"].strip(), "ok": False})
        else:
            tail[i] = {"text": texts[i], "ok": True, "loose": not got or got["lack"] == "是"}
    return {"events": [*front, *(x["text"] for x in tail)], "open": [v for k, v in open_.items() if k not in shut], "log": log, "junk": junk,
            "loose": [x["text"] for x in tail if x["loose"]]}


def main() -> None:
    import torch
    from sft_run import END, load
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True)
    p.add_argument("--adapter", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--how", default="next,plan", help="用哪几种写法")
    p.add_argument("--steps", type=int, default=9, help="开头之外最多添几件事，两种写法一样")
    p.add_argument("--seeds", default="0", help="每个开头写几遍，逗号隔开")
    p.add_argument("--temperature", type=float, default=0.8)
    a = p.parse_args()
    tok, m = load(a.model, Path(a.adapter), False)
    m.eval()

    def say(q: str) -> str:
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}]
        enc = tok(tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False),
                  return_tensors="pt", add_special_tokens=False).to(m.device)
        with torch.no_grad():
            g = m.generate(**enc, max_new_tokens=384, eos_token_id=tok.convert_tokens_to_ids(END), pad_token_id=tok.pad_token_id,
                           do_sample=True, temperature=a.temperature, top_p=0.9)
        return tok.decode(g[0, enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()

    ways = {"next": write_next, "plan": write_plan}
    with Path(a.out).open("w", encoding="utf-8") as f:
        for seed in map(int, a.seeds.split(",")):
            for name, opening in OPENINGS.items():
                for how in a.how.split(","):
                    torch.manual_seed(seed)
                    got = ways[how](say, opening, a.steps)
                    f.write(json.dumps({"name": name, "how": how, "model": a.model, "seed": seed, "temperature": a.temperature, **got}, ensure_ascii=False) + "\n")
                    f.flush()
                    print(f"\n## {name}  {how}  种子 {seed}  重抽 {len(got['junk'])}  没接上 {len(got.get('loose', []))}", flush=True)
                    print("\n".join(f"{i} {e}" for i, e in enumerate(got["events"], 1)))
                    print("还悬着：", got["open"], flush=True)


if __name__ == "__main__":
    main()
