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
    place = builders.entry(tmp_path, nid, kinds.PLACE, "灰河镇", intro="一座小镇")   # 设定的新存法：一条设定
    hero = builders.character(tmp_path, nid, "岑野", tier="主角")                      # 设定的新存法：一个人物

    done = builders.write(svc, nid, card)            # 在后台写下一章并等它结束，看 done.state / done.text / done.done
    with builders.busy_card(svc, nid, card): ...     # 这张卡正有一件大活占着

    old = builders.book_v27(tmp_path, volumes=2, cards=3, chapters=5)   # 一本 27 版的旧书，测升级用
    older = builders.book_v27(tmp_path, upgraded=True)                   # 同是 27 版，但是从更早的版本升上来的结构

卡默认不属于任何卷：书可以一卷都没有，这是平常的样子。测试要卷，就自己建卷、把卷传给 card。
"""

import sqlite3
import uuid
from contextlib import ExitStack
from pathlib import Path

from novel_platform.storage import (
    cardstore,
    chapterstore,
    characters,
    docs,
    entries,
    lines,
    novels,
    seeds,
    shelf,
)
from novel_platform.writing.write_chapter import KIND as WRITE_KIND
from novel_platform.writing.write_chapter import start_writing

# 27 版的建表语句，两份都固定不改。同是 27 版，表和列一样，列的先后和默认值的写法不同：
SCHEMA_V27 = Path(__file__).with_name("schema_v27.sql")  # 新建的库：按模型一次建全
SCHEMA_V27_UPGRADED = Path(__file__).with_name(
    "schema_v27_upgraded.sql"
)  # 老书：从早先的版本一版版升上来，后加的列排在末尾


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


def entry(root: Path, novel_id: str, kind_id: str, name: str = "灰河镇", **cells) -> str:
    """一条设定（新存法），返回引用 "entry:<id>"。cells 原样交给 entries.create。"""
    with novels.session(root, novel_id) as s:
        return f"entry:{entries.create(s, kind_id, name, **cells)}"


def character(root: Path, novel_id: str, name: str = "岑野", **cells) -> str:
    """一个人物（新存法），返回引用 "person:<id>"。cells 原样交给 characters.create。"""
    with novels.session(root, novel_id) as s:
        return f"person:{characters.create(s, name, **cells)}"


# ---- 后台活 ----

_JOB_SECONDS = 30  # 等一件活结束最多这么久：假模型下几十毫秒就完，等满就是卡死了


class Written:
    """一件写章的活结束后的样子：最后的那一行（job）和它从开始到结束发过的事件（events，[(事件名, 数据)]）。"""

    def __init__(self, job: dict, events: list[tuple[str, dict]]) -> None:
        self.job = job
        self.events = events

    @property
    def state(self) -> str:
        return self.job["state"]

    @property
    def error(self) -> str:
        return self.job["error"]

    @property
    def detail(self) -> dict:
        return self.job["detail"]

    @property
    def done(self) -> dict:
        """最后写完的那一章的结果。"""
        return self.detail["done"][-1]

    @property
    def rows(self) -> list[dict]:
        """这件活每一次变化后的整行，按先后。"""
        return [data for name, data in self.events if name == "job"]

    @property
    def steps(self) -> list[str]:
        """走过的步，按先后，相邻重复的只留一个。"""
        steps = [row["step"] for row in self.rows if row["step"]]
        return [step for n, step in enumerate(steps) if n == 0 or steps[n - 1] != step]

    @property
    def started(self) -> dict:
        """第一次进到「正在写」那一刻，说的是哪一章、什么模式、目标字数。"""
        row = next(row for row in self.rows if row["step"] == "writing")
        return {key: row["detail"][key] for key in ("chapter_id", "position", "mode", "target_words")}

    @property
    def titles(self) -> list[str]:
        """逐字输出里发过的章名（每章开头清空的那一次不算）。"""
        return [d["title"] for name, d in self.events if name == "live" and "title" in d and "chapter_id" not in d]

    @property
    def text(self) -> str:
        """逐字输出的正文。"""
        return "".join(data["text"] for name, data in self.events if name == "token")


def finish_jobs(svc, novel_id: str) -> None:
    """等这本书所有在跑的活结束。"""
    for job in svc.jobs.snapshot(novel_id)["jobs"]:
        assert svc.jobs.wait(job["id"], _JOB_SECONDS), f"{job['label']}一直没结束"


def start_write(svc, novel_id: str, card_id: str, *, items=None, rest=False, mode="new", **kw) -> dict:
    """开始写章，不等它，返回这件活。不给 items 就是写一章：mode、chapter_id、idea 说写哪一章、怎么写。"""
    clock = {key: kw.pop(key) for key in ("autosave_every", "clock") if key in kw}
    return start_writing(svc, novel_id, card_id, [{"mode": mode, **kw}] if items is None else items, rest=rest, **clock)


def write(svc, novel_id: str, card_id: str, **kw) -> Written:
    """写章并等它结束。参数同 start_write。"""
    cursor = svc.jobs.snapshot(novel_id)["cursor"]
    job = start_write(svc, novel_id, card_id, **kw)
    assert svc.jobs.wait(job["id"], _JOB_SECONDS), "写章一直没结束"
    events = [event[1:] for event in svc.jobs.feed(novel_id).since(cursor)]
    final = next(row for row in svc.jobs.snapshot(novel_id)["jobs"] if row["id"] == job["id"])
    return Written(final, [(name, data) for name, data in events if data.get("id", data.get("job_id")) == job["id"]])


def stop_card(svc, novel_id: str, card_id: str) -> None:
    """点「停止」：叫停这张卡上正在干的活，不等它。"""
    holder = svc.jobs.holder(novel_id, card_id)
    if holder is not None:
        svc.jobs.stop(novel_id, holder["id"])


def busy_card(svc, novel_id: str, card_id: str, label: str = "写第 1 章") -> ExitStack:
    """让这张卡正有一件大活占着（默认装成在写章），返回时已经占上。用 with 包着，或者用完调 close() 放掉。"""
    stack = ExitStack()
    stack.enter_context(svc.jobs.hold(novel_id, card_id, WRITE_KIND, label))
    return stack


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
