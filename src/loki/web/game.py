"""网页版的一局游戏：后台线程跑 Session，玩家输入从 HTTP 请求进来。

Simulation 是"拉"模型：每个 tick 调 policy.choose(world) 要玩家的行动。
WebPlayer.choose 在这里阻塞，等前端发来命令；命令处理完、循环再次停在 choose（或倒地的饶恕/杀死）时，
把这期间产生的输出一次性返回给前端。
观察、地图、状态这类不花时间的命令不进循环，直接读世界（此时游戏线程正停在 choose，读是安全的）。
"""

from __future__ import annotations

import json
import queue
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from loki.backends.base import Backend
from loki.core.journal import ReplaySource
from loki.core.masks import MASKS
from loki.host.render import render
from loki.host.session import RunConfig, Session
from loki.host.world import NPC, World
from loki.web.art import FACES, LETTER, ORDER, scene, town_map

# 命令别名：长的放前面，方便"去酒馆"这种不带空格的写法做前缀匹配
ALIASES: dict[str, list[str]] = {
    "look": ["观察", "看看", "环顾", "look", "看", "l"],
    "map": ["地图", "map", "m"],
    "go": ["前往", "去", "走", "go", "g"],
    "talk": ["交谈", "聊天", "talk", "谈", "聊", "t"],
    "help": ["帮忙", "帮", "aid"],
    "give": ["给钱", "give", "给"],
    "steal": ["偷窃", "steal", "偷"],
    "fight": ["攻击", "fight", "打"],
    "investigate": ["调查", "搜查", "search", "investigate", "搜", "s"],
    "rest": ["休息", "rest", "歇"],
    "sleep": ["睡觉", "sleep", "睡"],
    "wait": ["等待", "wait", "等", "z"],
    "status": ["状态", "status", "st"],
    "inv": ["背包", "物品", "inv", "i"],
    "who": ["人物", "who", "谁"],
    "notes": ["笔记", "记录", "notes", "j"],
    "examine": ["检查", "查看", "勘查", "examine", "x"],
    "ask": ["询问", "打听", "问", "ask"],
    "show": ["出示", "展示", "show"],
    "clues": ["线索本", "线索", "推理", "clues"],
    "hint": ["提示", "下一步", "hint"],
    "accuse": ["指认", "指控", "accuse"],
    "flag": ["不对", "标记", "flag"],
    "director": ["导演", "director"],
    "menu": ["帮助", "help", "?", "？", "h"],
    "clear": ["清屏", "clear", "cls"],
}
TIMED = {"go", "talk", "help", "give", "steal", "fight", "investigate", "rest", "sleep", "wait"}
NEEDS_NPC = {"talk", "help", "give", "steal", "fight"}
VERB_OF = {"go": "move"}

GUIDE = """\
画里带下划线的都能点：东西是查，人是谈。
谈话：直接打字；点一句对方说过的话是追问；再点一条线索是对质。一次谈话算一小时，最多说五句。
除了看提示、经过和线索，每做一件事过一小时。第 4 天 18:00 开船，之前要指认。

喜欢打字的话，底下那行也能用：
  去酒馆    谈 米拉    检查 门闩    搜 油桶（翻找别人提到的东西）
  帮 皮普    给 皮普（5 枚铜币）    偷 鲁克    打 鲁克
  等 3（等三小时）    睡    提示    地图    状态    新游戏"""

MENU = """\
不花时间
  观察 / look / l          看看这里有什么（字符画）
  地图 / map / m           全城地图，标出每个人在哪
  状态 / st   背包 / i   人物 / who   笔记 / j（听到的话、找到的东西）
花 1 小时
  去 <地点>    例：去酒馆、去 3、go tavern
  谈 <人>      帮 <人>    给 <人>（5 枚铜币）   偷 <人>    打 <人>
  搜 / 调查    休息    睡（在酒馆楼上过夜）    等 [小时数]
命案（灯塔密室）
  检查 <东西>   勘查现场：门闩、尸体、楼梯、灯、窗、塔下（花 1 小时）
  问 <人> <话题>   例：问 皮普 昨夜、问海尔格撞门、问 奥尔莎 二十年前（花 1 小时）
  出示 <物品> <人>   把证物拿给某人看，例：出示 1 鲁克（花 1 小时）
  线索       线索本：已经查到的东西、嫌疑人、可能的手法（不花时间）
  提示       不知道下一步做什么时用（不花时间）
  搜 <东西>  翻找不在勘查清单里的东西，比如别人提到的油桶（花 1 小时）
  同一处再检查不花时间，只回显上次看到的
  指认 <人> <手法>   例：指认 维克丝 1、指认 无人 4。只有一次机会，需要确认。
其他
  不对 <原因>  哪句话别扭就记下来，连同前面几行一起存，不花时间。例：不对 她刚说没见过
  导演 开/关   显示或隐藏 Loki 的导演视角      清屏
提示：人可以用名字、字母或 id；这里只有一个人时可以省略。Tab 补全，↑↓ 翻历史。"""

DANGER = {"attacked", "ambush", "fight", "wounded", "player_down", "kill", "caught_stealing", "theft"}
SPEECH = {"npc_line", "rumor_heard", "testimony"}
# 大事：单独占住画面，等玩家看完
MOMENT = {"clue", "discover", "attacked", "ambush", "player_down", "kill", "spare", "theft", "visitor", "lighthouse_lit",
          "secret_surfaced", "body_found", "door_broken", "caught_stealing", "wounded", "talk_over"}


def moment(w: World, e: Any, line: str) -> dict[str, Any]:
    """这件事值不值得占住画面。返回前端排版要的几样东西；小事返回空。"""
    if e.type in SPEECH:
        text = str(e.data.get("line") or e.data.get("rumor") or "")
        if text.startswith("（") or text.startswith(w.name_of(e.actor)):  # 神情、动作，不是台词
            stock = e.data.get("probe") and not e.data.get("refused")
            return {} if stock else {"big": 1, "text": text.strip("（）")}
        tone = str(e.data.get("tone") or ("压低声音" if e.type == "rumor_heard" else ""))
        return {"big": 1, "who": w.name_of(e.actor), "npc": e.actor, "tone": tone, "say": text}
    return {"big": 1, "text": line} if e.type in MOMENT else {}


def attitude_word(v: float) -> str:
    if v > 0.5:
        return "亲近"
    if v > 0.15:
        return "友善"
    if v > -0.15:
        return "中立"
    if v > -0.5:
        return "冷淡"
    return "敌意"


class WebPlayer:
    def __init__(self, game: "WebGame"):
        self.game = game

    def choose(self, w: World) -> tuple[str, str | None]:
        return self.game.await_input({"mode": "action"})

    def converse(self, w: World, npc: NPC, left: int) -> dict[str, Any] | None:
        x = self.game.await_input({"mode": "talk", "npc": npc.id, "name": npc.name, "left": left})
        return None if x.get("end") else x

    def spare_or_kill(self, w: World, npc: NPC) -> str:
        return self.game.await_input({"mode": "spare", "npc": npc.id, "name": npc.name})


class WebGame:
    def __init__(self, cfg: RunConfig, out_dir: Path, backends: dict[str, Backend], ticks: int = 168,
                 director: bool = True, replay: ReplaySource | None = None):
        self.cfg = cfg
        self.out_dir = out_dir
        self.ticks = ticks
        self.director = director
        self.session = Session(cfg, out_dir, backends=backends, player=WebPlayer(self), replay=replay)
        self.session.on_events = self._render_tick
        self.w = self.session.world
        self.inbox: "queue.Queue[Any]" = queue.Queue()
        self.ready = threading.Event()
        self.lock = threading.Lock()
        self.waiting: dict[str, Any] = {}
        self.out: list[dict[str, Any]] = []  # 这次命令期间新产生的输出
        self.transcript: list[dict[str, Any]] = []  # 整局输出（刷新页面后恢复）
        self.notes: list[str] = []
        self.story: list[str] = []
        self.last_day = 0
        self.over = False
        self.capped = False
        self.count = 0  # 输出的编号：页面靠它记住你看到哪了
        self.pending_accuse: str | None = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    # ------------------------------------------------------------ 游戏线程
    def start(self) -> list[dict[str, str]]:
        m = MASKS[self.cfg.mask]
        self.emit("sys", f"雾港 · 面具 {m.title} · 后端 {self.cfg.backend} · 种子 {self.cfg.seed}")
        self.emit("sys", f"记录目录 {self.out_dir}")
        if self.w.case is not None:
            from loki.host.case import load_case
            d = load_case(self.w.case.id)
            self.emit("day", f"—— {d.title} ——")
            for line in d.intro:
                self.emit("ev", line, big=1, text=line)
            self.emit("sys", f"问题：{d.question}  开船之前（第 4 天 18:00）要给出答案。")
            self.emit("sys", "画里带下划线的都能点：查东西，找人谈。谈话时可以追问说过的话，拿线索对质，也可以直接打字。" if self.cfg.grounded else "怎么玩：先点底部「勘查」一行把现场查一遍，再找人问话（点人名展开）。"
                             "卡住了点「提示」，随时用「线索本」复盘，想清楚了「指认」。")
        else:
            self.emit("sys", "你乘早潮的船来到雾港。输入「帮助」查看命令，「观察」看看四周。")
        self.thread.start()
        self.ready.wait()
        self.emit_scene()
        return self.flush()

    def _run(self) -> None:
        try:
            for _ in range(self.ticks):
                events, rec = self.session.step()
                self._render_tick(events, rec)
                if self.session.over:
                    break
            if self.session.over:
                self._ending()
            else:
                self.emit("sys", "—— 一周过去了。这局结束（输入「新游戏」再来一局）。——")
        except KeyboardInterrupt:
            pass
        except Exception as e:  # pragma: no cover
            self.emit("err", f"游戏线程出错：{e}")
            traceback.print_exc()
        finally:
            self.over = True
            try:
                self.session.finish()
                (self.out_dir / "story.txt").write_text("\n".join(self.story), encoding="utf-8")
            finally:
                self.ready.set()

    def _ending(self) -> None:
        from loki.host.case import Case
        w = self.w
        c = Case(w.case)
        names = {k: n.name for k, n in w.npcs.items()}
        title, text = c.ending_text(w.case.ending, names)
        self.emit("ending", f"【{title}】\n\n{text}", big=1, who=title, text=text)
        legends = [lg.text for lg in self.session.loki.memory.legends if lg.tick >= w.tick - 1]
        if legends:
            self.emit("menu", "多年以后，雾港的人这样讲这件事：\n" + "\n".join(f"  · {t}" for t in legends))
        loose = self.session.epilogue()
        if loose:
            self.emit("menu", "还有些事，到这里交代清楚：\n" + "\n".join(f"  · {t}" for t in loose))
        steer = w.case.steered
        if not self.director:
            return
        self.emit("sys", f"（幕后：开局倾向按种子定为一个解；Loki 改过 {len(steer)} 次倾向"
                         + (f"：{'、'.join(steer)}" if steer else "") + "。输入「新游戏」再来一局。）")

    def await_input(self, waiting: dict[str, Any]) -> Any:
        self.waiting = waiting
        if waiting["mode"] == "spare":
            self.emit("ask", f"{waiting['name']}倒在地上，动弹不得。", big=1, text=f"{waiting['name']}倒在地上，动弹不得。")
        self.ready.set()
        value = self.inbox.get()
        if value is None:
            raise KeyboardInterrupt
        return value

    def _render_tick(self, events, rec) -> None:
        w = self.w
        if w.day != self.last_day:
            self.last_day = w.day
            self.emit("day", f"—— 第 {w.day} 天 ——")
        for e in events:
            line = render(w, e)
            if not line:
                continue
            kind = ("whisper" if e.type == "whisper" else "say" if e.type in SPEECH
                    else "danger" if e.type in DANGER else "good" if e.type == "discover"
                    else "clue" if e.type in ("clue", "body_found") else "ev")
            text = f"[{w.hour:02d}:00] {line}"
            self.emit(kind, text, **moment(w, e, line))
            self.story.append(text)
            if kind in ("whisper", "say", "good", "clue"):
                self.notes.append(f"第{w.day}天 {w.hour:02d}:00 · {w.locations[w.player.location].name}  {line}")
        if rec and "花费上限" in rec.get("backend", "") and not self.capped:
            self.capped = True
            self.emit("sys", "（这局的模型花费到上限了，后面由简单的假模型接着演。）")
        if rec and (rec["tier"] != "T0" or (rec.get("decision") or {}).get("beats")):
            from loki.cli import show_wake
            self.emit("loki", "\n".join(show_wake(rec, color=False)).strip("\n"))

    # ------------------------------------------------------------ 输出
    def emit(self, kind: str, t: str, **more: Any) -> None:
        self.count += 1
        item = {"k": kind, "t": t, "n": self.count, **more}
        self.out.append(item)
        if kind != "art" or len(self.transcript) < 2000:
            self.transcript.append(item)

    def flush(self) -> list[dict[str, str]]:
        out, self.out = self.out, []
        if not self.director:
            out = [o for o in out if o["k"] != "loki"]
        return out

    def emit_scene(self) -> None:
        w = self.w
        here = w.locations[w.player.location]
        art, legend = scene(w)
        self.emit("title", f"{here.name} —— {here.desc}")
        self.emit("art", art)
        self.emit("legend", "   ".join(legend))
        if w.case is not None:
            from loki.host.case import load_case
            d = load_case(w.case.id)
            spots = [("✓" if k in w.case.resolved else "·") + t.name for k, t in d.examine.items() if t.location == here.id]
            if spots:
                self.emit("legend", "可勘查：" + "  ".join(spots) + "    别的东西可以「搜 <东西>」翻找")

    # ------------------------------------------------------------ 前端上下文
    def context(self) -> dict[str, Any]:
        w, pl = self.w, self.w.player
        people = [{"id": n.id, "name": n.name, "letter": LETTER.get(n.id, "?"), "role": n.role,
                   "att": attitude_word(n.attitude("player"))}
                  for n in sorted(w.npcs_at(pl.location), key=lambda n: n.id)]
        art, legend = scene(w)
        exits = [{"id": k, "name": w.locations[k].name, "n": ORDER.index(k) + 1, "who": [n.name for n in sorted(w.npcs_at(k), key=lambda n: n.id)]}
                 for k in ORDER if k != pl.location]
        return {
            "gid": self.out_dir.name, "day": w.day, "hour": w.hour, "weather": w.weather, "season": w.season,
            "here": {"id": pl.location, "name": w.locations[pl.location].name},
            "hp": round(pl.hp, 2), "gold": pl.gold, "people": people, "exits": exits,
            "mode": "over" if self.over else self.waiting.get("mode", "action"),
            "spare": self.waiting.get("name") if self.waiting.get("mode") == "spare" else None,
            "director": self.director, "ticks_left": self.ticks - self.session.ticks_done,
            "words": self._words(),
            "inventory": [{"n": i + 1, "id": it, "desc": w.items[it].desc}
                          for i, it in enumerate(pl.inventory) if it in w.items],
            "scene": {"art": art, "desc": w.locations[pl.location].desc, "items": [x[2:] for x in legend if x.startswith("* ")]},
            "talk": self._talk_ctx(),
            "case": self._case_ctx(),
            "confirm": self.pending_accuse is not None,
        }

    def _talk_ctx(self) -> dict[str, Any] | None:
        if self.waiting.get("mode") != "talk":
            return None
        n = self.w.npcs[self.waiting["npc"]]
        return {"npc": n.id, "name": n.name, "role": n.role, "att": attitude_word(n.attitude("player")), "left": self.waiting["left"],
                "face": FACES.get(n.id, "  ___\n(  - - )\n \\ _ /\n  /|\\")}

    def _statements(self) -> dict[str, list[dict[str, str]]]:
        """玩家亲耳听到每个人说过的话。追问和对质都从这里选。"""
        out: dict[str, list[dict[str, str]]] = {}
        for e in self.session.loki.memory.chronicle:
            m = moment(self.w, e, "") if e.type in SPEECH and "player" in e.witnesses else {}
            if m.get("say") and all(m["say"] != x["text"] for x in out.get(e.actor or "", [])):
                out.setdefault(e.actor or "", []).append({"id": e.id, "text": m["say"], "when": f"第 {e.tick // 24 + 1} 天 {e.tick % 24:02d}:00"})
        return out

    def _found(self, c: Any) -> list[dict[str, str]]:
        """手里的线索：勘查到的、别人作证的、捡到的东西。"""
        obs, back = c.d.all_obs(), {v: k for k, v in self.w.case.resolved.items()}
        out = []
        for i in self.w.case.revealed:
            t = c.d.examine.get(back.get(i, ""))
            if t is not None:
                out.append({"id": i, "name": t.name, "text": obs[i].text})
        inv = [{"id": it, "name": "身上", "text": self.w.items[it].desc} for it in self.w.player.inventory if it in self.w.items]
        return out + inv

    def _case_ctx(self) -> dict[str, Any] | None:
        w = self.w
        if w.case is None:
            return None
        from loki.host.case import Case
        c = Case(w.case)
        return {
            "title": c.d.title, "question": c.d.question, "doubts": c.doubts(), "statements": self._statements(),
            "found": self._found(c),
            "hours_left": max(0, c.d.deadline_tick - w.tick),
            "clues": len(w.case.revealed),
            "targets": [{"key": k, "name": t.name, "done": k in w.case.resolved}
                        for k, t in c.d.examine.items() if t.location == w.player.location],
            "suspects": [{"id": k, "name": w.npcs[k].name} for k in c.d.suspects],
            "methods": [{"n": i + 1, "id": k, "name": m.name} for i, (k, m) in enumerate(c.d.methods.items())],
        }

    def _words(self) -> list[str]:
        w = self.w
        words = [a for al in ALIASES.values() for a in al if len(a) > 1]
        words += [loc.name for loc in w.locations.values()]
        words += [n.name for n in w.npcs.values() if n.alive]
        if w.case is not None:
            from loki.host.case import load_case
            d = load_case(w.case.id)
            words += [t.name for t in d.examine.values()] + ["昨夜", "撞门", "二十年前", "灰须"]
        return sorted(set(words), key=len)

    # ------------------------------------------------------------ 命令
    def command(self, line: str, said: str = "", clue: str = "", act: str = "") -> dict[str, Any]:
        with self.lock:
            line = line.strip()
            talking = self.waiting.get("mode") == "talk"
            if act == "flag":
                self._flag(line)
            elif line and not talking and self._parse(line)[0] == "flag":  # 谈话里说“不对”是在说话，不是命令
                self._flag(self._parse(line)[1])
            elif self.over:
                self.emit("sys", "这局已经结束。输入「新游戏」再来一局。")
            elif self.waiting.get("mode") == "talk":
                self._converse(line, said, clue, act == "end")
            elif not line:
                pass
            elif self.waiting.get("mode") == "spare":
                self._spare(line)
            else:
                self._dispatch(line)
            return {"out": self.flush(), "ctx": self.context()}

    def _converse(self, line: str, said: str, clue: str, end: bool = False) -> None:
        """谈话里的一句：说话、追问、摆线索、对质。编号由前端给，内容以服务器这边的为准。"""
        npc = self.waiting["npc"]
        if end or line in ("离开", "再见", "走了", "不聊了"):
            self._advance({"end": True})
            return
        a = next((x["text"] for x in self._statements().get(npc, []) if x["id"] == said), "")
        b = next((x for x in self._found(self._case()) if x["id"] == clue), None) if self.w.case else None
        if not (line or a or b):
            self.emit("err", "先说点什么，或者选一句话、一条线索。")
            return
        self._advance({"text": line[:200], "said": a, "clue": b["text"] if b else "", "item": clue if b and b["name"] == "身上" else ""})

    def _flag(self, why: str) -> None:
        """玩家觉得哪里说不通：记下原因和前面几行，留着回头看。"""
        near = [o["t"] for o in self.transcript if o["k"] not in ("art", "legend", "loki", "cmd", "title", "sys")][-8:]
        with open(self.out_dir / "flags.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"tick": self.w.tick, "why": why, "near": near}, ensure_ascii=False) + "\n")
        self.emit("sys", "记下了。")

    def _parse(self, line: str) -> tuple[str | None, str]:
        parts = line.split(maxsplit=1)
        head, rest = parts[0], (parts[1] if len(parts) > 1 else "")
        low = head.lower()
        for cmd, al in ALIASES.items():
            if low in [a.lower() for a in al]:
                return cmd, rest.strip()
        # 不带空格：「去酒馆」「谈米拉」——按最长中文别名前缀匹配
        best = None
        for cmd, al in ALIASES.items():
            for a in al:
                if not a.isascii() and line.startswith(a) and (best is None or len(a) > len(best[1])):
                    best = (cmd, a)
        if best:
            return best[0], line[len(best[1]):].strip()
        return None, line

    def _spare(self, line: str) -> None:
        low = line.lower()
        if low.startswith(("饶", "s", "放")):
            choice = "spare"
        elif low.startswith(("杀", "k")):
            choice = "kill"
        else:
            self.emit("ask", f"{self.waiting['name']}还倒在地上。饶 还是 杀？")
            return
        self.emit("cmd", line)
        self._advance(choice)

    def _dispatch(self, line: str) -> None:
        if self.pending_accuse is not None:
            pend, self.pending_accuse = self.pending_accuse, None
            self.emit("cmd", line)
            if line.strip() in ("是", "确定", "确认", "y", "yes"):
                self._act(("accuse", pend))
            else:
                self.emit("sys", "（指认取消了。）")
            return
        cmd, arg = self._parse(line)
        self.emit("cmd", line)
        w = self.w
        if cmd in ("look", "investigate") and arg and w.case is not None:
            cmd = "examine"  # 「看门闩」「调查 尸体」都当勘查
        if cmd is None:
            self.emit("err", f"听不懂「{line}」。输入「帮助」查看命令。")
            return
        if cmd == "help" and not arg and len(w.npcs_at(w.player.location)) != 1:
            cmd = "menu"
        if cmd == "menu":
            self.emit("menu", GUIDE if self.cfg.grounded and self.w.case else MENU)
        elif cmd == "clear":
            self.emit("clear", "")
        elif cmd == "look":
            self.emit_scene()
        elif cmd == "map":
            self.emit("map" if self.cfg.grounded else "art", town_map(w))
            self.emit("legend", "   ".join(f"{v} {w.npcs[k].name}" for k, v in LETTER.items() if w.npcs[k].alive)
                      + "   @ 你")
        elif cmd == "status":
            self._status()
        elif cmd == "inv":
            items = [w.items[i].desc for i in w.player.inventory if i in w.items]
            self.emit("ev", f"金币 {w.player.gold}。" + ("身上带着：" + "；".join(items) if items else "身上没有别的东西。"))
        elif cmd == "who":
            self._who()
        elif cmd == "notes":
            self.emit("menu", "\n".join(self.notes[-30:]) if self.notes else "还没有记下什么。")
        elif cmd in ("examine", "ask", "show", "clues", "accuse", "hint"):
            if w.case is None:
                self.emit("err", "这一局没有命案。")
            else:
                getattr(self, f"_case_{cmd}")(arg)
        elif cmd == "director":
            self.director = not arg.startswith(("关", "off", "0")) if arg else not self.director
            self.emit("sys", f"导演视角已{'打开' if self.director else '关闭'}。")
        elif cmd == "go":
            loc = self._find_location(arg)
            if loc is None:
                return
            if loc == w.player.location:
                self.emit("err", "你已经在这里了。")
                return
            self._act(("move", loc))
        elif cmd in NEEDS_NPC:
            npc = self._find_npc(arg, cmd)
            if npc is None:
                return
            if cmd == "give" and w.player.gold < 5:
                self.emit("err", "你身上不到 5 枚铜币。")
                return
            self._act(("meet" if cmd == "talk" and self.cfg.grounded else cmd, npc))
        elif cmd == "wait":
            n = int(arg) if arg.isdigit() else 1
            self._wait(max(1, min(n, 12)))
        else:  # investigate / rest / sleep
            if cmd == "sleep" and self.cfg.grounded and (w.hour >= 20 or w.hour < 5):
                self._sleep()
                return
            if cmd == "sleep" and w.player.location != "tavern":
                self.emit("sys", "（只有酒馆楼上有床。在这里也能和衣躺一会儿。）")
            self._act((cmd, None))

    def _act(self, action: tuple[str, str | None]) -> None:
        before = (self.w.player.location, self.w.day)
        self._advance(action)
        if not self.over and self.waiting.get("mode") == "action":
            moved = self.w.player.location != before[0]
            if moved:
                self.emit_scene()

    def _wait(self, hours: int) -> None:
        start_loc = self.w.player.location
        for i in range(hours):
            n0 = len(self.out)
            self._advance(("wait", None))
            new = self.out[n0:]
            interesting = any(o["k"] in ("danger", "say", "whisper", "ask", "good") for o in new)
            if self.over or self.waiting.get("mode") != "action" or (interesting and i < hours - 1):
                if interesting and i < hours - 1:
                    self.emit("sys", f"（有事发生，停止等待。已等 {i + 1} 小时。）")
                break
        if self.w.player.location != start_loc:
            self.emit_scene()

    def _sleep(self) -> None:
        """一觉睡到天亮；中途出了事就醒。"""
        for _ in range(12):
            n0 = len(self.out)
            self._advance(("sleep", None))
            woke = any(o.get("big") for o in self.out[n0:])
            if self.over or self.waiting.get("mode") != "action" or woke or self.w.hour == 6:
                break
        if not self.over and self.waiting.get("mode") == "action":
            self.emit("ev", "天亮了。" if self.w.hour == 6 else "你被惊醒了。")

    def _advance(self, value: Any) -> None:
        self.ready.clear()
        self.waiting = {}
        self.inbox.put(value)
        t0 = time.time()
        self.ready.wait()
        if time.time() - t0 > 30:
            self.emit("sys", f"（Loki 想了 {time.time() - t0:.0f} 秒）")

    # ------------------------------------------------------------ 查询
    def _status(self) -> None:
        w, pl = self.w, self.w.player
        bar = "█" * round(pl.hp * 10) + "░" * (10 - round(pl.hp * 10))
        weather = {"fog": "雾", "rain": "雨", "storm": "风暴", "clear": "晴"}.get(w.weather, w.weather)
        self.emit("menu", (f"第 {w.day} 天 {w.hour:02d}:00 · {w.season} · 天气 {weather}\n"
                           f"位置：{w.locations[pl.location].name}\n"
                           f"生命：{bar} {pl.hp:.2f}\n金币：{pl.gold}\n"
                           f"这局还剩 {self.ticks - self.session.ticks_done} 小时"))

    def _who(self) -> None:
        w = self.w
        here = w.npcs_at(w.player.location)
        if not here:
            self.emit("ev", "这里没有别人。")
            return
        rows = []
        for n in sorted(here, key=lambda n: n.id):
            hurt = "，带着伤" if n.hp < 0.6 else ""
            rows.append(f"{LETTER.get(n.id, '?')}  {n.name}（{n.role}）  对你：{attitude_word(n.attitude('player'))}{hurt}")
        self.emit("menu", "\n".join(rows))

    def _find_location(self, arg: str) -> str | None:
        w = self.w
        if not arg:
            self.emit("err", "去哪儿？" + "、".join(f"{i + 1} {w.locations[k].name}" for i, k in enumerate(ORDER)))
            return None
        if arg.isdigit() and 1 <= int(arg) <= len(ORDER):
            return ORDER[int(arg) - 1]
        a = arg.lower()
        for k, loc in w.locations.items():
            if a == k or arg == loc.name:
                return k
        hits = [k for k, loc in w.locations.items() if arg in loc.name or loc.name in arg or k.startswith(a)]
        if len(hits) == 1:
            return hits[0]
        self.emit("err", f"没有叫「{arg}」的地方。输入「地图」看看。")
        return None

    def _find_npc(self, arg: str, cmd: str) -> str | None:
        w = self.w
        here = sorted(w.npcs_at(w.player.location), key=lambda n: n.id)
        if not here:
            self.emit("err", "这里没有别人。")
            return None
        if not arg:
            if len(here) == 1:
                return here[0].id
            self.emit("err", "对谁？这里有：" + "、".join(f"{n.name}({LETTER.get(n.id)})" for n in here))
            return None
        a = arg.lower()
        for n in here:
            if a in (n.id, LETTER.get(n.id, "").lower()) or arg == n.name or arg in n.name:
                return n.id
        elsewhere = [n for n in w.npcs.values() if n.alive and (arg in n.name or a == n.id)]
        if elsewhere:
            self.emit("err", f"{elsewhere[0].name}不在这里。")
        else:
            self.emit("err", f"这里没有「{arg}」。")
        return None

    # ------------------------------------------------------------ 命案命令
    def _case(self):
        from loki.host.case import Case
        return Case(self.w.case)

    def _case_examine(self, arg: str) -> None:
        c, w = self._case(), self.w
        here = {k: t for k, t in c.d.examine.items() if t.location == w.player.location}
        if not here:
            self.emit("err", f"这里没什么要勘查的。命案现场在{w.locations[c.d.scene].name}。")
            return
        if not arg:
            self.emit("err", "检查什么？这里可以查：" + "、".join(t.name for t in here.values()))
            return
        for k, t in here.items():
            if arg == k or arg == t.name or any(a in arg for a in t.aliases):
                if k in w.case.resolved:  # 查过了：直接回显，不花时间
                    obs = c.d.all_obs()[w.case.resolved[k]]
                    self.emit("clue", f"（你又看了一遍{t.name}，没有新发现）{obs.text}", big=1, text=obs.text, again=1)
                    return
                self._act(("examine", k))
                return
        # 不是固定的勘查点（比如 NPC 提到的「油桶」）：在附近翻找，可能翻出 Loki 藏的东西
        self.emit("sys", f"（「{arg}」不是固定的勘查点。你在附近仔细翻找……）")
        self._act(("investigate", arg))

    def _split_npc(self, text: str) -> tuple[str | None, str]:
        """从「海尔格 昨夜」「海尔格昨夜」「h 昨夜」里拆出在场的人和剩下的话。"""
        w = self.w
        here = sorted(w.npcs_at(w.player.location), key=lambda n: n.id)
        text = text.strip()
        for n in here:
            if text.startswith(n.name):
                return n.id, text[len(n.name):].strip()
        head, _, rest = text.partition(" ")
        for n in here:
            if head.lower() in (n.id, LETTER.get(n.id, "").lower()):
                return n.id, rest.strip()
        return None, text

    def _case_ask(self, arg: str) -> None:
        w = self.w
        npc, topic = self._split_npc(arg)
        here = w.npcs_at(w.player.location)
        if npc is None and len(here) == 1 and arg:
            npc, topic = here[0].id, arg
        if npc is None:
            self.emit("err", "问谁？这里有：" + ("、".join(n.name for n in here) or "没有别人"))
            return
        topic = topic.removeprefix("关于").removeprefix("：").strip()
        if not topic:
            self.emit("err", f"问{w.npcs[npc].name}什么？比如：昨夜、撞门、二十年前、灰须，或者随便问。")
            return
        self._act(("ask", f"{npc}|{topic}"))

    def _case_show(self, arg: str) -> None:
        w = self.w
        inv = [it for it in w.player.inventory if it in w.items]
        if not inv:
            self.emit("err", "你身上没有可以出示的东西。")
            return
        tokens = arg.replace("给", " ").split()
        npc = None
        rest: list[str] = []
        for tok in tokens:
            n_id, left = self._split_npc(tok)
            if n_id and not left and npc is None:
                npc = n_id
            else:
                rest.append(tok)
        if npc is None and len(w.npcs_at(w.player.location)) == 1:
            npc = w.npcs_at(w.player.location)[0].id
        item = None
        key = " ".join(rest)
        if key.isdigit() and 1 <= int(key) <= len(inv):
            item = inv[int(key) - 1]
        elif key:
            item = next((it for it in inv if key in w.items[it].desc), None)
        elif len(inv) == 1:
            item = inv[0]
        if npc is None or item is None:
            self.emit("err", "用法：出示 <物品编号或名字> <人>。你身上有："
                      + "；".join(f"{i + 1} {w.items[it].desc}" for i, it in enumerate(inv)))
            return
        self._act(("show", f"{item}|{npc}"))

    def _case_hint(self, arg: str) -> None:
        c, w = self._case(), self.w
        tips = []
        todo = [t.name for k, t in c.d.examine.items() if k not in w.case.resolved]
        if todo:
            tips.append(f"现场（{w.locations[c.d.scene].name}）还有没查的：{'、'.join(todo)}。")
        for i, t in enumerate(c.d.testimony):
            if f"t{i}" not in w.case.resolved and t.hint:
                tips.append(t.hint)
        owners = [w.items[it] for it in w.player.inventory if it in w.items and w.items[it].owner]
        for it in owners[:2]:
            tips.append(f"你身上有「{it.desc}」。拿给可能认得它的人看看（出示）。")
        alive = len(c.alive())
        tips.append(f"按你已经查到的东西，凶手和手法的组合还剩 {alive} 种可能。"
                    + ("可以考虑指认了。" if alive == 1 else "继续查，或者大胆猜。"))
        tips.append(f"离开船还有 {max(0, c.d.deadline_tick - w.tick)} 小时。")
        self.emit("menu", "提示：\n" + "\n".join(f"  · {t}" for t in tips))

    def _case_clues(self, arg: str) -> None:
        c, w = self._case(), self.w
        obs = c.d.all_obs()
        lines = [f"{c.d.title}", f"问题：{c.d.question}",
                 f"离开船还有 {max(0, c.d.deadline_tick - w.tick)} 小时。", "", "已查到："]
        lines += [f"  {i + 1}. {obs[o].text}" for i, o in enumerate(w.case.revealed)] or ["  （还没有）"]
        todo = [t.name for k, t in c.d.examine.items() if k not in w.case.resolved]
        if todo:
            lines.append(f"现场还没查：{'、'.join(todo)}")
        lines += ["", "嫌疑人：" + "、".join(w.npcs[k].name for k in c.d.suspects) + "（也可能「无人」）",
                  "可能的手法：" + "  ".join(f"{i + 1} {m.name}" for i, m in enumerate(c.d.methods.values())),
                  "想清楚了就：指认 <人> <手法编号>"]
        self.emit("menu", "\n".join(lines))

    def _case_accuse(self, arg: str) -> None:
        c, w = self._case(), self.w
        methods = list(c.d.methods.items())
        parts = arg.split()
        if len(parts) < 2:
            self.emit("err", "用法：指认 <人> <手法编号>。手法："
                      + "  ".join(f"{i + 1} {m.name}" for i, (_, m) in enumerate(methods)))
            return
        who, how = parts[0], " ".join(parts[1:])
        culprit = None
        if who in ("无人", "没有人", "没人", "意外", "自杀"):
            culprit = "none"
        else:
            for k in c.d.suspects:
                n = w.npcs[k]
                if who in (n.name, k, LETTER.get(k, "")) or who.lower() == LETTER.get(k, "").lower():
                    culprit = k
            if culprit is None:
                culprit = next((n.id for n in w.npcs.values() if who == n.name), None)
        method = None
        if how.isdigit() and 1 <= int(how) <= len(methods):
            method = methods[int(how) - 1][0]
        else:
            method = next((k for k, m in methods if how in m.name or m.name in how), None)
        if culprit is None or method is None:
            self.emit("err", f"没听懂「{arg}」。例：指认 维克丝 1、指认 无人 4")
            return
        name = "没有凶手" if culprit == "none" else w.npcs[culprit].name
        self.pending_accuse = f"{culprit}|{method}"
        self.emit("ask", f"你要当众指认：{name}，手法「{c.d.methods[method].name}」。只有一次机会。确定吗？（是 / 否）")

    def stop(self) -> None:
        if not self.over:
            self.inbox.put(None)
