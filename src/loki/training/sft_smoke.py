"""上 Kaggle 的第一次试跑：几十步，只验证程序能用，成绩没有意义。

    python sft_smoke.py --data DIR --out DIR

和 sft_run.py、evaluate.py 放在同一目录。依次查：
1. 不训练能答题；2. 训练能走、验证能算；3. 中途停下再接着跑，和一口气跑完一致；
4. 存下的适配器能加载答题；5. 评测程序读得了答案。顺便量每步和每题要多久，好估正式训练的时间。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def call(name: str, *args: object, want: int = 0) -> float:
    print(f"\n=== {name}", flush=True)
    t = time.time()
    code = subprocess.call([sys.executable, *map(str, args)])
    took = round(time.time() - t, 1)
    print(f"=== {name}：退出码 {code}（应为 {want}），{took} 秒", flush=True)
    if code != want:
        raise SystemExit(f"{name} 没过")
    return took


def losses(run: Path) -> dict[str, dict[int, float]]:
    out: dict[str, dict[int, float]] = {"train": {}, "val": {}}
    for x in map(json.loads, (run / "log.jsonl").read_text(encoding="utf-8").splitlines()):
        if x["event"] in out:
            out[x["event"]][x["step"]] = x["loss"] if x["event"] == "train" else x["mean"]
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--steps", type=int, default=40)
    p.add_argument("--rows", type=int, default=64)
    a = p.parse_args()
    run, out = HERE / "sft_run.py", Path(a.out)
    took = {}
    took["零样本"] = call("零样本答题", run, "zero", "--data", a.data, "--out", out / "zero", "--max-rows", a.rows)
    base = ["--data", a.data, "--steps", a.steps, "--check", a.steps // 2, "--log", 1, "--warmup", 5]
    took["一口气"] = call("一口气训练", run, "train", *base, "--out", out / "whole")
    # 时限为零：走完一步就存盘退出，退出码 3
    call("训练一步就停", run, "train", *base, "--out", out / "split", "--hours", 0, want=3)
    took["续跑"] = call("接着跑完", run, "train", *base, "--out", out / "split")
    took["答题"] = call("用适配器答题", run, "eval", "--data", a.data, "--out", out / "whole", "--max-rows", a.rows)
    call("评测", HERE / "evaluate.py", a.data, "--pred", f"zero={out / 'zero' / 'pred_val.jsonl'}",
         "--pred", f"smoke={out / 'whole' / 'pred_val.jsonl'}", "--out", out / "report.json")
    x, y = losses(out / "whole"), losses(out / "split")
    gap = {k: max(abs(x[k][s] - y[k][s]) for s in x[k]) for k in x if x[k].keys() == y[k].keys()}
    res = {"took": took, "steps": a.steps, "rows": a.rows, "val": x["val"], "resume_gap": gap,
           "same_steps": all(x[k].keys() == y[k].keys() for k in x), "train_first_last": [x["train"][1], x["train"][a.steps]]}
    (out / "smoke.json").write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("\n=== 结果\n" + json.dumps(res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
