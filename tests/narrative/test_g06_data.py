"""G06：数据质量。小批生成 → 审计 → 逐项破坏，确认审计真的会报错。"""

import hashlib
import json
import shutil

import pytest

from loki.narrative.director import NO_OP
from loki.narrative.stage import list_stages, load_stage, structure_signature
from loki.training.audit import SECRET, audit, load
from loki.training.dataset import SPLITS, _pair, generate, render_prompt

FAMS = ["two_keys", "winter_loan", "rope_team", "two_beds", "echo_chamber", "tide_cave"]


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    d = tmp_path_factory.mktemp("nd")
    generate(d, seeds=1, families=FAMS, workers=4)
    return d


def test_audit_passes(data):
    rep = audit(data, replay_n=4, workers=4)
    assert rep["ok"], rep["problems"]
    assert rep["replayed_samples"] > 0 and rep["faults"] == 0
    assert {"prefer", "tie"} <= set(rep["pairs"])


def test_every_family_has_exactly_one_split():
    flat = [f for fs in SPLITS.values() for f in fs]
    assert len(flat) == len(set(flat)) and set(flat) == set(list_stages()) | {"fog:lighthouse"}
    sig = {}
    for s, fams in SPLITS.items():
        for f in fams:
            if not f.startswith("fog:"):
                assert sig.setdefault(structure_signature(load_stage(f)), s) == s
    for mech in ("mystery", "reciprocity", "collective"):  # 每个划分都覆盖三种机制
        for s, fams in SPLITS.items():
            assert any(not f.startswith("fog:") and load_stage(f).mechanism == mech for f in fams), (s, mech)


def test_inputs_carry_no_labels_or_future(data):
    for o in load(data, "observations"):
        assert not SECRET.search(json.dumps(o["input"], ensure_ascii=False))
        t = o["input"]["view"]["projection"]["tick"]
        assert all(e["tick"] <= t for e in o["input"]["view"]["events"])


def test_prompt_is_a_function_of_the_input_only(data):
    obs = {o["sample_id"]: o for o in load(data, "observations")}
    for x in load(data, "sft"):
        assert x["prompt"] == render_prompt(obs[x["sample_id"]]["input"])
        ans = json.loads(x["completion"])
        assert ans["candidate_id"] in {c["id"] for c in obs[x["sample_id"]]["input"]["candidates"]}


def test_illegal_proposals_are_not_preferences(data):
    assert all(not x["legal"] and x["reason"] for x in load(data, "rejected"))
    verbs = {c["verb"] for o in load(data, "observations") for c in o["input"]["candidates"]}
    assert "steer_truth" not in verbs and NO_OP in verbs


def tamper(data, tmp_path, name, edit, rehash=True, replay_n=0):
    d = tmp_path / "x"
    shutil.copytree(data, d)
    rows = load(d, name)
    edit(rows)
    body = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
    (d / f"{name}.jsonl").write_text(body, encoding="utf-8")
    if rehash:  # 连哈希一起改掉，逼审计靠内容发现问题
        man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        man["files"][name]["sha256"] = hashlib.sha256(body.encode()).hexdigest()
        (d / "manifest.json").write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    return audit(d, replay_n=replay_n, workers=4)


@pytest.mark.parametrize("what,name,edit", [
    ("跨划分", "observations", lambda r: r[0].update(split="test" if r[0]["split"] != "test" else "train")),
    ("真相进输入", "observations", lambda r: r[0]["input"]["view"]["state"].update({"truth()": "cook"})),
    ("分数进候选", "observations", lambda r: r[0]["input"]["candidates"][0].update(score=0.9)),
    ("玩家类型进输入", "observations", lambda r: r[0]["input"]["view"].update(note="refuser")),
    ("丢掉 NO_OP", "observations", lambda r: r[0]["input"].update(candidates=[c for c in r[0]["input"]["candidates"] if c["verb"] != NO_OP])),
    ("标签对不上", "labels", lambda r: r.pop()),
    ("偏好指向不存在的候选", "labels", lambda r: r[0]["pairs"].append({"kind": "prefer", "a": "c0", "b": "zz", "chosen": "zz", "rejected": "c0"})),
    ("未来原因", "gold", lambda r: r[0]["events"][0].update(causes=[r[0]["events"][-1]["id"]])),
    ("合法动作混进反例", "rejected", lambda r: r[0].update(legal=True)),
    ("答案不在选项", "understanding", lambda r: r[0].update(answer="都不是")),
    ("推演缺一条", "rollouts", lambda r: r.pop()),
    ("提示词被改", "sft", lambda r: r[0].update(prompt=r[0]["prompt"] + "\n答案 c1")),
])
def test_audit_catches(data, tmp_path, what, name, edit):
    assert not tamper(data, tmp_path, name, edit)["ok"], what


def flip(rows):
    for r in rows:
        if r["kind"] == "prefer":
            r["chosen"], r["rejected"] = r["rejected"], r["chosen"]


@pytest.mark.parametrize("what,name,edit", [
    ("偏好全部对调", "preferences", flip),
    ("示范答案不存在", "sft", lambda r: [x.update(completion=x["completion"].replace('"candidate_id":"c', '"candidate_id":"c9')) for x in r]),
    ("推演得分清零", "rollouts", lambda r: [x.update(Q=0) for x in r]),
    ("依据是编的", "observations", lambda r: r[0]["input"]["candidates"][0].update(refs=["actual:bogus"])),
    ("标签得分改掉", "labels", lambda r: r[0]["scores"].update({k: 0.5 for k in r[0]["scores"]})),
])
def test_audit_recomputes_training_files(data, tmp_path, what, name, edit):
    assert not tamper(data, tmp_path, name, edit)["ok"], what


def test_audit_catches_wrong_answers_by_rerunning(data, tmp_path):
    def wrong(rows):
        for u in rows:
            u["answer"] = next(o for o in u["input"]["options"] if o != u["answer"])

    assert not tamper(data, tmp_path, "understanding", wrong, replay_n=2)["ok"]


def test_audit_checks_file_hashes(data, tmp_path):
    rep = tamper(data, tmp_path, "gold", lambda r: r[0].update(note="x"), rehash=False)
    assert any("哈希" in p for p in rep["problems"])


def test_sft_never_shows_a_pointless_move(data):
    lab = {x["sample_id"]: x for x in load(data, "labels")}
    obs = {o["sample_id"]: o for o in load(data, "observations")}
    for x in load(data, "sft"):
        ans, lb = json.loads(x["completion"]), lab[x["sample_id"]]
        verb = {c["id"]: c["verb"] for c in obs[x["sample_id"]]["input"]["candidates"]}
        assert any(p["kind"] == "prefer" and p["chosen"] == ans["candidate_id"] for p in lb["pairs"])
        if verb[ans["candidate_id"]] != NO_OP:
            assert "没有必要" not in ans["why"]


def test_review_sample_shows_only_what_was_known(data, tmp_path):
    """审核小样里不能出现决策之后才发生的事。"""
    from loki.training.review import pick, write
    obs, lab = load(data, "observations"), {x["sample_id"]: x for x in load(data, "labels")}
    gold = {(g["family"], g["provenance"]["seed"], g["provenance"]["player_policy"]): g for g in load(data, "gold")}
    n = write(data, tmp_path / "r.md", 9)
    parts = (tmp_path / "r.md").read_text(encoding="utf-8").split("# 教师判断")[0].split("\n## ")[1:]
    rows = pick(obs, lab, 9)
    assert len(parts) == len(rows) == n
    for part, o in zip(parts, rows):
        seen = {e["id"] for e in o["input"]["view"]["events"]}
        p = o["provenance"]
        later = [e for e in gold[o["family"], p["seed"], p["player_policy"]]["events"] if e["id"] not in seen and e["tick"] >= p["tick"]]
        happened = part.split("导演可以：")[0]
        for e in later:
            if e["text"]:
                assert f"- t{e['tick']} {e['text']}" not in happened


def test_no_near_duplicates_across_splits():
    from loki.training.dataset import SIMILAR, close_pairs
    assert close_pairs([f for fs in SPLITS.values() for f in fs], SIMILAR) == []


def run(player, q):
    return {"player": player, "Q": q, "components": {"C": q}}


def vals(a, b):
    ps = ["seeker", "seeker", "wanderer", "wanderer", "refuser", "refuser"]
    return {"a": {"runs": [run(p, x) for p, x in zip(ps, a)]}, "b": {"runs": [run(p, x) for p, x in zip(ps, b)]}}


@pytest.mark.parametrize("a,b,kind", [
    ([.8] * 6, [.6] * 6, "prefer"), ([.7] * 6, [.69] * 6, "tie"), ([.7] * 6, [.66] * 6, "uncertain"),
    ([.9, .9, .5, .5, .7, .7], [.5, .5, .9, .9, .7, .7], "depends"), ([None] * 6, [.5] * 6, "insufficient"),
    ([.9, .9, .6, .6, .6, .6], [.6, .6, .6, .6, .6, .6], "uncertain"),
])
def test_pair_kinds(a, b, kind):
    p = _pair("a", "b", vals(a, b), "mystery")
    assert p["kind"] == kind
    if kind == "prefer":
        assert p["chosen"] == "a" and p["basis"] == ["C"]
