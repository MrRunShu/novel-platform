"""格子账：一句话拆段、下一步问什么、停和接着、整理「不要」。模型一律是假的，通过 asking 对外的函数测。"""

import json

import builders
import pytest
from conftest import FakeChat

from novel_platform import asking
from novel_platform.asking import Option, Slot
from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.planning.tidy_no import tidy_no
from novel_platform.storage import author_notes, changes, forms, novels, shelf, turns
from novel_platform.storage.models import AuthorNote

START = Slot("start", "这一卷开头出了什么事？", "先不管全貌：第一个撞上来的麻烦是什么？")
END = Slot("end", "卷末看到什么，就知道了结了？", "最后一幕里，谁做成了什么？")
WATCH = Slot("watch", "读者一路盼着看什么在变？", "读者每章最想知道哪件事的进展？")
ABC = [Option("去找没来娶她的人"), Option("回她淹死的地方"), Option("去报仇")]


def parts(*items):
    return json.dumps({"parts": list(items)}, ensure_ascii=False)


def part(kind, words, **more):
    return {"kind": kind, "words": words, "sure": True, **more}


class Talk:
    """一本书、一张表单，和依次给出 replies 的假模型。"""

    def __init__(self, root, *slots, **form):
        self.root, self.nid = root, builders.book(root)
        with self.session() as s:
            self.turn = asking.open_form(s, "卷的胚胎", "想清楚一卷讲什么", list(slots), **form)
        self.model = FakeChat(responses=[""])

    def session(self):
        return novels.session(self.root, self.nid)

    def say(self, text, *items, replies=None):
        replies = replies or [parts(*items)]
        self.model = FakeChat(responses=replies)
        self.turn = asking.said(self.root, self.nid, self.turn["form_id"], text, self.model)
        return self.turn

    def offer(self, **options):
        with self.session() as s:
            self.turn = asking.offer(s, self.turn["form_id"], options)
        return self.turn

    def answer(self, **reply):
        with self.session() as s:
            self.turn = asking.answer(s, self.turn["form_id"], self.turn["question"]["ask_id"], **reply)
        return self.turn

    def slot(self, key):
        return next(x for x in self.turn["slots"] if x["key"] == key)

    def notes(self, kind):
        with self.session() as s:
            return [(n.words, n.state) for n in author_notes.alive(s, kind)]


# ---- 一句话拆段 ----


def test_one_sentence_fills_two_slots_and_keeps_the_no(tmp_path):
    """B31"""
    talk = Talk(tmp_path, START, END, WATCH)
    turn = talk.say(
        "新娘上了船，卷末发现那人早死了，别搞恐怖片",
        part("answer", "新娘上了船", slot="start", value="一个新娘上了船"),
        part("answer", "卷末发现那人早死了", slot="end", value="她要找的人早死了"),
        part("no", "别搞恐怖片", for_book=True),
    )
    assert (talk.slot("start")["value"], talk.slot("start")["words"]) == ("一个新娘上了船", "新娘上了船")
    assert (talk.slot("end")["value"], talk.slot("end")["by"]) == ("她要找的人早死了", "author")
    assert talk.notes("no") == [("别搞恐怖片", "on")]
    assert (turn["move"], turn["question"]["slot"]) == ("ask", "watch")


def test_each_kind_lands_in_its_own_place(tmp_path):
    talk = Talk(tmp_path, START, END)
    text = "沈知秋早点出场。人活着要被记住。车队要分三六九等。太水了。鱼鹰怎么训？今天甲方真烦人"
    turn = talk.say(
        text,
        part("idea", "沈知秋早点出场"),
        part("theme", "人活着要被记住"),
        part("want", "车队要分三六九等"),
        part("no", "太水了"),
        part("ask", "鱼鹰怎么训？"),
        part("off", "今天甲方真烦人"),
    )
    assert talk.notes("keep") == [("沈知秋早点出场", "on")]  # 和书无关的不存
    assert talk.notes("theme") == [("人活着要被记住", "on")]
    assert talk.notes("want") == [("车队要分三六九等", "on")]
    assert talk.notes("no") == [("太水了", "raw")]
    assert turn["heard"]["asks"] == ["鱼鹰怎么训"]


def test_what_is_not_certain_is_kept_not_filled(tmp_path):
    talk = Talk(tmp_path, START)
    talk.say("也许是新娘", {**part("answer", "也许是新娘", slot="start"), "sure": False})
    assert talk.slot("start")["by"] == ""
    assert talk.notes("keep") == [("也许是新娘", "on")]


@pytest.mark.parametrize("wrong", [{"slot": START.title}, {"choice": "o9"}])
def test_a_slot_or_option_that_does_not_exist_is_asked_again_once(tmp_path, wrong):
    good = part("answer", "新娘上了船", slot="start")
    talk = Talk(tmp_path, START, END)
    talk.say("新娘上了船", replies=[parts({**good, **wrong}), parts(good)])
    assert talk.slot("start")["by"] == "author"
    again = Talk(tmp_path, START, END)
    again.say("新娘上了船", replies=[parts({**good, **wrong})] * 2)
    assert again.slot("start")["by"] == ""
    assert again.notes("keep") == [("新娘上了船", "on")]


@pytest.mark.parametrize(
    ("text", "quoted", "stored"),
    [
        ("新娘上了船,走了", "新娘上了船，走了", "新娘上了船,走了"),
        ("“新娘”上船", '"新娘"上船', "新娘”上船"),
        ("新娘 上了船", "新娘上了船", "新娘 上了船"),
        ("新娘上了船", "新娘上了船。", "新娘上了船"),
    ],
)
def test_punctuation_and_blanks_do_not_matter_when_quoting(tmp_path, text, quoted, stored):
    talk = Talk(tmp_path, START)
    talk.say(text, part("answer", quoted, slot="start", value="新娘", choice=None))
    assert talk.slot("start")["words"] == stored
    assert len(talk.model.calls) == 1


def test_one_bad_part_does_not_spoil_the_others(tmp_path):
    talk = Talk(tmp_path, START, END)
    reply = parts(part("answer", "新娘上了船", slot="start"), part("no", "不想要吓人的", for_book=True))
    talk.say("新娘上了船，不要恐怖片", replies=[reply, reply])
    assert talk.slot("start")["by"] == "author"
    assert talk.notes("keep") == [("不要恐怖片", "on")]


def test_what_no_part_covers_is_kept_once(tmp_path):
    talk = Talk(tmp_path, START, END)
    talk.say("新娘上了船，还有，小满欠着周砚的钱。要早死", part("answer", "新娘上了船", slot="start"))
    assert talk.notes("keep") == [("小满欠着周砚的钱。要早死", "on")]
    talk.say("卷末沉船。卷末沉船", part("answer", "卷末沉船", slot="end"))
    assert len(talk.notes("keep")) == 1
    talk.say("开头是下雨吧，后来新娘欠了周砚的钱", part("off", "下雨"), part("off", "新娘"))
    assert talk.notes("keep")[1:] == [("后来新娘欠了周砚的钱", "on")]  # 小句里漏了要紧的，整个小句留着


def test_invented_words_are_sent_back_once(tmp_path):
    talk = Talk(tmp_path, START)
    bad, good = part("answer", "新娘登船", slot="start"), part("answer", "新娘上了船", slot="start")
    talk.say("新娘上了船", replies=[parts(bad), parts(good)])
    assert talk.slot("start")["value"] == "新娘上了船"


def test_unreadable_sentence_is_kept_and_the_question_stands(tmp_path):
    talk = Talk(tmp_path, START)
    before = talk.turn["question"]
    turn = talk.say("新娘上了船", replies=["不是 JSON"] * 2)
    assert talk.notes("keep") == [("新娘上了船", "on")]
    assert (turn["move"], turn["question"]) == ("wait", before)


def test_only_an_explicit_change_replaces_what_the_author_said(tmp_path):
    talk = Talk(tmp_path, START, END)
    talk.say("新娘上了船", part("answer", "新娘上了船", slot="start"))
    talk.say("那个新娘挺吓人", part("answer", "那个新娘挺吓人", slot="start"))
    assert talk.slot("start")["value"] == "新娘上了船"
    talk.say("开头改成沉船", part("change", "开头改成沉船", slot="start", value="沉船"))
    assert talk.slot("start")["value"] == "沉船"
    with talk.session() as s:
        assert author_notes.replaced(s) == ["新娘上了船"]  # 记着，可是不再当成他的主意
        assert "新娘上了船" not in [x for _, x in author_notes.told(s, author_notes.KEEP)]


# ---- 下一步 ----


def test_wandering_never_counts_as_being_asked(tmp_path):
    """B16 前半：聊别的、反问、没听懂都接住，问题就摆在那里；聊多久都不换个问法催，也不替他填。"""
    talk = Talk(tmp_path, START)
    before = talk.turn["question"]
    for n, kind in enumerate(["idea", "off", "ask", "want", "theme", "no"] * 3):
        turn = talk.say(f"别的事情{n}", part(kind, f"别的事情{n}"))
        assert (turn["move"], turn["question"]) == ("wait", before)
    assert talk.slot("start")["by"] == ""
    assert "这一轮不催" in asking.brief(turn) and "正题" not in asking.brief(turn)


def test_when_he_says_he_never_let_ai_decide_it_is_emptied_and_only_asked_from_then_on(tmp_path):
    talk = Talk(tmp_path, START, END)
    talk.say("随便"), talk.offer(start=ABC), talk.say("随便")
    assert talk.slot("start")["by"] == "ai"
    turn = talk.say("我没说要定这个啊，先放着", part("his", "我没说要定这个啊，先放着"))  # 没写是哪一格，就是 AI 刚定的
    assert talk.slot("start")["by"] == "" and talk.notes("keep") == []
    assert (turn["move"], turn["question"]["slot"], len(turn["question"]["options"])) == ("ask", "start", 3)
    assert "已经清空" in asking.brief(turn)
    for n in range(4):
        talk.say(f"和新娘有关{n}", part("answer", f"和新娘有关{n}", slot="start", enough=False))
        talk.offer(start=[Option(f"候选{n}")])
    assert (talk.turn["move"], talk.slot("start")["by"]) == ("ask", "")
    talk.say("后面都你来")  # 他改口了才算
    assert talk.slot("start")["by"] == "ai"


def test_disliking_what_ai_filled_in_an_earlier_form_asks_it_again(tmp_path):
    talk = Talk(tmp_path, START)
    talk.say("随便"), talk.offer(start=ABC), talk.say("随便")
    first = talk.turn["form_id"]
    with talk.session() as s:
        later = asking.open_form(s, "主角", "写主角", [END])["form_id"]
    model = FakeChat(responses=[parts(part("his", "别替我定开头", slot="start"))])
    turn = asking.said(tmp_path, talk.nid, later, "别替我定开头", model, earlier=[first])
    [revised] = turn["heard"]["revised"]
    assert (revised["kind"], revised["title"]) == ("his", START.title) and turn["heard"]["notes"] == []
    with talk.session() as s:
        asking.reopen(s, first, "start", refused=False)
        now = asking.look(s, first)
    assert now["slots"][0]["by"] == "" and now["question"]["slot"] == "start"


def test_whatever_twice_ends_with_an_ai_answer(tmp_path):
    """头一次说随便就给选项，看着选项还说随便就由 AI 填：不换个问法再问一遍。整句「随便」不调模型。"""
    talk = Talk(tmp_path, START, END)
    turn = talk.say("随便吧。")
    assert turn["heard"]["left"] == ["start"]
    assert (turn["move"], [n["key"] for n in turn["need"]]) == ("suggest", ["start"])
    turn = talk.offer(start=ABC)
    assert (turn["move"], len(turn["question"]["options"])) == ("ask", 3)
    turn = talk.say("都行")
    assert (talk.slot("start")["value"], talk.slot("start")["by"]) == (ABC[0].text, "ai")
    assert turn["heard"]["by_ai"] == ["start"]
    assert turn["question"]["slot"] == "end"
    assert "AI 写的" in asking.brief(turn)
    assert talk.model.calls == []


def test_refused_options_never_come_back(tmp_path):
    talk = Talk(tmp_path, START)
    talk.say("随便"), talk.offer(start=ABC)
    turn = talk.say("都不要")
    assert turn["need"][0]["refused"] == [o.text for o in ABC]
    talk.offer(start=[ABC[0], Option("去参加自己的葬礼")])
    assert [o["text"] for o in talk.turn["question"]["options"]] == ["去参加自己的葬礼"]
    assert talk.slot("start")["by"] == "", "新想的他还没看过，不替他定"


def test_halves_are_handed_over_to_be_completed_by_ai(tmp_path):
    talk = Talk(tmp_path, START)
    turn = talk.say("和新娘有关", part("answer", "和新娘有关", slot="start", enough=False))
    assert (turn["move"], turn["need"][0]["halves"]) == ("suggest", ["和新娘有关"])
    assert talk.offer(start=ABC)["question"]["title"] == START.again
    turn = talk.say("和河有关", part("answer", "和河有关", slot="start", enough=False))
    assert turn["need"][0]["halves"] == ["和新娘有关", "和河有关"]
    options = talk.offer(start=[Option("河神要娶新娘")])["question"]["options"]
    assert options[0]["text"] == "河神要娶新娘"  # 补上了半句的排前面
    talk.say("随便")
    assert (talk.slot("start")["value"], talk.slot("start")["by"]) == ("河神要娶新娘", "ai")
    assert talk.notes("keep") == [("和新娘有关", "on"), ("和河有关", "on")]


def test_halves_restart_the_count_only_once(tmp_path):
    talk = Talk(tmp_path, START)
    for n in range(3):
        talk.say(f"和新娘有关{n}", part("answer", f"和新娘有关{n}", slot="start", enough=False))
        talk.offer(start=[Option(f"候选{n}")])
    assert (talk.turn["move"], talk.slot("start")["value"]) == ("done", "候选2")


def test_a_half_does_not_replace_what_ai_filled(tmp_path):
    talk = Talk(tmp_path, START, END)
    talk.say("随便"), talk.say("随便"), talk.offer(start=ABC), talk.say("随便")
    talk.say("得有新娘吧", part("answer", "得有新娘", slot="start", enough=False))
    assert (talk.slot("start")["value"], talk.slot("start")["by"]) == (ABC[0].text, "ai")
    assert talk.notes("keep") == [("得有新娘", "on")]


def test_disliking_a_filled_slot_clears_it_and_asks_for_new_options(tmp_path):
    talk = Talk(tmp_path, START, END)
    talk.say("随便"), talk.say("随便"), talk.offer(start=ABC), talk.say("随便")
    empty = part("change", "开头那个不好", slot="start")
    dislike = part("reject", "开头那个不好", slot="start")
    turn = talk.say("开头那个不好", replies=[parts(empty), parts(dislike)])  # 没说改成什么的 change 打回去
    assert talk.slot("start")["by"] == ""
    assert (turn["move"], turn["need"][0]["key"], turn["need"][0]["refused"]) == (
        "suggest",
        "start",
        [o.text for o in ABC],
    )
    talk.offer(start=[Option("沉船")])
    assert (talk.turn["move"], talk.turn["question"]["slot"]) == ("ask", "start")


def test_asking_back_about_the_options_decides_nothing(tmp_path):
    base = Slot("base", "想写哪种世界？", "先挑一个打底？", options=(Option("末日公路"), Option("领主流")))
    talk = Talk(tmp_path, base, START)
    before = talk.turn["question"]
    for text in ("这俩有什么区别？", "领主流要管城吗？", "末日公路累不累？"):
        turn = talk.say(text, part("ask", text))
        assert (turn["move"], turn["question"]) == ("wait", before)
    assert talk.slot("base")["by"] == ""
    assert "不要替他选" in asking.brief(turn)


def test_with_nothing_new_to_offer_the_old_ones_come_back_instead_of_getting_stuck(tmp_path):
    talk = Talk(tmp_path, START)
    talk.say("随便"), talk.offer(start=ABC), talk.say("都不要")
    turn = talk.offer(start=ABC)
    assert (turn["move"], len(turn["question"]["options"]), talk.slot("start")["by"]) == ("ask", 3, "")


def test_what_he_said_before_fills_the_form_without_asking(tmp_path):
    talk = Talk(tmp_path, START, END)
    good = part("answer", "新娘上了船", slot="start", value="新娘上了船")
    model = FakeChat(responses=[parts(good, part("idea", "要有鱼鹰"))])
    turn = asking.recall(tmp_path, talk.nid, talk.turn["form_id"], "新娘上了船，要有鱼鹰", model)
    assert (turn["slots"][0]["by"], turn["question"]["slot"]) == ("author", "end")
    assert talk.notes("keep") == [], "以前就记过了，不记第二遍"


def test_he_can_change_an_answer_in_an_earlier_form(tmp_path):
    first = Talk(tmp_path, START)
    first.say("新娘上了船", part("answer", "新娘上了船", slot="start"))
    with first.session() as s:
        now = asking.open_form(s, "后一张", "别的事", [END])
    change = parts(part("change", "开头改成新郎上船", slot="start", value="新郎上了船"))
    text = "开头改成新郎上船"
    earlier = [first.turn["form_id"]]
    turn = asking.said(tmp_path, first.nid, now["form_id"], text, FakeChat(responses=[change]), earlier=earlier)
    told = {"kind": "change", "slot": "start", "title": START.title, "value": "新郎上了船", "words": text, "choice": ""}
    assert turn["heard"]["revised"] == [told]
    assert (turn["question"]["slot"], turn["heard"]["notes"]) == ("end", [])
    with first.session() as s:
        asking.change(s, earlier[0], "start", value="新郎上了船", words=text)
        assert asking.look(s, earlier[0])["slots"][0]["value"] == "新郎上了船"


def test_offer_takes_what_is_given_and_keeps_asking_for_the_rest(tmp_path):
    talk = Talk(tmp_path, START, END, WATCH)
    talk.say("随便"), talk.say("随便")
    assert [n["key"] for n in talk.say("后面都你来")["need"]] == ["start", "end", "watch"]
    turn = talk.offer(start=ABC)  # 想的时候还只要这一格
    assert (talk.slot("start")["by"], [n["key"] for n in turn["need"]]) == ("ai", ["end", "watch"])
    with pytest.raises(InvalidInput):
        talk.offer(end=[])


def test_whatever_typed_on_the_card_is_not_an_answer(tmp_path):
    talk = Talk(tmp_path, START)
    turn = talk.answer(text="随便你")
    assert (turn["move"], talk.slot("start")["by"]) == ("suggest", "")


def test_reader_sees_effects_and_no_stale_question(tmp_path):
    talk = Talk(tmp_path, Slot("base", "哪种世界？", "挑哪个？", options=(Option("末日公路", "缺水缺油"),)), START)
    talk.say("嗯嗯嗯", part("off", "嗯嗯嗯"))
    assert "末日公路，缺水缺油" in talk.model.calls[0][1]
    talk.say("都不要")
    talk.say("嗯嗯嗯", part("off", "嗯嗯嗯"))
    assert "没有。正在给 base 准备选项" in talk.model.calls[0][1]


def test_complaints_are_acknowledged_without_repeating_them(tmp_path):
    talk = Talk(tmp_path, START)
    text = asking.brief(talk.say("真垃圾", part("no", "真垃圾")))
    assert "不要把他的话再说一遍" in text
    assert "接住他说的：「真垃圾」" not in text


def test_ready_options_are_shown_at_once_and_picked_by_click(tmp_path):
    talk = Talk(
        tmp_path,
        Slot("base", "想写哪种世界？", "先挑一个打底？", options=(Option("末日公路", id="road"), Option("领主流"))),
        START,
    )
    old = talk.turn["question"]["ask_id"]
    talk.answer(option="road")
    assert (talk.slot("base")["choice"], talk.slot("base")["by"]) == ("road", "picked")
    assert talk.notes("keep") == []  # 现成的模板没选，不算他的想法
    with talk.session() as s, pytest.raises(InvalidInput, match="已经答过了"):
        asking.answer(s, talk.turn["form_id"], old, option="road")


def test_options_thought_up_for_him_are_kept_when_not_picked(tmp_path):
    talk = Talk(tmp_path, START)
    talk.say("随便"), talk.say("随便"), talk.offer(start=ABC)
    talk.answer(option="o2")
    assert talk.notes("keep") == [(ABC[0].text, "on"), (ABC[2].text, "on")]


def test_hand_over_the_rest_leaves_the_authors_answers_alone(tmp_path):
    talk = Talk(tmp_path, START, END, WATCH)
    talk.say("新娘上了船", part("answer", "新娘上了船", slot="start"))
    turn = talk.say("后面都你来吧")
    assert [n["key"] for n in turn["need"]] == ["end", "watch"]  # 一次要齐
    talk.offer(end=ABC, watch=ABC)
    assert [x["by"] for x in talk.turn["slots"]] == ["author", "ai", "ai"]


def test_flood_of_ideas_is_listened_to(tmp_path):
    talk = Talk(tmp_path, START)
    turn = talk.say("想法甲甲，想法乙乙，想法丙丙", *(part("idea", f"想法{c}{c}") for c in "甲乙丙"))
    assert (turn["move"], turn["question"]["title"]) == ("listen", START.title)
    assert talk.say("想法丁丁", part("idea", "想法丁丁"))["move"] == "wait"


def test_other_work_leaves_the_question_standing(tmp_path):
    talk = Talk(tmp_path, START)
    before = talk.turn["question"]
    turn = talk.say("把公会那条改个名", part("work", "把公会那条改个名"))
    assert (turn["move"], turn["question"], turn["heard"]["works"]) == ("wait", before, ["把公会那条改个名"])


def test_key_mode_asks_only_key_slots_and_quiet_is_never_asked(tmp_path):
    tone = Slot("tone", "基调", how="quiet", options=(Option("轻松"),))
    end = Slot("end", END.title, END.again, how="key")
    talk = Talk(tmp_path, tone, START, end, mode="key")
    assert talk.slot("tone")["by"] == "ai"
    assert [n["key"] for n in talk.turn["need"]] == ["start"]
    assert talk.offer(start=ABC)["question"]["slot"] == "end"


# ---- 只问一次的 ----


def test_a_once_question_is_never_chased_or_filled(tmp_path):
    talk = Talk(tmp_path, Slot("way", "他往哪边走？", how="once", options=(Option("下游"), Option("回镇上"))))
    before = talk.turn["question"]
    for n in range(6):
        turn = talk.say(f"闲聊闲聊{n}", part("idea", f"闲聊闲聊{n}"))
        assert (turn["move"], turn["question"]) == ("wait", before)
    assert talk.slot("way")["by"] == ""
    talk.say("你来吧")
    assert (talk.turn["move"], talk.slot("way")["value"], talk.slot("way")["by"]) == ("done", "下游", "ai")


def test_a_once_question_with_new_options_still_waits(tmp_path):
    talk = Talk(tmp_path, Slot("way", "他往哪边走？", how="once", options=(Option("下游"), Option("回镇上"))))
    assert talk.say("都不要")["move"] == "suggest"
    assert talk.offer(way=[Option("上岸")])["question"]["title"] == "他往哪边走？"  # 没写第二种问法也不能空着
    talk.say("闲聊闲聊", part("idea", "闲聊闲聊"))
    assert (talk.turn["move"], talk.slot("way")["by"]) == ("wait", "")


# ---- 停、接着、退回 ----


def test_stop_and_go_on_with_the_same_question(tmp_path):
    talk = Talk(tmp_path, START, END)
    before = talk.turn["question"]
    with talk.session() as s:
        asking.adjust(s, talk.turn["form_id"], paused=True)
    with pytest.raises(InvalidInput):
        talk.say("新娘上了船")
    with talk.session() as s:
        assert [t.paused for t in forms.unfinished(s)] == [True]
        turn = asking.adjust(s, talk.turn["form_id"], paused=False)
    assert (turn["move"], turn["question"]) == ("wait", before)


def test_switching_to_auto_hands_over_the_question_on_the_table(tmp_path):
    talk = Talk(tmp_path, START, END)
    with talk.session() as s:
        turn = asking.adjust(s, talk.turn["form_id"], mode="auto")
    assert (turn["move"], [n["key"] for n in turn["need"]]) == ("suggest", ["start", "end"])


def test_a_form_goes_with_its_card_and_comes_back_with_it(tmp_path):
    talk = Talk(tmp_path, START)
    volume = builders.volume(tmp_path, talk.nid)
    card = builders.card(tmp_path, talk.nid, volume)
    with talk.session() as s:
        for scope in (f"card:{card}", f"volume:{volume}"):
            asking.open_form(s, "推演", "等作者选", [END], scope=scope)

    def scopes():
        with talk.session() as s:
            return [t.scope for t in forms.unfinished(s)]

    with changes.recording(tmp_path, talk.nid, who="user") as change:
        shelf.delete_card(tmp_path, talk.nid, card)
    assert scopes() == ["book", f"volume:{volume}"]
    assert changes.undo(tmp_path, talk.nid, change.id)["done"]
    assert scopes() == ["book", f"card:{card}", f"volume:{volume}"]
    shelf.delete_volume(tmp_path, talk.nid, volume)
    assert scopes() == ["book"]


def test_a_form_whose_card_is_gone_is_not_waiting(tmp_path):
    talk = Talk(tmp_path, START, scope="card:gone")
    with talk.session() as s:
        assert forms.unfinished(s) == []


def test_a_click_while_the_model_reads_is_not_overwritten(tmp_path):
    talk = Talk(tmp_path, START, END)

    class SlowChat(FakeChat):
        def _call(self, *args, **kwargs):
            talk.answer(text="沉船")
            return super()._call(*args, **kwargs)

    reply = parts(part("leave", "这个你拿主意好了"))
    turn = asking.said(tmp_path, talk.nid, talk.turn["form_id"], "这个你拿主意好了", SlowChat(responses=[reply]))
    assert turn["slots"][0]["value"] == "沉船"
    assert (turn["move"], turn["question"]["title"]) == ("wait", END.title)


def test_same_thing_is_not_asked_twice_at_once(tmp_path):
    talk = Talk(tmp_path, START)
    with talk.session() as s, pytest.raises(InvalidInput):
        asking.open_form(s, "卷的胚胎", "想清楚一卷讲什么", [START])
    talk.say("新娘上了船", part("answer", "新娘上了船", slot="start"))
    with talk.session() as s:
        assert forms.unfinished(s) == []
        asking.open_form(s, "卷的胚胎", "想清楚一卷讲什么", [START])


def test_second_phrasing_must_differ(tmp_path):
    with pytest.raises(InvalidInput, match="第二种问法"):
        Talk(tmp_path, Slot("start", "出了什么事？", "出了什么事？"))


def test_rewinding_a_sentence_takes_the_answer_back(tmp_path):
    talk = Talk(tmp_path, START, END)
    before = talk.turn["question"]
    with turns.during("s1", "t1"):
        talk.say("新娘上了船，要有鱼鹰", part("answer", "新娘上了船", slot="start"), part("idea", "要有鱼鹰"))
    assert turns.rewind(tmp_path, talk.nid, ["t1"]) == []
    with talk.session() as s:
        turn = asking.look(s, talk.turn["form_id"])
    assert (turn["question"], turn["slots"][0]["by"]) == (before, "")
    assert talk.notes("keep") == []


# ---- 整理「不要」 ----

RULE = {
    "same": [],
    "where": "想起妹妹",
    "rule": "每章至少推进一件事，同一段心理不写第二遍",
    "why": "他读着觉得没东西发生",
    "edge": "过渡的短段落不算",
}
AGAIN = {**RULE, "same": ["n1"], "rule": "每一章都要有一件事推进，心理只写一遍"}


def complain(root, nid, words, *replies, passage="他又想起妹妹。", state="raw", **more):
    with novels.session(root, nid) as s:
        note = author_notes.add(s, "no", words, state=state)
    model = FakeChat(responses=[json.dumps(r, ensure_ascii=False) for r in replies] or [""])
    return tidy_no(root, nid, note.id, model, passage, session_id="s1", turn_id="t9", **more), model


def nos(root, nid):
    with novels.session(root, nid) as s:
        return [(n.rule or n.words, n.state) for n in author_notes.alive(s, "no")]


def test_the_first_complaint_already_becomes_a_rule(tmp_path):
    nid = builders.book(tmp_path)
    result, _ = complain(tmp_path, nid, "太水了", RULE)
    assert (result["rule"], result["why"], result["edge"]) == (RULE["rule"], RULE["why"], RULE["edge"])
    assert nos(tmp_path, nid) == [(RULE["rule"], "on")]


def test_the_same_complaint_again_is_merged_into_one_rule(tmp_path):
    nid = builders.book(tmp_path)
    complain(tmp_path, nid, "太水了", RULE)
    complain(tmp_path, nid, "怎么又这么水", AGAIN)
    assert nos(tmp_path, nid) == [(AGAIN["rule"], "on")]
    with novels.session(tmp_path, nid) as s:
        assert s.query(AuthorNote).count() == 2  # 头一次的原话还在


def test_a_different_complaint_is_a_rule_of_its_own(tmp_path):
    nid = builders.book(tmp_path)
    complain(tmp_path, nid, "太水了", RULE)
    complain(tmp_path, nid, "女主好烦", {**RULE, "rule": "女主每次开口都要带来新消息"})
    assert [rule for rule, _ in nos(tmp_path, nid)] == [RULE["rule"], "女主每次开口都要带来新消息"]


def test_when_nobody_can_tell_what_bothered_him_he_is_asked(tmp_path):
    nid = builders.book(tmp_path)
    result, _ = complain(tmp_path, nid, "太水了", {"question": "是心思反复写，还是没推进事？"}, passage="")
    assert result["question"] == "是心思反复写，还是没推进事？" and "rule" not in result
    assert nos(tmp_path, nid) == [("太水了", "raw")], "还没问清，先不当规则用"
    clear = {**RULE, "where": "心思反复写", "same": ["n1"]}  # 他说清了，是新的一条，和上一条合成一条
    result, _ = complain(tmp_path, nid, "心思反复写", clear, passage="")
    assert result["rule"] == RULE["rule"] and nos(tmp_path, nid) == [(RULE["rule"], "on")]


def test_a_concrete_no_stands_as_he_said_it(tmp_path):
    nid = builders.book(tmp_path)
    first, model = complain(tmp_path, nid, "不要恐怖片", state="on")
    assert (first, model.calls) == (None, [])
    second, _ = complain(tmp_path, nid, "不要后宫", {"same": []}, state="on")
    assert second is None
    assert nos(tmp_path, nid) == [("不要恐怖片", "on"), ("不要后宫", "on")]


@pytest.mark.parametrize(
    "flaw", [{"rule": "不要犯傻"}, {"rule": "长" * 81}, {"why": ""}, {"edge": ""}, {"where": "编的"}, {"same": ["n9"]}]
)
def test_a_rule_nobody_can_check_is_refused(tmp_path, flaw):
    nid = builders.book(tmp_path)
    with pytest.raises(AgentOutputError):
        complain(tmp_path, nid, "太水了", {**RULE, **flaw}, {**RULE, **flaw})
    assert nos(tmp_path, nid) == [("太水了", "raw")]


def test_a_rule_made_in_the_background_goes_back_with_the_sentence(tmp_path):
    talk = Talk(tmp_path, START)
    complain(tmp_path, talk.nid, "太水了", RULE)
    with turns.during("s1", "t1"):
        turn = talk.say("怎么又这么水", part("no", "怎么又这么水"))
    model = FakeChat(responses=[json.dumps({**AGAIN, "where": "又这么水"}, ensure_ascii=False)])
    note_id = turn["heard"]["notes"][0]["id"]
    assert tidy_no(tmp_path, talk.nid, note_id, model, session_id="s1", turn_id="t1")
    assert turns.rewind(tmp_path, talk.nid, ["t1"]) == []
    assert nos(tmp_path, talk.nid) == [(RULE["rule"], "on")]
    assert tidy_no(tmp_path, talk.nid, note_id, model, session_id="s1", turn_id="t1") is None  # 晚到的结果写不进来
