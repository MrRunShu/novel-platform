"""一章一章写要存的东西：阶段卡和点上的格子、等作者定的建议（storage/drafts.py）、程序记的和作者定的怎么分。"""

import builders
import pytest
from sqlalchemy.exc import IntegrityError

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import changes, chapterstore, drafts, novels, route, seeds, shelf
from novel_platform.storage.models import Card, Chapter, Character, Draft, Seed, Step

CLEAN = {"done": True, "lost": [], "kept": []}
STAGE = {
    "name": "过江",
    "goal": "把货送到对岸",
    "situation": "桥断了",
    "pace": "紧凑",
    "end_when": "货到了",
    "refs": ["person:aaaaaaaaaaaa"],
    "turns": [{"text": "货是假的", "chapter_id": None}],
    "before": "谁也不信",
    "after": "信了船家",
    "ended": True,
}
POINT = {
    "event": "船家问他要名字",
    "kinds": ["关系", "他人视角"],
    "viewpoint": "船家",
    "aside": True,
    "turning": True,
    "advance": True,
    "noted": True,
}


class Book:
    def __init__(self, root) -> None:
        self.root, self.nid = root, builders.book(root)
        self.card = builders.card(root, self.nid)

    def do(self, act, *args, **kw):
        return builders.do(self.root, self.nid, act, *args, **kw)

    def stage(self, **cells) -> str:
        return self.do(route.add_stage, self.card, cells, route.AI)

    def step(self, stage_id, by=route.AI, **cells) -> str:
        return self.do(route.add_step, stage_id, {"event": "出事", **cells}, by)

    def read(self) -> route.Route:
        return self.do(route.read, self.card)

    def draft(self) -> dict | None:
        return self.do(drafts.of_card, self.card)

    def noted(self, model, obj_id) -> bool:
        return self.do(lambda s: s.get(model, obj_id).noted)


@pytest.fixture
def b(tmp_path):
    return Book(tmp_path)


# ---- 阶段卡和点的格子 ----


def test_the_new_cells_are_stored_and_read_back(b):
    stage = b.stage(**STAGE)
    b.step(stage, **POINT)
    found = b.read()
    assert {k: found.stages[0][k] for k in STAGE} == STAGE
    assert {k: found.steps[0][k] for k in POINT} == POINT


def test_what_nobody_filled_in_is_empty(b):
    b.step(b.stage())
    chapter = builders.planned_chapter(b.root, b.nid, b.card)
    person = builders.person(b.root, b.nid)
    found = b.read()
    empty = {
        "goal": "",
        "situation": "",
        "pace": "",
        "end_when": "",
        "refs": [],
        "turns": [],
        "before": "",
        "after": "",
    }
    assert {k: found.stages[0][k] for k in (*empty, "ended")} == {**empty, "ended": False}
    plain = {"kinds": [], "viewpoint": "", "aside": False, "turning": False, "advance": False, "noted": False}
    assert {k: found.steps[0][k] for k in plain} == plain
    with novels.session(b.root, b.nid) as s:
        card, row = s.get(Card, b.card), s.get(Chapter, chapter)
        assert (card.scenes, card.finished, row.people, row.ends_stage) == ([], False, [], False)
        assert s.get(Character, person).wants is None


@pytest.mark.parametrize(
    "cells", [{"pace": "轻松"}, {"turns": [{"text": ""}]}, {"turns": ["货是假的"]}, {"ended": "是"}], ids=str
)
def test_a_stage_refuses_what_does_not_fit(b, cells):
    stage = b.stage()
    with pytest.raises(InvalidInput):
        b.stage(**cells)
    with pytest.raises(InvalidInput):
        b.do(route.edit_stage, stage, cells, route.USER)


def test_a_point_refuses_an_unknown_kind_and_a_view_that_is_nobodys(b):
    stage = b.stage()
    with pytest.raises(InvalidInput, match="种类"):
        b.step(stage, kinds=["打架"])
    with pytest.raises(InvalidInput, match="谁的视角"):
        b.step(stage, kinds=["他人视角"])


def test_changing_only_one_of_kind_and_viewpoint_is_checked_against_the_other(b):
    step = b.step(b.stage(), viewpoint="船家")
    b.do(route.edit_step, step, {"kinds": ["他人视角"]}, route.USER)
    with pytest.raises(InvalidInput, match="谁的视角"):
        b.do(route.edit_step, step, {"viewpoint": ""}, route.USER)
    b.do(route.edit_step, step, {"kinds": ["日常"], "viewpoint": ""}, route.USER)
    assert b.read().steps[0]["kinds"] == ["日常"]


def test_a_turning_point_is_unwritten_again_once_its_chapter_is_deleted(b):
    chapter = builders.planned_chapter(b.root, b.nid, b.card)
    b.stage(turns=[{"text": "货是假的", "chapter_id": chapter}])
    assert b.read().stages[0]["turns"] == [{"text": "货是假的", "chapter_id": chapter}]
    chapterstore.delete_chapter(b.root, b.nid, b.card, chapter)
    assert b.read().stages[0]["turns"] == [{"text": "货是假的", "chapter_id": None}]


# ---- 程序记的，作者改过就算他定的 ----


def test_a_noted_point_becomes_the_authors_only_when_he_changes_it(b):
    step = b.step(b.stage(), **POINT)
    b.do(route.edit_step, step, {"result": "说了"}, route.AI)
    b.do(route.edit_step, step, {"event": POINT["event"]}, route.USER)
    assert b.noted(Step, step)
    b.do(route.edit_step, step, {"event": "船家认出了他"}, route.USER)
    assert not b.noted(Step, step)


def test_putting_a_noted_point_on_a_line_or_choosing_for_it_makes_it_the_authors(b):
    stage, line = b.stage(), builders.line(b.root, b.nid)
    lined, chosen = b.step(stage, noted=True), b.step(stage, noted=True)
    b.do(route.assign_line, [lined], line)
    b.do(route.choose, chosen, "说真名", route.AI)
    assert (b.noted(Step, lined), b.noted(Step, chosen)) == (False, True)
    b.do(route.choose, chosen, "说假名", route.USER)
    assert not b.noted(Step, chosen)


@pytest.mark.parametrize(
    "act",
    [
        lambda s, seed, chapter: seeds.edit(s, seed, what="刀鞘上的字"),
        lambda s, seed, chapter: seeds.close(s, seed, chapter),
        lambda s, seed, chapter: seeds.reopen(s, seed),
    ],
    ids=["edit", "close", "reopen"],
)
def test_a_noted_seed_becomes_the_authors_when_he_touches_it_and_undo_gives_it_back(b, act):
    chapter = builders.chapter(b.root, b.nid, b.card)
    seed = b.do(seeds.add, "刀柄上的字", chapter)
    b.do(lambda s: setattr(s.get(Seed, seed), "noted", True))
    with changes.recording(b.root, b.nid, who="user") as change:
        b.do(act, seed, chapter)
    assert not b.noted(Seed, seed)
    assert changes.undo(b.root, b.nid, change.id) == CLEAN
    assert b.noted(Seed, seed)


def test_the_noted_mark_alone_neither_blocks_an_undo_nor_asks_the_author(b):
    stage = b.stage()
    with changes.recording(b.root, b.nid, who="ai") as change:
        step = b.step(stage, noted=True)
    b.do(lambda s: setattr(s.get(Step, step), "noted", False))
    assert changes.undo(b.root, b.nid, change.id) == CLEAN
    assert b.read().steps == []


# ---- 等作者定的建议 ----


def test_a_draft_is_kept_replaced_and_dropped(b):
    assert b.draft() is None
    stage = b.stage()
    first = b.do(drafts.put, b.card, drafts.STAGE, {"goal": "过江"}, said=["短一点"], stage_id=stage)
    kept = b.draft()
    assert kept.pop("created")
    assert kept == {
        "id": first,
        "card_id": b.card,
        "kind": "stage",
        "body": {"goal": "过江"},
        "said": ["短一点"],
        "stage_id": stage,
    }

    other = builders.card(b.root, b.nid)
    b.do(drafts.put, other, drafts.CHAPTER, {"ideas": []})
    second = b.do(drafts.put, b.card, drafts.TURN, {"what": "货是假的"})
    now = b.draft()
    assert (now["id"], now["kind"], now["said"], now["stage_id"]) == (second, "turn", [], None)
    with pytest.raises(NotFound, match="定过或换掉"):  # 点的是换掉的那一份
        b.do(drafts.drop, first)
    b.do(drafts.drop, second)
    assert b.draft() is None
    assert b.do(drafts.of_card, other)["kind"] == "chapter"


def test_the_book_itself_refuses_a_second_draft_for_the_same_card(b):
    b.do(drafts.put, b.card, drafts.CHAPTER, {})
    with pytest.raises(IntegrityError):
        b.do(lambda s: s.add(Draft(id="a" * 12, card_id=b.card, kind="turn", body={})))
    assert b.draft()["kind"] == "chapter"


def test_a_refused_draft_leaves_the_old_one(b):
    old = b.do(drafts.put, b.card, drafts.CHAPTER, {})
    elsewhere = b.do(route.add_stage, builders.card(b.root, b.nid), {}, route.AI)
    with pytest.raises(InvalidInput):
        b.do(drafts.put, b.card, "volume", {})
    with pytest.raises(NotFound, match="阶段"):
        b.do(drafts.put, b.card, drafts.STAGE, {}, stage_id=elsewhere)
    with pytest.raises(NotFound, match="故事卡"):
        b.do(drafts.put, "a" * 12, drafts.CHAPTER, {})
    assert b.draft()["id"] == old


def test_a_draft_goes_with_its_card_and_with_its_stage(b):
    stage = b.stage()
    b.do(drafts.put, b.card, drafts.STAGE, {}, stage_id=stage)
    b.do(route.delete_stage, stage)
    assert b.draft() is None
    b.do(drafts.put, b.card, drafts.CHAPTER, {})
    shelf.delete_card(b.root, b.nid, b.card)
    assert b.draft() is None


def test_undoing_brings_no_settled_draft_back(b):
    settled = b.do(drafts.put, b.card, drafts.CHAPTER, {})
    with changes.recording(b.root, b.nid, who="user") as change:
        b.stage()
        b.do(drafts.drop, settled)
    newer = b.do(drafts.put, b.card, drafts.TURN, {})
    assert changes.undo(b.root, b.nid, change.id) == CLEAN
    assert (b.draft()["id"], b.read().stages) == (newer, [])


def test_a_waiting_draft_does_not_keep_a_change_from_being_undone(b):
    with changes.recording(b.root, b.nid, who="ai") as change:
        stage = b.stage()
        person = builders.character(b.root, b.nid)
    b.do(drafts.put, b.card, drafts.STAGE, {"refs": [person]}, stage_id=stage)
    assert changes.undo(b.root, b.nid, change.id) == CLEAN
    assert (b.draft(), b.read().stages) == (None, [])
