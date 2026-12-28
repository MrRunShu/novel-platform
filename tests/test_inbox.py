"""待处理：每一种都是答一次就消失、答两次报已处理；页面和聊天拿到的是同一份，用同一种回答。"""

import builders
import fake_app
import pytest
from conftest import chat_session
from fake_story import Teller, fault, new, thought
from fastapi.testclient import TestClient
from tale import AIMS, Tale

from novel_platform import deduce, inbox
from novel_platform.app import create_app
from novel_platform.chat import page
from novel_platform.errors import Conflict, InvalidInput
from novel_platform.llm.client import load_prompt
from novel_platform.planning import promote, stages, volume_plan
from novel_platform.storage import (
    abilities,
    cardstore,
    changes,
    chapterstore,
    characters,
    deduction,
    entries,
    issues,
    kinds,
    lines,
    novels,
    pending,
    reworks,
    setting_edit,
    setting_view,
    tiers,
    timeline,
)
from novel_platform.storage.models import Character, Entry


class Book:
    """一本空书和它的网页接口；模型用 fake_app 的，每件活都走得完。"""

    def __init__(self, root) -> None:
        self.root = root
        fake_app._calls.clear()
        fake_app._teller = Teller()
        app, _ = fake_app.build(root)
        self.svc = app.state.service
        self.client = TestClient(app)
        self.nid = builders.book(self.svc.root, "")
        self.sid = chat_session(self.svc, self.nid, "world")
        self.url = f"/api/novels/{self.nid}"

    def wait(self) -> None:
        builders.finish_jobs(self.svc, self.nid)

    def inbox(self, card: str | None = None) -> list[dict]:
        return self.client.get(f"{self.url}/inbox", params={"card": card} if card else {}).json()

    def only(self, kind: str) -> dict:
        [found] = [x for x in self.inbox() if x["id"].startswith(f"{kind}:")]
        return found

    def act(self, item: dict, key: str, **more) -> dict:
        """答一次，看它消失；再答一次，看它报已处理。"""
        done = self.client.post(f"{self.url}/inbox/{item['id']}/act", json={"key": key, **more})
        assert done.status_code == 200, done.text
        self.wait()
        assert item["id"] not in [x["id"] for x in self.inbox()]
        again = self.client.post(f"{self.url}/inbox/{item['id']}/act", json={"key": key, **more})
        assert again.status_code == 409 and "处理过" in again.json()["detail"]
        return done.json()

    def said(self, *events: str) -> list[dict]:
        """程序留在对话里的行。"""
        shown = self.svc.chat.history(self.nid, self.sid)["messages"]
        return [x["data"] for x in shown if x.get("event") in events]

    def session(self):
        return novels.session(self.root, self.nid)

    def card(self, **more) -> str:
        return builders.card(self.root, self.nid, body="# 过江\n\n他要过江", **more)

    def waiting(self) -> set[str]:
        """还等着点头的设定和人物的名字。"""
        with self.session() as s:
            view = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
        return {x["name"] for x in [*view.entries, *view.people] if x.get("pending")}


@pytest.fixture
def book(tmp_path):
    return Book(tmp_path)


# ---- 开书 ----


def test_a_new_book_asks_which_world_and_a_template_answers_it(book):
    item = book.only("open")
    assert (item["type"], item["kind"], item["title"]) == ("template", "decision", "想写什么样的世界？")
    book.act(item, "yes", picks=["road"])
    assert book.svc.opening.look(book.nid)["step"] != "base"
    following = book.only("open")
    assert following["type"] == "question" and following["options"][0].keys() == {"key", "text", "effect"}
    assert book.said("done")[0]["answer"] == "用这份模板"


def test_starting_from_scratch_asks_open_questions_that_take_his_own_words(book):
    book.act(book.only("open"), "no")
    item = book.only("open")
    assert item["type"] == "question" and "options" not in item and item["free_text"]
    book.act(item, "own", text="人人都会飞")
    assert book.only("open")["title"] != item["title"]


def test_pending_settings_wait_until_the_opening_asks_for_all_of_them(book):
    book.act(book.only("open"), "yes", picks=["road"])
    with book.session() as s:
        entries.create(s, kinds.PLACE, "补给站", pending=True)
    assert not [x for x in book.inbox() if x["id"].startswith("pending:")]
    book.svc.opening.stop(book.nid)
    assert book.only("pending")


@pytest.mark.parametrize(("state", "shown"), [("running", 0), ("done", 0), ("stopped", 1), ("failed", 1)])
def test_between_two_jobs_of_the_opening_the_settings_stay_out_of_sight(book, monkeypatch, state, shown):
    """一件刚做完、下一件还没接上：谁也没占着这本书，也没在问。"""
    with book.session() as s:
        entries.create(s, kinds.PLACE, "补给站", pending=True)
    now = {**book.svc.opening.look(book.nid), "fresh": False, "step": "hero", "question": None, "job": {"state": state}}
    monkeypatch.setattr(book.svc.opening, "look", lambda novel_id: now)
    assert len([x for x in book.inbox() if x["id"].startswith("pending:")]) == shown


# ---- 推演 ----


def test_every_question_of_a_push_is_one_item_and_he_answers_it_once(tmp_path):
    odd = {
        ("deduce_think", 1): thought("桥断了", 走向不同=True, 新东西=[new("老葛")]),
        ("review_route", 0): [{"漏洞": [fault("第5件事", 步=5)], "可以更好": []}],
    }
    t = Tale(tmp_path, Teller(odd))
    client = TestClient(create_app(t.svc))
    url = f"/api/novels/{t.nid}/inbox"

    def items():
        return client.get(url, params={"card": t.card}).json()

    def act(item, key):
        done = client.post(f"{url}/{item['id']}/act", json={"key": key})
        assert done.status_code == 200, done.text
        assert client.post(f"{url}/{item['id']}/act", json={"key": key}).status_code == 409
        t.wait(done.json()["job"])

    t.push("ask")
    [way] = items()
    assert (way["type"], way["kind"], way["body"]) == ("question", "decision", "桥断了")
    assert [x["text"] for x in way["options"]] == ["绕路", "硬闯"] and way["link"].startswith("step:")
    assert client.get(url).json() == [way]  # 全书的清单里也是同一件；推演带出来的新人物不另摆
    act(way, way["options"][1]["key"])
    seen = []
    while asked := [x for x in items() if x["id"].startswith("ask:")]:
        [item] = asked
        seen.append(item["type"])
        act(item, "yes" if item["type"] == "batch" else "ignore")
    assert seen == ["question", "batch"]
    assert t.steps[0]["choice"] == "硬闯" and t.settings()["老葛"] is False


def test_an_issue_left_on_the_card_is_handled_three_ways(tmp_path):
    t = Tale(tmp_path, Teller())
    steps = builders.steps(tmp_path, t.nid, t.card, "桥断了", "上了船")
    with t.session() as s:
        deduction.set_aims(s, t.card, AIMS)
        for n, text in enumerate(("为什么不坐船", "他哪来的钱", "船太小")):
            issues.add(s, f"k{n}", text, step_id=steps[1], weak=n == 2)
    first, second, tip = inbox.listing(t.svc, t.nid, t.card)
    assert (first["kind"], tip["kind"], tip["title"][:5]) == ("issue", "tip", "第 2 步")
    assert [x["key"] for x in first["options"]] == ["fix", "line", "ignore"]
    for item, key in ((first, "ignore"), (second, "line")):
        assert inbox.act(t.svc, t.nid, item["id"], inbox.Reply(key))["change_id"]
        with pytest.raises(Conflict, match="处理过"):
            inbox.act(t.svc, t.nid, item["id"], inbox.Reply(key))
    assert [x["state"] for x in lines.list_lines(tmp_path, t.nid)] == [lines.CANDIDATE]
    job = inbox.act(t.svc, t.nid, tip["id"], inbox.Reply("fix"))["job"]
    assert job["kind"] == deduce.KIND
    t.wait(job)


# ---- 融合 ----


def test_a_blend_plan_is_shown_whole_and_can_be_redone_then_taken(book):
    book.svc.blending.propose(book.nid, "road", ["jp"], "")
    book.wait()
    item = book.only("blend")
    assert item["type"] == "blend" and " ＋ " in item["title"] and item["blend"]["state"] == "ready"
    book.act(item, "own", text="再冷一点")
    again = book.only("blend")
    assert again["id"] != item["id"]
    book.act(again, "yes")
    report = book.said("report")[-1]
    assert report["title"] == "融合好了" and report["change_id"]


# ---- 等点头的设定、新线、变化 ----


@pytest.fixture
def filled(book) -> str:
    """一张写过一章的卡，带出一个新人物、一条新线、一次变化；书里另有一条和卡无关的新设定、一套新体系。返回卡 id。"""
    card = book.card()
    chapter = builders.chapter(book.root, book.nid, card)
    [step] = builders.steps(book.root, book.nid, card, "桥断了")
    hero = builders.person(book.root, book.nid, "岑野")
    with book.session() as s:
        characters.create(s, "老葛", intro="撑船的", pending=True, from_step=step)
        characters.record(s, hero, "状态", "落水", chapter, value="着凉", pending=True)
        entries.create(s, kinds.PLACE, "渡口", intro="没人敢去", pending=True)
        data = {"name": "营地", "layers": [{"name": "级"}], "items": [{"name": "一级"}]}
        abilities.propose(s, "搭了一套等级", [{"op": "add", "parent": "root", "kind": "system", "data": data}])
    builders.create_line(book.root, book.nid, "爹的下落", "找到爹", state=lines.PENDING, used_in=f"card:{card}")
    return card


def _batch(book, card: str) -> dict:
    [found] = [x for x in book.inbox() if x["type"] == "batch" and x["card_id"] == card]
    return found


def _names(item: dict) -> set[str]:
    return {x["name"] for group in item["groups"] for x in group["items"]}


def test_new_things_are_grouped_by_card_and_taken_in_one_go(book, filled):
    mine = _batch(book, filled)
    assert [g["kind"] for g in mine["groups"]] == ["person", "line"]
    assert {"老葛", "爹的下落"} < _names(mine) and len(_names(mine)) == 3
    assert all(x["link"] for g in mine["groups"] for x in g["items"])
    assert _names(_batch(book, "")) == {"渡口", "营地"}
    assert book.inbox(filled) == [mine]  # 故事卡页只看这张卡的，是同一件

    change_id = book.act(mine, "yes")["change_id"]
    assert "老葛" not in book.waiting() and "渡口" in book.waiting()
    assert [x["state"] for x in lines.list_lines(book.root, book.nid)] == [""]
    assert changes.undo(book.root, book.nid, change_id)["done"]  # 一次撤回
    assert "老葛" in book.waiting()


def test_what_he_leaves_unpicked_is_refused_and_not_asked_again(book, filled):
    mine = _batch(book, filled)
    person = next(x["id"] for g in mine["groups"] for x in g["items"] if x["name"] == "老葛")
    book.act(mine, "yes", picks=[person])
    assert "老葛" not in book.waiting()
    assert lines.list_lines(book.root, book.nid) == [] and book.inbox(filled) == []


def test_if_one_fails_none_of_them_counts(book, filled, monkeypatch):
    mine, real = _batch(book, filled), lines.accept

    def broken(*args, **kwargs):
        real(*args, **kwargs)
        raise RuntimeError("写到一半")

    monkeypatch.setattr(lines, "accept", broken)
    with pytest.raises(RuntimeError):
        inbox.act(book.svc, book.nid, mine["id"], inbox.Reply("yes"))
    assert "老葛" in book.waiting() and lines.list_lines(book.root, book.nid)[0]["state"] == "pending"


# ---- 故事卡、分章 ----


def test_a_card_the_ai_proposed_is_taken_or_refused_and_the_line_in_chat_knows_it_was_undone(book):
    kept, dropped = (book.card(source="ai", pending=cardstore.PENDING_NEW) for _ in range(2))
    first, second = (x for x in book.inbox() if x["id"].startswith("card:"))
    assert first["type"] == "proposal" and first["title"] == "过江"
    change_id = book.act(first, "yes")["change_id"]
    book.act(second, "no", reason="太普通")
    states = [cardstore.read_card(book.root, book.nid, x)["pending"] for x in (kept, dropped)]
    assert states == [cardstore.NO_PENDING, cardstore.PENDING_REJECTED]
    assert [x["answer"] for x in book.said("done")] == ["采纳", "不要，太普通"]
    changes.undo(book.root, book.nid, change_id)
    taken, refused = book.said("done")
    assert taken["undone"] is True and "undone" not in refused


# ---- 出错、开推、占着 ----


def test_a_failed_job_can_go_on_from_where_it_broke(tmp_path):
    t = Tale(tmp_path, Teller({("deduce_think", 3): ["不是格式"] * 3}))
    assert t.push("auto")["state"] == "failed"
    [item] = inbox.listing(t.svc, t.nid, t.card)
    assert (item["type"], item["yes"]) == ("error", "从中断处继续") and item["body"]
    again = inbox.act(t.svc, t.nid, item["id"], inbox.Reply("yes"))["job"]
    with pytest.raises(Conflict, match="处理过"):
        inbox.act(t.svc, t.nid, item["id"], inbox.Reply("yes"))
    t.wait(again)
    assert t.account and not [x for x in inbox.listing(t.svc, t.nid, t.card) if x["kind"] == "error"]


def test_a_failed_job_can_be_put_away(tmp_path):
    t = Tale(tmp_path, Teller({("deduce_think", 1): ["不是格式"] * 3}))
    t.push("auto")
    [item] = inbox.listing(t.svc, t.nid)
    assert inbox.act(t.svc, t.nid, item["id"], inbox.Reply("no")) == {}
    assert inbox.listing(t.svc, t.nid) == []


def test_the_push_card_of_the_old_page_still_starts_a_push(book):
    card = book.card()
    url = f"{book.url}/inbox/push:{card}/act"
    refused = book.client.post(url, json={"key": "yes", "origin": "身无分文"})
    assert refused.status_code == 400 and "终点" in refused.json()["detail"]
    body = {"key": "yes", "origin": "身无分文", "ending": "站在对岸", "pace": "light", "until": "steps", "steps": 2}
    assert book.client.post(url, json=body).json()["job"]["kind"] == "push"
    book.wait()
    with book.session() as s:
        aims = deduction.aims(s, card)
    assert (aims["opening"], aims["endpoint"], aims["pace"]) == ("身无分文", "站在对岸", "轻松")
    assert "relay" not in book.client.get(f"{book.url}/next", params={"card": card}).json()


def test_a_busy_card_is_refused_with_409_and_says_who_holds_it(book):
    card = book.card()
    builders.steps(book.root, book.nid, card, "一")
    with builders.busy_card(book.svc, book.nid, card):
        refused = book.client.post(f"{book.url}/cards/{card}/chapter-plan", json={})
    assert refused.status_code == 409 and refused.json()["detail"] == "正在写第 1 章，请等它完成。"


# ---- 正文 ----


_FIRST = "他翻开手册，一页一页数过去，一共多出来三页。"
BODY = f"{_FIRST}\n\n灯灭了。\n\n有人敲门。\n\n他没有动。"


def test_a_flaw_in_the_text_is_fixed_by_rewriting_that_paragraph_only_and_he_sees_it_first(book):
    card = book.card()
    chapter = builders.chapter(book.root, book.nid, card, body=BODY)
    with book.session() as s:
        issues.add(s, "chapter_flaw", "灯前面已经灭过了", chapter_id=chapter, quote="灯灭了。")
    flaw = book.only("issue")
    assert flaw["title"].startswith("第 1 章：") and flaw["options"][0]["key"] == "fix"
    book.act(flaw, "fix")
    revised = book.only("rework")  # 改好了先给他看；问题这时不再摆着
    assert revised["type"] == "proposal" and revised["diff"][0]["before"] == "灯灭了。"
    assert _body(book, card) == BODY

    change_id = book.act(revised, "yes")["change_id"]
    assert "（改过）灯灭了。" in _body(book, card) and not [x for x in book.inbox() if x["id"].startswith("issue:")]
    others = book.only("others")  # 采用以后，别处因此对不上的再列出来
    assert others["type"] == "batch" and len(others["groups"][0]["items"]) == 1
    book.act(others, "no")
    assert changes.undo(book.root, book.nid, change_id)["done"]
    assert _body(book, card) == BODY and book.only("rework")["id"] == revised["id"]  # 改好的又等他定
    book.act(book.only("rework"), "no")
    assert book.only("issue")["id"] == flaw["id"]


def test_refusing_the_rewrite_leaves_the_text_and_the_flaw(book):
    card = book.card()
    chapter = builders.chapter(book.root, book.nid, card, body=BODY)
    with book.session() as s:
        issues.add(s, "chapter_flaw", "灯前面已经灭过了", chapter_id=chapter, quote="灯灭了。")
    book.act(book.only("issue"), "fix")
    book.act(book.only("rework"), "no")
    assert _body(book, card) == BODY and book.only("issue")


def test_what_no_longer_fits_the_text_goes_away_by_itself(book):
    card = book.card()
    chapter = builders.chapter(book.root, book.nid, card, body=BODY)
    url = f"{book.url}/cards/{card}"
    note = {"chapter_id": chapter, "index": 1, "before": "灯灭了。", "text": "写慢一点"}

    def rework():
        assert book.client.post(f"{url}/rework", json={"notes": [note]}).status_code == 200
        book.wait()

    rework()
    assert book.only("rework")
    edit = {"chapter_id": chapter, "index": 1, "before": "灯灭了。", "value": "灯一盏盏灭了。"}
    book.client.put(f"{url}/paragraphs", json={"edits": [edit]})  # 他自己改过那一段
    assert book.inbox(card) == []

    book.client.put(f"{url}/paragraphs", json={"edits": [{**edit, "before": edit["value"], "value": "灯灭了。"}]})
    change_id = book.act(book.only("rework"), "yes")["change_id"]  # 又改回原样，这一件还作数
    assert book.only("others")
    changes.undo(book.root, book.nid, change_id)
    assert [x for x in book.inbox(card) if x["id"].startswith("others:")] == []
    again = book.only("rework")  # 撤了采用，改好的那几段又等他定，不用重新花钱改
    assert again["diff"][0]["before"] == "灯灭了。"
    declined = book.act(again, "no")["change_id"]
    assert book.said("done")[-1]["answer"] == again["no"] == "保留原文"
    assert book.inbox(card) == []
    changes.undo(book.root, book.nid, declined)
    assert book.only("rework")["id"] == again["id"]


def test_a_rewrite_he_has_not_answered_survives_the_next_job_on_the_same_card(book):
    card = book.card()
    chapter = builders.chapter(book.root, book.nid, card, body=BODY)
    url = f"{book.url}/cards/{card}"

    def rework(index, before):
        note = {"chapter_id": chapter, "index": index, "before": before, "text": "写慢一点"}
        assert book.client.post(f"{url}/rework", json={"notes": [note]}).status_code == 200
        book.wait()

    rework(1, "灯灭了。")
    first = book.only("rework")
    builders.steps(book.root, book.nid, card, "桥断了")
    assert book.client.post(f"{url}/chapter-plan", json={"auto": True}).status_code == 200  # 不拦他干别的
    book.wait()
    rework(3, "他没有动。")
    both = [x for x in book.inbox(card) if x["id"].startswith("rework:")]
    assert both[0] == first and [x["diff"][0]["before"] for x in both] == ["灯灭了。", "他没有动。"]

    book.act(both[1], "no")
    book.act(first, "yes")
    assert "（改过）灯灭了。" in _body(book, card) and "\n\n他没有动。" in _body(book, card)
    with book.session() as s:
        assert [bool(x["result"]["edits"]) for x in reworks.waiting(s)] == [False]  # 只剩别处对不上的
    book.act(book.only("others"), "no")
    with book.session() as s:
        assert reworks.waiting(s) == []


def test_the_window_that_answers_second_is_told_it_is_done_whatever_went_wrong(book, monkeypatch):
    builders.entry(book.root, book.nid, kinds.PLACE, "灰河镇", pending=True)
    item = book.only("pending")

    def beaten(root, novel_id, verb, chosen):
        monkeypatch.undo()
        pending.decide(root, novel_id, verb, chosen)  # 另一个窗口抢先一步
        raise InvalidInput("这一项不是待确认的")

    monkeypatch.setattr(inbox.pending, "decide", beaten)
    with pytest.raises(Conflict, match="处理过"):
        inbox.act(book.svc, book.nid, item["id"], inbox.Reply("yes"))


def test_a_rewrite_of_a_deleted_chapter_is_no_longer_offered(book):
    card = book.card()
    chapter = builders.chapter(book.root, book.nid, card, body=BODY)
    with book.session() as s:
        issues.add(s, "chapter_flaw", "灯前面已经灭过了", chapter_id=chapter, quote="灯灭了。")
    book.act(book.only("issue"), "fix")
    book.svc.delete_chapter(book.nid, card, chapter)
    assert book.inbox(card) == []
    with book.session() as s:
        assert reworks.waiting(s) == []


def test_deleting_a_volume_takes_the_failed_jobs_of_its_cards_along(book):
    volume = builders.volume(book.root, book.nid)
    card = builders.card(book.root, book.nid, volume)

    def broken(job):
        raise InvalidInput("写不出来")

    for owner in (volume, card, stages.names_owner(card)):
        book.svc.jobs.start(book.nid, owner, stages.DESCRIBE, "写阶段介绍", broken)
    book.wait()
    assert len([x for x in book.inbox() if x["id"].startswith("job:")]) == 3
    book.svc.delete_volume(book.nid, volume)
    assert [x for x in book.inbox() if x["id"].startswith("job:")] == []


def _body(book, card: str) -> str:
    return chapterstore.read_card_chapters(book.root, book.nid, card)[0]["body"]


def test_a_person_who_grew_is_moved_up_in_one_click(book):
    card = book.card()
    who = builders.character(book.root, book.nid, "船家", tier="工具人")
    with book.session() as s:
        tiers.suggest(s, card, who, "次要人物", "替主角引开了追兵")
    item = book.only("issue")
    assert item["kind"] == "tip" and item["options"][0]["text"] == "升为次要人物"
    book.act(item, "raise")
    reminder = book.only("issue")
    assert (reminder["title"], reminder["link"]) == ("把他的细节补上", who) and "办事方式" in reminder["body"]
    assert [x["key"] for x in reminder["options"]] == ["ignore"]
    with book.session() as s:
        people = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST).people
    assert [x["tier"] for x in people] == ["次要人物"]


# ---- 阶段卡、卷纲、升级 ----


def test_the_three_questions_of_a_volume_are_answered_like_any_other(book):
    made = volume_plan.create(book.svc, book.nid, {"premise": "他要过江"})["id"]
    first = book.only("volume")
    assert (first["title"], first["link"]) == ("这一卷写到什么算完？", f"volume:{made}")
    book.act(first, "own", text="他站在对岸")
    book.act(book.only("volume"), "skip")  # 你来定：给几个选项
    picked = book.only("volume")
    assert [x["key"] for x in picked["options"]] == ["o1", "o2", "o3"]
    assert book.act(picked, "rest")["job"]["kind"] == "volume"
    plan = book.client.get(f"{book.url}/volumes/{made}").json()
    assert plan["ending"] == {"text": "他站在对岸", "by": "user"} and plan["plan"]["question"] is None
    [told] = [x for x in book.said("report") if x["title"] == "卷纲写好了"]
    assert (told["link"], bool(told["change_id"])) == (f"volume:{made}", True)

    volume_plan.edit(book.svc, book.nid, made, {"ending": "他没能过江"})
    stale = book.only("outdated")
    assert stale["kind"] == "tip" and "做成了没有" in stale["body"]
    assert book.act(stale, "yes")["job"]["kind"] == "volume"


def test_a_promotion_that_stops_to_ask_is_not_taken_for_a_push(book):
    card = book.card()
    promote.start(book.svc, book.nid, card)
    book.wait()
    asked = book.only("ask")
    assert (asked["label"], asked["title"], asked["card_id"]) == ("卷纲", "这一卷写到什么算完？", card)
    assert book.act(asked, "own", text="他站在对岸")["job"]["kind"] == "promote"
    [volume] = [x for x in book.client.get(f"{book.url}/shelf").json() if x["kind"] == "volume"]
    assert book.client.get(f"{book.url}/volumes/{volume['id']}").json()["ending"]["text"] == "他站在对岸"
    assert [x["title"] for x in book.said("report")] == ["升级为卷了"]


# ---- 第一次用的作者撞上的 ----


def test_everything_new_in_one_chapter_is_asked_in_one_card(book):
    card = book.card()
    chapter = builders.chapter(book.root, book.nid, card, "正文。")
    with book.session() as s:
        hero = characters.create(s, "岑野", tier="主角")
        characters.record(s, hero, "状态", "左臂断了", chapter, value="断了", pending=True)
        characters.create(s, "守夜的老周", born=chapter, pending=True, source="ai")
        entries.create(s, kinds.PLACE, "渡口", born=chapter, pending=True, source="ai")
    item = book.only("pending")
    assert item["title"] == "3 样新内容，采纳吗？" and item["card_id"] == card
    book.act(item, "yes")


def _cells(item) -> dict:
    return {(g["of"], x["name"]): x["text"] for g in item["groups"] for x in g["items"]}


def _pick(item, *names) -> list[str]:
    return [x["id"] for g in item["groups"] for x in g["items"] if x["name"] in names]


def test_what_ai_changed_on_a_person_is_decided_cell_by_cell(book):
    """改了的每一格各占一样：勾了的收下，没勾的就是不要，退回原样，不再问。"""
    with book.session() as s:
        old = characters.create(s, "岑野", tier="主角", intro="守夜人", stance="钟不能停")
        setting_edit.propose(s, f"person:{old}", {"tags": ["嘴硬"], "identity": "普通年轻人", "stance": ""})
    item = book.only("pending")
    assert item["title"] == "3 样改动，采纳吗？"
    assert _cells(item) == {
        ("岑野", "性格标签"): "嘴硬",
        ("岑野", "身份和经历"): "普通年轻人",
        ("岑野", "立场"): "（清空）",
    }
    book.act(item, "yes", picks=_pick(item, "身份和经历"))
    with book.session() as s:
        now = s.get(Character, old)
        assert (now.identity, now.tags, now.stance, now.state) == ("普通年轻人", [], "钟不能停", "") and now.mine
    assert not [x for x in book.inbox() if x["id"].startswith("pending:")]


def test_what_he_has_an_opinion_on_is_left_for_ai_while_the_rest_is_settled(book):
    with book.session() as s:
        old = characters.create(s, "岑野", stance="钟不能停")
        setting_edit.propose(s, f"person:{old}", {"tags": ["嘴硬"], "identity": "普通年轻人", "stance": "钟可以停"})
    item = book.only("pending")
    book.act(item, "yes", picks=_pick(item, "身份和经历"), held=_pick(item, "性格标签"))
    [[left]] = [g["items"] for g in book.only("pending")["groups"]]
    assert left["text"] == "性格标签：嘴硬"
    with book.session() as s:
        assert (s.get(Character, old).identity, s.get(Character, old).stance) == ("普通年轻人", "钟不能停")


def test_a_new_person_can_be_taken_in_part_and_a_changed_place_too(book):
    with book.session() as s:
        new = characters.create(s, "老周", intro="看门的", manner="先问价钱", pending=True, source="ai")
        place = entries.create(s, kinds.PLACE, "渡口", rules=["夜里不开船"], intro="老渡口")
        setting_edit.propose(s, f"entry:{place}", {"intro": "新渡口"}, rules=["夜里也开船"])
    item = book.only("pending")
    assert _cells(item) == {
        ("渡口", "介绍"): "新渡口",
        ("渡口", "规则"): "加上：夜里也开船\n去掉：夜里不开船",
        ("老周", "一句话"): "看门的",
        ("老周", "办事方式"): "先问价钱",
    }
    book.act(item, "yes", picks=_pick(item, "一句话", "介绍"))
    with book.session() as s:
        assert (s.get(Character, new).intro, s.get(Character, new).manner) == ("看门的", "")
        assert s.get(Entry, place).intro == "新渡口" and [r.text for r in entries.rules_of(s, place)] == ["夜里不开船"]


def test_a_question_is_remembered_with_its_card_and_step(tmp_path):
    odd = {("deduce_think", 1): thought("桥断了", 走向不同=True)}
    t = Tale(tmp_path, Teller(odd, ends_at=2))
    sid = chat_session(t.svc, t.nid, "world")
    job = t.push("ask")
    question = f"ask:{job['detail']['question']['id']}"
    done = inbox.act(t.svc, t.nid, question, inbox.Reply("skip"))
    t.wait(done["job"])
    cardstore.write_card(t.root, t.nid, t.card, "# 夜渡\n他要过江")
    [row] = [x["data"] for x in t.svc.chat.history(t.nid, sid)["messages"] if x.get("event") == "done"]
    assert (row["title"], row["answer"]) == ("「夜渡」第 1 步：他怎么办？", "跳过，由 AI 来定")


def test_a_failure_says_so_once(tmp_path):
    t = Tale(tmp_path, Teller({("deduce_think", 1): ["不是 JSON"] * 3}))
    assert t.push()["state"] == "failed"
    [item] = [x for x in inbox.listing(t.svc, t.nid) if x["type"] == "error"]
    assert (item["label"], item["title"]) == ("没做完", "推演「过江」") and item["body"]
    assert "出错" not in item["label"] + item["title"]


def test_the_ai_is_told_the_name_of_the_button_on_the_card(tmp_path):
    t = Tale(tmp_path, Teller({("deduce_think", 1): thought("桥断了", 走向不同=True)}))
    t.push("ask")
    told = page.material(t.svc, t.nid, page.parse(f"card:{t.card}"), inbox.listing(t.svc, t.nid))["facing"]
    assert "跳过" in told
    assert "你来定”" not in load_prompt("chat_system")
