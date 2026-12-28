"""一章一章写：阶段卡和点上的格子、等作者定的建议（storage/drafts.py）、程序记的和作者定的怎么分；
AI 起草阶段卡、这一章写什么、转折点，作者定了建章开写（outline 包）。"""

import json
import threading

import builders
import pytest
from conftest import FakeChat, FakeToolChat, ai_message
from fake_models import FakeModels
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from novel_platform import outline
from novel_platform.app import create_app
from novel_platform.errors import Conflict, InvalidInput, NotFound
from novel_platform.llm.client import load_prompt
from novel_platform.service import Service
from novel_platform.storage import (
    changes,
    chapterstore,
    characters,
    deduction,
    drafts,
    kinds,
    novels,
    route,
    seeds,
    shelf,
    timeline,
)
from novel_platform.storage.models import Card, Chapter, Character, Draft, Seed, Step
from novel_platform.writing import ending, write_chapter

CLEAN = {"done": True, "lost": [], "kept": []}
STAGE = {
    "name": "过江",
    "goal": "把货送到对岸",
    "situation": "桥断了",
    "pace": "紧凑",
    "ending": "货到了",
    "outcome": "办成了，但有代价",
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
        "ending": "",
        "outcome": "",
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
        assert s.get(Character, person).wants == []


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
    newer = b.do(drafts.put, b.card, drafts.STAGE, {})  # 阶段一撤，转折点、这一章写什么就轮不到定了，跟着丢掉
    assert changes.undo(b.root, b.nid, change.id) == CLEAN
    assert (b.draft()["id"], b.read().stages) == (newer, [])


def test_a_waiting_draft_does_not_keep_a_change_from_being_undone(b):
    with changes.recording(b.root, b.nid, who="ai") as change:
        stage = b.stage()
        person = builders.character(b.root, b.nid)
    b.do(drafts.put, b.card, drafts.STAGE, {"refs": [person]}, stage_id=stage)
    assert changes.undo(b.root, b.nid, change.id) == CLEAN
    assert (b.draft(), b.read().stages) == (None, [])


# ---- AI 起草，作者定 ----


def said(**cells) -> str:
    return json.dumps(cells, ensure_ascii=False)


LAST = {"上一阶段的结尾": "货进了水", "上一阶段的目标": "没办成，而且更糟"}


def stage_reply(**more) -> str:
    cells = {"名字": "过江", "处境": "桥断了", "阶段目标": "把货送到对岸", "节奏": "紧凑", "转折点": "货是假的"}
    return said(**{**cells, **more})


def idea(text: str, **more) -> dict:
    return {"写什么": text, "类型": ["麻烦"], "理由": "该写了", **more}


def ideas_reply(*ideas: str | dict) -> str:
    return said(建议=[idea(x) if isinstance(x, str) else x for x in ideas])


THREE = ideas_reply("去找船", "和船家喝酒", "被人盯上")
TURNING = said(
    出了什么事="开箱一看，货是石头",
    选法=[{"怎么选": "照送", "会怎样": "保住名声"}, {"怎么选": "掉头", "会怎样": "找得到真货，丢了买卖"}],
    名字=[{"名字": "老葛", "是什么": "发货的人"}],
)


class Desk(Book):
    """一本书，加上能起草的服务。model 是假模型，started 是定好一章以后开写时收到的 items。"""

    def __init__(self, root, monkeypatch) -> None:
        super().__init__(root)
        self.model = FakeChat(responses=[])
        self.model.sides |= {"stage_card": stage_reply(), "chapter_ideas": THREE, "turning_point": TURNING}
        self.model.sides["stage_turn"] = said(转折点="船家认得他", 来由="上一章")
        self.svc, self.started = Service(root, FakeModels(lambda: self.model)), []

        def start(service, novel_id, card_id, items, **kw):
            self.started.append((card_id, items))
            return {"id": "job"}

        monkeypatch.setattr(write_chapter, "start_writing", start)

    def finish(self, job: dict) -> dict:
        """等一件起草做完，返回这件活。"""
        assert self.svc.jobs.wait(job["id"], 30)
        return self.svc.jobs.read(self.nid, job["id"])

    def ask(self, kind: str, card: str | None = None, **kw) -> dict:
        """起草一份，返回它的 body。"""
        done = self.finish(outline.draft(self.svc, self.nid, card or self.card, kind, **kw))
        assert done["state"] == "done", done["error"]
        found = self.do(drafts.of_card, card or self.card)
        assert done["detail"]["draft_id"] == found["id"]
        return found["body"]

    def settle(self, card: str | None = None, **answer) -> dict:
        found = self.do(drafts.of_card, card or self.card)
        return outline.settle(self.svc, self.nid, found["id"], answer)

    def settle_all(self, card: str | None = None, **answer) -> dict:
        """定好，补成的那一段原样点「开始写」。"""
        self.finish(self.settle(card, **answer)["job"])
        return self.settle(card)

    def begin(self, card: str | None = None, **cells) -> str:
        """已经定下的一个阶段。"""
        given = {"name": "过江", "goal": "把货送到对岸", "pace": "紧凑", **cells}
        return self.do(route.add_stage, card or self.card, given, route.USER)

    def written(self, title: str, card: str | None = None, *, summary: str = "", people: list[str] = ()) -> str:
        """写完的一章，连写完以后记的。"""
        chapter = builders.chapter(self.root, self.nid, card or self.card, title=title, body=f"{title}的正文。")
        self.do(self._note, chapter, summary, list(people))
        return chapter

    @staticmethod
    def _note(s, chapter, summary, people):
        row = s.get(Chapter, chapter)
        row.summary, row.people = summary, people

    def wants(self, person: str, text: str, chapter: str) -> None:
        cells = [{"text": text, "chapter_id": chapter}]
        self.do(lambda s: setattr(s.get(Character, person.partition(":")[2]), "wants", cells))


@pytest.fixture
def d(tmp_path, monkeypatch):
    return Desk(tmp_path, monkeypatch)


def test_a_stage_card_is_drafted_changed_by_the_author_and_settled(d):
    chapter = d.written("出发")
    d.do(lambda s: seeds.add(s, "刀柄上的字", chapter))
    d.model.sides["stage_card"] = stage_reply(引用=["F1", "Z1"], 结尾="货到了", 上一阶段写完时="不该有")
    body = d.ask("stage")
    seed = builders.all_seeds(d.root, d.nid)[0]["id"]
    assert body.pop("made_from") and body.pop("fresh") == []
    assert body == {
        "name": "过江",
        "situation": "桥断了",
        "goal": "把货送到对岸",
        "pace": "紧凑",
        "ending": "货到了",
        "refs": [f"seed:{seed}", f"chapter:{chapter}"],
        "turns": [{"text": "货是假的", "chapter_id": None}],
        "before": "桥断了",
        "last_after": "",
        "last_ending": "",
        "last_outcome": "",
        "given": [],
    }
    d.settle(goal="把人送到对岸", situation="船沉了")
    [stage] = d.read().stages
    assert (stage["goal"], stage["before"], stage["refs"], stage["ended"]) == (
        "把人送到对岸",
        "船沉了",
        body["refs"],
        False,
    )
    assert d.draft() is None
    with pytest.raises(InvalidInput, match="还没写完"):
        outline.draft(d.svc, d.nid, d.card, "stage")


def test_a_slow_stage_has_no_turning_point_whoever_makes_it_slow(d):
    d.model.sides["stage_card"] = stage_reply(节奏="舒缓")
    assert d.ask("stage")["turns"] == []
    with pytest.raises(InvalidInput, match="舒缓"):
        outline.another_turn(d.svc, d.nid, draft_id=d.draft()["id"])
    d.model.sides["stage_card"] = stage_reply()
    assert d.ask("stage", wish="紧一点")["turns"]
    d.settle(pace="舒缓")
    assert d.read().stages[0]["turns"] == []


def test_the_next_stage_card_closes_the_last_one_or_ends_the_card(d):
    first = d.begin(before="谁也不信")
    d.do(route.edit_stage, first, {"ended": True}, route.USER)
    d.model.sides["stage_card"] = stage_reply(名字="上岸", 上一阶段写完时="信了船家", **LAST)
    body = d.ask("stage")
    assert "上一个阶段（写完了）" in d.model.asked("stage_card")[-1]
    assert (body["last_after"], body["before"]) == ("信了船家", "信了船家")
    waiting = d.draft()["id"]
    ended = d.settle(finish=True)
    assert d.do(lambda s: s.get(Card, d.card).finished)
    assert ([x["after"] for x in d.read().stages], d.draft()) == (["信了船家"], None)
    with pytest.raises(InvalidInput, match="已经结束"):
        outline.draft(d.svc, d.nid, d.card, "stage")
    with pytest.raises(NotFound, match="定过或换掉"):  # 同一份点了两下
        outline.settle(d.svc, d.nid, waiting, {})
    assert changes.undo(d.root, d.nid, ended["change_id"]) == CLEAN

    d.ask("stage")
    d.settle()
    assert [(x["name"], x["after"], x["before"]) for x in d.read().stages] == [
        ("过江", "信了船家", "谁也不信"),
        ("上岸", "", "信了船家"),
    ]


def test_a_stage_card_refuses_cells_it_does_not_have(d):
    d.ask("stage")
    for answer in ({"ended": True}, {"pace": "飞快"}, {"finish": True}):
        with pytest.raises(InvalidInput):
            d.settle(**answer)
    assert (d.read().stages, d.draft()["kind"]) == ([], "stage")


def test_an_opinion_on_a_stage_card_shows_the_model_what_it_wrote_before(d):
    d.ask("stage")
    d.model.sides["stage_card"] = stage_reply(名字="慢慢过江", 转折点="")
    assert d.ask("stage", wish="大场面太多")["given"] == ["货是假的"]
    sent = d.model.asked("stage_card")[-1]
    assert "大场面太多" in sent and "你上次起草的，作者想重来\n名字：过江" in sent
    assert (d.draft()["said"], d.draft()["body"]["name"]) == (["大场面太多"], "慢慢过江")


def test_only_the_turning_point_of_an_unsettled_card_is_swapped(d):
    d.model.sides["stage_card"] = stage_reply(名字="改名以前")
    before = d.ask("stage")
    d.finish(outline.another_turn(d.svc, d.nid, draft_id=d.draft()["id"]))
    after = d.draft()["body"]
    assert after == {**before, "turns": [{"text": "船家认得他", "chapter_id": None}], "given": ["货是假的"]}
    d.finish(outline.another_turn(d.svc, d.nid, draft_id=d.draft()["id"]))
    assert "## 已经提过的\n- 货是假的\n- 船家认得他" in d.model.asked("stage_turn")[-1]


def test_a_settled_stage_gets_one_more_turning_point_once_the_author_agrees(d):
    stage = d.begin(turns=[{"text": "货是假的"}])
    d.finish(outline.another_turn(d.svc, d.nid, stage_id=stage))
    assert (d.draft()["stage_id"], len(d.read().stages[0]["turns"])) == (stage, 1)
    d.ask("stage", wish="和船家有关")  # 摆着的是它，重来就是换一个
    assert "和船家有关" in d.model.asked("stage_turn")[-1]
    d.settle(turns=[{"text": "船家是他爹"}])
    [found] = d.read().stages
    assert [x["text"] for x in found["turns"]] == ["货是假的", "船家是他爹"]

    d.ask("chapter")
    with pytest.raises(Conflict, match="先定完"):
        outline.another_turn(d.svc, d.nid, stage_id=stage)
    assert len(d.draft()["body"]["ideas"]) == 3


def test_no_good_turning_point_is_said_out_loud(d):
    d.model.sides["stage_turn"] = said(转折点="")
    job = d.finish(outline.another_turn(d.svc, d.nid, stage_id=d.begin()))
    assert (job["state"], d.draft()) == ("failed", None)
    assert "没有想出像样的转折点" in job["error"]


# ---- 这一章写什么 ----


def test_the_picked_idea_becomes_a_chapter_on_the_route_and_is_written(d):
    stage = d.begin()
    body = d.ask("chapter")
    assert [x["text"] for x in body["ideas"]] == ["去找船", "和船家喝酒", "被人盯上"]
    made = d.settle_all(picked=[{"n": 2}, {"n": 1, "text": "去偷船"}], own="顺手救了条狗", goal="先过江再说")
    found = d.read()
    [chapter] = found.chapters
    assert d.started == [(d.card, [{"mode": "new", "chapter_id": chapter["id"]}])]
    assert (made["chapter_id"], made["job"], chapter["status"]) == (chapter["id"], {"id": "job"}, "planned")
    points = [(x["event"], x["aside"], x["kinds"], x["noted"], x["chapter_ids"]) for x in found.steps]
    here = [chapter["id"]]
    assert points == [
        ("和船家喝酒", False, ["麻烦"], False, here),
        ("去偷船", True, ["麻烦"], False, here),
        ("顺手救了条狗", True, [], False, here),
    ]
    assert (found.stages[0]["id"], found.stages[0]["goal"], d.draft()) == (stage, "先过江再说", None)
    with pytest.raises(InvalidInput, match="没写完"):  # 定好的还没写，不能再往下定
        outline.draft(d.svc, d.nid, d.card, "chapter")


def test_nothing_picked_makes_no_chapter(d):
    with pytest.raises(InvalidInput, match="先定阶段卡"):
        outline.draft(d.svc, d.nid, d.card, "chapter")
    d.begin()
    d.ask("chapter")
    for answer, why in (({}, "先挑一条"), ({"picked": [{"n": 4}]}, "没有这一条"), ({"choice": "x"}, "没有这一格")):
        with pytest.raises(InvalidInput, match=why):
            d.settle(**answer)
    assert (d.read().chapters, d.started, d.draft()["kind"]) == ([], [], "chapter")


def test_settling_a_chapter_is_undone_in_one_go(d):
    d.begin(turns=[{"text": "货是假的"}])
    before = d.read()
    d.ask("chapter")
    d.settle(turn=True)
    builders.finish_jobs(d.svc, d.nid)
    made = d.settle_all(pick={"n": 1})
    assert len(d.read().steps) == 1
    assert d.svc.undo_change(d.nid, made["change_id"]) == CLEAN
    after = d.read()
    assert (after.stages[0]["turns"], after.steps, after.chapters) == (before.stages[0]["turns"], [], [])


def test_what_an_idea_uses_is_registered_on_its_point(d):
    old = builders.character(d.root, d.nid, "王婆")
    chapter = d.written("出发")
    seed = d.do(seeds.add, "刀柄上的字", chapter)
    d.begin()
    d.model.sides["chapter_ideas"] = ideas_reply(idea("王婆来认刀", 用上=["R1", "F1"], 阶段完了=True), "乙", "丙")
    assert d.ask("chapter")["ideas"][0]["uses"] == [old, f"seed:{seed}"]
    made = d.settle_all(picked=[{"n": 1}])
    [step] = d.read().steps
    assert [x["ref"] for x in step["uses"]] == [old]
    assert (step["recalls"], step["closes"]) == ([{"id": seed, "what": "刀柄上的字"}], [])  # 只是提到，不算打算收
    assert d.do(lambda s: s.get(Chapter, made["chapter_id"]).ends_stage)
    assert not builders.all_seeds(d.root, d.nid)[0]["closed_chapter_id"]


def test_when_something_waits_to_be_used_the_model_is_asked_once_more(d):
    chapter = d.written("出发")
    seed = d.do(seeds.add, "刀柄上的字", chapter)
    d.begin()
    used = ideas_reply("甲", "乙", idea("认出刀柄上的字", 用上=["F1"]))
    d.model.sides["chapter_ideas"] = [THREE, used]
    assert d.ask("chapter")["ideas"][2]["uses"] == [f"seed:{seed}"]
    assert len(d.model.asked("chapter_ideas")) == 2
    d.model.sides["chapter_ideas"] = ideas_reply("丁", "戊", "己")  # 说了还是不用：收下，不报错
    assert [x["uses"] for x in d.ask("chapter")["ideas"]] == [[], [], []]
    assert len(d.model.asked("chapter_ideas")) == 4


def test_ideas_that_never_use_it_are_taken_even_on_the_very_last_try(d):
    d.do(seeds.add, "刀柄上的字", d.written("出发"))
    d.begin()
    d.model.sides["chapter_ideas"] = ["不是 JSON", ideas_reply("只有一条"), THREE]
    assert len(d.ask("chapter")["ideas"]) == 3


@pytest.mark.parametrize(
    ("wrong", "why"),
    [
        (idea("甲", 用上=["F9"]), "F9"),
        (idea("甲", 类型=["打架"]), "类型"),
        (idea("甲", 类型=["他人视角"]), "谁的视角"),
    ],
    ids=["code", "kind", "viewpoint"],
)
def test_a_wrong_code_or_kind_is_asked_again_and_fails_with_a_reason(d, wrong, why):
    d.begin()
    d.model.sides["chapter_ideas"] = [ideas_reply(wrong, "乙", "丙"), THREE]
    d.ask("chapter")
    assert why in d.model.asked("chapter_ideas")[-1].partition("上次输出不合格")[2]
    old = d.draft()["id"]
    d.model.sides["chapter_ideas"] = ideas_reply({**wrong, "写什么": ""})
    job = d.finish(outline.draft(d.svc, d.nid, d.card, "chapter", wish="轻松点", keep=[{"n": 1}, {"n": 2}]))
    assert (job["state"], bool(job["error"]), d.draft()["id"]) == ("failed", True, old)

    d.model.sides["chapter_ideas"] = ideas_reply("补的一条")
    done = d.finish(outline.resume(d.svc, d.nid, job))
    assert (done["state"], d.draft()["said"]) == ("done", ["轻松点"])
    assert [x["text"] for x in d.draft()["body"]["ideas"]] == ["去找船", "和船家喝酒", "补的一条"]


def test_an_opinion_brings_a_new_batch_and_never_the_old_ideas(d):
    d.begin()
    d.ask("chapter")
    first = d.draft()["id"]
    d.model.sides["chapter_ideas"] = ideas_reply("修船", "听故事", "看灯会")
    body = d.ask("chapter", wish="不要打架")
    sent = d.model.asked("chapter_ideas")[-1]
    assert all(x in sent for x in ("不要打架", "## 已经提过的\n- 去找船\n- 和船家喝酒\n- 被人盯上"))
    assert ([x["text"] for x in body["ideas"]], d.draft()["said"]) == (["修船", "听故事", "看灯会"], ["不要打架"])
    assert d.draft()["id"] != first
    d.model.sides["chapter_ideas"] = [ideas_reply("去找船", "甲", "乙"), ideas_reply("丙", "甲", "乙")]
    d.ask("chapter")
    assert "已经提过了" in d.model.asked("chapter_ideas")[-1] and "- 不要打架" in d.model.asked("chapter_ideas")[-1]


def test_kept_ideas_stay_where_they_are_with_the_authors_words(d):
    d.begin()
    d.ask("chapter")
    d.model.sides["chapter_ideas"] = ideas_reply("甲", "乙")
    body = d.ask("chapter", keep=[{"n": 2, "text": "和船家打赌"}])
    assert [x["text"] for x in body["ideas"]] == ["甲", "和船家打赌", "乙"]
    assert body["given"] == ["去找船", "被人盯上"]
    assert "只补 2 条" in d.model.asked("chapter_ideas")[-1]
    with pytest.raises(InvalidInput, match="没有要换的"):
        outline.draft(d.svc, d.nid, d.card, "chapter", keep=[{"n": 1}, {"n": 2}, {"n": 3}])


def test_how_to_think_about_all_six_kinds_is_given_whatever_he_says(d):
    d.begin()
    d.model = FakeToolChat(script=[ai_message(THREE)])
    d.ask("chapter", wish="别只写日常")
    assert d.model.seen[0][0].content == "\n\n".join(load_prompt(x).strip() for x in ("chapter_ideas", "chapter_kinds"))


# ---- 转折点先问 ----


def test_a_turning_point_is_asked_about_before_there_is_a_chapter(d):
    d.begin(turns=[{"text": "货是假的"}, {"text": "船家是他爹"}])
    assert d.ask("chapter")["turn"] == "货是假的"
    job = d.settle(turn=True, picked=[{"n": 2}])["job"]
    assert d.finish(job)["state"] == "done"
    assert (d.draft()["kind"], d.read().chapters, d.started) == ("turn", [], [])
    sent = d.model.asked("turning_point")[-1]
    assert "## 这次写到的转折点\n货是假的" in sent and "- 和船家喝酒" in sent
    with pytest.raises(InvalidInput, match="先选一种"):
        d.settle(what="改过的事")

    d.ask("turn", wish="别那么惨")  # 重来，一起勾的几条还在
    assert (
        "别那么惨" in d.model.asked("turning_point")[-1] and "1. 照送：保住名声" in d.model.asked("turning_point")[-1]
    )
    made = d.settle_all(what="箱子里全是石头", pick={"n": 2, "text": "掉头回去"})
    found = d.read()
    point, aside = found.steps
    assert (point["event"], point["turning"], point["aside"]) == ("箱子里全是石头（老葛：发货的人）", True, False)
    assert (point["choice"], point["choice_by"], point["result"]) == ("掉头回去", "user", "找得到真货，丢了买卖")
    assert [(x["text"], x["effect"]) for x in point["options"]] == [("照送", "保住名声")]
    assert (aside["event"], aside["aside"], len(found.chapters)) == ("和船家喝酒", True, 1)
    assert [x["chapter_id"] for x in found.stages[0]["turns"]] == [made["chapter_id"], None]

    d.do(lambda s: setattr(s.get(Chapter, made["chapter_id"]), "status", "done"))
    (d.root / d.nid / "chapters").mkdir(exist_ok=True)
    (d.root / d.nid / "chapters" / f"{made['chapter_id']}.md").write_text("# 章\n\n正文", encoding="utf-8")
    assert d.ask("chapter")["turn"] == "船家是他爹"


def test_the_author_can_write_his_own_way_out(d):
    d.begin(turns=[{"text": "货是假的"}])
    d.ask("chapter")
    d.finish(d.settle(turn=True)["job"])
    d.settle_all(own="把石头当金子卖")
    [point] = d.read().steps
    assert (point["choice"], point["result"], len(point["options"])) == ("把石头当金子卖", "", 2)


def test_there_is_nothing_to_ask_without_a_turning_point(d):
    d.begin()
    assert d.ask("chapter")["turn"] == ""
    for act in (lambda: d.settle(turn=True), lambda: outline.draft(d.svc, d.nid, d.card, "turn")):
        with pytest.raises(InvalidInput, match="转折点"):
            act()


# ---- 起草不占卡，断了接得上 ----


def test_the_card_is_taken_only_while_the_model_thinks(d):
    d.begin()
    reached, release = threading.Event(), threading.Event()

    class Slow(FakeChat):
        def _call(self, *args, **kw):
            reached.set()
            release.wait(20)
            return super()._call(*args, **kw)

    quick, d.model = d.model, Slow(responses=[], sides=d.model.sides)
    job = outline.draft(d.svc, d.nid, d.card, "chapter")
    assert reached.wait(20)
    with pytest.raises(Conflict, match="正在想这一章写什么"):
        d.svc.ensure_card_free(d.nid, d.card)
    d.svc.jobs.stop(d.nid, job["id"])
    release.set()
    stopped = d.finish(job)
    assert (stopped["state"], d.draft()) == ("stopped", None)

    d.model = quick
    assert d.finish(outline.resume(d.svc, d.nid, stopped))["state"] == "done"
    d.svc.ensure_card_free(d.nid, d.card)
    again = Service(d.root, FakeModels(lambda: d.model))
    assert outline.settle(again, d.nid, d.draft()["id"], {"picked": [{"n": 1}]})["job"]


def test_every_kind_of_drafting_can_be_taken_up_again(d):
    stage = d.begin(turns=[{"text": "货是假的"}])
    d.ask("chapter")
    good = dict(d.model.sides)
    d.model.sides["turning_point"] = d.model.sides["stage_turn"] = "坏的"
    failed = d.finish(d.settle(turn=True, picked=[{"n": 3}])["job"])
    assert (failed["state"], d.draft()["kind"]) == ("failed", "chapter")
    d.model.sides.update(good)
    d.finish(outline.resume(d.svc, d.nid, failed))
    assert [x["text"] for x in d.draft()["body"]["points"]] == ["被人盯上"]

    d.do(lambda s: drafts.drop(s, drafts.of_card(s, d.card)["id"]))
    d.model.sides["stage_turn"] = "坏的"
    failed = d.finish(outline.another_turn(d.svc, d.nid, stage_id=stage))
    d.model.sides.update(good)
    assert (failed["state"], d.finish(outline.resume(d.svc, d.nid, failed))["state"]) == ("failed", "done")


def test_ending_a_stage_drops_the_question_what_to_write_next(d):
    stage = d.begin()
    d.ask("chapter")
    done = ending.end_stage(d.svc, d.nid, stage)
    assert (d.read().stages[0]["ended"], d.draft(), done["job"]) == (True, None, None)
    d.ask("stage")
    assert changes.undo(d.root, d.nid, done["change_id"]) == CLEAN
    assert not d.read().stages[0]["ended"]


# ---- 给模型看的材料 ----


def test_what_the_last_chapter_changed_is_in_the_material(d):
    hero = builders.character(d.root, d.nid, tier="主角")
    chapter = d.written("出发", summary="他出了门。")
    d.begin()
    with novels.session(d.root, d.nid) as s:
        characters.record(s, hero.partition(":")[2], "资源", "长剑", chapter)
    d.ask("chapter")
    sent = d.model.asked("chapter_ideas")[-1]
    assert "长剑" in sent.partition("主要人物（眼下的样子）")[2]
    assert "第 1 章「出发」：他出了门。" in sent and "出发的正文。" in sent


def test_the_material_has_the_card_the_stage_and_what_it_refers_to(d):
    place = builders.entry(d.root, d.nid, kinds.PLACE, "渡口", intro="一处渡口。水下有东西。")
    earlier = d.card
    d.written("丢船", summary="他丢了船。")
    d.written("前情")
    d.card = builders.card(d.root, d.nid, body="# 过江记\n\n一个人过江")
    d.do(lambda s: setattr(s.get(Card, d.card), "scenes", [{"text": "雪夜对饮", "used_in": None}]))
    d.do(lambda s: deduction.add_wish(s, d.card, "少写打斗"))
    d.begin(refs=[place], situation="桥断了")
    d.ask("chapter")
    sent = d.model.asked("chapter_ideas")[-1]
    for told in (
        "一个人过江",
        "雪夜对饮",
        "少写打斗",
        "处境：桥断了",
        "引用内容：渡口",
        "水下有东西",
        "## 前情\n第 1 章：他丢了船。",
    ):
        assert told in sent, told
    assert "前情的正文。" in sent  # 这张卡还没有章：接着前一张卡停下的地方
    assert "停在：" not in sent and earlier != d.card


def test_a_scene_already_written_is_not_offered_until_its_chapter_is_gone(d):
    chapter = d.written("出发")
    d.do(lambda s: setattr(s.get(Card, d.card), "scenes", [{"text": "雪夜对饮", "used_in": chapter}]))
    d.begin()
    d.ask("chapter")
    assert "雪夜对饮" not in d.model.asked("chapter_ideas")[-1]
    chapterstore.delete_chapter(d.root, d.nid, d.card, chapter)
    d.do(lambda s: drafts.drop(s, drafts.of_card(s, d.card)["id"]))
    d.ask("chapter")
    assert "雪夜对饮" in d.model.asked("chapter_ideas")[-1]


def test_an_earlier_card_never_sees_what_a_later_one_wrote(d):
    hero = builders.character(d.root, d.nid, tier="主角")
    old = builders.character(d.root, d.nid, "王婆")
    first, later = d.card, builders.card(d.root, d.nid)
    d.written("出发")
    seen = d.do(seeds.add, "刀柄上的字", d.written("上路"))
    after = d.written("后来", later)
    for _ in range(6):
        after = d.written("再后来", later)
    with novels.session(d.root, d.nid) as s:
        characters.record(s, hero.partition(":")[2], "状态", "断了左臂", after)
        seeds.add(s, "井里的声音", after)
        seeds.close(s, seen, after)
    d.wants(old, "要回她的船", after)
    d.begin(first)
    d.ask("chapter")
    sent = d.model.asked("chapter_ideas")[0]
    assert not [x for x in ("断了左臂", "井里的声音", "要回她的船", "再后来") if x in sent]
    assert "F1 刀柄上的字（第 2 章埋的）" in sent  # 那时还没收

    d.begin(later)
    d.model.sides["chapter_ideas"] = THREE
    d.ask("chapter", later)
    sent = d.model.asked("chapter_ideas")[-1]
    assert all(x in sent for x in ("断了左臂", "井里的声音")) and "刀柄上的字" not in sent


def test_someone_who_wants_something_and_has_been_away_is_named(d):
    old, near = (builders.character(d.root, d.nid, x) for x in ("王婆", "老葛"))
    first = d.written("一", people=[old, near])
    d.wants(old, "要回她的船", first)
    d.wants(near, "讨债", first)
    for n in range(4):
        d.written(f"第{n}", people=[near] if n == 3 else [])
    d.begin()
    d.ask("chapter")
    assert "好久没出场的人" not in d.model.asked("chapter_ideas")[-1]
    d.written("又一章")
    d.model.sides["chapter_ideas"] = ideas_reply(idea("王婆找来", 用上=["R1"]), "乙", "丙")
    d.ask("chapter")
    told = d.model.asked("chapter_ideas")[-1].partition("## 好久没出场的人\n")[2].partition("\n\n")[0]
    assert told == "- R1 王婆：想要要回她的船，还没得到。最后在第 1 章"


def test_the_model_may_look_up_the_whole_text_once(d):
    builders.entry(d.root, d.nid, kinds.PLACE, "渡口", intro="一处渡口。水下有东西。")
    d.begin()
    look = ("look_up", {"names": ["渡口", "没有的"]})
    d.model = FakeToolChat(script=[ai_message("", look), ai_message("", look), ai_message(THREE)])
    d.ask("chapter")
    first, second = (d.model.seen[n][-1].content for n in (1, 2))
    assert "水下有东西" not in d.model.seen[0][-1].content
    assert "水下有东西" in first and "名单上没有「没有的」" in first
    assert "只能点一次" in second


def test_open_until_counts_only_what_had_happened_by_then(b):
    first, second = (builders.chapter(b.root, b.nid, b.card) for _ in range(2))
    kept, shut = b.do(seeds.add, "一", first), b.do(seeds.add, "二", first)
    b.do(seeds.add, "三", second)
    b.do(seeds.close, shut, second)
    builders.seed(b.root, b.nid, "只打算埋")
    then = b.do(seeds.open_until, timeline.after_chapter(first))
    cells = ("id", "what", "chapter_no", "closed_later")
    assert [tuple(x[k] for k in cells) for x in then] == [(kept, "一", 1, False), (shut, "二", 1, True)]
    assert [x["what"] for x in b.do(seeds.open_until, timeline.after_chapter(second))] == ["一", "三"]
    assert b.do(seeds.open_until, timeline.before_card(b.card)) == []


def test_scenes_are_given_when_the_card_is_made(tmp_path):
    svc = Service(tmp_path, FakeModels(lambda: None))
    nid = builders.book(tmp_path)
    client = TestClient(create_app(svc))
    url = f"/api/novels/{nid}/cards"
    made = client.post(url, json={"body": "# 过江", "scenes": ["雪夜对饮", " 雪夜对饮 ", "江上看灯"]}).json()
    with novels.session(tmp_path, nid) as s:
        assert s.get(Card, made["id"]).scenes == [
            {"text": "雪夜对饮", "used_in": None},
            {"text": "江上看灯", "used_in": None},
        ]
    assert client.post(url, json={"body": "# 过江", "scenes": [" "]}).status_code == 422
