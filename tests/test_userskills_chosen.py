"""作者指定用哪个 Skill：从他那句话到这一轮、后台活、断了接着来，每一段都说明是他指定的，别的时候不说；
指定过的归这本书，全文以后每一步都有（见 test_book_skills）。"""

import pytest
from conftest import (
    REVIEWED,
    FakeToolChat,
    ai_message,
    chat_answer,
    chat_history,
    chat_memory,
    chat_send,
    chat_session,
    chat_tools,
    reviewed,
    slip,
)
from pydantic import Field
from skill_kit import install
from test_outline import THREE, idea, ideas_reply
from test_polish import found
from test_userskills_offer import Desk, HeldReader, Reader

from novel_platform.chat import spoken
from novel_platform.llm.client import load_prompt
from novel_platform.storage import chapterstore
from novel_platform.userskills import chosen

WHOLE = "听雪的全文"
CHOSEN = "作者指定这一次用"


class Talker(Reader):
    """聊天的回复按 lines 来，别的角色同 Reader。"""

    lines: list = Field(default_factory=list)

    def _stream(self, messages, *args, **kwargs):
        if messages[0].content != load_prompt("chat_system"):
            yield from super()._stream(messages, *args, **kwargs)
            return
        self.seen.append(("chat_system", "\n".join(str(m.content) for m in messages[1:])))
        line = self.lines.pop(0)
        if isinstance(line, Exception):
            raise line
        yield from FakeToolChat(script=[line])._stream(messages)


class Room(Desk):
    def __init__(self, root) -> None:
        super().__init__(root)
        self.model = Talker(responses=[], sides=self.model.sides)
        self.page = f"card:{self.card}"
        self.skill = install(self.svc)

    def say(self, text: str, *lines, skills=(), **kw) -> list[dict]:
        """在故事卡页说一句，等引出来的活都做完。lines 是聊天 AI 依次的回复，最后补一句「好」。"""
        self.model.lines += [*(x if isinstance(x, Exception) else ai_message("", x) for x in lines), ai_message("好")]
        events = list(chat_send(self.svc, self.nid, self.page, text, skills=skills, **kw))
        self.wait()
        return events

    def heard(self) -> list[str]:
        return self.model.sent("chat_system")

    def last_job(self) -> dict:
        return self.svc.jobs.snapshot(self.nid)["jobs"][-1]


@pytest.fixture
def b(tmp_path):
    return Room(tmp_path)


def offs(b) -> list[dict]:
    """对话里说过哪几个用不了。"""
    return [x["data"] for x in chat_history(b.svc, b.nid, b.page)["messages"] if x.get("event") == "skill_off"]


# ---- 页面 → 那句话 → 这一轮 ----


def test_what_he_picked_is_stressed_for_that_sentence_only_and_stays_with_the_book(b):
    b.say("怎么写打斗", skills=[b.skill["id"]])
    assert WHOLE in b.heard()[0] and "作者指定这一次用它" in b.heard()[0]
    said = chat_history(b.svc, b.nid, b.page)["messages"][0]
    assert said["chosen_skills"] == [{"id": b.skill["id"], "name": "听雪"}]
    b.say("那对话呢")
    assert WHOLE in b.heard()[-1] and CHOSEN not in b.heard()[-1] and "- 听雪：" not in b.heard()[-1]
    assert "chosen_skills" not in chat_history(b.svc, b.nid, b.page)["messages"][-2]
    assert all(WHOLE not in str(m.content) for m in chat_memory(b.svc, b.nid, b.page))
    assert WHOLE not in str(chat_history(b.svc, b.nid, b.page))


@pytest.mark.parametrize(("how", "why"), [("off", "停用着"), ("gone", "已经删掉了")])
def test_one_that_cannot_be_used_is_refused_at_once(b, how, why):
    b.svc.skills.turn(b.skill["id"], False) if how == "off" else b.svc.skills.remove(b.skill["id"])
    session = chat_session(b.svc, b.nid, b.page)
    body = {"page_scope": b.page, "text": "换一份", "skills": [b.skill["id"]]}
    assert why in b.call("POST", f"/chat/{session}", body, status=400)["detail"]
    assert chat_history(b.svc, b.nid, b.page)["messages"] == [] and not b.svc.chat.is_busy(b.nid, session)


def test_trying_again_takes_it_from_the_sentence_not_from_the_page(b):
    other = install(b.svc, "观火")
    events = b.say("怎么写", RuntimeError("断网"), skills=[b.skill["id"]])
    assert events[-1]["event"] == "error"
    b.model.lines.clear()
    b.say("怎么写", retry=True, skills=[other["id"]])
    assert WHOLE in b.heard()[-1] and "观火的全文" not in b.heard()[-1]
    b.model.lines.clear()
    b.say("再来", RuntimeError("断网"), skills=[b.skill["id"]])
    b.svc.skills.turn(b.skill["id"], False)
    b.model.lines.clear()
    b.say("再来", retry=True)  # 后来停用了：不带，说一声，照样回话
    assert WHOLE not in b.heard()[-1] and offs(b) == [{"names": ["听雪"], "why": "停用了"}]


def test_an_answer_goes_with_the_sentence_that_led_to_the_question(b):
    ask = ("ask_user", {"title": "哪一种？", "options": [{"text": "快"}, {"text": "慢"}]})
    b.model.lines = [ai_message("", ask)]
    list(chat_send(b.svc, b.nid, b.page, "起一张", skills=[b.skill["id"]]))
    b.model.lines = [ai_message("", ("plan_stage", {})), ai_message("好")]
    list(chat_answer(b.svc, b.nid, b.page, "o1"))
    b.wait()
    assert WHOLE in b.heard()[-1] and WHOLE in b.model.sent("stage_card")[0]


# ---- 一句话指定好几个 ----


def test_several_in_one_sentence_all_go_with_it(b):
    b.begin()
    fire = install(b.svc, "观火")
    b.say("想一章", ("plan_chapter", {}), skills=[b.skill["id"], fire["id"], b.skill["id"]])
    for sent in (b.heard()[0], b.model.sent("chapter_ideas")[0]):
        assert WHOLE in sent and "观火的全文" in sent and "这 2 个" in sent
    assert b.idea()["draft"]["body"]["skills"] == ["听雪", "观火"]
    assert [x["name"] for x in b.last_job()["detail"]["chosen_skills"]] == ["听雪", "观火"]
    said = chat_history(b.svc, b.nid, b.page)["messages"][0]
    assert [x["name"] for x in said["chosen_skills"]] == ["听雪", "观火"]


def test_too_many_in_one_sentence_is_refused(b):
    session = chat_session(b.svc, b.nid, b.page)
    body = {"page_scope": b.page, "text": "写", "skills": [install(b.svc, f"第{x}个")["id"] for x in "一二三四五六"]}
    assert "最多指定 5 个" in b.call("POST", f"/chat/{session}", body, status=400)["detail"]


def test_answering_with_one_of_them_gone_keeps_the_other(b):
    fire = install(b.svc, "观火")
    ask = ("ask_user", {"title": "哪一种？", "options": [{"text": "快"}, {"text": "慢"}]})
    b.model.lines = [ai_message("", ask)]
    list(chat_send(b.svc, b.nid, b.page, "起一张", skills=[b.skill["id"], fire["id"]]))
    b.svc.skills.turn(b.skill["id"], False)
    b.model.lines = [ai_message("好")]
    events = list(chat_answer(b.svc, b.nid, b.page, "o1"))
    assert {"event": "skill_off", "data": {"names": ["听雪"], "why": "停用了"}} in events
    assert WHOLE not in b.heard()[-1] and "观火的全文" in b.heard()[-1]


def test_one_typed_and_one_said_both_count(b):
    b.begin()
    install(b.svc, "观火")
    use = ("choose_skill", {"name": "观火", "words": "用观火那个"})
    b.say("/听雪 再用观火那个，想一章", use, ("plan_chapter", {}), skills=[b.skill["id"]])
    assert "另外还开着的 Skill：观火" in b.heard()[0] and "观火的全文" in b.heard()[1]
    assert b.idea()["draft"]["body"]["skills"] == ["听雪", "观火"]


def test_more_than_five_counting_the_ones_he_said_is_told(b):
    ids = [b.skill["id"], *(install(b.svc, f"第{x}个")["id"] for x in "一二三四")]
    install(b.svc, "观火")
    b.say("再用观火", ("choose_skill", {"name": "观火", "words": "用观火"}), skills=ids)
    assert "「观火」没有用上" in b.heard()[1] and "观火的全文" not in b.heard()[1]


def test_saying_two_out_loud_uses_both(b):
    b.begin()
    install(b.svc, "观火")
    one, two = (
        ("choose_skill", {"name": "听雪", "words": "用听雪"}),
        ("choose_skill", {"name": "观火", "words": "用观火"}),
    )
    b.say("用听雪，也用观火，想一章", one, two, ("plan_chapter", {}))
    assert b.idea()["draft"]["body"]["skills"] == ["听雪", "观火"]


# ---- 这一轮 → 后台活 ----


def test_a_draft_made_over_again_uses_it_and_the_next_one_still_has_it(b):
    b.begin()
    b.draft("chapter")
    b.model.sides["chapter_ideas"] = ideas_reply("一", "二", "三")
    b.say("换一份", ("revise_draft", {}), skills=[b.skill["id"]])
    assert WHOLE in b.model.sent("chapter_ideas")[-1] and b.idea()["draft"]["body"]["skills"] == ["听雪"]
    assert b.last_job()["detail"]["chosen_skills"][0]["name"] == "听雪"
    b.model.sides["chapter_ideas"] = ideas_reply("四", "五", "六")
    b.say("再换一份", ("revise_draft", {}))
    sent = b.model.sent("chapter_ideas")[-1]
    assert WHOLE in sent and CHOSEN not in sent and b.idea()["draft"]["body"]["skills"] == ["听雪"]
    assert "chosen_skills" not in b.last_job()["detail"]


def test_settling_out_loud_writes_the_chapter_with_it(b):
    b.begin()
    b.draft("chapter")
    settle = ("settle_draft", {"words": "就第一条", "changed": "没有", "picked": [{"n": 1}]})
    b.say("就第一条", settle, skills=[b.skill["id"]])
    assert WHOLE in b.model.sent("chapter_brief")[0] and b.model.sent("chapter_write") == []
    b.act(b.idea(), "yes")  # 挑的时候指定的，写正文照样用
    for role in ("chapter_think", "chapter_write"):
        assert WHOLE in b.model.sent(role)[0]
    assert b.work()["skills"] == ["听雪"]


def test_writing_and_revising_from_chat_use_it(b):
    b.begin()
    b.write_next()
    [chapter] = b.route()["chapters"]
    b.model.seen.clear()
    b.say("重写", ("write_chapter", {"chapter": f"chapter:{chapter['id']}"}), skills=[b.skill["id"]])
    assert WHOLE in b.model.sent("chapter_write")[0]
    b.model.sides["rework_check"] = found()
    remark = {"chapter": f"chapter:{chapter['id']}", "sentence": "船家倒了一碗酒。", "opinion": "两碗"}
    b.say("这句改改", ("revise_text", {"remarks": [remark]}), skills=[b.skill["id"]])
    assert WHOLE in b.model.sent("chapter_revise")[-1]
    assert b.last_job()["detail"]["result"]["skills"] == ["听雪"]


def test_reading_it_all_over_afterwards_has_it_but_not_as_what_he_picked(b):
    b.begin()
    b.write_next()
    b.model.seen.clear()
    b.model.sides["chapter_ideas"] = ideas_reply(idea("上了岸", 阶段完了=True), "乙", "丙")
    b.model.sides["stage_review"] = [reviewed(slip("船家倒了一碗酒", "少了")), REVIEWED]
    b.draft("chapter")
    settle = ("settle_draft", {"words": "就第一条", "changed": "没有", "picked": [{"n": 1}]})
    b.say("就第一条", settle, skills=[b.skill["id"]])
    b.act(b.idea(), "yes")
    [revised] = b.model.sent("chapter_revise")
    assert WHOLE in revised and CHOSEN not in revised
    works = [chapterstore.read_work(b.root, b.nid, b.card, x["id"]) for x in b.route()["chapters"]]
    assert works[1]["skills"] == ["听雪"]
    assert [x["user_skills"] for work in works for x in work["rounds"]] == [["听雪"]]
    assert CHOSEN in b.model.sent("chapter_check")[0]  # 单章检查跟着写的那一章，审核不算他指定的
    assert all(WHOLE in x and CHOSEN not in x for x in b.model.sent("stage_review"))
    assert [x["check_skills"] for x in works] == [{"stage": ["听雪"]}, {"chapter": ["听雪"], "stage": ["听雪"]}]


# ---- 断了、停了接着来 ----


@pytest.mark.parametrize("kind", ["draft", "write"])
def test_what_broke_goes_on_with_it(b, kind):
    b.begin()
    b.draft("chapter")
    if kind == "draft":
        role, call = "chapter_ideas", ("revise_draft", {})
        good, b.model.sides[role] = ideas_reply("四", "五", "六"), "坏的"
    else:
        role, call = "chapter_write", ("settle_draft", {"words": "就第一条", "changed": "没有", "picked": [{"n": 1}]})
        good, b.model.sides[role] = b.model.sides[role], ""
    b.say("就第一条", call, skills=[b.skill["id"]])
    if kind == "write":
        b.act(b.idea(), "yes")
    assert b.last_job()["state"] == "failed"
    b.model.sides[role] = good
    b.model.seen.clear()
    [broken] = b.items("job:")
    b.act(broken, "yes")
    assert WHOLE in b.model.sent(role)[0] and b.last_job()["state"] == "done"
    assert b.last_job()["detail"]["chosen_skills"][0]["name"] == "听雪"


def test_a_stopped_draft_goes_on_with_it(b):
    b.begin()
    quick = b.model
    b.model = held = HeldTalker(responses=[], sides=quick.sides, role="chapter_ideas")
    held.lines = [ai_message("", ("plan_chapter", {})), ai_message("好")]
    list(chat_send(b.svc, b.nid, b.page, "想一章", skills=[b.skill["id"]]))
    assert held.reached.wait(20)
    job = b.last_job()
    b.svc.jobs.stop(b.nid, job["id"])
    held.release.set()
    b.wait()
    assert b.last_job()["state"] == "stopped"
    b.model = quick
    b.svc.resume_job(b.nid, job["id"])
    b.wait()
    assert WHOLE in b.model.sent("chapter_ideas")[-1]


class HeldTalker(HeldReader, Talker):
    pass


@pytest.mark.parametrize(
    ("how", "why"), [("off", "停用了"), ("gone", "删掉了"), ("dropped", "从这本书去掉了"), ("both", "从这本书去掉了")]
)
def test_going_on_after_it_was_taken_away_goes_without_it_and_says_so(b, how, why):
    b.begin()
    b.model.sides["chapter_ideas"] = "坏的"
    b.say("想一章", ("plan_chapter", {}), skills=[b.skill["id"]])
    if how in ("dropped", "both"):
        b.svc.book_skills.drop(b.nid, b.skill["id"])
    if how == "gone":
        b.svc.skills.remove(b.skill["id"])
    if how in ("off", "both"):
        b.svc.skills.turn(b.skill["id"], False)
    b.model.sides["chapter_ideas"] = THREE
    [broken] = b.items("job:")
    b.act(broken, "yes")
    assert b.last_job()["state"] == "done" and WHOLE not in b.model.sent("chapter_ideas")[-1]
    assert "skills" not in b.idea()["draft"]["body"]
    assert offs(b) == [{"names": ["听雪"], "why": why}]


def test_one_removed_while_it_is_working_is_told_once_and_the_work_goes_on(b):
    b.begin()
    b.say("在吗")
    with chosen.scope([{"id": "没有的", "name": "观火"}]):
        job = b.svc.jobs.start(b.nid, b.card, "outline", "起草", lambda job: [_use_it(b) for _ in range(3)] and None)
    b.wait()
    assert b.svc.jobs.read(b.nid, job["id"])["state"] == "done"
    assert offs(b) == [{"names": ["观火"], "why": "删掉了"}]


def _use_it(b) -> None:
    b.svc.book_skills.offer(b.nid).section("stage_card")


# ---- 从卡上点的 ----


@pytest.mark.parametrize("role", ["stage_card", "chapter_ideas"])
def test_making_the_same_card_over_again_still_uses_it(b, role):
    if role == "chapter_ideas":
        b.begin()
    b.say("想一个", ("plan_chapter" if role == "chapter_ideas" else "plan_stage", {}), skills=[b.skill["id"]])
    assert "chosen_skills" not in b.idea()["draft"]["body"]
    for n, wish in enumerate(("更狠一点", "")):
        if role == "chapter_ideas":
            b.model.sides[role] = ideas_reply(*(f"第{n}批{x}" for x in "甲乙丙"))
        b.act(b.idea(), "redo", text=wish)
        assert WHOLE in b.model.sent(role)[-1] and b.idea()["draft"]["body"]["skills"] == ["听雪"]
    if role == "stage_card":
        b.act(b.idea(), "turn")
        assert WHOLE in b.model.sent("stage_turn")[-1]
        b.act(b.idea(), "yes")
        return
    b.svc.skills.turn(b.skill["id"], False)
    b.model.sides[role] = ideas_reply("丁", "戊", "己")
    b.act(b.idea(), "redo", text="再来")
    assert WHOLE not in b.model.sent(role)[-1] and "skills" not in b.idea()["draft"]["body"]
    off = [x["data"] for x in chat_history(b.svc, b.nid, b.page)["messages"] if x.get("event") == "skill_off"]
    assert off == [{"names": ["听雪"], "why": "停用了"}]
    b.svc.skills.turn(b.skill["id"], True)
    b.go(b.idea(), {"picked": [{"n": 1}]})
    wrote = b.model.sent("chapter_write")[-1]
    assert WHOLE in wrote and CHOSEN not in wrote  # 又打开了，还归这本书


def test_buttons_on_the_card_have_it_but_not_as_what_he_picked(b):
    b.begin()
    b.model.sides["chapter_ideas"] = "坏的"
    b.say("要有船", ("plan_chapter", {}), skills=[b.skill["id"]])
    assert b.last_job()["state"] == "failed"
    b.model.sides["chapter_ideas"] = THREE
    b.draft("chapter")  # 借用上次没做成的那句要求，不算他又指定了一次
    sent = b.model.sent("chapter_ideas")[-1]
    assert "要有船" in sent and WHOLE in sent and CHOSEN not in sent
    b.act(b.idea(), "redo", text="换一批")
    assert CHOSEN not in b.model.sent("chapter_ideas")[-1]
    b.go(b.idea(), {"picked": [{"n": 1}]})
    wrote = b.model.sent("chapter_write")[-1]
    assert WHOLE in wrote and CHOSEN not in wrote and b.work()["skills"] == ["听雪"]


def test_the_scope_is_the_only_way_in_and_out():
    assert chosen.current() == []
    with chosen.scope([{"id": "a", "name": "甲"}]):
        with chosen.scope([]):
            assert chosen.current() == []
        chosen.choose({"id": "b", "name": "乙"})
        chosen.choose({"id": "b", "name": "乙"})
        assert [x["name"] for x in chosen.current()] == ["甲", "乙"]
    assert chosen.current() == []


# ---- 嘴上说 ----


def _choose(b, said: str, name: str, words: str = "") -> tuple[str, dict | None]:
    """返回 (工具说的, 指定上了的那一个)。"""
    with chosen.scope([]):
        tool = chat_tools(b.svc, b.nid, b.page, said=said, offer=b.svc.book_skills.offer(b.nid))["choose_skill"]
        call = {"type": "tool_call", "id": "x", "name": "choose_skill", "args": {"name": name, "words": words or said}}
        return tool.invoke(call).content, next(iter(chosen.current()), None)


def test_he_says_which_one_and_everything_after_uses_it(b):
    b.begin()
    use = ("choose_skill", {"name": "听雪", "words": "用那个听雪"})
    events = b.say("呃用那个听雪，想一章", use, ("plan_chapter", {}))
    told = next(x["data"] for x in events if x["event"] == "skill_used")
    assert told == {"names": ["听雪"], "chosen": {"id": b.skill["id"], "name": "听雪"}}
    first, second, _ = b.heard()
    assert WHOLE not in first and WHOLE in second and WHOLE in b.model.sent("chapter_ideas")[0]
    assert all(WHOLE not in str(m.content) for m in chat_memory(b.svc, b.nid, b.page))
    b.say("下一句")
    assert WHOLE in b.heard()[-1] and CHOSEN not in b.heard()[-1]


def test_a_question_asked_after_he_said_which_one_still_uses_it(b):
    ask = ("ask_user", {"title": "哪一种？", "options": [{"text": "快"}, {"text": "慢"}]})
    use = ("choose_skill", {"name": "听雪", "words": "用听雪"})
    b.model.lines = [ai_message("", use), ai_message("", ask)]
    list(chat_send(b.svc, b.nid, b.page, "用听雪"))
    b.model.lines = [ai_message("好")]
    list(chat_answer(b.svc, b.nid, b.page, "o1"))
    assert WHOLE in b.heard()[-1]


@pytest.mark.parametrize(
    "said", ["呃用那个听雪", "用听雪写下一章", "就按听雪的写法来", "听雪", "换成听雪吧", "用、用听雪那个"]
)
def test_what_counts_as_saying_so(b, said):
    told, picked = _choose(b, said, "听雪")
    assert picked and picked["name"] == "听雪", told


@pytest.mark.parametrize(
    ("said", "why"),
    [
        ("用听雨", "对不上装着的哪一个"),
        ("不用听雪", "看不出"),
        ("别用听雪", "看不出"),
        ("不要用听雪", "看不出"),
        ("用听雪好不好", "没说定"),
        ("用听雪，算了", "没说定"),
        ("听雪挺好的", "看不出"),
        ("用这个写法写听书", "对不上"),
    ],
)
def test_what_does_not(b, said, why):
    told, picked = _choose(b, said, "听雪")
    assert picked is None and why in told


@pytest.mark.parametrize(
    ("said", "back"), [("听雪", False), ("听雪用着不顺手", False), ("还是用听雪吧", True), ("换回听雪", True)]
)
def test_one_he_took_off_only_comes_back_when_he_says_to_use_it(b, said, back):
    b.svc.book_skills.load(b.nid, b.skill["id"], "ai")
    b.svc.book_skills.drop(b.nid, b.skill["id"])
    told, picked = _choose(b, said, "听雪")
    assert bool(picked) is back, told
    assert bool(b.svc.book_skills.listing(b.nid)) is back


def test_two_that_sound_alike_are_asked_about(b):
    b.svc.skills.edit(b.skill["id"], name="听雪体")
    install(b.svc, "听雪剑法")
    told, picked = _choose(b, "用听雪", "听雪体")
    assert picked is None and "像好几个：听雪体、听雪剑法" in told
    assert _choose(b, "听雪剑法", "听雪剑法")[1]["name"] == "听雪剑法"
    told, picked = _choose(b, "用听雪剑法", "听雪体")
    assert picked is None and "他说的是「听雪剑法」" in told


def test_words_he_did_not_say_and_one_that_is_off(b):
    assert _choose(b, "写下一章", "听雪", "用听雪")[1] is None
    off = install(b.svc, "观火", on=False)
    told, picked = _choose(b, "用观火", "观火")
    assert picked is None and f"「{off['name']}」停用着" in told


def test_a_short_name_inside_a_longer_one():
    names = ["听雪", "听雪剑法", "打斗"]
    assert spoken.named("用听雪剑法", "用听雪剑法", names, "用") == ["听雪剑法"]
    assert spoken.named("用听雪写打斗", "用听雪写打斗", names, "用") == ["听雪"]


def test_the_files_of_the_one_he_picked_can_be_taken_in_a_draft_and_in_chat(b):
    b.svc.skills.remove(b.skill["id"])
    skill = install(b.svc, "带料", files={"刀法.md": "刀法要快"})
    take = ("read_skill", {"name": "带料", "file": "刀法.md"})
    b.begin()
    b.model.asks["chapter_ideas"] = [[take]]
    b.say("想一章", take, ("plan_chapter", {}), skills=[skill["id"]])
    assert "刀法要快" in b.heard()[1] and "刀法要快" in b.model.sent("chapter_ideas")[-1]
    assert b.idea()["draft"]["body"]["skills"] == ["带料"]


# ---- 先开工后指定、答卡时没了、停用着、只剩连读 ----


def test_naming_it_in_the_same_breath_as_starting_work_counts_whatever_the_order(b):
    b.begin()
    plan, use = ("plan_chapter", {}), ("choose_skill", {"name": "听雪", "words": "用听雪"})
    b.model.lines = [ai_message("", plan, use), ai_message("好")]
    list(chat_send(b.svc, b.nid, b.page, "用听雪想一章"))
    b.wait()
    assert WHOLE in b.model.sent("chapter_ideas")[0] and b.idea()["draft"]["body"]["skills"] == ["听雪"]
    assert "没有带上" not in b.heard()[1]


def test_naming_it_after_the_work_started_is_told_as_it_is(b):
    b.begin()
    use = ("choose_skill", {"name": "听雪", "words": "用听雪"})
    b.say("用听雪想一章", ("plan_chapter", {}), use)
    assert "刚才已经开始的「想这一章写什么」，正在做的这一步没有带上它，后面用得上的步骤会带上" in b.heard()[2]
    assert "chosen_skills" not in b.last_job()["detail"]


@pytest.mark.parametrize(("how", "why"), [("off", "停用了"), ("gone", "删掉了")])
def test_a_question_can_still_be_answered_when_it_is_gone(b, how, why):
    ask = ("ask_user", {"title": "哪一种？", "options": [{"text": "快"}, {"text": "慢"}]})
    b.model.lines = [ai_message("", ask)]
    list(chat_send(b.svc, b.nid, b.page, "起一张", skills=[b.skill["id"]]))
    b.svc.skills.turn(b.skill["id"], False) if how == "off" else b.svc.skills.remove(b.skill["id"])
    b.model.lines = [ai_message("好")]
    events = list(chat_answer(b.svc, b.nid, b.page, "o1"))
    assert {"event": "skill_off", "data": {"names": ["听雪"], "why": why}} in events
    assert events[-1]["event"] == "done" and f"「听雪」{why}，这次没有用上" in b.heard()[-1]
    assert WHOLE not in b.heard()[-1]
    assert any(x.get("event") == "skill_off" for x in chat_history(b.svc, b.nid, b.page)["messages"])


def test_naming_one_that_is_off_is_told_and_nothing_else_is_added(b):
    b.svc.skills.turn(b.skill["id"], False)
    b.say("用听雪写")
    assert "「听雪」停用着，这次用不了" in b.heard()[-1]
    assert all("停用着" not in str(m.content) for m in chat_memory(b.svc, b.nid, b.page))
    b.say("写得怎么样")
    assert "停用着" not in b.heard()[-1] and "Skill" not in b.heard()[-1]


def test_removing_it_does_not_hold_up_what_no_longer_needs_it(b):
    b.begin()
    b.write_next()
    b.model.sides["chapter_ideas"] = ideas_reply(idea("上了岸", 阶段完了=True), "乙", "丙")
    b.draft("chapter")
    settle = ("settle_draft", {"words": "就第一条", "changed": "没有", "picked": [{"n": 1}]})
    quick, b.model = b.model, StageBroke(responses=[], sides=b.model.sides)
    b.say("就第一条", settle, skills=[b.skill["id"]])
    b.act(b.idea(), "yes")
    assert "failed" in [x["state"] for x in b.svc.jobs.snapshot(b.nid)["jobs"] if x["kind"] == "review"]
    b.model = quick
    b.svc.skills.remove(b.skill["id"])
    [broken] = b.items("job:")
    b.act(broken, "yes")
    assert b.last_job()["state"] == "done" and b.model.sent("stage_review")


class StageBroke(Talker):
    """审核那一次断网。"""

    def _generate(self, messages, *args, **kwargs):
        if messages[0].content.startswith(load_prompt("stage_review")):
            raise RuntimeError("断网")
        return super()._generate(messages, *args, **kwargs)


NOT_SETTLED = [
    "不要用听雪",
    "别用听雪了",
    "先别用听雪",
    "停用听雪",
    "把听雪停了吧",
    "听雪先不用了",
    "听雪别用了",
    "听雪不要了",
    "为什么用听雪",
    "为啥要用听雪啊",
    "上次用听雪写的那章挺好",
    "昨天用听雪写的",
    "呃我之前用的听雪",
    "我用过听雪",
    "用观火还是听雪",
    "用听雪还是观火好",
    "是不是用了听雪",
    "用听雪吗",
    "用听雪？",
    "用听雪行不行",
    "用听雪会不会太冷",
    "用听雪，算了，不用了",
    "嗯那个不用听雪",
    "除了听雪都行",
    "听雪用着不顺手",
    "听雪用着还行",
    "用听雪不顺手",
]
SETTLED = [
    "不错，用听雪",
    "别的不要，就用听雪",
    "没问题用听雪吧",
    "还是用听雪吧",
    "嗯嗯那就用那个听雪",
    "用听雪写，别太长",
    "我要用听雪",
    "不是，我说用听雪",
    "这章按听雪来",
    "用听雪重写第二段",
]


@pytest.mark.parametrize("words", ["", "听雪", "用听雪"])
@pytest.mark.parametrize("said", NOT_SETTLED)
def test_said_with_a_no_or_about_the_past_is_never_taken_as_a_yes(b, said, words):
    assert _choose(b, said, "听雪", words)[1] is None


@pytest.mark.parametrize("said", SETTLED)
def test_a_no_about_something_else_does_not_get_in_the_way(b, said):
    words = "用听雪" if "用听雪" in said else said
    told, picked = _choose(b, said, "听雪", words)
    assert picked, told
