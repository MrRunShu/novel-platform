"""一章一章写时他的回头路和嘴上的话：撤了、删了收尾章，先不定，再来一次，边说边改，夹着口头语拍板。模型一律是假的。"""

import builders
import pytest
from conftest import REVIEWED, chat_history, update_reply
from test_outline import LAST, idea, ideas_reply, stage_reply
from test_outline_edges import _settle, _stuck, _use
from test_story_loop import Held, Loop

from novel_platform import inbox
from novel_platform.chat import page, spoken
from novel_platform.errors import InvalidInput
from novel_platform.llm import loose
from novel_platform.llm.client import load_prompt
from novel_platform.llm.parsing import parse_chapter_update
from novel_platform.storage import chat_sessions, route, turns
from novel_platform.storage.models import Job
from novel_platform.writing import polish


@pytest.fixture
def b(tmp_path):
    return Loop(tmp_path)


def _undo(b, change_id: str) -> None:
    assert b.call("POST", f"/changes/{change_id}/undo", {"confirm": True})["done"]


def _ended(b, card_draft: bool = True) -> dict:
    """写完一章收尾的，再起草好下一张阶段卡；返回定这一章时回的。"""
    b.begin()
    done = b.write_next(picked=[{"n": 1, "ends_stage": True}])
    b.model.sides["stage_card"] = stage_reply(**LAST)
    if card_draft:
        assert b.draft("stage")["draft"]["no"] == 2
    return done


def _told(b) -> dict:
    return page.material(b.svc, b.nid, page.parse(f"card:{b.card}"), inbox.listing(b.svc, b.nid))


# ---- 收尾的章没了 ----


@pytest.mark.parametrize("how", ["undo", "delete"])
def test_when_the_last_chapter_goes_the_stage_is_open_again_and_the_next_card_is_dropped(b, how):
    done = _ended(b)
    if how == "undo":
        _undo(b, done["change_id"])
    else:
        got = b.client.request("DELETE", f"/api/novels/{b.nid}/cards/{b.card}/chapters/{done['chapter_id']}")
        assert got.status_code == 200
    assert not b.route()["stages"][0]["ended"] and b.items("idea:") == []
    assert (b.next()["kind"], b.next()["label"]) == ("chapter", "定第 1 章")
    b.model.sides["chapter_ideas"] = ideas_reply("甲", "乙", "丙")
    assert b.draft("chapter")
    if how == "undo":
        b.call("POST", f"/changes/{done['change_id']}/redo", {"confirm": True})
        assert b.route()["stages"][0]["ended"] and b.items("idea:") == []  # 阶段又写完了，不该再定下一章


def test_a_stage_he_ended_himself_stays_ended_when_the_chapter_is_undone(b):
    stage = b.begin()
    done = b.write_next()
    b.call("POST", f"/stages/{stage}/end")
    _undo(b, done["change_id"])
    assert b.route()["stages"][0]["ended"]


def test_taking_back_a_whole_turn_of_talk_opens_the_stage_too(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    session = chat_sessions.list_sessions(b.root, b.nid)[0]["id"]
    b.begin()
    item = b.draft("chapter")
    with turns.during(session, "t" * 32):
        b.go(item, {"picked": [{"n": 1, "ends_stage": True}]})
    b.model.sides["stage_card"] = stage_reply(**LAST)
    assert b.route()["stages"][0]["ended"] and b.draft("stage")
    turns.rewind(b.root, b.nid, ["t" * 32])
    assert b.route()["chapters"] == [] and not b.route()["stages"][0]["ended"] and b.items("idea:") == []


# ---- 留几条、换几条，边定边改 ----


def test_the_ones_he_keeps_out_loud_stay_with_his_words(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    b.begin()
    b.draft("chapter")
    b.model.sides["chapter_ideas"] = ideas_reply("新甲", "新乙")
    keep = [{"n": 1, "text": "去偷船"}]
    _use(b, "revise_draft", "第一条留着，改成偷船，另外两条换掉", keep=keep)
    b.wait()
    assert [x["text"] for x in b.idea()["draft"]["body"]["ideas"]] == ["去偷船", "新甲", "新乙"]
    b.act(b.idea(), "no")
    b.model.sides["chapter_ideas"] = ideas_reply("一", "二", "三")
    b.draft("chapter")
    b.model.sides["chapter_ideas"] = ideas_reply("一", "四", "五")  # 又提了提过的：少一条，说一声
    _use(b, "revise_draft", "换一批")
    b.wait()
    assert [x["text"] for x in b.idea()["draft"]["body"]["ideas"]] == ["四", "五"]
    assert "建议「一」" in b.said_in_chat("report")[-1]["body"]


def test_only_a_batch_of_ideas_can_be_kept_in_part(b):
    b.draft("stage")
    assert "能留几条" in _use(b, "revise_draft", "第一条留着", keep=[{"n": 1}])[0] and b.idea()


def test_what_he_changes_while_settling_goes_in(b):
    b.draft("stage")
    said = "目标改成把人送到对岸，转折点不要，就这样定"
    cells = {"goal": "把人送到对岸", "turn": ""}
    assert _settle(b, said, words="就这样定", changed="都填了", cells=cells)[0].startswith("替他定下了")
    [stage] = b.route()["stages"]
    assert (stage["goal"], stage["turns"]) == ("把人送到对岸", [])
    b.draft("chapter")
    picked = [{"n": 1, "text": "和他师父去找船"}]
    said = "就第一条，不过船家换成他师父"
    _settle(b, said, words="就第一条", changed="都填了", picked=picked, cells={"goal": "先过江"})
    b.wait()
    b.act(b.idea(), "yes")
    assert [(x["event"], x["aside"]) for x in b.route()["steps"]] == [("和他师父去找船", False)]
    assert b.route()["stages"][0]["goal"] == "先过江"


def test_a_way_out_of_the_turning_point_can_be_changed_too(b):
    b.begin(turns=[{"text": "货是假的"}])
    b.act(b.draft("chapter"), "yes", body={"turn": True})
    given = {"picked": [{"n": 1, "text": "照送，但留个记号"}], "cells": {"what": "箱子里全是石头"}}
    _settle(b, "第一种吧，再留个记号", words="第一种", changed="都填了", **given)
    b.wait()
    b.act(b.idea(), "yes")
    [step] = b.route()["steps"]
    assert step["choice"] == "照送，但留个记号" and step["event"].startswith("箱子里全是石头")


@pytest.mark.parametrize(
    ("given", "why"),
    [
        ({"changed": "填不进去"}, "填不进去"),
        ({"changed": "都填了"}, "没有填进"),
        ({"changed": "没有", "picked": [{"n": 1, "text": "改了"}]}, "却说没有改"),
        ({"changed": "都填了", "cells": {"name": "过江"}}, "不能这样改"),
    ],
    ids=str,
)
def test_a_change_that_has_nowhere_to_go_keeps_it_from_being_settled(b, given, why):
    b.begin()
    before = b.draft("chapter")
    text, _ = _settle(b, "就第一条，不过换个地方", words="就第一条", **{"picked": [1], **given})
    assert text.startswith("失败") and why in text and b.idea() == before


# ---- 聊天 AI 看得到什么 ----


def test_the_ideas_are_told_in_full_even_behind_something_broken(b):
    b.model.sides["chapter_ideas"] = ideas_reply(idea("上了岸", 阶段完了=True), "乙", "丙")
    b.begin()
    b.draft("chapter")
    b.model.sides["chapter_ideas"] = "坏"
    b.act(b.idea(), "redo", text="换一批")
    told = _told(b)
    assert "从中断处继续" in told["facing"] and "2. （麻烦）乙" in told["draft"]
    assert "1. （麻烦）上了岸（写完它，这个阶段就完了）" in told["draft"]
    where = page.where(b.svc, b.nid, page.parse(f"card:{b.card}"), inbox.listing(b.svc, b.nid))
    [alone] = [x for x in where.splitlines() if "第 1 章写什么" in x]
    assert "嘴上跟你说定都行" in alone and "自己点" not in alone
    _settle(b, "就第一条", words="就第一条", picked=[1])
    b.wait()
    assert "写完这一章，这个阶段就完了" in _settle(b, "就这样写", words="就这样写")[0]
    b.wait()


def test_you_decide_is_never_sent_to_a_button_that_is_not_there(b):
    b.begin()
    b.draft("chapter")
    assert "跳过" not in _told(b)["draft"]
    assert "他说“你定”，你就挑一个替他定下" in load_prompt("chat_system")
    assert _settle(b, "随便，你来定吧", words="你来定", picked=[2])[0].startswith("替他定下了")
    b.wait()


# ---- 阶段到这里就完了 ----


def test_ends_with_the_turning_point_is_carried_to_the_next_card(b):
    b.begin(turns=[{"text": "货是假的"}])
    b.draft("chapter")
    _settle(b, "写转折点，写完这个阶段就完了", words="写转折点", turn=True, ends_stage=True)
    b.wait()
    assert b.idea()["draft"]["body"]["ends_stage"] is True
    b.act(b.idea(), "redo", text="别那么惨")
    assert b.idea()["draft"]["body"]["ends_stage"] is True
    _settle(b, "第一种", words="第一种", picked=[1])
    b.wait()
    assert b.idea()["draft"]["body"]["ends_stage"] is True
    b.act(b.idea(), "yes")
    assert b.route()["chapters"][0]["ends_stage"] and b.next()["kind"] == "stage"


def test_going_on_without_recording_still_ends_the_stage_he_said_it_ends(b, monkeypatch):
    b.begin()
    real = polish.polish_chapter
    monkeypatch.setattr(polish, "polish_chapter", lambda *a, **k: 1 / 0)
    b.go(b.draft("chapter"), {"picked": [{"n": 1, "ends_stage": True}]})
    monkeypatch.setattr(polish, "polish_chapter", real)
    [item] = b.items("update:")
    assert not b.route()["stages"][0]["ended"]
    done = b.act(item, "no")
    assert b.route()["stages"][0]["ended"] and b.next()["kind"] == "stage"
    _undo(b, done["change_id"])
    assert not b.route()["stages"][0]["ended"] and b.items("update:") == [item]


def test_he_ends_a_stage_out_loud(b):
    assert "没有可以结束的" in _use(b, "end_stage", "这段就到这儿", words="就到这儿")[0]
    b.begin()
    b.write_next()
    b.draft("chapter")
    assert "先问他一句" in _use(b, "end_stage", "这个阶段写完了吗", words="写完了")[0]
    text, _ = _use(b, "end_stage", "这一段，呃，就到这儿吧", words="就到这儿")
    assert "「过江」写到这里结束了" in text
    b.wait()
    assert b.items("idea:") == [] and b.next()["kind"] == "stage"


# ---- 口头语 ----

HEARD = [
    ("那就第一条", "嗯那就，那就那个第一条吧"),
    ("那就第一条", "那就嗯第一条吧"),
    ("就第二条", "就第，就第二条吧"),
    ("就第二条", "就第第二条吧"),
    ("就第第二条", "就第二条"),
    ("就这样定", "就这样，呃，定吧"),
    ("就第1条", "就第一条"),
    ("第一条", "那就第 1 条啊"),
    ("就第三个", "那个那个，就第三个吧"),
    ("按第二种写", "那就按，按第二种写吧"),
    ("就第一条", "不要第二条，就第一条吧"),
    ("就它了", "行，就它了"),
    ("你来定", "随便，你来定"),
    ("就第一条", "就第一条，不过船家换成他师父"),
    ("就这样定", "转折点不要，就这样定"),
    ("就这样定", "就这样定，不要再改了"),
    ("就第一条", "就第一条，挺好的"),
    ("就第一条", "第二条不要，就第一条"),
    ("好", "好"),
    ("嗯", "嗯嗯"),
    ("可以", "嗯，可以可以"),
]
AGAIN = [
    ("我", "我不要这个"),
    ("就", "就第一条"),
    ("那就", "那就第一条"),
    ("第二条", "就第一条"),
    ("这个", "这个船家是谁"),
]
NOT_YET = [
    ("第一条", "第一条不错"),
    ("第一条", "第一条，还挺有意思"),
    ("就第一条", "就第一条吗？"),
    ("第一条", "第一条行不行"),
    ("就第一条", "就第一条，行不行"),
    ("第一条", "第一条是什么意思"),
    ("就第一条", "就第一条，不对，第二条"),
    ("就第一条", "就第一条吧，算了再想想"),
    ("就这样定", "先别就这样定"),
    ("第一条", "不要第一条"),
]


@pytest.mark.parametrize(("words", "said"), HEARD)
def test_the_way_he_talks_does_not_get_in_the_way(words, said):
    spoken.check(words, said, spoken.SETTLED, "定下")


@pytest.mark.parametrize(("words", "said"), AGAIN)
def test_words_copied_badly_are_asked_for_again(words, said):
    with pytest.raises(InvalidInput, match="重抄一次"):
        spoken.check(words, said, spoken.SETTLED, "定下")


@pytest.mark.parametrize(("words", "said"), NOT_YET)
def test_what_he_has_not_settled_is_asked_about(words, said):
    with pytest.raises(InvalidInput, match="先问他一句"):
        spoken.check(words, said, spoken.SETTLED, "定下")


def test_skipping_and_ending_have_their_own_words():
    spoken.check("不记了", "那就，呃，不不记了", spoken.SKIPPED, "不记了")
    spoken.check("直接往下", "直接往下写吧", spoken.SKIPPED, "不记了")
    for words, said, meaning in (
        ("不记了", "不记了会怎么样", spoken.SKIPPED),
        ("跳过", "别跳过", spoken.SKIPPED),
        ("就第一条", "就第一条", spoken.SKIPPED),
        ("结束", "还没结束呢", spoken.ENDED),
    ):
        with pytest.raises(InvalidInput):
            spoken.check(words, said, meaning, "这样")


# ---- 说话的时候换过了 ----


def test_a_batch_he_has_not_seen_is_not_settled(b):
    b.begin()
    old = b.draft("chapter")
    seen = frozenset([old["draft"]["id"]])
    b.model.sides["chapter_ideas"] = ideas_reply("新一", "新二", "新三")
    b.act(old, "redo")
    text, _ = _settle(b, "就第一条", words="就第一条", picked=[1], seen=seen)
    assert "他还没看过" in text and b.route()["chapters"] == []
    assert "他还没看过" in _use(b, "revise_draft", "第一条留着", keep=[{"n": 1}], seen=seen)[0]
    assert b.svc.chat._drafts(b.nid) == {b.idea()["draft"]["id"]}


# ---- 没做完的活 ----


def test_a_broken_read_through_survives_the_next_stage_card(b):
    b.begin()
    b.write_next()
    b.model.sides["stage_review"] = ""
    b.go(b.draft("chapter"), {"picked": [{"n": 1, "ends_stage": True}]})
    [broken] = b.items("job:")
    b.model.sides["stage_card"] = stage_reply(**LAST)
    assert b.draft("stage") and b.items("job:") == [broken]
    b.model.sides["stage_review"] = REVIEWED
    b.act(broken, "yes")
    assert b.items("job:") == [] and b.items("idea:")


def _interrupted(b) -> None:
    """记变化记到一半，软件关了。"""
    b.begin()
    b.act(b.draft("chapter"), "yes", body={"picked": [{"n": 1}]})
    item, quick = b.idea(), b.model
    b.model = Held(responses=[], sides=quick.sides, role="chapter_update")
    done = b.call("POST", f"/inbox/{item['id']}/act", {"key": "yes"})
    assert b.model.reached.wait(20)
    b.call("POST", f"/jobs/{done['job']['id']}/stop")
    b.model.release.set()
    b.wait()
    b.model = quick
    b.do(lambda s: setattr(s.get(Job, done["job"]["id"]), "state", "interrupted"))


def test_closed_while_recording_names_the_buttons_that_are_there(b):
    _interrupted(b)
    [item] = b.items()
    said = b.call("POST", f"/cards/{b.card}/outline", {"kind": "chapter"}, status=400)["detail"]
    assert f"「{item['yes']}」" in said and f"「{item['more'][0]['text']}」" in said
    b.act(item, "no")
    [item] = b.items()
    assert f"「{item['no']}」" in said


def test_he_can_say_skip_it_after_the_software_was_closed(b):
    _interrupted(b)
    assert "不记了" in _use(b, "skip_record", "不记了，直接往下", words="不记了")[0]
    assert b.items() == [] and b.next()["label"] == "定第 2 章"


def test_skipping_keeps_a_failed_job_only_while_it_has_more_to_do(b):
    b.act(_stuck(b), "no")
    assert b.items() == []


# ---- 回头路 ----


def test_not_now_on_the_turning_point_goes_back_to_what_he_picked(b):
    b.begin(turns=[{"text": "货是假的"}])
    first = b.draft("chapter", wish="轻松点")
    assert first["draft"]["body"]["picked"] == [] and first["draft"]["body"]["own"] == ""
    picked = [{"n": 2, "text": "和船家打赌", "ends_stage": True}]
    b.act(first, "yes", body={"turn": True, "picked": picked, "own": "顺手救了条狗"})
    b.act(b.idea(), "redo", text="别那么惨")  # 重来过一回也退得回去
    turn = b.idea()
    assert turn["type"] == "turning_point" and "back" not in turn["draft"]["body"]
    b.act(turn, "no")
    back = b.idea()["draft"]
    assert (back["kind"], back["said"], back["body"]["turn"]) == ("chapter", ["轻松点"], "货是假的")
    assert back["body"]["picked"] == picked and back["body"]["own"] == "顺手救了条狗"
    assert back["body"]["ideas"] == first["draft"]["body"]["ideas"]
    b.go(b.idea(), {"picked": picked})
    assert b.route()["steps"][0]["event"] == "和船家打赌"


def test_once_more_after_a_failure_keeps_what_he_asked_for(b):
    b.model.sides["stage_card"] = "坏"
    _use(b, "plan_stage", "我想写他欠了船家一条命")
    b.wait()
    _use(b, "revise_draft", "再来一次")
    b.wait()
    b.model.sides["stage_card"] = stage_reply()
    _use(b, "plan_stage", "再来一次吧")
    b.wait()
    [said] = b.idea()["draft"]["said"]
    assert said.splitlines() == ["我想写他欠了船家一条命", "再来一次", "再来一次吧"]
    b.act(b.idea(), "yes")
    assert "欠了船家一条命" not in str(b.draft("chapter")["draft"]["said"])  # 做成了就不再带


def test_no_turning_point_for_what_is_already_over(b):
    done = _ended(b, card_draft=False)
    stage = b.route()["stages"][0]["id"]
    assert done and "已经写完" in b.call("POST", f"/stages/{stage}/turn", {}, status=400)["detail"]
    b.act(b.draft("stage"), "yes", body={"finish": True})
    assert "故事卡已经结束" in b.call("POST", f"/stages/{stage}/turn", {}, status=400)["detail"]


# ---- 卡上改过、还没提交的 ----


def test_what_he_changed_on_the_stage_card_survives_a_new_draft(b):
    item = b.draft("stage")
    b.model.sides["stage_card"] = stage_reply(名字="第二稿", 阶段目标="AI 换的目标", 处境="AI 换的处境")
    his = {"goal": "把人送到对岸", "turns": [{"text": "船家是他爹"}]}
    b.act(item, "redo", 400, text="慢一点", body={"goals": "x"})
    b.act(item, "redo", 400, text="慢一点", body={"pace": "飞快"})
    b.act(item, "redo", text="慢一点", body=his)
    body = b.idea()["draft"]["body"]
    assert (body["name"], body["goal"], body["situation"]) == ("第二稿", "把人送到对岸", "AI 换的处境")
    assert ([x["text"] for x in body["turns"]], body["before"]) == (["船家是他爹"], "AI 换的处境")
    sent = b.model.asked("stage_card")[-1]
    assert "阶段目标：把人送到对岸" in sent and "照他的来，别的配合它\n阶段目标、转折点" in sent


def test_a_new_turning_point_goes_by_the_pace_he_changed_it_to(b):
    item = b.draft("stage")
    said = b.act(item, "turn", 400, body={"pace": "舒缓"})["detail"]
    assert "舒缓" in said and b.idea() == item
    b.act(item, "turn", body={"goal": "把人送到对岸", "situation": "船沉了"})
    body = b.idea()["draft"]["body"]
    assert (body["goal"], body["before"], body["turns"][0]["text"]) == ("把人送到对岸", "船沉了", "船家认得他")
    b.model.sides["stage_card"] = stage_reply(节奏="舒缓")
    slow = b.act(b.idea(), "redo", text="慢一点") or b.draft("stage")
    assert slow and b.idea()["draft"]["body"]["turns"] == []
    b.act(b.idea(), "turn", 400)
    b.act(b.idea(), "turn", body={"pace": "平稳"})
    assert b.idea()["draft"]["body"]["pace"] == "平稳" and b.idea()["draft"]["body"]["turns"]


def test_what_he_wrote_on_the_ideas_survives_a_new_batch(b):
    b.begin()
    item = b.draft("chapter")
    b.model.sides["chapter_ideas"] = ideas_reply("新甲", "新乙")
    picked = [{"n": 1, "text": "偷船"}, {"n": 3, "text": "和船家打赌", "ends_stage": True}]
    his = {"picked": picked, "own": "顺手救了条狗", "goal": "先过江"}
    b.act(item, "redo", body=his, keep=[{"n": 3, "text": "和船家打赌"}])
    body = b.idea()["draft"]["body"]
    assert [x["text"] for x in body["ideas"]] == ["新甲", "新乙", "和船家打赌"]
    assert (body["picked"], body["own"], body["goal"]) == ([{"n": 3, "ends_stage": True}], "顺手救了条狗", "先过江")
    sent = b.model.asked("chapter_ideas")[-1]
    for told in ("第 1 条改成了：偷船", "自己写了一条：顺手救了条狗", "阶段目标改成了：先过江"):
        assert told in sent, told


def test_what_he_changed_on_the_turning_point_is_told_when_it_is_redone(b):
    b.begin(turns=[{"text": "货是假的"}])
    b.act(b.draft("chapter"), "yes", body={"turn": True})
    b.model.sides["turning_point"] = "坏"
    his = {"what": "箱子里是石头", "pick": {"n": 1, "text": "照送，留个记号"}}
    b.act(b.idea(), "redo", text="别那么惨", body=his)
    [broken] = b.items("job:")
    b.act(broken, "yes")  # 没做成的再来一次，他改过的还带着
    sent = b.model.asked("turning_point")[-1]
    assert "出了什么事改成了：箱子里是石头" in sent and "第 1 种改成了：照送，留个记号" in sent


# ---- 页面看得到的 ----


def test_a_new_card_leaves_a_line_in_the_talk(b):
    chat_history(b.svc, b.nid, f"card:{b.card}")
    made = b.call("POST", "/cards", {"body": "# 夜渡"})
    [line] = b.said_in_chat("done")
    assert (line["title"], line["answer"], line["link"]) == ("新故事卡", "建好了「夜渡」", f"card:{made['id']}")
    assert line["change_id"] == made["change_id"]


def test_a_card_is_done_only_when_he_says_so(b):
    def progress() -> str:
        return next(x["progress"] for x in b.call("GET", "/shelf") if x["id"] == b.card)

    assert progress() == "not_started"
    _ended(b)
    assert progress() == "working"
    b.act(b.idea(), "yes", body={"finish": True})
    assert progress() == "done"


# ---- 写完以后记的影响 ----

SONG = {"类型": ["关系"], "一句话": "船家倒酒", "影响": "两个人熟了一点", "原文": "船家倒了一碗酒。"}


def _marks(b) -> list:
    found = b.route()
    return [found["affected"], [x["out_of_date"] for x in found["chapters"]]]


def test_what_a_chapter_brought_is_put_on_its_points_and_shakes_nothing(b):
    b.begin()
    b.model.sides["chapter_update"] = update_reply("喝了一夜。", 影响="他信了船家", 插曲=[SONG])
    first = b.write_next()["chapter_id"]
    main, aside = b.route()["steps"]
    assert (main["result"], main["done"]) == ("他信了船家", None)
    assert (aside["result"], aside["done"]) == ("两个人熟了一点", None)
    b.model.sides["chapter_update"] = update_reply("上了岸。")
    b.model.sides["chapter_ideas"] = ideas_reply("上岸", "乙", "丙")
    b.write_next()
    assert _marks(b) == [{}, [False, False]] and b.route()["steps"][2]["result"] == ""

    b.model.sides["chapter_update"] = update_reply("又喝了一夜。", 影响="他还是不信船家")
    b.do(route.edit_step, main["id"], {"event": "和船家赌酒"}, route.USER)
    b.call(
        "PUT", f"/cards/{b.card}/chapters/{first}/outline", {"story": "他和船家赌酒。"}
    )  # 那段话是他点过头的，由他改
    item = {"mode": "rewrite", "chapter_id": first}
    builders.write(b.svc, b.nid, b.card, **item)
    asked = b.model.asked("chapter_write")[-1]
    assert "和船家赌酒" in asked and "他信了船家" not in asked  # 上一稿的影响不是这一稿要写的
    assert b.route()["steps"][0]["result"] == "他还是不信船家"
    assert _marks(b)[1] == [False, False]


def test_a_result_he_wrote_or_chose_is_never_covered(b):
    b.begin(turns=[{"text": "货是假的"}])
    b.model.sides["chapter_update"] = update_reply("掉头。", 影响="AI 写的影响")
    b.act(b.draft("chapter"), "yes", body={"turn": True})
    b.go(b.idea(), {"pick": {"n": 1}})
    assert b.route()["steps"][0]["result"] == "保住名声"


def test_undoing_the_writing_takes_what_it_brought_along(b):
    b.begin()
    b.model.sides["chapter_update"] = update_reply("喝了一夜。", 影响="他信了船家")
    done = b.write_next()
    change = b.svc.jobs.read(b.nid, done["job"]["id"])["detail"]["done"][0]["change_id"]
    _undo(b, change)
    assert [x["result"] for x in b.route()["steps"]] == [""] and _marks(b) == [{}, [False]]


# ---- 回复的写法 ----


@pytest.mark.parametrize("wrote", ["无（想不出像样的）", "没有合适的", "暂时没有", "（无）", "想不出像样的"])
def test_every_way_of_writing_nothing_is_nothing(b, wrote):
    b.model.sides["stage_card"] = stage_reply(转折点=wrote, 结尾=wrote, 节奏="【紧凑】")
    body = b.draft("stage")["draft"]["body"]
    assert (body["turns"], body["ending"], body["pace"]) == ([], "", "紧凑")
    assert len(b.model.asked("stage_card")) == 1


def test_words_that_only_look_like_nothing_are_kept():
    for text in ("没有人认得他", "无人认领的船", "没有了船"):
        assert loose.tidy(text) == text
    assert loose._words("【麻烦】、【关系】") == ["麻烦", "关系"]


def test_a_quote_that_says_no_is_still_a_quote():
    names = {"打算": 0, "线": {}, "旧线": set(), "步": {}, "各项": {}, "人物": {}, "伏笔": {}, "场景": 0}
    reply = '{"概述": "x", "埋下": [{"一句话": "船家说没见过那把刀", "原文": "没有。"}, {"一句话": "", "原文": "无"}]}'
    found = parse_chapter_update(reply, "“没有。”船家说。", names)
    assert [x["quote"] for x in found["planted"]] == ["没有。"]
