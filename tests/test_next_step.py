"""下一步做什么：decide 只看给它的现状；look 从真书里取现状，每一步都走一遍。"""

import builders
import pytest
from conftest import make_service

from novel_platform import next_step
from novel_platform.next_step import CardNow, decide
from novel_platform.storage import chapterstore, drafts, kinds, route, stage_end

CARD = {"id": "a" * 12, "title": "过江"}


@pytest.mark.parametrize(
    ("now", "kind", "said"),
    [
        ({"busy": "升级为卷", "asking": True, "to_write": 1}, "answer", "升级为卷停着，等你选"),
        ({"busy": "写第 3 章", "to_write": 4}, "busy", "正在写第 3 章"),
        ({"busy": "想这一章写什么", "draft": "chapter"}, "busy", "正在想这一章写什么"),
        ({"draft": "stage", "to_write": 1}, "answer", "阶段卡等你定"),
        ({"draft": "turn", "in_stage": True}, "answer", "转折点怎么选等你定"),
        ({"to_write": 3, "in_stage": True, "finished": True}, "write", "第 3 章"),
        ({}, "stage", "定「过江」的阶段卡"),
        ({"in_stage": True, "next_no": 4}, "chapter", "第 4 章写什么"),
        ({"in_stage": True, "finished": True}, "next_card", "下一张"),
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
    assert kind() == "stage"
    stage = builders.do(tmp_path, nid, route.add_stage, card, {"name": "过桥"}, route.USER)
    assert next_step.look(svc, nid)["label"] == "定第 1 章"
    builders.do(tmp_path, nid, drafts.put, card, drafts.CHAPTER, {"ideas": []}, stage_id=stage)
    assert kind() == "answer"
    builders.do(tmp_path, nid, lambda s: drafts.drop(s, drafts.of_card(s, card)["id"]))
    chapter = builders.planned_chapter(tmp_path, nid, card, story="过桥")
    assert kind() == "write"
    chapterstore.write_chapter_partial(tmp_path, nid, card, "过桥", "正", chapter_id=chapter)
    assert kind() == "write"
    chapterstore.finish_chapter(tmp_path, nid, card, chapter, "过桥", "正文")
    assert next_step.look(svc, nid)["label"] == "定第 2 章"
    builders.do(tmp_path, nid, stage_end.end_stage, stage)
    assert kind() == "stage"
    builders.do(tmp_path, nid, stage_end.end_card, card)
    assert kind() == "next_card"
    other = builders.card(tmp_path, nid)
    assert next_step.look(svc, nid)["target"] == f"card:{other}"  # 最近动过的那张
    assert kind(card_id=card) == "next_card"


def test_the_next_chapter_is_numbered_through_the_whole_book(tmp_path):
    svc, _ = make_service(tmp_path, [])
    nid = builders.book(svc.root)
    first, second = builders.card(tmp_path, nid), builders.card(tmp_path, nid)
    for card in (first, second, second):
        builders.chapter(tmp_path, nid, card)
        builders.do(tmp_path, nid, route.add_stage, card, {}, route.USER)
    assert [next_step.look(svc, nid, x)["label"] for x in (first, second)] == ["定第 2 章", "定第 4 章"]
