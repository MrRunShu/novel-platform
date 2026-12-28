"""他还没点头的：规划、写章读不到，聊天读得到；说过「逐条确认」的待处理要带上记号。撤掉定下的阶段卡，跟着它起草的一起收掉。"""

import builders
import pytest
from conftest import chat_tools
from review_kit import Book
from test_api_opening import Page
from test_outline import ideas_reply, stage_reply

from novel_platform import outline
from novel_platform.outline import material
from novel_platform.planning.world_text import world
from novel_platform.storage import (
    characters,
    drafts,
    entries,
    kinds,
    setting_changes,
    setting_edit,
    setting_view,
    timeline,
)
from novel_platform.storage.models import Entry, Stage

HERO = {"tier": "主角", "intro": "撑船的人", "identity": "渡口长大", "source": "ai", "pending": True}


@pytest.fixture
def nid(tmp_path):
    return builders.book(tmp_path)


def _make(root, nid):
    """没点头的一个主角、他的一项、一条底子、一条小规则，和一格改过的。"""

    def act(s):
        who = characters.create(s, "林默待定", **HERO)
        characters.add_item(s, who, "能力", "剑术", setting_changes.OPENING, value="剑术一级", pending=True)
        entries.create(s, kinds.PREMISE, "底子待定", intro="没点头的底子", source="ai", pending=True)
        old = entries.create(s, kinds.PREMISE, "老规矩", intro="原来的说法")
        setting_edit.propose(s, f"entry:{old}", {"intro": "改过的说法"})
        known = characters.create(s, "小满", tier="主角", intro="爱唱歌")
        characters.add_item(s, known, "能力", "暗器", setting_changes.OPENING, value="暗器一级", pending=True)
        ruled = entries.create(s, kinds.PREMISE, "桥", intro="一座桥")
        builders.rule(s, ruled, "没点头的规则", pending=True)

    builders.do(root, nid, act)


HIDDEN = ("林默待定", "剑术", "没点头的底子", "改过的说法", "暗器", "没点头的规则")


def test_planning_and_writing_do_not_see_them_and_the_chat_does(tmp_path, nid):
    _make(tmp_path, nid)
    card = builders.card(tmp_path, nid)
    chapter = builders.planned_chapter(tmp_path, nid, card)
    told = {
        "阶段卡": material.read(tmp_path, nid, card, None).text,
        "推演": builders.do(tmp_path, nid, lambda s: world(s, timeline.before_card(card), before=[]).text),
        "写章": builders.do(
            tmp_path, nid, lambda s: setting_view.read(s, setting_view.WRITE, timeline.before_chapter(chapter)).text()
        ),
    }
    for who, text in told.items():
        assert not [x for x in HIDDEN if x in text], who
        assert "原来的说法" in text and "爱唱歌" in text, who
    talk = builders.do(tmp_path, nid, lambda s: setting_view.read(s, setting_view.TALK, timeline.so_far(s)).text())
    assert all(x in talk for x in HIDDEN)


def test_what_he_took_of_a_new_person_is_seen_and_the_rest_is_not(tmp_path, nid):
    who = builders.do(tmp_path, nid, lambda s: characters.create(s, "林默", **HERO))
    offered = {"intro", "identity"}
    builders.do(tmp_path, nid, lambda s: setting_edit.decide_cells(s, who, True, {"intro"}, offered))
    card = builders.card(tmp_path, nid)
    text = material.read(tmp_path, nid, card, None).text
    assert "撑船的人" in text and "渡口长大" not in text


def test_what_the_deduction_brought_out_itself_is_still_seen(tmp_path, nid):
    builders.do(
        tmp_path, nid, lambda s: entries.create(s, kinds.PLACE, "白塔", source="ai", pending=True, from_step="x")
    )
    seen = builders.do(tmp_path, nid, lambda s: setting_view.read(s, setting_view.PLAN, timeline.OPENING).entries)
    assert [x["name"] for x in seen] == ["白塔"]


# ---- 逐条确认 ----


def _until(page, step):
    page.say("想写一个撑船人的故事")
    for _ in range(12):
        if page.svc.opening.look(page.nid)["step"] == step:
            return
        page.pick_first()
    raise AssertionError(page.svc.opening.look(page.nid)["step"])


@pytest.mark.parametrize("step", ["world_ok", "hero_ok"])
def test_what_he_wants_to_go_through_one_by_one_is_marked(tmp_path, step):
    page = Page(tmp_path)
    _until(page, step)
    page.answer("later")
    while page.svc.opening.look(page.nid)["step"]:
        page.pick_first()

    def pending():
        return [x for x in page.call("GET", "inbox") if x["id"].startswith("pending:")]

    [item] = pending()
    assert item["one_by_one"] is True
    ids = [x["id"] for g in item["groups"] for x in g["items"]]
    page.post("world/decide", verb="accept", refs=[f"x:{i}" for i in ids])
    assert pending() == []
    builders.do(tmp_path, page.nid, lambda s: entries.create(s, kinds.PLACE, "后来提的", source="ai", pending=True))
    [later] = pending()
    assert "one_by_one" not in later


# ---- 撤掉定下的阶段卡 ----


@pytest.mark.parametrize("first", [True, False])
@pytest.mark.parametrize("kind", ["chapter", "turn"])
def test_undoing_a_stage_takes_what_was_drafted_for_it_along(tmp_path, first, kind):
    b = Book(tmp_path)
    b.model.sides |= {"stage_card": stage_reply(), "chapter_ideas": ideas_reply("甲", "乙", "丙")}
    if first:
        b.do(lambda s: s.delete(s.get_one(Stage, b.stage)))
    else:
        b.write("一", ends_stage=True)
    outline.draft(b.svc, b.nid, b.card, "stage")
    b.wait()
    settled = b.act(b.items("idea:")[0], "yes", body={"goal": "他改过的目标"})
    if kind == "chapter":
        outline.draft(b.svc, b.nid, b.card, "chapter")
        b.wait()
    else:
        [*_, stage] = b.shape()["stages"]
        b.do(lambda s: drafts.put(s, b.card, drafts.TURN, {}, stage_id=stage["id"]))
    assert b.do(drafts.of_card, b.card)["kind"] == kind
    assert b.svc.undo_change(b.nid, settled["change_id"], confirm=True)["done"]
    back = b.do(drafts.of_card, b.card)
    assert back["kind"] == "stage" and back["body"]["goal"] == "他改过的目标"


def test_a_draft_without_a_stage_goes_when_the_first_stage_does(tmp_path):
    b = Book(tmp_path)
    b.model.sides |= {"stage_card": stage_reply()}
    b.do(lambda s: s.delete(s.get_one(Stage, b.stage)))
    outline.draft(b.svc, b.nid, b.card, "stage")
    b.wait()
    settled = b.act(b.items("idea:")[0], "yes")
    b.do(lambda s: drafts.put(s, b.card, drafts.CHAPTER, {}))
    b.svc.undo_change(b.nid, settled["change_id"])
    assert b.do(drafts.of_card, b.card)["kind"] == "stage"
    assert chat_tools and Entry
