"""在一台有多块显卡的机器上，把零样本和几组训练排队跑完。给 Kaggle 的后台运行用。

    python sft_batch.py --data DIR --out DIR --queue zero,core_search,predict --queue core,understand --seed 0

每个 --queue 占一块显卡，里面的组依次跑：训练，再答验证集。一组出错不影响别的组。
组名后面加点号是变体，参数由 --set 给：--set "big=--model X --batch 1" 配 core_search.big。
写成 old:目录 的，是拿以前训练好的模型来答现在的题，不训练。
自己从不以失败退出：后台运行一旦失败，已经跑完的结果可能也拿不到。成败写在 status.json。
同一条命令重跑会接着上次的做。只碰验证集。
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOCK = threading.Lock()


def say(text: str) -> None:
    with LOCK:
        print(time.strftime("%H:%M:%S"), text, flush=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--queue", action="append", required=True, help="一块显卡上依次跑的组，逗号隔开；zero 是零样本")
    p.add_argument("--set", action="append", default=[], metavar="名字=参数", help="变体的额外参数，训练和答题都会带上")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--hours", type=float, default=8.5, help="总时限，到点各组存盘停下")
    p.add_argument("--steps", type=int, default=800)
    p.add_argument("--check", type=int, default=200)
    a = p.parse_args()
    extra = {k: shlex.split(v) for k, v in (x.split("=", 1) for x in a.set)}
    for n in ",".join(a.queue).split(","):  # 写错变体名，要在开跑前就停
        if not n.startswith("old:") and "." in n and n.split(".")[1] not in extra:
            raise SystemExit(f"没有定义变体 {n}")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    end = time.time() + a.hours * 3600
    status: dict[str, dict[str, object]] = {}

    def step(gpu: int, name: str, mode: str, *more: object) -> bool:
        left = max(0.0, (end - time.time()) / 3600)
        cmd = [sys.executable, str(HERE / "sft_run.py"), mode, "--data", a.data, "--out", str(out / name), "--hours", f"{left:.4f}", *map(str, more)]
        say(f"显卡 {gpu}｜{name} {mode} 开始")
        t = time.time()
        with (out / f"{name}.{mode}.txt").open("a", encoding="utf-8") as f:
            code = subprocess.call(cmd, stdout=f, stderr=subprocess.STDOUT, env={**os.environ, "CUDA_VISIBLE_DEVICES": str(gpu)})
        say(f"显卡 {gpu}｜{name} {mode} 退出码 {code}，{(time.time() - t) / 60:.0f} 分钟")
        if code not in (0, 3):  # 3 是到点存盘，不算错
            say((out / f"{name}.{mode}.txt").read_text(encoding="utf-8")[-3000:])
        with LOCK:
            status.setdefault(name, {})[mode] = {"code": code, "minutes": round((time.time() - t) / 60, 1)}
            (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        return code == 0

    def work(gpu: int, names: list[str]) -> None:
        for n in names:
            try:
                recipe, _, kind = n.partition(".") if not n.startswith("old:") else (n, "", "")
                more = extra.get(kind, [])
                if recipe == "zero":
                    step(gpu, n, "zero", "--split", "val", *more)
                    continue
                if n.startswith("old:"):
                    was = Path(n[4:])
                    name = f"old_{was.name}"
                    (out / name).mkdir(exist_ok=True)
                    shutil.copytree(was / "best", out / name / "best", dirs_exist_ok=True)
                    shutil.copy(was / "done.json", out / name)
                    step(gpu, name, "eval", "--split", "val")
                    continue
                run = f"{n}_s{a.seed}"
                if step(gpu, run, "train", "--recipe", recipe, "--seed", a.seed, "--steps", a.steps, "--check", a.check, *more):
                    shutil.rmtree(out / run / "last", ignore_errors=True)  # 训练完了，续跑用的存档不再需要
                    step(gpu, run, "eval", "--split", "val", *more)
            except Exception as e:  # noqa: BLE001 一组出错，后面的照跑
                say(f"显卡 {gpu}｜{n} 出错：{e!r}")

    def pulse() -> None:
        """每十分钟报一次各组日志的最后一行，后台运行时能看到进度。"""
        while True:
            time.sleep(600)
            for f in sorted(out.glob("*/log.jsonl")):
                if time.time() - f.stat().st_mtime < 600:
                    say(f"{f.parent.name}｜{f.read_text(encoding='utf-8').splitlines()[-1]}")

    threading.Thread(target=pulse, daemon=True).start()
    ts = [threading.Thread(target=work, args=(i, q.split(","))) for i, q in enumerate(a.queue)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    preds = sorted(out.glob("*/pred_val.jsonl"))
    cmd = [sys.executable, str(HERE / "evaluate.py"), a.data, "--out", str(out / "report.json")]
    for f in preds:
        cmd += ["--pred", f"{f.parent.name}={f}"]
    subprocess.call(cmd)
    say(json.dumps(status, ensure_ascii=False))


if __name__ == "__main__":
    main()
