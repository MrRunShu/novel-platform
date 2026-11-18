"""book.db 的表。一本书一个库；卷、故事卡、设定、派系、人物的文字内容（卷纲、卡纲、设定文字、派系介绍、人物描述）是字段，
章的正文在 chapters/<章id>.md。

position 是同一个父对象下的顺序，从 1 起、连续（插入和删除时由 plan 在同一事务里重排）；
"第几卷""第几章"就是它，不另存。
"""

from sqlalchemy import JSON, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class SchemaInfo(Base):
    """库的结构版本，只有一行；升级见 db._UPGRADES。"""

    __tablename__ = "schema_info"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)


class Book(Base):
    """书本身，库里只有这一行；id 就是书目录名。"""

    __tablename__ = "books"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[str] = mapped_column(Text, default="")
    world_done: Mapped[list[str]] = mapped_column(JSON, default=list)  # 已补完的世界观站 id，按完成先后
    # 已不用：前端不再记"上次停在哪个页面"，书架改按 last_opened 排；列和接口先留着，免得这次改动扩大
    last_position: Mapped[dict | None] = mapped_column(JSON, default=None)  # {route, label, time}；没记过是 None
    last_opened: Mapped[str | None] = mapped_column(
        Text, default=None
    )  # 最近一次进入这本书的时间（ISO）；没进过是 None


class Volume(Base):
    __tablename__ = "volumes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text, default="")
    outline: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[str] = mapped_column(Text, default="")

    cards: Mapped[list["Card"]] = relationship(
        back_populates="volume", order_by="Card.position", cascade="all, delete-orphan", passive_deletes=True
    )


class Card(Base):
    __tablename__ = "cards"
    __table_args__ = (Index("ix_cards_volume_position", "volume_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    volume_id: Mapped[str] = mapped_column(ForeignKey("volumes.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    slot: Mapped[str] = mapped_column(Text, default="")  # 建议位置：开头 / 卷中部 / 卷末尾 / 空串
    status: Mapped[str] = mapped_column(Text, default="施工中")
    source: Mapped[str] = mapped_column(Text, default="self")
    created: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[str] = mapped_column(Text, default="")  # 正文最后一次被写的时间，latest_card 用

    volume: Mapped[Volume] = relationship(back_populates="cards")
    chapters: Mapped[list["Chapter"]] = relationship(
        back_populates="card", order_by="Chapter.position", cascade="all, delete-orphan", passive_deletes=True
    )


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (Index("ix_chapters_card_position", "card_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, default="done")  # partial：流式写到一半存下来的半成品
    source: Mapped[str] = mapped_column(Text, default="self")
    created: Mapped[str] = mapped_column(Text, default="")

    card: Mapped[Card] = relationship(back_populates="chapters")


class Doc(Base):
    """设定。名字在设定和派系之间全书唯一（写入时由 docs 检查）。"""

    __tablename__ = "docs"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[str] = mapped_column(Text, default="")  # 微秒精度，同一类别里"新增在后"按它排
    updated_at: Mapped[str] = mapped_column(Text, default="")


class Faction(Base):
    """派系，类别恒为模板里的派系类别，所以不存。"""

    __tablename__ = "factions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)
    intro: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[str] = mapped_column(Text, default="")

    people: Mapped[list["Person"]] = relationship(
        back_populates="faction", order_by="Person.position", cascade="all, delete-orphan", passive_deletes=True
    )


class Person(Base):
    __tablename__ = "people"
    __table_args__ = (Index("ix_people_faction_position", "faction_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    faction_id: Mapped[str] = mapped_column(ForeignKey("factions.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text)  # 同派系内唯一（写入时由 docs 检查）
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    body: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[str] = mapped_column(Text, default="")

    faction: Mapped[Faction] = relationship(back_populates="people")


class AuthorMarks(Base):
    """某段内容每个段落的作者：[{"h": 段落哈希, "a": "ai"|"user"}, ...]，按段落顺序存。
    ref 是引用字符串（refs.py），不是外键：设定、卷纲、卡、章各在不同的表里，删对象时由删除操作自己清。"""

    __tablename__ = "author_marks"

    ref: Mapped[str] = mapped_column(Text, primary_key=True)
    marks: Mapped[list[dict]] = mapped_column(JSON, default=list)


class SeenChapter(Base):
    """作者在故事卡页看过的章。两个外键都级联：删卡、删章时记录自动消失。"""

    __tablename__ = "seen_chapters"
    __table_args__ = (Index("ix_seen_chapters_chapter", "chapter_id"),)  # 删章时按章级联要用

    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"), primary_key=True)
    chapter_id: Mapped[str] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"), primary_key=True)
