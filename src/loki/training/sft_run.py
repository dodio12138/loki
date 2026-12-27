"""小语言模型的零样本评测与 LoRA 监督训练。给 Kaggle 这类会被打断的环境用。

    python sft_run.py zero  --data DIR --out RUN                      # 不训练，直接答题
    python sft_run.py train --data DIR --out RUN --recipe core        # 训练；同一条命令重跑就接着跑
    python sft_run.py eval  --data DIR --out RUN --split val          # 用训好的适配器答题
    python sft_run.py probe --data DIR --out RUN                      # 拿最长的样本试一步，看显存够不够

- 中断不丢：检查点先写临时文件再改名；预测逐批追加，重跑跳过已答的。
- 训练顺序由种子和步数完全决定，续跑和一口气跑完用的是同一串样本。
- 只有助手的回答计损失。
- 故事样本少，按 --story-share 决定它占多少，否则会被宿主数据淹没。
- 测试集要显式写 --split test 才会碰。
torch / transformers / peft 只在真正运行时才导入；上面几条的逻辑都是普通函数，没有显卡也能测。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import time
from pathlib import Path
from typing import Any, Callable, Iterable

MODEL = "Qwen/Qwen3-0.6B"  # Apache-2.0
IGNORE = -100
END = "<|im_end|>"


# ---------------------------------------------------------------- 不需要显卡的部分


def read(path: str | Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def source(row: dict[str, Any]) -> str:
    return row["task"].split(".")[0]


def plan(sources: list[str], n: int, share: dict[str, float], seed: int) -> list[int]:
    """排出 n 个训练样本的下标。各来源按 share 抽，来源内部洗牌后轮着来，用完再洗一次。

    完全由参数决定，所以续跑时重算一遍、跳过已训练的即可。
    """
    pool = {s: [i for i, x in enumerate(sources) if x == s] for s in sorted(set(sources))}
    unknown = set(pool) - set(share)
    if unknown:
        raise ValueError(f"没有给来源定比例：{sorted(unknown)}")
    live = [s for s in pool if share[s] > 0]
    r = random.Random(f"plan:{seed}")
    deck: dict[str, list[int]] = {s: [] for s in live}
    out = []
    for _ in range(n):
        s = r.choices(live, [share[s] for s in live])[0]
        if not deck[s]:
            deck[s] = pool[s][:]
            r.shuffle(deck[s])
        out.append(deck[s].pop())
    return out


def shares(sources: Iterable[str], story: float) -> dict[str, float]:
    """故事占 story，其余来源按条数分剩下的。只有一种来源时它就是全部。"""
    n: dict[str, int] = {}
    for s in sources:
        n[s] = n.get(s, 0) + 1
    if "story" not in n or len(n) == 1:
        return {s: float(k) for s, k in n.items()}
    rest = sum(k for s, k in n.items() if s != "story")
    return {s: story if s == "story" else (1 - story) * k / rest for s, k in n.items()}


def some_stories(rows: list[dict[str, Any]], n: int | None) -> list[dict[str, Any]]:
    """只留 n 个故事家族，别的来源不动。按名字的哈希挑，少的那份总是多的那份的一部分。"""
    if n is None:
        return rows
    fams = sorted({x["family"] for x in rows if source(x) == "story"}, key=lambda f: hashlib.sha256(f.encode()).hexdigest())
    if n > len(fams):
        raise ValueError(f"只有 {len(fams)} 个故事家族")
    keep = set(fams[:n])
    return [x for x in rows if source(x) != "story" or x["family"] in keep]


def prompt_text(tok: Any, row: dict[str, Any]) -> str:
    return tok.apply_chat_template(row["messages"][:2], tokenize=False, add_generation_prompt=True, enable_thinking=False)


def encode(tok: Any, row: dict[str, Any], limit: int) -> dict[str, list[int]] | None:
    """提示和回答分开切词再拼上，标签只盖住回答和结束符。超长的整条不要，不截断：截了就缺了依据。"""
    p = tok(prompt_text(tok, row), add_special_tokens=False)["input_ids"]
    a = tok(row["messages"][2]["content"] + END, add_special_tokens=False)["input_ids"]
    if len(p) + len(a) > limit:
        return None
    return {"input_ids": [*p, *a], "labels": [IGNORE] * len(p) + list(a)}


def pad(batch: list[dict[str, list[int]]], pad_id: int) -> dict[str, list[list[int]]]:
    w = max(len(x["input_ids"]) for x in batch)
    return {"input_ids": [x["input_ids"] + [pad_id] * (w - len(x["input_ids"])) for x in batch],
            "attention_mask": [[1] * len(x["input_ids"]) + [0] * (w - len(x["input_ids"])) for x in batch],
            "labels": [x["labels"] + [IGNORE] * (w - len(x["labels"])) for x in batch]}


def rate(step: int, total: int, peak: float, warm: int) -> float:
    """线性升温，再线性降到零。"""
    if step < warm:
        return peak * (step + 1) / warm
    return peak * max(0.0, (total - step) / max(1, total - warm))


def todo(rows: list[dict[str, Any]], file: Path) -> list[dict[str, Any]]:
    """还没答的题。最后一行可能写到一半，读不出来就当没答，并把它截掉。"""
    done, good = set(), []
    if file.exists():
        for line in file.read_text(encoding="utf-8").splitlines():
            try:
                x = json.loads(line)
                done.add(x["id"])
                good.append(line)
            except (ValueError, KeyError):
                continue
        write_atomic(file, "".join(x + "\n" for x in good))
    return [x for x in rows if x["id"] not in done]


def write_atomic(file: Path, text: str) -> None:
    tmp = file.with_name(file.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, file)


def settle_config(out: Path, cfg: dict[str, Any]) -> None:
    """续跑时配置必须和上次一致，免得两种设置混在一个结果里。"""
    f = out / "config.json"
    if f.exists():
        old = json.loads(f.read_text(encoding="utf-8"))
        diff = {k: (old.get(k), v) for k, v in cfg.items() if old.get(k) != v}
        if diff:
            raise SystemExit(f"{out} 里已有另一种配置的结果，换个 --out。不同处：{diff}")
        return
    out.mkdir(parents=True, exist_ok=True)
    write_atomic(f, json.dumps(cfg, ensure_ascii=False, indent=1) + "\n")


def note(out: Path, **kw: Any) -> None:
    line = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **kw}
    with (out / "log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False) + "\n")
    print(json.dumps(line, ensure_ascii=False), flush=True)


def data_id(data: Path) -> dict[str, str]:
    return {k: v["sha256"] for k, v in json.loads((data / "manifest.json").read_text(encoding="utf-8"))["files"].items()}


# ---------------------------------------------------------------- 需要显卡的部分


def load(model: str, adapter: Path | None, trainable: bool, lora: dict[str, Any] | None = None) -> tuple[Any, Any]:
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    tok = AutoTokenizer.from_pretrained(model)
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    gpu = torch.cuda.is_available()
    m = AutoModelForCausalLM.from_pretrained(model).to(torch.float16 if gpu else torch.float32).to("cuda" if gpu else "cpu")
    if adapter is not None:
        from peft import PeftModel
        m = PeftModel.from_pretrained(m, str(adapter), is_trainable=trainable)
    elif trainable:
        from peft import LoraConfig, get_peft_model
        m = get_peft_model(m, LoraConfig(task_type="CAUSAL_LM", target_modules="all-linear", **(lora or {})))
    if trainable:
        for p in m.parameters():
            if p.requires_grad:
                p.data = p.data.float()  # 半精度的权重不能配梯度缩放
    return tok, m


def answer(tok: Any, m: Any, rows: list[dict[str, Any]], file: Path, batch: int, until: float, tick: Callable[..., None]) -> bool:
    """贪心作答。到点就停，返回是否全部答完。"""
    import torch
    m.eval()
    tok.padding_side = "left"
    left = sorted(todo(rows, file), key=lambda x: -len(x["messages"][1]["content"]))
    end = tok.convert_tokens_to_ids(END)
    for i in range(0, len(left), batch):
        if time.time() > until:
            tick(event="paused", left=len(left) - i)
            return False
        part = left[i:i + batch]
        enc = tok([prompt_text(tok, x) for x in part], return_tensors="pt", padding=True, add_special_tokens=False).to(m.device)
        with torch.no_grad():
            g = m.generate(**enc, max_new_tokens=256, do_sample=False, temperature=None, top_p=None, top_k=None,
                           eos_token_id=end, pad_token_id=tok.pad_token_id)
        texts = tok.batch_decode(g[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)
        with file.open("a", encoding="utf-8") as f:
            f.writelines(json.dumps({"id": x["id"], "output": t.strip()}, ensure_ascii=False) + "\n" for x, t in zip(part, texts))
        if i // batch % 20 == 0:
            tick(event="answer", done=i + len(part), of=len(left))
    return True


def loss_of(m: Any, b: dict[str, list[list[int]]]) -> tuple[Any, int]:
    """回答部分的损失之和，和它的 token 数。

    只给每条自己的回答位置算词表输出：词表有 15 万项，整段都算，一批就要好几 GB 显存。
    LoRA 是直接装进底座里的，所以从底座取隐藏状态，结果和走 m(...) 一样。
    """
    import torch
    t = {k: torch.tensor(v, device=m.device) for k, v in b.items()}
    want = t["labels"][:, 1:]
    on = want != IGNORE
    base = m.get_base_model()
    with torch.autocast(m.device.type, dtype=torch.float16, enabled=m.device.type == "cuda"):
        hidden = base.model(input_ids=t["input_ids"], attention_mask=t["attention_mask"], use_cache=False).last_hidden_state
        out = base.lm_head(hidden[:, :-1][on])
    return torch.nn.functional.cross_entropy(out.float(), want[on], reduction="sum"), int(on.sum())


def val_loss(tok: Any, m: Any, rows: list[dict[str, Any]], limit: int, batch: int) -> dict[str, float]:
    """按来源分开算，再取平均：宿主样本多，混在一起会盖住故事。"""
    import torch
    m.eval()
    got: dict[str, list[float]] = {}
    for s in sorted({source(x) for x in rows}):
        xs = [e for x in rows if source(x) == s and (e := encode(tok, x, limit))]
        xs.sort(key=lambda e: len(e["input_ids"]))  # 长短相近的放一批，少补空
        total = n = 0.0
        for i in range(0, len(xs), batch):
            with torch.no_grad():
                x, k = loss_of(m, pad(xs[i:i + batch], tok.pad_token_id))
            total, n = total + float(x), n + k
        got[s] = [total, n]
    out = {s: round(t / n, 4) for s, (t, n) in got.items() if n}
    return {**out, "mean": round(sum(out.values()) / len(out), 4)}


def save(out: Path, name: str, m: Any, **state: Any) -> None:
    """先写到旁边再换名：写到一半被杀，旧检查点还在。"""
    import shutil
    import torch
    tmp, dst, old = out / f"{name}.tmp", out / name, out / f"{name}.old"
    shutil.rmtree(tmp, ignore_errors=True)
    m.save_pretrained(tmp)
    if state:
        torch.save(state, tmp / "state.pt")
    shutil.rmtree(old, ignore_errors=True)
    if dst.exists():
        dst.rename(old)
    tmp.rename(dst)
    shutil.rmtree(old, ignore_errors=True)


def last_checkpoint(out: Path) -> Path | None:
    """换名换到一半被杀时，只剩 .old 也能接着用。"""
    return next((p for p in (out / "last", out / "last.old") if (p / "state.pt").exists()), None)


def train(a: argparse.Namespace, until: float) -> bool:
    import torch
    data, out = Path(a.data), Path(a.out)
    man = json.loads((data / "manifest.json").read_text(encoding="utf-8"))
    tasks = set(man["recipes"][a.recipe]["tasks"]) - set(a.skip.split(","))
    cfg = {"model": a.model, "recipe": a.recipe, "data": data_id(data), "steps": a.steps, "batch": a.batch, "accum": a.accum, "lr": a.lr,
           "warmup": a.warmup, "seed": a.seed, "limit": a.limit, "story_share": a.story_share, "r": a.r, "alpha": a.alpha, "dropout": a.dropout,
           **({"story_families": a.story_families} if a.story_families else {}), **({"skip": a.skip} if a.skip else {})}
    settle_config(out, cfg)
    if (out / "done.json").exists():
        print("已经训练完，直接用 eval")
        return True
    ck = last_checkpoint(out)
    torch.manual_seed(a.seed)
    tok, m = load(a.model, ck, True, {"r": a.r, "lora_alpha": a.alpha, "lora_dropout": a.dropout})
    rows = some_stories([x for x in read(data / "train.jsonl") if x["task"] in tasks], a.story_families)
    enc = [encode(tok, x, a.limit) for x in rows]
    keep = [i for i, e in enumerate(enc) if e]
    dropped = len(rows) - len(keep)
    rows, enc = [rows[i] for i in keep], [enc[i] for i in keep]
    val = [x for x in read(data / "val.jsonl") if x["task"] in tasks]
    src = [source(x) for x in rows]
    order = plan(src, a.steps * a.batch * a.accum, shares(src, a.story_share), a.seed)
    params = [p for p in m.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.01)
    cuda = m.device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=cuda)
    step, best = 0, None
    if ck:
        st = torch.load(ck / "state.pt", map_location=m.device, weights_only=True)
        opt.load_state_dict(st["opt"])
        scaler.load_state_dict(st["scaler"])
        step, best = st["step"], st["best"]
    note(out, event="resume" if ck else "start", step=step, rows=len(rows), too_long=dropped,
         shares=shares(src, a.story_share), trainable=sum(p.numel() for p in params),
         device=torch.cuda.get_device_name() if cuda else "cpu", torch=torch.__version__)
    spent, seen = 0.0, 0.0  # spent 只算训练，不含验证和存盘
    n0 = step
    while step < a.steps:
        t0 = time.time()
        m.train()
        torch.manual_seed(a.seed * 100_003 + step)  # 丢弃掩码也由步数决定
        for g in opt.param_groups:
            g["lr"] = rate(step, a.steps, a.lr, a.warmup)
        micro = [order[(step * a.accum + j) * a.batch:(step * a.accum + j + 1) * a.batch] for j in range(a.accum)]
        batches = [pad([enc[i] for i in ids], tok.pad_token_id) for ids in micro]
        words = sum(sum(t != IGNORE for t in r) for b in batches for r in b["labels"])
        loss_sum = 0.0
        for b in batches:
            loss = loss_of(m, b)[0] / words
            scaler.scale(loss).backward()
            loss_sum += float(loss.detach())
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        scaler.step(opt)
        scaler.update()
        opt.zero_grad(set_to_none=True)
        step += 1
        seen += loss_sum
        spent += time.time() - t0
        stop = time.time() > until
        if step % a.log == 0:
            note(out, event="train", step=step, loss=round(seen / a.log, 4), sec_per_step=round(spent / (step - n0), 2),
                 peak_gb=round(torch.cuda.max_memory_allocated() / 2**30, 2) if cuda else None)
            seen = 0.0
        if step % a.check == 0 or step == a.steps or stop:
            v = None
            if step % a.check == 0 or step == a.steps:
                v = val_loss(tok, m, val, a.limit, a.answer_batch)
                note(out, event="val", step=step, **v)
                if best is None or v["mean"] < best["mean"]:
                    best = {"step": step, "mean": v["mean"]}
                    save(out, "best", m)
            save(out, "last", m, step=step, best=best, opt=opt.state_dict(), scaler=scaler.state_dict())
        if stop and step < a.steps:
            note(out, event="paused", step=step, of=a.steps)
            return False
    write_atomic(out / "done.json", json.dumps({"steps": step, "best": best}) + "\n")
    note(out, event="done", best=best)
    return True


def probe(a: argparse.Namespace) -> None:
    """最长的样本训练一步、算一批验证、答一批题，各报显存峰值。不留任何结果。"""
    import torch
    tok, m = load(a.model, None, True, {"r": a.r, "lora_alpha": a.alpha, "lora_dropout": a.dropout})
    data = Path(a.data)
    enc = sorted((e for x in read(data / "train.jsonl") if (e := encode(tok, x, a.limit))), key=lambda e: -len(e["input_ids"]))
    val = sorted(read(data / "val.jsonl"), key=lambda x: -len(x["messages"][1]["content"]))

    def peak(what: str, t: float) -> None:
        note(Path(a.out), event="probe", what=what, seconds=round(time.time() - t, 1), peak_gb=round(torch.cuda.max_memory_allocated() / 2**30, 2))
        torch.cuda.reset_peak_memory_stats()

    Path(a.out).mkdir(parents=True, exist_ok=True)
    opt = torch.optim.AdamW([p for p in m.parameters() if p.requires_grad], lr=a.lr)
    scaler = torch.amp.GradScaler("cuda")
    t = time.time()
    m.train()
    for i in range(a.accum):
        scaler.scale(loss_of(m, pad(enc[i * a.batch:(i + 1) * a.batch], tok.pad_token_id))[0]).backward()
    scaler.step(opt)
    peak("训练一步", t)
    opt.zero_grad(set_to_none=True)
    t = time.time()
    val_loss(tok, m, val[:a.answer_batch], a.limit, a.answer_batch)
    peak("验证一批", t)
    t = time.time()
    tmp = Path(a.out) / "probe.jsonl"
    answer(tok, m, val[:a.answer_batch], tmp, a.answer_batch, t + 3600, lambda **kw: None)
    tmp.unlink()
    peak("答题一批", t)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mode", choices=["zero", "train", "eval", "probe"])
    p.add_argument("--data", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--model", default=MODEL)
    p.add_argument("--recipe", default="core")
    p.add_argument("--split", default="val", choices=["val", "test"])
    p.add_argument("--hours", type=float, default=8.0, help="到点就存盘退出，下次接着跑")
    p.add_argument("--batch", type=int, default=2, help="一次进显卡几条；T4 只有 15 GB，长样本放不下 8 条")
    p.add_argument("--accum", type=int, default=8, help="攒几批更新一次；每步实际用 batch × accum 条")
    p.add_argument("--answer-batch", type=int, default=16, help="答题和算验证损失时一批几条，不影响训练")
    p.add_argument("--steps", type=int, default=800, help="第一轮四组都在 400–800 步最好，之后只会更差")
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--warmup", type=int, default=50)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--limit", type=int, default=1536, help="超过这个长度的样本不用")
    p.add_argument("--story-share", type=float, default=0.4)
    p.add_argument("--story-families", type=int, help="只用这么多个故事家族，看故事多少有没有影响")
    p.add_argument("--skip", default="", help="训练时不用的任务，逗号隔开；答题照答")
    p.add_argument("--r", type=int, default=16)
    p.add_argument("--alpha", type=int, default=32)
    p.add_argument("--dropout", type=float, default=0.05)
    p.add_argument("--log", type=int, default=20)
    p.add_argument("--check", type=int, default=200)
    p.add_argument("--max-rows", type=int, help="只答前几条，试跑用")
    a = p.parse_args(argv)
    until = time.time() + a.hours * 3600
    out = Path(a.out)
    if a.mode == "probe":
        return probe(a)
    if a.mode == "train":
        raise SystemExit(0 if train(a, until) else 3)
    rows = read(Path(a.data) / f"{a.split}.jsonl")
    rows = rows[:a.max_rows] if a.max_rows else rows
    if a.mode == "zero":
        settle_config(out, {"model": a.model, "mode": "zero", "data": data_id(Path(a.data))})
    elif not (out / "done.json").exists():
        raise SystemExit("还没训练完")
    tok, m = load(a.model, out / "best" if a.mode == "eval" else None, False)
    ok = answer(tok, m, rows, out / f"pred_{a.split}.jsonl", a.answer_batch, until, lambda **kw: note(out, split=a.split, **kw))
    raise SystemExit(0 if ok else 3)


if __name__ == "__main__":
    main()
