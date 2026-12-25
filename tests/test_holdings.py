"""金手指带来的资源和人物状态先存成待确认的（resources.propose_holdings，聊天工具 propose_holdings 走它），作者采纳才算数。"""

from conftest import CAST_GUIDE
from fake_models import FakeModels

from novel_platform.service import Service
from novel_platform.storage import docs, lines, novels, pending, resources
from novel_platform.storage.models import PersonState

GOLD = {
    "资源": [{"人物": "罗兰", "名称": "旧怀表", "说明": "每天只能倒转一分钟"}, {"人物": "路人", "名称": "无主之物"}],
    "状态": [{"人物": "罗兰", "项": "等级", "值": "见习"}, {"人物": "路人", "项": "等级", "值": "x"}],
}


def power_book(tmp_path):
    """主角派系里有罗兰、已经提过一次金手指的书。返回 (svc, nid, 罗兰的 id, 跳过的原因)。"""
    svc = Service(tmp_path, FakeModels(lambda: None), CAST_GUIDE)
    nid = svc.create_novel("书")
    faction = docs.find_by_name(tmp_path, nid, "主角派系", svc.categories)
    person = docs.add_person(tmp_path, nid, faction["id"], {"name": "罗兰", "tags": [], "body": "商人"})["id"]
    _, skipped = resources.propose_holdings(tmp_path, nid, svc.categories, GOLD["资源"], GOLD["状态"])
    return svc, nid, person, skipped


def test_holdings_are_pending_and_unknown_people_are_skipped_with_a_reason(tmp_path):
    _, nid, person, skipped = power_book(tmp_path)
    assert len(skipped) == 2 and all("设定里没有这个人物" in reason for reason in skipped)
    sheet = resources.read_person_sheet(tmp_path, nid, person)
    (res,) = sheet["resources"]
    assert (res["name"], res["note"], res["state"]) == ("旧怀表", "每天只能倒转一分钟", lines.PENDING)
    assert [(c["kind"], c["state"]) for c in res["changes"]] == [("获得", lines.PENDING)]
    assert sheet["states"] == [] and [(s["item"], s["value"], s["state"]) for s in sheet["pending_states"]] == [
        ("等级", "见习", lines.PENDING)
    ]
    # 待确认的不算数：不进当前状态，也不进给模型看的名单
    assert resources.current_states(tmp_path, nid, person) == []
    assert resources.people_summary(tmp_path, nid)[person] == {"line_ids": [], "resource_count": 0, "stance": ""}


def test_accepting_and_rejecting_the_proposed_state_and_resource(tmp_path):
    _, nid, person, _ = power_book(tmp_path)
    sheet = resources.read_person_sheet(tmp_path, nid, person)
    state_id, res = sheet["pending_states"][0]["id"], sheet["resources"][0]
    pending.accept(tmp_path, nid, state_id)
    assert [(s["item"], s["value"]) for s in resources.current_states(tmp_path, nid, person)] == [("等级", "见习")]
    assert resources.read_person_sheet(tmp_path, nid, person)["pending_states"] == []
    pending.reject(tmp_path, nid, res["id"])
    assert resources.read_person_sheet(tmp_path, nid, person)["resources"] == []


def test_rejecting_a_pending_state_deletes_the_row(tmp_path):
    _, nid, person, _ = power_book(tmp_path)
    sheet = resources.read_person_sheet(tmp_path, nid, person)
    pending.reject(tmp_path, nid, sheet["pending_states"][0]["id"])
    assert resources.read_person_sheet(tmp_path, nid, person)["pending_states"] == []
    with novels.session(tmp_path, nid) as s:
        assert s.query(PersonState).count() == 0


def test_a_confirmed_state_stays_current_while_a_new_one_is_pending(tmp_path):
    _, nid, person, _ = power_book(tmp_path)
    resources.set_state(tmp_path, nid, person, "立场", "中立")
    resources.set_state(tmp_path, nid, person, "立场", "站队", state=lines.PENDING)
    assert [s["value"] for s in resources.current_states(tmp_path, nid, person) if s["item"] == "立场"] == ["中立"]
    assert resources.people_summary(tmp_path, nid)[person]["stance"] == "中立"
    assert [
        s["value"] for s in resources.read_person_sheet(tmp_path, nid, person)["states"] if s["item"] == "立场"
    ] == ["中立"]


def test_proposing_the_same_held_resource_twice_adds_no_second_change(tmp_path):
    _, nid, person, _ = power_book(tmp_path)
    resources.propose_held(tmp_path, nid, person, "旧怀表", "别的说明")
    (res,) = resources.read_person_sheet(tmp_path, nid, person)["resources"]
    assert len(res["changes"]) == 1 and res["note"] == "每天只能倒转一分钟"


def test_the_pending_owner_table_has_all_three_pending_kinds():
    assert {m.__name__ for m in pending._OWNERS[resources]} == {"Resource", "ResourceChange", "PersonState"}
