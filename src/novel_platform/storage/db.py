"""每本书一个 SQLite 库（<书目录>/book.db），SQLAlchemy 2.0 ORM。storage 里只依赖 models 和给连接装触发器的 turns；
书存不存在由 novels.session 先查。

写事务一开始就拿写锁（BEGIN IMMEDIATE）：先读后写的操作（取下一个序号、重排顺序）才不会和别的线程交叉。
"""

import hashlib
import json
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, event, inspect, select
from sqlalchemy.orm import Session, sessionmaker

from novel_platform.storage import turns
from novel_platform.storage.models import (
    AuthorMarks,
    Base,
    Beat,
    Book,
    ChatSession,
    Doc,
    Fact,
    Faction,
    Knowing,
    Line,
    LineEntry,
    LineRecord,
    Person,
    PersonState,
    Resource,
    ResourceChange,
    SchemaInfo,
    Seed,
    SeenChapter,
    Shift,
    TurnLog,
    Unit,
)

DB_FILE = "book.db"
_BUSY_SECONDS = 30  # 别的线程在写时最多等这么久


def _add_doc_tables(conn: Connection) -> None:
    """1 -> 2：设定、派系、人物进库。"""
    Base.metadata.create_all(conn, tables=[Doc.__table__, Faction.__table__, Person.__table__])


def _add_book_state_tables(conn: Connection) -> None:
    """2 -> 3：书本身、作者标记、看过的章进库。"""
    Base.metadata.create_all(conn, tables=[Book.__table__, AuthorMarks.__table__, SeenChapter.__table__])


def _add_last_opened(conn: Connection) -> None:
    """3 -> 4：书架按最近打开排。旧书的初值取记过的"上次位置"时间，没有就用创建时间。
    2 -> 3 用的是当前模型建表，新建出来的 books 表已经带这一列，所以先看有没有。"""
    columns = {c["name"] for c in inspect(conn).get_columns(Book.__tablename__)}
    if "last_opened" not in columns:
        conn.exec_driver_sql("ALTER TABLE books ADD COLUMN last_opened TEXT")
    conn.exec_driver_sql(
        "UPDATE books SET last_opened = COALESCE(json_extract(last_position, '$.time'), NULLIF(created, '')) "
        "WHERE last_opened IS NULL"
    )


# 4 -> 5 新增的列：(表, 列, 定义)。定义里的默认值保证旧行读出来是 ''／'[]'，不是 None
_CHAPTER_PLAN_COLUMNS = (
    ("cards", "endpoint", "TEXT NOT NULL DEFAULT ''"),
    ("chapters", "task", "TEXT NOT NULL DEFAULT ''"),
    ("chapters", "end_state", "TEXT NOT NULL DEFAULT ''"),
    ("chapters", "needs", "JSON NOT NULL DEFAULT '[]'"),
    ("chapters", "withheld", "JSON NOT NULL DEFAULT '[]'"),
    ("chapters", "summary", "TEXT NOT NULL DEFAULT ''"),
    ("chapters", "check", "JSON"),
    ("chapters", "bundle", "JSON"),
)


def _add_chapter_plan(conn: Connection) -> None:
    """4 -> 5：卡的终点、章的计划字段、变化表。先看列在不在，和别的升级一样容忍"表是按当前模型建的"。"""
    inspector = inspect(conn)
    for table, column, definition in _CHAPTER_PLAN_COLUMNS:
        if column not in {c["name"] for c in inspector.get_columns(table)}:
            conn.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN "{column}" {definition}')
    Base.metadata.create_all(conn, tables=[Shift.__table__])


# 5 -> 6 新增的列：建议卡状态（pending、snapshot）、进过（entered）、"AI 刚改"（ai_touched）
_SUGGESTION_COLUMNS = (
    ("cards", "pending", "TEXT NOT NULL DEFAULT ''"),
    ("cards", "entered", "BOOLEAN NOT NULL DEFAULT 0"),
    ("cards", "snapshot", "JSON"),
    ("cards", "ai_touched", "BOOLEAN NOT NULL DEFAULT 0"),
    ("chapters", "ai_touched", "BOOLEAN NOT NULL DEFAULT 0"),
)


def _add_suggestion_state(conn: Connection) -> None:
    """5 -> 6：建议卡状态等新列一次建全；来源 auto 并入 ai。先看列在不在，同样容忍"表是按当前模型建的"。
    存量卡一律是普通卡（pending 为空），并算进过：旧库里的 AI 卡不能突然变成待采纳的样子。"""
    inspector = inspect(conn)
    added = set()
    for table, column, definition in _SUGGESTION_COLUMNS:
        if column not in {c["name"] for c in inspector.get_columns(table)}:
            conn.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN "{column}" {definition}')
            added.add((table, column))
    if ("cards", "entered") in added:  # 新库里这列是新建的、本来就没有存量卡；只有真的刚加列才补成"进过"
        conn.exec_driver_sql("UPDATE cards SET entered = 1")
    for table in ("cards", "chapters"):
        conn.exec_driver_sql(f"UPDATE {table} SET source = 'ai' WHERE source = 'auto'")


# 6 -> 7 新增的表和列。unit_id 带外键，ALTER 只允许默认 NULL，正好是"没有单元"
_LINE_TABLES = (Unit, Line, LineRecord, LineEntry, PersonState, Resource, ResourceChange)
_JSON_LIST = "JSON NOT NULL DEFAULT '[]'"
_TEXT = "TEXT NOT NULL DEFAULT ''"
_LINE_COLUMNS = (
    ("chapters", "unit_id", "TEXT REFERENCES units(id) ON DELETE SET NULL"),
    ("chapters", "lines", _JSON_LIST),
    ("cards", "planned_resources", _JSON_LIST),
    ("cards", "idea", _TEXT),
    ("cards", "people", _JSON_LIST),
    ("cards", "attached_lines", _JSON_LIST),
    ("cards", "questions", _JSON_LIST),
    ("cards", "touched", _JSON_LIST),
    ("cards", "candidate_lines", _JSON_LIST),
    ("volumes", "idea", _TEXT),
    ("volumes", "tone", _TEXT),
    ("volumes", "line_ids", _JSON_LIST),
    ("volumes", "touched", _JSON_LIST),
    ("books", "abilities", "JSON"),
    ("books", "line_serial", "INTEGER NOT NULL DEFAULT 0"),
)


def _add_lines_and_resources(conn: Connection) -> None:
    """6 -> 7：线、线记录、人物状态与资源、故事单元的表，以及卡、章、卷、书上的新列。
    先看表和列在不在，容忍"表是按当前模型建的"；旧行读出来是 ''／[]／0，不是 None。"""
    Base.metadata.create_all(conn, tables=[m.__table__ for m in _LINE_TABLES])
    inspector = inspect(conn)
    for table, column, definition in _LINE_COLUMNS:
        if column not in {c["name"] for c in inspector.get_columns(table)}:
            conn.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN "{column}" {definition}')


def _add_abilities_proposal(conn: Connection) -> None:
    """7 -> 8：书上存聊天里 AI 提的待确认能力与规则修改。先看列在不在，容忍"表是按当前模型建的"。"""
    if "abilities_proposal" not in {c["name"] for c in inspect(conn).get_columns(Book.__tablename__)}:
        conn.exec_driver_sql("ALTER TABLE books ADD COLUMN abilities_proposal JSON")


_DIRECTION_COLUMNS = (
    ("volumes", "outline_directions", "JSON"),
    ("volumes", "outline_proposal", "JSON"),
    ("cards", "directions", "JSON"),
)


def _add_directions(conn: Connection) -> None:
    """8 -> 9：卷和卡上存 AI 提的方向、卷上存待采纳的卷纲草稿。先看列在不在，容忍"表是按当前模型建的"。"""
    inspector = inspect(conn)
    for table, column, definition in _DIRECTION_COLUMNS:
        if column not in {c["name"] for c in inspector.get_columns(table)}:
            conn.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN "{column}" {definition}')


def _add_state_state(conn: Connection) -> None:
    """9 -> 10：人物状态也能是待确认的（金手指补完时由模型提出）；旧行都是已确认的空串。先看列在不在，容忍"表是按当前模型建的"。"""
    if "state" not in {c["name"] for c in inspect(conn).get_columns(PersonState.__tablename__)}:
        conn.exec_driver_sql("ALTER TABLE person_states ADD COLUMN state TEXT NOT NULL DEFAULT ''")


def _add_planned_at(conn: Connection) -> None:
    """10 -> 11：卡上记章表规划的时间。先看列在不在，容忍"表是按当前模型建的"；老卡是空串（不提示）。"""
    if "planned_at" not in {c["name"] for c in inspect(conn).get_columns("cards")}:
        conn.exec_driver_sql("ALTER TABLE cards ADD COLUMN planned_at TEXT NOT NULL DEFAULT ''")


def _add_replan_memory(conn: Connection) -> None:
    """11 -> 12：卡上记被拒绝的新线和规划时的输入指纹。先看列在不在，容忍"表是按当前模型建的"；老卡是 []／空串。"""
    columns = {c["name"] for c in inspect(conn).get_columns("cards")}
    if "rejected_lines" not in columns:
        conn.exec_driver_sql(f'ALTER TABLE cards ADD COLUMN "rejected_lines" {_JSON_LIST}')
    if "planned_inputs" not in columns:
        conn.exec_driver_sql(f'ALTER TABLE cards ADD COLUMN "planned_inputs" {_TEXT}')


def _add_update_error(conn: Connection) -> None:
    """12 -> 13：章上记"写完后更新"失败的原因（空串＝没失败）。先看列在不在，容忍"表是按当前模型建的"。"""
    if "update_error" not in {c["name"] for c in inspect(conn).get_columns("chapters")}:
        conn.exec_driver_sql(f'ALTER TABLE chapters ADD COLUMN "update_error" {_TEXT}')


def _add_resource_amount(conn: Connection) -> None:
    """13 -> 14：资源有单位、资源变化有增减量（数量由增减量相加得出）。先看列在不在，容忍"表是按当前模型建的"；老行单位是空串、增减量是空。"""
    inspector = inspect(conn)
    if "unit" not in {c["name"] for c in inspector.get_columns("resources")}:
        conn.exec_driver_sql("ALTER TABLE resources ADD COLUMN unit TEXT NOT NULL DEFAULT ''")
    if "delta" not in {c["name"] for c in inspector.get_columns("resource_changes")}:
        conn.exec_driver_sql("ALTER TABLE resource_changes ADD COLUMN delta FLOAT")


def _add_opening_fields(conn: Connection) -> None:
    """14 -> 15：开书流程的改动合成一步。①books.genres 题材标签；②chapters.switches 每章的"有什么戏"；
    ③设定「总纲」改名「大纲」（docs 按名字补登记，不迁移的话老书会多出一份空「大纲」、原「总纲」变孤儿）；
    ④books.world_done 里去掉已撤销的站 twist。每步先查再改，可重复执行。"""
    inspector = inspect(conn)
    if "genres" not in {c["name"] for c in inspector.get_columns("books")}:
        conn.exec_driver_sql(f'ALTER TABLE books ADD COLUMN "genres" {_JSON_LIST}')
    if "switches" not in {c["name"] for c in inspector.get_columns("chapters")}:
        conn.exec_driver_sql(f'ALTER TABLE chapters ADD COLUMN "switches" {_JSON_LIST}')
    # 设定和派系共用一个名字空间（docs._name_taken 两张表一起查），这里同样两张都查
    has_outline = any(
        conn.exec_driver_sql(f"SELECT 1 FROM {table} WHERE name = '大纲'").first() is not None
        for table in ("docs", "factions")
    )
    if not has_outline:  # 已有「大纲」说明作者自己建过同名设定：不动，「总纲」留作作者自己的设定
        conn.exec_driver_sql("UPDATE docs SET name = '大纲' WHERE name = '总纲'")
    for book_id, done in conn.exec_driver_sql("SELECT id, world_done FROM books").fetchall():
        steps = (json.loads(done) if isinstance(done, str) else list(done or [])) or []  # JSON null 解出 None
        if "twist" in steps:  # JSON 列要整个读出再写回
            conn.exec_driver_sql(
                "UPDATE books SET world_done = ? WHERE id = ?",
                (json.dumps([x for x in steps if x != "twist"], ensure_ascii=False), book_id),
            )


_LINES_SEEDS_COLUMNS = (
    ("lines", "is_main", "BOOLEAN NOT NULL DEFAULT 0"),
    ("lines", "is_long", "BOOLEAN NOT NULL DEFAULT 0"),
    ("lines", "is_reference", "BOOLEAN NOT NULL DEFAULT 0"),
    ("lines", "main_impact", _TEXT),
    ("lines", "planned_clash", _TEXT),
    ("lines", "people_note", _TEXT),
    ("line_entries", "relation", _TEXT),
    ("line_entries", "closes_seed_id", "TEXT REFERENCES seeds(id) ON DELETE SET NULL"),
)


def _add_lines_seeds(conn: Connection) -> None:
    """15 -> 16：伏笔表，线的类别标记和三段文字，线上记录每一行的关系（相撞/汇流）和"收哪一笔伏笔"。
    先建表再加列、每列先看在不在：容忍"表是按当前模型建的"；旧行读出来是 0／空串／NULL。"""
    Base.metadata.create_all(conn, tables=[Seed.__table__])
    inspector = inspect(conn)
    for table, column, definition in _LINES_SEEDS_COLUMNS:
        if column not in {c["name"] for c in inspector.get_columns(table)}:
            conn.exec_driver_sql(f'ALTER TABLE {table} ADD COLUMN "{column}" {definition}')


def _add_beats(conn: Connection) -> None:
    """16 -> 17：节拍表。先建表：容忍"表是按当前模型建的"。"""
    Base.metadata.create_all(conn, tables=[Beat.__table__])


def _add_chat_sessions(conn: Connection) -> None:
    """17 -> 18：聊天对话的元数据表。先建表：容忍"表是按当前模型建的"。"""
    Base.metadata.create_all(conn, tables=[ChatSession.__table__])


def _add_card_released_beats(conn: Connection) -> None:
    """18 -> 19：卡上记拒绝时放回"没合成"的节拍。先看列在不在，容忍"表是按当前模型建的"。
    升级前已被拒绝的卡，仍指着它的节拍补做一次释放：节拍 id 记进卡的 released_beats，节拍的 card_id 置空。"""
    if "released_beats" not in {c["name"] for c in inspect(conn).get_columns("cards")}:
        conn.exec_driver_sql(f'ALTER TABLE cards ADD COLUMN "released_beats" {_JSON_LIST}')
    rejected = [r[0] for r in conn.exec_driver_sql("SELECT id FROM cards WHERE pending = 'rejected'")]
    for card_id in rejected:
        beat_ids = [
            r[0] for r in conn.exec_driver_sql("SELECT id FROM beats WHERE card_id = ? ORDER BY position", (card_id,))
        ]
        if beat_ids:
            conn.exec_driver_sql("UPDATE cards SET released_beats = ? WHERE id = ?", (json.dumps(beat_ids), card_id))
            conn.exec_driver_sql("UPDATE beats SET card_id = NULL WHERE card_id = ?", (card_id,))


def _add_tension_and_ledger(conn: Connection) -> None:
    """19 -> 20：章的张力分（0＝没填）、信息账本的两张表。先看列和表在不在，容忍"表是按当前模型建的"。"""
    if "tension" not in {c["name"] for c in inspect(conn).get_columns("chapters")}:
        conn.exec_driver_sql('ALTER TABLE chapters ADD COLUMN "tension" INTEGER NOT NULL DEFAULT 0')
    Base.metadata.create_all(conn, tables=[Fact.__table__, Knowing.__table__])


def _add_pitch_step(conn: Connection) -> None:
    """20 -> 21：书上记开书时还欠着挑卖点还是挑书名。先看列在不在，容忍"表是按当前模型建的"；老书是空串（不欠）。"""
    if "pitch_step" not in {c["name"] for c in inspect(conn).get_columns(Book.__tablename__)}:
        conn.exec_driver_sql("ALTER TABLE books ADD COLUMN pitch_step TEXT NOT NULL DEFAULT ''")


def _add_mainline(conn: Connection) -> None:
    """21 -> 22：节拍的理由、主角变化、备注三栏；卷上记「主线」一步做完没有。先看列在不在，容忍"表是按当前模型建的"。
    老书已经写过卷纲、节拍或故事卡的卷直接记为做完，不被拉进主线一步；可重复执行。"""
    # docs -> novels -> db，放在顶部会成环
    from novel_platform.storage.docs import has_content

    inspector = inspect(conn)
    beat_columns = {c["name"] for c in inspector.get_columns("beats")}
    for column in ("why", "change", "note"):
        if column not in beat_columns:
            conn.exec_driver_sql(f'ALTER TABLE beats ADD COLUMN "{column}" {_TEXT}')
    if "mainline_done" not in {c["name"] for c in inspector.get_columns("volumes")}:
        conn.exec_driver_sql('ALTER TABLE volumes ADD COLUMN "mainline_done" BOOLEAN NOT NULL DEFAULT 0')
    for volume_id, outline in conn.exec_driver_sql("SELECT id, outline FROM volumes").fetchall():
        used = (
            has_content(outline or "")
            or conn.exec_driver_sql("SELECT 1 FROM beats WHERE volume_id = ?", (volume_id,)).first() is not None
            or conn.exec_driver_sql("SELECT 1 FROM cards WHERE volume_id = ?", (volume_id,)).first() is not None
        )
        if used:
            conn.exec_driver_sql("UPDATE volumes SET mainline_done = 1 WHERE id = ?", (volume_id,))


def _add_volume_steps(conn: Connection) -> None:
    """23 -> 24：卷上「主线」一步做完没有（mainline_done）换成做完的步骤列表 steps_done（卷页固定流程：主线、卷纲）。
    主线做完的卷记 mainline；主线做完且已有卷纲正文的卷再记 outline（做完的步总是从第 1 步连着往后）；最后删掉旧列。
    每步先查再写，可重复执行；按当前模型建的表（已有 steps_done、没有 mainline_done）实际什么都不改。"""
    # docs -> novels -> db，放在顶部会成环
    from novel_platform.storage.docs import has_content

    if "steps_done" not in _columns(conn, "volumes"):
        conn.exec_driver_sql(f'ALTER TABLE volumes ADD COLUMN "steps_done" {_JSON_LIST}')
    old = "mainline_done" in _columns(conn, "volumes")
    rows = conn.exec_driver_sql(
        "SELECT id, outline, steps_done" + (", mainline_done" if old else "") + " FROM volumes"
    ).fetchall()
    for row in rows:
        volume_id, outline, steps = row[0], row[1], json.loads(row[2] or "[]")
        updated = list(steps)
        if old and row[3] and "mainline" not in updated:
            updated.append("mainline")
        if "mainline" in updated and "outline" not in updated and has_content(outline or ""):
            updated.append("outline")
        if updated != steps:
            conn.exec_driver_sql(
                "UPDATE volumes SET steps_done = ? WHERE id = ?", (json.dumps(updated, ensure_ascii=False), volume_id)
            )
    if old:
        conn.exec_driver_sql("ALTER TABLE volumes DROP COLUMN mainline_done")


def _rename_merged_status(conn: Connection) -> None:
    """24 -> 25：卡状态「已完成」改名「已并入正文」。老书里作者点过「已完成」的卡，就当作已经并入正文。可重复执行。"""
    conn.exec_driver_sql("UPDATE cards SET status = '已并入正文' WHERE status = '已完成'")


def _columns(conn: Connection, table: str) -> set[str]:
    # 每次新建 inspector：它会缓存列，加列、删列之后旧的 inspector 看不到
    return {c["name"] for c in inspect(conn).get_columns(table)}


def _drop_line_kinds(conn: Connection) -> None:
    """22 -> 23：去掉节拍、挂线、线上记录的「伏笔／进展／收束」种类，节点只留「埋下了什么」「收了什么」。
    每步先看列、键在不在，可重复执行；种类本身直接丢，埋下、回收的内容转进现在的栏，不丢。"""
    if "kind" in _columns(conn, "beats"):
        conn.exec_driver_sql("ALTER TABLE beats DROP COLUMN kind")
    _drop_card_line_kinds(conn)
    _drop_chapter_line_kinds(conn)
    _drop_entry_kinds(conn)


def _drop_entry_kinds(conn: Connection) -> None:
    """线上记录每一行：加 closes_line；「收束」又没收哪一笔的行原来就是收这条线，记成 closes_line；不是收束却指着伏笔的脏数据清掉；
    已确认的「伏笔」记录转成伏笔行（见 _seeds_from_foreshadow_records）；最后删 kind 列（不删的话插新行时 NOT NULL 会报错）。"""
    if "closes_line" not in _columns(conn, "line_entries"):
        conn.exec_driver_sql('ALTER TABLE line_entries ADD COLUMN "closes_line" BOOLEAN NOT NULL DEFAULT 0')
    if "kind" not in _columns(conn, "line_entries"):
        return
    conn.exec_driver_sql("UPDATE line_entries SET closes_line = 1 WHERE kind = '收束' AND closes_seed_id IS NULL")
    conn.exec_driver_sql("UPDATE line_entries SET closes_seed_id = NULL WHERE kind != '收束'")
    _seeds_from_foreshadow_records(conn)
    conn.exec_driver_sql("ALTER TABLE line_entries DROP COLUMN kind")


def _seeds_from_foreshadow_records(conn: Connection) -> None:
    """升级前伏笔视图把「已确认的线上、不是参照线、还没有伏笔行指着」的伏笔记录当一笔已埋的伏笔列出来；它们转成真正的伏笔行，
    埋下的内容不丢。同一段原文在几条线上都是伏笔只建一行（line_id 取颜色序号最小的那条）；它在每条这样的线上都是最早的已确认记录时
    不建（那是线的开头，不是伏笔），只在某一条线上是开头时，line_id 取它不是开头的那条。待确认的记录不转。"""
    # lines、plan、ids -> novels -> db，放在顶部会成环
    from novel_platform.storage import ids, lines, plan

    rows = conn.exec_driver_sql(
        "SELECT e.record_id, e.line_id FROM line_entries e"
        " JOIN line_records r ON r.id = e.record_id JOIN lines l ON l.id = e.line_id"
        " WHERE e.kind = '伏笔' AND r.state = '' AND l.state = '' AND l.is_reference = 0"
        " AND e.record_id NOT IN (SELECT record_id FROM seeds WHERE record_id IS NOT NULL)"
        " ORDER BY l.serial"
    ).fetchall()
    by_record: dict[str, list[str]] = {}
    for record_id, line_id in rows:
        by_record.setdefault(record_id, []).append(line_id)
    with Session(bind=conn) as s:
        first: dict[str, str] = {}

        def first_on(line_id: str) -> str:
            if line_id not in first:
                recs = s.scalars(
                    select(LineRecord)
                    .join(LineEntry, LineEntry.record_id == LineRecord.id)
                    .where(LineEntry.line_id == line_id, LineRecord.state == "")
                )
                first[line_id] = min(recs, key=lambda r: lines._sort_key(s, r)).id
            return first[line_id]

        for record_id, line_ids in by_record.items():
            homes = [line_id for line_id in line_ids if first_on(line_id) != record_id]
            if not homes:
                continue
            rec = s.get(LineRecord, record_id)
            what = rec.text.strip()
            if len(what) > plan.TEXT_MAX:
                what = what[: plan.TEXT_MAX - 1] + "…"
            conn.exec_driver_sql(
                "INSERT INTO seeds (id, what, plan_close, line_id, chapter_id, record_id, planted,"
                " vol_no, card_no, chap_no, card_name, created) VALUES (?, ?, '', ?, ?, ?, 1, ?, ?, ?, ?, ?)",
                (
                    ids.new_id(s),
                    what,
                    homes[0],
                    rec.chapter_id,
                    rec.id,
                    rec.vol_no,
                    rec.card_no,
                    rec.chap_no,
                    rec.card_name,
                    rec.created,
                ),
            )


def _legacy_fingerprint(body: str, idea: str, questions: list, attached_lines: list, people: list) -> str:
    """冻结的旧算法：库版本 22 时 plan.planning_fingerprint 的样子（挂线带种类）。只给 _drop_line_kinds 认出
    「升级前规划输入对得上」的卡用，plan 里的算法以后怎么改都不动它。"""
    # plan -> novels -> db，放在顶部会成环
    from novel_platform.storage.plan import STORY_SECTION, without_section

    material = {
        "body": " ".join(without_section(body, STORY_SECTION).split()),
        "idea": idea.strip(),
        "answered": [[q["q"], q["a"].strip()] for q in questions if q["a"].strip()],
        # 老数据可能缺键：冻结的算法照样算，缺的当空串，不让升级卡住
        "lines": sorted([a.get("line_id") or "", a.get("kind") or ""] for a in attached_lines),
        "people": sorted(people),
    }
    return hashlib.sha1(json.dumps(material, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _without_kind(uses: list) -> list:
    """章、单元「涉及的线」每项删掉 kind 键；不补 closes_line，读的时候缺了就是假。"""
    return [{k: v for k, v in use.items() if k != "kind"} for use in uses]


def _drop_chapter_line_kinds(conn: Connection) -> None:
    """章、单元里涉及的线删 kind 键；卡的快照（重新规划前的样子）里的章和单元同样删，免得拒绝重新规划时把旧项还原回来。"""
    for table in ("chapters", "units"):
        for row_id, uses in conn.exec_driver_sql(f"SELECT id, lines FROM {table}").fetchall():
            old = json.loads(uses or "[]")
            if any("kind" in use for use in old):
                new = json.dumps(_without_kind(old), ensure_ascii=False)
                conn.exec_driver_sql(f"UPDATE {table} SET lines = ? WHERE id = ?", (new, row_id))
    for card_id, snapshot in conn.exec_driver_sql("SELECT id, snapshot FROM cards").fetchall():
        snap = json.loads(snapshot) if snapshot else None
        if not snap:
            continue
        rows = [*snap.get("chapters", []), *snap.get("units", [])]
        if not any("kind" in use for row in rows for use in row.get("lines", [])):
            continue
        for row in rows:
            row["lines"] = _without_kind(row.get("lines", []))
        conn.exec_driver_sql(
            "UPDATE cards SET snapshot = ? WHERE id = ?", (json.dumps(snap, ensure_ascii=False), card_id)
        )


def _drop_card_line_kinds(conn: Connection) -> None:
    """卡上挂的线 [{line_id, kind}] 改成 [线 id]；升级前规划输入对得上的卡（含快照里的那份），指纹按新算法重算，免得误报「规划还没更新」。"""
    from novel_platform.storage.plan import planning_fingerprint

    rows = conn.exec_driver_sql(
        "SELECT id, body, idea, questions, people, attached_lines, planned_inputs, snapshot FROM cards"
    )
    for card_id, body, idea, questions, people, attached, planned, snapshot in rows.fetchall():
        old = json.loads(attached or "[]")
        if all(isinstance(a, str) for a in old):
            continue
        new = [a if isinstance(a, str) else a.get("line_id") for a in old]
        new = [line_id for line_id in new if line_id]  # 缺线 id 的老项丢掉
        inputs = {
            "body": body or "",
            "idea": idea or "",
            "questions": json.loads(questions or "[]"),
            "people": json.loads(people or "[]"),
        }
        legacy = _legacy_fingerprint(**inputs, attached_lines=[a for a in old if isinstance(a, dict)])
        fresh = planning_fingerprint(**inputs, attached_lines=new)
        snap = json.loads(snapshot) if snapshot else None
        if planned and planned == legacy:
            planned = fresh
        if snap and snap.get("planned_inputs") and snap["planned_inputs"] == legacy:
            snap["planned_inputs"] = fresh
        conn.exec_driver_sql(
            "UPDATE cards SET attached_lines = ?, planned_inputs = ?, snapshot = ? WHERE id = ?",
            (
                json.dumps(new, ensure_ascii=False),
                planned,
                None if snap is None else json.dumps(snap, ensure_ascii=False),
                card_id,
            ),
        )


def _add_turn_log(conn: Connection) -> None:
    """25 -> 26：按句记改动的表。先建表：容忍"表是按当前模型建的"。"""
    Base.metadata.create_all(conn, tables=[TurnLog.__table__])


def _add_merge_review(conn: Connection) -> None:
    """26 -> 27：卡上记并入过正文没有，书上记审核开关。先看列在不在，容忍"表是按当前模型建的"；
    升级时已经是已并入正文的卡记为并入过。可重复执行。"""
    if "was_merged" not in _columns(conn, "cards"):
        conn.exec_driver_sql('ALTER TABLE cards ADD COLUMN "was_merged" BOOLEAN NOT NULL DEFAULT 0')
    if "review_on" not in _columns(conn, Book.__tablename__):
        conn.exec_driver_sql('ALTER TABLE books ADD COLUMN "review_on" BOOLEAN NOT NULL DEFAULT 1')
    conn.exec_driver_sql("UPDATE cards SET was_merged = 1 WHERE status = '已并入正文'")


# _UPGRADES[n] 把结构从版本 n+1 升到 n+2；每加一条，新库的版本号随之变化，不需要别的登记
_UPGRADES: list[Callable[[Connection], None]] = [
    _add_doc_tables,
    _add_book_state_tables,
    _add_last_opened,
    _add_chapter_plan,
    _add_suggestion_state,
    _add_lines_and_resources,
    _add_abilities_proposal,
    _add_directions,
    _add_state_state,
    _add_planned_at,
    _add_replan_memory,
    _add_update_error,
    _add_resource_amount,
    _add_opening_fields,
    _add_lines_seeds,
    _add_beats,
    _add_chat_sessions,
    _add_card_released_beats,
    _add_tension_and_ledger,
    _add_pitch_step,
    _add_mainline,
    _drop_line_kinds,
    _add_volume_steps,
    _rename_merged_status,
    _add_turn_log,
    _add_merge_review,
]

_engines: dict[str, Engine] = {}
_lock = threading.Lock()


def _db_path(root: Path, novel_id: str) -> Path:
    return Path(root) / novel_id / DB_FILE


def _make_engine(path: Path) -> Engine:
    engine = create_engine(
        f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False, "timeout": _BUSY_SECONDS}
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):
        dbapi_conn.isolation_level = None  # 事务由下面的 begin 事件自己开，驱动不要偷偷开
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def _on_begin(conn):
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def ensure_schema(engine: Engine) -> None:
    """新库一次建全并写当前版本号；旧库按 _UPGRADES 逐版升级，升级函数自己建新表。"""
    latest = len(_UPGRADES) + 1
    with engine.begin() as conn:
        version = conn.scalar(select(SchemaInfo.version)) if inspect(conn).has_table(SchemaInfo.__tablename__) else None
        if version is None:
            Base.metadata.create_all(conn)
            conn.execute(SchemaInfo.__table__.insert().values(version=latest))
            return
        for upgrade in _UPGRADES[version - 1 :]:
            upgrade(conn)
        if version < latest:
            conn.execute(SchemaInfo.__table__.update().values(version=latest))


def engine_for(root: Path, novel_id: str) -> Engine:
    """这本书的引擎，进程内只建一个；库文件不存在就建出空库。"""
    path = _db_path(root, novel_id)
    key = str(path)
    with _lock:
        engine = _engines.get(key)
        if engine is None:
            engine = _make_engine(path)
            try:
                ensure_schema(engine)
            except BaseException:
                engine.dispose()  # 不是库文件（或升级失败）：别留着连接占住文件
                raise
            # 触发器只能给已有的表装：升级用过的连接丢掉，之后新建的连接都装
            engine.dispose()
            event.listen(engine, "connect", lambda dbapi_conn, _record: turns.arm(dbapi_conn))
            _engines[key] = engine
        return engine


@contextmanager
def session(root: Path, novel_id: str) -> Iterator[Session]:
    """一次调用一个 Session：成功提交，抛异常回滚。"""
    with sessionmaker(engine_for(root, novel_id), expire_on_commit=False).begin() as s:
        yield s


def dispose(root: Path, novel_id: str) -> None:
    """放掉这本书的连接。Windows 上连接还开着，库文件删不掉。"""
    with _lock:
        engine = _engines.pop(str(_db_path(root, novel_id)), None)
    if engine is not None:
        engine.dispose()
