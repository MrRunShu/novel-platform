"""设定的统一读取口 setting_view.read：谁、在故事里的哪个时候，看到什么。

写章看不到的东西一律用独特的词埋进去，再在它拿到的全部东西里搜：漏在哪个键里都会红。
"""

import builders
import pytest

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import (
    abilities,
    cardstore,
    chapterstore,
    characters,
    entries,
    kinds,
    novels,
    setting_changes,
    setting_edit,
    setting_history,
    setting_view,
    shelf,
)
from novel_platform.storage.setting_view import AUTHOR, CHECK, PLAN, TALK, WRITE
from novel_platform.storage.timeline import LATEST, OPENING, after_chapter, before_chapter


class Book:
    """一本书和它的几章；里面的方法各开一个事务。"""

    def __init__(self, root, chapters: int = 4) -> None:
        self.root = root
        self.nid = builders.book(root)
        self.card = builders.card(root, self.nid)
        self.ch = [builders.chapter(root, self.nid, self.card) for _ in range(chapters)]

    def entry(self, kind_id=kinds.PLACE, name="灰河镇", **cells) -> str:
        return builders.entry(self.root, self.nid, kind_id, name, **cells)

    def person(self, name="岑野", **cells) -> str:
        return builders.character(self.root, self.nid, name, **cells)

    def do(self, function, *args, **kwargs):
        with novels.session(self.root, self.nid) as s:
            return function(s, *args, **kwargs)

    def change(self, ref, field, chapter: int, **content) -> str:
        """记一次从第 chapter 章（从 1 起）起的变化。"""
        return self.do(setting_changes.add, ref, field, self.ch[chapter - 1], **content)

    def item(self, person, column, name, place=setting_changes.OPENING, **first) -> str:
        return "item:" + self.do(characters.add_item, person.partition(":")[2], column, name, place, **first)

    def see(self, who, moment) -> setting_view.Settings:
        return self.do(setting_view.read, who, moment)

    def one(self, ref, who, moment) -> dict | None:
        return next(iter(self.see(who, moment).full([ref])), None)

    def holds(self, person, who, moment) -> dict[str, dict]:
        """人物的各项，按名字；关系按对方的名字。"""
        items = self.one(person, who, moment)["items"]
        return {i["name"] if "name" in i else i["to"]["name"]: i for i in items}


@pytest.fixture
def book(tmp_path) -> Book:
    return Book(tmp_path)


def everything(view: setting_view.Settings) -> str:
    """这一方拿到的全部东西：数据、名单、写成的文字。"""
    refs = [x["ref"] for x in [*view.entries, *view.people, *view.systems]]
    return repr(view) + repr(view.roster()) + view.text(refs)


# ---- 按位置取值 ----


def test_a_change_recorded_late_for_an_earlier_chapter_takes_its_place_in_the_story(book):
    hero = book.person()
    power = book.item(hero, "能力", "力量", value="30")
    book.change(power, "now", 3, value="78")
    book.change(power, "now", 1, value="42")  # 后登记的，发生得早

    def at(chapter, moment=before_chapter):
        return book.holds(hero, WRITE, moment(book.ch[chapter - 1]))["力量"]["value"]

    assert [at(n) for n in (1, 2, 3, 4)] == ["30", "42", "42", "78"]
    assert at(1, after_chapter) == "42" and at(3, after_chapter) == "78"
    assert book.holds(hero, AUTHOR, OPENING)["力量"]["value"] == "30"


def test_two_changes_in_one_chapter_follow_the_order_they_were_recorded(book):
    place = book.entry(intro="完好")
    book.change(place, "intro", 2, value="着火了")
    book.change(place, "intro", 2, value="烧光了")
    assert book.one(place, WRITE, before_chapter(book.ch[2]))["intro"] == "烧光了"


def test_values_and_chapter_numbers_follow_when_chapters_are_put_in_front(book):
    hero = book.person()
    arm = book.item(hero, "状态", "断手", book.ch[2], value="左手没了", good=False)
    front = builders.card(book.root, book.nid)
    new = builders.chapter(book.root, book.nid, front)
    shelf.move(book.root, book.nid, front, before_id=book.card)

    assert "断手" not in book.holds(hero, WRITE, before_chapter(new))
    assert "断手" not in book.holds(hero, WRITE, before_chapter(book.ch[2]))
    assert "断手" in book.holds(hero, WRITE, before_chapter(book.ch[3]))
    assert [c["chapter_no"] for c in book.do(setting_history.history, arm)] == [4]


def test_deleting_the_chapter_of_a_change_does_not_make_it_true_from_the_start(book):
    hero = book.person()
    arm = book.item(hero, "状态", "断手", book.ch[2], value="左手没了")
    chapterstore.delete_chapter(book.root, book.nid, book.card, book.ch[2])

    for moment in (OPENING, before_chapter(book.ch[0]), after_chapter(book.ch[1])):
        assert "断手" not in book.holds(hero, WRITE, moment)
    assert "断手" in book.holds(hero, WRITE, before_chapter(book.ch[3]))
    (change,) = book.do(setting_history.history, arm)
    assert (change["place"], change["chapter_gone"], change["chapter_no"]) == ("chapter", True, 2)


def test_the_first_chapter_of_the_book_deleted_is_still_not_the_opening(book):
    hero = book.person()
    book.item(hero, "状态", "断手", book.ch[0])
    chapterstore.delete_chapter(book.root, book.nid, book.card, book.ch[0])
    assert "断手" not in book.holds(hero, WRITE, OPENING)
    assert "断手" in book.holds(hero, WRITE, before_chapter(book.ch[1]))


def test_deleting_a_whole_card_keeps_its_changes_after_the_card_in_front_of_it(book):
    hero = book.person()
    book.item(hero, "状态", "断手", book.ch[2])
    front = builders.card(book.root, book.nid)
    shelf.move(book.root, book.nid, front, before_id=book.card)
    for _ in range(2):
        builders.chapter(book.root, book.nid, front)
    shelf.delete_card(book.root, book.nid, book.card)
    later = builders.card(book.root, book.nid)
    after = builders.chapter(book.root, book.nid, later)

    shown = book.do(setting_history.history, book.see(AUTHOR, LATEST).people[0]["items"][0]["ref"])
    assert (shown[0]["chapter_gone"], shown[0]["chapter_no"]) == (True, 2)
    assert "断手" in book.holds(hero, WRITE, before_chapter(after))  # 后来新写的那一章排在它后面


def test_dropping_a_planned_chapter_keeps_the_place_of_things_tied_to_it(book):
    todo = builders.planned_chapter(book.root, book.nid, book.card)
    town = book.entry(name="新镇", born=todo)
    front = builders.card(book.root, book.nid)
    shelf.move(book.root, book.nid, front, before_id=book.card)
    for _ in range(2):  # 待写章从第 5 章变成第 7 章；按记的时候的 5 排，就会跑到还在的第 5、6 章前面
        builders.chapter(book.root, book.nid, front)
    chapterstore.delete_chapter(book.root, book.nid, book.card, todo)
    assert book.one(town, PLAN, before_chapter(book.ch[3])) is None
    assert book.one(town, PLAN, after_chapter(book.ch[3])) is None  # 它原来排在这一章后面
    assert book.one(town, AUTHOR, LATEST)["name"] == "新镇"


def test_changes_in_the_opening_and_changes_without_a_place_are_told_apart(book):
    hero = book.person()
    book.item(hero, "资源", "刀", setting_changes.OPENING)
    vague = book.item(hero, "资源", "枪", setting_changes.UNSET)

    for who in (WRITE, PLAN, CHECK):
        assert set(book.holds(hero, who, before_chapter(book.ch[3]))) == {"刀"}
    shown = book.holds(hero, AUTHOR, LATEST)
    assert (shown["刀"]["unplaced"], shown["枪"]["unplaced"]) == (0, 1)
    assert [c["place"] for c in book.do(setting_history.history, vague)] == ["unset"]


def test_a_chapter_that_is_not_in_the_book_and_ai_reading_without_a_place_are_refused(book):
    with pytest.raises(NotFound):
        book.see(WRITE, before_chapter("0" * 12))
    for who in (WRITE, PLAN, CHECK):
        with pytest.raises(InvalidInput):
            book.see(who, LATEST)


# ---- 写章看不到什么 ----


def _plant_everything_hidden(book: Book) -> None:
    """每一样写章不该看到的东西都放一份，文字里都有“天机”两个字；再放几样它该看到的，都有“明面”。"""
    town = book.entry(name="明面镇", intro="明面的镇子", rules=["明面的规矩"], later="天机：第三卷会烧掉")
    book.entry(name="天机备用", spare=True)
    book.entry(name="天机待定", pending=True)
    book.entry(name="天机新镇", born=book.ch[2])
    book.entry(kinds.SECRET, "天机真相", intro="天机：列车没有终点", rules=["天机细节"])
    book.entry(kinds.SECRET, "天机留白", intro="天机：为什么爆发", rules=["天机"], later="天机")
    book.do(builders.rule, town.partition(":")[2], "天机：AI 补的", pending=True)
    book.change(town, "intro", 3, value="天机：烧掉了", why="天机", quote="天机")
    book.change(town, "tags", 3, value=["天机"], pending=True)
    refused = book.entry(name="天机被拒", pending=True)
    book.do(setting_edit.reject, refused.partition(":")[2])
    edited = book.entry(name="明面旧名", intro="明面旧样子", rules=["明面旧规矩"], later="天机")
    book.do(setting_edit.propose, edited, {"name": "天机改名", "intro": "天机改过"}, rules=["天机新规矩"])

    hero = book.person("明面岑野", later="天机：会背叛", secret="天机：他是内鬼", identity="明面的司机")
    book.person("天机备用人", spare=True)
    book.person("天机待定人", pending=True)
    stranger = book.person("天机后来的人", born=book.ch[2])
    asked = book.entry(kinds.SECRET, "天机改前")
    book.do(setting_edit.propose, asked, {"intro": "天机改过"})
    changed = book.person("明面小夏", later="天机", secret="天机")
    book.do(setting_edit.propose, changed, {"intro": "天机改过"})
    book.item(hero, "资源", "明面的油", delta=40)
    book.item(hero, "能力", "天机能力", book.ch[2])
    book.item(hero, "资源", "天机资源", pending=True)
    book.change(hero, "secret", 1, value="天机：其实是双料内鬼", why="天机")
    book.do(
        characters.add_relation, hero.partition(":")[2], stranger.partition(":")[2], "天机", setting_changes.OPENING
    )
    book.item(hero, "状态", "明面的伤", value=f"伤是[[{stranger}|天机后来的人]]打的")
    power = {
        "systems": [
            {"name": "明面序列", "layers": [{"name": "途径"}], "items": [{"name": "明面火", "later": "天机：会封顶"}]}
        ]
    }
    abilities.put_abilities(book.root, book.nid, power)


def test_nothing_the_writer_must_not_know_is_in_anything_it_gets(book):
    _plant_everything_hidden(book)
    view = book.see(WRITE, before_chapter(book.ch[1]))
    assert "天机" not in everything(view)
    assert {x["name"] for x in view.entries} == {"明面镇", "明面旧名"}
    assert {x["name"] for x in view.people} == {"明面岑野", "明面小夏"}
    old = next(x for x in view.entries if x["name"] == "明面旧名")
    assert (old["intro"], [r["text"] for r in old["rules"]]) == ("明面旧样子", ["明面旧规矩"])
    assert "later" not in repr(view)


def test_planning_sees_what_the_writer_does_not_except_spare_and_future_things(book):
    """没点头的规划也不拿来用，和检查一样看改之前的；聊天要跟他谈这些，看得到。"""
    _plant_everything_hidden(book)
    planned, talked = (everything(book.see(who, before_chapter(book.ch[1]))) for who in (PLAN, TALK))
    for word in ("第三卷会烧掉", "列车没有终点", "为什么爆发", "其实是双料内鬼", "会封顶"):
        assert word in planned and word in talked
    for word in ("天机待定", "天机改过", "AI 补的", "天机资源"):
        assert word not in planned and word in talked
    for word in ("天机备用", "天机新镇", "天机被拒", "烧掉了", "天机能力", "天机后来的人（"):
        assert word not in planned and word not in talked
    assert "明面旧样子" in planned
    view = book.see(TALK, before_chapter(book.ch[1]))
    assert next(x for x in view.entries if x["name"] == "天机待定")["pending"] is True


def test_the_checker_sees_secrets_but_judges_by_what_the_author_has_accepted(book):
    _plant_everything_hidden(book)
    shown = everything(book.see(CHECK, before_chapter(book.ch[1])))
    assert "列车没有终点" in shown and "明面旧样子" in shown
    for word in ("天机待定", "天机改过", "天机新规矩", "AI 补的", "天机资源"):
        assert word not in shown
    assert "第三卷会烧掉" not in shown and "会封顶" not in shown and "天机备用" not in shown


def test_the_author_sees_everything_with_marks(book):
    _plant_everything_hidden(book)
    view = book.see(AUTHOR, LATEST)
    town = next(x for x in view.entries if x["name"] == "明面镇")
    assert town["intro"] == "天机：烧掉了" and town["changed"]["intro"] == {"times": 1, "last": 3}
    assert [p["value"] for p in town["proposals"]] == [["天机"]] and town["tags"] == []
    assert [("pending" in r) for r in town["rules"]] == [False, True]
    assert next(x for x in view.entries if x["name"] == "天机备用")["spare"] is True
    assert next(x for x in view.entries if x["name"] == "天机改名")["prev"]["name"] == "明面旧名"
    assert "天机被拒" not in repr(view)


def test_secrets_never_reach_the_writer_not_even_by_name_or_after_the_last_chapter(book):
    truth = book.entry(kinds.SECRET, "真相", intro="列车没有终点")
    hero = book.person(secret="他是内鬼")
    for moment in (OPENING, before_chapter(book.ch[3]), after_chapter(book.ch[3])):
        view = book.see(WRITE, moment)
        assert [x["name"] for x in view.roster()] == ["岑野"]
        assert view.full([truth]) == [] and "secret" not in view.full([hero])[0]
        for who in (PLAN, CHECK):
            text = book.see(who, moment).text([truth, hero])
            assert "列车没有终点" in text and "他是内鬼" in text


def test_asking_for_something_hidden_looks_the_same_as_asking_for_nothing(book):
    truth = book.entry(kinds.SECRET, "真相")
    town = book.entry()
    view = book.see(WRITE, before_chapter(book.ch[0]))
    assert [x["ref"] for x in view.full([truth, "entry:" + "0" * 12, town, town])] == [town]


def test_planning_and_checking_are_told_both_the_accepted_value_and_the_one_already_written(book):
    """第 1 章写完提的变化作者还没点头就接着写第 2 章：检查要两个值都知道，才不会拿旧等级判正文写错。"""
    hero = book.person()
    level = book.item(hero, "能力", "等级", value="序列 9")
    book.change(level, "now", 1, value="序列 8", pending=True)
    here = before_chapter(book.ch[1])
    assert book.holds(hero, WRITE, here)["等级"]["value"] == "序列 8", "正文已经写了，后面几章接着它写"
    assert book.holds(hero, WRITE, before_chapter(book.ch[0]))["等级"]["value"] == "序列 9"
    for who in (PLAN, CHECK):
        shown = book.holds(hero, who, here)["等级"]
        assert shown["value"] == "序列 9"
        assert shown["proposed"] == [{"chapter_no": 1, "title": "", "said": "序列 8"}]
        assert "等级：序列 9；第 1 章写成序列 8，还没确认" in book.see(who, here).text([hero])
        assert "proposed" not in book.holds(hero, who, before_chapter(book.ch[0]))["等级"]
    mine = book.holds(hero, AUTHOR, LATEST)["等级"]
    assert mine["value"] == "序列 9" and [p["value"] for p in mine["proposals"]] == ["序列 8"]


# ---- 各项怎么合起来 ----


def test_amounts_add_up_and_cells_a_change_does_not_mention_stay_as_they_were(book):
    hero = book.person()
    oil = book.item(hero, "资源", "油", delta=40, unit="升")
    book.change(oil, "now", 2, delta=-6)
    book.change(oil, "now", 3, status="待卖")

    def at(n):
        return book.holds(hero, WRITE, before_chapter(book.ch[n - 1]))["油"]

    assert [(at(n)["amount"], at(n)["status"]) for n in (1, 3, 4)] == [(40, "持有"), (34, "持有"), (34, "待卖")]
    assert at(4)["unit"] == "升"


def test_an_ended_state_is_gone_afterwards_but_still_there_before(book):
    hero = book.person()
    hurt = book.item(hero, "状态", "断腿", value="走不了", good=False)
    book.change(hurt, "now", 2, ended=True)
    assert book.holds(hero, WRITE, before_chapter(book.ch[1]))["断腿"]["good"] is False
    assert "断腿" not in book.holds(hero, WRITE, before_chapter(book.ch[2]))
    shown = book.holds(hero, AUTHOR, LATEST)["断腿"]
    assert shown["ended"] is True
    book.do(setting_changes.delete, shown["change_id"])  # 改回来
    assert book.holds(hero, WRITE, before_chapter(book.ch[2]))["断腿"]["value"] == "走不了"


def test_people_follow_their_factions_over_time_and_survive_the_faction(book):
    north = book.entry(kinds.FACTION, "北线车队")
    south = book.entry(kinds.FACTION, "头车会")
    elves = book.entry(kinds.FACTION, "精灵")
    hero = book.person(main=north, others=[elves])
    book.change(hero, "main", 2, value=south)

    def main(moment):
        found = book.one(hero, WRITE, moment)["main"]
        return found and found["name"]

    assert (main(OPENING), main(before_chapter(book.ch[2]))) == ("北线车队", "头车会")
    book.do(setting_edit.delete, south)
    assert main(before_chapter(book.ch[2])) is None and main(OPENING) == "北线车队"
    assert [x["name"] for x in book.one(hero, WRITE, OPENING)["others"]] == ["精灵"]


def test_each_rule_changes_ends_and_begins_on_its_own_and_stays_editable(book):
    town = book.entry(rules=["每月交税", "夜里禁行"])
    tax, night = (r["ref"] for r in book.one(town, AUTHOR, LATEST)["rules"])
    book.change(tax, "now", 2, value="每周交税")
    book.change(night, "now", 2, ended=True)
    book.do(builders.rule, town[6:], "进城要搜身", born=book.ch[2])
    here = [r["text"] for r in book.one(town, WRITE, before_chapter(book.ch[1]))["rules"]]
    later = [r["text"] for r in book.one(town, WRITE, before_chapter(book.ch[2]))["rules"]]
    assert (here, later) == (["每月交税", "夜里禁行"], ["每周交税", "进城要搜身"])
    book.do(entries.add_rule, town[6:], "作者后来补的")
    book.do(builders.rule, town[6:], "AI 补的", pending=True)
    book.do(entries.edit_rule, tax[5:], "每天交税")
    shown = book.one(town, AUTHOR, LATEST)["rules"]
    assert [(r["text"], r["ended"], "pending" in r) for r in shown] == [
        ("每天交税", False, False),
        ("夜里禁行", True, False),
        ("进城要搜身", False, False),
        ("作者后来补的", False, False),
        ("AI 补的", False, True),
    ]
    assert book.one(town, WRITE, before_chapter(book.ch[1]))["rules"][0]["text"] == "每月交税"


def test_marks_in_the_text_become_current_names_for_ai_and_stay_for_the_page(book):
    town = book.entry(name="旧名")
    gone = book.entry(name="早没了的镇")
    road = book.entry(name="公路", intro=f"通往[[{town}|旧名]]和[[{gone}|早没了的镇]]", links=[town, gone])
    book.do(setting_edit.edit, town, {"name": "新名"})
    book.do(setting_edit.delete, gone)
    for who in (WRITE, PLAN):
        shown = book.one(road, who, OPENING)
        assert shown["intro"] == ("通往新名和（略）" if who == WRITE else "通往新名和早没了的镇") and shown[
            "links"
        ] == [{"ref": town, "name": "新名"}]
    mine = book.one(road, AUTHOR, LATEST)
    assert f"[[{town}|旧名]]" in mine["intro"] and mine["links"] == [
        {"ref": town, "name": "新名"}
    ]  # 没了的不带出来，整份存回去才不会被拒


def test_a_mark_pointing_at_something_the_writer_cannot_see_does_not_give_its_name_away(book):
    truth = book.entry(kinds.SECRET, "永夜列车")
    road = book.entry(name="公路", intro=f"[[{truth}|永夜列车]]偶尔经过", links=[truth])
    shown = book.one(road, WRITE, OPENING)
    assert "永夜列车" not in repr(shown) and "偶尔经过" in shown["intro"]


# ---- 名单和文字 ----


def test_the_roster_gives_one_sentence_each_and_tells_namesakes_apart(book):
    north = book.entry(kinds.FACTION, "北线车队", intro="跑北线的车队。一共九辆车。")
    book.person("老张", tier="工具人", main=north, intro="修车的。话很少。")
    book.person("老张", tier="次要人物")
    lines = {(x["kind"], x["name"], x["line"]) for x in book.see(WRITE, OPENING).roster()}
    assert lines == {
        ("势力与种族", "北线车队", "跑北线的车队。"),
        ("人物", "老张", "工具人，北线车队。修车的。"),
        ("人物", "老张", "次要人物"),
    }


def test_a_person_reads_as_a_plain_introduction_without_a_status_section(book):
    power = {"systems": [{"name": "序列", "layers": [{"name": "途径"}], "items": [{"name": "风暴", "text": "控风"}]}]}
    saved = abilities.put_abilities(book.root, book.nid, power)["systems"][0]
    hero, friend = book.person(tier="主角", intro="护短的司机", tags=["松弛"]), book.person("小夏")
    book.item(hero, "能力", "途径", power=[saved["id"], saved["items"][0]["id"]])
    book.item(hero, "资源", "油", delta=40, unit="升")
    book.item(hero, "能力", "会修车")
    book.do(characters.add_relation, hero[7:], friend[7:], "当妹妹看", setting_changes.OPENING)
    text = book.see(WRITE, OPENING).text([hero, f"system:{saved['id']}"])
    assert text == (
        "岑野（主角）：护短的司机\n性格：松弛\n途径：序列 › 风暴\n油：40 升\n会修车\n和小夏：当妹妹看\n\n序列\n- 风暴：控风"
    )


def test_a_change_in_a_card_not_yet_adopted_keeps_its_place_when_the_card_is_deleted(book):
    """这样的章不占章号，记下的号不能是 0，否则卡一删就不知道排在哪了。"""
    card = builders.card(book.root, book.nid, pending=cardstore.PENDING_NEW)
    chapter = builders.chapter(book.root, book.nid, card)
    hero = book.person()
    book.item(hero, "状态", "断手", chapter)
    assert "断手" not in book.holds(hero, WRITE, before_chapter(book.ch[3]))
    shelf.delete_card(book.root, book.nid, card)
    assert "断手" not in book.holds(hero, WRITE, before_chapter(book.ch[3]))
    assert "断手" in book.holds(hero, AUTHOR, LATEST)


# ---- 章删掉以后排在哪 ----


def _value(book, hero, chapter) -> str:
    return book.holds(hero, WRITE, before_chapter(chapter))["值"]["value"]


def _hero_with_value(book) -> tuple[str, str]:
    hero = book.person()
    return hero, book.item(hero, "状态", "值", value="开场")


def test_deleting_chapters_one_after_another_in_front_of_a_lost_change_keeps_it_behind_them(tmp_path):
    book = Book(tmp_path, chapters=5)
    hero, item = _hero_with_value(book)
    book.change(item, "now", 3, value="第3章")
    for n in (2, 1, 0):
        chapterstore.delete_chapter(book.root, book.nid, book.card, book.ch[n])
    assert [_value(book, hero, book.ch[n]) for n in (3, 4)] == ["第3章", "第3章"]
    assert book.holds(hero, WRITE, OPENING)["值"]["value"] == "开场"


@pytest.mark.parametrize("order", [(2, 3), (3, 2)])
def test_two_lost_changes_side_by_side_keep_their_order_however_their_chapters_were_deleted(tmp_path, order):
    book = Book(tmp_path, chapters=5)
    hero, item = _hero_with_value(book)
    book.change(item, "now", 4, value="第4章")
    book.change(item, "now", 3, value="第3章")
    for n in order:
        chapterstore.delete_chapter(book.root, book.nid, book.card, book.ch[n])
    assert _value(book, hero, book.ch[4]) == "第4章"


def test_a_lost_change_does_not_slip_into_chapters_added_in_front_later(tmp_path):
    book = Book(tmp_path, chapters=5)
    hero, item = _hero_with_value(book)
    book.change(item, "now", 3, value="第3章")
    chapterstore.delete_chapter(book.root, book.nid, book.card, book.ch[2])
    front = builders.card(book.root, book.nid)
    shelf.move(book.root, book.nid, front, before_id=book.card)
    added = [builders.chapter(book.root, book.nid, front) for _ in range(5)]
    assert {_value(book, hero, c) for c in [*added, book.ch[0], book.ch[1]]} == {"开场"}
    assert _value(book, hero, book.ch[3]) == "第3章"


def test_a_lost_change_moves_with_its_card_even_when_it_was_in_the_first_chapter(book):
    hero, item = _hero_with_value(book)
    second = builders.card(book.root, book.nid)
    gone, stays = (builders.chapter(book.root, book.nid, second) for _ in range(2))
    book.do(setting_changes.add, item, "now", gone, value="第二张卡的第一章")
    chapterstore.delete_chapter(book.root, book.nid, second, gone)
    shelf.move(book.root, book.nid, second, before_id=book.card)
    assert _value(book, hero, stays) == _value(book, hero, book.ch[0]) == "第二张卡的第一章"
    assert book.holds(hero, WRITE, OPENING)["值"]["value"] == "开场"


def test_changes_in_several_chapters_of_a_deleted_card_keep_their_order(book):
    hero, item = _hero_with_value(book)
    book.change(item, "now", 2, value="第2章")
    book.change(item, "now", 1, value="第1章")  # 后登记的，发生得早
    after = builders.chapter(book.root, book.nid, builders.card(book.root, book.nid))
    shelf.delete_card(book.root, book.nid, book.card)
    assert _value(book, hero, after) == "第2章"


# ---- 引用标记不漏名字 ----


def test_the_writer_never_gets_a_name_the_author_has_not_accepted_or_has_deleted(book):
    town, truth = book.entry(name="旧名"), book.entry(kinds.SECRET, "天机")
    near = book.entry(name="庙", intro=f"靠近[[{town}|旧名]]，藏着[[{truth}|天机]]")
    book.do(setting_edit.propose, town, {"name": "天机改名"})
    book.do(setting_edit.delete, truth)
    assert book.one(near, WRITE, OPENING)["intro"] == "靠近旧名，藏着（略）"
    assert book.one(near, PLAN, OPENING)["intro"] == "靠近旧名，藏着天机"
    assert book.one(near, TALK, OPENING)["intro"] == "靠近天机改名，藏着天机"


def test_someone_first_seen_in_a_chapter_is_known_when_that_chapter_is_written(book):
    new = book.person("新人", born=book.ch[2])
    for who in (WRITE, PLAN, CHECK):
        seen = [book.one(new, who, before_chapter(book.ch[n])) is not None for n in range(4)]
        assert seen == [False, False, True, True]
        assert book.one(new, who, after_chapter(book.ch[1])) is None


@pytest.mark.parametrize(
    "changes, amount",
    [
        ([{"status": "持有"}, {"delta": -5.0}], None),  # 头一次没说有多少：花了几个也不知道还剩多少
        ([{"delta": 30.0}, {"ended": True}, {"delta": 10.0}], 10),  # 全没了再得，从零算
        ([{"delta": 30.0}, {"ended": True}, {"status": "持有"}, {"delta": 10.0}], None),
        ([{"delta": 30.0}, {"status": "待卖"}, {"delta": -5.0}], 25),
    ],
)
def test_an_amount_is_only_known_when_it_was_counted_from_the_start(changes, amount):
    rows = [setting_changes.ItemContent.model_validate(x) for x in changes]
    assert setting_changes.standing(rows)["amount"] == amount
