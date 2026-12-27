"""给模型输出打分。只用标准库，Kaggle 上可以单独拿这一个文件跑。

预测文件每行 {"id": 样本 id, "output": 模型原样输出}。没有预测的样本按答错算，不会悄悄少算。

分两类：
    能对错的   story.causes/belief/order/open/delta  host.*  search.*
    只作参考   story.next story.direct —— 原作只是多种合法走向之一，和它不同不等于错。
              这两项只查格式、引用和动作是否合规，“像不像原作”另列，不进总分。
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Iterable

OPEN_ENDED = ("story.next", "story.direct", "story.end")  # 不进总分
PROBE = ("story.link", "story.bridge")  # 能对错，但也不进总分：是后来加的，算进去总分就和以前比不了
VERBS = ("hint", "recall", "opportunity", "invite", "floor", "no_op")
PURPOSES = ("setup", "pressure", "relief", "reveal", "payoff", "space")
CITE = re.compile(r"(?<![A-Za-z0-9])[EeDcF]\d+(?![0-9])")


def parse(text: str) -> dict[str, Any] | None:
    """取第一个完整的 JSON 对象。允许前后有别的字，但那算格式不干净（见 clean）。"""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            v, _ = dec.raw_decode(text[m.start():])
        except ValueError:
            continue
        return v if isinstance(v, dict) else None
    return None


def clean(text: str) -> bool:
    text = re.sub(r"<think>\s*</think>", "", text).strip()
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


def _set(v: Any) -> set[str]:
    """把模型给的列表变成可比较的集合。类型不对就当空，不抛错。"""
    if not isinstance(v, list):
        return set()
    return {x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, sort_keys=True) for x in v}


def f1(got: set[Any], want: set[Any]) -> float:
    if not got and not want:
        return 1.0
    hit = len(got & want)
    return 2 * hit / (len(got) + len(want))


def _dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _pairs(v: Any) -> set[tuple[str, str]]:
    return {(str(k), json.dumps(x, ensure_ascii=False)) for k, x in _dict(v).items()}


def _causes(g: dict[str, Any], w: dict[str, Any], x: dict[str, Any]) -> dict[str, float]:
    a, b = set(cause_ids(g)), set(cause_ids(w))
    out = {"score": f1(a, b)}
    m = re.search(r"问：E(\d+)", x["messages"][1]["content"])
    prev = {f"E{int(m.group(1)) - 1}"} if m else set()
    if b - prev:
        out["far"] = f1(a - prev, b - prev)  # 除去前一件事再比。只会答“前一件”的得 0
    if "check" in w:
        got, want = (dict(re.findall(r"(E\d+)(直接|间接|无关)", " ".join(map(str, _set(d.get("check")))))) for d in (g, w))
        out["check"] = mean(got.get(i) == v for i, v in want.items())
    return out


def cause_ids(d: dict[str, Any]) -> list[str]:
    """第三版的原因是 {id, role}，第四版只有编号。两种都认，旧模型的答案才能重新算分。"""
    xs = d.get("causes")
    ids = [c.get("id") if isinstance(c, dict) else c for c in xs] if isinstance(xs, list) else []
    return [i for i in ids if isinstance(i, str)]


def _key(name: str) -> Callable[..., dict[str, float]]:
    return lambda g, w, _: {"score": float(name in g and g[name] == w[name])}


def _legal(g: dict[str, Any], w: dict[str, Any], _: Any) -> dict[str, float]:
    ok = g.get("legal") is w["legal"]
    out = {"score": float(ok)}
    if "check" in w:
        out["check"] = f1(_set(g.get("check")), _set(w["check"]))  # 依据抄对了没有；和判断分开看，才知道错在哪一步
    if not w["legal"]:
        out["reason"] = float(ok and g.get("reason") == w["reason"])
    return out


def _transition(g: dict[str, Any], w: dict[str, Any], _: Any) -> dict[str, float]:
    a, b = _pairs(g.get("state")), _pairs(w["state"])
    out = {"score": f1(a, b), "exact": float(a == b and _pairs(g.get("goals")) == _pairs(w["goals"]))}
    if b:
        out["when_changed"] = out["score"]  # 约两成的时刻什么都没变，单看有变化的
    return out


def _effect(g: dict[str, Any], w: dict[str, Any], _: Any) -> dict[str, float]:
    follow = float(g.get("follow") == w["follow"])
    goals = _dict(g.get("goals"))
    hit = [f1(_set(goals.get(k)), _set(v)) for k, v in w["goals"].items()]
    return {"score": (follow + mean(hit)) / 2 if hit else follow, "follow": follow, **({"goals": mean(hit)} if hit else {})}


def _choose(g: dict[str, Any], w: dict[str, Any], x: dict[str, Any]) -> dict[str, float]:
    return {"score": float(g.get("candidate_id") in {w["candidate_id"], *x["provenance"].get("also_ok", [])})}


def _propose(g: dict[str, Any], w: dict[str, Any], x: dict[str, Any]) -> dict[str, float]:
    # 和选择题一样，教师认为并列最好的都算对
    ok = [[w["verb"], w["args"]], *x["provenance"].get("also_calls", [])]
    out = {"score": float([g.get("verb"), _dict(g.get("args"))] in ok), "verb": float(g.get("verb") in [v for v, _ in ok])}
    if w["verb"] != "no_op":
        out["act_when_needed"] = float(g.get("verb") in VERBS and g.get("verb") != "no_op")
    return out


def _delta(g: dict[str, Any], w: dict[str, Any], _: Any) -> dict[str, float]:
    def who(d: dict[str, Any]) -> set[tuple[Any, Any]]:
        xs = d.get("beliefs")
        return {(str(b.get("who")), str(b.get("status"))) for b in xs if isinstance(b, dict)} if isinstance(xs, list) else set()
    # 新开的悬念是自由文字，不按字面打分，只看有没有开
    opens = float(bool(_set(g.get("opens"))) == bool(w["opens"]))
    closes, beliefs = f1(_set(g.get("closes")), _set(w["closes"])), f1(who(g), who(w))
    return {"score": (closes + beliefs + opens) / 3, "closes": closes, "beliefs": beliefs, "opens": opens}


def _next(g: dict[str, Any], w: dict[str, Any], _: Any) -> dict[str, float]:
    e = _dict(g.get("event"))
    ok = isinstance(e.get("text"), str) and bool(e.get("text")) and isinstance(g.get("because"), list)
    return {"score": float(ok), "like_original_type": float(e.get("type") == w["event"]["type"]),
            "like_original_actor": float(e.get("actor") == w["event"]["actor"]), "like_original_because": f1(_set(g.get("because")), _set(w["because"]))}


def _end(g: dict[str, Any], w: dict[str, Any], _: Any) -> dict[str, float]:
    def shut(d: dict[str, Any]) -> set[str]:
        return {c for s in steps(d) for c in _set(s.get("closes"))}
    ok = bool(steps(g)) and all(isinstance(s.get("text"), str) and s["text"] and isinstance(s.get("closes"), list) for s in steps(g))
    return {"score": float(ok), "like_original_closes": f1(shut(g), shut(w))}


def steps(d: dict[str, Any]) -> list[dict[str, Any]]:
    xs = d.get("steps")
    return xs if isinstance(xs, list) and all(isinstance(x, dict) for x in xs) else []


def _bridge(g: dict[str, Any], w: dict[str, Any], _: Any) -> dict[str, float]:
    """缺不缺有对错；补的是什么没有唯一答案，只看写没写。"""
    ok = g.get("lack") == w["lack"]
    wrote = isinstance(_dict(g.get("event")).get("text"), str)
    return {"score": float(ok), "have": f1(_set(g.get("have")), _set(w["have"])), "fits": float(wrote == (g.get("lack") == "是"))}


def _direct(g: dict[str, Any], w: dict[str, Any], _: Any) -> dict[str, float]:
    ok = g.get("verb") in VERBS and g.get("purpose") in PURPOSES and bool(_set(g.get("because"))) and isinstance(g.get("text"), str) \
        and isinstance(_dict(g.get("leaves")).get("choice"), str)
    return {"score": float(ok), "like_original_verb": float(g.get("verb") == w["verb"]), "like_original_because": f1(_set(g.get("because")), _set(w["because"]))}


JUDGE: dict[str, Callable[..., dict[str, float]]] = {
    "story.causes": _causes, "story.link": _key("direct"), "story.belief": _key("status"), "story.order": _key("first"), "story.delta": _delta,
    "story.open": lambda g, w, _: {"score": f1(_set(g.get("open")), _set(w["open"]))},
    "story.next": _next, "story.end": _end, "story.bridge": _bridge, "story.direct": _direct, "host.qa": _key("answer"), "host.legal": _legal, "host.transition": _transition,
    "host.effect": _effect, "search.choose": _choose, "search.propose": _propose,
}


def cites(g: dict[str, Any]) -> list[str]:
    """模型在该写编号的位置写了什么。"""
    out: list[Any] = []
    for k in ("cites", "because", "closes", "open", "have"):
        out += g[k] if isinstance(g.get(k), list) else []
    out += cause_ids(g) + [c for s in steps(g) for c in _set(s.get("closes"))]
    out += [g[k] for k in ("first", "candidate_id") if k in g]
    return [str(x) for x in out]


def judge(x: dict[str, Any], output: str | None) -> dict[str, float]:
    """一条样本的各项得分。解析不了就全部记 0。"""
    want = json.loads(x["messages"][2]["content"])
    got = parse(output) if output else None
    base = {"clean": float(bool(output) and clean(output)), "parsed": float(got is not None)}
    keys = JUDGE[x["task"]](want, want, x)  # 用标准答案跑一遍，得到这条该有哪些分项
    if got is None:
        return {**base, **{k: 0.0 for k in keys}}
    c = cites(got)
    if c:
        here = set(CITE.findall(x["messages"][1]["content"]))
        base["cites_real"] = float(all(i in here for i in c))
    s = JUDGE[x["task"]](got, want, x)
    return {**base, **{k: s.get(k, 0.0) for k in keys}}


def report(rows: Iterable[dict[str, Any]], preds: dict[str, str]) -> dict[str, Any]:
    """先在家族内平均，再跨家族平均：大家族不该淹没小家族。"""
    cell: dict[str, dict[str, list[dict[str, float]]]] = defaultdict(lambda: defaultdict(list))
    n: Counter[str] = Counter()
    missing: Counter[str] = Counter()
    for x in rows:
        out = preds.get(x["id"])
        n[x["task"]] += 1
        missing[x["task"]] += out is None
        cell[x["task"]][x["family"]].append(judge(x, out))
    tasks: dict[str, Any] = {}
    for t, fams in sorted(cell.items()):
        names = sorted({k for xs in fams.values() for x in xs for k in x})
        got = {}
        for k in names:
            per = [mean(v) for xs in fams.values() if (v := [x[k] for x in xs if k in x])]
            got[k] = round(mean(per), 3)
        tasks[t] = {"n": n[t], "families": len(fams), **({"missing": missing[t]} if missing[t] else {}), **got}
    graded = [v["score"] for t, v in tasks.items() if t not in OPEN_ENDED + PROBE]
    return {"tasks": tasks, "overall": round(mean(graded), 3) if graded else None, "overall_note": "各任务平均，不含 story.next、story.direct、story.end、story.link 和 story.bridge"}


def table(reports: dict[str, dict[str, Any]]) -> str:
    names = list(reports)
    tasks = sorted({t for r in reports.values() for t in r["tasks"]})
    out = ["| 任务 | " + " | ".join(names) + " |", "|---|" + "---:|" * len(names)]
    for t in tasks:
        cells = [f"{r['tasks'][t]['score']:.3f}" if t in r["tasks"] else "—" for r in reports.values()]
        out.append(f"| {t}{'（只查格式）' if t in OPEN_ENDED else '（不进总分）' if t in PROBE else ''} | " + " | ".join(cells) + " |")
    out.append("| **平均** | " + " | ".join(f"**{r['overall']:.3f}**" if r["overall"] is not None else "—" for r in reports.values()) + " |")
    return "\n".join(out)


# ---------------------------------------------------------------- 不学习的对照


def majority(train: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, str]:
    """永远答训练集里最常见的答案。"""
    top: dict[str, Counter[str]] = defaultdict(Counter)
    for x in train:
        top[x["task"]][x["messages"][2]["content"]] += 1
    return {x["id"]: top[x["task"]].most_common(1)[0][0] for x in rows if top[x["task"]]}


def surface(rows: list[dict[str, Any]]) -> dict[str, str]:
    """只看表面的笨办法：原因就是前一件事，悬念全都没结果，后讲的先发生，选不干预，什么都没变。"""
    out = {}
    for x in rows:
        u, t = x["messages"][1]["content"].split("\n答案格式：")[0], x["task"]
        ev = re.findall(r"^(E\d+) ", u, flags=re.M)
        q = u.split("\n问：")[-1]
        a: dict[str, Any] | None = None
        if t == "story.causes" and len(ev) > 1:
            a = {"causes": [ev[-2]]}
        elif t == "story.link":
            a = {"direct": "是" if q.startswith(f"{ev[-2]} ") else "否"}
        elif t == "story.bridge":
            a = {"have": [], "lack": "否"}
        elif t == "story.belief":
            a = {"status": "知道"}
        elif t == "story.order":
            a = {"first": re.findall(r"E\d+", q)[1]}
        elif t == "story.open":
            a = {"open": re.findall(r"^(D\d+) ", u, flags=re.M)}
        elif t == "story.delta":
            a = {"beliefs": [], "closes": [], "opens": ["新的疑问"]}
        elif t == "host.qa":
            a = {"answer": q.split("选项：")[1].split("、")[0]}
        elif t == "host.legal":
            a = {"legal": True, "reason": "可以执行"}
        elif t == "host.transition":
            a = {"state": {}, "goals": {}}
        elif t == "host.effect":
            goals = re.findall(r"(\w+)\([\w.]*\) open", u.split("\n目标：")[1].split("\n")[0])
            a = {"follow": "never", "goals": {g: ["open"] for g in goals}}
        elif t == "search.choose":
            m = re.search(r"^\s*(c\d+) \[-\]", u, flags=re.M)
            a = {"candidate_id": m.group(1) if m else "c0", "cites": []}
        elif t == "search.propose":
            a = {"verb": "no_op", "args": {}, "cites": []}
        if a is not None:
            out[x["id"]] = json.dumps(a, ensure_ascii=False)
    return out


def read(path: str | Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def main(argv: list[str] | None = None) -> None:
    import argparse
    p = argparse.ArgumentParser(description="给模型输出打分")
    p.add_argument("data", help="sft 目录")
    p.add_argument("--split", default="val", choices=["val", "test"])
    p.add_argument("--pred", action="append", default=[], metavar="名字=文件")
    p.add_argument("--out")
    a = p.parse_args(argv)
    rows, train = read(Path(a.data) / f"{a.split}.jsonl"), read(Path(a.data) / "train.jsonl")
    reps = {"最常见答案": report(rows, majority(train, rows)), "表面规则": report(rows, surface(rows))}
    for s in a.pred:
        name, f = s.split("=", 1)
        reps[name] = report(rows, {r["id"]: r["output"] for r in read(f)})
    print(table(reps))
    if a.out:
        Path(a.out).write_text(json.dumps({"split": a.split, "reports": reps}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
