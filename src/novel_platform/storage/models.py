"""book.db 的表。一本书一个库；卷、故事卡、设定、派系、人物的文字内容（卷纲、卡纲、设定文字、派系介绍、人物描述）是字段，
章的正文在 chapters/<章id>.md。

position 是同一个父对象下的顺序，从 1 起、连续。卷和不属于任何卷的故事卡排在同一列里，共用一套号；
卷里的卡在卷内另排。这两种 position 只由 shelf 改。全书"第几章"不存，由 timeline 按这一列的顺序现算。
"""

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, Text, UniqueConstraint, text
from sqlalchemy.orm import DeclarativeBase, Mapped, deferred, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class SchemaInfo(Base):
    """库的结构版本，只有一行；升级见 upgrades.STEPS。"""

    __tablename__ = "schema_info"

    version: Mapped[int] = mapped_column(Integer, primary_key=True)


class Book(Base):
    """书本身，库里只有这一行；id 就是书目录名。"""

    __tablename__ = "books"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[str] = mapped_column(Text, default="")
    world_done: Mapped[list[str]] = mapped_column(JSON, default=list)  # 已补完的世界观站 id，按完成先后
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
    # 蓝本：主模板。每一类来自哪份在 kinds.template_id
    world_template: Mapped[str] = mapped_column(Text, default="", server_default="")
    tags: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default="{}"
    )  # {genre 流派, power 力量的路数, tone 基调}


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
    shape: Mapped[str] = mapped_column(Text, default="", server_default="")  # 走势是哪一种，见 volumes.SHAPES
    origin_card_id: Mapped[str] = mapped_column(Text, default="", server_default="")  # 从哪张卡升格来的；直接建的卷是空

    # 卡不跟着卷删：卡可以从卷里拿出来放回书下（撤销升格），删卷时由 shelf 逐张删卡
    cards: Mapped[list["Card"]] = relationship(back_populates="volume", order_by="Card.position", passive_deletes="all")


class Card(Base):
    __tablename__ = "cards"
    __table_args__ = (Index("ix_cards_volume_position", "volume_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    # 空＝不属于任何卷，直接排在书下
    volume_id: Mapped[str | None] = mapped_column(ForeignKey("volumes.id", ondelete="RESTRICT"), default=None)
    position: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(Text, default="self")
    created: Mapped[str] = mapped_column(Text, default="")
    body: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[str] = mapped_column(Text, default="")  # 正文最后一次被写的时间，latest_card 用
    endpoint: Mapped[str] = mapped_column(
        Text, default="", server_default=""
    )  # 卡的终点；写章不知道它，只有规划和最后一章用
    # 建议卡状态，取值和含义见 cardstore.PENDING_STATES；"" 是普通卡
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
    # 章表规划落库的时间（files.stamp）；空串＝没记过（老卡）。比它晚改过的设定、人物，卡上提示"设定已变"
    planned_at: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 作者拒绝过的新线 [{name, role}]，去重、有上限；再规划时告诉模型别再提。不进快照，也不被重新规划清掉
    rejected_lines: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default="[]")
    # 规划落库时那份"规划输入指纹"（cardstore.planning_fingerprint）；空串＝老卡。和现在的输入对不上就提示"规划还没更新"
    planned_inputs: Mapped[str] = mapped_column(Text, default="", server_default="")
    opening: Mapped[str] = mapped_column(Text, default="", server_default="")  # 推演从哪里起：主角这时的处境
    pace: Mapped[str] = mapped_column(Text, default="", server_default="")  # 推演的节奏，取值见 deduction.PACES
    recap: Mapped[str] = mapped_column(
        Text, default="", server_default=""
    )  # 推完后 AI 写给作者看的梗概；不动作者写的卡纲

    volume: Mapped[Volume | None] = relationship(back_populates="cards")
    chapters: Mapped[list["Chapter"]] = relationship(
        back_populates="card", order_by="Chapter.position", cascade="all, delete-orphan", passive_deletes=True
    )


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
    lines: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default="[]")  # [{line_id, note, closes_line}]
    # 这一章勾选的"有什么戏"（名字取自 prompts/skill_switches.json 的 A 类），写章时开关名会写进检索技巧的查询里
    switches: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    # 这一章的张力分：0＝没填，1–5＝平静…高潮；程序要比较、连成曲线，所以是整数不是文字
    tension: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    title: Mapped[str] = mapped_column(Text, default="", server_default="")  # 章名；没写的章也有
    story: Mapped[str] = mapped_column(Text, default="", server_default="")  # 章纲，一段普通文字，作者能直接改
    # 假＝作者改过 story，end_state 还没跟着重对
    story_synced: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    out_of_date: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # 它对应的步后来改过、换过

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
    state 为 "pending" 是模型提出、等作者批准的新线候选；"candidate" 是作者把一个问题留作故事线，还没真的开。"""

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


class _OnChapter:
    """挂在某一章上的事。章被删后 chapter_id 变空，改看它接在谁后面：lost_after 是 "chapter:<id>"、"card:<id>"（卡的开头）
    或 "book"（全书开头），lost_order 从 1 起、排同一处的几件；0＝没丢过章。只由 timeline.let_go 写、timeline 读。
    lost_after 用 JSON 列：退回改动时，靠 JSON 列里的 id 认出这一章还有东西接着，不会把它删掉。"""

    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    lost_after: Mapped[str | None] = mapped_column(JSON(none_as_null=True), default=None)
    lost_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class LineRecord(_OnChapter, Base):
    """线上的一条记录（线上的一个节点）：原文一段。它在每条线上各有一行 line_entries（收了什么记在那里）。
    它埋下的伏笔是 seeds.record_id 指着它的行（只有已确认的记录有）。
    start/end 是原文在该章正文里的位置，不往正文里写标签。卡、章被删时记录留下，位置见 _OnChapter。"""

    __tablename__ = "line_records"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str | None] = mapped_column(ForeignKey("cards.id", ondelete="SET NULL"), default=None)
    text: Mapped[str] = mapped_column(Text, default="")
    note: Mapped[str] = mapped_column(Text, default="")
    start: Mapped[int | None] = mapped_column(Integer, default=None)
    end: Mapped[int | None] = mapped_column(Integer, default=None)
    state: Mapped[str] = mapped_column(Text, default="", server_default="")
    created: Mapped[str] = mapped_column(Text, default="")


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


class Seed(_OnChapter, Base):
    """伏笔：可以不挂线。"收了没"不存，由收了它的节点算（seeds.seed_status 一处）；"已埋"＝planted 为真或有 record_id。
    planted 为假的是规划里计划埋的（跟着章走，章被重新规划或删除时一起清）。"""

    __tablename__ = "seeds"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    what: Mapped[str] = mapped_column(Text)  # 埋了什么
    plan_close: Mapped[str] = mapped_column(Text, default="", server_default="")  # 打算在哪收
    line_id: Mapped[str | None] = mapped_column(ForeignKey("lines.id", ondelete="SET NULL"), default=None)
    close_chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    record_id: Mapped[str | None] = mapped_column(ForeignKey("line_records.id", ondelete="SET NULL"), default=None)
    planted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # 推演时打算埋在哪一步、收在哪一步
    step_id: Mapped[str | None] = mapped_column(ForeignKey("steps.id", ondelete="SET NULL"), default=None)
    close_step_id: Mapped[str | None] = mapped_column(ForeignKey("steps.id", ondelete="SET NULL"), default=None)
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


# ---- 剧情路线图 ----
# 阶段和步排在同一列里，阶段是分界，步属于它前面最近的阶段；position 怎么排、怎么算属于谁，见 route_order。只由 route 读写。


class Stage(Base):
    """故事卡里的一个阶段。没有步的，是作者只写了梗概、还没推的。"""

    __tablename__ = "stages"
    __table_args__ = (Index("ix_stages_card", "card_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    position: Mapped[str] = mapped_column(Text)
    # 空＝正式的；不空＝AI 展开这一张梗概得来的草稿，作者还没采纳
    draft_of: Mapped[str | None] = mapped_column(ForeignKey("stages.id", ondelete="CASCADE"), default=None)
    lineup: Mapped[str] = mapped_column(
        Text, default=""
    )  # 加进来时这一列有哪些阶段，按先后，见 route_order.keep_stage_order
    name: Mapped[str] = mapped_column(Text, default="")  # 空＝推出来的步还没归过阶段
    premise: Mapped[str] = mapped_column(Text, default="")  # 作者写的梗概原话
    intro: Mapped[str] = mapped_column(Text, default="")
    lead_in: Mapped[str] = mapped_column(Text, default="")  # 从上一阶段过来之间的那件事；空＝自然过去
    lead_in_step_id: Mapped[str] = mapped_column(Text, default="")  # 那件事就是哪一步；步没了当没填
    lead_in_ask: Mapped[str] = mapped_column(Text, default="")  # 那件事不在步里：asking 等作者说怎么办，noted 只记着
    est_chapters: Mapped[int | None] = mapped_column(Integer, default=None)  # 预计几章
    describe_dirty: Mapped[bool] = mapped_column(Boolean, default=False)  # 步变了，名称和介绍还没重写
    unconfirmed: Mapped[list[str]] = mapped_column(JSON, default=list)  # AI 重写了、等作者认的格子
    touched: Mapped[list[str]] = mapped_column(JSON, default=list)  # 作者亲手改过的格子，AI 不覆盖


class Step(Base):
    """路线图上的一步：变故（可以没有）、选择、结果。最后一步可以还没有选择。"""

    __tablename__ = "steps"
    __table_args__ = (Index("ix_steps_card", "card_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    position: Mapped[str] = mapped_column(Text)
    draft_of: Mapped[str | None] = mapped_column(ForeignKey("stages.id", ondelete="CASCADE"), default=None)
    event: Mapped[str] = mapped_column(Text, default="")
    event_short: Mapped[str] = mapped_column(Text, default="")  # 图上写的短句
    choice: Mapped[str] = mapped_column(Text, default="")
    choice_why: Mapped[str] = mapped_column(Text, default="")
    choice_by: Mapped[str] = mapped_column(Text, default="")  # ai / user
    options: Mapped[list[dict]] = mapped_column(JSON, default=list)  # 没选的 [{text, effect, why, by}]
    done: Mapped[bool | None] = mapped_column(Boolean, default=None)  # 办成没有；空＝还没推出来
    result: Mapped[str] = mapped_column(Text, default="")
    situation: Mapped[str] = mapped_column(Text, default="")  # 结果带来的新情况，可空
    situation_good: Mapped[bool | None] = mapped_column(Boolean, default=None)
    line_id: Mapped[str | None] = mapped_column(ForeignKey("lines.id", ondelete="SET NULL"), default=None)
    natural: Mapped[str] = mapped_column(Text, default="")  # 被判成自然后果的理由
    natural_ok: Mapped[bool] = mapped_column(Boolean, default=False)  # 作者说就这样
    registered: Mapped[bool] = mapped_column(
        Boolean, default=False
    )  # 假＝变化和用到的东西没登记过，或字改了还没重新登记
    # 前一步是这几种样子（指纹）时，它都接得上：写它的时候那样，和后来对过、说没关系的。现在的不在里面就是受影响
    follows: Mapped[list[str]] = mapped_column(JSON, default=list)
    touched: Mapped[list[str]] = mapped_column(JSON, default=list)
    created: Mapped[str] = mapped_column(Text, default="")


class StepChapter(Base):
    """步和章的对应：一章能跨几步，一步能跨几章。"""

    __tablename__ = "step_chapters"
    __table_args__ = (Index("ix_step_chapters_chapter", "chapter_id"),)

    step_id: Mapped[str] = mapped_column(ForeignKey("steps.id", ondelete="CASCADE"), primary_key=True)
    chapter_id: Mapped[str] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"), primary_key=True)


class StepChange(Base):
    """这一步让谁的哪一样变了。是打算，不是已经写进正文的事：那是 setting_changes。
    内容的几格和 setting_changes 同名同义；同一个人同一栏同一个名字就是同一样东西。"""

    __tablename__ = "step_changes"

    step_id: Mapped[str] = mapped_column(ForeignKey("steps.id", ondelete="CASCADE"), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    who: Mapped[str] = mapped_column(JSON)  # "person:<id>"，或没有人物卡的一个名字（“读者”）
    column: Mapped[str] = mapped_column(Text)  # 能力 / 状态 / 资源 / 关系 / 知道
    name: Mapped[str] = mapped_column(Text, default="")  # 叫什么；知道的是那件事的一句话；关系没有名字
    to: Mapped[str | None] = mapped_column(JSON(none_as_null=True), default=None)  # 关系：对谁
    unit: Mapped[str] = mapped_column(Text, default="")
    value: Mapped[str | None] = mapped_column(Text, default=None)
    power: Mapped[list | None] = mapped_column(JSON(none_as_null=True), default=None)
    delta: Mapped[float | None] = mapped_column(Float, default=None)
    status: Mapped[str] = mapped_column(Text, default="")
    good: Mapped[bool | None] = mapped_column(Boolean, default=None)
    ended: Mapped[bool] = mapped_column(Boolean, default=False)
    # 一步跨几章时，打算写在哪一章
    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)


class StepUse(Base):
    """这一步靠什么成立。target 是 "entry:<id>"、"person:<id>"，或手里的一样东西 "hold:…"（route.hold_ref）。"""

    __tablename__ = "step_uses"

    step_id: Mapped[str] = mapped_column(ForeignKey("steps.id", ondelete="CASCADE"), primary_key=True)
    target: Mapped[str] = mapped_column(JSON, primary_key=True)
    # 真＝没有明写，是从这一步的变化看出来的：花掉、用没了，或这时才得到。只看有没有、够不够，不比别的
    auto: Mapped[bool] = mapped_column(Boolean, default=False)
    # 它是这几种样子时，这一步都说得通（见 Step.follows）
    seen: Mapped[list] = mapped_column(JSON, default=list)


class Issue(Base):
    """查出来的一个问题。读写在 issues.py。"""

    __tablename__ = "issues"
    __table_args__ = (Index("ix_issues_card", "card_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    # 说的是哪里，由小到大填到知道的为止；全空＝整本书（世界观的审核）
    card_id: Mapped[str | None] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"), default=None)
    step_id: Mapped[str | None] = mapped_column(ForeignKey("steps.id", ondelete="CASCADE"), default=None)
    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"), default=None)
    kind: Mapped[str] = mapped_column(Text)  # 哪一条检查查出来的，查的人自己定
    about: Mapped[list[str]] = mapped_column(JSON, default=list)  # 牵涉哪几样东西（引用），排好序
    weak: Mapped[bool] = mapped_column(Boolean, default=False)  # 真＝没错，只是写得不够好
    text: Mapped[str] = mapped_column(Text)
    suggestion: Mapped[str] = mapped_column(Text, default="")
    quote: Mapped[str] = mapped_column(Text, default="")  # 正文里的原句
    state: Mapped[str] = mapped_column(Text, default="open")  # open / solved / line 留作故事线 / ignored
    line_id: Mapped[str | None] = mapped_column(ForeignKey("lines.id", ondelete="SET NULL"), default=None)
    created: Mapped[str] = mapped_column(Text, default="")


class Deduction(Base):
    """一次推演。谁在跑、停没停在 jobs 表；这里只存接着推要知道的。id 就是它那次改动的 id（changes）。
    改动记录不记这张表：撤掉一次推演，留下的这一行只说明有过这么一次。"""

    __tablename__ = "deductions"
    __table_args__ = (Index("ix_deductions_card", "card_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    mode: Mapped[str] = mapped_column(Text)  # ask 关键的地方停下来问 / auto 完全不问
    progress: Mapped[dict] = mapped_column(JSON)  # 推到哪了，形状见 deduce.next_action.Progress
    said: Mapped[list[dict]] = mapped_column(JSON, default=list)  # 作者中途说的话 [{n 说的时候在推第几步, text}]
    account: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), default=None)  # 推完的交代；空＝还没推完
    created: Mapped[str] = mapped_column(Text, default="")


# ---- 卷纲 ----


class VolumeCell(Base):
    """卷纲的一格；有哪几格见 volumes.CELLS。一格一行：作者改了这一格，AI 改的另一格照样能单独撤。"""

    __tablename__ = "volume_cells"

    volume_id: Mapped[str] = mapped_column(ForeignKey("volumes.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    text: Mapped[str] = mapped_column(Text, default="")
    by: Mapped[str] = mapped_column(Text)  # user / ai
    why: Mapped[str] = mapped_column(Text, default="")  # AI 为什么这么填
    based_on: Mapped[dict] = mapped_column(JSON, default=dict)  # AI 写它的时候，它靠着的那几格写的是什么 {格子: 文字}


class VolumeDebt(Base):
    """读者盼着的一件大事，还没写就先打算好的；正文里已经埋下的是伏笔（Seed）。"""

    __tablename__ = "volume_debts"
    __table_args__ = (Index("ix_volume_debts_volume", "volume_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    volume_id: Mapped[str] = mapped_column(ForeignKey("volumes.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    plan: Mapped[str] = mapped_column(Text)  # pay 这一卷兑现 / keep 留给后面
    paid_card_id: Mapped[str | None] = mapped_column(ForeignKey("cards.id", ondelete="SET NULL"), default=None)
    by: Mapped[str] = mapped_column(Text)
    based_on: Mapped[str] = mapped_column(Text, default="")  # AI 写它的时候，完结条件写的是什么


# ---- 设定（新的存法）----
# 种类 -> 条目 -> 小规则；人物 -> 他的能力、状态、资源、关系；会跟着章变的，变化都在 setting_changes 一张表里。
# 行上的那一格是故事开场时的样子，之后每变一次在变化表里加一行；某一章时是什么样，由 setting_view 现算。
# 没有外键的引用一律写成 "entry:<id>" 这样的字符串放在 JSON 列里：指着的东西没了，读的时候当没有这一条。


class Kind(Base):
    """设定的种类。内置的 id 固定（kinds.BUILTIN），每本书都一样；作者能自己加。"""

    __tablename__ = "kinds"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)  # 只管先后，允许有空号；下面几张表的也是
    name: Mapped[str] = mapped_column(Text)
    purpose: Mapped[str] = mapped_column(Text, default="")  # 装什么，一句话
    card_style: Mapped[str] = mapped_column(Text, default="")  # 卡面样子，取值见 kinds.CARD_STYLES
    initial: Mapped[str] = mapped_column(Text, default="")  # 目录小章上的那个字
    template_id: Mapped[str] = mapped_column(Text, default="")  # 蓝本：这一类来自哪份世界模板；空＝不是模板带来的


class Entry(Base):
    """一条设定；势力、种族、规则也都是条目。state：空＝正式的，pending＝AI 写的等作者点头，rejected＝作者不要的
    （留着，好告诉 AI 别再提）。"""

    __tablename__ = "entries"
    __table_args__ = (Index("ix_entries_kind_position", "kind_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind_id: Mapped[str] = mapped_column(ForeignKey("kinds.id", ondelete="RESTRICT"))
    position: Mapped[int] = mapped_column(Integer)  # 作者能上下挪；历史一类就是先后
    name: Mapped[str] = mapped_column(Text)
    intro: Mapped[str] = mapped_column(Text, default="")  # 介绍，平常是一句话
    happened: Mapped[str] = mapped_column(Text, default="")  # 发生在什么时候，只有历史用
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    links: Mapped[list[str]] = mapped_column(JSON, default=list)  # 关联的条目、人物
    later: Mapped[str] = mapped_column(Text, default="")  # 以后的打算：推演看得到，写章看不到
    spare: Mapped[bool] = mapped_column(Boolean, default=False)  # 备用：AI 不读
    hinders: Mapped[bool] = mapped_column(Boolean, default=False)  # 是会拦住主角的规矩
    source: Mapped[str] = mapped_column(Text, default="self")  # self 作者 / ai / template 世界模板带来的
    template_id: Mapped[str] = mapped_column(Text, default="")
    template_text: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), default=None)  # 模板里的原样
    change_note: Mapped[str] = mapped_column(Text, default="")  # 本书改了它的什么
    from_step: Mapped[str] = mapped_column(Text, default="")  # 推演到哪一步冒出来的（步的 id）
    state: Mapped[str] = mapped_column(Text, default="")
    # AI 改了已有的条目、等作者点头时：改之前的样子（形状见 setting_edit）。空＝这一条是新写的
    prev: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), default=None)
    created: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[str] = mapped_column(Text, default="")


class EntryRule(Base):
    """条目的一条小规则，能单条待确认。text 是开场时的，后来变成什么样、哪一章起没有了，也在变化表里。"""

    __tablename__ = "entry_rules"
    __table_args__ = (Index("ix_entry_rules_entry_position", "entry_id", "position"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    entry_id: Mapped[str] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text, default="")  # 空 / pending


class Character(Base):
    """人物。不挂在势力下面：归属是 main、others 两格引用，势力删了人还在，只是变成未分配。state、prev 同 Entry。"""

    __tablename__ = "characters"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    tier: Mapped[str] = mapped_column(Text, default="")  # 档位，取值见 setting_fields.PersonCells；空＝没定
    intro: Mapped[str] = mapped_column(Text, default="")  # 一句话说清他是个什么样的人
    main: Mapped[str | None] = mapped_column(JSON(none_as_null=True), default=None)  # 主要归属；空＝未分配
    others: Mapped[list[str]] = mapped_column(JSON, default=list)  # 其他归属
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)  # 性格标签
    manner: Mapped[str] = mapped_column(Text, default="")  # 办事方式
    identity: Mapped[str] = mapped_column(Text, default="")  # 身份和经历
    stance: Mapped[str] = mapped_column(Text, default="")  # 立场
    last_resort: Mapped[str] = mapped_column(Text, default="")  # 底牌
    secret: Mapped[str] = mapped_column(Text, default="")  # 秘密：不给写章看
    later: Mapped[str] = mapped_column(Text, default="")
    spare: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(Text, default="self")  # self / ai
    from_step: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(Text, default="")
    prev: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), default=None)
    created: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[str] = mapped_column(Text, default="")


class PersonItem(Base):
    """人物的一样能力、状态、资源，或他和另一个人的关系（只记他这一边怎么看）。
    这里只有不变的部分；现在是什么样、有多少、什么时候得来的，全在变化表里。没有变化就等于还没有这样东西。"""

    __tablename__ = "person_items"
    __table_args__ = (Index("ix_person_items_person", "person_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    person_id: Mapped[str] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"))
    column: Mapped[str] = mapped_column(Text)  # 能力 / 状态 / 资源 / 关系
    name: Mapped[str] = mapped_column(Text, default="")  # 关系没有名字
    old_names: Mapped[list[str]] = mapped_column(
        JSON, default=list
    )  # 作者改名以前叫过什么：路线图上撤回来的步还用着旧叫法
    to_person_id: Mapped[str | None] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), default=None)
    note: Mapped[str] = mapped_column(Text, default="")
    unit: Mapped[str] = mapped_column(Text, default="")  # 数量的单位，只有资源用
    # 是哪一条设定（"entry:<id>"），或力量体系里的哪一项（路径，见 abilities.check_ref）
    link: Mapped[str | list | None] = mapped_column(JSON(none_as_null=True), default=None)
    from_step: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(Text, default="")  # 空 / pending
    created: Mapped[str] = mapped_column(Text, default="")


class SettingChange(_OnChapter, Base):
    """一次变化：哪样东西（entry_id、rule_id、person_id、item_id 恰好一个）的哪一栏，从哪里起，变成什么。
    “从什么变来”不存：就是前一次变成的样子，中间改一条、删一条，前后自己接上。

    place 说从哪里起：opening 开场就有；chapter 从 chapter_id 那一章起；unset 没填（不算数，等作者补）。
    章被删以后 place 仍是 chapter，不会变成“开场就有”；那时排在哪见 _OnChapter。"""

    __tablename__ = "setting_changes"
    __table_args__ = (
        Index("ix_setting_changes_entry", "entry_id"),
        Index("ix_setting_changes_rule", "rule_id"),
        Index("ix_setting_changes_person", "person_id"),
        Index("ix_setting_changes_item", "item_id"),
        Index("ix_setting_changes_chapter", "chapter_id"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    entry_id: Mapped[str | None] = mapped_column(ForeignKey("entries.id", ondelete="CASCADE"), default=None)
    rule_id: Mapped[str | None] = mapped_column(ForeignKey("entry_rules.id", ondelete="CASCADE"), default=None)
    person_id: Mapped[str | None] = mapped_column(ForeignKey("characters.id", ondelete="CASCADE"), default=None)
    item_id: Mapped[str | None] = mapped_column(ForeignKey("person_items.id", ondelete="CASCADE"), default=None)
    field: Mapped[str] = mapped_column(Text)  # 哪一栏，见 setting_fields
    value: Mapped[str | list | None] = mapped_column(JSON(none_as_null=True), default=None)  # 变成什么
    power: Mapped[list | None] = mapped_column(JSON(none_as_null=True), default=None)  # 变成力量体系里的哪一项
    delta: Mapped[float | None] = mapped_column(Float, default=None)  # 数量的增减；现在有多少是一路加起来的
    status: Mapped[str] = mapped_column(Text, default="")  # 资源变成了：持有 / 待卖 / 已升级 / 已用完；空＝没变
    good: Mapped[bool | None] = mapped_column(Boolean, default=None)  # 状态对他有利还是不利；空＝没说
    ended: Mapped[bool] = mapped_column(Boolean, default=False)  # 从这里起就没有了
    place: Mapped[str] = mapped_column(Text)
    why: Mapped[str] = mapped_column(Text, default="")
    quote: Mapped[str] = mapped_column(Text, default="")  # 正文里的原句
    start: Mapped[int | None] = mapped_column(Integer, default=None)  # 原句在那一章正文里的起止
    end: Mapped[int | None] = mapped_column(Integer, default=None)
    state: Mapped[str] = mapped_column(Text, default="")  # 空 / pending
    created: Mapped[str] = mapped_column(Text, default="")  # 登记时间：同一章里几次变化按它排先后


class ChatSession(Base):
    """聊天的一个对话（只存元数据，消息在会话文件里）。title 空串表示还没起名，前端显示「新对话」。
    started_on 是创建时所在的页面范围（world、volume:<卷id>、card:<卡id>），只用来在列表里写「在哪个页面开始的」。"""

    __tablename__ = "chat_sessions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text, default="")
    started_on: Mapped[str] = mapped_column(Text, default="world")
    created: Mapped[str] = mapped_column(Text, default="")
    last_used: Mapped[str] = mapped_column(Text, default="")


class Form(Base):
    """一件要向作者问清的事，由 asking 包推着走。"""

    __tablename__ = "forms"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)  # 开表单的人起的名字，只给他自己认；同一 scope 里没问完的不重名
    scope: Mapped[str] = mapped_column(Text)  # book / volume:<卷id> / card:<卡id>
    about: Mapped[str] = mapped_column(Text)  # 这件事是什么，一句话，给模型看
    mode: Mapped[str] = mapped_column(Text)  # ask 照常问 / key 只问关键的格 / auto 全由 AI 填
    state: Mapped[str] = mapped_column(Text)  # asking 问着 / suggesting 等候选 / done 问完了
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    # 最近发出去的问题 {ask_id, slot, title, options}；等候选时还留着上一个，用来保证下一问和它不一样
    pending: Mapped[dict | None] = mapped_column(JSON, default=None)
    created: Mapped[str] = mapped_column(Text, default="")

    slots: Mapped[list["FormSlot"]] = relationship(
        order_by="FormSlot.position", cascade="all, delete-orphan", lazy="selectin"
    )


class FormSlot(Base):
    """表单的一格：怎么问，和问到了什么。"""

    __tablename__ = "form_slots"

    form_id: Mapped[str] = mapped_column(ForeignKey("forms.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(Text)
    again: Mapped[str] = mapped_column(Text, default="")  # 第二次问用的另一种问法
    how: Mapped[str] = mapped_column(Text)  # 取值见 asking.Slot
    value: Mapped[str] = mapped_column(Text, default="")
    choice: Mapped[str] = mapped_column(Text, default="")  # 选中的候选 id；作者自己说的是空
    words: Mapped[str] = mapped_column(Text, default="")  # 作者原话，一字不改
    by: Mapped[str] = mapped_column(Text, default="")  # author 他说的 / picked 他挑的 / ai AI 填的；空是还没填
    asked: Mapped[int] = mapped_column(Integer, default=0)
    left_to_ai: Mapped[bool] = mapped_column(Boolean, default=False)  # 作者看过选项，说这一格你来
    # [{id, text, effect, ready, dropped}]，推荐的在前。ready 是开表单时就有的，dropped 是作者不要的
    candidates: Mapped[list[dict]] = mapped_column(JSON, default=list)
    # 作者只说了个大概的话 [{words, used}]；used 是已经交给想候选的调用用过
    halves: Mapped[list[dict]] = mapped_column(JSON, default=list)


class AuthorNote(Base):
    """作者说过、以后还要用的话。读写在 author_notes.py。"""

    __tablename__ = "author_notes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)  # no 不要 / keep 留着 / theme 想表达的道理
    words: Mapped[str] = mapped_column(Text)  # 原话，一字不改
    scope: Mapped[str] = mapped_column(Text)  # 说的是哪一处：book / volume:<卷id> / card:<卡id>
    state: Mapped[str] = mapped_column(Text)  # on 照着做 / once 只记了一笔，先不带给 AI / old 并进别的规则了
    # said 他说的 / unpicked 没选的候选 / replaced 被换掉的旧答案 / unsorted 没归类
    origin: Mapped[str] = mapped_column(Text)
    rule: Mapped[str] = mapped_column(Text, default="")  # 「不要」整理成的一条规则；没整理过是空，照原话
    why: Mapped[str] = mapped_column(Text, default="")
    edge: Mapped[str] = mapped_column(Text, default="")  # 规则管到哪为止
    created: Mapped[str] = mapped_column(Text, default="")


class ChangeRecord(Base):
    """一次改动：谁、什么时候、改了什么、撤了没有。改到的每一格在 change_log；怎么开、怎么撤见 changes.py。"""

    __tablename__ = "changes"
    __table_args__ = (Index("ix_changes_turn", "turn_id"), Index("ix_changes_created", "created"))

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text)  # 哪一类，取值见 changes.py 开头
    who: Mapped[str] = mapped_column(Text)  # user / ai
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    target: Mapped[str] = mapped_column(Text, default="", server_default="")  # 引用字符串（refs），说不清是空串
    session_id: Mapped[str] = mapped_column(Text, default="", server_default="")  # 显示在哪个对话里
    # 算在那个对话的哪句话头上：退回那句话就一起退。空＝聊天退回不动它
    turn_id: Mapped[str] = mapped_column(Text, default="", server_default="")
    undone_by: Mapped[str] = mapped_column(Text, default="", server_default="")  # 被哪次撤销撤掉了；空＝没撤
    created: Mapped[str] = mapped_column(Text, default="", server_default="")


class ChangeLog(Base):
    """一次改动里的一笔，撤的时候倒着还原；由 changelog.py 的触发器写。flow.db 里也建一张同样的表。
    数据库行：key、old、new 是 {列名: SQL 字面量} 的 JSON；章正文文件（op="f"）的 key 是相对路径、old、new 是全文或 null。"""

    __tablename__ = "change_log"
    __table_args__ = (Index("ix_change_log_change", "change_id"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    change_id: Mapped[str] = mapped_column(Text)
    tbl: Mapped[str] = mapped_column(Text)
    op: Mapped[str] = mapped_column(Text)  # i 新建 / u 修改 / d 删除 / f 文件
    key: Mapped[str] = mapped_column(Text)
    old: Mapped[str | None] = mapped_column(Text, default=None)
    new: Mapped[str | None] = mapped_column(Text, default=None)


class Job(Base):
    """一件大活（写章、规划，以后的推演、检查）：谁占着哪个对象、干到哪一步。读写都在 storage/jobs.py。
    state 是 running、waiting 的行就是占位，同一个 owner_id 同时只能有一行；别的状态是上一次的结果，下一次占位时就清掉，
    所以要长期留着的东西（推好的步）不放这里。撤销、退回都不碰它（changelog 不记这张表）。"""

    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_owner", "owner_id", unique=True, sqlite_where=text("state IN ('running', 'waiting')")),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    owner_id: Mapped[str] = mapped_column(Text)  # 被占住的对象：现在都是故事卡 id
    kind: Mapped[str] = mapped_column(Text)  # 哪一种活，程序认的
    label: Mapped[str] = mapped_column(Text, default="")  # 在干什么，给人看
    can_stop: Mapped[bool] = mapped_column(Boolean)  # 在请求里当场做的活停不了
    state: Mapped[str] = mapped_column(Text)  # running / waiting / done / stopped / failed / interrupted
    step: Mapped[str] = mapped_column(Text, default="")  # 干到哪一步，各种活自己定
    detail: Mapped[dict] = mapped_column(JSON, default=dict)  # 进度和结果，各种活自己定
    error: Mapped[str] = mapped_column(Text, default="")  # failed 时的原因，给人看
    rev: Mapped[int] = mapped_column(Integer, default=0)  # 每改一次加 1：页面据此丢掉晚到的旧消息
    created: Mapped[str] = mapped_column(Text, default="")


class FileToken(Base):
    """最近一次连文件一起改的事务的记号，最多一行；断电后靠它判断库提交了没有（filewrites.py）。"""

    __tablename__ = "file_token"

    token: Mapped[str] = mapped_column(Text, primary_key=True)
