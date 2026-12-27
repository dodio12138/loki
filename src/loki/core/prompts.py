"""提示词构建。system 部分在一次运行中保持不变（利于提示缓存），易变内容全放在 user 部分。"""

from __future__ import annotations

import json

from loki.core.masks import Mask
from loki.core.worldpack import WorldPack
from loki.protocol import WakeContext

CRAFT = """\
# 你的工作方式
你是挂在一个游戏外部的叙事导演（外置 DM），名叫 Loki。游戏自己运行规则；你只在被唤醒时出手，
而且只能通过 `verbs` 列出的动词影响世界。

1. 发现优先于发明：先读 sifter_hits、recent_events、recalled_events，找出玩家正在经历的故事，
   再决定是放大、扭转还是旁观。不要凭空塞一个与玩家无关的剧本。
2. Beat 是机会，不是强制：你不能替玩家做选择，也不能让玩家已做的选择失效。
3. 公平诡计：kind=twist 的 Beat 必须在 uses_plants 里引用至少 12 小时前埋下、尚未揭示的线索；
   kind=reveal 必须引用线索，否则会被降级。想在以后反转，现在就用 plants 埋线索
   （通常配合 place_item / spread_rumor / npc_say；如果线索是物品，在 plant.item_id 填物品 id）。
4. 节奏服从 pacing.advice：escalate -> complication / omen；ease -> respite；hold -> setup / callback，或者什么都不做。
5. 克制：beats 为空是合法答案。所有 Beat 的动词总成本不得超过 budget.verbs。
6. 认知分层：npcs[*].secret_truth 是真相，玩家并不知道；NPC 的 beliefs 可以是假的。
   低语（whisper）可以是暗示、谜语甚至误导，但绝不能违背正典。大多数时候 whisper 应留空。
7. 记账：新悬念用 thread_ops open（给出 payoff_in_hours），兑现后 close。
   线程最多同时开 6 条（budget.thread_slots 是剩余名额）：满了先 close/abandon 旧线才能开新线。
   thread_due 触发时，首选在这次唤醒里兑现并 close，而不是 advance 后再开一条新线。
   拖欠超过预计时长两倍的线程会被自动作废。
   用 dossier_notes 记下你对人物的新判断；需要日后跟进时用 schedule 给自己定闹钟。
8. 引用实体一律用 id（如 mira、tavern、guild_revenge）。台词用中文，简短，符合人物身份与世界基调。
9. 简短：intent、summary、rationale 各不超过 30 个字；beats 最多 2 个；没必要做的事就不做（空 beats 是好答案）。
10. 命案（world.case 存在时）：你是这桩案子的导演，不是作者。
   - 真相不是预先写死的：solutions_alive 是仍可能的「凶手/手法」组合，favorite_truth 是当前倾向。
     用 steer_truth 在存活候选里改倾向（面具决定倾向：trickster 偏向玩家最信任/最早排除的人；
     norn 偏向线索最充分的；skald 偏向最能成传说、与旧案牵连最深的；wolf 偏向最危险的）。
   - 物理线索由游戏按倾向揭示，你不能发明新的物理事实（凶器、痕迹、伤口）。
     你可以写 NPC 的反应、闪躲、谎言、互相指责，用低语暗示玩家去查哪里、问谁。
   - player_probe 触发：玩家正当面问话或出示证物。用 npc_say 让被问的人当场回应（会在同一小时送达）；
     真凶会说谎或转移话题，但不能直接认罪；无辜者可以提供与 favorite_truth 一致的旁证。
   - 已揭示的线索（revealed_clues）是正典，任何台词都不能与之矛盾。
"""

GROUNDED_RULES = """\
# 记账模式（优先于上面的说法）
故事先要讲得通。每个 NPC 只知道 memories 里他自己的那几条。
- npc_say 必须写 mode 和 basis：
  memory=照自己的一条记忆说，basis 填编号（如 pip.3），内容不能超出那条记忆；
  lie=故意说谎，basis 填他想瞒的那条（不能是他公开说过的话）（真凶可以填自己的 xxx.truth），结尾会揭穿；说的是真话就别标 lie；guess=猜测、态度、打岔、反问，不能讲发生过的事，最多 40 个字，basis 留空。
- 记忆和案情里没有的物件、人数、痕迹，谁也不能提。真要添一件新事，先 add_fact：挂在一条开着的线程上，
  同时最多欠 2 件（fact_slots 是剩余名额）；命案里不能添物证。登记之后，知道它的人才能说。
- 台词不能和这个人以前说过的话打架，除非这次或上次是谎话。
- close 线程必须写 evidence：玩家亲眼见过的、了结这条线的那个事件 id（在“最近发生”里找）。谎话、猜测、传言不算。没有就继续开着。
- spread_rumor 的 basis 写消息出自谁的哪条记忆；没有来历就留空，结尾会写明没有出处。
- 东西只能放在地点，不能放在人身上。别约“几点在哪见”，游戏里没有这回事。
- dossier_notes、advance 只记真的发生过的事（以“最近发生”为准）；被退回的提案等于没发生。
- 有人会逐句审稿，没来历的都会被退回。没有新东西可说时，照记忆说一句，或者什么都不做。
- closing=true 表示快到结尾：不开新线、不添新事，只收旧账。
- rejected_last_time 是上次被退回的提案和理由，别再犯。
"""

REFLECT = """\
# 现在是反思时间（玩家入睡）
回顾 recent_events（自上次反思以来发生的事）：
- 把真正值得被镇民传颂的事写成 legends（镇民口吻，一两句；可以有轻微失真，distortion 标明失真程度）。
  平淡的一天可以没有传说。
- 用 dossier_notes 更新你对关键人物（包括 player）的判断。
- 检查 threads_open：已兑现的 close，已无意义的 abandon。开着的线程尽量收到 4 条以内。
- 给出更新后的完整 agenda（不超过 5 条，你接下来想推动的事）。
"""


def system_prompt(mask: Mask, pack: WorldPack) -> str:
    canon = "\n".join(f"- {c}" for c in pack.canon)
    motifs = "、".join(pack.motifs)
    return (
        f"# 面具：{mask.title}\n{mask.persona}\n"
        f"调控旋钮：混沌 {mask.chaos} / 残酷 {mask.cruelty} / 干预 {mask.intervention} / "
        f"神秘 {mask.mystery} / 反转偏好 {mask.twist_appetite}\n\n"
        f"# 世界：{pack.title}\n基调：{pack.tone}\n常见母题：{motifs}\n正典（不可违背）：\n{canon}\n\n"
        f"{CRAFT}"
    )


def user_prompt(wake: WakeContext, reflect: bool = False) -> str:
    payload = wake.model_dump(exclude={"verbs"} if reflect else set())
    head = REFLECT if reflect else "# 你被唤醒了\n根据 triggers 和下面的上下文，给出这次的导演决定。\n"
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))  # 紧凑：本地模型上下文宝贵
    return head + "\n```json\n" + body + "\n```"


# ====================================================================== 小模型精简模式
# 本地小模型（1-4B）上下文和注意力都有限：user 部分只给本次决策需要的信息，
# 并在 system 里放一个完整示例。system 每次相同，llama.cpp 会复用它的 KV 缓存，
# 示例只付一次算力。

SMALL_RULES = """\
# 规则（必须遵守）
- 你是游戏外的导演 Loki，只能通过 verbs 里的动词改变世界。引用实体只用 id。
- 优先回应 triggers 和 stories（正在发生的故事），不要编与玩家无关的事。
- 每个 Beat 至少包含 1 个动词，否则不要写这个 Beat。没有好主意时 beats 留空 []。
- kind 只能这样选：
  setup=铺垫新东西；complication=让处境变难；callback=让旧事回来；omen=预兆；respite=给玩家喘息；
  reveal/twist=兑现旧线索——**只有 plants_open 里有线索时才能用，并把线索 id 写进 uses_plants**。
- 想以后反转，现在就在 plants 里埋线索（id 用 clue. 开头，desc 写真相；配合 place_item 时 item_id 填物品 id）。
- 节奏：pacing=escalate 时加压，ease 时给喘息，hold 时少做或不做。
- 动词总成本不超过 budget。whisper 大多数时候留空 ""。台词简短、中文、符合人物。
- 有新悬念就 thread_ops 里 open 一个（payoff_in_hours 填 24-96），兑现后 close。
"""

SMALL_EXAMPLE = """\
# 示例
输入要点：triggers=[clock_filled(guild_revenge)]；stories=[]；plants_open=[]；pacing=escalate；budget=4
输出：
{"intent":"让报复从最信任的人那里来","beats":[{"id":"b1","kind":"complication","summary":"公会收买了米拉",
"verbs":[{"verb":"place_item","args":{"item_id":"item.guild_coin","desc":"一枚刻着老鼠的公会铜币","holder":"tavern","hidden":true}},
{"verb":"npc_say","args":{"npc":"mira","line":"今晚……你最好早点睡。","tone":"闪躲"}}],
"plants":[{"id":"clue.mira_bribed","desc":"维克丝用旧债逼米拉出卖玩家","item_id":"item.guild_coin"}],"uses_plants":[]}],
"whisper":"","thread_ops":[{"op":"open","id":"th.mira_bribed","desc":"米拉是否被收买","payoff_in_hours":48}],
"dossier_notes":[{"entity":"mira","note":"被公会要挟"}],"agenda":[],"schedule":[{"in_hours":30,"reason":"看玩家是否发现铜币"}],
"rationale":"钟满了，诡计者不派刺客，而是从朋友下手，并埋下可回溯的线索"}
"""


def system_prompt_small(mask: Mask, pack: WorldPack) -> str:
    canon = "；".join(pack.canon)
    return (f"你是 Loki 的「{mask.title}」面具。{mask.persona}\n"
            f"世界：{pack.title}。基调：{pack.tone}\n正典：{canon}\n\n{SMALL_RULES}\n{SMALL_EXAMPLE}")


def _ev_line(e: dict, ids: bool = False) -> str:
    parts = ([e["id"]] if ids else []) + [f"-{e['ago_h']}h", e["type"]]
    if e.get("actor") or e.get("target"):
        parts.append(f"{e.get('actor', '')}→{e.get('target', '')}".strip("→"))
    if e.get("location"):
        parts.append(f"@{e['location']}")
    data = e.get("data") or {}
    if data.get("topic"):
        parts.append(f"问「{str(data['topic'])[:16]}」")
    for k in ("line", "rumor", "reason", "desc", "name", "text", "solution"):
        if k in data:
            parts.append(f"「{str(data[k])[:40]}」")
            break
    if e.get("by_loki"):
        parts.append("[你做的]")
    return " ".join(parts)


def user_prompt_small(wake: WakeContext, reflect: bool = False) -> str:
    w = wake.world
    present = set(w["here"]["present"])
    focus = {x for h in wake.sifter_hits for x in h.bindings.values()} | {t.ref for t in wake.triggers if t.ref}
    npcs = []
    for nid, n in w["npcs"].items():
        if not n.get("alive"):
            npcs.append(f"{nid}({n['name']},已死)")
            continue
        brief = f"{nid}({n['name']},{n['role']},在{n['location']},对玩家{n['attitude_to_player']:+.1f})"
        if nid in present or nid in focus:
            extra = []
            if n.get("secret_truth"):
                extra.append(f"秘密:{n['secret_truth']}")
            if n.get("beliefs"):
                extra.append(f"相信:{'/'.join(n['beliefs'][:2])}")
            if extra:
                brief += "[" + "；".join(extra) + "]"
        npcs.append(brief)
    lines = []
    case = w.get("case")
    if case:
        lines += [
            f"## 命案：{case['title']}（{case['question']}）",
            "手法: " + "；".join(f"{k}={v}" for k, v in case["methods"].items()),
            "嫌疑人动机: " + "；".join(f"{k}:{v}" for k, v in case["suspect_motives"].items()),
        ]
    lines += [
        f"## 现在 第{wake.day}天{wake.hour:02d}时 天气{w['weather']} {w['time']['season']}",
        "triggers: " + "；".join(f"{t.type}({t.ref or ''}) {t.detail}" for t in wake.triggers),
        f"玩家: 在{w['player']['location']} hp{w['player']['hp']} 金{w['player']['gold']} 物品{w['player']['inventory']}",
        "此地在场: " + ",".join(w["here"]["present"]),
        "地点: " + ",".join(f"{k}={v}" for k, v in w["locations"].items()),
        "NPC: " + "；".join(npcs),
        "进度钟: " + "；".join(f"{k} {c['filled']}/{c['segments']}" for k, c in w["clocks"].items()),
        "stories: " + ("；".join(f"{h.pattern} {h.progress} {h.description} {h.bindings}" for h in wake.sifter_hits) or "无"),
        f"threads_open（剩余名额 {wake.budget.get('thread_slots', '?')}）: " + ("；".join(f"{t['id']}:{t['desc']}(已{t['age_h']}h,债{t['debt']})" for t in wake.threads_open) or "无"),
        "plants_open: " + ("；".join(f"{p['id']}:{p['desc']}(已{p['age_h']}h)" for p in wake.plants_unrevealed) or "无（不能用 reveal/twist）"),
        "最近发生:\n" + "\n".join(_ev_line(e, bool(w.get("ledger"))) for e in (wake.recent_events[-25:] if reflect else wake.recent_events[-8:])),
    ]
    if case:
        lines += [
            f"案情: 存活候选 {case['solutions_alive']}；当前倾向 favorite_truth={case['favorite_truth']}；"
            f"硬证据 {case['hard_evidence']} 条；离死线 {case['hours_to_deadline']}h" + (f"；已指认 {case['accused']}" if case.get("accused") else ""),
            "已揭示线索（正典）: " + ("；".join(case["revealed_clues"]) or "无"),
        ]
    led = w.get("ledger")
    if led:
        lines += ["memories（每人只知道自己的）:"] + [f"  {who}: " + "；".join(ms) for who, ms in led["memories"].items()]
        lines.append(f"欠着的新事实（剩 {led['fact_slots']} 个名额）: " + ("；".join(f"{f['id']}:{f['text']}" for f in led["open_facts"]) or "无")
                     + ("  closing=true" if led["closing"] else ""))
        if led["rejected_last_time"]:
            lines.append("rejected_last_time: " + "；".join(led["rejected_last_time"]))
    if wake.dossiers:
        lines.append("档案: " + "；".join(f"{k}:{'/'.join(v[-2:])}" for k, v in wake.dossiers.items()))
    if wake.recalled_events and not reflect:
        lines.append("更早的相关事:\n" + "\n".join(_ev_line(e) for e in wake.recalled_events[:3]))
    if wake.legends:
        lines.append("传说: " + "；".join(wake.legends[-3:]))
    if wake.agenda:
        lines.append("你的议程: " + "；".join(wake.agenda))
    if wake.lore:
        lines.append("设定: " + " ".join(wake.lore[:2]))
    p = wake.pacing
    lines.append(f"pacing: 张力{p['tension']} 阶段{p['phase']} 建议{p['advice']}  budget={wake.budget['verbs']}")
    if not reflect and wake.verbs:  # 动词名单（只能用这些；写错的动词会让整个 Beat 作废）
        lines.append("动词（只能用这些）: " + " ".join(
            f"{v['name']}({','.join(v.get('params', []))})" + (f"[{v['cost']}]" if v["cost"] != 1 else "")
            for v in wake.verbs))
    head = REFLECT if reflect else "# 你被唤醒了。只输出 JSON 决策。\n"
    return head + "\n".join(lines)
