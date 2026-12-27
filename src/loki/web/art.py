"""字符画：地点场景（观察）和全城地图。

约定：场景模板里数字是"槽位"——0 放玩家 @，1-6 放在场的人（用字母标记），7-9 放看得见的物品 *。
没用上的槽位变成空格。中文字符按 2 列宽计算，前端会把每个中文字符放进 2ch 宽的格子里，保证对齐。
"""

from __future__ import annotations

import unicodedata

from loki.host.world import World

# 每个 NPC 一个字母（首字母恰好不重复）
LETTER = {"mira": "M", "rook": "R", "vex": "V", "greybeard": "G", "orsa": "O",
          "dorran": "D", "helga": "H", "pip": "P"}

# 地点编号：地图上的数字，也可以 `去 3` 这样用
ORDER = ["harbor", "market", "tavern", "temple", "slums", "lighthouse", "road"]

SCENES: dict[str, str] = {
    "harbor": r"""
 ~  ~   ~    ~   ~     ~    ~   ~    ~   ~
   ~    |\     ~     ~       /|     ~
 ~      | \       ~      ~  / |   ~    ~
    ~ __|__\__  ~    ~   __/__|__     ~
  ~   \______/     ~     \______/  ~
 ==#=========#==========#=========#=====
   |    1    |    2     |    3    |
       [===]      7          (o)
   0          4               5    8
  .  .  .  .  .  .  .  .  .  .  .  .  .
""",
    "market": r"""
   ___________     ___________     _______
  /_/_/_/_/_/_\   /_/_/_/_/_/_\   /_/_/_/_\
  |  1        |   |  2        |   |  3   |
  |___[ ]_____|   |___[ ]_____|   |______|
      7                  8
   .    .    0    .    .    .    .    .
        4         5          6
   .    .    .    .    .    .    9    .
""",
    "tavern": r"""
 +---------------------------------------+
 |  [###]  ____________________    ( )   |
 |  [###] |  1     2     3     |  ( ~ )  |
 |        |____________________|   ) (   |
 |                                       |
 |   [o]   4      [o]    5      [o]  7   |
 |   / \          / \           / \      |
 |         0              6          8   |
 +-------------------[  ]----------------+
""",
    "temple": r"""
               /\
              /  \
    _________/ () \_________
   |   |   |   ||   |   |   |
   |   |   |  1  2  |   |   |
   |   |   |   ||   |   |   |
   |___|___|___||___|___|___|
         3     [==]     7
     4         0          5
   ~~~~~~~~~~~~~~~~~~~~~~~~~~~
""",
    "slums": r"""
  |   |  |      |   |  |     |   |
  | 1 |  |  ~   | 2 |  |  #  |   |
  |___|  |______|___|  |_____|   |
      ..   7  ..    ..   ..   3
  ____   ______    ____   ______
 |    | |  0   |  | 4  | |   8  |
 | 5  | |______|  |____| |______|
 |____|    ..   6    ..     9
""",
    "lighthouse": r"""
            _/\_
           |[  ]|
           /____\
           | 1  |
           |    |   ~
       ~   | 0  |       ~
           | 7  |   2
     ~    /______\        ~
   ___/\/\/ 3    \/\/\/\____  8
  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~
""",
    "road": r"""
   ^   ^^    ^      ^    ^^   ^     ^
  ^^^ ^^^^  ^^^    ^^^  ^^^^ ^^^   ^^^
   |   ||    |  1   |    ||   |     |
        \\                 //
          \\    0        //    2
            \\         //
              ||  7  ||     3
              ||     ||
""",
}


# 命案现场：字符画里直接写着能查的东西，前端把这些词变成可以点的
CASE_SCENE = r"""
             _/\_
         ___|    |___
        |     灯     |
   窗  [ ]  1    2   |
        |    尸体    |   ~
        |___门闩_____|
    ~     |  楼梯  |        ~
          |    0   |
          |  3   4 |    ~
     ~   /__________\        ~
   ___/\/\/ 5   塔下  \/\/\____  7
  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~
"""


# 每个人一张脸，问话时用
FACES: dict[str, str] = {
    "helga": " _____\n|_____|\n( o o )\n |  - |\n/|=*==|\\",
    "vex": "  ___\n /~~~\\\n( - o )\n \\ ~ /\n /| |\\",
    "rook": "  ,,,\n (___)\n( ¬ ¬ )\n \\ _ /\n  /|\\",
    "orsa": "   ^\n  /_\\\n( - - )\n |___|\n / + \\",
    "mira": "  @@@\n @   @\n( o o )\n \\ u /\n  )_(",
    "dorran": "  ___\n [___]\n( . . )\n  {=}\n (___)",
    "pip": "\n  ,^,\n ( O O )\n  \\ o /\n   |_|",
    "greybeard": "  ___\n ( - - )\n  {{{\n  {{{\n   v",
}


def dw(s: str) -> int:
    """显示宽度：全角/宽字符算 2。"""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in s)


def pad(s: str, width: int) -> str:
    return s + " " * max(0, width - dw(s))


def scene(w: World) -> tuple[str, list[str]]:
    """当前地点的场景字符画 + 图例行。"""
    here = w.player.location
    tpl = (CASE_SCENE if w.case is not None and here == "lighthouse" else SCENES.get(here, "\n   0\n")).strip("\n")
    people = sorted(w.npcs_at(here), key=lambda n: n.id)
    items = [i for i in w.items.values() if i.holder == here and not i.hidden]
    fill = {"0": "@"}
    for slot, n in zip("123456", people):
        fill[slot] = LETTER.get(n.id, n.name[0])
    for slot, _ in zip("789", items):
        fill[slot] = "*"
    art = "".join(fill.get(ch, " ") if ch.isdigit() else ch for ch in tpl)

    legend = ["@ 你"]
    for n in people:
        legend.append(f"{LETTER.get(n.id, '?')} {n.name}（{n.role}）")
    for i in items:
        legend.append(f"* {i.desc}")
    return art, legend


def town_map(w: World) -> str:
    """全城地图。每个地点下方标出在那里的人（@ 是你）。"""
    rows, cols = 15, 64
    grid: list[list[str | None]] = [[" "] * cols for _ in range(rows)]

    def put(r: int, c: int, text: str) -> None:
        for ch in text:
            if c >= cols:
                break
            grid[r][c] = ch
            if dw(ch) == 2 and c + 1 < cols:
                grid[r][c + 1] = None  # 被宽字符占掉的第二格
                c += 1
            c += 1

    pos = {"road": (0, 25), "temple": (5, 2), "market": (5, 25), "tavern": (5, 46),
           "slums": (10, 2), "harbor": (10, 25), "lighthouse": (10, 46)}
    width = {k: dw(f"[{ORDER.index(k) + 1} {w.locations[k].name}]") for k in pos}

    def hline(r: int, a: str, b: str) -> None:
        start = pos[a][1] + width[a] + 1
        end = pos[b][1] - 1
        put(r, start, "-" * max(0, end - start))

    def vline(a: str, b: str, col: int) -> None:
        for r in range(pos[a][0] + 2, pos[b][0]):
            put(r, col, "|")

    vline("road", "market", pos["market"][1] + 3)
    vline("market", "harbor", pos["market"][1] + 3)
    vline("temple", "slums", pos["temple"][1] + 3)
    hline(5, "temple", "market")
    hline(5, "market", "tavern")
    hline(10, "slums", "harbor")
    hline(10, "harbor", "lighthouse")
    put(13, 0, " ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~  ~")
    put(14, 22, "（雾港 · 任意两地之间走一趟都要 1 小时）")

    for loc, (r, c) in pos.items():
        name = w.locations[loc].name
        put(r, c, f"[{ORDER.index(loc) + 1} {name}]")
        who = ["@"] if w.player.location == loc else []
        who += [LETTER.get(n.id, "?") for n in sorted(w.npcs_at(loc), key=lambda n: n.id)]
        if who:
            put(r + 1, c + 1, " ".join(who))

    lines = ["".join(ch for ch in row if ch is not None).rstrip() for row in grid]
    return "\n".join(lines)
