"""加载过的 Skill 归这本书：谁加载的都一样，后面每一步都给全文，直到作者去掉；手法类的只在对应的几步出现；该带没带会报错。"""

import contextlib
import json
import threading
from dataclasses import replace

import builders
import pytest
from conftest import FakeChat, ai_message, chat_history, chat_send, chat_session
from langchain_core.messages import HumanMessage
from skill_kit import NoSkills, install
from test_outline import idea, ideas_reply
from test_userskills_chosen import Room, offs

from novel_platform import deduce
from novel_platform.chat import compress, memory
from novel_platform.config import PROMPTS_DIR
from novel_platform.errors import Conflict, InputTooLong, InvalidInput
from novel_platform.llm import client
from novel_platform.planning import stages, volume_plan
from novel_platform.userskills import chosen, recommended, roles
from novel_platform.userskills.book import AI, AUTHOR, AUTO, BookSkills

WHOLE, CHOSEN, READ = "听雪的全文", "作者指定这一次用", "read_skill"
WRITE = "chapter_write"
POINTS = {"点子": [{"讲什么": f"点子{i}", "看什么": f"看点{i}"} for i in (1, 2, 3)]}


class House(Room):
    def __init__(self, root) -> None:
        super().__init__(root)
        self.model.sides["card_ideas"] = json.dumps(POINTS, ensure_ascii=False)

    @property
    def book(self) -> BookSkills:
        return self.svc.book_skills

    def card_ideas(self) -> dict:
        return self.call("POST", "/card-ideas", {})

    def all_steps(self) -> dict[str, list[str]]:
        """想点子、阶段卡、定一章、写一章（带一次检查）各走一遍，返回 {提示词: 发给模型的}。"""
        self.model.seen.clear()
        self.card_ideas()
        self.draft("stage")
        self.act(self.idea(), "yes")
        self.model.sides["chapter_ideas"] = ideas_reply(idea("上了岸"), "乙", "丙")
        self.write_next()
        return {role: self.model.sent(role) for role in {name for name, _ in self.model.seen}}

    def listed(self) -> list[tuple]:
        return [(x["name"], x["by"], x["why"]) for x in self.call("GET", "/skills")["skills"]]


@pytest.fixture
def b(tmp_path):
    return House(tmp_path)


STEPS = (
    "card_ideas",
    "stage_card",
    "chapter_ideas",
    "chapter_brief",
    "chapter_think",
    "chapter_write",
    "chapter_check",
)


# ---- 一直带着 ----


def test_once_he_typed_it_every_later_step_has_the_whole_text(b):
    b.say("你好", skills=[b.skill["id"]])
    sent = b.all_steps()
    for role in STEPS:
        assert sent[role] and all(WHOLE in x and CHOSEN not in x for x in sent[role]), role
    assert all(WHOLE not in x for role in roles.PLAIN for x in sent.get(role, []))
    assert b.card_ideas()["skills"] == ["听雪"] and b.work()["skills"] == ["听雪"]
    assert b.listed() == [("听雪", "author", "")]


def test_what_the_ai_read_stays_too(b):
    b.model.asks["card_ideas"] = [[(READ, {"name": "听雪"})]]
    assert b.card_ideas()["skills"] == ["听雪"]
    assert b.listed() == [("听雪", "ai", "")]
    sent = b.all_steps()
    assert all(WHOLE in x for role in STEPS for x in sent[role])


def test_what_the_ai_read_in_chat_stays_too(b):
    b.say("打斗怎么写", (READ, {"name": "听雪"}))
    b.card_ideas()
    assert WHOLE in b.model.sent("card_ideas")[0] and b.listed() == [("听雪", "ai", "")]


def test_taken_off_it_is_nowhere_and_nobody_but_him_brings_it_back(b):
    b.say("你好", skills=[b.skill["id"]])
    assert b.call("DELETE", f"/skills/{b.skill['id']}") == {"skills": []}
    b.call("DELETE", f"/skills/{b.skill['id']}", status=404)
    b.model.asks["card_ideas"] = [[(READ, {"name": "听雪"})]]
    install(b.svc, "观火")  # 有一个能取的，才有取的工具
    b.svc.skills.edit(b.skill["id"], category="西幻")
    b.book.load_fitting(b.nid, ["西幻"])
    b.book.load(b.nid, b.skill["id"], AI)
    b.say("再聊聊")
    assert "听雪" not in b.heard()[-1]
    sent = b.all_steps()
    assert "名单上没有「听雪」" in sent["card_ideas"][-1]
    assert all(WHOLE not in x and "- 听雪：" not in x for texts in sent.values() for x in texts)
    b.say("又想用了", skills=[b.skill["id"]])
    b.card_ideas()
    assert WHOLE in b.model.sent("card_ideas")[-1] and b.listed() == [("听雪", "author", "")]


def test_taken_off_after_he_named_it_making_the_card_again_does_not_bring_it_back(b):
    b.say("想一个", ("plan_stage", {}), skills=[b.skill["id"]])
    b.book.drop(b.nid, b.skill["id"])
    b.act(b.idea(), "redo", text="更狠一点")
    assert WHOLE not in b.model.sent("stage_card")[-1] and "skills" not in b.idea()["draft"]["body"]


def test_another_book_knows_nothing_of_it(b):
    b.say("你好", skills=[b.skill["id"]])
    other = builders.book(b.root, "另一本")
    assert b.book.listing(other) == []
    deduce.card_ideas(b.svc, other)
    assert WHOLE not in b.model.sent("card_ideas")[-1] and "- 听雪：" in b.model.sent("card_ideas")[-1]


def test_the_ones_it_has_do_not_count_against_what_the_ai_may_read(b):
    b.book.load(b.nid, b.skill["id"], AUTHOR)
    for name in "甲乙丙":
        install(b.svc, name)
    b.model.asks["card_ideas"] = [[(READ, {"name": x}) for x in "甲乙丙"]]
    assert b.card_ideas()["skills"] == ["听雪", "甲", "乙"]
    assert "一次最多用 2 个，已经取够了" in b.model.sent("card_ideas")[-1]


# ---- 用在哪 ----


def test_a_skill_about_craft_only_shows_up_where_it_belongs(b):
    b.svc.skills.remove(b.skill["id"])
    for name, use in (("节奏", "想剧情"), ("去腔", "改文字"), ("矛盾", "做检查"), ("末世", "全程")):
        b.book.load(b.nid, install(b.svc, name, use=use)["id"], AUTHOR)
    sent = b.all_steps()
    plot = {"节奏", "末世"}
    expected = dict.fromkeys(STEPS, plot) | {"chapter_write": plot | {"去腔"}, "chapter_check": {"矛盾", "末世"}}
    for role, names in expected.items():
        got = {x for x in ("节奏", "去腔", "矛盾", "末世") if f"{x}的全文" in sent[role][0]}
        assert got == names, role
    b.say("聊聊")
    assert all(f"{x}的全文" in b.heard()[-1] for x in ("节奏", "去腔", "矛盾", "末世"))


def test_where_a_craft_skill_does_not_belong_it_is_not_on_the_list_either(b):
    b.svc.skills.edit(b.skill["id"], use="改文字")
    b.card_ideas()
    assert "听雪" not in b.model.sent("card_ideas")[0]


def test_he_names_one_out_of_its_place_and_it_is_used_all_the_same(b):
    b.svc.skills.edit(b.skill["id"], use="改文字")
    b.say("想一个", ("plan_stage", {}), skills=[b.skill["id"]])
    assert WHOLE in b.model.sent("stage_card")[0] and CHOSEN in b.model.sent("stage_card")[0]


def test_the_recommended_ones_say_where_they_are_used():
    use = {x["id"]: x["use"] for x in recommended.listing()}
    assert set(use.values()) <= set(roles.USES)
    assert (use["pacing"], use["deslop"], use["continuity"]) == ("想剧情", "改文字", "做检查")
    assert use["apocalypse"] == use["lord-hero"] == "全程"


# ---- 按题材自动带 ----


def test_brought_by_its_kind_at_most_two_and_none_in_place_of_one_he_took_off(b):
    ids = [install(b.svc, name)["id"] for name in "甲乙丙"]
    for i in ids:
        b.svc.skills.edit(i, category="末日")
    b.book.load_fitting(b.nid, ["末日"])
    b.book.load_fitting(b.nid, ["末日"])
    assert sorted(b.listed()) == [("丙", AUTO, ""), ("乙", AUTO, "")]
    b.book.drop(b.nid, ids[2])
    b.book.load_fitting(b.nid, ["末日"])
    assert b.listed() == [("乙", AUTO, "")]


def test_another_kind_of_book_swaps_the_ones_brought_by_the_old_one(b):
    ids = {}
    for name, kind in (("甲", "末日"), ("乙", "末日"), ("丙", "西幻")):
        ids[name] = install(b.svc, name)["id"]
        b.svc.skills.edit(ids[name], category=kind)
    b.book.load_fitting(b.nid, ["末日"])
    b.book.load(b.nid, ids["甲"], AUTHOR)  # 他点过名的留着
    b.book.load(b.nid, b.skill["id"], AI)
    b.book.load_fitting(b.nid, ["西幻"])
    assert set(b.listed()) == {("甲", AUTHOR, ""), ("听雪", AI, ""), ("丙", AUTO, "")}


# ---- 用不了了 ----


@pytest.mark.parametrize(("how", "why"), [("off", "停用了"), ("gone", "删掉了")])
def test_one_that_is_gone_is_told_once_and_nothing_breaks(b, how, why):
    b.say("你好", skills=[b.skill["id"]])
    b.svc.skills.turn(b.skill["id"], False) if how == "off" else b.svc.skills.remove(b.skill["id"])
    sent = b.all_steps()
    assert all(WHOLE not in x for texts in sent.values() for x in texts)
    b.say("在吗")
    assert offs(b) == [{"names": ["听雪"], "why": why}]
    assert b.listed() == [("听雪", "author", why)]


def test_turned_on_again_it_is_back_and_turned_off_again_it_is_told_again(b):
    b.say("你好", skills=[b.skill["id"]])
    for on in (False, True, False):
        b.svc.skills.turn(b.skill["id"], on)
        b.card_ideas()
        assert (WHOLE in b.model.sent("card_ideas")[-1]) is on
    assert len(offs(b)) == 2


def test_one_whose_file_is_lost_is_told_once_and_every_step_goes_on(b):
    b.say("你好", skills=[b.skill["id"]])
    lost = {path: path.read_bytes() for path in b.root.rglob("SKILL.md")}
    for path in lost:
        path.unlink()
    assert offs(b) == [] == offs(b)  # 只看历史，什么都不写
    b.all_steps()
    assert b.card_ideas()["skills"] == []
    assert offs(b) == [{"names": ["听雪"], "why": "的文件读不出来"}]
    for path, data in lost.items():
        path.write_bytes(data)
    b.card_ideas()
    assert WHOLE in b.model.sent("card_ideas")[-1]
    for path in lost:
        path.unlink()
    b.card_ideas()
    assert len(offs(b)) == 2  # 中间读出来过，又读不出了才再说


def test_found_lost_by_many_at_once_it_is_told_once(b):
    b.say("你好", skills=[b.skill["id"]])
    b.svc.skills.turn(b.skill["id"], False)
    go = threading.Barrier(8)

    def look() -> None:
        go.wait()
        b.book.offer(b.nid)

    crowd = [threading.Thread(target=look) for _ in range(8)]
    for x in crowd:
        x.start()
    for x in crowd:
        x.join()
    assert len(offs(b)) == 1


def test_it_is_told_by_the_name_it_has_now(b):
    b.say("你好", skills=[b.skill["id"]])
    b.svc.skills.edit(b.skill["id"], name="观雪")
    b.svc.skills.turn(b.skill["id"], False)
    b.card_ideas()
    assert offs(b) == [{"names": ["观雪"], "why": "停用了"}]


def test_a_name_changed_before_it_was_deleted_is_remembered(b):
    b.say("你好", skills=[b.skill["id"]])
    b.svc.skills.edit(b.skill["id"], name="观雪")
    b.card_ideas()
    b.svc.skills.remove(b.skill["id"])
    b.card_ideas()
    assert offs(b) == [{"names": ["观雪"], "why": "删掉了"}]


# ---- 删了重装 ----


def test_deleted_and_added_again_it_is_still_with_the_book(b):
    b.say("你好", skills=[b.skill["id"]])
    b.svc.skills.remove(b.skill["id"])
    b.card_ideas()
    new = install(b.svc, "听雪")
    assert new["id"] != b.skill["id"]
    b.card_ideas()
    assert WHOLE in b.model.sent("card_ideas")[-1] and b.listed() == [("听雪", "author", "")]
    b.call("DELETE", f"/skills/{new['id']}")
    assert b.listed() == []


def test_taken_off_then_deleted_and_added_again_it_stays_off(b):
    b.book.load(b.nid, b.skill["id"], AUTHOR)
    b.book.drop(b.nid, b.skill["id"])
    b.svc.skills.remove(b.skill["id"])
    new = install(b.svc, "听雪")
    b.model.asks["card_ideas"] = [[(READ, {"name": "听雪"})]]
    install(b.svc, "观火")
    b.card_ideas()
    assert "名单上没有「听雪」" in b.model.sent("card_ideas")[-1]
    assert b.book.load(b.nid, new["id"], AI) is False and b.listed() == []
    assert b.book.load(b.nid, new["id"], AUTHOR) and b.listed() == [("听雪", "author", "")]


# ---- 最多几个 ----


def test_not_added_by_him_at_most_five_and_his_own_do_not_count(b):
    ids = [install(b.svc, f"第{n}个")["id"] for n in range(8)]
    b.book.load(b.nid, b.skill["id"], AUTHOR)
    for i in ids[:3]:
        b.book.load(b.nid, i, AI)
    b.svc.skills.edit(ids[3], category="末日")
    b.svc.skills.edit(ids[4], category="末日")
    b.svc.skills.edit(ids[5], category="末日")
    b.book.load_fitting(b.nid, ["末日"])
    assert len(b.listed()) == 6
    b.card_ideas()
    assert "- 第" not in b.model.sent("card_ideas")[-1]  # 满了，不再给名单
    assert b.book.load(b.nid, ids[7], AI) is False and len(b.listed()) == 6
    assert b.book.load(b.nid, ids[7], AUTHOR) and len(b.listed()) == 7
    b.book.load(b.nid, ids[0], AUTHOR)  # 点过名的算他加的，空出一个
    b.card_ideas()
    assert "最多取 1 个" in b.model.sent("card_ideas")[-1]


def test_one_job_reads_at_most_two_however_many_times_it_asks(b):
    for name in "甲乙丙丁":
        install(b.svc, name)
    with chosen.scope([]):
        for name in "甲乙":
            b.book.offer(b.nid).read("deduce_think", name)
        with pytest.raises(InvalidInput, match="最多用 2 个"):
            b.book.offer(b.nid).read("deduce_result", "丙")
        assert "名单" not in b.book.offer(b.nid).section("deduce_result")
    assert len(b.listed()) == 2


def test_too_long_to_send_says_what_the_skills_take_and_where_to_take_them_off(b):
    b.book.load(b.nid, install(b.svc, "长篇", body="长" * 3000)["id"], AUTHOR)
    where = "约占 3\\d{3} token，可以在「设置 → Skill」的「这本书在用」里去掉"

    class Full(FakeChat):
        def _generate(self, *args, **kwargs):
            raise RuntimeError("This model's maximum context length is 8192 tokens")

        def _stream(self, *args, **kwargs):
            raise RuntimeError("prompt is too long: 9000 tokens")

    for call in (client.ask, None):
        offer = b.book.offer(b.nid)
        with pytest.raises(InputTooLong, match=where):
            if call:
                call(Full(responses=[]), "card_ideas", "写", str, offer=offer)
            else:
                list(client.stream_text(Full(responses=[]), [HumanMessage("写")], tags=[], role=WRITE, offer=offer))


@pytest.mark.parametrize("ours", [True, False])
def test_a_chat_too_long_to_send_says_so_too(b, monkeypatch, ours):
    b.book.load(b.nid, install(b.svc, "长篇", body="长" * 3000)["id"], AUTHOR)
    if ours:
        real = b.svc.chat._budget
        monkeypatch.setattr(b.svc.chat, "_budget", lambda: replace(real(), full_at=3000, compact_at=2000))
        last = b.say("在吗")[-1]
    else:
        last = b.say("在吗", RuntimeError("maximum context length is 8192 tokens"))[-1]
    assert last["event"] == "error" and "「这本书在用」里去掉" in last["data"]["message"]


def test_the_room_it_takes_is_counted_when_he_compresses_by_hand(b, monkeypatch):
    b.say("在吗")
    seen, real = [], compress.compact
    monkeypatch.setattr(compress, "compact", lambda m, c, s, budget: seen.append(budget.fixed) or real(m, c, s, budget))
    for n in range(2):
        with contextlib.suppress(InvalidInput):
            b.svc.chat.compact(b.nid, chat_session(b.svc, b.nid, b.page))
        if not n:
            b.book.load(b.nid, install(b.svc, "长篇", body="长" * 3000)["id"], AUTHOR)
    assert seen[1] > seen[0] + 3000


# ---- 旧版写到一半的 ----


def test_what_a_chapter_was_thought_up_with_goes_on_with_it_though_never_loaded(b):
    taken = [{"id": b.skill["id"], "name": "听雪", "files": []}]
    offer = b.book.offer(b.nid, taken)
    assert offer.drop_lost() == [] and WHOLE in offer.full(WRITE) and offer.used == ["听雪"]
    b.book.load(b.nid, b.skill["id"], AI)
    b.book.drop(b.nid, b.skill["id"])
    offer = b.book.offer(b.nid, taken)
    assert offer.drop_lost() == [] and WHOLE not in offer.full(WRITE) and offer.used == []


# ---- 没有漏带 ----


def test_writing_out_puts_the_whole_text_in_by_itself(b):
    b.book.load(b.nid, b.skill["id"], AUTHOR)
    model = FakeChat(responses=["好"])
    list(client.stream_text(model, [HumanMessage("写吧")], tags=[], role=WRITE, offer=b.book.offer(b.nid)))
    assert WHOLE in str(model.calls) and "写吧" in str(model.calls)


def test_a_chat_that_forgets_it_breaks_at_once(b, monkeypatch):
    b.book.load(b.nid, b.skill["id"], AUTHOR)
    monkeypatch.setattr(memory, "with_section", lambda messages, text: messages)
    assert b.say("在吗")[-1]["event"] == "error" and b.heard() == []


def test_a_sentence_turned_away_because_it_is_busy_leaves_nothing(b):
    session = chat_session(b.svc, b.nid, b.page)
    thread_id = b.svc.chat._thread_id(b.nid, session)
    held = b.svc.chat._claim(thread_id)
    with pytest.raises(Conflict):
        b.svc.chat.send(b.nid, session, b.page, "嗯", skills=[b.skill["id"]])
    b.svc.chat._release(thread_id, held)
    assert b.listed() == []


def test_with_no_chat_to_tell_it_in_it_is_kept_until_there_is_one(b):
    b.book.load(b.nid, b.skill["id"], AUTHOR)
    b.svc.skills.turn(b.skill["id"], False)
    b.card_ideas()
    list(chat_history(b.svc, b.nid, b.page))
    b.model.lines = [ai_message("好")]
    list(chat_send(b.svc, b.nid, b.page, "在吗"))
    assert any(x.get("event") == "skill_off" for x in chat_history(b.svc, b.nid, b.page)["messages"])


# ---- 接口、聊天的地方 ----


def test_he_can_add_one_on_the_page(b):
    assert [x["use"] for x in b.call("POST", "/skills", {"skill_id": b.skill["id"]})["skills"]] == ["全程"]
    b.svc.skills.turn(b.skill["id"], False)
    b.call("POST", "/skills", {"skill_id": b.skill["id"]}, status=400)


def test_the_room_it_takes_in_chat_is_counted(b):
    b.say("在吗")
    before = chat_history(b.svc, b.nid, b.page)["used_tokens"]
    made = install(b.svc, "长篇", body="长" * 3000)
    b.book.load(b.nid, made["id"], AUTHOR)
    assert chat_history(b.svc, b.nid, b.page)["used_tokens"] > before + 1000


# ---- 推演、卷纲、展开梗概 ----


def test_working_out_a_story_and_a_volume_has_it_at_every_step(tale):
    t = tale()
    made = install(t.svc)
    t.svc.book_skills.load(t.nid, made["id"], AUTHOR)
    volume = builders.volume(t.root, t.nid, "头一卷")
    volume_plan.write_missing(t.svc, t.nid, volume)
    t.push()
    t.wait(stages.expand(t.svc, t.nid, builders.card(t.root, t.nid), premise="他过了江"))
    asked = {}
    for role, _, text in t.teller.told:
        asked.setdefault(role, []).append(WHOLE in text)
    assert {"volume_fill", "deduce_think", "deduce_result", "review_route", "stage_expand"} <= asked.keys()
    assert {role: set(x) for role, x in asked.items()} == {role: {role in roles.CARRY} for role in asked}


# ---- 哪些带哪些不带 ----


def test_every_prompt_is_listed_once_as_carrying_or_not():
    listed = [*roles.CARRY, *roles.PLAIN, *roles.PARTS]
    assert sorted(listed) == sorted(x.stem for x in PROMPTS_DIR.glob("*.md"))
    assert all(roles.PLAIN.values())
    assert {use for uses in roles.CARRY.values() for use in uses} <= set(roles.USES)


def test_asking_without_it_where_it_belongs_breaks_at_once():
    model = FakeChat(responses=["好"] * 9)
    for role in roles.CARRY:
        with pytest.raises(RuntimeError, match="要带上这本书的 Skill"):
            client.ask(model, role, "写", str)
        with pytest.raises(RuntimeError, match="要带上这本书的 Skill"):
            list(client.stream_text(model, [], tags=[], role=role))
    with pytest.raises(RuntimeError, match="不带 Skill"):
        client.ask(model, "chat_title", "写", str, offer=NoSkills())
    with pytest.raises(RuntimeError, match="没有列在"):
        client.ask(model, "book_style", "写", str)
    assert model.calls == []
