"""G02：舞台加载检查、事实表达式、V/R/K/D 投影。20 个正例 + 20 个以上负例。"""

import json

import pytest

from loki.narrative.env import NarrativeEnv
from loki.narrative.host import RuleHost
from loki.narrative.project import entropy, reachable
from loki.narrative.stage import PACKS_DIR, StagePack, lint, list_stages, load_stage, parse, structure_signature

ALL = list_stages()


@pytest.mark.parametrize("stage", ALL)
def test_every_stage_loads_and_projects(stage):
    h = RuleHost(stage, 3, "wanderer")
    for _ in range(4):
        if not h.done:
            h.step()
    p = h.project()
    assert set("VRKD") <= set(p) and h.faults == []
    ids = {e.id for e in h.loki.memory.chronicle}
    assert all(r in ids for d in p["D"] for r in d["refs"])  # 引用必须能解析
    assert h.project() == p  # 投影幂等
    before = h.digest()
    h.project(), h.view("director"), h.view("player"), h.view("teacher")
    assert h.digest() == before  # 只读


def raw(stage="archive_room"):
    return json.loads((PACKS_DIR / f"{stage}.json").read_text(encoding="utf-8"))


def broken(edit, stage="archive_room"):
    d = raw(stage)
    edit(d)
    try:
        return lint(StagePack.model_validate(d))
    except ValueError as e:
        return [str(e)]


OPP = {"id": "x", "beat": "setup", "text": "x"}
BAD = {
    "导演写真相": lambda d: d["opportunities"].append({**OPP, "do": ["truth()=heir"]}),
    "导演写信念": lambda d: d["opportunities"].append({**OPP, "do": ["knows(player,ink)=true"]}),
    "导演写信任": lambda d: d["opportunities"].append({**OPP, "do": ["trust(ines,player)+=3"]}),
    "导演挪动玩家": lambda d: d["opportunities"].append({**OPP, "do": ["at(player)=yard"]}),
    "导演挪动角色": lambda d: d["opportunities"].append({**OPP, "do": ["at(ines)=yard"]}),
    "导演变出物资": lambda d: d["opportunities"].append({**OPP, "do": ["has(player,lamp)+=1"]}),
    "导演免债": lambda d: d["opportunities"].append({**OPP, "do": ["owes(ines,player)=true"]}),
    "导演替人许诺": lambda d: d["opportunities"].append({**OPP, "do": ["promise(ines,player)=open"]}),
    "导演写结论": lambda d: d["opportunities"].append({**OPP, "do": ["concluded()=truth"]}),
    "放开公共谓词": lambda d: d.update(circumstance=["trust"]),
    "规则改真相": lambda d: d.setdefault("rules", []).append({"id": "r", "at": 3, "do": ["truth()=heir"]}),
    "动作改线索内容": lambda d: d.setdefault("actions", []).append({"id": "a", "do": ["obs(ink)=blue"]}),
    "手写真相": lambda d: d["init"].append("truth()=heir"),
    "动作直接改票": lambda d: d.setdefault("actions", []).append({"id": "a", "do": ["group.member(ines,ines)=true"]}),
    "不存在的实体": lambda d: d["init"].append("at(nobody)=hall"),
    "类型不符": lambda d: d["init"].append("at(hall)=hall"),
    "参数个数不对": lambda d: d["init"].append("trust(ines)=1"),
    "未声明谓词": lambda d: d["init"].append("mood(ines)=1"),
    "看不懂的表达式": lambda d: d["init"].append("ines likes you"),
    "不可解": lambda d: [d["clues"].pop(k) for k in ("desk", "seen")],
    "线索属性缺失": lambda d: d["clues"]["ink"].update(attr="smell"),
    "机会凭空解决难处": lambda d: d["opportunities"].append({**OPP, "do": ["needs(ines,lamp)=false"]}),
    "机会决定目标结果": lambda d: [d["predicates"].update(calm=["bool"]) if "predicates" in d else d.update(predicates={"calm": ["bool"]}),
                          d.update(circumstance=["calm"]), d["goals"]["quiet"].update(done=["calm()"]),
                          d["opportunities"].append({**OPP, "do": ["calm()=true"]})],
    "机会借规则洗权限": lambda d: [d.update(predicates={"crisis": ["bool"]}, circumstance=["crisis"]),
                          d.setdefault("rules", []).append({"id": "r", "if": ["crisis()"], "do": ["trust(ines,player)=9"]}),
                          d["opportunities"].append({**OPP, "do": ["crisis()=true"]})],
    "机会隔两层规则洗权限": lambda d: [d.update(predicates={"a": ["bool"], "b": ["bool"]}, circumstance=["a", "b"]),
                            d.setdefault("rules", []).extend([{"id": "r1", "if": ["a()"], "do": ["b()=true"]},
                                                              {"id": "r2", "if": ["b()"], "do": ["knows(player,ink)=true"]}]),
                            d["opportunities"].append({**OPP, "do": ["a()=true"]})],
    "机会前提读真相": lambda d: d["opportunities"].append({**OPP, "if": ["truth()=heir"], "do": ["lull()=true"]}),
    "机会前提读线索内容": lambda d: d["opportunities"].append({**OPP, "if": ["obs(ink)=blue"], "do": ["lull()=true"]}),
    "目标没有主人": lambda d: d["goals"]["quiet"].update(owner="ghost"),
    "动作库没有": lambda d: d["use"].append("teleport"),
    "多余字段": lambda d: d.update(director_can_do_anything=True),
}


@pytest.mark.parametrize("name", BAD)
def test_bad_stage_is_refused(name):
    assert broken(BAD[name]), name


def test_near_duplicates_are_measured():
    from loki.narrative.stage import similarity
    from loki.training.dataset import SIMILAR
    d = raw()
    d["init"].append("trust(tomas,ines)=1")
    d["entities"]["place"]["shed"] = "空房间"
    twin = StagePack.model_validate(d)
    assert structure_signature(twin) != structure_signature(load_stage("archive_room"))  # 签名抓不到
    assert similarity(twin, load_stage("archive_room")) > SIMILAR  # 相似度抓得到
    assert similarity(load_stage("archive_room"), load_stage("lantern_fair")) < 0.3


def test_structures_are_distinct():
    sigs = [structure_signature(load_stage(s)) for s in ALL]
    assert len(set(sigs)) == len(sigs)


def test_renaming_does_not_change_signature():
    """换皮（改名字、改显示文字）得到同一个签名，所以换皮故事藏不住。"""
    text = (PACKS_DIR / "archive_room.json").read_text(encoding="utf-8")
    for a, b in (("ines", "zora"), ("tomas", "quim"), ("stacks", "vault"), ("lamp", "torch"), ("你", "旅人")):
        text = text.replace(a, b)
    d = json.loads(text)
    d["id"] = d["family"] = "reskin"
    assert structure_signature(StagePack.model_validate(d)) == structure_signature(load_stage("archive_room"))


@pytest.mark.parametrize("text,want", [
    ("at(ada)=deck", ("at", ("ada",), "=", "deck")), ("!knows(self,$c)", ("knows", ("self", "$c"), "!=", True)),
    ("trust(a,b)>=-2", ("trust", ("a", "b"), ">=", -2)), ("pressure()=?", ("pressure", (), "=", None)),
    ("has(self,$r)-=1", ("has", ("self", "$r"), "-=", 1))])
def test_parse(text, want):
    assert tuple(parse(text)) == want


def test_unknown_is_not_false():
    h = RuleHost("long_haul", 1)
    assert h.val("needs", ("cai", "patch")) is None
    assert h.test(parse("needs(cai,patch)=?")) and not h.test(parse("needs(cai,patch)=false"))


def test_knowledge_comes_only_from_evidence():
    h = RuleHost("archive_room", 1)
    k0 = h.project()["K"]
    assert k0["alive"] == k0["initial"] == 4 and k0["entropy_bits"] == 2.0
    ink = next(g for g in h.st.groundings["player"] if g.id == "move(stacks)")
    h.step(ink)
    h.step("examine(ink)")
    assert h.project()["K"]["alive"] == 2
    ev = [e for e in h.scope.evidence.values() if e.owner == "player" and e.claim.key[0] == "knows"]
    assert len(ev) == 1 and ev[0].source in h.scope.events


def test_repeated_evidence_adds_no_information():
    """解谜负控制：墨迹和吸墨纸指向同一个属性，第二条信息增益为 0。"""
    h = RuleHost("archive_room", 1)
    h.step("examine(blot)")
    a = len(h.alive("player"))
    h.step("move(stacks)")
    h.step("examine(ink)")
    assert len(h.known_clues("player")) == 2 and len(h.alive("player")) == a == 2


def test_testimony_never_eliminates_hypotheses():
    h = next(x for x in (RuleHost("false_alibi", s) for s in range(20)) if x.val("truth", ()) == "silas_h")
    h.step("ask(silas,time)")
    assert h.val("heard", ("player", "time")) == "late" and len(h.alive("player")) == 4


def test_reachability_separates_alone_and_together():
    h = RuleHost("rope_team", 1)
    alone = reachable(h, ["camp2"], ["player"], 12)["camp2"]
    both = reachable(h, ["camp2"], list(h.pack.actors), 12)["camp2"]
    assert both is not None and (alone is None or alone >= both)
    assert both >= 3  # 先架绳、再开路（外生规则）、再搭棚
    assert reachable(h, ["camp2"], ["player"], 1)["camp2"] is None


def test_entropy_not_applicable():
    assert entropy(0) is None and entropy(1) == 0.0
    assert RuleHost("long_haul", 1).project()["K"]["entropy_bits"] is None


def test_intentional_wait_is_not_a_stall():
    e = NarrativeEnv("ferry_wait", 2, "refuser")
    for _ in range(7):
        e.tick("wait")
        assert "stall" not in e.reasons
    assert e.host.scope.arcs["cross"].status.value == "suspended"


def test_time_loop_resets_world_but_keeps_memory():
    """Continuity Contract：物理状态回到开局，玩家记得的事和历史都还在。"""
    h = RuleHost("loop_inn", 3)
    h.step("move(cellar2)")
    h.scope.facts[("trust", ("boyo", "player"))] = 5  # 夹具：让伙计肯说
    h.step("ask(boyo,drawer)")
    n = len(h.scope.events)
    assert h.val("knows", ("player", "drawer")) is True
    while h.tick < 9:
        h.step("wait")
    assert h.val("at", ("player",)) == "lobby" and h.val("clock.epoch", ()) == 1
    assert h.val("knows", ("player", "drawer")) is True and len(h.scope.events) > n


def test_group_contract_dissent_and_threshold():
    """Decision Contract：异议者仍是成员；没到门槛就没有结果。"""
    split = 0
    for seed in range(12):
        h = RuleHost("jury_room", seed, "refuser")
        while h.tick < 5:
            h.step("wait")
        votes = {h.val("decision.vote", ("verdict", a)) for a in ("foss", "lena", "karl")} - {None}
        assert h.val("decision.result", ("verdict",)) is None  # 玩家没投，全体一致就不可能成立
        split += len(votes) == 2
    assert split
    assert all(h.val("group.member", ("jury", a)) for a in ("foss", "lena", "karl", "player"))
