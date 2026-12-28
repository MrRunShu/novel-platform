"""一章一章写的边角：阶段的结尾怎么定、怎么补上，删章、空章、没记上的章，作者嘴上选定，材料的上限。模型一律是假的。"""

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
from test_outline import CLEAN, LAST, THREE, Desk, idea, ideas_reply, stage_reply
from test_story_loop import Loop
from test_write_by_chapter import NOTES, SONG, TEXT, WANT, Book

from novel_platform import outline
from novel_platform.errors import InvalidInput
from novel_platform.llm.models import Task
from novel_platform.outline import material
from novel_platform.planning.world_text import world
from novel_platform.storage import (
    changes,
    chapterstore,
    deduction,
    drafts,
    ids,
    route,
    seeds,
    timeline,
)
from novel_platform.storage.models import Chapter, Character, Seed, Stage


@pytest.fixture
def d(tmp_path, monkeypatch):
    return Desk(tmp_path, monkeypatch)


@pytest.fixture
def b(tmp_path):
    return Book(tmp_path)


@pytest.fixture
def loop(tmp_path):
    return Loop(tmp_path)


# ---- 阶段的结尾 ----


def test_the_planned_ending_is_replaced_by_what_was_written(d):
    d.model.sides["stage_card"] = stage_reply(结尾="货到了", **LAST)
    body = d.ask("stage")
    assert (body["ending"], body["last_ending"], body["last_outcome"]) == ("货到了", "", "")  # 头一张没有上一段
    d.settle()
    [first] = d.read().stages
    assert (first["ending"], first["outcome"]) == ("货到了", "")
    d.do(route.edit_stage, first["id"], {"ended": True}, route.USER)

    d.model.sides["stage_card"] = stage_reply(名字="上岸", **LAST)
    body = d.ask("stage")
    assert "打算怎么收尾：货到了" in d.model.asked("stage_card")[-1]
    assert (body["last_ending"], body["last_outcome"]) == ("货进了水", "没办成，而且更糟")
    with pytest.raises(InvalidInput, match="目标的结果"):
        d.settle(last_outcome="还行")
    d.settle(last_ending="货沉了一半")
    first, second = d.read().stages
    assert (first["ending"], first["outcome"]) == ("货沉了一半", "没办成，而且更糟")
    assert (second["ending"], second["outcome"]) == ("", "")
    d.ask("chapter")
    sent = d.model.asked("chapter_ideas")[-1]
    assert "结尾：货沉了一半\n目标的结果：没办成，而且更糟" in sent and "货到了" not in sent


def test_a_stage_card_without_how_the_last_one_went_is_asked_again(d):
    d.do(route.edit_stage, d.begin(), {"ended": True}, route.USER)
    d.model.sides["stage_card"] = [stage_reply(), stage_reply(**LAST)]
    assert d.ask("stage")["last_ending"] == "货进了水"
    assert "「上一阶段的结尾」没有写" in d.model.asked("stage_card")[-1]


def test_ending_the_card_keeps_how_its_last_stage_went(d):
    d.do(route.edit_stage, d.begin(ending="货到了"), {"ended": True}, route.USER)
    d.model.sides["stage_card"] = stage_reply(**LAST)
    d.ask("stage")
    done = d.settle(finish=True, last_ending="他把货扔了", last_outcome="没办成，却得了别的")
    [stage] = d.read().stages
    assert (stage["ending"], stage["outcome"]) == ("他把货扔了", "没办成，却得了别的")
    assert changes.undo(d.root, d.nid, done["change_id"]) == CLEAN
    assert d.read().stages[0]["ending"] == "货到了"


# ---- 上一章的变化还没记上 ----


def test_a_chapter_whose_changes_are_not_recorded_comes_before_the_next_one(loop):
    b = loop
    b.begin()
    b.model.sides["chapter_update"] = ["坏的", "坏的", "坏的", update_reply("喝了一夜。")]
    b.write_next()
    assert b.next() == {
        "kind": "answer",
        "label": "去看看",
        "text": "第 1 章的变化还没记上，先处理好再往下",
        "target": f"card:{b.card}",
    }
    for kind in ("chapter", "stage"):
        said = b.call("POST", f"/cards/{b.card}/outline", {"kind": kind}, status=400)["detail"]
        assert said.startswith("第 1 章的变化还没记上") and "重试" in said
    [item] = b.items("update:")
    b.act(item, "yes")
    assert b.items() == [] and b.next()["kind"] == "chapter" and b.draft("chapter")


def _stuck(b) -> dict:
    """写完一章、变化一直没记上，返回待处理里那一件。"""
    b.begin()
    b.model.sides["chapter_update"] = "坏的"
    b.write_next()
    [item] = b.items("update:")
    return item


def test_he_can_go_on_without_recording_and_take_that_back(loop):
    b = loop
    item = _stuck(b)
    b.act(item, "yes")
    assert (item["yes"], item["no"]) == ("重试", "不记了，接着往下") and "后面的章不知道" in item["body"]
    said = b.call("POST", f"/cards/{b.card}/outline", {"kind": "chapter"}, status=400)["detail"]
    assert "不记了，接着往下" in said
    b.act(item, "own", status=400)
    done = b.act(item, "no")
    assert b.items() == [] and b.next()["label"] == "定第 2 章"
    assert b.call("POST", f"/changes/{done['change_id']}/undo", {})["done"]
    assert b.items("update:") == [item] and b.next()["text"].startswith("第 1 章的变化还没记上")
    b.act(item, "no")
    assert b.draft("chapter")


def test_saying_so_in_chat_skips_it_too(loop):
    b = loop
    _stuck(b)
    skip = chat_tools(b.svc, b.nid, f"card:{b.card}", said="算了，不记了，往下写吧")["skip_record"].func
    assert "重抄一次" in skip(words="别管它")[0] and b.items("update:")
    assert "不记了" in skip(words="不记了")[0] and b.items() == []
    assert "没有哪一章的变化没记上" in skip(words="不记了")[0]


def test_a_draft_made_before_a_rewrite_cannot_be_settled_over_a_failed_update(b):
    b.person("船家")
    first = b.written(update=update_reply(**NOTES))
    b.model.sides["chapter_ideas"] = THREE
    b.svc.jobs.wait(outline.draft(b.svc, b.nid, b.card, "chapter")["id"], 20)
    done = b.write(TEXT, "坏的", "坏的", "坏的", mode="rewrite", chapter_id=first)
    assert done.done["error"] and b.events(first) == ["过河"]  # 上一稿记的清掉了，新的没记上：章上标着
    with pytest.raises(InvalidInput, match="第 1 章的变化还没记上"):
        outline.settle(b.svc, b.nid, b.do(drafts.of_card, b.card)["id"], {"picked": [{"n": 1}]})
    b.model.refill(update_reply(**NOTES))
    assert builders.retry_update(b.svc, b.nid, b.card, first)["error"] == ""
    assert b.events(first) == ["过河", "小满唱了一支歌"]


# ---- 空着的章、删章 ----


def test_an_empty_planned_chapter_is_the_one_that_gets_decided(loop):
    b = loop
    b.begin()
    empty = builders.planned_chapter(b.root, b.nid, b.card)
    assert (b.next()["kind"], b.next()["label"]) == ("chapter", "定第 1 章")
    item = b.draft("chapter")
    assert item["draft"]["no"] == 1
    done = b.go(item, {"picked": [{"n": 1, "ends_stage": True}]})
    [chapter] = b.route()["chapters"]
    assert done["chapter_id"] == chapter["id"] == empty
    assert (chapter["status"], chapter["ends_stage"]) == ("done", True)
    chapterstore.add_planned_chapter(b.root, b.nid, b.card, story="他自己写的章纲")
    assert b.next()["kind"] == "write"


def test_deleting_a_chapter_takes_its_points_and_reopens_the_stage_it_ended(b):
    chapter = b.plan("去偷船", {"event": "顺手救了条狗", "aside": True})
    [first, _] = b.points(chapter)
    b.do(seeds.set_on_step, first["id"], ["船底的箱子"], [])
    b.svc.delete_chapter(b.nid, b.card, chapter)
    assert b.read().steps == [] and b.do(lambda s: s.query(Seed).count()) == 0
    last = b.written("去租船", ends_stage=True)
    assert "去偷船" not in b.model.calls[0][1] and b.cells(Stage, b.stage, "ended")
    b.svc.delete_chapter(b.nid, b.card, last)
    assert not b.cells(Stage, b.stage, "ended")
    b.model.sides["chapter_ideas"] = THREE
    assert outline.draft(b.svc, b.nid, b.card, "chapter")


def test_a_point_told_in_another_chapter_too_stays_and_his_own_ending_holds(b):
    first, second = b.written("去租船"), b.written("上岸")
    rent, step = b.points(first)[0]["id"], b.points(second)[0]["id"]
    b.do(route.set_chapters, b.card, {first: [rent, step]})
    b.do(route.end_stage, b.stage, route.USER)
    b.do(lambda s: setattr(s.get(Chapter, second), "ends_stage", True))
    b.svc.delete_chapter(b.nid, b.card, second)
    assert [x["chapter_ids"] for x in b.read().steps] == [[first], [first]] and b.cells(Stage, b.stage, "ended")


# ---- 写完这一章，这个阶段就完了 ----


@pytest.mark.parametrize(
    ("answer", "ends"),
    [
        ({"picked": [{"n": 1}]}, True),
        ({"picked": [{"n": 1, "ends_stage": False}]}, False),
        ({"picked": [{"n": 2, "ends_stage": True}]}, True),
        ({"own": "他自己划船"}, False),
        ({"own": "他自己划船", "own_ends_stage": True}, True),
    ],
    ids=str,
)
def test_he_says_whether_the_stage_ends_with_this_chapter(d, answer, ends):
    d.begin()
    d.model.sides["chapter_ideas"] = ideas_reply(idea("甲", 阶段完了=True), "乙", "丙")
    d.ask("chapter")
    d.settle_all(**answer)
    assert d.read().chapters[0]["ends_stage"] is ends


@pytest.mark.parametrize(("said", "ends"), [({}, True), ({"ends_stage": False}, False), ({"ends_stage": True}, True)])
def test_he_says_it_on_the_turning_point_too(d, said, ends):
    d.begin(turns=[{"text": "货是假的"}])
    d.model.sides["chapter_ideas"] = ideas_reply(idea("甲", 阶段完了=True), "乙", "丙")
    d.ask("chapter")
    d.finish(d.settle(turn=True, picked=[{"n": 1}])["job"])
    d.settle_all(pick={"n": 1}, **said)
    assert d.read().chapters[0]["ends_stage"] is ends


# ---- 转折点是哪一个 ----


def test_the_turning_point_settled_is_the_one_on_the_draft(d):
    stage = d.begin(turns=[{"text": "货是假的"}])
    d.ask("chapter")
    d.finish(d.settle(turn=True)["job"])
    d.do(route.edit_stage, stage, {"turns": [{"text": "新的转折"}, {"text": "货是假的"}]}, route.USER)
    made = d.settle_all(pick={"n": 1})
    written = [(x["text"], x["chapter_id"]) for x in d.read().stages[0]["turns"]]
    assert written == [("新的转折", None), ("货是假的", made["chapter_id"])]


def test_a_turning_point_that_is_gone_is_said_out_loud_and_can_be_asked_again(d):
    stage = d.begin(turns=[{"text": "货是假的"}])
    d.ask("chapter")
    d.finish(d.settle(turn=True)["job"])
    d.do(route.edit_stage, stage, {"turns": [{"text": "船家是他爹"}]}, route.USER)
    with pytest.raises(InvalidInput, match="请重来一次"):
        d.settle(pick={"n": 1})
    assert (d.read().chapters, d.draft()["kind"]) == ([], "turn")
    assert d.ask("turn")["turn"] == "船家是他爹"
    d.settle_all(pick={"n": 1})
    assert d.read().stages[0]["turns"][0]["chapter_id"]


# ---- 改、删程序记的插曲 ----


@pytest.mark.parametrize("again", [False, True])
def test_changing_or_cutting_a_noted_aside_is_no_change_of_the_story(b, again):
    chapter = b.written(update=update_reply(插曲=[SONG]))
    b.plan("上岸")
    aside = b.points(chapter)[1]["id"]
    b.do(route.edit_step, aside, {"event": "小满唱起渔歌，没人听"}, route.USER)
    if again:  # 改过一回，就算他定的了，还是一样
        b.do(route.edit_step, aside, {"event": "小满不唱了"}, route.USER)
    assert b.unmarked()
    b.do(route.cut, aside, aside)
    assert b.unmarked()
    b.do(route.edit_step, b.points(chapter)[0]["id"], {"event": "桥塌了"}, route.USER)
    assert b.read().chapters[0]["out_of_date"]


# ---- 想要什么、出没出场 ----


def test_rewriting_a_later_chapter_brings_back_what_he_wanted_before(b):
    boatman = b.person("船家")
    first = b.written("一", update=update_reply(想要=[WANT]))
    second = b.written("二", update=update_reply(想要=[{"谁": "船家", "想要什么": "回家"}]))
    b.rewrite(second, TEXT, update_reply())
    assert "- 船家：找回女儿" in b.model.calls[1][1]
    assert b.cells(Character, boatman, "wants") == [{"text": "找回女儿", "chapter_id": first}]


def test_someone_with_a_one_word_name_is_there_when_he_wants_something(b):
    swallow = b.person("燕")
    text = "# 上岸\n\n燕来了。"
    chapter = b.written(update=update_reply(想要=[{"谁": "燕", "想要什么": "回家"}]), text=text)
    assert b.cells(Chapter, chapter, "people") == [f"person:{swallow}"]
    assert "好久没出场的人" not in material.read(b.root, b.nid, b.card, None).text


# ---- 材料的上限 ----


def _seeds_in(text: str) -> list[str]:
    return text.partition("## 没收的伏笔\n")[2].partition("\n\n")[0].splitlines()


def test_the_material_does_not_grow_without_end_and_says_what_it_left_out(d):
    chapters = [d.written(f"第{n}回", summary=f"他走了{n}里。") for n in range(23)]

    def plant(s):
        for n, chapter in enumerate(chapters):
            for k in range(2):
                seeds.add(s, f"记的{n}之{k}", chapter, noted=True)
        return seeds.add(s, "他手记的", chapters[0])

    d.do(plant)
    named = next(x["id"] for x in builders.all_seeds(d.root, d.nid) if x["what"] == "记的1之0")
    d.begin(refs=[ids.make_ref("seed", named)])
    d.ask("chapter")
    sent = d.model.asked("chapter_ideas")[-1]
    told = _seeds_in(sent)
    assert told[0] == "（还有 15 个更早的没列在这里）" and len(told) == 1 + 2 + 30
    assert any("他手记的" in x for x in told) and any("记的1之0" in x for x in told) and "记的22之1" in told[-1]
    assert "（更早的 10 章只列章名，讲了什么看「前情」）" in sent
    assert "第 10 章「第9回」\n" in sent and "第 11 章「第10回」：他走了10里。" in sent
    assert "## 前情\n第 1～10 章：他们一路走到了这里，" in sent  # 单独讲的几章在下面，不重复

    old, d.card = d.card, builders.card(d.root, d.nid)
    d.begin()
    d.ask("chapter")
    sent = d.model.asked("chapter_ideas")[-1]
    assert "前面的故事卡" not in sent and "## 前情\n第 1～10 章：" in sent and "第 22 章：他走了21里。\n\n" in sent
    base = d.do(lambda s: world(s, timeline.before_card(d.card), before=[old]).text)  # 推演、卷纲还是一张卡一条
    assert "- 卡：（只列最后 3 章，前面还有 20 章）他走了20里。他走了21里。他走了22里。" in base


def test_the_update_lists_old_seeds_only_when_this_chapter_may_touch_them(b):
    first = b.written("一")

    def plant(s):
        return [seeds.add(s, f"记的{n}号", first, noted=True) for n in range(35)]

    planted = b.do(plant)
    b.do(seeds.add, "他手记的", first)
    b.do(route.edit_stage, b.stage, {"refs": [f"seed:{planted[0]}"]}, route.USER)
    second = b.plan({"event": "认出那把刀", "recalls": [planted[1]]})
    b.do(seeds.set_on_step, b.points(second)[0]["id"], [], [planted[2]])
    closed = {"编号": "F2", "怎么收的": "认出来了", "原文": "船家收了刀。"}
    plan = {"编号": 1, "写出来了": True, "原文": "船家收了刀。"}
    b.write(outline_reply("二"), TEXT, update_reply(收了=[closed], 打算对照=[plan]))
    sent = b.model.calls[2][1]
    told = _seeds_in(sent)
    assert told[0] == "（还有 2 个更早的没列在这里）" and len(told) == 1 + 2 + 30 + 1
    assert told[1].startswith("- F1：记的0号") and told[2].startswith("- F2：记的1号")
    assert "记的3号" not in sent and "记的4号" not in sent and any("他手记的" in x for x in told)
    assert "收掉伏笔：记的2号" in sent
    assert [b.cells(Seed, x, "closed_chapter_id") for x in planted[:3]] == [None, second, second]


def test_a_seed_whose_chapter_is_gone_never_says_chapter_zero(d):
    first = d.written("一")
    seed = d.do(seeds.add, "刀", first)
    d.written("二")
    d.begin(refs=[f"seed:{seed}"])
    d.svc.delete_chapter(d.nid, d.card, first)
    assert d.do(seeds.open_until, timeline.after_chapter(d.read().chapters[0]["id"]))[0]["chapter_no"] == 0
    d.ask("chapter")
    sent = d.model.asked("chapter_ideas")[-1]
    assert "- F1 刀\n" in sent and "- 伏笔：刀\n" in sent and "第 0 章" not in sent


# ---- 他对这张卡的要求 ----


def test_what_he_asks_of_this_card_is_kept_followed_and_let_go(loop):
    b = loop
    b.begin()
    other = builders.card(b.root, b.nid)
    page = f"card:{b.card}"
    note = chat_tools(b.svc, b.nid, page, said="这段故事里少写打斗，多让他俩斗嘴")["note_author"].func
    for words in ("少写打斗", "少写打斗", "多让他俩斗嘴"):
        assert note(kind="这张卡", words=words)[0].startswith("记下了")
    assert note(kind="这张卡", words="他没说过的")[0].startswith("失败")
    assert b.call("GET", f"/cards/{b.card}")["wishes"] == ["少写打斗", "多让他俩斗嘴"]
    assert b.call("GET", f"/cards/{other}")["wishes"] == []
    b.write_next()
    for sent in (b.model.asked("chapter_brief")[-1], b.model.asked("chapter_write")[-1]):
        assert "- 少写打斗\n- 多让他俩斗嘴" in sent
    assert note(kind="不算了", words="少写打斗。")[0].startswith("去掉了")
    assert b.do(deduction.wishes, b.card) == ["多让他俩斗嘴"]


def test_making_a_settled_stage_slow_in_chat_takes_its_unwritten_turning_points(d):
    written = d.written("一")
    stage = d.begin(turns=[{"text": "货是假的", "chapter_id": written}, {"text": "船家是他爹"}])
    d.finish(outline.another_turn(d.svc, d.nid, stage_id=stage))
    save = chat_tools(d.svc, d.nid, f"card:{d.card}")["save_stage"].func
    assert save(stage=f"stage:{stage}", cells={"pace": "舒缓", "ending": "他上了岸"}, summary="改慢")[1]
    [found] = d.read().stages
    assert ([x["text"] for x in found["turns"]], found["ending"]) == (["货是假的"], "他上了岸")
    with pytest.raises(InvalidInput, match="舒缓"):  # 提好的那一个不会悄悄丢掉
        d.settle()


# ---- 他嘴上选定 ----


def _use(b, name: str, said: str, seen=None, **given) -> tuple[str, list]:
    """和真的一样，参数从模型那里来。"""
    tool = chat_tools(b.svc, b.nid, f"card:{b.card}", said=said, seen=seen)[name]
    done = tool.invoke({"type": "tool_call", "id": "x", "name": name, "args": given})
    return done.content, done.artifact


def _settle(b, said: str, picked=(), changed: str = "没有", **given):
    picked = [x if isinstance(x, dict) else {"n": x} for x in picked]
    return _use(b, "settle_draft", said, picked=picked, changed=changed, **given)


def test_what_he_picks_out_loud_is_settled_for_him(loop):
    b = loop
    item = b.draft("stage")
    assert item["draft"]["body"]["turns"]
    assert _settle(b, "嗯，就这样定吧", words="就这样定") == ("替他定下了。", [])
    b.draft("chapter")
    text, events = _settle(b, "写转折点，再加上第二条", words="写转折点，再加上第二条", picked=[2], turn=True)
    assert "想转折点怎么选" in text and [x["event"] for x in events] == ["started"]
    b.wait()
    facing = outline.told(b.idea()["draft"])
    assert "1. 照送" in facing and "2. 掉头" in facing
    text, _ = _settle(b, "按第二种写，写完这段就完了", words="按第二种写", picked=[2], ends_stage=True)
    assert "补这一章写什么" in text
    b.wait()
    assert b.route()["chapters"] == [] and "1. 天刚亮" in outline.told(b.idea()["draft"])
    text, _ = _settle(b, "就这样写", words="就这样写")
    assert "写第 1 章" in text
    b.wait()
    point, aside = b.route()["steps"]
    assert (point["choice"], aside["event"]) == ("掉头", "和船家喝酒")
    assert b.route()["stages"][0]["ended"] and b.next()["kind"] == "stage"
    b.model.sides["stage_card"] = stage_reply(**LAST)
    b.draft("stage")
    _settle(b, "这张卡就到这儿吧", words="就到这儿", finish=True)
    assert b.call("GET", f"/cards/{b.card}")["finished"]


@pytest.mark.parametrize(
    ("said", "given", "why"),
    [
        ("第一条不错", {"words": "第一条", "picked": [1]}, "还没说定"),
        ("就第一条", {"words": "就第一条", "picked": [7]}, "没有这一条"),
        ("就这样定", {"words": "就这样定"}, "先挑一条"),
        ("结束了，不写了", {"words": "结束了", "finish": True}, "对不上"),
    ],
    ids=str,
)
def test_when_it_is_not_clear_nothing_is_settled(loop, said, given, why):
    b = loop
    b.begin()
    before = b.draft("chapter")
    text, events = _settle(b, said, **given)
    assert text.startswith("失败，库里什么都没改") and why in text and events == []
    assert b.idea() == before and b.route()["chapters"] == []


def test_a_turning_point_takes_exactly_one_way(loop):
    b = loop
    b.begin(turns=[{"text": "货是假的"}])
    b.act(b.draft("chapter"), "yes", body={"turn": True})
    for picked in ([], [1, 2]):
        assert "只能选一种" in _settle(b, "就它了", words="就它了", picked=picked)[0]
    assert "没有摆着" in _settle(Loop(b.root), "就它了", words="就它了")[0]


def test_settling_in_a_real_turn_leaves_one_line_and_can_be_taken_back(loop):
    b = loop
    b.begin()
    b.draft("chapter")
    pick = ("settle_draft", {"words": "就第一条", "changed": "没有", "picked": [{"n": 1}]})
    go = ("settle_draft", {"words": "就这样写", "changed": "没有"})
    script = [ai_message("", pick), ai_message("好，补好给你看。"), ai_message("", go), ai_message("好，开写了。")]
    chat = FakeToolChat(script=script)

    class Both(FakeChat):
        def bind_tools(self, tools, **kwargs):
            return chat if len(tools) > 1 else self

    b.model = Both(responses=[], sides=b.model.sides)
    for said in ("就第一条", "就这样写"):
        list(chat_send(b.svc, b.nid, f"card:{b.card}", said))
        b.wait()
    assert [(x["event"], x["chapter_ids"] != []) for x in b.route()["steps"]] == [("去找船", True)]
    assert [x["answer"] for x in b.said_in_chat("done")] == ["去找船", "天刚亮，他出了门。去找船。"]
    rows = chat_history(b.svc, b.nid, f"card:{b.card}")["messages"]
    assert next(x for x in rows if x.get("event") == "report")["data"]["title"].startswith("写好了第 1 章")


# ---- 主角眼下想办成什么 ----


def test_what_the_hero_wants_now_is_told_when_asking_for_the_next_chapter(d):
    hero, chapter = builders.character(d.root, d.nid, "沈砚", tier="主角"), d.written("出发")
    d.begin()
    assert "没有记下来，从最近写完的一章里看" in _hero_now(d)
    d.wants(hero, "找到过江的船", chapter)
    assert "- 沈砚最想办成的：找到过江的船" in _hero_now(d)
    assert "好久没出场的人" not in material.read(d.root, d.nid, d.card, None).text  # 主角不算没出场的人


def _hero_now(d) -> str:
    return material.read(d.root, d.nid, d.card, None).text.partition("## 主角眼下\n")[2].partition("\n\n")[0]


def test_what_the_hero_wants_is_noted_after_a_chapter(b):
    hero = builders.character(b.root, b.nid, "燕", tier="主角").partition(":")[2]
    chapter = b.written(update=update_reply(想要=[{"谁": "燕", "想要什么": "回家"}]), text="# 上岸\n\n燕来了。")
    assert b.cells(Character, hero, "wants") == [{"text": "回家", "chapter_id": chapter}]


def test_a_long_idea_is_sent_back_once_to_be_shortened(d):
    d.begin()
    long = "他" * 51
    d.model.sides["chapter_ideas"] = [ideas_reply(long, "乙", "丙"), ideas_reply("甲", "乙", "丙")]
    assert [x["text"] for x in d.ask("chapter")["ideas"]] == ["甲", "乙", "丙"]
    d.model.sides["chapter_ideas"] = ideas_reply(long + "一", long + "二", long + "三")  # 一直改不短的也收下，不白问
    assert len(d.ask("chapter")["ideas"]) == 3


def test_shrinking_the_story_uses_the_model_for_after_a_chapter(d, monkeypatch):
    """不拿想剧情的那个去缩：它贵，也慢。"""
    for n in range(25):
        d.written(f"第{n}回", summary=f"他走了{n}里，" + "又遇见了要找的人。" * 3)
    d.begin()
    small = FakeChat(responses=[])
    monkeypatch.setattr(d.svc.models, "get", lambda task: small if task == Task.AFTER else d.model)
    d.ask("chapter")
    assert len(small.asked("story_so_far")) == 1 and d.model.asked("story_so_far") == []
