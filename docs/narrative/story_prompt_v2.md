这是一个研究叙事结构的开源项目。请把公版作品抽象成结构标注（Story Trace），只记结构，不含原文。这一条是规则；读完只回复“明白”，有歧义就指出来。之后每条消息给几篇作品和网址。

【怎么做】
1. 先打开我给的网址，把要标的部分读到结尾，再标。打不开就自己找同一作品的公版全文，把实际读过的网址写进 source.reference。读不到全文的那篇不要标，直接告诉我。不要凭记忆补情节。
2. 每次只输出一个 ```json 代码块，内容是数组，每篇一个元素。代码块外只写读不到的篇目。
3. 一律用中文、用自己的话概括，不引用、不翻译原句。
4. 谁做的、谁在场、谁先知道，照原作写。容易错的地方：把旁人做的事记在主角名下；把两个身份相近的人并成一个；把没有做成的事写成做成了。
5. 拿不准或版本不同的写进 uncertain。失败、拒绝、没有结果都是正常结果，不要美化。

【字段】
- schema_version 固定 "story-trace/2"；story_id 我给定；title 中文标题。
- mechanism："mystery" | "reciprocity" | "collective" | "other"，都不贴切就用 other。
- dimensions：这篇真正突出的 1–3 个，宁少勿多："knowledge" 信息差与误解 | "bond" 承诺与长期关系 | "group" 群体协作与冲突 | "pursuit" 目标与资源代价 | "value" 价值冲突 | "growth" 身份与性格转变 | "time" 倒叙、多视角、时间错位 | "longrange" 多线与长程回报。
- source：{work, author, published, public_domain_basis, reference}，都是字符串；reference 是实际读过的网址。
- actors：[{id, name, goals:[{id, text, kind, stakes}]}]。id 小写英文加下划线；kind "instrumental" | "value"；stakes 0–3 整数。群体可以算一个角色。身份不同的人分开写。
- events：12–22 个（很短的作品可以 8–11 个），[{id, order, told, type, actor, target, summary, causes, witnesses, exogenous}]
  · id 用 e1、e2……；summary 不超过 60 字。
  · order 是实际发生的先后，told 是讲给读者的先后，各自 1..N 不重复不跳号。倒叙、转述的往事、最后才揭开的事，两者必须不同。
  · type 只能取：act, help, harm, promise, keep, break, ask, tell, lie, refuse, discover, decide, vote, persuade, cooperate, betray, repay, sacrifice, arrive, leave, accident, reveal, wait, fail, succeed
  · actor / target 是角色 id 或 null。witnesses 是当场看见或得知的角色 id。
  · causes：[{event, kind}]，只能引用 order 更早的事件。kind：causes 直接造成 | enables 使之可能 | motivates 给了理由。自检：拿掉前一件，后一件照样发生，就不要写。不要一律写紧挨着的前一件；真正的原因常在更早处，也常不止一个。
  · exogenous：故事里没有原因的外来事件填 true。order 大于 2 且没有 causes 的必须是 true；没有原因的事件不超过 max(3, N/3)。
- knowledge：6–14 条，[{after, observer, claim, status}]。observer 是角色 id 或 "audience"；status "knows" | "believes_false" | "suspects" | "unknown"。角色按实际发生的先后，audience 按讲述的先后。重点记谁被骗、谁先知道。
- dependencies：5–12 条，[{id, kind, text, opened, closed, outcome}]。kind "promise" | "favor" | "question" | "setup" | "threat" | "goal" | "decision"；closed 是事件 id 或 null；outcome "paid_off" | "broken" | "abandoned" | "left_open" | "reframed" | "failed_with_cost"；前两类以外没有收的，closed 写 null。text 站在悬念刚出现时写，只写当时看得到的疑问，不要透露后来的事。原作里没有回应的，如实写 left_open 或 abandoned。
- states：固定 []。decision_points：固定 []。
- moves：4–7 条，[{at, verb, text, because, realizes, purpose, decider, choice}]。设想有一位导演，**只能动环境、消息和场合，不能替角色作决定**。从原作真实的编排里找出这样的安排：
  · at：站在哪件事刚发生之后（按 order）；每条的 at 不同。
  · verb："hint" 让人留意已经存在的东西 | "recall" 重提一件旧事 | "opportunity" 环境变化或意外 | "invite" 让某人来到某处 | "floor" 给某人开口的场合 | "no_op" 此刻不介入。至少用三种，至少一条 no_op。
  · text：安排了什么，用平常的陈述句，不超过 60 字，不要写出角色会怎样反应。no_op 写为什么此刻不必插手。
    安排必须来自人物之外：天气、物件、路过的人、碰巧的时机、能说话的场合。人物自己的提问、回答、喝止都不是安排。
  · because：依据的事件 id，order 不晚于 at。
  · realizes：原作里由哪件后来的事体现（order 晚于 at）；它不能是角色自己的决定（decide, refuse, vote, sacrifice, betray, promise, keep, break, repay, persuade）。no_op 写 null。
  · purpose："setup" 埋下以后要用的 | "pressure" 加压 | "relief" 缓一缓 | "reveal" 让人知道 | "payoff" 收回伏笔 | "space" 留给角色。
  · decider：接下来由谁自己决定（角色 id 或 null）；choice：他还有哪些真实的选项，不超过 60 字。
- uncertain：字符串数组。
- annotator：固定 {"kind":"model","name":"GPT-6.3 Astra","date":"2026-12-26"}

不要增加字段，也不要漏字段。

【moves 示例】（龟兔赛跑：e1 兔子嘲笑乌龟，e2 乌龟提出比赛，e3 兔子领先，e4 兔子看见路边树荫，e5 兔子睡着，e6 乌龟经过，e7 乌龟先到）
[{"at":"e3","verb":"opportunity","text":"太阳正晒，路边有一片树荫。","because":["e3"],"realizes":"e4","purpose":"setup","decider":"hare","choice":"继续跑到终点，或者停下来歇一会儿"},{"at":"e5","verb":"no_op","text":"兔子的大意是它自己造成的，乌龟也有坚持下去的理由。","because":["e1","e5"],"realizes":null,"purpose":"space","decider":"tortoise","choice":"悄悄走过去，叫醒兔子，或者也停下来"}]
