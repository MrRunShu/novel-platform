"""程序按章的位置和这一章的伏笔判断出的开关名。"""

from novel_platform.skills.switches import derived_switches


def names(**over) -> list[str]:
    plain = {"book_chapter_no": 9, "is_first": False, "is_last": False, "tags": [], "seeds": {"plant": [], "close": []}}
    return derived_switches(**{**plain, **over})


def test_first_and_last_chapters():
    assert names() == []
    assert names(book_chapter_no=1, is_first=True) == ["全书第一章", "一张卡的第一章"]
    assert names(book_chapter_no=0, is_first=True) == ["一张卡的第一章"]  # 不占章号的章
    assert names(is_last=True) == ["一张卡的最后一章"]


def test_seeds_and_a_mystery_book():
    plants, closes = {"plant": [{}], "close": []}, {"plant": [], "close": [{}]}
    assert names(seeds=plants, tags=["升级流"]) == ["这一章埋伏笔"]
    assert names(seeds=plants, tags=["悬疑"]) == ["这一章埋伏笔", "这一章埋伏笔且书是悬疑"]
    assert names(seeds=closes, tags=["悬疑"]) == ["这一章收伏笔"]
