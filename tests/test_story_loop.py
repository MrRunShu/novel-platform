"""一章一章往下写，从页面接口和聊天里走通：下一步 → 起草 → 待处理里定 → 写完 → 再下一步。模型一律是假的，写章是真的跑。"""

import threading

import builders
import pytest
from conftest import (
    FakeChat,
    FakeToolChat,
    ai_message,
    chat_history,
    chat_send,
    chat_tools,
    outline_reply,
    update_reply,
)
from fake_models import FakeModels
from fastapi.testclient import TestClient
from pydantic import Field
from test_outline import LAST, THREE, TURNING, idea, ideas_reply, said, stage_reply

from novel_platform import inbox, outline
from novel_platform.app import create_app
from novel_platform.chat import page, todo
from novel_platform.llm.client import load_prompt
from novel_platform.service import Service
from novel_platform.storage import chapterstore, issues, route, seeds
from novel_platform.storage.models import Card

TEXT = "# 喝酒\n\n船家倒了一碗酒。\n\n刀柄上刻着一个字。"


class Loop:
    def __init__(self, root) -> None:
        self.root, self.nid = root, builders.book(root)
        self.card = builders.card(root, self.nid, body="# 过江\n\n一个人过江")
        self.model = FakeChat(responses=[])
        self.model.sides |= {
            "stage_card": stage_reply(),
            "stage_turn": said(转折点="船家认得他", 来由="上一章"),
            "chapter_ideas": THREE,
            "turning_point": TURNING,
            "chapter_outline": outline_reply("他和船家喝了一夜酒。"),
            "chapter_write": TEXT,
            "chapter_update": update_reply("喝了一夜。"),
        }
        self.sid = None
        self.open()

    def open(self) -> None:
        """开（或重开）软件。"""
        self.svc = Service(self.root, FakeModels(lambda: self.model))
        self.client = TestClient(create_app(self.svc))

    def call(self, method: str, path: str, body: dict | None = None, status: int = 200):
        got = self.client.request(method, f"/api/novels/{self.nid}{path}", json=body)
        assert got.status_code == status, got.text
        return got.json()

    def wait(self) -> None:
        builders.finish_jobs(self.svc, self.nid)

    def do(self, act, *args, **kw):
        return builders.do(self.root, self.nid, act, *args, **kw)

    def next(self) -> dict:
        return self.call("GET", f"/next?card={self.card}")

    def items(self, kind: str = "") -> list[dict]:
        return [x for x in self.call("GET", f"/inbox?card={self.card}") if x["id"].startswith(kind)]

    def draft(self, kind: str, **body) -> dict:
        """起草一份，返回待处理里那一件。"""
        self.call("POST", f"/cards/{self.card}/outline", {"kind": kind, **body})
        self.wait()
        return self.idea()

    def idea(self) -> dict:
        [item] = self.items("idea:")
        return item

    def act(self, item: dict, key: str, status: int = 200, **body) -> dict:
        done = self.call("POST", f"/inbox/{item['id']}/act", {"key": key, **body}, status)
        self.wait()
        return done

    def begin(self, **cells) -> str:
        given = {"name": "过江", "goal": "把货送到对岸", "pace": "紧凑", **cells}
        return self.do(route.add_stage, self.card, given, route.USER)

    def go(self, item: dict, body: dict | None = None) -> dict:
        """在建议、转折点上定好，补成的那一段原样点「开始写」，写完。返回开始写时回的。"""
        self.act(item, "yes", body=body or {"picked": [{"n": 1}]})
        return self.act(self.idea(), "yes")

    def write_next(self, **body) -> dict:
        """照第一条（或 body 说的）定一章，写完。"""
        done = self.go(self.draft("chapter"), body)
        assert self.svc.jobs.read(self.nid, done["job"]["id"])["state"] == "done"
        return done

    def route(self) -> dict:
        return self.call("GET", f"/cards/{self.card}/route")

    def said_in_chat(self, event: str) -> list[dict]:
        rows = chat_history(self.svc, self.nid, f"card:{self.card}")["messages"]
        return [x["data"] for x in rows if x.get("event") == event]


@pytest.fixture
def b(tmp_path):
    return Loop(tmp_path)


# ---- 走通 ----


def test_from_a_bare_card_to_a_written_chapter(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    assert (b.next()["kind"], b.next()["label"]) == ("stage", "定阶段卡")
    item = b.draft("stage")
    assert b.next()["kind"] == "answer"
    assert (item["type"], item["kind"], item["title"]) == ("stage_card", "decision", "第 1 个阶段这样写，行吗？")
    assert (item["draft"]["stage"], item["draft"]["can_finish"], item["draft"]["no"]) == (None, False, 1)
    assert b.act(item, "yes", body={"goal": "把人送到对岸"})["change_id"]
    b.act(item, "yes", status=409)

    assert (b.next()["kind"], b.next()["label"]) == ("chapter", "定第 1 章")
    item = b.draft("chapter")
    assert (item["type"], item["title"]) == ("chapter_ideas", "第 1 章写什么？")
    assert item["draft"]["stage"]["goal"] == "把人送到对岸" and item["draft"]["body"]["turn"] == "货是假的"
    done = b.go(item, {"picked": [{"n": 2}]})

    found = b.route()
    [stage], [chapter], [step] = found["stages"], found["chapters"], found["steps"]
    assert (chapter["id"], chapter["status"], chapter["story"]) == (
        done["chapter_id"],
        "done",
        "天刚亮，他出了门。和船家喝酒。\n着重写最后一件事，出门一句带过。",
    )
    assert (step["event"], step["chapter_ids"], stage["ended"]) == ("和船家喝酒", [chapter["id"]], False)
    assert b.next()["label"] == "定第 2 章" and b.items() == []
    # 起草做完不留交代，写完一章的留，后面接着下一步
    [report] = b.said_in_chat("report")
    assert report["title"].startswith("写好了第 1 章") and report["next"]["kind"] == "chapter"
    assert [x["answer"] for x in b.said_in_chat("done")] == ["过江", "和船家喝酒", "天刚亮，他出了门。和船家喝酒。"]


def test_a_stage_ends_and_then_the_card_ends(b):
    b.begin()
    b.model.sides["chapter_ideas"] = [THREE, ideas_reply(idea("上了岸", 阶段完了=True), "乙", "丙")]
    b.write_next()
    assert b.next()["kind"] == "chapter"
    b.write_next()
    assert b.next()["kind"] == "stage" and b.route()["chapters"][1]["ends_stage"]
    assert (len(b.model.asked("stage_review")), b.model.asked("card_check")) == (1, [])

    b.model.sides["stage_card"] = stage_reply(名字="进城", 上一阶段写完时="信了船家", **LAST)
    item = b.draft("stage")
    assert (item["draft"]["can_finish"], item["draft"]["no"]) == (True, 2)
    done = b.act(item, "yes", body={"finish": True})
    assert done["job"] and len(b.model.asked("card_check")) == 1  # 整张卡从这时起连读
    assert b.call("GET", f"/cards/{b.card}")["finished"] and b.next()["kind"] == "next_card"
    assert [x["after"] for x in b.route()["stages"]] == ["信了船家"]
    b.call("POST", f"/changes/{done['change_id']}/undo", {})
    assert b.next()["kind"] == "stage" and b.items("idea:") == []


def test_a_draft_does_not_hold_the_card_and_is_still_there_after_a_restart(b):
    b.begin()
    before = b.draft("chapter")
    b.call("PUT", f"/cards/{b.card}", {"body": "# 夜渡\n\n一个人过江"})
    assert b.idea() == before
    b.open()
    assert b.idea() == before and b.next()["kind"] == "answer"
    b.go(before, {"own": "他自己划船"})
    assert b.route()["steps"][0]["event"] == "他自己划船"


class Held(FakeChat):
    """轮到这个角色时停住，等 release；写正文的停在写了一半的时候。"""

    role: str
    reached: threading.Event = Field(default_factory=threading.Event)
    release: threading.Event = Field(default_factory=threading.Event)

    def _hold(self, messages, *, streaming: bool) -> None:
        if streaming == (self.role == "chapter_write") and messages[0].content.startswith(load_prompt(self.role)):
            self.reached.set()
            self.release.wait(20)

    def _call(self, messages, *args, **kw):
        self._hold(messages, streaming=False)
        return super()._call(messages, *args, **kw)

    def _stream(self, messages, *args, **kw):
        for n, chunk in enumerate(super()._stream(messages, *args, **kw)):
            if n == 3:
                self._hold(messages, streaming=True)
            yield chunk


@pytest.mark.parametrize("role", ["chapter_think", "chapter_write"])
def test_a_settled_chapter_is_taken_back_after_the_writing_is_stopped(b, role):
    b.begin(turns=[{"text": "货是假的"}])
    b.act(b.draft("chapter"), "yes", body={"picked": [{"n": 1}, {"n": 3}]})
    before, item = b.route(), b.idea()
    quick, b.model = b.model, Held(responses=[], sides=b.model.sides, role=role)
    done = b.call("POST", f"/inbox/{item['id']}/act", {"key": "yes"})
    assert b.model.reached.wait(20)
    b.call("POST", f"/changes/{done['change_id']}/undo", {}, status=409)
    b.call("POST", f"/jobs/{done['job']['id']}/stop")
    b.model.release.set()
    b.wait()
    b.model = quick
    assert b.next()["kind"] == "write"  # 停了也接得上
    undo = f"/changes/{done['change_id']}/undo"
    asked = b.call("POST", undo, {})
    if role == "chapter_write":  # 正文已经写进去了，先说清会丢什么
        assert not asked["done"] and {x["label"] for x in asked["lost"]} == {"章"}, asked["lost"]
        asked = b.call("POST", undo, {"confirm": True})
    assert asked["done"]
    assert b.route() == before
    assert b.next()["kind"] == ("chapter" if role == "chapter_write" else "answer")  # 一个字没写的，建议放回来


def test_stopping_the_writing_and_going_on_from_the_inbox(b):
    b.begin()
    b.model.sides["chapter_write"] = ""  # 写不出来
    done = b.go(b.draft("chapter"), {"picked": [{"n": 1}]})
    assert b.svc.jobs.read(b.nid, done["job"]["id"])["state"] == "failed"
    b.model.sides["chapter_write"] = TEXT
    [broken] = b.items("job:")
    b.act(broken, "yes")
    assert b.route()["chapters"][0]["status"] == "done" and b.items("job:") == []


def test_someone_picked_reaches_the_writer_whole_and_an_old_seed_is_only_recalled(b):
    aunt = builders.character(b.root, b.nid, "柳三娘", identity="开了二十年客栈，丢过一个孩子")
    b.begin()
    b.write_next()
    first = b.route()["chapters"][0]["id"]
    seed = b.do(seeds.add, "刀柄上的字", first)
    use = ideas_reply(idea("柳三娘认出那把刀", 用上=["R1", "F1"], 阶段完了=True), "乙", "丙")
    b.model.sides["chapter_ideas"] = use
    item = b.draft("chapter")
    assert item["draft"]["names"] == {aunt: "柳三娘", f"seed:{seed}": "刀柄上的字"}
    second = b.go(item, {"picked": [{"n": 1}]})["chapter_id"]
    assert "## 这一章要用上的\n柳三娘、刀柄上的字" in b.model.asked("chapter_brief")[-1]
    given = {x["key"]: x["text"] for x in chapterstore.read_bundle(b.root, b.nid, b.card, second)["sections"]}
    assert "开了二十年客栈，丢过一个孩子" in given["settings"]
    assert "F1：刀柄上的字" in b.model.asked("chapter_update")[-1]  # 收没收看正文

    b.act(b.draft("stage"), "yes", body={"finish": True})
    assert b.model.asked("card_check") and b.do(issues.unsolved, b.card) == []  # 不误报「该收的没收」


# ---- 每种回答 ----


def test_every_answer_to_a_batch_of_ideas(b):
    stage = b.begin()
    first = b.draft("chapter", wish="轻松点")
    assert first["draft"]["said"] == ["轻松点"]
    b.act(first, "什么", status=400)
    b.act(first, "turn", status=400)
    b.act(first, "yes", status=400)  # 一条都没挑
    b.model.sides["chapter_ideas"] = ideas_reply("甲", "乙")
    job = b.act(first, "redo", text="不要打架", keep=[{"n": 2, "text": "和船家打赌"}])["job"]
    assert job["kind"] == outline.KIND
    again = b.idea()
    assert again["id"] != first["id"] and again["draft"]["said"] == ["轻松点", "不要打架"]
    assert [x["text"] for x in again["draft"]["body"]["ideas"]] == ["甲", "和船家打赌", "乙"]
    b.act(first, "no", status=409)
    assert b.act(again, "no") == {} and b.items() == [] and b.next()["kind"] == "chapter"

    b.model.sides["chapter_ideas"] = THREE
    done = b.act(b.draft("chapter"), "end")
    assert done["change_id"] and b.items() == [] and b.next()["kind"] == "stage"
    assert b.route()["stages"][0]["id"] == stage and b.route()["stages"][0]["ended"]


def test_the_turning_point_is_asked_first_and_swapped_on_the_stage_card(b):
    item = b.draft("stage")
    b.act(item, "end", status=400)
    b.act(item, "turn", text="和船家有关")
    assert "和船家有关" in b.model.asked("stage_turn")[-1]
    item = b.idea()
    assert [x["text"] for x in item["draft"]["body"]["turns"]] == ["船家认得他"]
    b.act(item, "yes")
    b.act(b.draft("chapter"), "yes", body={"turn": True, "picked": [{"n": 1}]})
    item = b.idea()
    assert (item["type"], item["draft"]["no"], b.route()["chapters"]) == ("turning_point", 1, [])
    b.go(item, {"pick": {"n": 1}})
    [point, aside] = b.route()["steps"]
    assert (point["turning"], point["choice"], aside["event"]) == (True, "照送", "去找船")
    assert b.route()["stages"][0]["turns"][0]["chapter_id"] == b.route()["chapters"][0]["id"]


def test_a_settled_stage_gets_a_turning_point_or_is_ended_from_the_page(b):
    stage = b.begin()
    b.call("POST", f"/stages/{stage}/turn", {"wish": "和船家有关"})
    b.wait()
    item = b.idea()
    assert (item["title"], item["draft"]["stage"]["id"]) == ("给「过江」加一个转折点", stage)
    b.act(item, "yes")
    assert [x["text"] for x in b.route()["stages"][0]["turns"]] == ["船家认得他"]
    b.draft("chapter")
    assert "先定完" in b.call("POST", f"/stages/{stage}/turn", {}, status=409)["detail"]
    assert b.call("POST", f"/stages/{stage}/end")["change_id"]
    assert b.items() == [] and b.next()["kind"] == "stage"


def test_every_cell_of_a_settled_stage_can_be_edited_from_the_map(b):
    b.begin()
    stage = b.route()["stages"][0]
    cells = {"situation": "船沉了", "goal": "先上岸", "pace": "平稳", "ending": "上了岸", "outcome": "办成了，但有代价"}
    b.call("PUT", f"/stages/{stage['id']}", cells | {"turns": [{"text": "船家认得他", "chapter_id": None}]})
    now = b.route()["stages"][0]
    assert {k: now[k] for k in cells} == cells and [x["text"] for x in now["turns"]] == ["船家认得他"]
    b.call("PUT", f"/stages/{stage['id']}", {"pace": "舒缓"})
    assert b.route()["stages"][0]["turns"] == []
    b.call("PUT", f"/stages/{stage['id']}", {"outcome": "还行"}, status=400)


def test_a_broken_or_interrupted_draft_is_taken_up_again_from_the_inbox(b):
    b.begin()
    b.model.sides["chapter_ideas"] = "坏的"
    b.call("POST", f"/cards/{b.card}/outline", {"kind": "chapter", "wish": "不要打架"})
    b.wait()
    [broken] = b.items()
    assert (broken["type"], broken["title"], broken["card_id"]) == ("error", "想这一章写什么", b.card)
    assert broken["link"] == f"card:{b.card}" and b.next()["kind"] == "chapter"
    b.open()
    b.model.sides["chapter_ideas"] = THREE
    b.act(b.items()[0], "yes")
    assert b.idea()["draft"]["said"] == ["不要打架"]


def test_a_busy_card_keeps_the_draft_in_sight_but_takes_no_answer(b):
    b.begin()
    item = b.draft("chapter")
    with builders.busy_card(b.svc, b.nid, b.card):
        assert b.idea() == {**item, "busy": "写第 1 章"}
        for key in ("yes", "redo", "end", "no"):
            b.call("POST", f"/inbox/{item['id']}/act", {"key": key}, status=409)
    assert b.idea() == item


# ---- 页面读得到的 ----


def test_the_page_reads_the_new_cells(b):
    aunt = builders.character(b.root, b.nid, "船家")
    body = {"body": "# 过江", "scenes": ["雪夜对饮"]}
    made = b.call("POST", "/cards", body)["id"]
    card = b.call("GET", f"/cards/{made}")
    assert (card["scenes"], card["finished"]) == ([{"text": "雪夜对饮", "used_in": None}], False)
    b.begin(refs=[aunt])
    b.write_next()
    found = b.route()
    [chapter] = found["chapters"]
    assert (chapter["people"], chapter["ends_stage"]) == ([{"ref": aunt, "name": "船家"}], False)
    assert found["names"] == {aunt: "船家"}
    assert found["last_seen"] == {aunt: {"chapter_id": chapter["id"], "no": 1}}
    assert {"goal", "situation", "pace", "ending", "outcome", "refs", "turns", "before", "after", "ended"} <= {
        *found["stages"][0]
    }
    assert {"kinds", "viewpoint", "aside", "turning", "advance", "noted", "recalls"} <= {*found["steps"][0]}


def test_a_step_can_be_what_a_stage_refers_to(b):
    b.begin()
    b.write_next()
    step, chapter = b.route()["steps"][0]["id"], b.route()["chapters"][0]["id"]
    b.call("POST", f"/stages/{b.route()['stages'][0]['id']}/end")
    refs = [f"step:{step}", f"chapter:{chapter}"]
    b.begin(name="上岸", refs=refs)
    b.write_next()
    for role in ("chapter_ideas", "chapter_brief"):  # 起草和写章两边认的一样
        sent = b.model.asked(role)[-1]
        assert "写过的事：去找船" in sent and "第 1 章「" in sent, role


# ---- 聊天 ----


def _page(b) -> str:
    return f"card:{b.card}"


def _brief(b, text: str) -> str:
    return todo.before_reply(b.svc, b.nid, page.parse(_page(b)), text, "")


def test_his_words_reach_the_draft_that_replaces_the_one_he_ignored(b):
    b.begin()
    old = b.draft("chapter")
    assert "revise_draft" in _brief(b, "不要打架") and "闲聊" in _brief(b, "你吃了吗")
    assert b.idea() == old  # 只是说话，草稿不动
    b.model.sides["chapter_ideas"] = ideas_reply("修船", "听故事", "看灯会")
    words = "都不行，我想让他跟船家喝顿酒"
    tools = chat_tools(b.svc, b.nid, _page(b), said=words, quoted="船家收了刀")
    text, events = tools["revise_draft"].func(also="少一点打斗")
    assert [x["event"] for x in events] == ["asked", "started"]
    assert events[0]["data"] == {"title": "第 1 章写什么？", "answer": "没有填"} and "已经带上" in text
    b.wait()
    sent = b.model.asked("chapter_ideas")[-1]
    assert all(x in sent for x in (words, "少一点打斗", "船家收了刀"))
    assert "## 已经提过的\n- 去找船" in sent
    assert [x["text"] for x in b.idea()["draft"]["body"]["ideas"]] == ["修船", "听故事", "看灯会"]


def test_what_he_says_while_it_is_still_thinking_is_not_lost(b):
    b.begin()
    reached, release = threading.Event(), threading.Event()
    quick = b.model

    class Slow(FakeChat):
        def _call(self, *args, **kw):
            reached.set()
            release.wait(20)
            return super()._call(*args, **kw)

    b.model = Slow(responses=[], sides=dict(quick.sides))
    b.call("POST", f"/cards/{b.card}/outline", {"kind": "chapter", "wish": "轻松点"})
    assert reached.wait(20)
    assert "正在后台想这一章写什么" in _brief(b, "不要打架")
    b.model = quick
    threading.Timer(0.2, release.set).start()
    text, _ = chat_tools(b.svc, b.nid, _page(b), said="不要打架")["revise_draft"].func()
    assert text.startswith("已经开始"), text
    b.wait()
    sent = quick.asked("chapter_ideas")[-1]
    assert "轻松点" in sent and "不要打架" in sent and b.idea()


def test_the_chat_starts_a_stage_card_and_a_chapter_with_his_words(b):
    tools = chat_tools(b.svc, b.nid, _page(b), said="这一段我想写他欠了船家一条命")
    assert tools["plan_chapter"].func()[0].startswith("失败，库里什么都没改：没开始想：先定阶段卡")
    assert "没有可以重来的" in tools["revise_draft"].func()[0]
    tools["plan_stage"].func()
    b.wait()
    assert "欠了船家一条命" in b.model.asked("stage_card")[-1]
    b.act(b.idea(), "yes")
    chat_tools(b.svc, b.nid, _page(b), said="这章只要日常")["plan_chapter"].func()
    b.wait()
    assert "这章只要日常" in b.model.asked("chapter_ideas")[-1] and b.idea()["type"] == "chapter_ideas"
    assert not {"start_push", "reroute", "tell_push", "split_chapters", "write_to_end"} & tools.keys()


def test_the_chat_sees_the_card_on_the_table_and_the_route(b):
    aunt = builders.character(b.root, b.nid, "柳三娘")
    b.begin(refs=[aunt], situation="桥断了")
    b.write_next()
    b.draft("chapter")
    told = page.material(b.svc, b.nid, page.parse(_page(b)), inbox.listing(b.svc, b.nid))
    assert "2. （麻烦）和船家喝酒" in told["draft"] and "下一步" in told["draft"]
    steps = told[f"steps:{b.card}"]
    assert "还没写完" in steps and "处境：桥断了" in steps and "引用内容：柳三娘" in steps and "去找船" in steps


def test_the_chat_edits_a_settled_stage_only_in_the_cells_he_sees(b):
    stage = b.begin()
    tool = chat_tools(b.svc, b.nid, _page(b))["save_stage"].func
    assert tool(stage=f"stage:{stage}", cells={"pace": "平稳", "goal": "先活下来"}, summary="改慢")[1]
    assert (b.route()["stages"][0]["pace"], b.route()["stages"][0]["goal"]) == ("平稳", "先活下来")
    for cells in ({"premise": "进城"}, {"ended": True}, {}):
        assert tool(stage=f"stage:{stage}", cells=cells, summary="x")[0].startswith("失败")


def test_a_draft_on_a_card_he_refused_is_not_asked_about(b):
    b.begin()
    b.draft("chapter")
    b.do(lambda s: setattr(s.get(Card, b.card), "pending", "rejected"))
    assert b.items() == []


def test_a_whole_turn_in_chat_leaves_one_line_for_the_card_he_ignored(b):
    b.begin()
    b.draft("chapter")
    chat = FakeToolChat(script=[ai_message("", ("revise_draft", {})), ai_message("好，重想。")])

    class Both(FakeChat):
        def bind_tools(self, tools, **kwargs):
            return chat if len(tools) > 1 else self  # 起草只带一个点名看全文的工具

    b.model = Both(responses=[], sides=b.model.sides)
    list(chat_send(b.svc, b.nid, _page(b), "不要打架"))
    b.wait()
    assert "不要打架" in b.model.asked("chapter_ideas")[-1]
    rows = chat_history(b.svc, b.nid, _page(b))["messages"]
    assert [x.get("event") or x["role"] for x in rows][-4:] == ["user", "asked", "started", "assistant"]
