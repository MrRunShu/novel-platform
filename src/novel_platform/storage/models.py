"""book.db 的表。一本书一个库；卷、故事卡、设定、人物的文字内容（卷纲、卡纲、设定的介绍）是字段，
章的正文在 chapters/<章id>.md。

position 是同一个父对象下的顺序，从 1 起、连续。卷和不属于任何卷的故事卡排在同一列里，共用一套号；
卷里的卡在卷内另排。这两种 position 只由 shelf 改。全书"第几章"不存，由 timeline 按这一列的顺序现算。
"""

from sqlalchemy import JSON, Boolean, Float, ForeignKey, Index, Integer, Text, text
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
    last_opened: Mapped[str | None] = mapped_column(
        Text, default=None
    )  # 最近一次进入这本书的时间（ISO）；没进过是 None
    abilities: Mapped[dict | None] = mapped_column(JSON, default=None)  # 力量体系整份，结构见 abilities.py
    # AI 对力量体系提的、等作者点头的改动，一套体系一份；形状见 abilities.proposals
    ability_proposals: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default="[]")
    # 线的颜色序号发到几了：只增不减，删线后新线也不会拿到旧序号，颜色才不会"换人"
    line_serial: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # 蓝本：主模板，和力量体系来自哪份。别的每一类来自哪份在 kinds.template_id
    world_template: Mapped[str] = mapped_column(Text, default="", server_default="")
    systems_template: Mapped[str] = mapped_column(Text, default="", server_default="")
    tags: Mapped[dict] = mapped_column(
        JSON, default=dict, server_default="{}"
    )  # {genre 流派, power 力量的路数, tone 基调}
    # 写法四格 {person, distance, romance, limits}，读写在 book_style.py
    style: Mapped[dict] = mapped_column(JSON, default=dict, server_default="{}")
    # 一句话融合的方案，还没写进书，一本书一份；形状见 world/blend.py。没有是 None
    blend_plan: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), default=None)
    # 融合以后对不上、等作者一条条定的地方；形状见 world/check.py
    world_clashes: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default="[]")


class Volume(Base):
    __tablename__ = "volumes"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[str] = mapped_column(Text, default="")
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
    updated_at: Mapped[str] = mapped_column(Text, default="")  # 正文最后一次被写的时间，找最近动过的一张用
    endpoint: Mapped[str] = mapped_column(
        Text, default="", server_default=""
    )  # 卡的终点：推演推到哪里算完；写章不知道它
    # 建议卡状态，取值和含义见 cardstore.PENDING_STATES；"" 是普通卡
    pending: Mapped[str] = mapped_column(Text, default="", server_default="")
    people: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")  # 对应的人物 id
    # 作者手加的相关设定（引用）：步里没提到，写这张卡的每一章时也带上
    settings: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    touched: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")  # 作者改过的格子，AI 不覆盖
    opening: Mapped[str] = mapped_column(Text, default="", server_default="")  # 推演从哪里起：主角这时的处境
    pace: Mapped[str] = mapped_column(Text, default="", server_default="")  # 推演的节奏，取值见 deduction.PACES
    recap: Mapped[str] = mapped_column(
        Text, default="", server_default=""
    )  # 推完后 AI 写给作者看的梗概；不动作者写的卡纲
    # 推完以后：这张卡让它所在的那一卷往前走了哪一步，一句话；只给 AI 看
    forward: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 作者想看的场景 [{text, used_in 写在了哪一章的 id，空＝还没写到}]，每个只写一次
    scenes: Mapped[list[dict]] = mapped_column(JSON, default=list, server_default="[]")
    finished: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # 作者说这张卡写完了
    # 作者对这张卡的长期要求，一句一条：定阶段、定这一章、写正文都照着
    wishes: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")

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
    title: Mapped[str] = mapped_column(Text, default="", server_default="")  # 章名；没写的章也有
    # 章纲：讲给写章的 AI 听的一段话，第一句是这一章要做到什么；作者能直接改
    story: Mapped[str] = mapped_column(Text, default="", server_default="")
    end_state: Mapped[str] = mapped_column(Text, default="", server_default="")  # 停在哪；只给写章和检查，不给页面
    # 假＝作者改过 story，end_state 还没跟着重对
    story_synced: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    touched: Mapped[list[str]] = mapped_column(
        JSON, default=list, server_default="[]"
    )  # 作者改过的格子，重新分章不动这一章
    out_of_date: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # 它对应的步后来改过、换过
    summary: Mapped[str] = mapped_column(Text, default="", server_default="")  # 章摘要，后面章的"前文"用
    # 落笔以后的事（检查、改、写后更新）没做完或没做成的原因，给作者看的一句话；空串＝都做完了
    update_error: Mapped[str] = mapped_column(Text, default="", server_default="")
    # 开写那一刻实际发给模型的写章组件快照；整份可能很大，总览和书架读章记录时不该连带读出
    bundle: Mapped[dict | None] = deferred(mapped_column(JSON, default=None))
    # 这一章是怎么写出来的：动笔前的打算、查出过什么、改了哪几处；形状见 chapterstore.NEW_WORK
    work: Mapped[dict | None] = deferred(mapped_column(JSON, default=None))
    people: Mapped[list[str]] = mapped_column(
        JSON, default=list, server_default="[]"
    )  # 正文里出场的人物（引用），程序数出来的
    ends_stage: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # 写完它，这个阶段就完了

    card: Mapped[Card] = relationship(back_populates="chapters")


class AuthorMarks(Base):
    """某段内容每个段落的作者：[{"h": 段落哈希, "a": "ai"|"user"}, ...]，按段落顺序存。
    ref 是引用字符串（refs.py），不是外键：卷纲、卡、章各在不同的表里，删对象时由删除操作自己清。"""

    __tablename__ = "author_marks"

    ref: Mapped[str] = mapped_column(Text, primary_key=True)
    marks: Mapped[list[dict]] = mapped_column(JSON, default=list)


class Line(Base):
    """线：独立存在，名字全书唯一。线上的点就是归它的步（Step.line_id）；完没完看有没有记着在哪一步完的。
    state 为 "pending" 是模型提出、等作者批准的新线；"candidate" 是留着以后用的候选，还没真的开。"""

    __tablename__ = "lines"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True)
    role: Mapped[str] = mapped_column(Text, default="")  # 作用：这条线最终要到哪里
    serial: Mapped[int] = mapped_column(Integer)  # 颜色序号，由 books.line_serial 发
    state: Mapped[str] = mapped_column(Text, default="", server_default="")
    color: Mapped[str] = mapped_column(Text, default="", server_default="")  # 作者挑的颜色；空＝按 serial 配
    # 到哪一步完了；那一步没了、重推了，这条线就又没完
    end_step_id: Mapped[str | None] = mapped_column(ForeignKey("steps.id", ondelete="SET NULL"), default=None)
    used_in: Mapped[str] = mapped_column(Text, default="", server_default="")  # 候选用在哪一卷、哪张卡（引用）
    created: Mapped[str] = mapped_column(Text, default="")


class _OnChapter:
    """挂在某一章上的事。章被删后 chapter_id 变空，改看它接在谁后面：lost_after 是 "chapter:<id>"、"card:<id>"（卡的开头）
    或 "book"（全书开头），lost_order 从 1 起、排同一处的几件；0＝没丢过章。只由 timeline.let_go 写、timeline 读。
    lost_after 用 JSON 列：退回改动时，靠 JSON 列里的 id 认出这一章还有东西接着，不会把它删掉。"""

    chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    lost_after: Mapped[str | None] = mapped_column(JSON(none_as_null=True), default=None)
    lost_order: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Seed(_OnChapter, Base):
    """伏笔：可以不挂线。planted 为假的是打算埋的（跟着步、跟着章走，步拿掉、章删了时一起清）。
    收没收只看 closed_chapter_id，见 seeds.is_closed。"""

    __tablename__ = "seeds"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    what: Mapped[str] = mapped_column(Text)  # 埋了什么
    plan_close: Mapped[str] = mapped_column(Text, default="", server_default="")  # 打算在哪收
    line_id: Mapped[str | None] = mapped_column(ForeignKey("lines.id", ondelete="SET NULL"), default=None)
    close_chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    planted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # 推演时打算埋在哪一步、收在哪一步
    step_id: Mapped[str | None] = mapped_column(ForeignKey("steps.id", ondelete="SET NULL"), default=None)
    close_step_id: Mapped[str | None] = mapped_column(ForeignKey("steps.id", ondelete="SET NULL"), default=None)
    # 真的收在哪一章：作者说的，或写后更新对着正文看出来的
    closed_chapter_id: Mapped[str | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"), default=None)
    closed_text: Mapped[str] = mapped_column(Text, default="", server_default="")  # 怎么收的，一句话
    noted: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # 同 Step.noted
    quote: Mapped[str] = mapped_column(Text, default="", server_default="")  # 同 Step.quote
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
    goal: Mapped[str] = mapped_column(Text, default="")  # 阶段目标
    situation: Mapped[str] = mapped_column(Text, default="")  # 处境：眼下卡在哪
    pace: Mapped[str] = mapped_column(Text, default="")  # 紧凑 / 平稳 / 舒缓；空＝没定
    # 结尾，一句话：没写完时是打算怎么收尾，可空；写完以后换成真写出来的，和 after 一起补
    ending: Mapped[str] = mapped_column(Text, default="")
    outcome: Mapped[str] = mapped_column(Text, default="")  # 目标的结果，取值见 route_cells.OUTCOMES；没写完是空
    refs: Mapped[list[str]] = mapped_column(JSON, default=list)  # 引用内容（引用）
    # 转折点 [{text, chapter_id 写在了哪一章，空＝还没写}]，可以没有、可以几个
    turns: Mapped[list[dict]] = mapped_column(JSON, default=list)
    before: Mapped[str] = mapped_column(Text, default="")  # 这个阶段开始时主角什么样
    after: Mapped[str] = mapped_column(Text, default="")  # 写完时主角什么样，起草下一个阶段时才补
    ended: Mapped[bool] = mapped_column(Boolean, default=False)  # 写完了没有


class Step(Base):
    """路线图上的一步：变故（可以没有）、选择、结果。最后一步可以还没有选择。
    一章一章写的时候，它是一章里的一个点：主要的一个，插曲是挂在同一章上的另外几个。"""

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
    kinds: Mapped[list[str]] = mapped_column(JSON, default=list)  # 哪几种，取值见 route_cells.StepCells
    viewpoint: Mapped[str] = mapped_column(Text, default="")  # 谁的视角
    aside: Mapped[bool] = mapped_column(Boolean, default=False)  # 是插曲
    turning: Mapped[bool] = mapped_column(Boolean, default=False)  # 是转折点
    advance: Mapped[bool] = mapped_column(Boolean, default=False)  # 往阶段目标走了一步
    # 这里用上、提到的旧伏笔（id）。只是提到，不算打算在这里收：收没收由写后更新看正文说
    recalls: Mapped[list[str]] = mapped_column(JSON, default=list)
    # 写完以后程序从正文里记下的，重写那一章时清掉重记；作者改过就变假，算他定的
    noted: Mapped[bool] = mapped_column(Boolean, default=False)
    # 程序记它时抄下的正文原句：重写那一章时留下来的，再记到同一句就不重复
    quote: Mapped[str] = mapped_column(Text, default="")
    created: Mapped[str] = mapped_column(Text, default="")


class StepLine(Base):
    """这一步除了主要的那条线，还碰上了哪几条。kind：hit 撞上、join 加入（汇进来）、spawn 引出（由这一步开启）。"""

    __tablename__ = "step_lines"
    __table_args__ = (Index("ix_step_lines_line", "line_id"),)

    step_id: Mapped[str] = mapped_column(ForeignKey("steps.id", ondelete="CASCADE"), primary_key=True)
    line_id: Mapped[str] = mapped_column(ForeignKey("lines.id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(Text)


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


class ChapterPlan(Base):
    """一份分章方案，每张卡只留最近的一份；读写在 chapter_plans.py。改动记录不记这张表：撤掉一次分章，方案不会又变回等采纳。"""

    __tablename__ = "chapter_plans"
    __table_args__ = (Index("ix_chapter_plans_card", "card_id", unique=True),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    state: Mapped[str] = mapped_column(Text)  # working 在做 / ready 等采纳 / used 已生效 / dropped 不要了
    ask: Mapped[str] = mapped_column(Text, default="")  # 作者的意见，和不要上一份的原因
    base: Mapped[dict] = mapped_column(JSON)  # 分的时候步和章是什么样，采纳前比一遍
    items: Mapped[list[dict]] = mapped_column(JSON)  # 一段段步和分出来的章，形状见 chapter_plans.begin
    notes: Mapped[list[str]] = mapped_column(JSON, default=list)  # 要告诉作者的话
    created: Mapped[str] = mapped_column(Text, default="")


class Draft(Base):
    """AI 给的建议，等作者定：阶段卡、这一章写什么、转折点。一张卡同时只有一份，读写在 drafts.py。
    改动记录不记这张表：撤掉一次「定这一章」，旧草稿不会冒回来和新的撞成两份。"""

    __tablename__ = "drafts"
    __table_args__ = (Index("ix_drafts_card", "card_id", unique=True),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)  # 取值见 drafts.KINDS
    body: Mapped[dict] = mapped_column(JSON)  # 形状由起草它的那一种定
    said: Mapped[list[str]] = mapped_column(JSON, default=list)  # 作者的意见
    # 已经定下的哪个阶段：阶段卡的是要改的那一个（空＝新的一张），别的是这一章写在哪一个
    stage_id: Mapped[str | None] = mapped_column(ForeignKey("stages.id", ondelete="CASCADE"), default=None)
    created: Mapped[str] = mapped_column(Text, default="")


class SettledDraft(Base):
    """定下过的一份建议，连他当时改过的，和是哪次改动定的：撤掉那次改动时照它摆回来，读写在 drafts.py。改动记录不记这张表。"""

    __tablename__ = "settled_drafts"

    change_id: Mapped[str] = mapped_column(ForeignKey("changes.id", ondelete="CASCADE"), primary_key=True)
    draft: Mapped[dict] = mapped_column(JSON)  # Draft 的各格，created 除外


class Rework(Base):
    """照作者意见改好、等他定要不要的几段正文，读写在 reworks.py。采用时拿掉，撤销采用就又摆出来。"""

    __tablename__ = "reworks"

    id: Mapped[str] = mapped_column(Text, primary_key=True)  # 改它的那件活的 id；只剩别处对不上的，是另起的一份
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    notes: Mapped[list[dict]] = mapped_column(JSON)  # 作者的意见
    result: Mapped[dict] = mapped_column(JSON)  # 改好的、对不上的、改不了的，形状见 writing/rework.py
    created: Mapped[str] = mapped_column(Text, default="")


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


class Review(Base):
    """写完一段，AI 回头审的一次，读写在 storage/reviews.py。在不在跑、第几轮只记在那件活上；改过的几处在各章 work 的 rounds 里（带 review_id）。
    改动记录不记这张表：撤掉审核改的字，「审过」照样在。created 空着的不是真审过：升级上来的书，以前写的章当成审过。"""

    __tablename__ = "reviews"
    __table_args__ = (Index("ix_reviews_card", "card_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    chapter_ids: Mapped[list[str]] = mapped_column(JSON, default=list)  # 审的是哪几章，按先后
    why: Mapped[str] = mapped_column(Text)  # 为什么审，取值见 reviews.py
    # 审出来的意见和这一次的几样记录，形状见 reviews.NOTES；只经过 reviews.py 读写
    opinions: Mapped[dict] = mapped_column(JSON, default=dict)
    ideas: Mapped[list[dict]] = mapped_column(JSON, default=list)  # 提议改图的几条，形状见 writing/route_ideas.py
    created: Mapped[str] = mapped_column(Text, default="")


class Deduction(Base):
    """一次推演。谁在跑、停没停在 jobs 表；这里只存接着推要知道的。id 就是它那次改动的 id（changes）。
    改动记录不记这张表：撤掉一次推演，留下的这一行只说明有过这么一次。
    said 是作者中途说的话：n 是说的时候在推第几步，0 是前几次推演时说的；once 是只管那一步的，再推就不带了。"""

    __tablename__ = "deductions"
    __table_args__ = (Index("ix_deductions_card", "card_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"))
    mode: Mapped[str] = mapped_column(Text)  # ask 关键的地方停下来问 / auto 完全不问
    progress: Mapped[dict] = mapped_column(JSON)  # 推到哪了，形状见 deduce.next_action.Progress
    said: Mapped[list[dict]] = mapped_column(JSON, default=list)  # [{n, text, once}]，见类说明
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


# ---- 设定 ----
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
    links: Mapped[list[str]] = mapped_column(JSON, default=list)  # 关联的条目、人物、力量体系
    later: Mapped[str] = mapped_column(Text, default="")  # 以后的打算：推演看得到，写章看不到
    spare: Mapped[bool] = mapped_column(Boolean, default=False)  # 备用：AI 不读
    hinders: Mapped[bool] = mapped_column(Boolean, default=False)  # 是会拦住主角的规矩
    source: Mapped[str] = mapped_column(Text, default="self")  # self 作者 / ai / template 世界模板带来的
    template_id: Mapped[str] = mapped_column(Text, default="")
    template_text: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), default=None)  # 模板里的原样
    change_note: Mapped[str] = mapped_column(Text, default="")  # 本书改了它的什么
    # 作者写的、亲手改过的、点头收下的：换模板、融合都留着它。由存取它的函数记，见 setting_fields.settle。
    # 记的是最近一次动它的时间，空＝没动过：只记真假的话，点头以后他又改过，再撤那次点头，就认不出他改过了
    mine: Mapped[str] = mapped_column(Text, default="", server_default="")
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
    # 他想要什么、还没得到 [{text 空＝得到了或不想要了, chapter_id 哪一章写的}]，一章最多一条。
    # 写后更新记的，只给 AI 看，不是人物卡上的格子；那时候想要什么见 chapter_notes.want_at
    wants: Mapped[list[dict]] = mapped_column(JSON, default=list)
    secret: Mapped[str] = mapped_column(Text, default="")  # 秘密：不给写章看
    later: Mapped[str] = mapped_column(Text, default="")
    spare: Mapped[bool] = mapped_column(Boolean, default=False)
    source: Mapped[str] = mapped_column(Text, default="self")  # self / ai
    from_step: Mapped[str] = mapped_column(Text, default="")
    mine: Mapped[str] = mapped_column(Text, default="", server_default="")  # 同 Entry.mine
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
    # 作者加的、亲手改过的；点头收下的不算。重写主角时留着它
    mine: Mapped[str] = mapped_column(Text, default="", server_default="")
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
    # 没问作者、程序收下的：打算里的写到了，或完全不问。那一章重写、重新更新时跟着重来；作者改过就不算了
    auto: Mapped[bool] = mapped_column(Boolean, default=False)
    created: Mapped[str] = mapped_column(Text, default="")  # 登记时间：同一章里几次变化按它排先后


class ChatSession(Base):
    """聊天的一个对话（只存元数据，消息在会话文件里）。title 空串表示还没起名，前端显示「新对话」。
    started_on 是创建时所在的页面范围（world、lines、volume:<卷id>、card:<卡id>），只用来在列表里写「在哪个页面开始的」。"""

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
    kind: Mapped[str] = mapped_column(
        Text
    )  # first 开书时说的第一句 / want 想要 / no 不要 / keep 留着 / theme 想表达的道理
    words: Mapped[str] = mapped_column(Text)  # 原话，一字不改
    scope: Mapped[str] = mapped_column(Text)  # 说的是哪一处：book / volume:<卷id> / card:<卡id>
    state: Mapped[str] = mapped_column(
        Text
    )  # on 照着做 / raw 嫌写得不好，还没整理成规则，先不带给 AI / old 并进别的规则了
    # said 他说的 / unpicked 没选的候选 / replaced 被换掉的旧答案 / unsorted 没归类
    origin: Mapped[str] = mapped_column(Text)
    rule: Mapped[str] = mapped_column(Text, default="")  # 「不要」整理成的一条规则；没整理过是空，照原话
    why: Mapped[str] = mapped_column(Text, default="")
    edge: Mapped[str] = mapped_column(Text, default="")  # 规则管到哪为止
    created: Mapped[str] = mapped_column(Text, default="")


class OpeningStep(Base):
    """开书走过的一步。先后在 world/steps.py，读写在 opening_steps.py。"""

    __tablename__ = "opening_steps"

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    result: Mapped[dict] = mapped_column(JSON)  # 问作者的一步是 {form_id}；干活的一步是干出来的东西，形状由那一步定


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
    """一次改动里的一笔，撤的时候倒着还原；由 changelog.py 的触发器写。表。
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


class Newcomers(Base):
    """一张故事卡里写到、书里还没有的人和东西，等作者定，读写在 storage/newcomers.py。有这一行就是认过了。改动记录不记这张表。"""

    __tablename__ = "newcomers"

    card_id: Mapped[str] = mapped_column(ForeignKey("cards.id", ondelete="CASCADE"), primary_key=True)
    items: Mapped[list[dict]] = mapped_column(JSON)
    parked: Mapped[bool] = mapped_column(Boolean, default=False)  # 他说先放着
    # 答完接着起草头一张阶段卡时带上的 {wish 他对阶段卡说的, skills 他指定的 Skill}
    onward: Mapped[dict] = mapped_column(JSON, default=dict)
    created: Mapped[str] = mapped_column(Text, default="")


class BookSkill(Base):
    """这本书加载过的一个 Skill。读写都在 bookskills.py。撤销、退回都不碰它（changelog 不记这张表）。"""

    __tablename__ = "book_skills"

    skill_id: Mapped[str] = mapped_column(Text, primary_key=True)  # 装在全软件那一份清单里的 id，那边可能已经删了
    name: Mapped[str] = mapped_column(Text)  # 加载时的名字：装的那一份删掉了，还说得出是哪一个
    loaded_by: Mapped[str] = mapped_column(Text)  # 取值见 bookskills
    dropped: Mapped[bool] = mapped_column(Boolean, default=False)  # 作者去掉了：留着这一行，别的谁都不许再加回来
    told: Mapped[str] = mapped_column(Text, default="")  # 用不了了，已经告诉过他的原因；又能用了就清空
    added: Mapped[str] = mapped_column(Text, default="")


class PageEdit(Base):
    """作者在页面上直接动手的一次改动，AI 读到了没有。读写都在 page_edits.py。撤销、退回都不碰它（changelog 不记这张表）。"""

    __tablename__ = "page_edits"

    change_id: Mapped[str] = mapped_column(Text, primary_key=True)  # 哪次改动；审核里定的一条没有改动，是现编的
    kind: Mapped[str] = mapped_column(Text)  # 哪一种，取值见 changelog.ByHand
    about: Mapped[str] = mapped_column(Text)  # 动的是哪样东西，写法见 page_edits
    read_at: Mapped[str] = mapped_column(Text)  # 什么时候读的；空＝还没读
    batch: Mapped[str] = mapped_column(Text)  # 被哪一次读的：聊天那句话的 id，或那次模型调用的 id


class Job(Base):
    """一件大活（写章、分章，以后的推演、检查）：谁占着哪个对象、干到哪一步。读写都在 storage/jobs.py。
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
