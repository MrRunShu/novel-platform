"""「这章有什么戏」里程序看得出来的那几样：按章的位置、埋收伏笔判断。它们只是名字，写进写章的检索文字里，由检索决定用哪些技巧。"""


def derived_switches(*, book_chapter_no: int, is_first: bool, is_last: bool, tags: list[str], seeds: dict) -> list[str]:
    """book_chapter_no 是全书第几章；is_first、is_last 是不是这张卡的第一章、最后一章；seeds 见 seeds.seeds_of_chapter。"""
    found = {
        "全书第一章": book_chapter_no == 1,
        "一张卡的第一章": is_first,
        "一张卡的最后一章": is_last,
        "这一章埋伏笔": bool(seeds["plant"]),
        "这一章埋伏笔且书是悬疑": bool(seeds["plant"]) and any("悬疑" in x for x in tags),
        "这一章收伏笔": bool(seeds["close"]),
    }
    return [name for name, hit in found.items() if hit]
