"""写章时的「上一章」跨卡怎么取。模型一律是假的。"""

import builders
import pytest
from conftest import PLAN_GUIDE, FakeChat
from fake_models import FakeModels

from novel_platform.service import Service
from novel_platform.storage import cardstore, chapterstore, shelf
from novel_platform.writing import bundle


@pytest.fixture
def env(tmp_path):
    model = FakeChat(responses=[])
    svc = Service(tmp_path, FakeModels(lambda: model), plan_guide=PLAN_GUIDE, check_chapter_end=False)
    nid = svc.create_novel("书")
    return svc, nid, builders.volume(tmp_path, nid), model


def add_card(svc, nid, body, slot="", pending_state=""):
    card = cardstore.new_card_id(svc.root, nid)
    shelf.add_card(svc.root, nid, card, body, pending=pending_state)
    return card


def write_done(svc, nid, card, title, body, summary):
    chapter = chapterstore.add_card_chapter(svc.root, nid, card, title, body)
    chapterstore.update_chapter(svc.root, nid, card, chapter["id"], {"summary": summary})
    return chapter["id"]


def previous(svc, nid, card, chapter):
    sections = bundle.assemble_bundle(svc.root, nid, card, chapter, guide=svc.chapter_task)["sections"]
    return next((s["text"] for s in sections if s["key"] == "previous"), "")


def planned(svc, nid, card, count=2):
    ids = [builders.planned_chapter(svc.root, nid, card, story=f"任务{n}") for n in range(count)]
    return ids


def test_first_chapter_of_a_card_gets_only_the_last_chapter_of_the_previous_written_card(env):
    svc, nid, _, _ = env
    a = add_card(svc, nid, "# 甲\n\n正文")
    write_done(svc, nid, a, "一", "甲第一章正文。", "甲第一章摘要")
    write_done(svc, nid, a, "二", "甲第二章正文，结尾在这里。", "甲第二章摘要")
    b = add_card(svc, nid, "# 乙\n\n正文")
    first = planned(svc, nid, b)[0]
    text = previous(svc, nid, b, first)
    assert text == "二\n\n甲第二章正文，结尾在这里。"


def test_a_chapter_with_written_chapters_before_it_in_its_own_card_does_not_cross_cards(env):
    svc, nid, _, _ = env
    a = add_card(svc, nid, "# 甲\n\n正文")
    write_done(svc, nid, a, "一", "甲正文", "甲摘要")
    b = add_card(svc, nid, "# 乙\n\n正文")
    own = write_done(svc, nid, b, "乙一", "乙正文", "乙摘要")
    (nxt,) = planned(svc, nid, b, 1)
    text = previous(svc, nid, b, nxt)
    assert text == "乙一\n\n乙正文"
    assert own


def test_the_first_card_of_a_volume_takes_the_last_written_chapter_before_it_in_the_story(env):
    """前文按故事的先后取，不看卷的边界：一张卡升格成卷，后面那张卡的前文不该因此消失。"""
    svc, nid, _, _ = env
    a = add_card(svc, nid, "# 甲\n\n正文")
    write_done(svc, nid, a, "一", "甲正文", "甲摘要")
    vol2 = shelf.create_volume(svc.root, nid)
    b = add_card(svc, nid, "# 乙\n\n正文")
    shelf.move(svc.root, nid, b, volume_id=vol2)
    (first,) = planned(svc, nid, b, 1)
    assert previous(svc, nid, b, first) == "一\n\n甲正文"


def test_an_unwritten_previous_card_is_skipped_for_the_nearest_card_that_has_written_chapters(env):
    svc, nid, _, _ = env
    a = add_card(svc, nid, "# 甲\n\n正文")
    write_done(svc, nid, a, "一", "甲正文", "甲摘要")
    b = add_card(svc, nid, "# 乙\n\n正文")
    planned(svc, nid, b)  # 排在 c 前面，但一章都还没写
    c = add_card(svc, nid, "# 丙\n\n正文")
    (first,) = planned(svc, nid, c, 1)
    assert "甲正文" in previous(svc, nid, c, first)


def test_a_half_written_previous_card_gives_its_last_done_chapter_and_a_pending_card_is_not_a_source(env):
    svc, nid, _, _ = env
    a = add_card(svc, nid, "# 甲\n\n正文")
    write_done(svc, nid, a, "一", "甲一正文", "甲一摘要")
    chapterstore.write_chapter_partial(svc.root, nid, a, "二", "写到一半")
    suggested = add_card(svc, nid, "# 建议\n\n正文", pending_state=cardstore.PENDING_NEW)
    write_done(svc, nid, suggested, "建一", "建议卡的正文", "建议卡摘要")
    c = add_card(svc, nid, "# 丙\n\n正文")
    (first,) = planned(svc, nid, c, 1)
    text = previous(svc, nid, c, first)
    assert text == "一\n\n甲一正文"
