"""把事件渲染成玩家能看到的文字（这是宿主游戏的"表现层"）。"""

from __future__ import annotations

from loki.host.world import World
from loki.protocol import Event

WEATHER = {"clear": "天放晴了", "fog": "雾从海上漫进来", "rain": "下起了冷雨", "storm": "风暴压了过来"}


def render(w: World, e: Event) -> str | None:
    if "player" not in e.witnesses and e.actor != "player":
        return None
    n = w.name_of
    loc = n(e.location) if e.location else ""
    t = e.type
    if t == "move":
        return f"你来到{loc}。"
    if t == "talk":
        return f"你和{n(e.target)}聊了几句。"
    if t == "rumor_heard":
        return f"{n(e.actor)}压低声音：「{e.data.get('rumor')}」"
    if t == "npc_line":
        return f"{n(e.actor)}（{e.data.get('tone', '')}）：「{e.data.get('line')}」"
    if t == "npc_arrives":
        return f"{n(e.actor)}走了过来。"
    if t == "help":
        return f"你帮了{n(e.target)}一把。"
    if t == "give":
        return f"你给了{n(e.target)}几枚铜币。"
    if t == "steal":
        return f"你从{n(e.target)}身上摸走了 {e.data.get('amount')} 枚铜币。"
    if t == "caught_stealing":
        return f"你的手被{n(e.target)}一把抓住！"
    if t == "attacked":
        return f"{n(e.actor)}突然向你扑来！"
    if t == "ambush":
        return f"巷子里冲出{n(e.actor)}——伏击！"
    if t == "fight":
        return "你们扭打在一起。"
    if t == "wounded":
        return f"{n(e.actor)}占了上风，你挂了彩，踉跄着退开。"
    if t == "spare":
        return f"{n(e.target)}倒在地上。你收起了刀。"
    if t == "kill":
        return f"{n(e.target)}不再动了。"
    if t == "player_down":
        return f"你眼前一黑……醒来时躺在神殿的石板上，钱袋轻了 {e.data.get('gold_lost')} 枚。"
    if t == "discover":
        return f"你找到了：{e.data.get('desc')}。"
    if t == "weather":
        return WEATHER.get(e.data.get("weather", ""), "天色变了")
    if t == "visitor":
        return f"一艘小船靠岸，{e.data.get('name')}踏上了码头。"
    if t == "lighthouse_lit":
        return "远处，废弃的旧灯塔亮了一下，又熄了。"
    if t == "theft":
        return f"有人喊抓贼——{n(e.target)}的钱袋被割了。"
    if t == "door_broken":
        return "海尔格退后两步，肩膀狠狠撞上铁门。门闩崩开，人群涌了进去。"
    if t == "body_found":
        return f"{e.data.get('victim')}倒在灯台下，已经凉了。门闩是从里面插上的。"
    if t == "clue":
        return e.data.get("text")
    if t == "testimony":
        line = e.data.get("line", "")
        if line.startswith(("（", n(e.actor))):  # 叙述（动作、神情），不是台词
            return line
        return f"{n(e.actor)}：「{line}」"
    if t == "ask" and e.data.get("spoken"):
        return f"你：「{e.data['spoken']}」"
    if t == "talk_over":
        return e.data.get("text")
    if t == "ask":
        return f"你问{n(e.target)}关于「{e.data.get('topic')}」的事。"
    if t == "show":
        return f"你把{e.data.get('desc')}拿给{n(e.target)}看。"
    if t == "accusation":
        who = n(e.target) if e.target else "没有任何人"
        return f"你当着众人的面说出了你的结论：{who}，{e.data.get('method_name')}。"
    if t == "rest":
        return "你歇了一会儿，伤口没那么疼了。"
    if t in ("wait", "search_empty") and e.data.get("note"):
        return f"你{e.data['note']}。"
    if t == "sleep":
        return "你在酒馆楼上睡下。"
    if t == "whisper":
        return f"　　……一个声音在你耳边：「{e.data.get('text')}」"
    return None
