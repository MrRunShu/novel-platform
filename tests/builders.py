"""测试用的公共搭书函数。

为什么有它：存储函数的参数还会变（卡不再必须属于卷、人物分栏）。测试只说「要一本有两卷三卡的书」，怎么调存储函数
收在这里；参数变的时候改这一个文件，不用逐份改测试。

约定：第一个参数是数据目录 root（测试里就是 tmp_path），第二个是书 id，其余都有默认值；返回新对象的 id（字符串）。

    import builders

    nid = builders.book(tmp_path)                    # 空书，没有卷
    card = builders.card(tmp_path, nid)              # 卡，不属于任何卷，排在书下那一列的最后
    vol = builders.volume(tmp_path, nid)             # 新卷，排在书下那一列的最后
    card2 = builders.card(tmp_path, nid, vol, body="# 卡名\n卡纲")   # 要测卷里的卡，写明是哪一卷
    ch = builders.chapter(tmp_path, nid, card)       # 写完的一章
    todo = builders.planned_chapter(tmp_path, nid, card, task="本章任务")
    who = builders.person(tmp_path, nid, "林默")      # 派系按名字找，没有就建
    line = builders.line(tmp_path, nid, "主线")
    seed = builders.seed(tmp_path, nid, "墙上的猎枪")

卡默认不属于任何卷：书可以一卷都没有，这是平常的样子。测试要卷，就自己建卷、把卷传给 card。
"""

from pathlib import Path

from novel_platform.storage import cardstore, chapterstore, docs, lines, novels, seeds, shelf


def book(root: Path, title: str = "测试书") -> str:
    """一本空书，没有卷。"""
    return novels.create(root, title)


def volume(root: Path, novel_id: str, name: str = "") -> str:
    """一卷，排在书下那一列的最后。"""
    return shelf.create_volume(root, novel_id, name)


def card(root: Path, novel_id: str, volume_id: str | None = None, body: str = "# 卡\n卡纲", **fields) -> str:
    """一张故事卡，排在那一列的最后。不说哪一卷就不属于任何卷。fields 原样交给 shelf.add_card（source、pending）。"""
    card_id = cardstore.new_card_id(root, novel_id)
    shelf.add_card(root, novel_id, card_id, body, volume_id=volume_id, **fields)
    return card_id


def chapter(root: Path, novel_id: str, card_id: str, body: str = "正文。", title: str = "章") -> str:
    """一章写完的正文，排在卡末。"""
    return chapterstore.add_card_chapter(root, novel_id, card_id, title, body)["id"]


def planned_chapter(root: Path, novel_id: str, card_id: str, task: str = "") -> str:
    """一章还没写的（只有计划），排在卡末。"""
    return chapterstore.add_planned_chapter(root, novel_id, card_id, task=task)["id"]


def person(root: Path, novel_id: str, name: str = "林默", faction: str = "主角一方", body: str = "") -> str:
    """一个人物。派系按名字找，没有就建。"""
    listed = docs.list_docs(root, novel_id, {})
    found = next((d for d in listed if d["kind"] == docs.FACTION and d["name"] == faction), None)
    faction_id = (found or docs.create_faction(root, novel_id, faction, {}))["id"]
    return docs.add_person(root, novel_id, faction_id, {"name": name, "tags": [], "body": body})["id"]


def line(root: Path, novel_id: str, name: str = "主线", role: str = "") -> str:
    """一条线。"""
    return lines.create_line(root, novel_id, name, role)["id"]


def seed(root: Path, novel_id: str, what: str = "墙上的猎枪") -> str:
    """一笔伏笔，还没埋。"""
    return seeds.add_seed(root, novel_id, what)["id"]
