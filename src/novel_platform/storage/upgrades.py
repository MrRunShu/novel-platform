"""书的升级步：每一步把 book.db 的结构从上一版改到下一版，只在版本落后的书第一次打开时跑一次。怎么跑（备份、事务、检查）在 db.py。

写一步的规矩。拿到的是关了外键、已经在事务里的 sqlite3 连接：
- 只用 conn.execute 手写 SQL，不引用模型类：模型以后还会变，写好的升级步要一直跑得出当年的结果。
- 不提交、不回滚，不用 executescript（它会先提交）：整次升级是一个事务，出错才能整个退回。写了会被拦下报错。
- 搬数据（INSERT … SELECT）两边都写明列名，不写 SELECT *：一版版升上来的书，列的先后和新库不一样。
- 建出来的表要和模型建的一致：新库不跑升级步，直接按模型建。
- 动了会记改动的表就清空 change_log 和 changes：里面存的是整行，列对不上就还原不了。
"""

import sqlite3
from collections.abc import Callable


def _add_reviews(conn: sqlite3.Connection) -> None:
    """32 → 33：多一张审核的表。只建新表，会记改动的表一格不动，所以以前的改动照样能撤。
    以前写完的章当成审过（created 空着，见 models.Review）：不然下一次写完一章，前面几十章会一起审、一起改。
    记下每一章那时是哪一稿（最近写它的那次改动）：以后重写了，就算没审过。"""
    conn.execute(
        "CREATE TABLE reviews (id TEXT NOT NULL, card_id TEXT NOT NULL, chapter_ids JSON NOT NULL, why TEXT NOT NULL, "
        "opinions JSON NOT NULL, ideas JSON NOT NULL, created TEXT NOT NULL, PRIMARY KEY (id), "
        "FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE CASCADE)"
    )
    conn.execute("CREATE INDEX ix_reviews_card ON reviews (card_id)")
    conn.execute(
        "INSERT INTO reviews (id, card_id, chapter_ids, why, opinions, ideas, created) "
        "SELECT lower(hex(randomblob(6))), card_id, json_group_array(id), 'old', "
        "json_object('items', json('[]'), 'drafts', json_group_object(id, draft), 'finished', finished), '[]', '' FROM ("
        "SELECT chapters.id, card_id, finished, (SELECT changes.id FROM changes WHERE kind = 'write' AND undone_by = '' "
        "AND target = 'chapter:' || chapters.id AND EXISTS (SELECT 1 FROM change_log WHERE change_id = changes.id "
        "AND op = 'f') ORDER BY created DESC LIMIT 1) AS draft "
        "FROM chapters JOIN cards ON cards.id = card_id "
        "WHERE status = 'done' ORDER BY card_id, chapters.position) GROUP BY card_id"
    )


def _add_page_edits(conn: sqlite3.Connection) -> None:
    """33 → 34：多一张「作者在页面上改过什么、AI 读了没有」的表。只建新表，以前的改动不补，也照样能撤。"""
    conn.execute(
        "CREATE TABLE page_edits (change_id TEXT NOT NULL, kind TEXT NOT NULL, about TEXT NOT NULL, "
        "read_at TEXT NOT NULL, batch TEXT NOT NULL, PRIMARY KEY (change_id))"
    )


def _add_newcomers(conn: sqlite3.Connection) -> None:
    """34 → 35：多一张「故事里写到、书里还没有的人和东西」的表。只建新表。"""
    conn.execute(
        "CREATE TABLE newcomers (card_id TEXT NOT NULL, items JSON NOT NULL, parked BOOLEAN NOT NULL, onward JSON NOT NULL, "
        "created TEXT NOT NULL, PRIMARY KEY (card_id), FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE CASCADE)"
    )


def _add_book_skills(conn: sqlite3.Connection) -> None:
    """35 → 36：多一张「这本书加载了哪几个 Skill」的表。只建新表。"""
    conn.execute(
        "CREATE TABLE book_skills (skill_id TEXT NOT NULL, name TEXT NOT NULL, loaded_by TEXT NOT NULL, dropped BOOLEAN NOT NULL, "
        "told TEXT NOT NULL, added TEXT NOT NULL, PRIMARY KEY (skill_id))"
    )


# STEPS[n] 从 db.BASE_VERSION + n 升到下一版；每加一条，新库的版本号随之变化，不需要别的登记
STEPS: list[Callable[[sqlite3.Connection], None]] = [_add_reviews, _add_page_edits, _add_newcomers, _add_book_skills]
