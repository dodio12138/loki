"""命案引擎：「解法空间由设计者写好，Loki 在空间里选、收窄、演出」。

- 解法（solution）= 凶手 × 手法，形如 "vex/M1"。开局时是一组候选，不是一个答案。
- 每个勘查对象 / 证词有几种可能的观察（obs），各自声明与哪些解相容（fits）。
- 玩家勘查时，引擎选一条与「当前倾向（favorite）」相容、且最能收窄候选的观察揭示出来；
  揭示过的观察永久生效，与它矛盾的候选解就死了。
- 倾向开局按种子定（不接 Loki 也能玩、能破案）；Loki 可以用 steer_truth 在仍存活的候选里改倾向。
- 指认时，倾向即真相。校验保证：真相与所有已揭示的线索一致。
"""

from __future__ import annotations

import json
import random
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

CASES_DIR = Path(__file__).resolve().parent.parent / "packs" / "cases"


class ItemSpec(BaseModel):
    id: str
    desc: str
    owner: str = ""


class Obs(BaseModel):
    id: str
    text: str
    fits: list[dict[str, list[str]]]
    item: ItemSpec | None = None


class Target(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    location: str
    obs: list[Obs]


class Testimony(BaseModel):
    npc: str | list[str]
    topics: list[str]
    min_attitude: float = -1.0
    refuse: str = ""
    hint: str = ""
    obs: list[Obs]

    def npcs(self) -> list[str]:
        return [self.npc] if isinstance(self.npc, str) else self.npc


class Doubt(BaseModel):
    """看到某条线索以后自然会冒出来的问题。只写玩家自己也想得到的，不剧透。"""

    after: str  # 揭示了哪条观察以后出现
    ask: str
    until: list[str] = Field(default_factory=list)  # 再揭示其中任何一条，就算弄清了


class CaseBeat(BaseModel):
    at: int
    kind: str = "trigger"  # trigger / discovery / line
    tier: str = "T1"
    detail: str = ""
    npc: str = ""
    line: str = ""
    tone: str = ""


class Method(BaseModel):
    name: str
    truth: str


class CaseData(BaseModel):
    id: str
    title: str
    question: str
    intro: list[str]
    victim: str
    scene: str
    start_tick: int
    deadline_tick: int
    npc_setup: dict[str, dict[str, Any]] = Field(default_factory=dict)
    suspects: dict[str, str]
    methods: dict[str, Method]
    solutions: list[dict[str, str]]
    examine: dict[str, Target]
    testimony: list[Testimony]
    lines: dict[str, dict[str, str]] = Field(default_factory=dict)
    beats: list[CaseBeat]
    doubts: list[Doubt] = Field(default_factory=list)
    endings: dict[str, dict[str, str]]

    @property
    def solution_ids(self) -> list[str]:
        return [f"{s['culprit']}/{s['method']}" for s in self.solutions]

    def all_obs(self) -> dict[str, Obs]:
        out = {o.id: o for t in self.examine.values() for o in t.obs}
        out.update({o.id: o for t in self.testimony for o in t.obs})
        return out


class CaseState(BaseModel):
    """存在 World 里的案件进度（参与世界摘要，所以重放能核对）。"""

    id: str
    favorite: str
    revealed: list[str] = Field(default_factory=list)  # 已揭示的观察 id
    resolved: dict[str, str] = Field(default_factory=dict)  # 勘查/证词 key -> 揭示过的观察 id
    steered: list[str] = Field(default_factory=list)  # 倾向变化记录 "t{tick}:{sol}"
    accusation: dict[str, str] = Field(default_factory=dict)
    ending: str = ""


@lru_cache(maxsize=8)
def load_case(case_id: str) -> CaseData:
    return CaseData.model_validate(json.loads((CASES_DIR / f"{case_id}.json").read_text(encoding="utf-8")))


def split(sol: str) -> tuple[str, str]:
    culprit, method = sol.split("/")
    return culprit, method


def fits(sol: str, obs: Obs) -> bool:
    culprit, method = split(sol)
    for f in obs.fits:
        if ("culprit" not in f or culprit in f["culprit"]) and ("method" not in f or method in f["method"]):
            return True
    return False


class Case:
    """CaseData（静态）+ CaseState（进度）的操作集合。"""

    def __init__(self, state: CaseState):
        self.s = state
        self.d = load_case(state.id)
        self._obs = self.d.all_obs()

    @classmethod
    def start(cls, case_id: str, seed: int) -> CaseState:
        d = load_case(case_id)
        fav = random.Random(seed * 7 + 13).choice(d.solution_ids)
        return CaseState(id=case_id, favorite=fav)

    # ---------------------------------------------------------- 候选
    def alive(self) -> list[str]:
        revealed = [self._obs[i] for i in self.s.revealed]
        return [sol for sol in self.d.solution_ids if all(fits(sol, o) for o in revealed)]

    def informative(self) -> list[str]:
        """揭示过的、确实排除了某些候选的观察（"真线索"，指认时算证据）。"""
        ids = self.d.solution_ids
        return [i for i in self.s.revealed if not all(fits(sol, self._obs[i]) for sol in ids)]

    def reveal(self, key: str, options: list[Obs]) -> Obs:
        """揭示 key 对应的观察。同一个 key 再查，结果不变。"""
        if key in self.s.resolved:
            return self._obs[self.s.resolved[key]]
        alive = self.alive()
        ok = [o for o in options if fits(self.s.favorite, o)] or options
        # 最能收窄的那条：与之相容的存活候选最少
        best = min(ok, key=lambda o: sum(fits(sol, o) for sol in alive))
        self.s.resolved[key] = best.id
        if best.id not in self.s.revealed:
            self.s.revealed.append(best.id)
        return best

    def steer(self, sol: str, tick: int) -> str | None:
        if sol not in self.d.solution_ids:
            return f"没有这个候选解：{sol}"
        if sol not in self.alive():
            return f"{sol} 已被揭示的线索排除"
        if sol != self.s.favorite:
            self.s.favorite = sol
            self.s.steered.append(f"t{tick}:{sol}")
        return None

    def doubts(self) -> list[dict[str, Any]]:
        return [{"text": d.ask, "done": any(u in self.s.revealed for u in d.until)} for d in self.d.doubts if d.after in self.s.revealed]

    # ---------------------------------------------------------- 判定
    def judge(self, culprit: str, method: str) -> str:
        t_culprit, t_method = split(self.s.favorite)
        if t_method == "M4":
            return "last_lamp" if method == "M4" else "wrong_who"
        if method == "M4":
            return "false_mercy"
        if culprit != t_culprit:
            return "wrong_who"
        if method != t_method:
            return "wrong_how"
        return "truth" if len(self.informative()) >= 3 else "thin"

    def ending_text(self, key: str, names: dict[str, str]) -> tuple[str, str]:
        e = self.d.endings[key]
        culprit, method = split(self.s.favorite)
        acc = self.s.accusation.get("culprit", "")
        text = e["text"].format(
            culprit_name=names.get(culprit, "没有人"),
            accused_name=names.get(acc, acc or "无人"),
            method_truth=self.d.methods[method].truth,
            motive=("动机：" + self.d.suspects[culprit]) if culprit in self.d.suspects else "",
        )
        return e["title"], text

    # ---------------------------------------------------------- 给 Loki 看的理论板
    def board(self, tick: int) -> dict[str, Any]:
        alive = self.alive()
        rev = [self._obs[i] for i in self.s.revealed]
        return {
            "title": self.d.title,
            "question": self.d.question,
            "victim": self.d.victim,
            "methods": {k: f"{m.name}：{m.truth}" for k, m in self.d.methods.items()},
            "suspect_motives": self.d.suspects,
            "solutions_alive": alive,
            "solutions_dead": [s for s in self.d.solution_ids if s not in alive],
            "favorite_truth": self.s.favorite,
            "revealed_clues": [o.text for o in rev],
            "hard_evidence": len(self.informative()),
            "hours_to_deadline": self.d.deadline_tick - tick,
            "accused": self.s.accusation or None,
        }


PROFILE_FLAG = "_case_profile"  # World.flags 里的开关；不设 = 原来的动态真相，旧局摘要不变


class FixedTruthCase(Case):
    """固定真相：开局锁定答案，观察由种子决定，与调查顺序、导演意愿都无关。

    - 不能 steer；
    - 同一处的观察只取决于真相和种子，不再挑“最能收窄”的那条；
    - 只有证据把候选缩到一个，说中了才算 truth；否则是 thin。
    """

    def __init__(self, state: CaseState, seed: int):
        super().__init__(state)
        self.seed = seed

    def observation(self, key: str, options: list[Obs]) -> Obs:
        ok = [o for o in options if fits(self.s.favorite, o)] or options
        return random.Random(f"{self.seed}:{key}").choice(ok)

    def reveal(self, key: str, options: list[Obs]) -> Obs:
        obs = self.observation(key, options)
        self.s.resolved.setdefault(key, obs.id)
        if obs.id not in self.s.revealed:
            self.s.revealed.append(obs.id)
        return obs

    def informative(self) -> list[str]:
        """真正缩小了候选范围的观察（重复指向同一结论的不算）。"""
        alive, out = list(self.d.solution_ids), []
        for i in self.s.revealed:
            left = [sol for sol in alive if fits(sol, self._obs[i])]
            if len(left) < len(alive):
                out.append(i)
            alive = left
        return out

    def steer(self, sol: str, tick: int) -> str | None:
        return "固定真相模式下不能改写真相"

    def judge(self, culprit: str, method: str) -> str:
        end = super().judge(culprit, method)
        if end in ("truth", "thin", "last_lamp"):
            return ("last_lamp" if end == "last_lamp" else "truth") if self.alive() == [self.s.favorite] else "thin"
        return end


def case_for(w: Any) -> Case:
    """按这一局的 profile 取命案引擎。"""
    if w.flags.get(PROFILE_FLAG) == "fixed_truth":
        return FixedTruthCase(w.case, w.seed)
    return Case(w.case)


def match_topic(topic: str, keywords: list[str]) -> bool:
    return any(k in topic or (topic and topic in k) for k in keywords)
