"""storage/timeline.py：故事的先后和全书第几章。书下的卡和卷混着排时，没有卷的卡不能从章号、线、伏笔的先后里漏掉。"""

import builders
import pytest
from conftest import PLAN_GUIDE, FakeChat, outline_reply, split_reply
from fake_models import FakeModels
from fastapi.testclient import TestClient

from novel_platform.app import create_app
from novel_platform.errors import NotFound
from novel_platform.service import Service
from novel_platform.storage import (
    booktext,
    cardstore,
    chapterstore,
    novels,
    seeds,
    setting_view,
    shelf,
    timeline,
    turns,
    volumes,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.timeline import Timeline
from novel_platform.writing import bundle as bundle_mod


def _mixed(root):
    """书下的卡甲、卷乙（一张卡）、书下的卡丙依次排，各写一章。返回 (书, {名字: 卡}, {名字: 章}, 卷)。"""
    nid = builders.book(root)
    cards, chapters = {}, {}
    cards["甲"] = builders.card(root, nid, body="# 甲\n卡纲")
    volume = builders.volume(root, nid, "乙卷")
    cards["乙"] = builders.card(root, nid, volume, body="# 乙\n卡纲")
    cards["丙"] = builders.card(root, nid, body="# 丙\n卡纲")
    for name, card in cards.items():
        chapters[name] = builders.chapter(root, nid, card, body=f"{name}的正文。", title=name)
    return nid, cards, chapters, volume


def _order(root, nid) -> Timeline:
    with novels.session(root, nid) as s:
        return Timeline(s)


# ---- B18：没有卷和有卷混排 ----


def test_loose_cards_and_volumes_mixed_number_their_chapters_1_2_3_in_story_order(tmp_path):
    nid, cards, chapters, _ = _mixed(tmp_path)

    assert timeline.chapter_numbers(tmp_path, nid) == {chapters["甲"]: 1, chapters["乙"]: 2, chapters["丙"]: 3}
    assert _order(tmp_path, nid).card_ids == [cards["甲"], cards["乙"], cards["丙"]]
    book = booktext.read_book(tmp_path, nid)
    assert [(g["volume"] and g["volume"]["name"], [x["number"] for x in g["items"]]) for g in book["groups"]] == [
        (None, [1]),
        ("乙卷", [2]),
        (None, [3]),
    ]


def test_things_in_loose_cards_and_volumes_are_placed_in_story_order(tmp_path):
    nid, _, chapters, _ = _mixed(tmp_path)
    for name in ("丙", "甲", "乙"):
        builders.do(tmp_path, nid, seeds.add, f"{name}里埋的", chapters[name])
    got = builders.seed_places(tmp_path, nid)
    assert [x["label"] for x in got] == ["甲·全书第 1 章", "乙卷·乙·全书第 2 章", "丙·全书第 3 章"]  # 卷只写名字


def test_setting_changes_in_loose_cards_wait_for_their_chapter(tmp_path):
    nid, _, chapters, _ = _mixed(tmp_path)
    who = builders.person(tmp_path, nid, "林默")
    for name, value in (("甲", "序列 9"), ("丙", "序列 7")):
        builders.change(tmp_path, nid, who, fields.ABILITY, "序列", chapters[name], value=value)

    with novels.session(tmp_path, nid) as s:
        for name in ("乙", "丙"):  # 丙里的变化还没发生
            [person] = setting_view.read(s, setting_view.WRITE, timeline.before_chapter(chapters[name])).people
            assert [(i["name"], i["value"]) for i in person["items"]] == [("序列", "序列 9")]


def test_cards_before_a_card_cross_volumes_and_loose_cards_and_skip_unapproved_ones(tmp_path):
    nid, cards, _, volume = _mixed(tmp_path)
    builders.card(tmp_path, nid, volume, body="# 建议\n卡纲", source="ai", pending=cardstore.PENDING_NEW)
    last = builders.card(tmp_path, nid, body="# 丁\n卡纲")

    assert [c["title"] for c in timeline.approved_cards_before(tmp_path, nid, last)] == ["甲", "乙", "丙"]
    assert [c["title"] for c in timeline.approved_cards_before(tmp_path, nid, cards["乙"])] == ["甲"]
    assert timeline.approved_cards_before(tmp_path, nid, cards["甲"]) == []


def test_chapters_of_a_card_not_yet_accepted_take_no_number_and_sit_before_the_next_chapter(tmp_path):
    nid, cards, chapters, _ = _mixed(tmp_path)
    suggested = builders.card(tmp_path, nid, body="# 建议\n卡纲", source="ai", pending=cardstore.PENDING_NEW)
    shelf.move(tmp_path, nid, suggested, before_id=cards["丙"])
    waiting = builders.planned_chapter(tmp_path, nid, suggested)

    order = _order(tmp_path, nid)

    assert order.number(waiting) == 0 and order.number(chapters["丙"]) == 3
    assert order.chapter(chapters["乙"]).at < order.chapter(waiting).at < order.chapter(chapters["丙"]).at
    with pytest.raises(NotFound):
        timeline.chapter_place(tmp_path, nid, "a" * 12)


# ---- 章被删以后排在哪 ----


def test_promoting_a_card_keeps_things_where_they_were_and_only_adds_the_volume_name(tmp_path):
    nid, cards, chapters, _ = _mixed(tmp_path)
    builders.do(tmp_path, nid, seeds.add, "丙里埋的", chapters["丙"])
    [before] = builders.seed_places(tmp_path, nid)
    shelf.promote(tmp_path, nid, cards["丙"], "新卷")
    [after] = builders.seed_places(tmp_path, nid)
    assert (after["label"], after["no"], after["at"]) == ("新卷·丙·全书第 3 章", 3, before["at"])


def test_what_happened_in_a_deleted_chapter_stays_right_behind_the_place_it_was_at(tmp_path):
    nid, cards, chapters, _ = _mixed(tmp_path)
    for name in ("乙", "甲"):
        builders.do(tmp_path, nid, seeds.add, f"{name}里埋的", chapters[name])
    chapterstore.delete_chapter(tmp_path, nid, cards["乙"], chapters["乙"])
    first, second = builders.seed_places(tmp_path, nid)
    assert (first["what"], second["what"]) == ("甲里埋的", "乙里埋的")
    assert (second["gone"], second["no"], second["label"]) == (True, 1, "乙卷·乙·全书第 1 章之后（原来那一章已删）")
    assert timeline.chapter_numbers(tmp_path, nid)[chapters["丙"]] == 2


# ---- B19：升格、撤销升格、删卷都不丢章 ----


def test_promote_demote_and_delete_volume_keep_every_card_chapter_row_and_chapter_file(tmp_path):
    nid, cards, chapters, volume = _mixed(tmp_path)

    def texts():
        return {name: chapterstore.read_chapter(tmp_path, nid, c)["body"] for name, c in chapters.items()}

    before = texts()
    made = shelf.promote(tmp_path, nid, cards["甲"], "甲卷")
    assert texts() == before and timeline.chapter_numbers(tmp_path, nid)[chapters["甲"]] == 1
    shelf.demote(tmp_path, nid, made, confirm=True)
    assert texts() == before and cardstore.read_card(tmp_path, nid, cards["甲"])["volume_id"] is None
    assert [x["id"] for x in shelf.story_order(tmp_path, nid)] == [cards["甲"], volume, cards["丙"]]

    shelf.delete_volume(tmp_path, nid, volume)

    assert timeline.chapter_numbers(tmp_path, nid) == {chapters["甲"]: 1, chapters["丙"]: 2}
    for name in ("甲", "丙"):
        assert (tmp_path / nid / "chapters" / f"{chapters[name]}.md").is_file()
        assert chapterstore.read_chapter(tmp_path, nid, chapters[name])["body"] == before[name]


# ---- B3：书里一卷都没有，建卡、分章、写章都成 ----

CHAPTER = "# 入席\n\n第一段正文。\n\n第二段正文。"


def test_a_book_without_any_volume_can_split_a_card_write_a_chapter_and_read_it(tmp_path):
    model = FakeChat(
        responses=[split_reply([(1, 1), (2, 2)]), outline_reply("桥断了。", "上了船。"), CHAPTER, "罗兰入席。"]
    )
    svc = Service(tmp_path, FakeModels(lambda: model), plan_guide=PLAN_GUIDE, check_chapter_end=False)
    client = TestClient(create_app(svc))
    nid = client.post("/api/novels", json={"title": "书"}).json()["novel_id"]

    card = client.post(f"/api/novels/{nid}/cards", json={"body": "# 入山\n\n主角入山拜师"}).json()["id"]
    builders.steps(tmp_path, nid, card, "桥断了", "上了船")
    assert client.post(f"/api/novels/{nid}/cards/{card}/chapter-plan", json={}).status_code == 200
    builders.finish_jobs(svc, nid)
    assert builders.write(svc, nid, card).state == "done"
    assert client.get(f"/api/novels/{nid}/volumes").json() == []  # 一路上没有建出卷
    first, second = chapterstore.read_card_chapters(tmp_path, nid, card, statuses=chapterstore.CHAPTER_STATUSES)
    assert (first["status"], second["status"]) == ("done", "planned")
    assert timeline.chapter_numbers(tmp_path, nid) == {first["id"]: 1, second["id"]: 2}
    [group] = client.get(f"/api/novels/{nid}/book").json()["groups"]
    assert group["volume"] is None
    assert [(x["kind"], x.get("number")) for x in group["items"]] == [("chapter", 1)]  # 最后一章写完的正文之后不留空缺
    assert group["items"][0]["body"].startswith("第一段正文。")


def test_only_the_very_first_chapter_of_the_book_is_the_first_chapter_whatever_holds_it(tmp_path, fake_embedder):
    """「全书第一章」按全书章号判断：书下的卡的第一章算，卷里的卡排在它后面就不算。"""
    svc = Service(tmp_path, FakeModels(lambda: FakeChat(responses=[])), plan_guide=PLAN_GUIDE)
    nid = svc.create_novel("书")
    loose = builders.card(tmp_path, nid)
    in_volume = builders.card(tmp_path, nid, builders.volume(tmp_path, nid))
    first = builders.planned_chapter(tmp_path, nid, loose, story="开场")
    later = builders.planned_chapter(tmp_path, nid, in_volume, story="进卷")

    def switches(card_id, chapter_id):
        made = bundle_mod.assemble_bundle(tmp_path, nid, card_id, chapter_id, guide=svc.chapter_task)
        return made["derived_switches"]

    assert "全书第一章" in switches(loose, first)
    assert "全书第一章" not in switches(in_volume, later) and "一张卡的第一章" in switches(in_volume, later)


# ---- 退回之后的名字 ----


def test_an_unnamed_volume_is_called_by_a_plain_name_not_by_its_number(tmp_path):
    nid = builders.book(tmp_path)
    builders.card(tmp_path, nid)
    volume = builders.volume(tmp_path, nid)
    with turns.during("s", "t1"):
        builders.do(tmp_path, nid, volumes.write_cells, volume, {"ending": "AI 写的"}, "ai")
    builders.do(tmp_path, nid, volumes.write_cells, volume, {"ending": "作者又改了"}, "user")

    [kept] = turns.rewind(tmp_path, nid, ["t1"])

    assert kept["name"] == "未命名的卷" and "第" not in kept["name"]


# ---- 删章以后，挂在它上面的记录排在它当时真正的位置 ----


def _two_cards(root):
    """卡 A 两章、卡 B 三章，都写完；在 B3 埋一笔伏笔。返回 (书, A, B, B 的章)。"""
    nid = builders.book(root)
    a, b = builders.card(root, nid, body="# A\n卡纲"), builders.card(root, nid, body="# B\n卡纲")
    for _ in range(2):
        builders.chapter(root, nid, a)
    in_b = [builders.chapter(root, nid, b) for _ in range(3)]
    builders.do(root, nid, seeds.add, "B3 里的事", in_b[2])
    return nid, a, b, in_b


def _seen_when_writing(root, nid, chapter_id) -> list[str]:
    """排在这一章前面的事。"""
    here = _order(root, nid).chapter(chapter_id)
    return [x["what"] for x in builders.seed_places(root, nid) if x["at"] < here.at]


def test_a_chapter_deleted_after_chapters_were_added_in_front_does_not_leak_into_earlier_ones(tmp_path):
    """事情记在「全书第 5 章」；后来前面多了三章，它那一章成了第 8 章，再被删掉。
    它该排在 B2 之后：写 B1、B2 时看不到它（看到了就是提前泄露后面的事）。"""
    nid, a, b, in_b = _two_cards(tmp_path)
    for _ in range(3):
        builders.chapter(tmp_path, nid, a)

    chapterstore.delete_chapter(tmp_path, nid, b, in_b[2])

    assert _seen_when_writing(tmp_path, nid, in_b[0]) == []
    assert _seen_when_writing(tmp_path, nid, in_b[1]) == []
    [left] = builders.seed_places(tmp_path, nid)
    assert (left["gone"], left["no"], left["label"]) == (True, 7, "B·全书第 7 章之后（原来那一章已删）")


def test_a_chapter_deleted_after_a_card_was_put_in_front_keeps_its_real_place(tmp_path):
    nid, a, b, in_b = _two_cards(tmp_path)
    front = cardstore.new_card_id(tmp_path, nid)
    shelf.add_card(tmp_path, nid, front, "# 序\n卡纲", before_id=a)
    for _ in range(4):
        builders.chapter(tmp_path, nid, front)

    chapterstore.delete_chapter(tmp_path, nid, b, in_b[2])

    assert _seen_when_writing(tmp_path, nid, in_b[1]) == []
    assert builders.seed_places(tmp_path, nid)[0]["no"] == 8


def test_deleting_a_volume_puts_what_happened_in_it_behind_the_card_in_front(tmp_path):
    nid, a, b, _ = _two_cards(tmp_path)
    builders.chapter(tmp_path, nid, a)  # 前面多一章：B3 是第 6 章
    shelf.delete_volume(tmp_path, nid, shelf.promote(tmp_path, nid, b, "B 卷"))
    [left] = builders.seed_places(tmp_path, nid)
    assert (left["no"], left["label"]) == (3, "A·全书第 3 章之后（原来那一章已删）")
