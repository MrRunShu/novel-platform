"""tests/builders.py：公共搭书函数搭出来的书，存储函数读得到。"""

import builders

from novel_platform.storage import (
    cardstore,
    chapterstore,
    kinds,
    lines,
    novels,
    seeds,
    setting_view,
    shelf,
    timeline,
    volumestore,
)


def test_builders_make_a_book_with_volumes_cards_chapters_people_lines_and_seeds(tmp_path):
    nid = builders.book(tmp_path)
    assert volumestore.list_volumes(tmp_path, nid) == []

    first_card = builders.card(tmp_path, nid)  # 不说哪一卷：不属于任何卷，也不会顺手建出一卷
    assert volumestore.list_volumes(tmp_path, nid) == []
    volume = builders.volume(tmp_path, nid, "风起")
    second_card = builders.card(tmp_path, nid)
    third_card = builders.card(tmp_path, nid, volume, body="# 潜入\n卡纲")
    written = builders.chapter(tmp_path, nid, first_card, body="他推开门。")
    planned = builders.planned_chapter(tmp_path, nid, first_card, story="逃出去")
    who = builders.person(tmp_path, nid, "林默")
    other = builders.person(tmp_path, nid, "周岚")  # 同一个默认势力，不重复建
    line = builders.line(tmp_path, nid, "求生")
    seed = builders.seed(tmp_path, nid)

    assert cardstore.card_volume(tmp_path, nid, first_card) is None
    assert cardstore.card_volume(tmp_path, nid, second_card) is None
    assert cardstore.card_volume(tmp_path, nid, third_card) == volume
    assert [x["id"] for x in shelf.story_order(tmp_path, nid)] == [first_card, volume, second_card]
    assert chapterstore.read_chapter(tmp_path, nid, written)["body"] == "他推开门。"
    assert chapterstore.read_chapter(tmp_path, nid, planned)["story"] == "逃出去"
    with novels.session(tmp_path, nid) as s:
        view = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
    [faction] = [e for e in view.entries if e["kind_id"] == kinds.FACTION]
    assert [(p["id"], p["main"]["ref"]) for p in view.people] == [(who, faction["ref"]), (other, faction["ref"])]
    assert [x["id"] for x in lines.list_lines(tmp_path, nid)] == [line]
    assert [x["id"] for x in seeds.list_seeds(tmp_path, nid)] == [seed]
