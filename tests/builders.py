"""测试用的公共搭书函数。

为什么有它：存储函数的参数还会变（卡不再必须属于卷、人物分栏）。测试只说「要一本有两卷三卡的书」，怎么调存储函数
收在这里；参数变的时候改这一个文件，不用逐份改测试。

约定：第一个参数是数据目录 root（测试里就是 tmp_path），第二个是书 id，其余都有默认值；返回新对象的 id（字符串）。

    import builders

    nid = builders.book(tmp_path)                    # 空书，没有卷
    vol = builders.volume(tmp_path, nid)             # 新卷，排在最后
    card = builders.card(tmp_path, nid)              # 卡，放进最后一卷；一卷都没有就先建一卷
    card2 = builders.card(tmp_path, nid, vol, body="# 卡名\n卡纲")
    ch = builders.chapter(tmp_path, nid, card)       # 写完的一章
    todo = builders.planned_chapter(tmp_path, nid, card, task="本章任务")
    who = builders.person(tmp_path, nid, "林默")      # 派系按名字找，没有就建
    line = builders.line(tmp_path, nid, "主线")
    seed = builders.seed(tmp_path, nid, "墙上的猎枪")

    old = builders.book_v27(tmp_path, volumes=2, cards=3, chapters=5)   # 一本 27 版的旧书，测升级用
    older = builders.book_v27(tmp_path, upgraded=True)                   # 同是 27 版，但是从更早的版本升上来的结构

以前写 plan.first_volume(root, nid) 再把卷传给 add_card 的测试，改成 builders.card(root, nid) 就不用再碰卷。
"""

import sqlite3
import uuid
from pathlib import Path

from novel_platform.storage import docs, lines, novels, plan, seeds

# 27 版的建表语句，两份都固定不改。同是 27 版，表和列一样，列的先后和默认值的写法不同：
SCHEMA_V27 = Path(__file__).with_name("schema_v27.sql")  # 新建的库：按模型一次建全
SCHEMA_V27_UPGRADED = Path(__file__).with_name(
    "schema_v27_upgraded.sql"
)  # 老书：从早先的版本一版版升上来，后加的列排在末尾


def book(root: Path, title: str = "测试书") -> str:
    """一本空书，没有卷。"""
    return novels.create(root, title)


def volume(root: Path, novel_id: str) -> str:
    """排在最后的新卷。"""
    return plan.create_volume(root, novel_id)


def card(root: Path, novel_id: str, volume_id: str | None = None, body: str = "# 卡\n卡纲") -> str:
    """一张故事卡，排在卷末。不说哪一卷就放进最后一卷，一卷都没有就先建一卷。"""
    if volume_id is None:
        existing = plan.list_volumes(root, novel_id)
        volume_id = existing[-1]["id"] if existing else volume(root, novel_id)
    card_id = plan.new_card_id(root, novel_id)
    plan.add_card(root, novel_id, card_id, "", body, volume=volume_id)
    return card_id


def chapter(root: Path, novel_id: str, card_id: str, body: str = "正文。", title: str = "章") -> str:
    """一章写完的正文，排在卡末。"""
    volume_id = plan.card_volume(root, novel_id, card_id)
    return plan.add_card_chapter(root, novel_id, card_id, title, body, volume=volume_id)["id"]


def planned_chapter(root: Path, novel_id: str, card_id: str, task: str = "") -> str:
    """一章还没写的（只有计划），排在卡末。"""
    volume_id = plan.card_volume(root, novel_id, card_id)
    return plan.add_planned_chapter(root, novel_id, card_id, volume=volume_id, task=task)["id"]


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


def v27_chapter_text(number: int) -> str:
    """book_v27 给全书第 number 章（从 1 起）写的章文件内容。"""
    return f"# 第 {number} 章\n\n第 {number} 章的正文。"


def book_v27(root: Path, volumes: int = 1, cards: int = 1, chapters: int = 1, *, upgraded: bool = False) -> str:
    """一本库版本是 27 的旧书，返回书 id。用固定的建表语句和手写 SQL 造，不经过模型和存储函数：
    模型以后怎么变，造出来的都是 27 版当年的样子。造完没有打开过，第一次用存储函数读它才会触发升级。

    upgraded=False 是 27 版时新建的书的结构，True 是更早建的、一路升到 27 的老书的结构（用户手里的书多是这种）。
    测升级步要两种都跑：列的先后不同，搬数据时没写明列名的升级步只在老书上出错。

    卡轮流放进各卷（第 i 张卡进第 i % volumes 卷），章轮流放进各卡，同一个父对象下的 position 从 1 起连续。
    id 是固定的：卷 vol000000001、卡 card00000001、章 chap00000001，依次加一；章文件内容见 v27_chapter_text。"""
    novel_id = uuid.uuid4().hex
    folder = Path(root) / novel_id
    (folder / "chapters").mkdir(parents=True)
    conn = sqlite3.connect(folder / "book.db")
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript((SCHEMA_V27_UPGRADED if upgraded else SCHEMA_V27).read_text(encoding="utf-8"))
        conn.execute(
            "INSERT INTO books (id, title, created, world_done) VALUES (?, '旧书', '2026-12-01T00:00:00+00:00', '[]')",
            (novel_id,),
        )
        volume_ids = [f"vol{n:09d}" for n in range(1, volumes + 1)]
        card_ids = [f"card{n:08d}" for n in range(1, cards + 1)]
        for n, volume_id in enumerate(volume_ids, 1):
            conn.execute(
                "INSERT INTO volumes (id, position, name, outline, created) VALUES (?, ?, ?, '', '2026-12-01')",
                (volume_id, n, f"第 {n} 卷"),
            )
        for i, card_id in enumerate(card_ids):
            conn.execute(
                "INSERT INTO cards (id, volume_id, position, slot, status, source, created, body, updated_at)"
                " VALUES (?, ?, ?, '', '施工中', 'self', '2026-12-01', ?, '2026-12-01T00:00:00+00:00')",
                (card_id, volume_ids[i % volumes], i // volumes + 1, f"# 第 {i + 1} 张卡\n卡纲"),
            )
        for i in range(chapters):
            chapter_id = f"chap{i + 1:08d}"
            conn.execute(
                "INSERT INTO chapters (id, card_id, position, status, source, created)"
                " VALUES (?, ?, ?, 'done', 'self', '2026-12-01')",
                (chapter_id, card_ids[i % cards], i // cards + 1),
            )
            (folder / "chapters" / f"{chapter_id}.md").write_text(
                v27_chapter_text(i + 1), encoding="utf-8", newline="\n"
            )
        conn.commit()
    finally:
        conn.close()
    return novel_id
