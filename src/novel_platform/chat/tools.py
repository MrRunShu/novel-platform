"""聊天 agent 的工具。每个工具都返回 (给模型看的文本, UI 事件列表)：事件放在 ToolMessage.artifact 里，
聊天流和刷新页面后的历史都从那里读，不另开一条通道。

参数错误（ref 不合法、对象不存在、内容不合格）一律变成中文文本回给模型让它自己改，不抛异常。
create_card 只在新故事卡页有：一轮（作者的一句话以内）最多建成一张。
read_beats、edit_beats 每个页面都有；edit_beats 改哪一卷由 ops 里的节拍 id 决定（_volume_of_ops），没有 id 时和 read_beats
一样按 volume 参数和 ChatToolContext.page_volume 定（_pick_volume）；edit_beats 一批改动在 storage.beats.edit_volume 的
一个事务里做完，有一条不合格整批不写。
故事引擎、大纲、世界观、人物、卷纲的头一版走起草（draft_content 出稿、save_draft 原样写入）：这几处还空着时
edit_content、create_node 在这里拒绝。
作者点了停止之后，任何工具都不再做事（build_tools 末尾统一包一层）。
返回给模型的话不断言页面上发生了什么：工具只存数据、发事件，页面显示与否这里看不到。
ask_user 用 interrupt() 暂停：恢复时这个工具从头再跑，所以 interrupt 之前只做校验，不产生副作用。
拿到回答后，要先想后答的页面（ChatToolContext.think）在这里想一次，思考接在工具返回里。
同一轮里和它并列的其它工具（比如 edit_content）是各自独立的任务，已经完成的不会在恢复时重跑（langgraph v2）。
"""

import threading
import uuid
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Annotated, Callable, Literal, Optional

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, InjectedToolCallId, tool
from langgraph.config import get_stream_writer
from langgraph.prebuilt import InjectedState
from langgraph.types import interrupt

from novel_platform import templates
from novel_platform.chat import memory
from novel_platform.chat.question_card import answered_lines
from novel_platform.errors import InvalidInput, NotFound, NovelPlatformError
from novel_platform.llm.parsing import DEFAULT_KIND, Card
from novel_platform.llm import context
from novel_platform.next_step import ACTIONS, NO_PLANNED_CHAPTERS, planned_left
from novel_platform.planning import drafting
from novel_platform.planning.outline_beats import place_beats_for_new_scenes
from novel_platform.skills import library
from novel_platform.skills.pick import chat_skills
from novel_platform.storage import (
    abilities,
    ability_proposal,
    beats,
    changes,
    docs,
    ids,
    lines,
    novels,
    plan,
    refs,
    seeds,
)
from novel_platform.storage import resources as person_store  # propose_holdings 的参数就叫 resources
from novel_platform.storage.files import file_lock

_RESPONSE = "content_and_artifact"
_MUST_EXIST = ("card", "chapter")  # 这两种 write_ref 会凭空新建；新建要走 create_node 或写章
# 所有"没做成"的回话都用这个开头：模型一眼认得出失败了、库里没变，不会对作者说成已保存
_NOT_DONE = "失败，库里什么都没改："
_STOPPED = f"{_NOT_DONE}作者点了停止，这一步没有执行。"
_ONE_NEW_CARD = f"{_NOT_DONE}没建：这一轮已经建过（或正在建）一张卡，一次只建一张。"
_ONE_CARD = f"{_NOT_DONE}没弹出卡：一次只能弹一张卡。等作者答完前一张，再决定还要不要问。"
START_WRITING_HINT = (
    "下一步：章表已经存进这张卡，页面上应当有一张建议卡列着每章一行和终点（页面显示与否你看不到）；"
    "让作者看一眼，没问题就点建议卡上的“采纳”，不满意可以点“拒绝”（拒绝会还原成规划前的样子）。"
    "想细改章表时才需要进聚焦模式（卡纲右上角），这只是可选项。"
)
# edit_beats 的 fields 能写的栏：模型不能直接写 line_id、close_seed_id 绕过 ref 和编号的检查
BEAT_KEYS = (
    "goal",
    "conflict",
    "outcome",
    "change",
    "why",
    "note",
    "who",
    "place",
    "plant",
    "close_seed",
    "line",
    "kind",
)
_DEFAULT_SECONDARY = "先看看"  # 和 next_step 的确认卡一致
_DRAFT_FIRST = "这里现在还是空的，头一版要专门起草：用 draft_content 出稿给作者看，他认可后用 save_draft 写进去。"
_DRAFT_PERSON_FIRST = (
    "新人物要专门起草：用 draft_content(target=派系的 ref, name=人名) 出稿给作者看，他认可后用 save_draft 建。"
    "新派系只写介绍建好，里面的人物再一个个起草。"
)


@dataclass(frozen=True)
class ChatToolContext:
    root: Path
    novel_id: str
    categories: dict[str, str]
    steps: dict[str, str]  # 世界观的各站 {站 id: 站名}（指导文件里的顺序）
    volume: str = ""  # 新故事卡页要建卡的那一卷（和 create_card 一起给）
    plan_card: Optional[Callable[[str], dict]] = (
        None  # 卡页才有：给这张卡规划章表（参数是作者的意见原话，可为空串），返回 {chapters, summary}
    )
    propose_lines: Callable[[list, list], dict] | None = (
        None  # 卡页才有：给这张卡提线（参数是 new_lines、attach），返回 cardplan.propose_lines 的结果
    )
    create_card: Optional[Callable[[str, str, str], dict]] = (
        None  # 新故事卡页才有：按 (卡纲, 建议位置, 作者原话) 建建议卡并拆章，返回 new_card.create_card 的结果
    )
    abilities: bool = False  # 世界观页才有：读、提议修改能力与规则
    directions: Optional[Callable[[], dict]] = (
        None  # 整卷页、卡页才有：让 AI 给这一卷的卷纲／这张卡提三个方向，返回 {directions}
    )
    propose_beats: Callable[[str], dict] | None = (
        None  # 整卷页才有：给这一卷提节拍（参数是作者回答的原话，卷由页面定），返回 {beats}
    )
    outline_volume: str = ""  # 整卷页才有：这一卷的 id，set_volume_notes 写它的基调和涉及的线
    skill_cells: tuple[str, ...] = ()  # 这个对话能按需查的技巧格子；空就没有 list_skills、read_skill
    skill_stage: str = ""  # 世界观页、整卷、故事卡：再加上这一环节按层筛出的条目
    draft: Callable[[drafting.Target, str, list[str], str], str] | None = (
        None  # 专门起草：(写什么, 要求, 作者原话, 上一稿) -> 稿子全文；给了才有 draft_content、save_draft
    )
    question_cards: bool = True  # 世界观页（推演除外）是 False：问题用文字问，不弹问题卡
    may_act: Callable[[], bool] = lambda: True  # 每个工具执行前问一句：作者点了停止就返回 False
    think: Callable[[list, str], tuple[str, dict]] | None = (
        None  # 世界观页才有：作者答了卡之后想一次，(这之前的消息, 回答) -> (思考，没想成是空串, 给页面的事件)
    )
    # 作者所在页面属于哪一卷的 id（卷纲页、新故事卡页是这一卷，故事卡页是卡所在的卷）；世界观页、线库页返回空串。
    # 用到时才调（故事卡页要查一次库）。read_beats、edit_beats 选默认卷、判断要不要在 summary 前加卷号时用它
    page_volume: Callable[[], str] = lambda: ""


# 受限的工具：(工具名, 这个页面能不能用, 在哪能用)。工具清单不管在哪个页面都一样（固定顺序、说明不变）：
# 工具说明在请求里排在对话历史前面，清单一变历史就整段缓存不上。不能用的照样给，调了只回一句"用不了"。
_RESTRICTED: tuple[tuple[str, Callable[["ChatToolContext"], bool], str], ...] = (
    ("draft_content", lambda ctx: ctx.draft is not None, "聊天对话里"),
    ("save_draft", lambda ctx: ctx.draft is not None, "聊天对话里"),
    ("create_card", lambda ctx: ctx.create_card is not None, "新故事卡页"),
    ("plan_card_chapters", lambda ctx: ctx.plan_card is not None, "故事卡页"),
    ("propose_lines", lambda ctx: ctx.propose_lines is not None, "故事卡页"),
    ("read_abilities", lambda ctx: ctx.abilities, "世界观页"),
    ("propose_abilities", lambda ctx: ctx.abilities, "世界观页"),
    ("set_book", lambda ctx: ctx.abilities, "世界观页"),
    ("propose_holdings", lambda ctx: ctx.abilities, "世界观页"),
    ("propose_directions", lambda ctx: ctx.directions is not None, "整卷页和故事卡页（新故事卡页不行）"),
    ("propose_beats", lambda ctx: ctx.propose_beats is not None, "整卷页（新故事卡页不行）"),
    ("set_volume_notes", lambda ctx: bool(ctx.outline_volume), "整卷页（新故事卡页不行）"),
    ("list_skills", lambda ctx: bool(ctx.skill_cells), "聊天对话里"),
    ("read_skill", lambda ctx: bool(ctx.skill_cells), "聊天对话里"),
)


def _only_in(place: str) -> str:
    return f"只在{place}能用"


def unusable_here(ctx: "ChatToolContext") -> set[str]:
    """这个页面用不了的工具名（按 _RESTRICTED 判断）。"""
    return {name for name, usable, _ in _RESTRICTED if not usable(ctx)}


def _refusing(func: Callable, name: str, place: str) -> Callable:
    @wraps(func)  # 保住签名：langchain 靠它认出要注入的参数
    def run(*args, **kwargs):
        return f"{_NOT_DONE}这个页面用不了 {name}：{_only_in(place)}。不要再调它，按现在的页面做", []

    return run


def _event(name: str, /, **data) -> dict:  # name 仅限位置参数：事件数据里自己有 name 字段
    return {"event": name, "data": data}


def _unknown_station(ctx: ChatToolContext, step: str) -> str:
    return f"不认识的站：{step!r}；可用：{', '.join(sorted(ctx.steps))}"


def _question_payload(card: Optional[Card]) -> dict:
    if card is None:
        raise InvalidInput("type 是 question 时必须给 card")
    return {"type": "question", "card": card.model_dump(), "source": "chat"}


def _confirm_payload(
    ctx: ChatToolContext, text: str, primary_label: str, secondary_label: str, action: str, target: str
) -> dict:
    if not (text.strip() and primary_label.strip() and action):
        raise InvalidInput("type 是 confirm 时必须给 text、primary_label 和 primary_action")
    if action == "goto" and not target.startswith(f"#/n/{ctx.novel_id}/"):
        raise InvalidInput(f"goto 的 target 要是页面路由，形如 #/n/{ctx.novel_id}/volume/<卷id>")
    if action == "write_chapter":
        _card_ref(ctx, target)
    if action == "start_worldbuild" and target and target not in ctx.steps:
        raise InvalidInput(_unknown_station(ctx, target))
    primary = {"label": primary_label.strip(), "action": action, **({"target": target} if target else {})}
    if action == "start_worldbuild" and target:
        primary["title"] = ctx.steps[target]  # 页面往输入框里填"接着聊：<站名>"
    secondary = {"label": secondary_label.strip() or _DEFAULT_SECONDARY, "action": "dismiss"}
    return {"type": "confirm", "text": text.strip(), "primary": primary, "secondary": secondary, "source": "chat"}


def _card_ref(ctx: ChatToolContext, card: str) -> None:
    """card 必须是已存在的故事卡的 ref。"""
    if refs.parse_ref(card).kind != "card":
        raise InvalidInput(f"需要故事卡的 ref（card:<卡id>）：{card!r}")
    if not refs.ref_exists(ctx.root, ctx.novel_id, card, ctx.categories):
        raise NotFound("找不到这张故事卡")


def _check_same_people(root: Path, novel_id: str, faction_id: str, new_text: str) -> None:
    """聊天整份写入派系时，人物名集合必须和库里一致：写入会按名字增删人物，而聊天不删东西，也不借这条路新增。"""
    old = {p["name"] for p in docs.get_faction(root, novel_id, faction_id)["people"]}
    new = {p["name"] for p in docs.split_doc(new_text)[1]}
    if new != old:
        lost, added = "、".join(sorted(old - new)) or "无", "、".join(sorted(new - old)) or "无"
        raise InvalidInput(
            f"聊天不能删除人物，也不能借整份写入新增人物（缺少：{lost}；多出：{added}）："
            "请把现有全部人物小节原样带上（只改要改的内容）；只想改某个人用 person:<id>；新增人物用 draft_content"
        )


def answer_text(payload: dict, answer) -> str:
    """作者对卡的回答（question：{'answers': …} 或 {'skip': True}；confirm：'primary' / 'secondary'），整理成给模型看的一段话。"""
    if payload["type"] == "question":
        lines = [f"- {line}" for line in answered_lines(payload["card"], answer.get("answers", {}))]
        if not lines:
            return "作者跳过了这张问题卡，没有回答。"
        return "作者的回答：\n" + "\n".join(lines)
    chosen = payload["primary"] if answer == "primary" else payload["secondary"]
    note = (
        "这个按钮的动作交给页面去做，做没做成你看不到；你不用再做一遍，也不要说已经完成。"
        if answer == "primary"
        else ""
    )
    return f"作者点了「{chosen['label']}」。{note}".strip()


def _first_ask(messages: list, tool_call_id: str) -> bool:
    """这个调用是不是本轮模型回复里的第一个 ask_user：只有第一个能弹卡（两张卡同时停住，页面只画得出一张）。"""
    calls = next((m.tool_calls for m in reversed(messages) if getattr(m, "tool_calls", None)), [])
    asks = [c["id"] for c in calls if c["name"] == "ask_user"]
    return not asks or asks[0] == tool_call_id


def _card_made_this_turn(messages: list) -> bool:
    """作者最后一句话之后有没有建成过卡：答完问题卡、重试都还算同一轮，工具表是新建的，只能看记忆。"""
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return False
        if isinstance(message, ToolMessage) and any(e["event"] == "card_created" for e in message.artifact or []):
            return True
    return False


def _stoppable(func: Callable, may_act: Callable[[], bool]) -> Callable:
    @wraps(func)  # 保住签名：langchain 靠它认出要注入的参数
    def run(*args, **kwargs):
        return func(*args, **kwargs) if may_act() else (_STOPPED, [])

    return run


def build_tools(ctx: ChatToolContext) -> list[BaseTool]:
    root, novel_id, categories = ctx.root, ctx.novel_id, ctx.categories

    def failed(what: str, exc: Exception):
        # 重试提示只给模型：作者在界面上看不到 id，存储层的文案因此不能带它
        if isinstance(exc, ids.BadId):
            reason = f"{exc}：id 应是 {ids.ID_LEN} 位小写字母和数字；请原样复制上下文里括号内的 ref 重试"
        elif isinstance(exc, NotFound):
            reason = f"{exc}（格式对，但库里没有这个对象；请原样复制上下文里括号内的 ref 重试）"
        else:
            reason = str(exc)
        return f"{_NOT_DONE}{what}：{reason}", []

    def partly(done: str, exc: Exception) -> str:
        # 前面几步已经写进库了：不能说"什么都没改"
        return f"只做成了一部分：{done}；后面的没做成：{exc}"

    @tool(response_format=_RESPONSE)
    def read_content(ref: str):
        """读一份内容的全文。ref：doc:设定id、faction:派系id、person:人物id、outline:卷id、card:卡id、chapter:章id。"""
        try:
            return refs.read_ref(root, novel_id, ref, categories), []
        except (InvalidInput, NotFound) as exc:
            return failed(f"读不了 {ref}", exc)

    def write_content(ref: str, new_text: str, summary: str):
        """改一份已有内容的写入路径：edit_content 和 save_draft 共用。"""
        try:
            kind = refs.parse_ref(ref).kind
            status = (
                plan.read_chapter(root, novel_id, refs.parse_ref(ref).parts[0])["status"] if kind == "chapter" else ""
            )
            if status == plan.PLANNED:  # 在"找不到"之前判断：待写章对 ref_exists 也是不存在，但原因不同
                raise InvalidInput(f"{refs.NOT_WRITTEN}，没有内容可改；要写这一章用 start_write_chapter")
            if kind in _MUST_EXIST and not refs.ref_exists(root, novel_id, ref, categories):
                raise NotFound("找不到这份内容")
            if kind == "chapter":
                if status == plan.PARTIAL:
                    raise InvalidInput("这一章还没写完，请用 start_write_chapter 让作者去写章页接着写")
                _, body = plan.parse_chapter_text(new_text)
                if not body.strip():
                    raise InvalidInput("new_text 去掉标题行后正文是空的，章不能改成空")
            volume = refs.parse_ref(ref).parts[0] if kind == "outline" else ""
            if kind == "doc" and not new_text.strip():
                raise InvalidInput("设定不能被聊天改成空文本；要改请给出完整的新全文")
            summary = summary.strip() or f"修改了 {ref}"
            with file_lock:  # 人物名检查和写入之间不能插进别的写入，否则检查就白做了
                if kind == "faction":
                    _check_same_people(root, novel_id, refs.parse_ref(ref).parts[0], new_text)
                before = plan.read_outline(root, novel_id, volume=volume) if volume else ""
                change_id = changes.apply_write(root, novel_id, ref, new_text, "ai", categories, summary=summary)
        except (InvalidInput, NotFound) as exc:
            return failed(f"没改成 {ref}", exc)
        text, events = f"已改：{summary}", [_event("changed", change_id=change_id, ref=ref, summary=summary)]
        if volume and (beat_ids := place_beats_for_new_scenes(root, novel_id, volume, before, new_text)):
            text += f"。另外按“关键场景”一节在这一卷的节拍表里放了 {len(beat_ids)} 个待确认的节拍，作者点“采纳”才算数。"
            events.append(_event("beats_placed", volume=volume, beat_ids=beat_ids))
        return text, events

    @tool(response_format=_RESPONSE)
    def edit_content(ref: str, new_text: str, summary: str):
        """改一份已有的内容（设定、卷纲、故事卡、章、人物）并立刻存下，作者可撤销。new_text 是改完后的完整全文；
        summary 一句话说清改了什么。没写完的章不能改，要接着写用 start_write_chapter。
        故事引擎、大纲、世界观、人物、卷纲还空着时不能用它写头一版，用 draft_content。"""
        try:
            if ctx.draft is not None and drafting.needs_draft(root, novel_id, ref):
                raise InvalidInput(_DRAFT_FIRST)
        except (InvalidInput, NotFound) as exc:
            return failed(f"没改成 {ref}", exc)
        return write_content(ref, new_text, summary)

    def make_node(template_id: str, parent_ref: str, name: str, content: str, first_doc: dict | None = None):
        """按模板新建的写入路径：create_node 和 save_draft 共用。"""
        try:
            made = templates.create_node(
                root,
                novel_id,
                template_id,
                parent_ref.strip() or None,
                name,
                content,
                categories,
                "ai",
                first_doc=first_doc,
            )
        except (InvalidInput, NotFound) as exc:
            return failed("没建成", exc)
        return f"已建：{made['ref']}", [_event("node_created", **made)]

    @tool(response_format=_RESPONSE)
    def create_node(
        template_id: str,
        parent_ref: str = "",
        name: str = "",
        content: str = "",
        first_doc_name: str = "",
        first_doc_text: str = "",
    ):
        """按模板新建设定（doc）、派系（faction）、人物（person）或设定大类（category）。
        parent_ref：建设定或派系时填它所在的类别名（如 世界设定、角色设计）；建人物时填派系的 ref（faction:派系id）；建大类时留空。
        建大类时 name 是类别名，并同时用 first_doc_name、first_doc_text 给出第一份设定。
        新人物不能用它建，用 draft_content。"""
        new_people = template_id == docs.PERSON or (template_id == docs.FACTION and docs.split_doc(content)[1])
        if ctx.draft is not None and new_people:
            return f"{_NOT_DONE}没建成：{_DRAFT_PERSON_FIRST}", []
        first_doc = {"name": first_doc_name, "text": first_doc_text} if first_doc_name.strip() else None
        return make_node(template_id, parent_ref, name, content, first_doc)

    @tool(response_format=_RESPONSE)
    def draft_content(state: Annotated[dict, InjectedState], target: str, brief: str, name: str = ""):
        """专门起草一份内容（几十秒）：故事引擎、大纲、世界观、人物、卷纲新写或大改时用。只出稿给作者看，不写进库。
        target：设定的 doc:<id>、已有人物的 person:<id>、卷纲 outline:<卷id>；新人物填他要进的派系 faction:<id>，同时给 name（人名）。
        brief：这次要写成什么样，把和作者聊定的要点、他否掉的、要改哪里写清楚；作者的原话系统会另外带给起草的人。
        对同一处再调一次就是在上一稿上改。"""
        try:
            wanted = drafting.target_of(root, novel_id, target, name)
            drafts = memory.drafts_in(state["messages"]).values()
            previous = next(
                (
                    d["text"]
                    for d in reversed(drafts)
                    if (d["ref"], d["name"]) == (wanted.ref, wanted.name) and not d["saved"]
                ),
                "",
            )
            text = ctx.draft(wanted, brief, memory.author_words(state["messages"]), previous)
        except NovelPlatformError as exc:  # 起草是模型调用，它的错误也要如实告诉模型
            return failed("没起草成", exc)
        draft_id = uuid.uuid4().hex[:6]
        return (
            f"稿号 {draft_id}（{wanted.title}），还没写进库。稿子作者已经看到了，不要复述，问他行不行或改哪里；"
            "他认可了才用 save_draft。下面是稿子原文，只用来回答他的追问：\n\n" + text,
            [_event("draft", draft_id=draft_id, ref=wanted.ref, name=wanted.name, title=wanted.title, text=text)],
        )

    save_lock = threading.Lock()  # 同一条回复里并列的两次 save_draft：记忆里还看不到另一次
    saved_now: set[str] = set()

    @tool(response_format=_RESPONSE)
    def save_draft(state: Annotated[dict, InjectedState], draft_id: str):
        """作者看过并认可了某一稿之后，把它原样写进对应的位置（可撤销）。draft_id 是 draft_content 返回的稿号。
        同一稿只写一次。"""
        drafts = memory.drafts_in(state["messages"])
        found = drafts.get(draft_id)
        if found is None:
            have = "、".join(f"{i}（{d['title']}）" for i, d in drafts.items()) or "无"
            return f"{_NOT_DONE}没写：没有这个稿号：{draft_id}；这个对话里的稿：{have}", []
        if not found["replied"]:
            return (
                f"{_NOT_DONE}没写：这一稿是这一条回复里刚起草的，作者还没看过；不要对作者说已保存，先问他行不行。",
                [],
            )
        with save_lock:
            if found["saved"] or draft_id in saved_now:
                return f"{_NOT_DONE}没写：这一稿已经写进去过了（{found['title']}）；要改内容直接用 edit_content", []
            if refs.parse_ref(found["ref"]).kind == docs.FACTION:
                text, events = make_node(docs.PERSON, found["ref"], found["name"], found["text"])
            else:
                text, events = write_content(found["ref"], found["text"], f"按起草稿写了{found['title']}")
            if events:
                saved_now.add(draft_id)
                events[0]["data"]["draft_id"] = draft_id
        return text, events

    @tool(response_format=_RESPONSE)
    def ask_user(
        state: Annotated[dict, InjectedState],
        tool_call_id: Annotated[str, InjectedToolCallId],
        type: Literal["question", "confirm"],
        card: Optional[Card] = None,
        text: str = "",
        primary_label: str = "",
        secondary_label: str = "",
        primary_action: Optional[Literal[ACTIONS]] = None,
        target: str = "",
    ):
        """向作者弹一张卡，作者点完才继续；一次只弹一张，不要和别的工具在同一轮里一起调。
        type=question：弹小问题卡，给 card（questions，每题带选项）。
        type=confirm：弹确认卡，给 text（一段话）、primary_label（主按钮）、可选 secondary_label（次按钮，默认“先看看”）、
        primary_action（goto 跳页面，target 填页面路由；write_chapter 去写章，target 填故事卡 ref；
        start_worldbuild 请页面打开世界观聊天接着聊，target 可填站 id；dismiss 只关掉）。"""
        if not _first_ask(state["messages"], tool_call_id):
            return _ONE_CARD, []
        if type == "question" and not ctx.question_cards:
            return f"{_NOT_DONE}这个页面用不了问题卡：要问作者就直接用文字问，一次问一个", []
        try:
            payload = (
                _question_payload(card)
                if type == "question"
                else _confirm_payload(ctx, text, primary_label, secondary_label, primary_action or "", target)
            )
        except (InvalidInput, NotFound) as exc:
            return failed("没弹出卡", exc)
        answer = interrupt(payload)  # 恢复时从头重跑；上面只有校验
        said = answer_text(payload, answer)
        if ctx.think is None:
            return said, []
        get_stream_writer()(_event("thinking"))  # 工具做完前页面收不到结果事件，要另外告诉它在想
        thought, shown = ctx.think(state["messages"], said)
        return context.with_card_thought(said, thought) if thought else said, [shown]

    @tool(response_format=_RESPONSE)
    def start_write_chapter(card: str, idea: str = ""):
        """让作者去写某张故事卡的下一章：只请页面打开写章页，章由写章环节写，不在聊天里写。
        card 是故事卡的 ref（card:卡id）；idea 是作者对这一章的要求，没有就留空。"""
        try:
            _card_ref(ctx, card)
        except (InvalidInput, NotFound) as exc:
            return failed("去不了写章页", exc)
        if not planned_left(ctx.root, ctx.novel_id, card):
            return _NOT_DONE + NO_PLANNED_CHAPTERS, []
        return (
            "已请页面打开这张卡的写章页；打没打开你看不到，只说接下来在写章页写，不要说已经带到或已经开始写。",
            [_event("open_write", card_ref=card, idea=idea.strip())],
        )

    @tool(response_format=_RESPONSE)
    def start_worldbuild(step: str):
        """请页面打开世界观聊天，接着聊某一站的设定。step 是站 id。"""
        if step not in ctx.steps:
            return _NOT_DONE + _unknown_station(ctx, step), []
        return (
            "已请页面打开世界观聊天；打没打开你看不到，只说接下来在世界观页接着聊，不要说已经带到。",
            [_event("open_world", step=step, title=ctx.steps[step])],
        )

    @tool(response_format=_RESPONSE)
    def plan_card_chapters(opinion: str = ""):
        """让 AI 按卡纲给当前这张故事卡规划章表（每章的功能、章末情形，以及终点、人物状态变化）并存下。
        作者要求"重新规划""拆章""规划章节"时用它；只改卡纲文字不会改章表。卡上有写好或写到一半的章时会被拒绝，如实告诉作者。
        opinion：作者对这次规划提的意见，传作者的原话，原样传入，不要改写、不要自己扩写；作者没提意见就不传。"""
        try:
            done = ctx.plan_card(opinion)
        except (InvalidInput, NotFound) as exc:
            return failed("没规划成", exc)
        return (
            f"已规划：{done['summary']}。{START_WRITING_HINT}请把这句话转述给作者。",
            [_event("planned", chapters=done["chapters"])],
        )

    card_claim = threading.Lock()  # 同一条回复里并列的两次 create_card：先占住的那次做，建成了就不再放

    @tool(response_format=_RESPONSE)
    def create_card(state: Annotated[dict, InjectedState], outline: str, position: str = "", idea: str = ""):
        """新建一张故事卡并拆章（几十秒）。作者点头了这张卡要写什么才调；一次只建一张。建出来的是建议卡，作者点“采纳”才算数。
        outline：完整的卡纲 Markdown，第一行“# 标题”，必须有“## 核心”一节。position：开头、卷中部、卷末尾，拿不准留空。
        idea：作者对这张卡说的原话，原样传入，不要改写；没有就不传。"""
        if _card_made_this_turn(state["messages"]) or not card_claim.acquire(blocking=False):
            return _ONE_NEW_CARD, []
        made = None
        try:
            made = ctx.create_card(outline, position, idea)
        except NovelPlatformError as exc:  # 拆章是一次模型调用，它的错误也要如实告诉模型
            return failed("没建成（这张卡没有留下）", exc)
        finally:
            if made is None:
                card_claim.release()
        note = f"{made['note']}（把这些问题转述给作者）。" if made["note"] else ""
        data = {k: made[k] for k in ("card_id", "ref", "change_id", "title", "note")}
        return (
            f"已建成建议卡「{made['title']}」，拆了 {made['chapters']} 章。{note}"
            "告诉作者：卡还是建议状态，看一眼卡纲和章表，没问题点“采纳”，不满意点“拒绝”。页面跳没跳到新卡页你看不到。",
            [_event("card_created", volume=ctx.volume, **data)],
        )

    @tool(response_format=_RESPONSE)
    def propose_directions():
        """让 AI 给当前页面的对象提三个方向：整卷页给这一卷的卷纲提，故事卡页给当前这张还没有章的卡提。
        作者说"帮我想想这一卷怎么写""提几个方向""不知道写什么"时用它。它只提方向，不会改卷纲或卡；
        页面用三张方向卡给作者挑，作者点"选这个"之后 AI 才往下写，写好的结果还要作者点"采纳"才生效。"""
        try:
            ctx.directions()
        except (InvalidInput, NotFound) as exc:
            return failed("没提成", exc)
        return (
            "三个方向已经存下，页面应当用三张方向卡给作者挑（页面显示与否你看不到）；作者点“选这个”后才会往下规划。"
            "请告诉作者方向提好了、请他选；不要替他选，也不要说已经改了。",
            [_event("directions")],
        )

    @tool(response_format=_RESPONSE)
    def set_volume_notes(tone: str = "", line_refs: Optional[list[str]] = None, replace_tone: bool = False):
        """写这一卷的“基调”（卷纲页最上面那句大字），把已有的线记为这一卷涉及的线。只给要改的那一项。
        tone：一句话。这一卷已经有基调时，只有作者明确要你改它，才传 replace_tone=true。
        line_refs：线目录里的 ref（只能是已确认的线）；只会加上，不会去掉原来的。"""
        try:
            console = plan.read_volume_console(root, novel_id, ctx.outline_volume)
            confirmed = {
                refs.make_ref(refs.LINE, x["id"]): x for x in lines.list_lines(root, novel_id) if x["state"] == ""
            }
            unknown = [r for r in line_refs or [] if r not in confirmed]
            if unknown:
                raise InvalidInput(f"线目录里没有这些已确认的线：{'、'.join(unknown)}")
            fields, done, notes = {}, [], []
            tone = tone.strip()
            if tone and tone != console["tone"]:
                if console["tone"] and not replace_tone:
                    notes.append(f"基调没改：现在写的是「{console['tone']}」，作者要你改才能传 replace_tone=true")
                else:
                    fields["tone"] = tone
                    done.append(f"本卷基调「{tone}」")
            new = [
                confirmed[r] for r in dict.fromkeys(line_refs or []) if confirmed[r]["id"] not in console["line_ids"]
            ]
            if new:
                fields["line_ids"] = [*console["line_ids"], *(x["id"] for x in new)]
                done.append(f"本卷涉及的线加上{'、'.join(x['name'] for x in new)}")
            if fields:
                plan.set_volume_console(root, novel_id, ctx.outline_volume, fields)
        except (InvalidInput, NotFound) as exc:
            return failed("没改成", exc)
        what = "；".join(done)
        text = "。".join([f"已改：{what}" if done else "什么都没改", *notes])
        return text, [_event("book_changed", verb="已改", what=what)] if done else []

    def beat_fields(given, *, adding: bool) -> dict:
        """模型给的栏（英文键，line 是线目录里的 ref、close_seed 是伏笔编号）换成 storage.beats 认的字段。"""
        if not isinstance(given, dict):
            raise InvalidInput("fields 要是一组栏和值")
        unknown = sorted(set(given) - set(BEAT_KEYS))
        if unknown:
            raise InvalidInput(f"fields 里没有这些栏：{'、'.join(unknown)}；能写的是 {'、'.join(BEAT_KEYS)}")
        fields = {k: v for k, v in given.items() if k not in ("line", "close_seed")}
        if "line" in given:
            ref = given["line"] or ""
            confirmed = {
                refs.make_ref(refs.LINE, x["id"]): x["id"] for x in lines.list_lines(root, novel_id) if x["state"] == ""
            }
            if ref and ref not in confirmed:
                raise InvalidInput(f"线目录里没有这条已确认的线：{ref}")
            fields["line_id"] = confirmed[ref] if ref else None
            if adding and ref:
                fields.setdefault("kind", DEFAULT_KIND)
        elif adding:
            main = next((x for x in lines.list_lines(root, novel_id) if x["is_main"] and x["state"] == ""), None)
            if main is not None:
                fields["line_id"] = main["id"]
                fields.setdefault("kind", DEFAULT_KIND)
        if "close_seed" in given:
            code = given["close_seed"] or ""
            by_code = {x["code"]: x["id"] for x in seeds.unclosed_seeds(root, novel_id)}
            if code and code not in by_code:
                raise InvalidInput(f"没收的伏笔里没有编号 {code}")
            fields["close_seed_id"] = by_code[code] if code else None
        return fields

    def volume_label(volume: dict) -> str:
        return f"第 {volume['position']} 卷" + (f"「{volume['name']}」" if volume["name"] else "")

    def _pick_volume(number) -> dict:
        """volume 参数（第几卷，0＝不写）定成哪一卷，返回 plan.list_volumes 的一项。不写时取当前页面的卷；
        页面不在某一卷里时，书里只有一卷就取它，否则要模型写明。read_beats 和 edit_beats（没有节拍 id 时）共用。"""
        if isinstance(number, bool) or not isinstance(number, int) or number < 0:
            raise InvalidInput("volume 写第几卷（整数，第一卷是 1），不写就是当前页面这一卷")
        volumes = plan.list_volumes(root, novel_id)
        if not volumes:
            raise InvalidInput("这本书还没有卷：请作者先在总览新建第一卷")
        listing = "、".join(volume_label(v) for v in volumes)
        if number == 0:
            page = ctx.page_volume()
            if page:
                return next(v for v in volumes if v["id"] == page)
            if len(volumes) == 1:
                return volumes[0]
            raise InvalidInput(f"这个页面不在某一卷里，要写 volume（第几卷）。这本书有：{listing}")
        found = next((v for v in volumes if v["position"] == number), None)
        if found is None:
            raise InvalidInput(f"没有第 {number} 卷。这本书有：{listing}")
        return found

    def _volume_of_ops(ops: list[dict]) -> str | None:
        """ops 里出现的节拍 id（beat、不是 start/end 的 after）都在哪一卷，返回那一卷的 id；一个 id 都没有返回 None。
        id 找不到、落在两卷以上都抛 InvalidInput。不是字符串的留给 storage.beats.edit_volume 原有的校验报错。"""
        wanted = []
        for op in ops:
            beat, after = op.get("beat"), op.get("after")
            if isinstance(beat, str):
                wanted.append(beat)
            if isinstance(after, str) and after not in ("start", "end"):
                wanted.append(after)
        if not wanted:
            return None
        volume_of = {
            b["id"]: v["id"]
            for v in plan.list_volumes(root, novel_id)
            for b in beats.list_beats(root, novel_id, v["id"])
        }
        missing = next((x for x in wanted if x not in volume_of), None)
        if missing is not None:
            raise InvalidInput(f"没有这个节拍：{missing}；请原样复制节拍表里括号内的 id")
        found = list(dict.fromkeys(volume_of[x] for x in wanted))
        if len(found) > 1:
            position = {v["id"]: v["position"] for v in plan.list_volumes(root, novel_id)}
            where = "和".join(f"第 {position[v]} 卷" for v in found)
            raise InvalidInput(f"一次只能改一卷：这批节拍分在{where}，分开调")
        return found[0]

    @tool(response_format=_RESPONSE)
    def read_beats(volume: int = 0):
        """读某一卷的节拍表（主线节点就是挂在主线上的节拍）：已确认的节拍带编号和 id，标出卡已开写不能改的；再附没收的伏笔清单。
        要用 edit_beats 改节拍前先读它；卷纲页的材料里已经带着这一卷的节拍表，不用再读这一卷。
        volume 写第几卷（作者说"第一卷"就是 1），不写就是当前页面这一卷。"""
        try:
            chosen = _pick_volume(volume)
            listed = beats.list_beats(root, novel_id, chosen["id"])
            unclosed = seeds.unclosed_seeds(root, novel_id)
        except (InvalidInput, NotFound) as exc:
            return failed("读不了节拍表", exc)
        heading = f"## {volume_label(chosen)}的节拍表（只列作者已确认的；「第 N 个」就是节拍表页面上的编号，改的时候填括号里的 id）"
        text = context.beats_table_text(heading, [b for b in listed if b["state"] == ""], unclosed)
        waiting = sum(1 for b in listed if b["state"])
        if waiting:
            text += f"\n另有 {waiting} 个 AI 提的节拍还在等作者采纳，没列出，不能改"
        return text, []

    @tool(response_format=_RESPONSE)
    def edit_beats(ops: list[dict], summary: str, volume: int = 0):
        """直接改某一卷的节拍表（主线节点就是节拍）：删、改、挪、加，立刻存下，作者可以点「撤销」。
        改哪一卷由 beat、after 里的节拍 id 决定（一次只能改一卷）；只有整批都是加在最前或最后、没有任何节拍 id 时，
        才看 volume（第几卷，不写就是当前页面这一卷）。不在卷纲页时先用 read_beats 读那一卷，beat、after 填读到的括号内的 id。
        只能动那一卷已确认、所在卡没开写的节拍（节拍表里标了「卡已开写，不能改」的不能动）；新加、挪动的要排在开写的节拍后面。
        beat、after 填节拍表里括号内的 id。ops 按顺序执行，每条是下面一种：
        {"op": "edit", "beat": id, "fields": {...}}：只写要改的栏；
        {"op": "delete", "beat": id}；
        {"op": "move", "beat": id, "after": id 或 "start" 或 "end"}：挪到某个节拍后面，或最前面、最后面；
        {"op": "add", "after": id 或 "start" 或 "end", "fields": {...}}：加一个新节拍（直接算作者认了的），必须有 goal。
        fields 的栏：goal（目标）、conflict（冲突）、outcome（结果）、change（主角变化）、why（理由）、note（备注）、
        who（谁）、place（地点）、plant（埋下）、close_seed（回收伏笔的编号如 S3，空串＝不收）、
        line（线目录里的 ref，空串＝不挂线）、kind（伏笔/进展/收束，挂线时要有）。add 不写 line 就挂主线；add 挂了线没写 kind，种类默认进展。
        整批要么全做要么全不做，有一条不合格就什么都不改，按回话改好再调。summary 一句话说清改了什么，不写 id。"""
        try:
            if not isinstance(ops, list):
                raise InvalidInput("ops 要是一串改动")
            ready = []
            for op in ops:
                if not isinstance(op, dict):
                    raise InvalidInput("ops 里每条改动要是一组键和值")
                item = {k: v for k, v in op.items() if k != "fields"}
                if op.get("op") in ("edit", "add"):
                    item["fields"] = beat_fields(op.get("fields"), adding=op.get("op") == "add")
                ready.append(item)
            summary = summary.strip() or "改了这一卷的节拍表"
            target = _volume_of_ops(ready)
            if target is None:
                chosen = _pick_volume(volume)
            else:
                chosen = next(v for v in plan.list_volumes(root, novel_id) if v["id"] == target)
                if volume != 0 and volume != chosen["position"]:
                    raise InvalidInput(
                        f"这些节拍在第 {chosen['position']} 卷，volume 写的是第 {volume} 卷；节拍 id 以节拍表为准"
                    )
            if chosen["id"] != ctx.page_volume():
                summary = f"第 {chosen['position']} 卷，{summary}"
            done = beats.edit_volume(root, novel_id, chosen["id"], ready, summary)
        except (InvalidInput, NotFound) as exc:
            return failed("没改成", exc)
        notes = []
        for each in done["done"]:
            before, after = each["before"], each["after"]
            if each["op"] == "delete":
                notes.append(f"删了（改前）{context.chat_beat_lines([before])}")
            elif each["op"] == "edit":
                notes.append(f"改了：改前{context.chat_beat_lines([before])}\n→ 改后{context.chat_beat_lines([after])}")
            elif each["op"] == "move":
                notes.append(f"挪了：原来第 {before['position']} 个 → {context.chat_beat_lines([after])}")
            else:
                notes.append(f"加了{context.chat_beat_lines([after])}")
        table = context.chat_beat_lines([b for b in done["beats"] if b["state"] == ""])
        text = "\n".join(
            [
                f"已改：{summary}。作者可以在聊天里点「撤销」还原整批。",
                "每条改动：",
                *notes,
                "改后的节拍表（只列已确认的）：",
                table,
            ]
        )
        return text, [_event("beats_edited", change_id=done["change_id"], volume=chosen["id"], summary=summary)]

    @tool(response_format=_RESPONSE)
    def propose_beats(answers: str = ""):
        """让 AI 给当前这一卷提几个节拍（关键场景），存成待确认的，作者在整卷页的节拍表里逐个采纳或拒绝。
        作者要提节拍、排关键场景时用：先用 ask_user 问一两个问题（例：你设计这一卷的核心冲突是什么），拿到回答后再调它。
        answers：作者回答的原话，原样传入，不要改写；作者没回答就不传。"""
        try:
            done = ctx.propose_beats(answers)
        except (InvalidInput, NotFound) as exc:
            return failed("没提成", exc)
        return (
            f"已提出 {len(done['beats'])} 个待确认的节拍：它们在整卷页的节拍表里用淡金虚线标着，作者点“采纳”才算数。"
            "请告诉作者提了几个、让他去节拍表看；不要说已经加入了。",
            [_event("proposed", beats=len(done["beats"]))],
        )

    @tool(response_format=_RESPONSE)
    def propose_lines(summary: str, new_lines: list[dict] | None = None, attach: list[dict] | None = None):
        """给当前这张故事卡提线：作者说"这一章要引入某条线""这张卡要推进某条线"时用。线库里没有的新线放 new_lines
        （每条 {"name": 线名, "role": 这条线最终要到哪里，一句话}）：它们存成待确认的新线，并挂到这张卡（伏笔），
        作者在聊天卡或卡页控制台的"故事线"里点"采纳"才算数。线库里已有的线放 attach（每条 {"line": 线名或线目录里的 ref, "kind": 伏笔/进展/收束}）：
        直接挂到这张卡上（作者随时可摘），已经挂着的保留原来的 kind。重名（含待确认的）、attach 里没有这条线都会报错，改好再提；
        整个调用要么全做要么全不做。summary 一句话说清提了什么。线只在重新规划章表时才会被用上；不要说已经采纳。"""
        try:
            done = ctx.propose_lines(new_lines or [], attach or [])
        except (InvalidInput, NotFound) as exc:
            return failed("没提成", exc)
        notes = []
        if done["created"]:
            notes.append(f"新线（存成待作者确认的）：{'、'.join(done['created'])}，已挂到这张卡作伏笔")
        if done["attached"]:
            notes.append("已挂到这张卡：" + "、".join(f"{a['name']}（{a['kind']}）" for a in done["attached"]))
        if done["kept"]:
            notes.append(
                "这些线本来就挂在这张卡上，保留原来的动作："
                + "、".join(f"{a['name']}（{a['kind']}）" for a in done["kept"])
            )
        replan = (
            "线要重新规划章表才会用上它们；告诉作者，由他决定要不要重新规划，不要替他重新规划。"
            if done["replannable"]
            else "这张卡已有写好或写到一半的章，不能重新规划；线只记在卡上，告诉作者这点。"
        )
        return (
            "。".join(notes) + "。" + replan + "新线要作者点“采纳”才算数，不要说已经加入线库。",
            [_event("proposed", points=[*done["created"], *(a["name"] for a in done["attached"])])],
        )

    @tool(response_format=_RESPONSE)
    def read_line(line: str):
        """读一条线：它的作用（这条线最终要到哪里）和全部已确认的记录（伏笔、进展、收束，带原文）。line 是线目录里括号内的 ref（line:线id）。
        只能读已确认的线；作者问某条线的来龙去脉时才读，不要一上来全读。"""
        try:
            parsed = refs.parse_ref(line)
            if parsed.kind != refs.LINE:
                raise InvalidInput(f"需要线的 ref（line:线id）：{line!r}")
            if lines.read_line(root, novel_id, parsed.parts[0])["state"] != "":
                raise NotFound("找不到这条线")  # 待确认的线是 AI 自己提的，作者还没认
            return refs.read_ref(root, novel_id, line, categories), []
        except (InvalidInput, NotFound) as exc:
            return failed(f"读不了 {line}", exc)

    @tool(response_format=_RESPONSE)
    def read_person_sheet(person: str):
        """读一个人物的人物页：现在的各项状态（等级、身份、立场……，带旧值）、资源（带当前状态和每次变化）、相关的线。
        person 是人物目录里括号内的 ref（person:人物id）。待确认的资源和变化不给。"""
        try:
            parsed = refs.parse_ref(person)
            if parsed.kind != docs.PERSON:
                raise InvalidInput(f"需要人物的 ref（person:人物id）：{person!r}")
            name = docs.get_person(root, novel_id, parsed.parts[0])["name"]
            sheet = person_store.read_person_sheet(root, novel_id, parsed.parts[0])
        except (InvalidInput, NotFound) as exc:
            return failed(f"读不了 {person}", exc)
        return context.person_sheet_text(name, sheet), []

    @tool(response_format=_RESPONSE)
    def read_abilities():
        """读这本书的能力与规则：概述全文，加带 id 的整份结构（规则、力量体系、层、条目）。提议修改前先读它，patch 里的 id 照这里原样写。"""
        try:
            overview = ability_proposal.overview_doc(root, novel_id, categories)["text"]
            doc = abilities.with_ids(root, novel_id)
        except (InvalidInput, NotFound) as exc:
            return failed("读不了能力与规则", exc)
        return context.abilities_text(overview, doc), []

    @tool(response_format=_RESPONSE)
    def propose_abilities(summary: str, ops: list[dict] | None = None, overview: str | None = None):
        """对能力与规则提出修改，存成待确认修改：不会直接改，作者在聊天卡上点“采纳”才落库。summary 一句话说清想改什么。
        ops 是按顺序执行的操作：{"op":"add","parent":…,"kind":…,"data":{…}}、{"op":"set","id":…,"fields":{…}}、{"op":"remove","id":…}。
        overview 是新的概述全文（要改概述才给）。格式见系统提示词。新提议会盖掉还没处理的旧提议。
        力量体系里有名字的分支和等级各建一项（体系 → 途径各一项 → 每条途径的 children 里序列9 到序列1 各一项），
        不要用一个项加数字范围 range 代替；range 只给本来就没有名字的等级（如 Lv1～Lv69）。"""
        try:
            done = ability_proposal.propose(
                root, novel_id, summary, {"ops": ops or [], "overview": overview}, categories
            )
        except (InvalidInput, NotFound) as exc:
            return failed("没提成", exc)
        return (
            (
                "已存成待确认的建议，作者在“✦ AI 建议”卡或能力与规则页顶部点“采纳”才会改。"
                "请告诉作者你提了什么，等他决定；不要说已经改了。"
            ),
            [_event("proposed", points=done["points"])],
        )

    def readable_skills() -> list[library.Skill]:
        full, rest = chat_skills(ctx.skill_stage, ctx.skill_cells)
        return [*full, *rest]

    @tool(response_format=_RESPONSE)
    def list_skills():
        """列出能查的写作技巧的目录（名字和一句话说明），再用 read_skill 读要用的那条。"""
        found = readable_skills()
        if not found:
            return "技巧库里没有可查的条目", []
        return "\n".join(library.catalog_line(s) for s in found), []

    @tool(response_format=_RESPONSE)
    def read_skill(name: str):
        """读一条写作技巧的全文。name 是 list_skills 目录里的名字，原样写。读完用自己的话回答作者，不要原文照搬。"""
        found = next((s for s in readable_skills() if s.name == name), None)
        if found is None:
            return f"{_NOT_DONE}没有这条技巧：{name}；先用 list_skills 看目录", []
        return library.render([found]), [_event("skill_read", names=[found.name])]

    @tool(response_format=_RESPONSE)
    def set_book(title: str = "", genres: Optional[list[str]] = None):
        """改这本书的书名、题材标签，立刻存下。作者定了才调。title 不改就留空；genres 是题材名单里的词（整份替换原来的），不改就不传。"""
        # 先把输入都整理、校验完再写：写到一半失败，前面那一项已经改了
        kept, dropped = novels.keep_genres(genres) if genres else ([], [])
        notes = (
            [f"这些题材没用上（不在题材名单里，或超过 {novels.MAX_GENRES} 个）：{'、'.join(dropped)}"]
            if dropped
            else []
        )
        done = []
        try:
            if title.strip():
                novels.rename(root, novel_id, title)
                done.append(f"书名《{title.strip()}》")
            if kept:
                novels.set_genres(root, novel_id, kept)
                done.append(f"题材 {'、'.join(kept)}")
        except (InvalidInput, NotFound) as exc:
            if not done:
                return failed("没改成", exc)
            what = "；".join(done)
            return partly(f"已改{what}", exc), [_event("book_changed", verb="已改", what=what)]
        what = "；".join(done)
        text = "。".join([f"已改：{what}" if done else "什么都没改", *notes])
        return text, [_event("book_changed", verb="已改", what=what)] if done else []

    @tool(response_format=_RESPONSE)
    def propose_holdings(resources: Optional[list[dict]] = None, states: Optional[list[dict]] = None):
        """把主角（或别的人物）金手指带来的资源、等级状态存成待确认的，作者在人物页采纳才算数。人物要先建好。
        resources 每条 {"人物": 人名, "名称": 资源名, "说明": 一句话}；states 每条 {"人物": 人名, "项": 例如"等级", "值": 现在的值}。"""
        try:
            stored, skipped = person_store.propose_holdings(root, novel_id, categories, resources or [], states or [])
        except (InvalidInput, NotFound) as exc:
            return failed("没提成", exc)
        notes = []
        if stored:
            notes.append(f"已存成待确认的：{'、'.join(stored)}；作者在人物页采纳才算数，不要说已经加上了")
        if skipped:
            notes.append(f"这几条没存：{'；'.join(skipped)}。人物还没建的，先起草建好再提")
        return "。".join(notes) or "没给任何资源或状态", [_event("proposed", points=stored)] if stored else []

    tools = [
        read_content,
        read_line,
        read_person_sheet,
        edit_content,
        create_node,
        ask_user,
        start_write_chapter,
        start_worldbuild,
        draft_content,
        save_draft,
        create_card,
        plan_card_chapters,
        propose_lines,
        read_abilities,
        propose_abilities,
        set_book,
        propose_holdings,
        propose_directions,
        propose_beats,
        set_volume_notes,
        read_beats,
        edit_beats,
        list_skills,
        read_skill,
    ]
    places = {name: place for name, _, place in _RESTRICTED}
    unusable = unusable_here(ctx)
    for each in tools:
        if each.name in places:  # 说明末尾这句不随页面变
            each.description = f"{each.description}\n{_only_in(places[each.name])}。"
        if each.name in unusable:
            each.func = _refusing(each.func, each.name, places[each.name])
        each.func = _stoppable(each.func, ctx.may_act)
    return tools
