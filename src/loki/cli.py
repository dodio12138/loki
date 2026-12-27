"""命令行入口。

  loki run    --ticks 168 --mask trickster --backend mock    自动玩家跑一周（写 journal）
  loki play   --mask norn                                    自己玩（写 journal）
  loki replay runs/<run>                                     只读 journal 重放，逐 tick 核对，不调用任何模型
  loki fork   runs/<run> --at 80 --mask wolf                 在第 80 tick 分叉：之前照记录重放，之后换面具实时跑
  loki trace  runs/<run> [事件id] [--type npc_line]          沿因果链追溯"为什么"
后端：mock（默认，离线）| claude（T1 Haiku，T2/T3 Opus）| llama（--model-path 指向 GGUF）
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from loki.backends.base import Backend
from loki.core.journal import Divergence, ReplaySource
from loki.core.masks import MASKS
from loki.core.runtime import Loki
from loki.core.stats import run_stats
from loki.core.trace import Tracer
from loki.host.render import render
from loki.host.session import RunConfig, Session, fork_config, load_run

DIM, GOLD, RESET = "\033[2m", "\033[33m", "\033[0m"


def build_backends(kind: str, args: argparse.Namespace) -> dict[str, Backend]:
    if kind == "mock":
        return {}
    if kind == "claude":
        from loki.backends.claude import ClaudeBackend
        t1 = ClaudeBackend(model=args.t1_model, effort="low")
        t2 = ClaudeBackend(model=args.t2_model, effort="medium")
        return {"T1": t1, "T2": t2, "T3": t2}
    if kind == "llama":
        from loki.backends.llama import LlamaCppBackend
        if not args.model_path:
            sys.exit("--backend llama 需要 --model-path 指向一个 GGUF 模型文件")
        m = LlamaCppBackend(args.model_path, n_gpu_layers=args.gpu_layers, n_threads=args.threads)
        print(f"本地模型 {m.name} 载入 {m.load_seconds:.1f}s")
        return {"T1": m, "T2": m, "T3": m}
    if kind == "deepseek":
        from loki.backends.deepseek import DeepSeekBackend
        if getattr(args, "cap", None) and args.ds_model == "deepseek-flash" and not args.ds_thinking:
            from loki.host.tryout import CappedDeepSeek
            b = CappedDeepSeek(Path(args.out) / f"spent-{time.strftime('%Y%m%d-%H%M%S')}.jsonl", args.cap, soft=True)
            return {"T1": b, "T2": b, "T3": b}
        fast = DeepSeekBackend(model=args.ds_model, thinking=False)
        deep = DeepSeekBackend(model=args.ds_model, thinking=args.ds_thinking)
        return {"T1": fast, "T2": deep, "T3": deep}
    sys.exit(f"未知后端 {kind}")


def show_wake(rec: dict, color: bool) -> list[str]:
    c = (lambda s: f"{GOLD}{s}{RESET}") if color else (lambda s: s)
    dim = (lambda s: f"{DIM}{s}{RESET}") if color else (lambda s: s)
    trig = ", ".join(f"{t['type']}" + (f"({t['ref']})" if t.get("ref") else "") for t in rec["triggers"])
    out = [c(f"  ✦ LOKI {rec['wake_id']} [{rec['tier']}·{rec['backend']}] 触发：{trig}")]
    if rec.get("note"):
        out.append(dim(f"      {rec['note']}"))
    if "reflection" in rec:
        r = rec["reflection"]
        for lg in r["legends"]:
            out.append(dim(f"      传说：{lg['text']}（失真 {lg['distortion']}）"))
        for n in r["dossier_notes"]:
            out.append(dim(f"      档案[{n['entity']}]：{n['note']}"))
        return out
    d = rec.get("decision") or {}
    out.append(dim(f"      意图：{d.get('intent', '')}"))
    for b in d.get("beats", []):
        verbs = ", ".join(v["verb"] for v in b["verbs"]) or "—"
        extra = ""
        if b["plants"]:
            extra += " 埋线索 " + ",".join(p["id"] for p in b["plants"])
        if b["uses_plants"]:
            extra += " 兑现 " + ",".join(b["uses_plants"])
        out.append(dim(f"      · {b['kind']}：{b['summary']} [{verbs}]{extra}"))
    for op in d.get("thread_ops", []):
        out.append(dim(f"      · 线程 {op['op']} {op['id']}：{op['desc']}"))
    for s in d.get("schedule", []):
        out.append(dim(f"      · 闹钟 +{s['in_hours']}h：{s['reason']}"))
    for rej in rec.get("rejections", []):
        out.append(dim(f"      ✗ {rej}"))
    return out


class Printer:
    def __init__(self, quiet: bool, director: bool):
        self.quiet, self.director = quiet, director
        self.color = sys.stdout.isatty()
        self.story: list[str] = []
        self.last_day = 0

    def emit(self, line: str, to_story: bool = True) -> None:
        if not self.quiet or not to_story:
            print(line)
        if to_story:
            self.story.append(line)

    def tick(self, s: Session, events, rec) -> None:
        w = s.world
        if w.day != self.last_day:
            self.last_day = w.day
            self.emit(f"\n—— 第 {w.day} 天 ——")
        for e in events:
            line = render(w, e)
            if line:
                self.emit(f"[{w.hour:02d}:00] {line}")
        if rec and self.director and (rec["tier"] != "T0" or (rec.get("decision") or {}).get("beats")):
            for line in show_wake(rec, self.color):
                self.emit(line, to_story=False)


def drive(s: Session, ticks: int, pr: Printer | None) -> str | None:
    """跑 ticks 步；返回中止原因（None 表示正常结束）。"""
    try:
        for _ in range(ticks):
            events, rec = s.step()
            if pr:
                pr.tick(s, events, rec)
            if s.over:
                break
    except Divergence as e:
        return f"分叉/不一致：{e}"
    except (KeyboardInterrupt, EOFError):
        return "中止"
    return None


def new_dir(base: str, tag: str) -> Path:
    return Path(base) / f"{time.strftime('%Y%m%d-%H%M%S')}-{tag}"


# ---------------------------------------------------------------- 子命令


def cmd_run(args: argparse.Namespace, interactive: bool) -> None:
    cfg = RunConfig(seed=args.seed, mask=args.mask, pack=args.pack, backend=args.backend,
                    player="interactive" if interactive else "scripted", case=args.case or "", grounded=not args.ungrounded)
    out = new_dir(args.out, f"{args.mask}-s{args.seed}")
    s = Session(cfg, out, backends=build_backends(args.backend, args))
    pr = Printer(args.quiet, args.director)
    print(f"Loki · {MASKS[args.mask].title} · 后端 {args.backend} · 目录 {out}")
    reason = drive(s, args.ticks, pr)
    if reason:
        print(f"\n（{reason}）")
    s.finish()
    (out / "story.txt").write_text("\n".join(pr.story), encoding="utf-8")
    summarize(s.loki, out)


def cmd_replay(args: argparse.Namespace) -> None:
    cfg, entries = load_run(args.run)
    src = ReplaySource(entries, until=args.until)
    out = Path(args.run) / "replays" / time.strftime("%Y%m%d-%H%M%S")
    s = Session(cfg, out, backends={}, replay=src)  # 不给任何后端：重放期间不可能调用模型
    pr = Printer(quiet=not args.show, director=args.show) if args.show else None
    t0 = time.time()
    reason = drive(s, src.until - s.start_tick, pr)
    s.finish()
    dt = time.time() - t0
    n_models = sum(1 for e in entries if e["k"] == "model" and e["tick"] <= src.until)
    n_players = sum(1 for e in entries if e["k"] == "player" and e["tick"] <= src.until)
    print(f"重放 {args.run}")
    print(f"  tick：{s.ticks_done}（到 t{src.until}）  模型输出：{src.models_used}/{n_models}  "
          f"玩家输入：{src.players_used}/{n_players}  耗时 {dt:.2f}s")
    report_sizes(Path(args.run), s.ticks_done)
    if reason or s.divergences:
        if reason:
            print(f"  ✗ {reason}")
        for tick, what in s.divergences[:5]:
            print(f"  ✗ t{tick} {what}")
        print(f"  首个分歧：t{(s.divergences[0][0] if s.divergences else '?')}  共 {len(s.divergences)} 个 tick 不一致")
        sys.exit(1)
    print(f"  ✓ 全部 {s.ticks_done} 个 tick 的世界摘要和 Loki 摘要与记录一致")


def cmd_fork(args: argparse.Namespace) -> None:
    cfg, entries = load_run(args.run)
    src = ReplaySource(entries, until=args.at)
    if args.at > src.last_tick:
        sys.exit(f"--at {args.at} 超出记录范围（最后 t{src.last_tick}）")
    cfg2 = fork_config(cfg, args.run, args.at, args.mask, args.player, args.backend)
    mask_now = args.mask or next((sw.mask for sw in reversed(cfg.switches) if sw.mask and sw.at < args.at), cfg.mask)
    out = new_dir(args.out, f"fork-t{args.at}-{mask_now}-s{cfg.seed}")
    s = Session(cfg2, out, backends=build_backends(cfg2.backend, args), replay=src)
    print(f"分叉 {args.run} @ t{args.at} → 面具 {mask_now} · 后端 {cfg2.backend} · 目录 {out}")
    reason = drive(s, args.at - s.start_tick, None)
    if reason or s.divergences:
        sys.exit(f"  ✗ 分叉点之前就不一致：{reason or s.divergences[0]}")
    print(f"  ✓ t{s.start_tick}–t{args.at} 照记录重放，{s.ticks_done} 个 tick 全部一致；从这里开始实时运行\n")
    pr = Printer(args.quiet, args.director)
    remaining = args.ticks if args.ticks is not None else src.last_tick - args.at
    reason = drive(s, remaining, pr)
    if reason:
        print(f"\n（{reason}）")
    s.finish()
    (out / "story.txt").write_text("\n".join(pr.story), encoding="utf-8")
    summarize(s.loki, out)


def cmd_trace(args: argparse.Namespace) -> None:
    t = Tracer(args.run)
    start = args.event or t.find_last(type=args.type, by_loki=True if not args.type else None)
    if not start:
        sys.exit("找不到要追溯的事件")
    for line in t.trace(start, max_depth=args.depth):
        print(line)


def cmd_stats(args: argparse.Namespace) -> None:
    rows = {str(r): run_stats(r) for r in args.runs}
    keys = list(next(iter(rows.values())).keys())
    for r, st in rows.items():
        print(f"\n== {r}")
        for k in keys:
            print(f"  {k}：{st[k]}")


def report_sizes(run_dir: Path, ticks: int) -> None:
    j = (run_dir / "journal.jsonl").stat().st_size
    save = sum((run_dir / f).stat().st_size for f in ("world.json", "loki_state.json") if (run_dir / f).exists())
    if save:
        print(f"  journal {j / 1024:.1f} KB · 存档（world+loki）{save / 1024:.1f} KB · "
              f"journal/存档 = {j / save:.0%} · 每游戏日 {j / 1024 / max(1, ticks / 24):.1f} KB")


def summarize(loki: Loki, out_dir: Path) -> None:
    m = loki.memory
    print("\n========== Loki 记忆摘要 ==========")
    print(f"唤醒次数（按级别）：{dict(sorted(loki.stats.items()))}  编年史事件：{len(m.chronicle)}")
    print(f"完成的故事模式：{[h.pattern for h in loki.sifter.completed]}")
    print("线程：")
    for t in m.threads.values():
        print(f"  [{t.status}] {t.id}：{t.desc}")
    print("线索：")
    for p in m.plants.values():
        print(f"  [{'已揭示' if p.revealed else '未揭示'}] {p.id}：{p.desc}")
    print("传说：")
    for lg in m.legends[-8:]:
        print(f"  · {lg.text}")
    print(f"议程：{m.agenda}")
    print(f"档案（玩家）：{m.dossiers.get('player', [])[-3:]}")
    print(f"\n目录：{out_dir}（journal.jsonl / wakes.jsonl / loki_state.json / world.json / story.txt）")


def add_backend_args(s: argparse.ArgumentParser, default: str | None = "mock") -> None:
    s.add_argument("--backend", choices=["mock", "claude", "llama", "deepseek"], default=default)
    s.add_argument("--model-path", help="llama 后端的 GGUF 模型路径")
    s.add_argument("--gpu-layers", type=int, default=0, help="llama：卸载到 GPU 的层数（Intel+AMD 的 Mac 必须为 0）")
    s.add_argument("--threads", type=int, help="llama：CPU 线程数（默认物理核数）")
    s.add_argument("--t1-model", default="claude-haiku-5-5")
    s.add_argument("--t2-model", default="claude-opus-5-5")
    s.add_argument("--ds-model", default="deepseek-flash", help="deepseek：deepseek-flash 或 deepseek-v4-pro")
    s.add_argument("--ds-thinking", action="store_true", help="deepseek：T2/T3 打开思考模式")


def add_view_args(s: argparse.ArgumentParser) -> None:
    s.add_argument("--out", default="runs")
    s.add_argument("--quiet", action="store_true", help="只显示导演视角")
    s.add_argument("--no-director", dest="director", action="store_false", help="隐藏导演视角")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="loki", description="Loki 文本试验场")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("run", "play"):
        s = sub.add_parser(name, help="自动玩家跑" if name == "run" else "自己玩")
        s.add_argument("--ticks", type=int, default=168 if name == "run" else 10_000)
        s.add_argument("--seed", type=int, default=7)
        s.add_argument("--mask", choices=sorted(MASKS), default="trickster")
        s.add_argument("--pack", default="fog_harbor")
        s.add_argument("--case", help="命案范本，如 lighthouse（灯塔密室）")
        s.add_argument("--ungrounded", action="store_true", help="关掉记账模式（台词不要求依据，旧玩法）")
        add_backend_args(s)
        add_view_args(s)

    s = sub.add_parser("web", help="在浏览器里玩（仿终端页面）")
    s.add_argument("--port", type=int, default=18770)
    s.add_argument("--ticks", type=int, default=168)
    s.add_argument("--seed", type=int, default=11)
    s.add_argument("--mask", choices=sorted(MASKS), default="trickster")
    s.add_argument("--pack", default="fog_harbor")
    s.add_argument("--out", default="runs/web")
    s.add_argument("--case", default="lighthouse", help="命案范本；传空字符串则是自由沙盒")
    s.add_argument("--cap", type=float, default=2.0, help="deepseek-flash 每局最多花几元，到了就换假模型接着玩；0 = 不限")
    s.add_argument("--no-director", action="store_true", help="默认隐藏导演视角（游戏里可用「导演 开」打开）")
    add_backend_args(s, default="deepseek")

    s = sub.add_parser("replay", help="只读 journal 重放并逐 tick 核对")
    s.add_argument("run")
    s.add_argument("--until", type=int, help="只重放到这个 tick")
    s.add_argument("--show", action="store_true", help="同时打印重放出来的故事")

    s = sub.add_parser("fork", help="从某个 tick 分叉")
    s.add_argument("run")
    s.add_argument("--at", type=int, required=True, help="分叉点 tick（含）")
    s.add_argument("--mask", choices=sorted(MASKS))
    s.add_argument("--player", choices=["scripted", "interactive"])
    s.add_argument("--ticks", type=int, help="分叉后再跑多少 tick（默认跑到原局的长度）")
    add_backend_args(s, default=None)
    add_view_args(s)

    s = sub.add_parser("trace", help="因果追溯")
    s.add_argument("run")
    s.add_argument("event", nargs="?", help="事件 id；省略则取最后一个由 Loki 引起的事件")
    s.add_argument("--type", help="取最后一个该类型的事件")
    s.add_argument("--depth", type=int, default=12)

    s = sub.add_parser("stats", help="量化指标（可传多个目录对比）")
    s.add_argument("runs", nargs="+")

    sub.add_parser("lab", help="叙事实验室（loki lab --help）", add_help=False)

    raw = sys.argv[1:] if argv is None else argv
    if raw[:1] == ["lab"]:  # Lab 有自己的一套子命令，不影响旧命令
        from loki.narrative.lab import main as lab_main
        lab_main(raw[1:])
        return
    args = p.parse_args(argv)
    if args.cmd in ("run", "play"):
        cmd_run(args, interactive=(args.cmd == "play"))
    elif args.cmd == "web":
        from loki.web.server import serve
        serve(args, lambda kind: build_backends(kind, args))
    elif args.cmd == "replay":
        cmd_replay(args)
    elif args.cmd == "fork":
        cmd_fork(args)
    elif args.cmd == "trace":
        cmd_trace(args)
    elif args.cmd == "stats":
        cmd_stats(args)


if __name__ == "__main__":
    main()
