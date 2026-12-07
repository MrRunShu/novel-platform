"""聊天 agent 的工具。每个工具都返回 (给模型看的文本, UI 事件列表)：事件放在 ToolMessage.artifact 里，
聊天流和刷新页面后的历史都从那里读，不另开一条通道。

参数错误（ref 不合法、对象不存在、内容不合格）一律变成中文文本回给模型让它自己改，不抛异常。
answer_pending_question 只在作者面前停着一张补完流程的问题卡时才有（建工具表时定）：它走 reply_flow，和点卡上的“我来填”同一条路，
流程的下一步结果作为 flow 事件交给页面。
create_card 只在新故事卡页有：一轮（作者的一句话以内）最多建成一张。
作者点了停止之后，任何工具都不再做事（build_tools 末尾统一包一层）。
返回给模型的话不断言页面上发生了什么：工具只存数据、发事件，页面显示与否这里看不到。
ask_user 用 interrupt() 暂停：恢复时这个工具从头再跑，所以 interrupt 之前只做校验，不产生副作用。
同一轮里和它并列的其它工具（比如 edit_content）是各自独立的任务，已经完成的不会在恢复时重跑（langgraph v2）。
"""

import json
import re
import threading
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from typing import Annotated, Callable, Literal, Optional

from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import BaseTool, InjectedToolCallId, tool
from langgraph.prebuilt import InjectedState
from langgraph.types import interrupt

from novel_platform import templates
from novel_platform.errors import InvalidInput, NotFound, NovelPlatformError
from novel_platform.flow import discussion
from novel_platform.flow.next_step import ACTIONS, NO_PLANNED_CHAPTERS, next_step, planned_left
from novel_platform.llm.parsing import Card
from novel_platform.llm import context
from novel_platform.planning.outline_beats import place_beats_for_new_scenes
from novel_platform.skills import library
from novel_platform.storage import abilities, ability_proposal, changes, docs, ids, lines, novels, plan, refs
from novel_platform.storage import resources as person_store  # propose_holdings 的参数就叫 resources
from novel_platform.storage import state as progress  # ask_user 的参数就叫 state
from novel_platform.storage.files import file_lock

_RESPONSE = "content_and_artifact"
_MUST_EXIST = ("card", "chapter")  # 这两种 write_ref 会凭空新建；新建要走 create_node 或写章
_STOPPED = "作者点了停止，这一步没有执行。"
_ONE_NEW_CARD = "没建：这一轮已经建过（或正在建）一张卡，一次只建一张。"
_ONE_CARD = "没弹出卡：一次只能弹一张卡。等作者答完前一张，再决定还要不要问。"
START_WRITING_HINT = (
    "下一步：章表已经存进这张卡，页面上应当有一张建议卡列着每章一行和终点（页面显示与否你看不到）；"
    "让作者看一眼，没问题就点建议卡上的“采纳”，不满意可以点“拒绝”（拒绝会还原成规划前的样子）。"
    "想细改章表时才需要进聚焦模式（卡纲右上角），这只是可选项。"
)
_DEFAULT_SECONDARY = "先看看"  # 和 next_step 的确认卡一致


@dataclass(frozen=True)
class ChatToolContext:
    root: Path
    novel_id: str
    categories: dict[str, str]
    steps: dict[str, str]  # 世界观的各站 {站 id: 站名}（指导文件里的顺序）
    volume: str = ""  # 新故事卡页要建卡的那一卷（和 create_card 一起给）
    question: Optional[dict] = (
        None  # 建工具表时这个对话停着的问题卡（流程的暂停内容）；没有就不给 answer_pending_question
    )
    pending_question: Callable[[], Optional[dict]] = lambda: None  # 此刻停着的问题卡
    reply_flow: Callable[[dict], dict] = lambda reply: {}  # 向流程提交回复，返回流程的下一步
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
    skill_cells: tuple[str, ...] = ()  # 这个对话能按需查的技巧格子；空就没有 list_skills、read_skill
    opening: bool = False  # 开书中：多 finish_station，没有 start_worldbuild
    may_act: Callable[[], bool] = lambda: True  # 每个工具执行前问一句：作者点了停止就返回 False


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
    if action == "start_worldbuild" and ctx.opening:
        raise InvalidInput("现在就在世界观页开书，直接接着聊，不用这个动作")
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
            "请把现有全部人物小节原样带上（只改要改的内容）；只想改某个人用 person:<id>；新增人物用 create_node"
        )


def answer_text(payload: dict, answer) -> str:
    """作者对卡的回答（question：{'answers': …} 或 {'skip': True}；confirm：'primary' / 'secondary'），整理成给模型看的一段话。"""
    if payload["type"] == "question":
        records = discussion.records(payload["card"], answer.get("answers", {}), 0)
        lines = [f"- {r['question']}：{r['answer']}" for r in records]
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


def _answer_items(question_card: dict, answer: str, answers: Optional[dict[str, str]]) -> dict:
    """把模型给的答案变成流程回复里的 {题 id: {choices, text}}。answer 只对单题卡有意义；多题卡必须用 answers 点名。"""
    questions = {q["id"]: q for q in question_card["questions"]}
    given = dict(answers or {})
    if answer.strip():
        if len(questions) != 1 or given:
            raise InvalidInput(
                "这张卡有多道题（或已给了 answers），answer 对应不到具体的题：请把答案按题目 id 放进 answers"
            )
        given = {next(iter(questions)): answer}
    if not any(text.strip() for text in given.values()):
        raise InvalidInput("没有给出任何答案：answer 或 answers 至少给一个，且不能是空的")
    unknown = [qid for qid in given if qid not in questions]
    if unknown:
        raise InvalidInput(f"卡片里没有这些题目 id：{'、'.join(unknown)}；可用：{'、'.join(questions)}")
    items = {}
    for qid, text in given.items():
        if not text.strip():
            raise InvalidInput(f"题目 {qid} 的答案是空的")
        question = questions[qid]
        labels = {o["label"] for o in question["options"]}
        parts = [p.strip() for p in re.split("[、,，]", text) if p.strip()] if question["multi"] else [text.strip()]
        # 恰好是选项就按选择记，否则当作作者自己写的话
        items[qid] = (
            {"choices": parts, "text": ""} if parts and set(parts) <= labels else {"choices": [], "text": text.strip()}
        )
    return items


def _flow_outcome(result: dict) -> str:
    """流程回复之后的下一步，说给模型听：页面会把它展示给作者，模型不用复述。"""
    if result.get("pending") and result.get("kind") == "error":
        return f"已交给补完流程，但流程出错暂停了（{result.get('message', '')}）；让作者在页面上处理。"
    if result.get("pending"):
        return "已把作者的回答交给补完流程，只是记下了回答，设定还没有写进库；流程还停在下一张问题卡上。不要复述问题，不要说已经写入，也不要断言卡已经弹出。"
    return "已把作者的回答交给补完流程，这一轮补完已经完成；不要复述结果。"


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
        return f"{what}：{reason}", []

    @tool(response_format=_RESPONSE)
    def read_content(ref: str):
        """读一份内容的全文。ref：doc:设定id、faction:派系id、person:人物id、outline:卷id、card:卡id、chapter:章id。"""
        try:
            return refs.read_ref(root, novel_id, ref, categories), []
        except (InvalidInput, NotFound) as exc:
            return failed(f"读不了 {ref}", exc)

    @tool(response_format=_RESPONSE)
    def edit_content(ref: str, new_text: str, summary: str):
        """改一份已有的内容（设定、卷纲、故事卡、章、人物）并立刻存下，作者可撤销。new_text 是改完后的完整全文；
        summary 一句话说清改了什么。没写完的章不能改，要接着写用 start_write_chapter。"""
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
        建大类时 name 是类别名，并同时用 first_doc_name、first_doc_text 给出第一份设定。"""
        first_doc = {"name": first_doc_name, "text": first_doc_text} if first_doc_name.strip() else None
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
        try:
            payload = (
                _question_payload(card)
                if type == "question"
                else _confirm_payload(ctx, text, primary_label, secondary_label, primary_action or "", target)
            )
        except (InvalidInput, NotFound) as exc:
            return failed("没弹出卡", exc)
        answer = interrupt(payload)  # 恢复时从头重跑；上面只有校验
        return answer_text(payload, answer), []

    @tool(response_format=_RESPONSE)
    def start_write_chapter(card: str, idea: str = ""):
        """让作者去写某张故事卡的下一章：只请页面打开写章页，章由写章环节写，不在聊天里写。
        card 是故事卡的 ref（card:卡id）；idea 是作者对这一章的要求，没有就留空。"""
        try:
            _card_ref(ctx, card)
        except (InvalidInput, NotFound) as exc:
            return failed("去不了写章页", exc)
        if not planned_left(ctx.root, ctx.novel_id, card):
            return NO_PLANNED_CHAPTERS, []
        return (
            "已请页面打开这张卡的写章页；打没打开你看不到，只说接下来在写章页写，不要说已经带到或已经开始写。",
            [_event("open_write", card_ref=card, idea=idea.strip())],
        )

    @tool(response_format=_RESPONSE)
    def start_worldbuild(step: str):
        """请页面打开世界观聊天，接着聊某一站的设定。step 是站 id。"""
        if step not in ctx.steps:
            return _unknown_station(ctx, step), []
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
        body = json.dumps(doc, ensure_ascii=False, indent=1)
        return "概述：\n" + (overview or "（还没写）") + "\n\n结构：\n" + body, []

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

    @tool(response_format=_RESPONSE)
    def list_skills():
        """列出能查的写作技巧的目录（名字和一句话说明）。作者问写网文的方法、习惯、资料怎么查时，先看目录，再用 read_skill 读要用的那条。"""
        found = library.readable(ctx.skill_cells)
        if not found:
            return "技巧库里没有可查的条目", []
        return "\n".join(library.catalog_line(s) for s in found), []

    @tool(response_format=_RESPONSE)
    def read_skill(name: str):
        """读一条写作技巧的全文。name 是 list_skills 目录里的名字，原样写。读完用自己的话回答作者，不要原文照搬。"""
        found = next((s for s in library.readable(ctx.skill_cells) if s.name == name), None)
        if found is None:
            return f"没有这条技巧：{name}；先用 list_skills 看目录", []
        return library.render([found]), [_event("skill_read", names=[found.name])]

    @tool(response_format=_RESPONSE)
    def set_book(title: str = "", genres: Optional[list[str]] = None):
        """改这本书的书名、题材标签，立刻存下。作者定了才调。title 不改就留空；genres 是题材名单里的词（整份替换原来的），不改就不传。"""
        done, notes = [], []
        try:
            if title.strip():
                novels.rename(root, novel_id, title)
                done.append(f"书名《{title.strip()}》")
            if genres:
                kept, dropped = novels.keep_genres(genres)
                if kept:
                    novels.set_genres(root, novel_id, kept)
                    done.append(f"题材 {'、'.join(kept)}")
                if dropped:
                    notes.append(
                        f"这些题材没用上（不在题材名单里，或超过 {novels.MAX_GENRES} 个）：{'、'.join(dropped)}"
                    )
        except (InvalidInput, NotFound) as exc:
            return failed("没改成", exc)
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
            notes.append(f"这几条没存：{'；'.join(skipped)}。人物还没建的，先用 create_node 建好再提")
        return "。".join(notes) or "没给任何资源或状态", [_event("proposed", points=stored)] if stored else []

    @tool(response_format=_RESPONSE)
    def finish_station(step_ids: list[str]):
        """记下哪几站已经聊完：这一站的内容写进库之后，或作者说这一站不聊了、以后再说时调用。step_ids 是站 id。"""
        unknown = [s for s in step_ids if s not in ctx.steps]
        if unknown or not step_ids:
            return _unknown_station(ctx, unknown[0] if unknown else ""), []
        try:
            before = set(progress.world_done(root, novel_id))
            new = [s for s in dict.fromkeys(step_ids) if s not in before]
            for step in new:
                progress.mark_world_done(root, novel_id, step)
            left = [title for step, title in ctx.steps.items() if step not in before and step not in new]
            if left:
                text = f"记下了。还没记的站：{'、'.join(left)}"
            else:
                card = next_step(root, novel_id, [], categories, event="world_done")
                primary = card["primary"]
                text = (
                    "各站都记完了。用 ask_user 弹一张确认卡问作者要不要进整卷："
                    f"type=confirm，text={card['text']}，primary_label={primary['label']}，"
                    f"secondary_label={card['secondary']['label']}，primary_action={primary['action']}，"
                    f"target={primary['target']}"
                )
        except (InvalidInput, NotFound) as exc:
            return failed("没记成", exc)
        what = "、".join(ctx.steps[s] for s in new)
        return text, [_event("book_changed", verb="聊完了", what=what)] if new else []

    answered = []  # 这一轮已经替作者答过：流程已往下走，再答一次会答到下一张卡上

    @tool(response_format=_RESPONSE)
    def answer_pending_question(answer: str = "", answers: Optional[dict[str, str]] = None):
        """作者这句话明显是在回答当前待答问题卡上的问题时调用，等于作者在卡上点了“我来填”：流程往下走，
        下一张卡或结果由系统给作者。answer 是作者的原话或按他的意思整理的答案（卡只有一道题时用）；
        卡上有多道题时用 answers（题目 id 对应答案），只写作者说到的题。两者至少给一个。"""
        if answered:
            return "这一轮已经替作者回答过了，不要再调用", []
        current = ctx.pending_question()
        if current is None:
            return "没答成：现在没有待答的问题卡", []
        if (current["task"], current["round"]) != (ctx.question["task"], ctx.question["round"]):
            return "没答成：问题卡已经换了一张，这句话不是回答新的卡；请照常回复作者", []
        try:
            items = _answer_items(current["card"], answer, answers)
            missing = [
                q["question"]
                for q in current["card"]["questions"]
                if q["id"] in current.get("required", []) and q["id"] not in items
            ]
            if missing:
                raise InvalidInput(f"必答的题还没回答：{'；'.join(missing)}。请先问作者，不要替他编")
            result = ctx.reply_flow({"action": "answer", "answers": items})
        except (InvalidInput, NotFound) as exc:
            return failed("没答成", exc)
        answered.append(True)
        return _flow_outcome(result), [_event("flow", result=result)]

    tools = [
        read_content,
        read_line,
        read_person_sheet,
        edit_content,
        create_node,
        ask_user,
        start_write_chapter,
    ]
    tools += [finish_station] if ctx.opening else [start_worldbuild]
    if ctx.create_card is not None:
        tools.append(create_card)
    if ctx.plan_card is not None:
        tools.append(plan_card_chapters)
    if ctx.propose_lines is not None:
        tools.append(propose_lines)
    if ctx.abilities:
        tools += [read_abilities, propose_abilities, set_book, propose_holdings]  # 世界观页的东西，开书完了也要能改
    if ctx.directions is not None:
        tools.append(propose_directions)
    if ctx.propose_beats is not None:
        tools.append(propose_beats)
    if ctx.skill_cells:
        tools += [list_skills, read_skill]
    if ctx.question is not None:
        tools.append(answer_pending_question)
    for each in tools:
        each.func = _stoppable(each.func, ctx.may_act)
    return tools
