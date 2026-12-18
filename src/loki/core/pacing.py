"""节奏控制（参考 L4D AI Director）：张力由符号层计算，LLM 只在曲线给出的窗口里出主意。"""

from __future__ import annotations

from pydantic import BaseModel

from loki.protocol import Event

INTENSITY = {
    "attacked": 0.35, "ambush": 0.45, "fight": 0.25, "kill": 0.4, "spare": 0.15,
    "player_down": 0.5, "wounded": 0.3, "caught_stealing": 0.25, "steal": 0.1, "theft": 0.1,
    "discover": 0.15, "rumor_heard": 0.05, "npc_line": 0.08, "visitor": 0.1,
    "lighthouse_lit": 0.2, "secret_surfaced": 0.35, "clock_filled": 0.15,
}
WEATHER_TENSION = {"storm": 0.25, "rain": 0.05}


class Pacing(BaseModel):
    tension: float = 0.1
    last_peak_tick: int = 0
    calm_since: int = 0
    cycle: int = 48  # 一个"铺垫-高潮-放松"循环的长度（小时），由面具决定

    def update(self, events: list[Event], weather: str, now: int) -> None:
        bump = sum(INTENSITY.get(e.type, 0.0) for e in events)
        self.tension = max(0.0, min(1.0, self.tension * 0.93 + bump + WEATHER_TENSION.get(weather, 0) * 0.05))
        if self.tension >= 0.7:
            self.last_peak_tick = now
        if self.tension > 0.25:
            self.calm_since = now

    def phase(self, now: int) -> str:
        t = (now - self.last_peak_tick) / self.cycle
        if t < 0.25:
            return "relax"
        if t < 0.8:
            return "rising"
        return "peak_due"

    def target(self, now: int) -> float:
        return {"relax": 0.15, "rising": 0.4, "peak_due": 0.75}[self.phase(now)]

    def view(self, now: int) -> dict:
        tgt = self.target(now)
        gap = round(tgt - self.tension, 2)
        advice = "escalate" if gap > 0.2 else "ease" if gap < -0.25 else "hold"
        return {
            "tension": round(self.tension, 2), "phase": self.phase(now), "target": tgt,
            "gap": gap, "advice": advice, "hours_since_peak": now - self.last_peak_tick,
            "calm_hours": now - self.calm_since,
        }
