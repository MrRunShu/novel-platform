"""book.db 的表。一本书一个库；卷、故事卡、设定、派系、人物的文字内容（卷纲、卡纲、设定文字、派系介绍、人物描述）是字段，
章的正文在 chapters/<章id>.md。

position 是同一个父对象下的顺序，从 1 起、连续（插入和删除时由 plan 在同一事务里重排）；
"第几卷""第几章"就是它，不另存。
"""

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, deferred, mapped_column, relationship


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
    abilities: Mapped[dict | None] = mapped_column(JSON, default=None)  # 能力与规则整份，结构见 abilities.py
    # 聊天里 AI 提的、等作者确认的能力与规则修改：{patch, summary, created, base_hash}，一份；没有是 None
    abilities_proposal: Mapped[dict | None] = mapped_column(JSON, default=None)
    # 线的颜色序号发到几了：只增不减，删线后新线也不会拿到旧序号，颜色才不会"换人"
    line_serial: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 题材标签，只能是 prompts/genres.json 名单里的词；检索技巧时会带进 query
    genres: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    # 开书第 1 站后还欠着哪一步挑选："point"（卖点）、"title"（书名）、""（不欠）。记在库里，作者离开页面后还能找回来
    pitch_step: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 并入正文前要不要让模型审核（全书一个开关）
    review_on: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")


class Volume(Base):
    __tablename__ = "volumes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text, default="")
    outline: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[str] = mapped_column(Text, default="")
    idea: Mapped[str] = mapped_column(Text, default="", server_default="")  # 作者对这一卷的想法
    tone: Mapped[str] = mapped_column(Text, default="", server_default="")  # 基调
    line_ids: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")  # 这一卷涉及的线 id
    touched: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")  # 作者改过的格子，规划不覆盖
    # AI 提的三个卷纲方向 [{title, desc}]，等作者选；没有是 None
    outline_directions: Mapped[list[dict] | None] = mapped_column(JSON, default=None)
    # 选定方向后 AI 写的卷纲草稿 {direction, body}，等作者采纳才落进卷纲；没有是 None
    outline_proposal: Mapped[dict | None] = mapped_column(JSON, default=None)
    # 卷页固定流程里做完或跳过的步骤 id（mainline、outline）
    steps_done: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")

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
    # 并入过正文没有。正文一变 status 退回施工中，靠它区分"从没并入"和"改过待重新并入"
    was_merged: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    source: Mapped[str] = mapped_column(Text, default="self")
    created: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[str] = mapped_column(Text, default="")  # 正文最后一次被写的时间，latest_card 用
    endpoint: Mapped[str] = mapped_column(
        Text, default="", server_default=""
    )  # 卡的终点；写章不知道它，只有规划和最后一章用
    # 建议卡状态，取值和含义见 plan.PENDING_STATES；"" 是普通卡
    pending: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 作者进过这张卡的页面（POST …/seen 置真）；未进过的待采纳卡在整卷页有光扫
    entered: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    snapshot: Mapped[dict | None] = mapped_column(
        JSON, default=None
    )  # 只有 pending="replan" 时有：规划前的终点、待写章、转折点
    ai_touched: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # 终点／人物状态格被 AI 刚改
    # 规划出的资源变化 [{person_id, resource, kind, chapter_id, note}]：尚未发生，只供写章和写完后对照；
    # 真正发生的变化在 resource_changes
    planned_resources: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default="[]")
    idea: Mapped[str] = mapped_column(Text, default="", server_default="")  # 作者对这张卡的想法
    people: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")  # 对应的人物 id
    attached_lines: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")  # [线 id]
    questions: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default="[]")  # [{q, a}]，a 空＝待回答
    touched: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")  # 作者改过的格子，规划不覆盖
    # 本次规划新建的候选线 id；重新规划或拒绝时按它清掉没人动过的候选线
    candidate_lines: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    directions: Mapped[list[dict] | None] = mapped_column(JSON, default=None)  # AI 提的三个方向 [{title, desc}]
    # 章表规划落库的时间（files.stamp）；空串＝没记过（老卡）。比它晚改过的设定、人物，卡上提示"设定已变"
    planned_at: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 作者拒绝过的新线 [{name, role}]，去重、有上限；再规划时告诉模型别再提。不进快照，也不被重新规划清掉
    rejected_lines: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default="[]")
    # 规划落库时那份"规划输入指纹"（plan.planning_fingerprint）；空串＝老卡。和现在的输入对不上就提示"规划还没更新"
    planned_inputs: Mapped[str] = mapped_column(Text, default="", server_default="")

    volume: Mapped[Volume] = relationship(back_populates="cards")
    chapters: Mapped[list["Chapter"]] = relationship(
        back_populates="card", order_by="Chapter.position", cascade="all, delete-orphan", passive_deletes=True
    )
    # 拒绝这张建议卡时放回"没合成"的节拍 id，撤销拒绝时按它挂回；平时是空
    released_beats: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (Index("ix_chapters_card_position", "card_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    # planned：有计划、还没有正文文件；partial：流式写到一半存下来的半成品；done：写完
    status: Mapped[str] = mapped_column(Text, default="done")
    source: Mapped[str] = mapped_column(Text, default="self")
    created: Mapped[str] = mapped_column(Text, default="")
    task: Mapped[str] = mapped_column(Text, default="", server_default="")  # 本章任务
    end_state: Mapped[str] = mapped_column(Text, default="", server_default="")  # 章末情形
    # 这一章需要的设定，存 ref（doc:/faction:/person:）：改名不失效
    needs: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    # 不发给写章模型的东西 [{name, type, keywords[]}]；程序只用关键词提示"可能越界"
    withheld: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default="[]")
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")  # 章摘要，后面章的"前文"用
    check: Mapped[dict | None] = mapped_column(JSON, default=None)  # 最近一次输出检测结果
    # 写完后更新失败时的原因（给作者看的一句话）；空串＝没失败。成功、重试成功、重写、回到待写时清空
    update_error: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 开写那一刻实际发给模型的写章组件快照；整份可能很大，总览和书架读章记录时不该连带读出
    bundle: Mapped[dict | None] = deferred(mapped_column(JSON, default=None))
    ai_touched: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # "✦ AI 刚改"
    unit_id: Mapped[str | None] = mapped_column(ForeignKey("units.id", ondelete="SET NULL"), default=None)
    lines: Mapped[list[dict]] = mapped_column(
        JSON, default=list, server_default="[]"
    )  # [{line_id, note, closes_line}]；closes_line 缺了是假
    # 这一章勾选的"有什么戏"（名字取自 prompts/skill_switches.json 的 A 类），写章时开关名会写进检索技巧的查询里
    switches: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    # 这一章的张力分：0＝没填，1–5＝平静…高潮；程序要比较、连成曲线，所以是整数不是文字
    tension: Mapped[int] = mapped_column(Integer, default=0, server_default="0")

    card: Mapped[Card] = relationship(back_populates="chapters")


class Shift(Base):
    """卡里的"变化"：情节转折点（plot）或人物状态变化（person）。程序要对它排序、比较、判断，所以不是一段文字。
    章被删时只是失去归属（chapter_id 置空），由规划检查报出来；卡被删时一起删。"""

    __tablename__ = "shifts"
    __table_args__ = (Index("ix_shifts_card_position", "card_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)  # plot / person
    content: Mapped[str] = mapped_column(Text, default="", server_default="")
    person_id: Mapped[str | None] = mapped_column(ForeignKey("people.id", ondelete="SET NULL"), default=None)
    before: Mapped[str] = mapped_column(Text, default="", server_default="")
    after: Mapped[str] = mapped_column(Text, default="", server_default="")
    tag: Mapped[str] = mapped_column(Text, default="", server_default="")  # "铺垫"或空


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


class Unit(Base):
    """故事单元：规划输出的内部结构。只存、不读（写章不用、前端不显示），所以 functions/secondary/lines 都是整段 JSON。"""

    __tablename__ = "units"
    __table_args__ = (Index("ix_units_card_position", "card_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text, default="")
    phase: Mapped[str] = mapped_column(Text, default="")  # 起承转合之一；功能性的单元为空
    functions: Mapped[list[str]] = mapped_column(JSON, default=list)
    secondary: Mapped[list[str]] = mapped_column(JSON, default=list)  # 一笔带过的次要目标
    lines: Mapped[list[dict]] = mapped_column(JSON, default=list)  # [{line_id, note, closes_line}]，同章


class Line(Base):
    """线：独立存在，名字全书唯一。"是否没完"不存，由记录算（lines.py 一处）。
    state 为 "pending" 是模型提出、等作者批准的新线候选。"""

    __tablename__ = "lines"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    role: Mapped[str] = mapped_column(Text, default="")  # 作用：这条线最终要到哪里
    serial: Mapped[int] = mapped_column(Integer)  # 颜色序号，由 books.line_serial 发
    state: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 由哪条收了线的记录开启；那条记录被删了就只是不再知道来历
    opened_by_record: Mapped[str | None] = mapped_column(
        ForeignKey("line_records.id", ondelete="SET NULL"), default=None
    )
    created: Mapped[str] = mapped_column(Text, default="")
    # 线的类别标记：主线全书只有一条（lines.edit_line 保证）；长线和参照线不提醒"离场"
    is_main: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    is_long: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # 参照线不写进正文：节点按真实发生的时间排，只给规划看
    is_reference: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    main_impact: Mapped[str] = mapped_column(Text, default="", server_default="")  # 怎么影响主线
    planned_clash: Mapped[str] = mapped_column(Text, default="", server_default="")  # 会和哪条线相撞、大概在哪
    people_note: Mapped[str] = mapped_column(Text, default="", server_default="")  # 涉及的主要人物，关系怎么变


class LineRecord(Base):
    """线上的一条记录（线上的一个节点）：原文一段。它在每条线上各有一行 line_entries（收了什么记在那里）。
    它埋下的伏笔是 seeds.record_id 指着它的行（只有已确认的记录有）。
    start/end 是原文在该章正文里的位置，不往正文里写标签。卡、章被删时记录留下，只是失去归属，
    所以创建时把当时的位置存成快照（vol_no 等），归属丢了以后排序和"隔了 N 章"还有依据。"""

    __tablename__ = "line_records"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str | None] = mapped_column(ForeignKey("cards.id", ondelete="SET NULL"), default=None)
    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    text: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    start: Mapped[int | None] = mapped_column(Integer, default=None)
    end: Mapped[int | None] = mapped_column(Integer, default=None)
    state: Mapped[str] = mapped_column(Text, default="", server_default="")
    created: Mapped[str] = mapped_column(Text, default="")
    vol_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    card_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    chap_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    card_name: Mapped[str] = mapped_column(Text, default="", server_default="")


class LineEntry(Base):
    """记录在某条线上的一行。同一条记录在几条线上各有一行（同属）；并入、移到别的线都改这张表。
    relation 说明这一行是怎么挂上来的：空串＝同属，clash＝在这里和记录的另一条线相撞，merge＝在这里汇流。
    closes_seed_id＝在这条线上收了那一笔伏笔，closes_line＝收了这条线，两者至多一个（同一句话可以在 A 线收线、在 B 线收伏笔）。"""

    __tablename__ = "line_entries"
    __table_args__ = (Index("ix_line_entries_line", "line_id"),)

    record_id: Mapped[str] = mapped_column(ForeignKey("line_records.id", ondelete="CASCADE"), primary_key=True)
    line_id: Mapped[str] = mapped_column(ForeignKey("lines.id", ondelete="CASCADE"), primary_key=True)
    relation: Mapped[str] = mapped_column(Text, default="", server_default="")
    closes_seed_id: Mapped[str | None] = mapped_column(ForeignKey("seeds.id", ondelete="SET NULL"), default=None)
    closes_line: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class Seed(Base):
    """伏笔：可以不挂线。"收了没"不存，由收了它的节点算（seeds.seed_status 一处）；"已埋"＝planted 为真或有 record_id。
    planted 为假的是规划里计划埋的（跟着章走，章被重新规划或删除时一起清）。vol_no 等是埋下时的位置快照，只对 planted 的有意义。"""

    __tablename__ = "seeds"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    what: Mapped[str] = mapped_column(Text)  # 埋了什么
    plan_close: Mapped[str] = mapped_column(Text, default="", server_default="")  # 打算在哪收
    line_id: Mapped[str | None] = mapped_column(ForeignKey("lines.id", ondelete="SET NULL"), default=None)
    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    close_chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    record_id: Mapped[str | None] = mapped_column(ForeignKey("line_records.id", ondelete="SET NULL"), default=None)
    planted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    vol_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    card_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    chap_no: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    card_name: Mapped[str] = mapped_column(Text, default="", server_default="")
    created: Mapped[str] = mapped_column(Text, default="")


class Fact(Base):
    """信息账本里的一件关键事实（一句话）。没有任何 Knowing 指着的事实没有意义，规划落库时会清掉。"""

    __tablename__ = "facts"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    created: Mapped[str] = mapped_column(Text, default="")


class Knowing(Base):
    """谁（人物名或「读者」）在哪一章知道了哪件事。每人每件事最多一行，chapter_id 是第一次知道的章；
    章没了"在这章知道"就没意义，所以随章级联删除。done 为假＝规划时计划让他在这章知道，为真＝写完后对照确认已写出来。"""

    __tablename__ = "knowings"
    __table_args__ = (UniqueConstraint("fact_id", "who"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    fact_id: Mapped[str] = mapped_column(ForeignKey("facts.id", ondelete="CASCADE"))
    who: Mapped[str] = mapped_column(Text)
    chapter_id: Mapped[str] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"))
    done: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class Beat(Base):
    """节拍：一卷里的一个场景，按 position 排。节点状态（计划／写完待并入／已并入）不存，靠认领它的卡现算（beats.node_state 一处）。
    card_id 是合成它们的建议卡；卡被拒绝时 card_id 置空（记在卡的 released_beats 上），撤销拒绝再挂回。
    state 为 "pending" 是模型提的、等作者采纳的节拍。"""

    __tablename__ = "beats"
    __table_args__ = (Index("ix_beats_volume_position", "volume_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    volume_id: Mapped[str] = mapped_column(ForeignKey("volumes.id", ondelete="CASCADE"))
    card_id: Mapped[str | None] = mapped_column(ForeignKey("cards.id", ondelete="SET NULL"), default=None)
    position: Mapped[int] = mapped_column(Integer)
    who: Mapped[str] = mapped_column(Text, default="", server_default="")
    place: Mapped[str] = mapped_column(Text, default="", server_default="")
    line_id: Mapped[str | None] = mapped_column(ForeignKey("lines.id", ondelete="SET NULL"), default=None)
    goal: Mapped[str] = mapped_column(Text, default="", server_default="")  # 场景目标
    conflict: Mapped[str] = mapped_column(Text, default="", server_default="")
    outcome: Mapped[str] = mapped_column(Text, default="", server_default="")  # 结果和价值的变化
    plant: Mapped[str] = mapped_column(Text, default="", server_default="")  # 这个场景埋下什么
    why: Mapped[str] = mapped_column(Text, default="", server_default="")  # 理由：为什么放这个场景、用了哪条技巧
    change: Mapped[str] = mapped_column(Text, default="", server_default="")  # 主角在这一步的变化
    note: Mapped[str] = mapped_column(Text, default="", server_default="")  # 备注
    close_seed_id: Mapped[str | None] = mapped_column(ForeignKey("seeds.id", ondelete="SET NULL"), default=None)
    state: Mapped[str] = mapped_column(Text, default="", server_default="")
    created: Mapped[str] = mapped_column(Text, default="")


class PersonState(Base):
    """人物的一项状态的一次取值：当前值是同 item 里 seq 最大的一行，更早的行是旧值。"""

    __tablename__ = "person_states"
    __table_args__ = (Index("ix_person_states_person", "person_id", "seq"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    item: Mapped[str] = mapped_column(Text)
    value: Mapped[str] = mapped_column(Text, default="")
    ref: Mapped[dict | list | None] = mapped_column(JSON, default=None)  # 等级指向能力与规则的路径
    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    label: Mapped[str] = mapped_column(Text, default="")  # "第 N 章"：章删了文字还在
    seq: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(Text, default="", server_default="")  # "pending"：模型提的、待确认的状态


class Resource(Base):
    __tablename__ = "resources"
    __table_args__ = (UniqueConstraint("person_id", "name"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(Text, default="", server_default="")  # "pending"：待确认的新资源
    grade_ref: Mapped[dict | list | None] = mapped_column(JSON, default=None)  # 封印物等级之类的引用
    unit: Mapped[str] = mapped_column(
        Text, default="", server_default=""
    )  # 数量的单位（镑、枚）；数量本身不存，见 resources._amount、amount_of
    created: Mapped[str] = mapped_column(Text, default="")


class ResourceChange(Base):
    """资源的一次变化。资源现在的状态不单存，取最后一条已确认变化的 result（resources.resource_state）；
    数量也不单存，是已确认变化的 delta 之和。"""

    __tablename__ = "resource_changes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    resource_id: Mapped[str] = mapped_column(ForeignKey("resources.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)  # 获得 / 使用 / 消耗 / 变化
    result: Mapped[str] = mapped_column(Text, default="")  # 变化后的状态词
    card_id: Mapped[str | None] = mapped_column(ForeignKey("cards.id", ondelete="SET NULL"), default=None)
    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    delta: Mapped[float | None] = mapped_column(Float, default=None)  # 增减量；不记数量的变化是空
    label: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(Text, default="", server_default="")
    created: Mapped[str] = mapped_column(Text, default="")


class ChatSession(Base):
    """聊天的一个对话（只存元数据，消息在会话文件里）。title 空串表示还没起名，前端显示「新对话」／「新推演」。
    started_on 是创建时所在的页面范围（world、volume:<卷id>、card:<卡id>），只用来在列表里写「在哪个页面开始的」。"""

    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, default="")
    deduce: Mapped[bool] = mapped_column(Boolean, default=False)
    started_on: Mapped[str] = mapped_column(Text, default="world")
    created: Mapped[str] = mapped_column(Text, default="")
    last_used: Mapped[str] = mapped_column(Text, default="")


class TurnLog(Base):
    """AI 干活时改过什么，一行一条，退回时倒着还原；写入和读取都在 turns.py。flow.db 里也建一张同样的表。
    数据库行的改动由触发器写：key、old、new 是 {列名: SQL 字面量} 的 JSON；章正文文件（op="f"）的 key 是相对路径、
    old、new 是全文或 null。"""

    __tablename__ = "turn_log"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    turn_id: Mapped[str] = mapped_column(Text)
    session_id: Mapped[str] = mapped_column(Text)
    tbl: Mapped[str] = mapped_column(Text)
    op: Mapped[str] = mapped_column(Text)  # i 新建 / u 修改 / d 删除 / f 文件
    key: Mapped[str] = mapped_column(Text)
    old: Mapped[str | None] = mapped_column(Text, default=None)
    new: Mapped[str | None] = mapped_column(Text, default=None)
