"""按批注改章计划：Service、HTTP 接口、撤销仓库。模型一律是假的。"""

import json

import pytest
from conftest import GUIDE, PLAN_GUIDE, FakeChat, fake_id
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import AgentOutputError, InvalidInput, NotFound
from novel_platform.service import Service
from novel_platform.storage import cardplan, changes, db, plan, plan_undo
from novel_platform.storage.models import Card, Chapter, Faction, Person


def reply(*edits, text="按批注改了第 2 章的任务"):
    return json.dumps(
        {"changes": [{"target": t, "field": f, "value": v} for t, f, v in edits], "reply": text}, ensure_ascii=False
    )


@pytest.fixture(autouse=True)
def _clean():
    plan_undo._store.clear()
    yield
    plan_undo._store.clear()


class Book:
    """一张卡：第 1 章写完了，第 2、3 章待写；有终点和一条人物状态变化。"""

    def __init__(self, tmp_path, responses=()):
        self.model = FakeChat(responses=list(responses))
        self.root = tmp_path
        self.svc = Service(tmp_path, lambda: self.model, GUIDE, plan_guide=PLAN_GUIDE)
        self.nid = self.svc.create_novel("书")
        self.vol = plan.first_volume(tmp_path, self.nid)
        self.card = plan.new_card_id(tmp_path, self.nid)
        plan.add_card(tmp_path, self.nid, self.card, "开头", "# 入山\n\n卡纲", source="ai", volume=self.vol)
        done = plan.add_card_chapter(tmp_path, self.nid, self.card, "一", "正文", volume=self.vol)
        self.c1 = done["id"]
        self.c2, self.c3 = (
            plan.add_planned_chapter(tmp_path, self.nid, self.card, volume=self.vol, task=f"任务{n}")["id"]
            for n in (2, 3)
        )
        self.update(self.c1, summary="实际收在门口", task="一的任务", end_state="一的章末")
        self.update(self.c2, end_state="二的章末")
        plan.set_card_endpoint(tmp_path, self.nid, self.card, "到了山顶", volume=self.vol)
        with db.session(tmp_path, self.nid) as s:
            s.add(Faction(id=fake_id("fac"), position=1, name="小队"))
            s.add(Person(id=fake_id("per"), faction_id=fake_id("fac"), position=1, name="罗兰"))
        self.shift = cardplan.add_shift(
            tmp_path,
            self.nid,
            self.card,
            {"kind": "person", "person_id": fake_id("per"), "before": "天真", "after": "多疑", "chapter_id": self.c2},
            volume=self.vol,
        )["id"]

    def update(self, chapter_id, **fields):
        with db.session(self.root, self.nid) as s:
            row = s.get(Chapter, chapter_id)
            for name, value in fields.items():
                setattr(row, name, value)

    def note(self, kind="chapter_task", chapter=None, text="再慢一点"):
        return {"target": {"kind": kind, "chapter_id": chapter or self.c2}, "text": text}

    def apply(self, notes=None):
        return self.svc.apply_annotations(self.nid, self.vol, self.card, notes or [self.note()])

    def view(self):
        return cardplan.read_plan(self.root, self.nid, self.card, volume=self.vol)

    def chapter(self, chapter_id):
        return next(c for c in self.view()["chapters"] if c["id"] == chapter_id)

    def card_row(self):
        return plan.read_card(self.root, self.nid, self.card, volume=self.vol)

    def touched_flags(self):
        with db.session(self.root, self.nid) as s:
            return s.get(Card, self.card).ai_touched, {c: s.get(Chapter, c).ai_touched for c in self.chapters()}

    def chapters(self):
        return [self.c1, self.c2, self.c3]


def test_applies_valid_changes_and_marks_ai_touched(tmp_path):
    b = Book(tmp_path)
    b.model.refill(
        reply((f"chapter:{b.c2}", "task", "在山门口慢慢打听"), ("card", "endpoint", "站在山顶"), text="改了任务和终点")
    )
    out = b.apply()
    assert out["summary"] == "改了任务和终点"
    assert out["touched"] == [f"chapter:{b.c2}", "card"]
    assert b.chapter(b.c2)["task"] == "在山门口慢慢打听" and b.view()["endpoint"] == "站在山顶"
    card_flag, chapter_flags = b.touched_flags()
    assert card_flag is True and chapter_flags == {b.c1: False, b.c2: True, b.c3: False}
    [record] = changes.read_changes(tmp_path, b.nid)
    assert record["who"] == "ai" and record["summary"] == "改了任务和终点" and record["change_id"] == out["change_id"]
    prompt = b.model.calls[0][1]
    assert "再慢一点" in prompt and "第 2 章 · 本章任务" in prompt and f"chapter:{b.c2} / task" in prompt


def test_a_finished_chapters_summary_and_a_persons_state_can_change(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c1}", "summary", "实际停在门外"), (f"shift:{b.shift}", "after", "更多疑")))
    out = b.apply([b.note("chapter_actual", b.c1, "太平了"), {"target": {"kind": "head"}, "text": "罗兰更警惕"}])
    assert b.chapter(b.c1)["summary"] == "实际停在门外"
    assert next(s for s in b.view()["shifts"] if s["id"] == b.shift)["after"] == "更多疑"
    assert out["touched"] == [f"chapter:{b.c1}", "card"]
    assert "终点和人物状态变化" in b.model.calls[0][1] and "罗兰" in b.model.calls[0][1]


@pytest.mark.parametrize(
    "target, field",
    [
        ("c1", "task"),  # 已写章的任务
        ("c1", "end_state"),  # 已写章的章末
        ("c3", "end_state"),  # 最后一章的章末就是终点，要改终点
        ("c2", "summary"),  # 没写完的章没有实际结尾
        ("c2", "needs"),  # 不在白名单的字段
        ("card", "body"),
        ("nope", "task"),
    ],
)
def test_changes_outside_the_whitelist_are_asked_again_then_fail(tmp_path, target, field):
    b = Book(tmp_path)
    cell = {"c1": f"chapter:{b.c1}", "c2": f"chapter:{b.c2}", "c3": f"chapter:{b.c3}"}.get(target, target)
    bad = reply((cell, field, "乱改"))
    b.model.refill(bad, bad, bad)
    with pytest.raises(AgentOutputError, match="不是可改的格子"):
        b.apply()
    assert len(b.model.calls) == 3  # 一次加两次重问
    assert b.chapter(b.c1)["task"] == "一的任务" and b.view()["endpoint"] == "到了山顶"
    assert changes.read_changes(tmp_path, b.nid) == []


def test_a_plot_turning_cannot_change(tmp_path):
    b = Book(tmp_path)
    plot = cardplan.add_shift(
        tmp_path, b.nid, b.card, {"kind": "plot", "content": "起火", "chapter_id": b.c2}, volume=b.vol
    )["id"]
    b.model.refill(*[reply((f"shift:{plot}", "content", "不起火"))] * 3)
    with pytest.raises(AgentOutputError):
        b.apply()


def test_bad_reply_is_retried_and_the_second_try_applies(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c1}", "task", "x")), reply((f"chapter:{b.c2}", "task", "好的任务")))
    b.apply()
    assert b.chapter(b.c2)["task"] == "好的任务" and len(b.model.calls) == 2


def test_too_long_or_empty_changes_are_format_errors(tmp_path):
    b = Book(tmp_path)
    b.model.refill(*[reply((f"chapter:{b.c2}", "task", "长" * 501))] * 3)
    with pytest.raises(AgentOutputError, match="最长"):
        b.apply()
    b.model.refill(*[reply()] * 3)
    with pytest.raises(AgentOutputError):
        b.apply()


def test_notes_on_a_finished_chapters_task_or_end_are_refused_before_asking(tmp_path):
    b = Book(tmp_path)
    for kind in ("chapter_task", "chapter_end"):
        with pytest.raises(InvalidInput, match="只能批注实际结尾"):
            b.apply([b.note(kind, b.c1)])
    with pytest.raises(InvalidInput, match="还没写完"):
        b.apply([b.note("chapter_actual", b.c2)])
    with pytest.raises(NotFound):
        b.apply([b.note("chapter_task", fake_id("zzz"))])
    assert b.model.calls == []


def test_a_note_on_the_last_chapters_end_is_a_note_on_the_endpoint(tmp_path):
    b = Book(tmp_path, [reply(("card", "endpoint", "站在山顶看日出"))])
    b.apply([b.note("chapter_end", b.c3, "要看见日出")])
    assert "终点（最后一章的章末）" in b.model.calls[0][1]
    assert b.view()["endpoint"] == "站在山顶看日出"


def test_annotating_does_not_accept_the_card(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "task", "新任务")))
    with db.session(tmp_path, b.nid) as s:
        s.get(Card, b.card).pending = "new"
    b.apply()
    assert b.card_row()["pending"] == "new"


def test_refused_while_writing(tmp_path):
    b = Book(tmp_path)
    handle = b.svc.writers.start((b.nid, b.vol, b.card))
    with pytest.raises(InvalidInput, match="正在写章"):
        b.apply()
    b.model.refill(reply((f"chapter:{b.c2}", "task", "新任务")))
    plan_undo.add(b.nid, "abc", [])
    with pytest.raises(InvalidInput, match="正在写章"):
        b.svc.undo_plan_change(b.nid, b.vol, b.card, "abc")
    b.svc.writers.release(handle)
    assert b.model.calls == []


def test_undo_restores_the_old_values(tmp_path):
    b = Book(tmp_path)
    b.model.refill(
        reply(
            (f"chapter:{b.c2}", "task", "新任务"),
            (f"shift:{b.shift}", "before", "单纯"),
            ("card", "endpoint", "新终点"),
        )
    )
    out = b.apply()
    b.svc.undo_plan_change(b.nid, b.vol, b.card, out["change_id"])
    assert b.chapter(b.c2)["task"] == "任务2" and b.view()["endpoint"] == "到了山顶"
    assert next(s for s in b.view()["shifts"] if s["id"] == b.shift)["before"] == "天真"
    assert plan_undo.get(b.nid, out["change_id"]) is None
    with pytest.raises(NotFound):  # 撤销过一次就没了
        b.svc.undo_plan_change(b.nid, b.vol, b.card, out["change_id"])


def test_undo_clears_ai_touched_only_where_that_change_touched(tmp_path):
    b = Book(tmp_path)
    b.model.refill(
        reply((f"chapter:{b.c2}", "task", "第一次")),
        reply((f"chapter:{b.c3}", "task", "第二次"), ("card", "endpoint", "新终点")),
    )
    first, second = b.apply(), b.apply()
    assert b.touched_flags() == (True, {b.c1: False, b.c2: True, b.c3: True})
    b.svc.undo_plan_change(b.nid, b.vol, b.card, second["change_id"])
    assert b.touched_flags() == (False, {b.c1: False, b.c2: True, b.c3: False})  # 第一次改的 c2 标记还在
    b.svc.undo_plan_change(b.nid, b.vol, b.card, first["change_id"])
    assert b.touched_flags() == (False, {b.c1: False, b.c2: False, b.c3: False})


def test_undo_is_refused_once_the_author_edited_one_of_the_cells(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "task", "新任务"), ("card", "endpoint", "新终点")))
    out = b.apply()
    plan.set_card_endpoint(tmp_path, b.nid, b.card, "作者自己改的终点", volume=b.vol)
    with pytest.raises(InvalidInput, match="又被改过，不能直接撤销"):
        b.svc.undo_plan_change(b.nid, b.vol, b.card, out["change_id"])
    assert b.chapter(b.c2)["task"] == "新任务" and b.view()["endpoint"] == "作者自己改的终点"  # 整体拒绝，一格都没动
    assert plan_undo.get(b.nid, out["change_id"]) is not None


def test_undo_store_is_keyed_by_change_id(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "task", "第一次")), reply((f"chapter:{b.c3}", "task", "第二次")))
    first, second = b.apply(), b.apply()
    assert first["change_id"] != second["change_id"]
    b.svc.undo_plan_change(b.nid, b.vol, b.card, second["change_id"])
    assert b.chapter(b.c3)["task"] == "任务3" and b.chapter(b.c2)["task"] == "第一次"
    b.svc.undo_plan_change(b.nid, b.vol, b.card, first["change_id"])
    assert b.chapter(b.c2)["task"] == "任务2"


def test_model_changing_nothing_is_reported_and_not_logged(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "task", "任务2")))
    with pytest.raises(InvalidInput, match="没有改动"):
        b.apply()
    assert changes.read_changes(tmp_path, b.nid) == []


def test_a_failed_write_rolls_back_what_was_written(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "task", "新任务"), (f"chapter:{b.c1}", "summary", "新摘要")))
    original = plan.update_chapter

    def flaky(root, nid, card, chapter_id, fields, *, volume):
        if chapter_id == b.c1:
            raise InvalidInput("写不进去")
        original(root, nid, card, chapter_id, fields, volume=volume)

    plan.update_chapter = flaky
    try:
        with pytest.raises(InvalidInput, match="写不进去"):
            b.apply()
    finally:
        plan.update_chapter = original
    assert b.chapter(b.c2)["task"] == "任务2"


def test_http_apply_and_undo(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "task", "新任务")))
    client = TestClient(create_app(b.svc))
    base = f"/api/novels/{b.nid}/volumes/{b.vol}/cards/{b.card}/annotations"
    body = {
        "notes": [{"target": {"kind": "chapter_task", "chapter_id": b.c2}, "label": "第 2 章 · 本章任务", "text": "慢"}]
    }
    got = client.post(base + "/apply", json=body)
    assert got.status_code == 200 and set(got.json()) == {"change_id", "summary", "touched"}
    assert client.post(base + "/undo/" + got.json()["change_id"]).json() == {"ok": True}
    assert b.chapter(b.c2)["task"] == "任务2"
    assert client.post(base + "/undo/" + got.json()["change_id"]).status_code == 404
    assert client.post(base + "/apply", json={"notes": []}).status_code == 422
    bad = {"notes": [{"target": {"kind": "nonsense"}, "text": "x"}]}
    assert client.post(base + "/apply", json=bad).status_code == 422


def test_http_refuses_while_writing(tmp_path):
    b = Book(tmp_path)
    client = TestClient(create_app(b.svc))
    handle = b.svc.writers.start((b.nid, b.vol, b.card))
    body = {"notes": [{"target": {"kind": "chapter_task", "chapter_id": b.c2}, "text": "慢"}]}
    url = f"/api/novels/{b.nid}/volumes/{b.vol}/cards/{b.card}/annotations/apply"
    assert client.post(url, json=body).status_code == 400
    b.svc.writers.release(handle)
    assert b.model.calls == []


def test_ai_touched_is_cleared_by_seen_focus(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "task", "新任务")))
    b.apply()
    client = TestClient(create_app(b.svc))
    client.post(f"/api/novels/{b.nid}/volumes/{b.vol}/cards/{b.card}/seen?focus=true")
    assert b.touched_flags() == (False, {b.c1: False, b.c2: False, b.c3: False})
