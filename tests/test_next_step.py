"""下一步做什么：decide 只看给它的现状；look 从真书里取现状，每一步都走一遍。"""

import builders
import pytest
from conftest import make_service

from novel_platform import next_step
from novel_platform.next_step import CardNow, decide
from novel_platform.storage import cardstore, changes, chapterstore, deduction, kinds, novels

CARD = {"id": "a" * 12, "title": "过江"}


@pytest.mark.parametrize(
    ("now", "kind", "said"),
    [
        ({"busy": "推演「过江」", "asking": True, "to_write": 1}, "answer", "推演「过江」停着，等你选"),
        ({"busy": "写第 3 章", "to_write": 4}, "busy", "正在写第 3 章"),
        ({"plan_ready": True, "to_write": 1}, "answer", "分章方案等你采用"),
        ({"halfway": True, "to_write": 1, "unsplit": True}, "push", "接着推"),
        ({"to_write": 3, "unsplit": True}, "write", "第 3 章"),
        ({"unsplit": True}, "plan", "分成章"),
        ({}, "push", "推演「过江」"),
        ({"ended": True}, "next_card", "下一张"),
    ],
)
def test_on_a_card_the_first_unfinished_thing_comes_next(now, kind, said):
    step = decide(CardNow(**CARD, **now))
    assert step["kind"] == kind and said in step["text"]
    assert step["target"] == ("" if kind == "next_card" else f"card:{'a' * 12}")


def test_his_notes_come_first_but_wait_for_a_running_job():
    assert decide(CardNow(**CARD, to_write=2), notes=True)["kind"] == "notes"
    assert decide(CardNow(**CARD, busy="写第 1 章"), notes=True)["kind"] == "busy"


@pytest.mark.parametrize(
    ("world", "kind"), [("open", "world"), ("asking", "answer"), ("busy", "busy"), ("done", "first_card")]
)
def test_before_any_card_the_world_comes_first(world, kind):
    assert decide(None, world=world)["kind"] == kind


def test_a_real_book_goes_from_the_world_to_the_next_card(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = builders.book(svc.root, "")

    def kind(**kw):
        return next_step.look(svc, nid, **kw)["kind"]

    assert kind() == "world"
    builders.entry(tmp_path, nid, kinds.PLACE)
    assert kind() == "first_card"  # 没走开书，自己加了设定，也算定好了
    card = builders.card(tmp_path, nid)
    assert kind() == "push"
    builders.steps(tmp_path, nid, card, "桥断了")
    assert kind() == "plan"
    chapter = builders.planned_chapter(tmp_path, nid, card, story="过桥")
    assert kind() == "write"
    chapterstore.write_chapter_partial(tmp_path, nid, card, "过桥", "正", chapter_id=chapter)
    assert kind() == "write"
    chapterstore.finish_chapter(tmp_path, nid, card, chapter, "过桥", "正文")
    with novels.session(tmp_path, nid) as s:
        from novel_platform.storage import route

        route.set_chapters(s, card, {chapter: [route.read(s, card).steps[0]["id"]]})
    assert kind() == "push"  # 还没推到终点
    with changes.recording(tmp_path, nid, who="ai") as change:
        cardstore.set_card_endpoint(tmp_path, nid, card, "")
    with novels.session(tmp_path, nid) as s:
        deduction.create(s, change.id, card, "ask", {"ended": True})
        deduction.row(s, change.id).account = {"text": "推好了"}
    assert kind() == "next_card"
    other = builders.card(tmp_path, nid)
    assert next_step.look(svc, nid)["target"] == f"card:{other}"  # 最近动过的那张
    assert kind(card_id=card) == "next_card"
