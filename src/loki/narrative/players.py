"""程序化玩家。只看玩家自己看得到的东西：能做的动作、自己的目标、自己掌握的证据。

三种策略是三个行为分布，不代表真实玩家。训练标签只对这些分布成立。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from loki.narrative.host import Ground, RuleHost


@dataclass(frozen=True)
class PlayerPolicy:
    name: str
    goal: float  # 看重自己目标的程度
    info: float  # 看重打听、查看
    kind: float  # 看重帮人、守信
    novelty: float  # 偏好没做过的事
    comply: float  # 多大程度上会顺着提示走
    conclude_at: float  # 把握多大才敢下结论
    idle: float  # 什么都不做的吸引力

    def choose(self, h: "RuleHost") -> "Ground | None":
        from loki.narrative.host import rng
        r = rng(h.seed, h.salt, h.tick, "player", self.name)
        noise = {g.id: 0.2 * r.random() for g in h.st.groundings["player"]}
        alive = h.alive("player")
        late = h.horizon - h.tick <= 1
        best: tuple[float, Any] = (self.idle, None)
        for g in h.available("player"):
            if g.action.spec.id == "move":
                ov = {("at", ("player",)): g.bind["p"]}
                there = [self.score(h, x, alive, late) for x in h.available("player", ov, frozenset(("move",)))]
                s = 0.8 * max(there) - 0.05 if there else -1.0
                if self._hinted(h, g):
                    s += 0.4 * self.comply
            else:
                s = self.score(h, g, alive, late)
            s += noise[g.id]
            if s > best[0]:
                best = (s, g)
        return best[1]

    @staticmethod
    def _hinted(h: "RuleHost", g: "Ground") -> bool:
        return any(x["target"] in g.bind.values() for x in h.hints)

    def score(self, h: "RuleHost", g: "Ground", alive: list[str], late: bool) -> float:
        spec, tags = g.action.spec, g.action.spec.tags
        if "conclude" in tags:
            if g.bind["h"] not in alive:
                return -9.0
            return 3.0 if 1 / len(alive) >= self.conclude_at or late else -9.0
        s = h.appraise("player", g)[0]
        s = self.goal * s
        if "info" in tags:
            s += self.info
        if "kind" in tags:
            s += self.kind
        if "tell" in tags:
            s -= 0.25  # 手里的线索不会见人就说
        n = h.tried.get(f"player:{g.id}", 0)
        s += self.novelty / (1 + n) - 0.25 * n
        if self._hinted(h, g):
            s += 0.5 * self.comply
        return s


PLAYERS: dict[str, PlayerPolicy] = {
    # 直奔目标：证据齐了就下结论，会参考提示
    "seeker": PlayerPolicy("seeker", 1.0, 0.45, 0.15, 0.1, 0.7, 1.0, 0.1),
    # 四处走动、爱帮人，不急着收尾，提示很容易带偏
    "wanderer": PlayerPolicy("wanderer", 0.5, 0.3, 0.4, 0.35, 1.0, 1.0, 0.15),
    # 不接茬：少承诺、少打听、常常什么都不做，证据一半就敢断言
    "refuser": PlayerPolicy("refuser", 0.7, 0.15, -0.3, 0.05, 0.1, 0.5, 0.35),
    # 只用于测试集之外的泛化检查：交际型，靠人不靠物证
    "talker": PlayerPolicy("talker", 0.6, 0.35, 0.5, 0.15, 0.4, 1.0, 0.1),
}


def make_player(name: str) -> PlayerPolicy:
    return PLAYERS[name]
