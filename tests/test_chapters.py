"""分章：步归成章、每章的那段话、重新分章、采纳、断了接着做，和作者改过以后重对停在哪。模型一律是假的。"""

import json
from types import SimpleNamespace

import builders
import pytest
from conftest import PLAN_GUIDE, FakeChat, outline_reply, split_reply
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.chat.tools import build_tools
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.planning import chapters
from novel_platform.service import Service
from novel_platform.storage import (
    chapter_plans,
    chapterstore,
    issues,
    kinds,
    lines,
    novels,
    route,
)
from novel_platform.storage.models import Chapter, ChapterPlan
from novel_platform.writing import bundle

CHAPTER = "# 模型起的名\n\n桥断了，他找到船家。"


class Book:
    """一本书一张卡。steps 是路线图上的几步（builders.steps 收什么这里就收什么）。"""

    def __init__(self, root, *steps, replies=()):
        self.model = FakeChat(responses=list(replies))
        self.root = root
        self.svc = Service(root, FakeModels(lambda: self.model), plan_guide=PLAN_GUIDE, check_chapter_end=False)
        self.nid = self.svc.create_novel("书")
        self.card = builders.card(root, self.nid)
        self.steps = builders.steps(root, self.nid, self.card, *steps) if steps else []
        self.client = TestClient(create_app(self.svc))
        self.url = f"/api/novels/{self.nid}/cards/{self.card}"

    def refill(self, *replies) -> None:
        """接下来模型依次回这些；收到过什么从头记。"""
        self.model.refill(*replies)
        self.model.calls.clear()

    def split(self, *replies, ask="", auto=False) -> dict:
        """分章并等它结束，返回这件活。"""
        if replies:
            self.refill(*replies)
        job = chapters.start(self.svc, self.nid, self.card, ask, auto)
        builders.finish_jobs(self.svc, self.nid)
        return self.svc.jobs.read(self.nid, job["id"])

    def do(self, fn, *args, **kwargs):
        with novels.session(self.root, self.nid) as s:
            return fn(s, *args, **kwargs)

    def route(self):
        return self.do(route.read, self.card)

    def spans(self) -> list[tuple]:
        """每章 (章名, 从第几步, 到第几步)；没有对应步的是 0。"""
        found = self.route()
        number = {x["id"]: x["n"] for x in found.steps}
        ends = [[number[i] for i in x["step_ids"]] or [0] for x in found.chapters]
        return [(x["title"], e[0], e[-1]) for x, e in zip(found.chapters, ends, strict=True)]

    def plan(self) -> dict | None:
        return self.do(chapter_plans.look, self.card)

    def rows(self) -> list[dict]:
        return chapterstore.read_card_chapters(self.root, self.nid, self.card, statuses=chapterstore.CHAPTER_STATUSES)

    def snapshot(self, chapter_id) -> tuple:
        """一章的整行和正文文件，一个字节都不差才算没动。"""
        with novels.session(self.root, self.nid) as s:
            row = s.get(Chapter, chapter_id)
            cells = {c.key: getattr(row, c.key) for c in Chapter.__table__.columns}
        file = self.root / self.nid / "chapters" / f"{chapter_id}.md"
        return cells, file.read_bytes() if file.exists() else None

    def written(self, title, *step_ids) -> str:
        """作者那边已经写好的一章，写了这几步。"""
        chapter = builders.chapter(self.root, self.nid, self.card, title=title)
        self.do(route.set_chapters, self.card, {chapter: list(step_ids)})
        return chapter


def split_done(root, *steps, spans) -> Book:
    """分好了章的书，一段。"""
    b = Book(root, *steps)
    stories = [f"这一章讲第 {n} 件事。" for n in range(1, len(spans) + 1)]
    assert b.split(split_reply(spans), outline_reply(*stories))["state"] == "done"
    return b


# ---- 第一次分 ----


def test_the_first_split_takes_effect_at_once_and_can_be_undone_as_a_whole(tmp_path):
    b = Book(tmp_path, "桥断了", "上了船", "到了镇上")
    job = b.split(split_reply([(1, 2), (3, 3)]), outline_reply("桥断了，他上了船。", "他到了镇上。"))
    assert (job["state"], job["detail"]["summary"]) == ("done", "分成了 2 章")
    assert b.spans() == [("章名1", 1, 2), ("章名2", 3, 3)] and b.plan() is None
    first = b.rows()[0]
    assert (first["story"], first["end_state"], first["status"]) == (
        "桥断了，他上了船。",
        "桥断了，他上了船。的最后一眼",
        "planned",
    )
    assert b.svc.undo_change(b.nid, job["detail"]["change_id"]) == {"done": True, "lost": [], "kept": []}
    assert b.spans() == [] and len(b.route().steps) == 3 and b.plan() is None
    b.svc.undo_change(b.nid, job["detail"]["change_id"], back=True)
    assert b.spans() == [("章名1", 1, 2), ("章名2", 3, 3)]


def test_one_step_can_span_three_chapters_and_a_chapter_can_stop_inside_a_step(tmp_path):
    spans = [(1, 2, "赶到桥头，打起来"), (2, 2, "打到一半"), (2, 3, "打赢，进镇")]
    b = split_done(tmp_path, "赶路", "桥头一战", "进镇", spans=spans)
    assert [x[1:] for x in b.spans()] == [(1, 2), (2, 2), (2, 3)]


def test_a_card_without_steps_cannot_be_split_but_a_hand_made_chapter_can_be_written(tmp_path):
    b = Book(tmp_path)
    with pytest.raises(InvalidInput, match="没有要分的步"):
        chapters.start(b.svc, b.nid, b.card)
    assert b.client.post(f"{b.url}/chapter-plan", json={}).status_code == 400 and b.model.calls == []
    chapterstore.add_planned_chapter(b.root, b.nid, b.card, title="断桥", story="这一章要让他上船。")
    b.refill('{"停在": "船离了岸", "不讲了": []}', CHAPTER, "摘要。", '{"线记录": []}')
    done = builders.write(b.svc, b.nid, b.card)
    assert done.state == "done" and b.rows()[0]["title"] == "断桥"  # 章名以作者起的为准
    assert "## 这一章要写的\n这一章要让他上船。" in b.model.calls[1][1] and "## 停在\n船离了岸" in b.model.calls[1][1]


def test_chapters_never_cross_a_stage_and_the_authors_chapter_count_is_kept(tmp_path):
    b = Book(tmp_path, "一", "二", "三", "四")
    second = b.do(route.split, b.steps[2])
    b.do(route.edit_stage, second, {"est_chapters": 2}, route.USER)
    bad = split_reply([(1, 2)], [(3, 4)])
    b.split(bad, split_reply([(1, 2)], [(3, 3), (4, 4)]), outline_reply("甲。"), outline_reply("乙。", "丙。", first=2))
    assert b.spans() == [("章名1", 1, 2), ("章名2", 3, 3), ("章名3", 4, 4)]
    asked = b.model.calls[0][1]
    assert asked.count("### 第 ") == 2 and "这个阶段还要分成 2 章，作者定的" in asked
    assert "作者定了还要 2 章，现在是 1 章" in b.model.calls[1][1]
    assert "「章名1」：甲。\n停在：甲。的最后一眼" in b.model.calls[3][1]  # 后一段看得到前一段停在哪


@pytest.mark.parametrize(
    "spans, reason",
    [
        ([(1, 1), (3, 3)], "写到第 1 步以后，下一章要从第 1 或 2 步开始"),
        ([(1, 2)], "要从第 1 步分到第 3 步"),
        ([(2, 3)], "要从第 1 步分到第 3 步"),
        ([(1, 2), (3, 2), (3, 3)], "「从」比「到」大"),
        ([(1, 2, "打架"), (2, 3, "打架")], "要说清各写哪一截"),
    ],
)
def test_a_split_that_skips_or_repeats_steps_is_asked_again(tmp_path, spans, reason):
    b = Book(tmp_path, "一", "二", "三")
    job = b.split(split_reply(spans), split_reply([(1, 3)]), outline_reply("都讲了。"))
    assert job["state"] == "done" and reason in b.model.calls[1][1]


def test_steps_waiting_for_the_authors_choice_are_left_out(tmp_path):
    b = Book(tmp_path, "一", "二")
    stage = b.route().stages[0]["id"]
    b.do(route.add_step, stage, {"event": "三", "options": [{"text": "逃"}, {"text": "打"}]}, route.AI)
    b.split(split_reply([(1, 2)]), outline_reply("一和二。"))
    assert b.spans() == [("章名1", 1, 2)] and "第 3 步" not in b.model.calls[0][1]


# ---- 那段话 ----


def test_a_name_that_matters_is_asked_for_once_and_then_let_go(tmp_path):
    b = Book(tmp_path)
    town = b.do(lambda s: builders.entries.create(s, kinds.PLACE, "灰河镇"))
    hero = builders.character(b.root, b.nid, "岑野")
    coins = {"who": hero, "column": "资源", "name": "银币", "delta": -10, "unit": "枚"}
    uses = [f"entry:{town}", hero]
    b.steps = builders.steps(b.root, b.nid, b.card, {"event": "过河", "uses": uses, "changes": [coins]})
    job = b.split(split_reply([(1, 1)]), outline_reply("他过了河。"), outline_reply("小野过了河。"))
    asked, again = b.model.calls[1][1], b.model.calls[2][1]
    assert "第 1 步里的「岑野」没有讲到" in again  # 用到的地方、变了的资源换个说法讲也行，不逼着写名字
    assert "岑野的资源「银币」少了 10 枚" in asked and "灰河镇" in asked
    assert b.rows()[0]["story"] == "小野过了河。" and len(b.model.calls) == 3  # 再漏就收下
    assert not job["detail"].get("notes")  # 也不去打扰作者


def test_the_outliner_is_told_what_later_steps_lean_on_and_the_rules_of_the_world_but_the_writer_is_not(tmp_path):
    b = Book(tmp_path)
    ledger, ticket, well = (
        builders.entry(b.root, b.nid, kinds.THING, name, intro="旧的") for name in ("底簿", "当票", "枯井")
    )
    builders.entry(b.root, b.nid, kinds.LAW, "不能复活", intro="死了就是死了。")
    hero = builders.character(b.root, b.nid, "许棠")
    b.steps = builders.steps(
        b.root,
        b.nid,
        b.card,
        {"event": "收匣子", "uses": [ticket]},
        {"event": "查账", "uses": [ledger, hero]},
        {"event": "找人", "uses": [ticket]},
        {"event": "下井"},
    )
    b.do(route.register, b.steps[3], [], [well])
    b.split(split_reply([(1, 1), (2, 2), (3, 4)]), outline_reply("许棠甲。", "许棠乙。", "许棠丙。"))
    asked = b.model.calls[1][1]
    leaning = asked.split("## 后面的步要靠着的东西\n")[1].split("\n\n")[0].splitlines()
    assert leaning == [
        "- 「底簿」：第 2 步要用，前面的步都没提到",
        "- 「当票」：第 3 步要用，第 1 步里有",
        "- 「枯井」：第 4 步要用，前面的步都没提到",
    ]
    assert "## 这个世界\n- 不能复活：死了就是死了。" in asked
    got = bundle.assemble_bundle(b.root, b.nid, b.card, b.rows()[0]["id"], guide=b.svc.chapter_task)
    assert "不能复活" not in "".join(x["text"] for x in got["sections"])


def test_a_story_written_as_a_list_is_asked_again(tmp_path):
    b = Book(tmp_path, "一")
    b.split(split_reply([(1, 1)]), outline_reply("本章目标\n- 上船"), outline_reply("他上了船。"))
    assert "写成一段连着的话" in b.model.calls[2][1] and b.rows()[0]["story"] == "他上了船。"


def test_more_than_eight_chapters_are_written_in_two_calls_and_the_second_sees_the_first(tmp_path):
    b = Book(tmp_path, *[f"事{n}" for n in range(1, 11)])
    first, rest = [f"第 {n} 件。" for n in range(1, 9)], ["第 9 件。", "第 10 件。"]
    job = b.split(split_reply([(n, n) for n in range(1, 11)]), outline_reply(*first), outline_reply(*rest, first=9))
    assert (job["detail"]["n"], job["detail"]["of"]) == (10, 10) and len(b.spans()) == 10
    assert "## 前一章\n「章名8」：第 8 件。" in b.model.calls[2][1]
    assert "## 后面接着的事\n出的事：事9。" in b.model.calls[1][1]


# ---- 重新分 ----


def test_written_chapters_do_not_change_by_a_single_byte_when_the_rest_is_split_again(tmp_path):
    """B21"""
    b = split_done(tmp_path, "一", "二", "三", "四", spans=[(1, 1), (2, 2), (3, 3), (4, 4)])
    first, second, *rest = (x["id"] for x in b.rows())
    for n, chapter in enumerate((first, second), 1):
        chapterstore.write_chapter_partial(b.root, b.nid, b.card, "", f"正文{n}", chapter_id=chapter)
        chapterstore.finish_chapter(b.root, b.nid, b.card, chapter, "", f"正文{n}")
    before = [b.snapshot(x) for x in (first, second)]

    job = b.split(split_reply([(3, 4)]), outline_reply("三和四。", first=9))

    assert job["state"] == "done" and "summary" not in job["detail"]  # 没生效，等采纳
    assert [x["id"] for x in b.rows()] == [first, second, *rest]
    plan = b.plan()
    assert (plan["state"], plan["stale"]) == ("ready", False)
    assert [x["id"] for x in plan["kept"]] == [first, second] and [x["id"] for x in plan["replaced"]] == rest
    assert plan["chapters"] == [{"title": "章名9", "story": "三和四。", "first": 3, "last": 4}]
    assert (
        "- 「章名1」（第 1 步）：这一章讲第 1 件事。" in b.model.calls[0][1] and "第 1 步　" not in b.model.calls[0][1]
    )

    change = chapters.adopt(b.svc, b.nid, b.card)

    assert b.spans() == [("章名1", 1, 1), ("章名2", 2, 2), ("章名9", 3, 4)] and b.plan() is None
    assert [b.snapshot(x) for x in (first, second)] == before
    b.svc.undo_change(b.nid, change)
    assert [x["id"] for x in b.rows()] == [first, second, *rest] and len(b.spans()) == 4
    assert [b.snapshot(x) for x in (first, second)] == before


def test_what_the_author_touched_stays_and_the_steps_around_it_become_two_pieces(tmp_path):
    b = split_done(tmp_path, *"一二三四五", spans=[(n, n) for n in range(1, 6)])
    ids = [x["id"] for x in b.rows()]
    chapterstore.edit_outline(b.root, b.nid, b.card, ids[2], title="作者起的名")
    kept = b.snapshot(ids[2])
    b.split(split_reply([(1, 2)], [(4, 5)]), outline_reply("前。"), outline_reply("后。", first=2))
    chapters.adopt(b.svc, b.nid, b.card)
    assert b.spans() == [("章名1", 1, 2), ("作者起的名", 3, 3), ("章名2", 4, 5)]
    cells, _ = b.snapshot(ids[2])
    assert {**cells, "position": 3} == kept[0]  # 除了排第几，一格没动
    assert "## 前一章\n「作者起的名」" in b.model.calls[2][1]


def test_a_chapter_with_the_same_steps_keeps_its_id_so_seeds_on_it_stay(tmp_path):
    b = split_done(tmp_path, "一", "二", "三", spans=[(1, 1), (2, 3)])
    kept, gone = (x["id"] for x in b.rows())
    seed = builders.seed(b.root, b.nid)
    b.do(builders.seeds.close, seed, kept)
    b.split(split_reply([(1, 1), (2, 2), (3, 3)]), outline_reply("甲。", "乙。", "丙。"))
    chapters.adopt(b.svc, b.nid, b.card)
    now = [x["id"] for x in b.rows()]
    assert now[0] == kept and gone not in now and b.rows()[0]["story"] == "甲。"
    assert builders.all_seeds(b.root, b.nid)[0]["close_chapter_id"] == kept


def test_the_rest_of_a_half_written_step_goes_into_the_next_chapters(tmp_path):
    b = split_done(tmp_path, "桥头一战", "进镇", spans=[(1, 1, "打起来"), (1, 1, "打赢"), (2, 2)])
    first = b.rows()[0]["id"]
    chapterstore.write_chapter_partial(b.root, b.nid, b.card, "", "写到一半", chapter_id=first)
    b.split(split_reply([(1, 2)]), outline_reply("打赢，进镇。", first=7))
    assert "（这一步前面一截已经在「章名1」里讲：这一章讲第 1 件事。从那以后写起）" in b.model.calls[0][1]
    chapters.adopt(b.svc, b.nid, b.card)
    assert b.spans() == [("章名1", 1, 1), ("章名7", 1, 2)]


def test_new_steps_after_written_chapters_are_split_without_asking_since_nothing_is_replaced(tmp_path):
    b = Book(tmp_path, "一", "二")
    b.written("写好的", *b.steps)
    builders.steps(b.root, b.nid, b.card, "三")
    job = b.split(split_reply([(3, 3)]), outline_reply("三。"))
    assert job["detail"]["summary"] == "分成了 1 章" and b.spans() == [("写好的", 1, 2), ("章名1", 3, 3)]


def test_auto_takes_effect_without_asking_and_says_what_it_did(tmp_path):
    b = split_done(tmp_path, "一", "二", spans=[(1, 1), (2, 2)])
    job = b.split(split_reply([(1, 2)]), outline_reply("都讲。"), auto=True)
    assert job["detail"]["summary"] == "重新分章：2 章换成 1 章" and b.spans() == [("章名1", 1, 2)]


@pytest.mark.parametrize("who", ["章", "章纲", "剧情的步"])
def test_adopting_is_refused_when_the_author_changed_something_meanwhile(tmp_path, who):
    b = Book(tmp_path, "零", "一", "二")
    kept = b.written("写好的", b.steps[0])
    chapterstore.edit_outline(b.root, b.nid, b.card, kept, story="他上了桥")
    b.split(split_reply([(2, 2), (3, 3)]), outline_reply("一。", "二。"))
    b.split(split_reply([(2, 3)]), outline_reply("都讲。"))
    if who == "章":
        chapterstore.add_planned_chapter(b.root, b.nid, b.card, story="作者加的")
    elif who == "章纲":
        chapterstore.edit_outline(b.root, b.nid, b.card, kept, story="他根本没上桥")
    else:
        b.do(route.edit_step, b.steps[2], {"result": "掉进河里"}, route.USER)
    before = b.rows()
    refused = b.client.post(f"{b.url}/chapter-plan/accept")
    assert refused.status_code == 400 and f"{who[:1] if who == '章纲' else who}又改过" in refused.json()["detail"]
    assert b.rows() == before and b.plan()["stale"]
    b.split(split_reply([(2, 3)]), outline_reply("再来。"))  # 重新分一次就对得上了
    chapters.adopt(b.svc, b.nid, b.card)
    assert b.rows()[1]["story"] == "再来。" and not b.rows()[1]["out_of_date"]


def test_why_a_plan_was_refused_is_told_to_the_next_one(tmp_path):
    b = split_done(tmp_path, "一", "二", spans=[(1, 1), (2, 2)])
    b.split(split_reply([(1, 2)]), outline_reply("都讲。"), ask="慢一点")
    assert b.client.post(f"{b.url}/chapter-plan/reject", json={"reason": "第 1 章太赶"}).status_code == 200
    assert b.plan() is None and len(b.spans()) == 2
    assert b.client.post(f"{b.url}/chapter-plan/reject", json={}).status_code == 400
    assert b.client.post(f"{b.url}/chapter-plan/accept").status_code == 400
    b.split(split_reply([(1, 1), (2, 2)]), outline_reply("甲。", "乙。"))
    assert "## 作者的意见\n慢一点\n第 1 章太赶" in b.model.calls[0][1]


# ---- 停、出错、重启 ----


def two_stages(root) -> Book:
    b = Book(root, "一", "二")
    b.do(route.split, b.steps[1])
    return b


def test_a_failed_split_keeps_what_was_done_and_goes_on_from_there(tmp_path):
    b = two_stages(tmp_path)
    failed = b.split(split_reply([(1, 1)], [(2, 2)]), outline_reply("甲。"), "坏", "坏", "坏")  # 第二段一直没写成
    assert failed["state"] == "failed" and b.spans() == [] and b.plan()["state"] == "working"
    assert [x["story"] for x in b.client.get(f"{b.url}/chapter-plan").json()["chapters"]] == ["甲。", ""]
    b.refill(outline_reply("乙。", first=2))
    resumed = b.client.post(f"/api/novels/{b.nid}/jobs/{failed['id']}/resume")
    assert resumed.status_code == 200
    builders.finish_jobs(b.svc, b.nid)
    assert b.spans() == [("章名1", 1, 1), ("章名2", 2, 2)] and len(b.model.calls) == 1  # 只补了没写的那一段


def test_a_stopped_split_leaves_the_old_chapters_and_a_restart_can_go_on(tmp_path):
    b = split_done(tmp_path, "一", "二", spans=[(1, 1), (2, 2)])
    before = b.rows()

    class Stopping(FakeChat):
        def _call(self, messages, *args, **kwargs):
            if len(self.calls) == 1:
                builders.stop_card(b.svc, b.nid, b.card)
            return super()._call(messages, *args, **kwargs)

    b.model = Stopping(responses=[split_reply([(1, 2)]), outline_reply("不会用到。")])
    assert b.split()["state"] == "stopped" and b.rows() == before
    b.model = FakeChat(responses=[outline_reply("接着写。")])
    b.svc = Service(b.root, FakeModels(lambda: b.model), plan_guide=PLAN_GUIDE)  # 软件重开
    b.split()
    assert len(b.model.calls) == 1 and b.plan()["chapters"][0]["story"] == "接着写。" and b.rows() == before


def test_resuming_remembers_that_the_author_asked_not_to_be_asked(tmp_path):
    b = split_done(tmp_path, "一", "二", spans=[(1, 1), (2, 2)])
    failed = b.split(split_reply([(1, 2)]), "坏", "坏", "坏", auto=True)
    b.refill(outline_reply("都讲。"))
    assert b.client.post(f"/api/novels/{b.nid}/jobs/{failed['id']}/resume").status_code == 200
    builders.finish_jobs(b.svc, b.nid)
    assert b.spans() == [("章名1", 1, 2)] and b.plan() is None


def test_a_half_done_plan_starts_over_when_the_steps_changed_or_there_is_a_new_opinion(tmp_path):
    b = two_stages(tmp_path)
    b.split(split_reply([(1, 1)], [(2, 2)]), outline_reply("甲。"))
    b.split("不是 JSON", *["还不是"] * 2, ask="慢一点")
    assert "## 要分的步" in b.model.calls[-1][1]  # 重新归了一遍
    b.do(route.edit_step, b.steps[0], {"result": "变了"}, route.USER)
    b.split(split_reply([(1, 1)], [(2, 2)]), outline_reply("甲。"), outline_reply("乙。", first=2))
    assert len(b.spans()) == 2


def test_two_splits_at_once_are_refused_and_so_is_adopting_while_the_card_is_busy(tmp_path):
    b = split_done(tmp_path, "一", spans=[(1, 1)])
    with builders.busy_card(b.svc, b.nid, b.card):
        with pytest.raises(InvalidInput, match="正在写第 1 章"):
            chapters.start(b.svc, b.nid, b.card)
        for act in ("accept", "reject"):
            refused = b.client.post(f"{b.url}/chapter-plan/{act}", json={})
            assert refused.status_code == 400 and "正在写第 1 章" in refused.json()["detail"]
    with pytest.raises(NotFound):
        chapters.start(b.svc, b.nid, "nosuchcard00")


# ---- 作者改过以后，和写章收到什么 ----


def changed_story(b, **reply) -> SimpleNamespace:
    """作者改掉第一章的那段话，再写它。"""
    first = b.rows()[0]["id"]
    chapterstore.edit_outline(b.root, b.nid, b.card, first, story="这一章要让他自己游过去。")
    said = json.dumps({"停在": "他爬上了岸", "不讲了": [], **reply}, ensure_ascii=False)
    b.refill(said, CHAPTER, "摘要。", '{"线记录": []}')
    done = builders.write(b.svc, b.nid, b.card)
    assert done.state == "done", done.error
    return SimpleNamespace(id=first, sync=b.model.calls[0][1], write=b.model.calls[1][1])


def test_an_edited_outline_is_resynced_once_before_writing_and_what_it_drops_becomes_an_issue(tmp_path):
    b = split_done(tmp_path, "桥断了", "上了船", spans=[(1, 2)])
    wrote = changed_story(b, 不讲了=[2])
    assert "## 改过的章纲\n这一章要让他自己游过去。" in wrote.sync and "2. 出的事：上了船" in wrote.sync
    assert "## 这一章要写的\n这一章要让他自己游过去。" in wrote.write and "## 停在\n他爬上了岸" in wrote.write
    [issue] = b.do(issues.unsolved, b.card)
    assert issue["chapter_id"] == wrote.id and "出的事：上了船" in issue["text"] and "桥断了" not in issue["text"]
    b.refill(CHAPTER, "摘要。", '{"线记录": []}')
    builders.write(b.svc, b.nid, b.card, mode="rewrite", chapter_id=wrote.id)
    assert len(b.model.calls) == 3  # 没再改过，不再重对


def test_a_failed_resync_does_not_stop_the_writing_and_the_old_ending_is_not_used(tmp_path):
    b = split_done(tmp_path, "桥断了", spans=[(1, 1)])
    b.svc.check_chapter_end = True
    first = b.rows()[0]["id"]
    chapterstore.edit_outline(b.root, b.nid, b.card, first, story="这一章要让他自己游过去。")
    b.refill(*["不是 JSON"] * 3, CHAPTER, "摘要。", '{"线记录": []}')
    done = builders.write(b.svc, b.nid, b.card)
    assert done.state == "done" and "## 停在" not in b.model.calls[3][1]
    assert done.done["check"]["reached"] is None and len(b.model.calls) == 6  # 不拿旧的停在哪判错
    assert not b.rows()[0]["story_synced"]


def test_a_step_shared_with_another_chapter_is_not_reported_as_dropped(tmp_path):
    b = split_done(tmp_path, "桥头一战", "进镇", spans=[(1, 1, "打起来"), (1, 2, "打赢，进镇")])
    assert "桥头一战" not in changed_story(b).sync


def test_a_name_the_author_writes_into_the_outline_brings_its_setting_to_the_writer(tmp_path):
    b = split_done(tmp_path, "一", spans=[(1, 1)])
    builders.entry(b.root, b.nid, kinds.PLACE, "灰河镇", intro="没有路灯的小镇")
    line = builders.line(b.root, b.nid, "身世之谜")
    lines.add_record(b.root, b.nid, line, "第一次提到身世")
    first = b.rows()[0]["id"]

    def text():
        got = bundle.assemble_bundle(b.root, b.nid, b.card, first, guide=b.svc.chapter_task)
        return "\n".join(x["text"] for x in got["sections"])

    assert "没有路灯的小镇" not in text()
    chapterstore.edit_outline(b.root, b.nid, b.card, first, story="他得连夜离开灰河镇。")
    assert "没有路灯的小镇" in text() and "身世" not in text()


def test_a_written_chapter_is_only_marked_when_its_step_changes(tmp_path):
    b = split_done(tmp_path, "一", "二", spans=[(1, 1), (2, 2)])
    first = b.rows()[0]["id"]
    chapterstore.write_chapter_partial(b.root, b.nid, b.card, "", "正文", chapter_id=first)
    chapterstore.finish_chapter(b.root, b.nid, b.card, first, "", "正文")
    file = b.snapshot(first)[1]
    b.do(route.edit_step, b.steps[0], {"result": "全变了"}, route.USER)
    assert [x["out_of_date"] for x in b.route().chapters] == [True, False] and b.snapshot(first)[1] == file
    chapterstore.edit_outline(b.root, b.nid, b.card, first, story="照新的步改过。")
    assert b.rows()[0]["out_of_date"]  # 正文还是旧的
    b.refill('{"停在": "停", "不讲了": []}', CHAPTER, "摘要。", '{"线记录": []}')
    assert builders.write(b.svc, b.nid, b.card, mode="rewrite", chapter_id=first).state == "done"
    assert not b.rows()[0]["out_of_date"]


def written_then_changed(tmp_path) -> tuple:
    """两章都写完，然后第一章的步又改了。返回 (书, 第一章)。"""
    b = split_done(tmp_path, "一", "二", spans=[(1, 1), (2, 2)])
    b.refill(CHAPTER, "摘要。", '{"线记录": []}', CHAPTER, "摘要。", '{"线记录": []}')
    assert builders.write(b.svc, b.nid, b.card, items=[], rest=True).state == "done"
    b.do(route.edit_step, b.steps[0], {"result": "他被抓住了"}, route.USER)
    return b, b.rows()[0]["id"]


def test_rewriting_a_chapter_whose_steps_changed_rewrites_its_outline_first(tmp_path):
    b, first = written_then_changed(tmp_path)
    b.refill(outline_reply("这一章他被抓住了。"), CHAPTER, "摘要。", '{"线记录": []}')
    done = builders.write(b.svc, b.nid, b.card, mode="rewrite", chapter_id=first)
    assert (done.state, done.error) == ("done", "")
    asked, written = b.model.calls[0][1], b.model.calls[1][1]
    assert "结果（办成了）：他被抓住了" in asked
    assert "已经在" not in asked  # 它自己旧的那段话不算「别的章讲过了」
    assert "## 后面接着的事" in asked
    assert "这一章他被抓住了。" in written
    row = b.rows()[0]
    assert (row["story"], row["title"], row["out_of_date"]) == ("这一章他被抓住了。", "章名1", False)
    b.svc.undo_change(b.nid, done.done["change_id"], confirm=True)
    assert (b.rows()[0]["story"], b.rows()[0]["out_of_date"]) == ("这一章讲第 1 件事。", True)


def test_an_old_outline_of_the_authors_is_not_touched_and_he_decides(tmp_path):
    b, first = written_then_changed(tmp_path)
    with novels.session(b.root, b.nid) as s:  # 步改之前他就改过这段话，那时已经对好了
        row = s.get(Chapter, first)
        row.story, row.touched, row.story_synced = "作者自己写的一段。", ["story"], True
    before = b.snapshot(first)
    url, item = f"{b.url}/chapters/write", {"mode": "rewrite", "chapter_id": first}
    refused = b.client.post(url, json={"items": [item]})
    assert refused.status_code == 400
    assert "第 1 章的章纲是你改过的，讲的还是改动以前的剧情" in refused.json()["detail"]
    assert b.snapshot(first) == before

    b.refill(CHAPTER, "摘要。", '{"线记录": []}')
    assert b.client.post(url, json={"items": [{**item, "keep_outline": True}]}).status_code == 200
    builders.finish_jobs(b.svc, b.nid)
    assert "作者自己写的一段。" in b.model.calls[0][1]
    assert (b.rows()[0]["story"], b.rows()[0]["out_of_date"]) == ("作者自己写的一段。", False)


def test_an_unwritten_chapter_that_fell_behind_is_not_written_until_its_outline_is_fixed(tmp_path):
    b = split_done(tmp_path, "一", "二", spans=[(1, 1), (2, 2)])
    b.do(route.edit_step, b.steps[1], {"result": "他被抓住了"}, route.USER)
    first, second = (x["id"] for x in b.rows())
    b.refill(CHAPTER, "摘要。", '{"线记录": []}')
    done = builders.write(b.svc, b.nid, b.card, items=[], rest=True)  # 全写完：写到跟不上的那一章停下
    assert done.state == "failed" and [x["status"] for x in b.rows()] == ["done", "planned"]
    assert "剧情改过，第 2 章的章纲跟不上了" in done.error and "重新分章" in done.error
    with pytest.raises(InvalidInput, match="跟不上了"):
        builders.start_write(b.svc, b.nid, b.card)
    chapterstore.edit_outline(b.root, b.nid, b.card, second, story="这一章他被抓住了。")
    b.refill('{"停在": "停", "不讲了": []}', CHAPTER, "摘要。", '{"线记录": []}')
    assert builders.write(b.svc, b.nid, b.card).state == "done"


def test_a_renamed_chapter_that_fell_behind_is_pointed_out_when_splitting_again(tmp_path):
    b = split_done(tmp_path, "一", "二", spans=[(1, 1), (2, 2)])
    chapterstore.edit_outline(b.root, b.nid, b.card, b.rows()[0]["id"], title="我起的")
    b.do(route.edit_step, b.steps[0], {"result": "变了"}, route.USER)
    b.split(split_reply([(2, 2)]), outline_reply("乙。"))
    assert b.plan()["notes"] == ["「我起的」跟不上剧情了，因为是你改过的，没有动。请自己改一下它的章纲"]


def test_a_chapter_split_again_is_no_longer_behind(tmp_path):
    b = split_done(tmp_path, "一", spans=[(1, 1)])
    b.do(route.edit_step, b.steps[0], {"result": "变了"}, route.USER)
    kept = b.rows()[0]
    b.split(split_reply([(1, 1)]), outline_reply("照新的来。"))
    chapters.adopt(b.svc, b.nid, b.card)
    assert kept["out_of_date"] and [(x["id"], x["out_of_date"]) for x in b.rows()] == [(kept["id"], False)]


def half_told(root) -> tuple[Book, str, str]:
    """一步分两章写，第一章已经写了。"""
    b = split_done(root, "桥头一战", "进镇", spans=[(1, 1, "打起来"), (1, 1, "打赢"), (2, 2)])
    first, second, _ = (x["id"] for x in b.rows())
    chapterstore.write_chapter_partial(b.root, b.nid, b.card, "", "写到一半", chapter_id=first)
    return b, first, second


def test_losing_the_chapter_that_tells_the_rest_of_a_step_becomes_an_issue(tmp_path):
    b, _, second = half_told(tmp_path / "删章")
    assert b.client.delete(f"{b.url}/chapters/{second}").status_code == 200
    [issue] = b.do(issues.unsolved, b.card)
    assert issue["step_id"] == b.steps[0] and issue["text"] == "第 1 步有一截没有章写了：这一章讲第 2 件事。"

    b, _, second = half_told(tmp_path / "改步")
    assert b.client.put(f"{b.url}/chapters/{second}/outline", json={"step_ids": [b.steps[1]]}).status_code == 200
    assert len(b.do(issues.unsolved, b.card)) == 1

    b = split_done(tmp_path / "还能重分", "一", spans=[(1, 1, "前"), (1, 1, "后")])
    b.client.delete(f"{b.url}/chapters/{b.rows()[1]['id']}")
    assert b.do(issues.unsolved, b.card) == []  # 剩下的那章会重新分，整步都在


def test_a_new_place_stays_hidden_until_the_chapter_that_names_it(tmp_path):
    """一步分两章写时，它带出来的设定归后一章；章纲里写了名字，就提前给。"""
    b = split_done(tmp_path, "找到门", "进镇", spans=[(1, 1, "找门"), (1, 2, "进密道")])
    cave = b.do(lambda s: builders.entries.create(s, kinds.PLACE, "暗河", intro="地下的河", from_step=b.steps[0]))
    b.do(route.register, b.steps[0], [], [f"entry:{cave}"])
    first, second = (x["id"] for x in b.rows())

    def seen(chapter):
        got = bundle.assemble_bundle(b.root, b.nid, b.card, chapter, guide=b.svc.chapter_task)
        return "地下的河" in "".join(x["text"] for x in got["sections"]), [x["name"] for x in got["withheld"]]

    assert seen(first) == (False, ["暗河"]) and seen(second) == (True, [])
    chapterstore.edit_outline(b.root, b.nid, b.card, first, story="让他提前到暗河。")
    assert seen(first) == (True, [])


def test_two_pieces_of_one_step_know_which_half_each_is(tmp_path):
    b = split_done(tmp_path, "大战", spans=[(1, 1, "起"), (1, 1, "承"), (1, 1, "合")])
    chapterstore.edit_outline(b.root, b.nid, b.card, b.rows()[1]["id"], story="打到一半。")
    b.split(split_reply([(1, 1)], [(1, 1)]), outline_reply("前。"), outline_reply("后。", first=2))
    before, after = b.model.calls[0][1].split("### 第 2 段")
    assert "后面一截在「章名2」里讲：打到一半。只写到它之前" in before
    assert "前面一截已经在「章名2」里讲：打到一半。从那以后写起" in after
    assert "停在：" not in b.model.calls[2][1].split("## 前一章")[1].split("\n\n")[0]  # 改过还没重对，旧的停在哪不给


def test_a_step_told_across_two_batches_is_not_asked_for_in_either(tmp_path):
    b = Book(tmp_path)
    hero = builders.character(b.root, b.nid, "岑野")
    b.steps = builders.steps(b.root, b.nid, b.card, {"event": "长夜", "uses": [hero]})
    spans = [(1, 1, f"第 {n} 截") for n in range(1, 10)]
    job = b.split(split_reply(spans), outline_reply(*["他走着。"] * 8), outline_reply("他到了。", first=9))
    assert job["state"] == "done" and len(b.model.calls) == 3


def test_the_writer_sees_things_as_they_were_before_this_chapter(tmp_path):
    b = split_done(tmp_path, "一", spans=[(1, 1)])
    hero, first = builders.character(b.root, b.nid, "岑野"), b.rows()[0]["id"]
    chapterstore.edit_outline(b.root, b.nid, b.card, first, story="岑野得了一把刀。")
    chapterstore.write_chapter_partial(b.root, b.nid, b.card, "", "正文", chapter_id=first)
    chapterstore.finish_chapter(b.root, b.nid, b.card, first, "", "正文")
    builders.change(b.root, b.nid, hero.removeprefix("person:"), "资源", "断刀", first, value="拿在手里")
    got = bundle.assemble_bundle(b.root, b.nid, b.card, first, guide=b.svc.chapter_task)
    assert "断刀" not in "".join(x["text"] for x in got["sections"])


def test_stopping_while_the_ending_is_resynced_writes_nothing(tmp_path):
    b = split_done(tmp_path, "一", spans=[(1, 1)])
    first = b.rows()[0]["id"]
    chapterstore.edit_outline(b.root, b.nid, b.card, first, story="他自己游过去。")

    class Stopping(FakeChat):
        def _call(self, messages, *args, **kwargs):
            builders.stop_card(b.svc, b.nid, b.card)
            return super()._call(messages, *args, **kwargs)

    b.model = Stopping(responses=['{"停在": "停", "不讲了": []}', CHAPTER])
    assert builders.write(b.svc, b.nid, b.card).state == "stopped"
    [row] = b.rows()
    assert (row["status"], row["story_synced"]) == ("planned", False) and len(b.model.calls) == 1


def test_the_chat_tool_only_starts_the_split_and_says_so(tmp_path):
    b = Book(tmp_path, "一")
    tools = {t.name: t for t in build_tools(b.svc.chat._tool_context(b.nid, f"card:{b.card}"))}
    b.refill(split_reply([(1, 1)]), outline_reply("一。"))
    text, events = tools["split_chapters"].func(opinion="慢一点")
    assert "已经开始分章" in text and "还没有分好" in text and events == [{"event": "planned", "data": {}}]
    builders.finish_jobs(b.svc, b.nid)
    assert "## 作者的意见\n慢一点" in b.model.calls[0][1] and len(b.spans()) == 1
    b.do(route.cut, b.steps[0], b.steps[0])
    text, events = tools["split_chapters"].func()
    assert text.startswith("失败，库里什么都没改：没分成") and events == []  # 没有步了


# ---- 只算不问的 ----


def pieces(b) -> list[tuple]:
    number = {x: n for n, x in enumerate(b.steps, 1)}
    found = b.do(lambda s: chapter_plans.open_pieces(route.read(s, b.card)))
    title = {x["id"]: x["title"] for x in b.route().chapters}
    return [(title.get(x["after"]), [number[i] for i in x["step_ids"]]) for x in found]


def test_open_pieces_go_around_locked_chapters(tmp_path):
    b = Book(tmp_path, *"一二三四五六")
    assert pieces(b) == [(None, [1, 2, 3, 4, 5, 6])]
    b.written("甲", b.steps[1])
    b.written("乙", b.steps[3], b.steps[4])
    assert pieces(b) == [(None, [1]), ("甲", [3]), ("乙", [6])]
    b.written("没有步的", *[])
    assert pieces(b) == [(None, [1]), ("甲", [3]), ("没有步的", [6])]


def test_the_plan_goes_with_the_card(tmp_path):
    b = split_done(tmp_path, "一", "二", spans=[(1, 1), (2, 2)])
    b.split(split_reply([(1, 2)]), outline_reply("都讲。"))
    b.svc.delete_card(b.nid, b.card)
    assert b.do(lambda s: s.query(ChapterPlan).count()) == 0
