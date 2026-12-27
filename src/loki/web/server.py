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
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from loki.backends.base import Backend
from loki.core.masks import MASKS
from loki.host.session import RunConfig
from loki.web.game import WebGame

STATIC = Path(__file__).parent / "static"


class GameHost:
    def __init__(self, args: argparse.Namespace, make_backends: Callable[[str], dict[str, Backend]]):
        self.args = args
        self.make_backends = make_backends
        self.game: WebGame | None = None
        self.lock = threading.Lock()

    def new(self, seed: int | None = None, mask: str | None = None) -> dict[str, Any]:
        with self.lock:
            if self.game:
                self.game.stop()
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

    def command(self, line: str, said: str = "", clue: str = "") -> dict[str, Any]:
        stripped = line.strip()
        if stripped.startswith(("新游戏", "new")) or self.game is None:
            parts = stripped.split()
            seed = next((int(p) for p in parts[1:] if p.isdigit()), None)
            mask = next((p for p in parts[1:] if p in MASKS), None)
            return self.new(seed, mask)
        return self.game.command(line, said, clue)

    def state(self) -> dict[str, Any]:
        if self.game is None:
            return {"out": [], "ctx": None}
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
                    self._json(host.command(str(body.get("line", "")), str(body.get("said") or ""), str(body.get("clue") or "")))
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
