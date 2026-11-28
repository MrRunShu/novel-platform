"""设定里的"项"能被单独引用：doc_items 的规则、parse_need、规划名单每项一条、校验、项被删的警告、写章只拼那一项。"""

import json

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, plan_reply
from test_service_flow import ANSWER_CARD, CARD, DONE, vol_scope

from novel_platform.writing import bundle
from novel_platform.planning import plan_card
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.llm.parsing import parse_card_plan
from novel_platform.service import Service
from novel_platform.storage import cardplan, docs, plan, refs

WORLD = "贝克兰德：北方的大都市，终年有雾。\n- **威廉姆斯街**：旧书店扎堆的老街\nTrinity: 英文冒号也认\n没有冒号的一行\n## 标题：不算\n贝克兰德：重复的名字取第一个"


def test_doc_items_rules():
    assert docs.doc_items(WORLD) == [
        {"name": "贝克兰德", "text": "北方的大都市，终年有雾。"},
        {"name": "威廉姆斯街", "text": "旧书店扎堆的老街"},
        {"name": "Trinity", "text": "英文冒号也认"},
    ]
    assert docs.doc_items("（待定）\n\n只有一行文字") == []
    assert docs.doc_items("* 星历：以月为年\n时间：下午：三点") == [
        {"name": "星历", "text": "以月为年"},
        {"name": "时间", "text": "下午：三点"},  # 取第一个冒号
    ]
    assert docs.item_exists(WORLD, "威廉姆斯街") and not docs.item_exists(WORLD, "标题")


def test_parse_need_accepts_items_only_on_settings_and_parse_ref_still_refuses_them():
    assert docs.parse_need("doc:abcdefghijkl#贝克兰德") == ("doc", "abcdefghijkl", "贝克兰德")
    assert docs.parse_need("person:abcdefghijkl") == ("person", "abcdefghijkl", None)
    for bad in ("faction:abcdefghijkl#项", "doc:abcdefghijkl#", "scene:abcdefghijkl", "", None, 3):
        with pytest.raises(InvalidInput):
            docs.parse_need(bad)
    with pytest.raises(InvalidInput):  # 读写撤销的通用入口不认 #，免得一项的内容覆盖整份设定
        refs.parse_ref("doc:abcdefghijkl#贝克兰德")


# ---- 一本有"世界观"、两个派系的书 ----


@pytest.fixture
def world(tmp_path):
    model = FakeChat(responses=[])
    svc = Service(tmp_path, lambda: model, GUIDE, plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    docs.write_doc(tmp_path, nid, docs.find_by_name(tmp_path, nid, "总纲", svc.categories)["id"], "全书的方向。")
    doc = docs.create_doc(tmp_path, nid, "世界设定", "世界观", WORLD, svc.categories)
    north = docs.create_faction(tmp_path, nid, "北境", svc.categories)
    docs.write_faction(
        tmp_path, nid, north["id"], "北境是北方的联盟。后面的话不进名单。\n\n## 罗兰\n标签：主角\n\n商人"
    )
    return svc, nid, doc, model


def _settings(svc, nid):
    return {e["label"]: e for e in plan_card.roster(svc.root, nid, svc.categories)["settings"]}


def test_the_roster_lists_every_world_item_and_each_faction_and_keeps_other_docs_whole(world):
    svc, nid, doc, _ = world
    settings = _settings(svc, nid)
    assert "世界观" not in settings  # 整份换成每项一条
    assert settings["贝克兰德"] == {
        "label": "贝克兰德",
        "ref": f"doc:{doc['id']}#贝克兰德",
        "text": "北方的大都市，终年有雾。",
    }
    assert settings["威廉姆斯街"]["ref"] == f"doc:{doc['id']}#威廉姆斯街"
    assert settings["总纲"]["ref"].startswith("doc:") and "#" not in settings["总纲"]["ref"]
    north = settings["北境"]
    assert north["ref"].startswith("faction:") and "罗兰" not in north["text"] and "后面的话" in north["text"]


def test_a_world_item_with_a_factions_name_is_dropped_in_favour_of_the_faction(world, caplog):
    svc, nid, doc, _ = world
    docs.write_doc(svc.root, nid, doc["id"], WORLD + "\n北境：这一项和派系重名")
    settings = _settings(svc, nid)
    assert settings["北境"]["ref"].startswith("faction:")
    assert "和派系重名" in caplog.text


def test_the_plan_check_accepts_item_names_and_the_whole_docs_that_are_not_split(world):
    svc, nid, _doc, _ = world
    names = {k: v["ref"] for k, v in _settings(svc, nid).items()}
    plan_text = json.loads(plan_reply(3))
    plan_text["章表"][0]["需要的设定"] = [
        {"类型": "设定", "名称": "贝克兰德"},
        {"类型": "设定", "名称": "总纲"},
        {"类型": "设定", "名称": "北境"},
    ]
    got = parse_card_plan(json.dumps(plan_text, ensure_ascii=False), {"设定": names, "人物": {}})
    assert got["chapters"][0]["needs"] == [names["贝克兰德"], names["总纲"], names["北境"]]
    plan_text["章表"][0]["需要的设定"] = [{"类型": "设定", "名称": "世界观"}]  # 整份世界观不在名单里了
    with pytest.raises(Exception, match="「世界观」不在名单里"):
        parse_card_plan(json.dumps(plan_text, ensure_ascii=False), {"设定": names, "人物": {}})


def _card_with_needs(svc, nid, needs):
    vol = plan.first_volume(svc.root, nid)
    card = plan.new_card_id(svc.root, nid)
    plan.add_card(svc.root, nid, card, "", "# 卡\n\n正文", volume=vol)
    chapter = plan.add_planned_chapter(svc.root, nid, card, volume=vol)["id"]
    plan.update_chapter(svc.root, nid, card, chapter, {"needs": needs}, volume=vol)
    return vol, card, chapter


def test_needs_with_items_are_stored_shown_by_item_name_and_warn_when_the_item_is_deleted(world):
    svc, nid, doc, _ = world
    need = f"doc:{doc['id']}#贝克兰德"
    vol, card, _chapter = _card_with_needs(svc, nid, [need, need])  # 重复的去掉
    got = cardplan.read_plan(svc.root, nid, card, volume=vol)
    assert got["chapters"][0]["needs"] == [need] and got["chapters"][0]["missing_needs"] == []
    assert not any("被删掉" in w for w in got["warnings"])
    assert cardplan.expand_needs(svc.root, nid, [need]) == [{"ref": need, "name": "贝克兰德"}]
    docs.write_doc(svc.root, nid, doc["id"], "威廉姆斯街：还在")  # 项被删
    got = cardplan.read_plan(svc.root, nid, card, volume=vol)
    assert got["chapters"][0]["missing_needs"] == [need]
    assert any("需要的设定有的已经被删掉了" in w for w in got["warnings"])
    assert cardplan.expand_needs(svc.root, nid, [need]) == []


def test_a_need_pointing_at_a_missing_item_or_a_bad_shape_is_refused(world):
    svc, nid, doc, _ = world
    for bad, error in (
        (f"doc:{doc['id']}#不存在的项", NotFound),
        ("doc:abcdefghijkl", NotFound),
        ("doc:xx#a", InvalidInput),
    ):
        with pytest.raises(error):
            _card_with_needs(svc, nid, [bad])


def test_the_chapter_bundle_gets_only_the_named_item_and_whole_docs_still_work(world):
    svc, nid, doc, _ = world
    total = docs.find_by_name(svc.root, nid, "总纲", svc.categories)
    needs = [f"doc:{doc['id']}#威廉姆斯街", f"doc:{total['id']}", f"doc:{doc['id']}#没有这一项"]
    got = bundle._needed_settings(svc.root, nid, needs, svc.categories, "c" * 12)
    assert got == [
        {"name": "威廉姆斯街", "text": "旧书店扎堆的老街"},
        {"name": "总纲", "text": "全书的方向。"},
    ]  # 这一项以外的内容一个字都不带；删掉的项跳过
    assert "贝克兰德" not in json.dumps(got, ensure_ascii=False)


def test_a_card_flow_plan_that_names_a_world_item_keeps_the_item_reference(world):
    svc, nid, doc, model = world
    reply = json.loads(plan_reply(3))
    reply["章表"][0]["需要的设定"] = [{"类型": "设定", "名称": "贝克兰德"}]
    model.refill(DONE, CARD, json.dumps(reply, ensure_ascii=False))
    scope = vol_scope(svc.root, nid)
    svc.start_flow(nid, scope, ["card"])
    done = svc.reply_flow(nid, scope, ANSWER_CARD)
    vol = plan.first_volume(svc.root, nid)
    got = cardplan.read_plan(svc.root, nid, done["results"][0]["card_id"], volume=vol)
    assert got["chapters"][0]["needs"] == [f"doc:{doc['id']}#贝克兰德"] and got["warnings"] == []
    assert "贝克兰德：北方的大都市，终年有雾。" in model.calls[2][1]  # 名单里是每一项
