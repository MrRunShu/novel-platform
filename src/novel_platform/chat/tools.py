"""聊天 agent 的工具。每个工具都返回 (给模型看的文本, UI 事件列表)：事件放在 ToolMessage.artifact 里，
聊天流和刷新页面后的历史都从那里读，不另开一条通道。

参数错误（ref 不合法、对象不存在、内容不合格）一律变成中文文本回给模型让它自己改，不抛异常。
answer_pending_question 只在作者面前停着一张补完流程的问题卡时才有（建工具表时定）：它走 reply_flow，和点卡上的“我来填”同一条路，
流程的下一步结果作为 flow 事件交给页面。
ask_user 用 interrupt() 暂停：恢复时这个工具从头再跑，所以 interrupt 之前只做校验，不产生副作用。
同一轮里和它并列的其它工具（比如 edit_content）是各自独立的任务，已经完成的不会在恢复时重跑（langgraph v2）。
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal, Optional

from langchain_core.tools import BaseTool, tool
from langgraph.types import interrupt

from novel_platform import templates
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.flow import discussion
from novel_platform.flow.next_step import ACTIONS, NO_PLANNED_CHAPTERS, planned_left
from novel_platform.llm.parsing import Card
from novel_platform.storage import changes, docs, ids, plan, refs
from novel_platform.storage.files import file_lock

_RESPONSE = "content_and_artifact"
_MUST_EXIST = ("card", "chapter")  # 这两种 write_ref 会凭空新建；新建要走 create_node 或写章
_DEFAULT_SECONDARY = "先看看"  # 和 next_step 的确认卡一致


@dataclass(frozen=True)
class ChatToolContext:
    root: Path
    novel_id: str
    categories: dict[str, str]
    step_ids: frozenset[str]  # 世界观补完的站 id（指导文件里的）
    question: Optional[dict] = (
        None  # 建工具表时这个对话停着的问题卡（流程的暂停内容）；没有就不给 answer_pending_question
    )
    pending_question: Callable[[], Optional[dict]] = lambda: None  # 此刻停着的问题卡
    reply_flow: Callable[[dict], dict] = lambda reply: {}  # 向流程提交回复，返回流程的下一步


def _event(name: str, /, **data) -> dict:  # name 仅限位置参数：事件数据里自己有 name 字段
    return {"event": name, "data": data}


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
    if action == "start_worldbuild" and target and target not in ctx.step_ids:
        raise InvalidInput(f"不认识的补完站：{target!r}；可用：{', '.join(sorted(ctx.step_ids))}")
    primary = {"label": primary_label.strip(), "action": action, **({"target": target} if target else {})}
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


def _answer_text(payload: dict, answer) -> str:
    """作者对卡的回答（question：{'answers': …} 或 {'skip': True}；confirm：'primary' / 'secondary'），整理成给模型看的一段话。"""
    if payload["type"] == "question":
        records = discussion.records(payload["card"], answer.get("answers", {}), 0)
        lines = [f"- {r['question']}：{r['answer']}" for r in records]
        if not lines:
            return "作者跳过了这张问题卡，没有回答。"
        return "作者的回答：\n" + "\n".join(lines)
    chosen = payload["primary"] if answer == "primary" else payload["secondary"]
    note = "页面会执行这个按钮的动作，你不用再做一遍。" if answer == "primary" else ""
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
        return f"已交给补完流程，但流程出错暂停了（{result.get('message', '')}）；页面上有提示，让作者在页面上处理。"
    if result.get("pending"):
        return "已把作者的回答交给补完流程；下一张问题卡已经显示给作者，不要复述问题。"
    return "已把作者的回答交给补完流程，这一轮补完已经完成；结果由系统告诉作者，不要复述。"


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
            if kind == "doc" and not new_text.strip():
                raise InvalidInput("设定不能被聊天改成空文本；要改请给出完整的新全文")
            summary = summary.strip() or f"修改了 {ref}"
            with file_lock:  # 人物名检查和写入之间不能插进别的写入，否则检查就白做了
                if kind == "faction":
                    _check_same_people(root, novel_id, refs.parse_ref(ref).parts[0], new_text)
                change_id = changes.apply_write(root, novel_id, ref, new_text, "ai", categories, summary=summary)
        except (InvalidInput, NotFound) as exc:
            return failed(f"没改成 {ref}", exc)
        return f"已改：{summary}", [_event("changed", change_id=change_id, ref=ref, summary=summary)]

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
        type: Literal["question", "confirm"],
        card: Optional[Card] = None,
        text: str = "",
        primary_label: str = "",
        secondary_label: str = "",
        primary_action: Optional[Literal[ACTIONS]] = None,
        target: str = "",
    ):
        """向作者弹一张卡，作者点完才继续；不要和别的工具在同一轮里一起调。
        type=question：弹小问题卡，给 card（questions，每题带选项）。
        type=confirm：弹确认卡，给 text（一段话）、primary_label（主按钮）、可选 secondary_label（次按钮，默认“先看看”）、
        primary_action（goto 跳页面，target 填页面路由；write_chapter 去写章，target 填故事卡 ref；
        start_worldbuild 去补世界观，target 可填站 id；dismiss 只关掉）。"""
        try:
            payload = (
                _question_payload(card)
                if type == "question"
                else _confirm_payload(ctx, text, primary_label, secondary_label, primary_action or "", target)
            )
        except (InvalidInput, NotFound) as exc:
            return failed("没弹出卡", exc)
        answer = interrupt(payload)  # 恢复时从头重跑；上面只有校验
        return _answer_text(payload, answer), []

    @tool(response_format=_RESPONSE)
    def start_write_chapter(card: str, idea: str = ""):
        """让作者去写某张故事卡的下一章：只把作者带到写章页，章由写章环节写，不在聊天里写。
        card 是故事卡的 ref（card:卡id）；idea 是作者对这一章的要求，没有就留空。"""
        try:
            _card_ref(ctx, card)
        except (InvalidInput, NotFound) as exc:
            return failed("去不了写章页", exc)
        if not planned_left(ctx.root, ctx.novel_id, card):
            return NO_PLANNED_CHAPTERS, []
        return "已带作者去写章页。", [_event("open_write", card_ref=card, idea=idea.strip())]

    @tool(response_format=_RESPONSE)
    def start_worldbuild(step: str):
        """让作者去补世界观的某一站：只把作者带过去，由补完流程向作者提问。step 是站 id。"""
        if step not in ctx.step_ids:
            return f"不认识的补完站：{step!r}；可用：{', '.join(sorted(ctx.step_ids))}", []
        return "已带作者去补世界观。", [_event("open_world", step=step)]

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

    tools = [read_content, edit_content, create_node, ask_user, start_write_chapter, start_worldbuild]
    return [*tools, answer_pending_question] if ctx.question is not None else tools
