"""让训练好的结构模型从一个开头往下写：一次接一件事，悬念账本由程序照它的回答更新。

    python sft_write.py --model Qwen/Qwen3-0.6B --adapter RUN/best --out story.jsonl

用的就是训练里的 story.next 题，不加别的提示。读不出来或和前文重复的回答会重抽，抽了几次如实记下。
这是给人看的样品，不是评测。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

SYSTEM = "你是叙事导演的结构模型。按任务标签作答，只输出一个 JSON，引用只用输入里出现过的编号。"
TYPES = "act、help、harm、promise、keep、break、ask、tell、lie、refuse、discover、decide、vote、persuade、cooperate、betray、repay、sacrifice、arrive、leave、accident、reveal、wait、fail、succeed"
SHAPE = ('{"certainty":"possible","event":{"type":"' + TYPES + ' 之一","actor":"谁或null","target":"对谁或null","text":"发生什么"},'
         '"because":["编号"],"closes":["收掉的悬念编号"],"opens":["新悬念"]}')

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
}


def question(events: list[str], open_: dict[str, str]) -> str:
    return "\n".join(["[story.next]", "已经发生：", *(f"E{i} {x}" for i, x in enumerate(events, 1)),
                      "还悬着：", *(f"{k} {v}" for k, v in open_.items()),
                      "接下来可能怎样发展？给出一种有来由的走向。", "答案格式：" + SHAPE])


def parse(text: str, events: list[str]) -> dict[str, Any] | None:
    """能用的回答：是 JSON，写了新的事，新悬念是字符串。"""
    try:
        a = json.loads(text)
        say = a["event"]["text"]
        ok = isinstance(say, str) and say.strip() and say.strip() not in events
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


def main() -> None:
    import torch
    from sft_run import END, load
    p = argparse.ArgumentParser()
    p.add_argument("--model", required=True)
    p.add_argument("--adapter", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--steps", type=int, default=9)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--temperature", type=float, default=0.8, help="0 就是每次取最可能的")
    a = p.parse_args()
    tok, m = load(a.model, Path(a.adapter), False)
    m.eval()

    def say(s: Story, hot: float) -> str:
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question(s.events, s.open)}]
        enc = tok(tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True, enable_thinking=False),
                  return_tensors="pt", add_special_tokens=False).to(m.device)
        how = {"do_sample": True, "temperature": hot, "top_p": 0.9} if hot else {"do_sample": False}
        with torch.no_grad():
            g = m.generate(**enc, max_new_tokens=256, eos_token_id=tok.convert_tokens_to_ids(END), pad_token_id=tok.pad_token_id, **how)
        return tok.decode(g[0, enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()

    with Path(a.out).open("w", encoding="utf-8") as f:
        for name, opening in OPENINGS.items():
            torch.manual_seed(a.seed)
            s, junk = Story(opening), []
            for _ in range(a.steps):
                for t in range(1, 7):
                    text = say(s, a.temperature or (0.8 if t > 1 else 0.0))
                    if got := parse(text, s.events):
                        s.take(got, t)
                        break
                    junk.append(text)
                else:
                    break
            row = {"name": name, "model": a.model, "seed": a.seed, "temperature": a.temperature,
                   "events": s.events, "open": s.open, "log": s.log, "junk": junk}
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"\n## {name}  {a.model}  t={a.temperature}  重抽 {len(junk)}")
            for i, e in enumerate(s.events, 1):
                g = next((x for x in s.log if x["id"] == f"E{i}"), None)
                print(f"E{i} {e}" + (f"  <- {','.join(g['because'])} 收:{g['closed']} 开:{g['opens']} 坏:{g['bad_refs']} 试:{g['tries']}" if g else ""))
            print("还悬着：", list(s.open.values()))


if __name__ == "__main__":
    main()
