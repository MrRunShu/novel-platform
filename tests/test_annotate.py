"""按批注改章：Service、HTTP 接口、撤销。模型一律是假的。"""

import json

import builders
import pytest
from conftest import PLAN_GUIDE, FakeChat, fake_id
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import AgentOutputError, InvalidInput, NotFound
from novel_platform.service import Service
from novel_platform.storage import cardstore, changes, chapterstore, db
from novel_platform.storage.models import Card, Chapter


def reply(*edits, text="按批注改了第 2 章"):
    return json.dumps(
        {"changes": [{"target": t, "field": f, "value": v} for t, f, v in edits], "reply": text}, ensure_ascii=False
    )


class Book:
    """一张卡：第 1 章写完了，第 2、3 章待写；有终点。"""

    def __init__(self, tmp_path, responses=()):
        self.model = FakeChat(responses=list(responses))
        self.root = tmp_path
        self.svc = Service(tmp_path, FakeModels(lambda: self.model), plan_guide=PLAN_GUIDE)
        self.nid = self.svc.create_novel("书")
        self.card = builders.card(tmp_path, self.nid, body="# 入山\n\n卡纲", source="ai")
        self.c1 = builders.chapter(tmp_path, self.nid, self.card, title="一")
        self.c2, self.c3 = (
            builders.planned_chapter(tmp_path, self.nid, self.card, story=f"章纲{n}", end_state="门口") for n in (2, 3)
        )
        chapterstore.update_chapter(tmp_path, self.nid, self.card, self.c1, {"summary": "实际收在门口"})
        cardstore.set_card_endpoint(tmp_path, self.nid, self.card, "到了山顶")

    def note(self, kind="chapter_story", chapter=None, text="再慢一点"):
        return {"target": {"kind": kind, "chapter_id": chapter or self.c2}, "text": text}

    def apply(self, *notes):
        return self.svc.apply_annotations(self.nid, self.card, notes or [self.note()])

    def chapter(self, chapter_id):
        return chapterstore.read_chapter(self.root, self.nid, chapter_id)

    def endpoint(self):
        return cardstore.read_card(self.root, self.nid, self.card)["endpoint"]

    def touched_flags(self):
        with db.session(self.root, self.nid) as s:
            chapters = [s.get(Chapter, c).ai_touched for c in (self.c1, self.c2, self.c3)]
            return s.get(Card, self.card).ai_touched, chapters


def test_applies_valid_changes_and_marks_ai_touched(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "story", "慢慢打听"), ("card", "endpoint", "站在山顶"), text="改了两处"))
    out = b.apply()
    assert out["summary"] == "改了两处" and out["touched"] == [f"chapter:{b.c2}", "card"]
    assert b.chapter(b.c2)["story"] == "慢慢打听" and b.endpoint() == "站在山顶"
    assert b.touched_flags() == (True, [False, True, False])
    [record] = changes.read_changes(tmp_path, b.nid)
    assert record["who"] == "ai" and record["change_id"] == out["change_id"]
    prompt = b.model.calls[0][1]
    assert "对「第 2 章 · 章纲」：再慢一点" in prompt and f"[可改：chapter:{b.c2} / story]" in prompt
    assert "门口\n" not in prompt.replace("实际收在门口", "")  # 停在哪是后台的东西，作者没看见，也不给这里


def test_a_changed_story_is_treated_as_the_authors_own_words(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "story", "慢慢打听")))
    b.apply()
    assert not b.chapter(b.c2)["story_synced"]  # 开写前重对停在哪
    with db.session(tmp_path, b.nid) as s:
        assert s.get(Chapter, b.c2).touched == ["story"]  # 重新分章不动它


def test_a_finished_chapters_summary_can_change(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c1}", "summary", "实际停在门外")))
    out = b.apply(b.note("chapter_actual", b.c1, "太平了"))
    assert b.chapter(b.c1)["summary"] == "实际停在门外" and out["touched"] == [f"chapter:{b.c1}"]


@pytest.mark.parametrize("target, field", [("c2", "summary"), ("c2", "end_state"), ("card", "body"), ("nope", "story")])
def test_changes_outside_the_whitelist_are_asked_again_then_fail(tmp_path, target, field):
    b = Book(tmp_path)
    cell = {"c2": f"chapter:{b.c2}"}.get(target, target)
    b.model.refill(*[reply((cell, field, "乱改"))] * 3)
    with pytest.raises(AgentOutputError, match="不是可改的格子"):
        b.apply()
    assert len(b.model.calls) == 3 and changes.read_changes(tmp_path, b.nid) == []


def test_too_long_or_empty_changes_are_format_errors(tmp_path):
    b = Book(tmp_path)
    b.model.refill(*[reply((f"chapter:{b.c2}", "story", "长" * 2001))] * 3)
    with pytest.raises(AgentOutputError, match="最长"):
        b.apply()
    b.model.refill(*[reply()] * 3)
    with pytest.raises(AgentOutputError):
        b.apply()


def test_notes_on_missing_places_are_refused_before_asking(tmp_path):
    b = Book(tmp_path)
    with pytest.raises(InvalidInput, match="还没写完"):
        b.apply(b.note("chapter_actual", b.c2))
    with pytest.raises(NotFound):
        b.apply(b.note(chapter=fake_id("zzz")))
    assert b.model.calls == []


def test_annotating_does_not_accept_the_card(tmp_path):
    b = Book(tmp_path, [])
    b.model.refill(reply((f"chapter:{b.c2}", "story", "新的")))
    with db.session(tmp_path, b.nid) as s:
        s.get(Card, b.card).pending = "new"
    b.apply()
    assert cardstore.read_card(tmp_path, b.nid, b.card)["pending"] == "new"


def test_refused_while_writing(tmp_path):
    b = Book(tmp_path)
    with builders.busy_card(b.svc, b.nid, b.card), pytest.raises(InvalidInput, match="正在写第 1 章"):
        b.apply()
    assert b.model.calls == []


def test_undo_restores_the_old_values_and_asks_first_when_the_author_edited_one(tmp_path):
    b = Book(tmp_path)
    b.model.refill(*[reply((f"chapter:{b.c2}", "story", "新的"), ("card", "endpoint", "新终点"))] * 2)
    b.svc.undo_change(b.nid, b.apply()["change_id"])
    assert b.chapter(b.c2)["story"] == "章纲2" and b.endpoint() == "到了山顶"
    assert b.chapter(b.c2)["story_synced"] and b.touched_flags() == (False, [False] * 3)
    out = b.apply()
    cardstore.set_card_endpoint(tmp_path, b.nid, b.card, "作者自己改的终点")
    asked = b.svc.undo_change(b.nid, out["change_id"])
    assert not asked["done"] and [(k["table"], k["column"]) for k in asked["lost"]] == [("cards", "endpoint")]
    assert b.svc.undo_change(b.nid, out["change_id"], confirm=True)["done"] and b.endpoint() == "到了山顶"


def test_model_changing_nothing_is_reported_and_not_logged(tmp_path):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "story", "章纲2")))
    with pytest.raises(InvalidInput, match="没有改动"):
        b.apply()
    assert changes.read_changes(tmp_path, b.nid) == []


def test_a_failed_write_rolls_back_what_was_written(tmp_path, monkeypatch):
    b = Book(tmp_path)
    b.model.refill(reply((f"chapter:{b.c2}", "story", "新的"), (f"chapter:{b.c1}", "summary", "新摘要")))

    def broken(*args):
        raise InvalidInput("写不进去")

    monkeypatch.setattr(chapterstore, "update_chapter", broken)
    with pytest.raises(InvalidInput, match="写不进去"):
        b.apply()
    assert b.chapter(b.c2)["story"] == "章纲2"


def test_http_apply_undo_and_seen(tmp_path):
    b = Book(tmp_path)
    b.model.refill(*[reply((f"chapter:{b.c2}", "story", "新的"))] * 2)
    client = TestClient(create_app(b.svc))
    card = f"/api/novels/{b.nid}/cards/{b.card}"
    url, body = f"{card}/annotations/apply", {"notes": [b.note()]}
    got = client.post(url, json=body)
    assert got.status_code == 200 and set(got.json()) == {"change_id", "summary", "touched"}
    undo = f"/api/novels/{b.nid}/changes/{got.json()['change_id']}/undo"
    assert client.post(undo).json() == {"done": True, "lost": [], "kept": []}
    assert client.post(undo).status_code == 400
    assert client.post(url, json=body).status_code == 200 and b.touched_flags()[1][1]
    assert client.post(f"{card}/seen?focus=true").status_code == 200 and not b.touched_flags()[1][1]
    assert client.post(url, json={"notes": []}).status_code == 422
    assert client.post(url, json={"notes": [{"target": {"kind": "nonsense"}, "text": "x"}]}).status_code == 422
