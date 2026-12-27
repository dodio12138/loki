"""本地网页服务：一个仿终端页面 + 两个 JSON 接口。只用标准库。

  GET  /             页面
  GET  /api/state    当前一局的上下文和整局输出（刷新页面后恢复）
  POST /api/cmd      {"line": "去酒馆"} -> {"out": [...], "ctx": {...}}
  POST /api/new      {"seed": 11, "mask": "trickster"} 开新局

同一时间只有一局（本地试验用）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from loki.backends.base import Backend
from loki.core.journal import ReplaySource
from loki.core.masks import MASKS
from loki.host.session import RunConfig, load_run
from loki.web.game import WebGame

STATIC = Path(__file__).parent / "static"


class GameHost:
    def __init__(self, args: argparse.Namespace, make_backends: Callable[[str], dict[str, Backend]]):
        self.args = args
        self.make_backends = make_backends
        self.game: WebGame | None = None
        self.lock = threading.Lock()
        self.sure = False  # 局还没完时，要说两次「新游戏」才算数

    def new(self, seed: int | None = None, mask: str | None = None) -> dict[str, Any]:
        with self.lock:
            if self.game:
                self.game.stop()
            self.sure = False
            a = self.args
            seed = a.seed if seed is None else seed
            mask = mask if mask in MASKS else a.mask
            cfg = RunConfig(seed=seed, mask=mask, pack=a.pack, backend=a.backend, player="web",
                            case=getattr(a, "case", "") or "", grounded=True)
            out = Path(a.out) / f"{time.strftime('%Y%m%d-%H%M%S')}-{mask}-s{seed}"
            self.game = WebGame(cfg, out, self.make_backends(a.backend), ticks=a.ticks,
                                director=not a.no_director)
            out_lines = self.game.start()
            return {"out": out_lines, "ctx": self.game.context()}

    # ---------------------------------------------------------- 接着玩
    def unfinished(self) -> dict[str, Any] | None:
        """最近一局没玩完的。服务停过、关过，都能从记录里接上。"""
        for d in sorted((x for x in Path(self.args.out).glob("*/journal.jsonl")), key=lambda p: p.stat().st_mtime, reverse=True)[:1]:
            try:
                cfg, entries = load_run(d.parent)
                last = max((e["tick"] for e in entries if e["k"] == "tick"), default=0)
                world = d.parent / "world.json"
                over = world.exists() and bool((json.loads(world.read_text(encoding="utf-8")).get("case") or {}).get("ending"))
            except (OSError, ValueError, StopIteration, KeyError):
                return None
            if cfg.player == "web" and cfg.grounded and last and not over:
                now = last + 1
                return {"dir": d.parent.name, "day": now // 24 + 1, "hour": now % 24}
        return None

    def resume(self) -> dict[str, Any]:
        found = self.unfinished()
        if found is None:
            return {"error": "没有能接着玩的局。"}
        with self.lock:
            a, src = self.args, Path(self.args.out) / found["dir"]
            cfg, entries = load_run(src)
            out = Path(a.out) / f"{time.strftime('%Y%m%d-%H%M%S')}-again-{cfg.mask}-s{cfg.seed}"
            g = WebGame(cfg, out, self.make_backends(a.backend), ticks=a.ticks, director=not a.no_director, replay=ReplaySource(entries))
            old = src / "purse.txt"
            if old.exists():  # 花费上限按整局算，接着玩不重新起算
                self.purse(g, float(old.read_text(encoding="utf-8")))
            g.start()
            if g.over or g.session.divergences:  # 接不上：旧局原样留着
                g.stop()
                shutil.rmtree(out, ignore_errors=True)
                return {"error": "这局的记录和现在的版本对不上，接不起来。原来的记录没有动。"}
            if self.game:
                self.game.stop()
            self.game = g
            return self.state()

    @staticmethod
    def purse(g: WebGame, spent: float = 0.0) -> None:
        """记下这局已经花了多少；spent 是接过来的旧账。"""
        b: Any = g.session.loki.brain.backends.get("T1")
        if hasattr(b, "cost"):
            b.cost += spent
            (g.out_dir / "purse.txt").write_text(f"{b.cost:.4f}", encoding="utf-8")

    def command(self, line: str, said: str = "", clue: str = "", act: str = "") -> dict[str, Any]:
        stripped = line.strip()
        parts = stripped.split()
        live = self.game is not None and not self.game.over
        talking = live and self.game.waiting.get("mode") == "talk"  # type: ignore[union-attr]
        new = bool(parts) and (parts[0].startswith("新游戏") or parts[0] == "new") and not talking and act != "flag"
        if new and live and self.game.session.ticks_done > 0 and not self.sure:  # type: ignore[union-attr]
            self.sure = True
            self.game.emit("sys", "这局还没完。再说一次「新游戏」，就收起这局开新的。")  # type: ignore[union-attr]
            return {"out": self.game.flush(), "ctx": self.game.context()}  # type: ignore[union-attr]
        self.sure = False
        if new or self.game is None:
            seed = next((int(p) for p in parts[1:] if p.isdigit()), None)
            mask = next((p for p in parts[1:] if p in MASKS), None)
            return self.new(seed, mask)
        out = self.game.command(line, said, clue, act)
        self.purse(self.game)
        return out

    def state(self) -> dict[str, Any]:
        if self.game is None:
            return {"out": [], "ctx": None, "resume": self.unfinished()}
        g = self.game  # 导演视角关着时，后台记录不能发给页面：里面有真相
        return {"out": [o for o in g.transcript if g.director or o["k"] != "loki"][-600:], "ctx": g.context()}


def make_handler(host: GameHost):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:  # 安静点
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: Any, code: int = 200) -> None:
            self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._json(host.state())
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(n) or b"{}")
            except json.JSONDecodeError:
                self._json({"error": "bad json"}, 400)
                return
            try:
                if self.path == "/api/cmd":
                    self._json(host.command(str(body.get("line", "")), str(body.get("said") or ""), str(body.get("clue") or ""), str(body.get("act") or "")))
                elif self.path == "/api/resume":
                    self._json(host.resume())
                elif self.path == "/api/new":
                    self._json(host.new(body.get("seed"), body.get("mask")))
                else:
                    self._send(404, b"not found", "text/plain")
            except Exception as e:  # pragma: no cover
                self._json({"out": [{"k": "err", "t": f"服务器出错：{e}"}], "ctx": None}, 500)

    return Handler


def serve(args: argparse.Namespace, make_backends: Callable[[str], dict[str, Backend]]) -> None:
    host = GameHost(args, make_backends)
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(host))
    print(f"雾港已开张：http://127.0.0.1:{args.port}  （后端 {args.backend}，Ctrl-C 关闭）")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if host.game:
            host.game.stop()
        httpd.server_close()
