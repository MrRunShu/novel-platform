"""世界观补完用上现在的系统：起草回复里的【结构建议】【金手指】块、人物状态的待确认。指导文件用真实的，模型是假的。"""

import json
import logging

import pytest
from conftest import FakeChat
from test_flow_graph import SAVE, reply
from test_service_flow import ANSWER_IDEA, REAL_GUIDE, WORLD

from novel_platform.llm.parsing import parse_draft, split_extras
from novel_platform.service import Service
from novel_platform.storage import abilities, ability_proposal, docs, lines, novels, pending, resources, undo
from novel_platform.storage.models import PersonState

CAST = "【未分配】\n## 罗兰\n标签：主角\n\n商人，怀里总揣着一块旧怀表。"
WORLD_DOC = "【世界观】\n贝克兰德：北方的大都市\n【能力与规则】\n力量来自星象，代价是寿命。"
SYSTEM_OPS = {
    "summary": "按作者说的搭一个两档的星象体系",
    "ops": [
        {
            "op": "add",
            "parent": "root",
            "kind": "system",
            "data": {
                "name": "星象",
                "layers": [{"name": "阶"}],
                "items": [{"name": "见习", "text": "能感知星光"}, {"name": "正式", "text": "能借星光"}],
            },
        }
    ],
}


@pytest.fixture(autouse=True)
def _clean_undo():
    undo._store.clear()
    yield
    undo._store.clear()


# 回应：说够了就起草，没问到的固定问题（真实指导文件里最多三个）都给原因
DONE = reply(skipped=[{"n": n, "reason": "作者已经说过了"} for n in (2, 3)])


def block(tag, data):
    return f"\n【{tag}】\n{json.dumps(data, ensure_ascii=False)}"


def book(tmp_path, responses=()):
    model = FakeChat(responses=list(responses))
    svc = Service(tmp_path, lambda: model, REAL_GUIDE)
    return svc, svc.create_novel("书"), model


def run_step(svc, nid, step):
    svc.start_flow(nid, WORLD, [step])
    svc.reply_flow(nid, WORLD, ANSWER_IDEA)
    return svc.reply_flow(nid, WORLD, SAVE)


def roland(svc, nid):
    (person,) = [p for f in docs.list_docs(svc.root, nid, svc.categories) for p in f.get("people", [])]
    return person["id"]


# ---- 解析：保留标签先切走 ----


def test_split_extras_cuts_reserved_blocks_and_keeps_the_rest():
    reply = '【世界观】\n正文\n【结构建议】\n{"a": 1}\n【能力与规则】\n概述\n【金手指】\n{"b": 2}'
    rest, extras = split_extras(reply, ("结构建议", "金手指"))
    assert extras == {"结构建议": '{"a": 1}', "金手指": '{"b": 2}'}
    assert "结构建议" not in rest and "金手指" not in rest
    assert parse_draft(reply, ["世界观", "能力与规则"], reserved=("结构建议", "金手指"))["docs"] == {
        "世界观": "正文",
        "能力与规则": "概述",
    }


def test_reserved_tags_never_become_new_files_in_a_faction_step():
    reply = CAST + block("金手指", {"资源": []})
    got = parse_draft(reply, ["未分配"], taken_names={"总纲", "未分配"}, reserved=("金手指",))
    assert list(got["docs"]) == ["未分配"] and "金手指" in got["extras"]
    assert "金手指" in parse_draft(reply, ["未分配"], taken_names={"总纲"})["docs"]  # 不声明保留就是旧行为


# ---- 能力与规则的结构建议 ----


def test_world_step_writes_the_overview_first_then_stores_the_structure_as_a_proposal(tmp_path):
    svc, nid, _ = book(tmp_path, [DONE, WORLD_DOC + block("结构建议", SYSTEM_OPS)])
    done = run_step(svc, nid, "world")
    assert done["done"] and len(done["results"]) == 2
    overview = docs.find_by_name(tmp_path, nid, "能力与规则", svc.categories)
    assert overview["text"] == "力量来自星象，代价是寿命。"
    assert abilities.get_abilities(tmp_path, nid)["systems"] == []  # 只是建议：没有直接落库
    got = ability_proposal.get(tmp_path, nid)
    assert got["summary"] == SYSTEM_OPS["summary"] and "新增体系「星象」" in got["points"][0]
    ability_proposal.accept(tmp_path, nid, svc.categories)  # 概述先落库，所以采纳时底稿没变
    assert [i["name"] for i in abilities.get_abilities(tmp_path, nid)["systems"][0]["items"]] == ["见习", "正式"]


def test_a_realistic_book_only_sets_the_realistic_flag(tmp_path):
    ops = {
        "summary": "现实向，只有一点超常",
        "ops": [{"op": "set", "id": "root", "fields": {"realistic": True, "supernatural": "主角的运气好得出奇"}}],
    }
    svc, nid, _ = book(tmp_path, [DONE, WORLD_DOC + block("结构建议", ops)])
    run_step(svc, nid, "world")
    ability_proposal.accept(tmp_path, nid, svc.categories)
    doc = abilities.get_abilities(tmp_path, nid)
    assert doc["realistic"] is True and doc["supernatural"] == "主角的运气好得出奇" and doc["systems"] == []


@pytest.mark.parametrize(
    "extra",
    [
        "\n【结构建议】\n不是 JSON",
        block("结构建议", {"summary": "", "ops": []}),
        block("结构建议", {"summary": "坏的", "ops": [{"op": "remove", "id": "不存在"}]}),
    ],
)
def test_a_bad_structure_block_is_only_logged_and_does_not_block_the_step(tmp_path, caplog, extra):
    svc, nid, _ = book(tmp_path, [DONE, WORLD_DOC + extra])
    with caplog.at_level(logging.WARNING):
        done = run_step(svc, nid, "world")
    assert done["done"] and len(done["results"]) == 2
    assert ability_proposal.get(tmp_path, nid) is None and "没能用上" in caplog.text
    assert docs.find_by_name(tmp_path, nid, "能力与规则", svc.categories)["text"] == "力量来自星象，代价是寿命。"


def test_a_step_without_extra_blocks_behaves_as_before(tmp_path):
    svc, nid, _ = book(tmp_path, [DONE, WORLD_DOC])
    done = run_step(svc, nid, "world")
    assert done["done"] and ability_proposal.get(tmp_path, nid) is None


# ---- 金手指 ----

GOLD = {
    "资源": [{"人物": "罗兰", "名称": "旧怀表", "说明": "每天只能倒转一分钟"}, {"人物": "路人", "名称": "无主之物"}],
    "状态": [{"人物": "罗兰", "项": "等级", "值": "见习"}, {"人物": "路人", "项": "等级", "值": "x"}],
}


def power_book(tmp_path, gold=GOLD):
    svc, nid, model = book(tmp_path, [DONE, CAST, DONE, CAST + block("金手指", gold)])
    run_step(svc, nid, "cast")
    return svc, nid, model


def test_the_gold_finger_block_proposes_a_pending_resource_and_a_pending_state_on_the_protagonist(tmp_path):
    svc, nid, _ = power_book(tmp_path)
    done = run_step(svc, nid, "power")
    assert done["done"]
    assert [f["name"] for f in docs.list_docs(tmp_path, nid, svc.categories) if f["kind"] == "faction"] == ["未分配"]
    sheet = resources.read_person_sheet(tmp_path, nid, roland(svc, nid))
    (res,) = sheet["resources"]  # 不存在的人物跳过
    assert (res["name"], res["note"], res["state"]) == ("旧怀表", "每天只能倒转一分钟", lines.PENDING)
    assert [(c["kind"], c["state"]) for c in res["changes"]] == [("获得", lines.PENDING)]
    assert sheet["states"] == [] and [(s["item"], s["value"], s["state"]) for s in sheet["pending_states"]] == [
        ("等级", "见习", lines.PENDING)
    ]
    # 待确认的不算数：不进当前状态，也不进给模型看的名单
    assert resources.current_states(tmp_path, nid, roland(svc, nid)) == []
    assert resources.people_summary(tmp_path, nid)[roland(svc, nid)] == {
        "line_ids": [],
        "resource_count": 0,
        "stance": "",
    }


def test_accepting_and_rejecting_the_proposed_state_and_resource(tmp_path):
    svc, nid, _ = power_book(tmp_path)
    run_step(svc, nid, "power")
    person = roland(svc, nid)
    sheet = resources.read_person_sheet(tmp_path, nid, person)
    state_id, res = sheet["pending_states"][0]["id"], sheet["resources"][0]
    pending.accept(tmp_path, nid, state_id)
    assert [(s["item"], s["value"]) for s in resources.current_states(tmp_path, nid, person)] == [("等级", "见习")]
    assert resources.read_person_sheet(tmp_path, nid, person)["pending_states"] == []
    pending.reject(tmp_path, nid, res["id"])
    assert resources.read_person_sheet(tmp_path, nid, person)["resources"] == []


def test_rejecting_a_pending_state_deletes_the_row(tmp_path):
    svc, nid, _ = power_book(tmp_path)
    run_step(svc, nid, "power")
    sheet = resources.read_person_sheet(tmp_path, nid, roland(svc, nid))
    pending.reject(tmp_path, nid, sheet["pending_states"][0]["id"])
    assert resources.read_person_sheet(tmp_path, nid, roland(svc, nid))["pending_states"] == []
    with novels.session(tmp_path, nid) as s:
        assert s.query(PersonState).count() == 0


def test_a_confirmed_state_stays_current_while_a_new_one_is_pending(tmp_path):
    svc, nid, _ = power_book(tmp_path)
    run_step(svc, nid, "power")
    person = roland(svc, nid)
    resources.set_state(tmp_path, nid, person, "立场", "中立")
    resources.set_state(tmp_path, nid, person, "立场", "站队", state=lines.PENDING)
    assert [s["value"] for s in resources.current_states(tmp_path, nid, person) if s["item"] == "立场"] == ["中立"]
    assert resources.people_summary(tmp_path, nid)[person]["stance"] == "中立"
    assert [
        s["value"] for s in resources.read_person_sheet(tmp_path, nid, person)["states"] if s["item"] == "立场"
    ] == ["中立"]


def test_no_protagonist_means_the_gold_finger_block_is_skipped_quietly(tmp_path, caplog):
    svc, nid, _ = book(
        tmp_path,
        [DONE, "【未分配】\n## 路人\n标签：配角\n\n无名" + block("金手指", {k: v[:1] for k, v in GOLD.items()})],
    )
    with caplog.at_level(logging.WARNING):
        done = run_step(svc, nid, "power")
    assert done["done"] and "设定里没有这个人物" in caplog.text
    (person,) = [p for f in docs.list_docs(tmp_path, nid, svc.categories) for p in f.get("people", [])]
    assert resources.read_person_sheet(tmp_path, nid, person["id"])["resources"] == []


def test_proposing_the_same_held_resource_twice_adds_no_second_change(tmp_path):
    svc, nid, _ = power_book(tmp_path)
    run_step(svc, nid, "power")
    person = roland(svc, nid)
    resources.propose_held(tmp_path, nid, person, "旧怀表", "别的说明")
    (res,) = resources.read_person_sheet(tmp_path, nid, person)["resources"]
    assert len(res["changes"]) == 1 and res["note"] == "每天只能倒转一分钟"


def test_gold_finger_with_wrong_shapes_is_ignored_without_failing_the_step(tmp_path):
    svc, nid, _ = power_book(tmp_path, gold={"资源": ["怀表", 3], "状态": "等级"})
    assert run_step(svc, nid, "power")["done"]
    sheet = resources.read_person_sheet(tmp_path, nid, roland(svc, nid))
    assert sheet["resources"] == [] and sheet["pending_states"] == []


# ---- 待确认的分发 ----


def test_the_pending_owner_table_has_all_three_pending_kinds():
    assert {m.__name__ for m in pending._OWNERS[resources]} == {"Resource", "ResourceChange", "PersonState"}
