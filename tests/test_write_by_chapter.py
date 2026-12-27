"""一章一章写的写章这一半：章纲开写时才照章上的点写，写完记下插曲、伏笔、谁想要什么，阶段写没写完看作者定的。模型一律是假的。"""

import json

import builders
import pytest
from conftest import NO_PROBLEMS, UPDATE, FakeChat, outline_reply, update_reply
from fake_models import FakeModels

from novel_platform.errors import AgentOutputError, Conflict, InvalidInput, NotFound
from novel_platform.llm.client import load_prompt
from novel_platform.llm.parsing import parse_chapter_update
from novel_platform.service import Service
from novel_platform.storage import (
    chapter_notes,
    chapterstore,
    issues,
    kinds,
    novels,
    paragraphs,
    pending,
    route,
    seeds,
    timeline,
)
from novel_platform.storage.models import Card, Chapter, Character, Seed, SettingChange, Stage, Step, StepChapter
from novel_platform.writing import ending, write_chapter

BODY = "船家收了刀。\n\n小满在岸上唱歌。\n\n刀柄上刻着一个字。"
TEXT = f"# 过河\n\n{BODY}"
SONG = {"类型": ["关系"], "一句话": "小满唱了一支歌", "原文": "小满在岸上唱歌。"}
MARK = {"一句话": "刀柄上的字是谁刻的", "原文": "刀柄上刻着一个字。"}
WANT = {"谁": "船家", "想要什么": "找回女儿"}
NOTES = {"插曲": [SONG], "埋下": [MARK], "想要": [WANT]}


def checked(*texts: str | None) -> list[dict]:
    """「打算对照」：按编号给原文，None 是没写出来。"""
    return [{"编号": n, "写出来了": x is not None, "原文": x or ""} for n, x in enumerate(texts, 1)]


class Book:
    """一张卡、一个阶段。章都是「有点、没章纲」的。"""

    def __init__(self, root, model=None, **stage):
        self.root, self.model = root, model or FakeChat(responses=[])
        self.svc = Service(root, FakeModels(lambda: self.model))
        self.nid = builders.book(root)
        self.card = builders.card(root, self.nid)
        self.at = root, self.nid, self.card
        self.stage = self.do(route.add_stage, self.card, {"goal": "把货送过河", **stage}, route.USER)

    def do(self, act, *args, **kw):
        return builders.do(self.root, self.nid, act, *args, **kw)

    def plan(self, *points: dict | str, stage=None, **cells) -> str:
        """卡末尾定一章，挂上这几个点；cells 是 Chapter 的几格。返回章 id。"""
        chapter = builders.planned_chapter(*self.at)

        def act(s):
            made = []
            for x in points:
                x = {"event": x} if isinstance(x, str) else dict(x)
                uses = x.pop("uses", None)
                more = {} if uses is None else {"changes": [], "uses": uses}
                made.append(route.add_step(s, stage or self.stage, x, route.USER, **more))
            route.set_chapters(s, self.card, {chapter: made})
            for k, v in cells.items():
                setattr(s.get(Chapter, chapter), k, v)

        self.do(act)
        return chapter

    def write(self, *replies, **kw):
        self.model.refill(*replies)
        self.model.calls.clear()
        return builders.write(self.svc, self.nid, self.card, **kw)

    def written(self, *points, update=UPDATE, text=TEXT, **cells) -> str:
        """定一章并写完。"""
        chapter = self.plan(*(points or ("过河",)), **cells)
        done = self.write(outline_reply("他过了河。"), text, update)
        assert (done.state, done.done["error"]) == ("done", "")
        return chapter

    def rewrite(self, chapter, *replies):
        done = self.write(*replies, mode="rewrite", chapter_id=chapter)
        assert (done.state, done.error, done.done["error"]) == ("done", "", "")
        return done

    def read(self) -> route.Route:
        return self.do(route.read, self.card)

    def points(self, chapter) -> list[dict]:
        return [x for x in self.read().steps if chapter in x["chapter_ids"]]

    def events(self, chapter) -> list[str]:
        return [x["event"] for x in self.points(chapter)]

    def cells(self, model, obj_id, *names):
        found = self.do(lambda s: [getattr(s.get(model, obj_id), x) for x in names])
        return found[0] if len(names) == 1 else tuple(found)

    def seeds(self) -> dict[str, dict]:
        return {x["what"]: x for x in builders.all_seeds(self.root, self.nid)}

    def person(self, name, **cells) -> str:
        return builders.character(self.root, self.nid, name, **cells)[7:]

    def unmarked(self) -> bool:
        """没有一章跟不上，没有一步受影响。"""
        found = self.read()
        return found.affected() == {} and not any(x["out_of_date"] for x in found.chapters)


@pytest.fixture
def b(tmp_path):
    return Book(tmp_path)


# ---- 开写前照点写那段话 ----


def test_a_chapter_with_points_gets_its_outline_when_writing_starts(tmp_path):
    b = Book(tmp_path, situation="桥断了", pace="紧凑")
    town = builders.entry(b.root, b.nid, kinds.PLACE, "灰河渡", intro="只有这一个渡口")
    old = b.do(seeds.new_seed, "爹的来信").id
    b.do(route.edit_stage, b.stage, {"refs": [town, f"seed:{old}", "chapter:aaaaaaaaaaaa"]}, route.USER)
    song = {"event": "小满唱歌", "aside": True, "kinds": ["关系", "他人视角"], "viewpoint": "小满"}
    chapter = b.plan("找船家过河", song)
    gun = b.do(seeds.new_seed, "墙上的猎枪").id
    b.do(lambda s: seeds.set_on_step(s, route.look(s, b.card).steps[0]["id"], ["船底的箱子"], [gun]))

    done = b.write(outline_reply("他找到船家。"), TEXT, update_reply(打算对照=checked(None, None)))
    assert (done.state, done.done["error"]) == ("done", "")
    asked, written = b.model.calls[0][1], b.model.calls[1][1]
    for told in ("处境：桥断了", "阶段目标：把货送过河", "节奏：紧凑", "只有这一个渡口", "伏笔：爹的来信"):
        assert told in asked, told
    assert "- 埋下：船底的箱子\n- 收掉：墙上的猎枪" in asked
    assert "出的事：找船家过河" in asked
    assert "这是：插曲（关系、他人视角、从小满的视角写）。出的事：小满唱歌" in asked
    assert "他找到船家。" in written
    row = chapterstore.read_card_chapter(*b.at, chapter)
    assert (row["story"], row["title"], row["status"]) == ("他找到船家。", "过河", "done")


def test_a_chapter_without_points_or_outline_asks_him_to_decide_first(b):
    builders.planned_chapter(*b.at)
    with pytest.raises(InvalidInput, match="请先定这一章写什么"):
        builders.start_write(b.svc, b.nid, b.card)
    assert b.svc.jobs.holder(b.nid, b.card) is None


def test_a_point_changed_before_the_chapter_is_written_is_what_gets_written(b):
    chapter = b.plan("过河")
    b.do(chapterstore.set_story, chapter, "他坐船过河。", "上了岸")
    b.do(route.edit_step, b.points(chapter)[0]["id"], {"event": "桥塌了，游过去"}, route.USER)
    assert not b.unmarked()
    b.write(outline_reply("他游过了河。"), TEXT, UPDATE)
    assert "桥塌了，游过去" in b.model.calls[0][1] and "他游过了河。" in b.model.calls[1][1]
    assert b.unmarked()


def test_an_outline_he_wrote_himself_is_never_replaced(b):
    chapter = b.plan("过河")
    chapterstore.edit_outline(*b.at, chapter, story="我自己写的一段。")
    b.do(route.edit_step, b.points(chapter)[0]["id"], {"event": "桥塌了"}, route.USER)
    with pytest.raises(InvalidInput, match="第 1 章的章纲是你改过的.*请先改章纲$"):
        builders.start_write(b.svc, b.nid, b.card)
    chapterstore.edit_outline(*b.at, chapter, story="桥塌了，他游过去。")
    done = b.write('{"停在": "停", "不讲了": []}', TEXT, UPDATE)
    assert done.state == "done" and "桥塌了，他游过去。" in b.model.calls[1][1]


def test_a_point_changed_while_stopped_drops_the_old_thought(tmp_path):
    from test_polish import Cut

    b = Book(tmp_path, model=Cut(responses=[], role="chapter_write", nth=1))
    chapter = b.plan("过河")
    cut = b.write(outline_reply("他坐船过河。"))
    assert cut.state == "failed" and cut.detail["thought"]
    b.do(route.edit_step, b.points(chapter)[0]["id"], {"event": "桥塌了"}, route.USER)
    b.model.refill(outline_reply("他游过了河。"), TEXT, UPDATE)
    row = write_chapter.resume_writing(b.svc, b.nid, cut.job["id"])
    assert b.svc.jobs.wait(row["id"], 20)
    assert len(b.model.asked("chapter_think")) == 2 and b.unmarked()


def test_the_writer_gets_the_full_text_of_someone_the_point_uses(b):
    aunt = builders.character(b.root, b.nid, "柳三娘", identity="开了二十年客栈，丢过一个孩子")
    chapter = b.plan({"event": "有人来敲门", "uses": [aunt]})
    b.write(outline_reply("柳三娘来敲门。"), TEXT, UPDATE)
    given = {x["key"]: x["text"] for x in chapterstore.read_bundle(*b.at, chapter)["sections"]}
    assert "开了二十年客栈，丢过一个孩子" in given["settings"]


def test_only_a_chapter_with_a_turning_point_is_told_how_to_write_one(b):
    how = load_prompt("turning_write").strip()
    b.written({"event": "货是假的", "turning": True})
    assert "这是：转折点。出的事：货是假的" in b.model.calls[0][1]
    assert how in b.model.asked("chapter_think")[-1] and how in b.model.calls[1][1]
    b.written("接着赶路")
    assert how not in b.model.asked("chapter_think")[-1] and how not in b.model.calls[1][1]


# ---- 写完记下人和事 ----


def test_what_the_text_brings_up_is_noted_on_the_chapter(b):
    boatman, girl = b.person("船家"), b.person("小满")
    hero = b.person("沈砚", tier="主角")
    newcomer = {"名字": "老吴", "是什么": "人物", "档位": "工具人", "一句话": "岸上卖茶的"}
    wants = [WANT, {"谁": "沈砚", "想要什么": "过河"}, {"谁": "老吴", "想要什么": "一个伙计"}]
    chapter = b.written(
        update=update_reply(**{**NOTES, "想要": wants}, 新出场=[newcomer]), text=TEXT + "\n\n老吴收摊了。"
    )
    main, song = b.points(chapter)
    assert (main["event"], song["event"], song["kinds"]) == ("过河", "小满唱了一支歌", ["关系"])
    assert (song["aside"], song["noted"], main["noted"]) == (True, True, False)
    mark = b.seeds()["刀柄上的字是谁刻的"]
    assert (mark["planted"], mark["chapter_id"], mark["noted"]) == (True, chapter, True)
    assert b.cells(Character, boatman, "wants") == [{"text": "找回女儿", "chapter_id": chapter}]
    assert b.cells(Character, hero, "wants") == []
    people = b.cells(Chapter, chapter, "people")
    assert people[:2] == [f"person:{boatman}", f"person:{girl}"] and len(people) == 3
    assert b.cells(Character, people[2][7:], "name", "wants") == ("老吴", [{"text": "一个伙计", "chapter_id": chapter}])
    assert b.unmarked()


NAMES = {
    "人物": {"船家": "person:x"},
    "线": {},
    "旧线": set(),
    "步": {},
    "各项": {},
    "打算": 0,
    "伏笔": {"F1": "x"},
    "场景": 1,
}


@pytest.mark.parametrize(
    "parts, message",
    [
        ({"插曲": [{**SONG, "原文": "没有这句"}]}, "「插曲」的原文.*找不到"),
        ({"插曲": [{**SONG, "类型": ["打架"]}]}, "类型"),
        ({"插曲": [{**SONG, "类型": []}]}, "类型"),
        ({"插曲": [{**SONG, "类型": ["他人视角"]}]}, "谁的视角"),
        ({"埋下": [{**MARK, "原文": "没有这句"}]}, "「埋下」的原文.*找不到"),
        ({"埋下": [{**MARK, "原文": ""}]}, "原文"),
        ({"收了": [{"编号": "F1", "原文": "没有这句"}]}, "「收了」的原文.*找不到"),
        ({"收了": [{"编号": "F9", "原文": "船家收了刀。"}]}, "没有编号「F9」"),
        ({"想要": [{"谁": "路人", "想要什么": "钱"}]}, "「路人」不在名单里"),
        ({"写到的场景": [2]}, "没有第 2 个"),
    ],
)
def test_a_note_that_does_not_fit_is_refused(parts, message):
    with pytest.raises(AgentOutputError, match=message):
        parse_chapter_update(update_reply(**parts), BODY, NAMES)


def test_a_quote_that_is_not_in_the_text_is_asked_again(b):
    chapter = b.plan("过河")
    bad = update_reply(插曲=[{**SONG, "原文": "小满跳舞。"}])
    b.write(outline_reply("他过了河。"), TEXT, bad, update_reply(插曲=[SONG]))
    assert len(b.model.calls) == 4 and b.events(chapter) == ["过河", "小满唱了一支歌"]


def test_rewriting_a_chapter_takes_nothing_of_his_and_marks_nothing(b):
    """第 1 章重写再更新：条数不变；他挑的插曲、手记的伏笔、第 2 章收了的伏笔、归过线的插曲都在。"""
    boatman = b.person("船家")
    his = {"event": "小满等他上船", "aside": True, "kinds": ["日常"]}
    lined = {**SONG, "一句话": "船家问起旧事", "原文": "船家收了刀。"}
    two = {"一句话": "谁教小满唱的歌", "原文": "小满在岸上唱歌。"}
    first = b.written("过河", his, update=update_reply(**NOTES | {"插曲": [SONG, lined], "埋下": [MARK, two]}))
    b.do(seeds.add, "岸上的脚印", first)
    line = builders.line(b.root, b.nid, "旧事")
    b.do(route.assign_line, [b.points(first)[-1]["id"]], line)
    codes = "F1：刀柄上的字是谁刻的（卡·全书第 1 章）"
    second = b.written(
        "上岸", update=update_reply(收了=[{"编号": "F1", "怎么收的": "是爹刻的", "原文": "船家收了刀。"}])
    )
    assert codes in b.model.calls[2][1]
    closed = b.seeds()[MARK["一句话"]]
    assert (closed["closed_chapter_id"], closed["closed_text"], closed["noted"]) == (second, "是爹刻的", True)
    assert b.unmarked()
    before = {x["id"]: x["event"] for x in b.points(first)}
    count = len(b.seeds())

    again = update_reply(**NOTES | {"插曲": [SONG, lined], "埋下": [MARK, two]}, 打算对照=checked(None, None))
    b.rewrite(first, TEXT, again)
    after = {x["id"]: x["event"] for x in b.points(first)}
    assert sorted(after.values()) == sorted(before.values()) and len(after) == 4
    kept = {k for k, v in before.items() if v != "小满唱了一支歌"}
    assert kept <= after.keys() and not after.keys() <= before.keys()  # 他的原样在，程序记的是重新记的
    now = b.seeds()
    assert len(now) == count == 3
    assert now[MARK["一句话"]] == closed
    assert now["岸上的脚印"]["planted"] and now["谁教小满唱的歌"]["noted"]
    assert b.cells(Character, boatman, "wants")[-1]["text"] == "找回女儿"
    assert b.unmarked()


def test_a_rewrite_forgets_what_only_the_old_text_had(b):
    boatman = b.person("船家")
    b.do(lambda s: setattr(s.get(Card, b.card), "scenes", [{"text": "雪夜渡河", "used_in": ""}]))
    first = b.written(update=update_reply(**NOTES, 写到的场景=[1]))
    b.plan("上岸")
    assert "1. 雪夜渡河" in b.model.calls[2][1]
    assert b.cells(Card, b.card, "scenes") == [{"text": "雪夜渡河", "used_in": first}]
    b.rewrite(first, "# x\n\n他自己游过去了。", UPDATE)
    assert "小满唱了一支歌" not in b.model.calls[1][1]
    assert (b.events(first), b.seeds(), b.cells(Character, boatman, "wants")) == (["过河"], {}, [])
    assert b.cells(Card, b.card, "scenes") == [{"text": "雪夜渡河", "used_in": ""}]
    assert b.cells(Chapter, first, "people") == [] and b.unmarked()


def test_rewriting_the_chapter_that_closed_a_seed_opens_it_again(b):
    b.written(update=update_reply(埋下=[MARK]))
    said = {"编号": "F1", "怎么收的": "是爹刻的", "原文": "船家收了刀。"}
    second = b.written("上岸", update=update_reply(收了=[said]))
    b.rewrite(second, TEXT, UPDATE)
    assert b.seeds()[MARK["一句话"]]["closed_chapter_id"] is None
    b.rewrite(second, TEXT, update_reply(收了=[said]))
    assert b.seeds()[MARK["一句话"]]["closed_chapter_id"] == second


def test_his_own_closing_is_not_undone_by_a_rewrite_that_still_has_it(b):
    b.written(update=update_reply(埋下=[MARK]))
    second = b.written("上岸")
    b.do(seeds.close, b.seeds()[MARK["一句话"]]["id"], second, "他认出来了")
    b.rewrite(second, TEXT, update_reply(打算对照=checked("船家收了刀。")))
    mark = b.seeds()[MARK["一句话"]]
    assert (mark["closed_chapter_id"], mark["closed_text"]) == (second, "他认出来了")


def test_rewriting_the_outline_does_not_demand_what_the_last_draft_made_up(b):
    first = b.written(update=update_reply(插曲=[SONG]))
    b.plan("上岸")
    main = b.points(first)[0]["id"]
    b.do(route.edit_step, main, {"event": "桥塌了，游过去"}, route.USER)
    b.rewrite(first, outline_reply("他游过了河。"), TEXT, UPDATE)
    asked = b.model.calls[0][1]
    assert "桥塌了，游过去" in asked and "唱" not in asked
    assert "## 后面接着的事\n出的事：上岸" in asked


def test_editing_the_outline_does_not_report_a_made_up_aside_as_dropped(b):
    first = b.written(update=update_reply(插曲=[SONG]))
    chapterstore.edit_outline(*b.at, first, story="他游过去。")
    b.rewrite(first, '{"停在": "停", "不讲了": [1]}', TEXT, UPDATE)
    assert "唱" not in b.model.calls[0][1]
    assert [x["text"].partition("：")[2] for x in b.do(issues.unsolved, b.card)] == ["出的事：过河。"]


def test_an_aside_he_changed_is_his_and_his_edit_does_not_shake_the_next_chapter(b):
    first = b.written(update=update_reply(插曲=[SONG]))
    b.plan("上岸")
    b.do(route.edit_step, b.points(first)[1]["id"], {"event": "小满唱起渔歌"}, route.USER)
    assert b.unmarked()  # 正文本来就写着它，不算剧情改了
    b.rewrite(first, TEXT, update_reply(插曲=[SONG]))
    assert b.events(first) == ["过河", "小满唱起渔歌"]  # 说的是同一句原文，不再记一遍
    assert b.unmarked()


def test_an_aside_goes_before_the_next_chapter_and_before_the_next_stage(b):
    first = b.plan("过河")
    later = b.do(route.add_stage, b.card, {"goal": "进城"}, route.USER)
    second = b.plan("进城", stage=later)
    b.write(outline_reply("他过了河。"), TEXT, update_reply(插曲=[SONG]))
    found = b.read()
    assert [(x["event"], x["stage_id"], x["chapter_ids"]) for x in found.steps] == [
        ("过河", b.stage, [first]),
        ("小满唱了一支歌", b.stage, [first]),
        ("进城", later, [second]),
    ]
    assert b.unmarked()


def test_a_point_told_over_two_chapters_keeps_the_order_of_chapters(b):
    """旧书里一步跨两章：前一章的插曲排在它前面，两头都跨着的排不进去，就不记。"""
    first, second, third = (b.plan() for _ in range(3))
    [step] = builders.steps(*b.at, "一场大战")
    b.do(route.set_chapters, b.card, {first: [step], second: [step], third: [step]})
    cells = {"event": "唱歌", "kinds": ["关系"]}
    b.do(route.note_aside, first, cells, "甲")
    b.do(route.note_aside, second, cells, "乙")
    b.do(route.note_aside, third, cells, "丙")
    assert [(x["event"], len(x["chapter_ids"])) for x in b.read().steps] == [("唱歌", 1), ("一场大战", 3), ("唱歌", 1)]
    b.do(route.set_chapters, b.card, {})  # 先后没有倒过来，不报错


def test_retrying_and_updating_again_do_not_note_twice(b):
    boatman = b.person("船家")
    chapter = b.plan("过河")
    done = b.write(outline_reply("他过了河。"), TEXT)  # 更新时断线
    assert done.done["error"] and b.events(chapter) == ["过河"]
    for _ in range(2):
        b.model.refill(update_reply(**NOTES))
        assert builders.retry_update(b.svc, b.nid, b.card, chapter)["error"] == ""
        assert "小满唱了一支歌" not in b.model.calls[-1][1] and "以前想要的\n（无）" in b.model.calls[-1][1]
        assert b.events(chapter) == ["过河", "小满唱了一支歌"] and list(b.seeds()) == [MARK["一句话"]]
        assert b.cells(Character, boatman, "wants")[-1]["text"] == "找回女儿"
        chapterstore.update_chapter(*b.at, chapter, {"update_error": "再来"})


def test_what_he_picked_beforehand_is_listed_even_on_a_finished_line(b):
    line = builders.line(b.root, b.nid, "旧事")
    chapter = b.plan("过河")
    b.do(route.assign_line, [b.points(chapter)[0]["id"]], line)
    b.do(lambda s: setattr(s.get(seeds.Line, line), "end_step_id", route.look(s, b.card).steps[0]["id"]))
    b.write(outline_reply("他过了河。"), TEXT, UPDATE)
    assert "不用对线的：出的事：过河" in b.model.calls[2][1]


def test_a_want_is_shown_later_only_and_an_earlier_chapter_never_covers_a_later_one(b):
    boatman = b.person("船家")
    first = b.written(update=update_reply(想要=[WANT]))
    second = b.written("上岸", update=update_reply(想要=[{"谁": "船家", "想要什么": "回家"}]))
    assert "- 船家：找回女儿" in b.model.calls[2][1]
    b.rewrite(first, TEXT, update_reply(想要=[WANT]))
    assert "回家" not in b.model.calls[1][1]
    each = [{"text": "回家", "chapter_id": second}, {"text": "找回女儿", "chapter_id": first}]
    assert b.cells(Character, boatman, "wants") == each
    third = b.written("进城", update=update_reply(想要=[{"谁": "船家", "想要什么": ""}]))
    assert "- 船家：回家" in b.model.calls[2][1]
    assert b.cells(Character, boatman, "wants") == [*each, {"text": "", "chapter_id": third}]
    assert b.do(chapter_notes.wanted_before, b.plan("出城")) == {}
    b.rewrite(third, TEXT, UPDATE)  # 清一章只清那一章的：又想要前面那一样了
    assert b.do(chapter_notes.wanted_before, b.plan("回城")) == {f"person:{boatman}": "回家"}


def test_undoing_a_chapter_takes_everything_it_noted(b):
    boatman = b.person("船家")
    chapter = b.plan("过河", ends_stage=True)
    before = b.do(lambda s: s.query(StepChapter).count())
    done = b.write(outline_reply("他过了河。"), TEXT, update_reply(**NOTES))
    assert b.cells(Stage, b.stage, "ended")
    assert b.svc.undo_change(b.nid, done.done["change_id"]) == {"done": True, "lost": [], "kept": []}
    assert (b.events(chapter), b.seeds(), b.cells(Character, boatman, "wants")) == (["过河"], {}, [])
    assert b.cells(Chapter, chapter, "status", "story", "people") == ("planned", "", [])
    assert not b.cells(Stage, b.stage, "ended") and b.do(lambda s: s.query(StepChapter).count()) == before


def test_undoing_a_chapter_whose_text_he_changed_keeps_what_was_noted_from_it(b):
    boatman = b.person("船家")
    b.written(update=update_reply(埋下=[MARK]))
    chapter = b.plan("上岸")
    said = {"编号": "F1", "怎么收的": "是爹刻的", "原文": "船家收了刀。"}
    done = b.write(outline_reply("他上了岸。"), TEXT, update_reply(插曲=[SONG], 想要=[WANT], 收了=[said]))
    chapterstore.finish_chapter(*b.at, chapter, "过河", BODY + "\n\n我加的一段。")
    b.svc.undo_change(b.nid, done.done["change_id"])
    assert chapterstore.read_card_chapter(*b.at, chapter)["body"].endswith("我加的一段。")
    assert b.events(chapter) == ["上岸", "小满唱了一支歌"]
    assert b.cells(Character, boatman, "wants")[-1]["text"] == "找回女儿"
    assert b.cells(Chapter, chapter, "people") == [f"person:{boatman}"]
    assert b.seeds()[MARK["一句话"]]["closed_chapter_id"] == chapter


def test_deleting_a_chapter_takes_what_was_noted_from_it(b):
    first = b.written(update=update_reply(**{**NOTES, "想要": []}))
    b.svc.delete_chapter(b.nid, b.card, first)
    assert b.read().steps == [] and b.seeds() == {}
    assert b.do(issues.unsolved, b.card) == []


# ---- 写完了没有 ----


def hurt(**more) -> dict:
    return {"谁": "船家", "栏": "状态", "什么": "左臂", "有利": False, "原文": "船家收了刀。", **more}


def test_a_stage_is_read_once_when_he_said_it_ends_there(b):
    """前两章后面不连读、不问；说了「写完这一章阶段就完了」的那一章写完，阶段连读一次，伤了又好了的不问他。"""
    b.person("船家")
    b.written("一", update=update_reply(变化=[hurt(变成="断了")]))
    b.written("二", update=update_reply(变化=[hurt(什么="怀表", 栏="资源", 有利=None, 变成="停了")]))
    assert b.model.asked("stage_check") == b.model.asked("card_check") == []
    assert b.do(pending.waiting) == [] and not b.cells(Stage, b.stage, "ended")
    b.written("三", ends_stage=True, update=update_reply(变化=[hurt(变成="长好了", 没了=True)]))
    assert b.cells(Stage, b.stage, "ended")
    assert (len(b.model.asked("stage_check")), b.model.asked("card_check")) == (1, [])
    assert [x["name"] for x in b.do(pending.waiting)] == ["船家 · 怀表"]


def _finish(b, job) -> dict:
    assert b.svc.jobs.wait(job["id"], 20)
    return b.svc.jobs.read(b.nid, job["id"])


def test_he_can_end_a_stage_himself_and_undo_it(b):
    b.person("船家")
    b.written("一", update=update_reply(变化=[hurt(变成="断了")]))
    b.written("二", update=update_reply(变化=[hurt(变成="长好了", 没了=True)]))
    done = ending.end_stage(b.svc, b.nid, b.stage)
    assert _finish(b, done["job"])["state"] == "done"
    assert (len(b.model.asked("stage_check")), b.model.asked("card_check")) == (1, [])
    assert b.cells(Stage, b.stage, "ended") and b.do(pending.waiting) == []
    assert b.do(lambda s: s.query(SettingChange).filter_by(state="pending").count()) == 0
    with pytest.raises(InvalidInput, match="已经结束了"):
        ending.end_stage(b.svc, b.nid, b.stage)
    assert b.svc.undo_change(b.nid, done["change_id"])["done"]
    assert not b.cells(Stage, b.stage, "ended")


def test_a_stage_with_a_chapter_still_to_write_is_read_after_that_chapter(b):
    b.written("一")
    b.plan("二")
    assert ending.end_stage(b.svc, b.nid, b.stage)["job"] is None
    b.write(outline_reply("二。"), TEXT, UPDATE)
    assert len(b.model.asked("stage_check")) == 1


def test_a_stage_of_one_chapter_is_not_read_and_a_busy_or_missing_one_is_refused(b):
    b.written("一")
    with builders.busy_card(b.svc, b.nid, b.card), pytest.raises(Conflict):
        ending.end_stage(b.svc, b.nid, b.stage)
    assert not b.cells(Stage, b.stage, "ended")
    with pytest.raises(NotFound):
        ending.end_stage(b.svc, b.nid, "a" * 12)
    assert ending.end_stage(b.svc, b.nid, b.stage)["job"] is None


def test_the_whole_card_is_read_once_he_ends_it(b):
    first = b.written("一", update=update_reply(想要=[]), ends_stage=True)
    assert b.model.asked("card_check") == []
    done = ending.end_card(b.svc, b.nid, b.card)
    assert _finish(b, done["job"])["state"] == "done"
    assert len(b.model.asked("card_check")) == 1 and b.cells(Card, b.card, "finished")
    b.rewrite(first, TEXT, UPDATE)
    assert len(b.model.asked("card_check")) == 1


def test_a_stage_read_that_changes_a_noted_sentence_notes_the_chapter_again(tmp_path):
    flaw = {"类别": "重复", "原句": "小满在岸上唱歌", "毛病": "两章都唱", "依据": ""}
    b = Book(tmp_path)
    b.person("船家")
    b.written("一")
    b.model.sides |= {
        "stage_check": [json.dumps({"问题": [flaw]}, ensure_ascii=False), NO_PROBLEMS],
        "chapter_revise": "换掉。\n【第 2 段】\n为什么：重复\n小满在岸上发呆。\n",
    }
    second = b.plan("二", ends_stage=True)
    dull = {**SONG, "一句话": "小满发呆", "原文": "小满在岸上发呆。"}
    b.write(outline_reply("二。"), TEXT, update_reply(插曲=[SONG], 埋下=[MARK]), update_reply(插曲=[dull], 埋下=[MARK]))
    assert paragraphs.split(chapterstore.read_chapter(b.root, b.nid, second)["body"])[1] == "小满在岸上发呆。"
    assert b.events(second) == ["二", "小满发呆"] and len(b.seeds()) == 1


def test_a_noted_seed_he_plans_to_close_later_is_not_taken_away(b):
    first = b.written(update=update_reply(埋下=[MARK]))
    second = b.plan("上岸")
    mark = b.seeds()[MARK["一句话"]]["id"]
    b.do(lambda s: seeds.set_on_step(s, route.look(s, b.card).steps[-1]["id"], [], [mark]))
    b.rewrite(first, TEXT, update_reply(打算对照=checked(None)))
    assert b.points(second)[0]["closes"] == [{"id": mark, "what": MARK["一句话"]}]
    assert b.cells(Seed, mark, "planted")
    assert b.cells(Step, b.points(second)[0]["id"], "noted") is False
    with novels.session(b.root, b.nid) as s:
        assert [x["what"] for x in seeds.open_until(s, timeline.after_chapter(first))] == [MARK["一句话"]]


def test_undoing_a_chapter_does_not_mark_the_one_planned_after_it(b):
    b.plan("过河")
    done = b.write(outline_reply("他过了河。"), TEXT, update_reply(插曲=[SONG]))
    b.plan("上岸")
    assert b.svc.undo_change(b.nid, done.done["change_id"])["done"]
    assert [x["event"] for x in b.read().steps] == ["过河", "上岸"] and b.unmarked()
