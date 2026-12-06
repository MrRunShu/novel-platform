"""聊天 agent：和作者在"和 AI 聊"里对话，能读改内容、新建节点、弹卡问作者、把作者带去写章或补世界观。

一本书有多个对话（chat_sessions 表存名字等元数据），每个对话的消息存在这本书的 chat.db 检查点里
（thread id = <小说>:chat:<对话id>），重启还在。对话（session）和页面范围（page_scope：这一次发话时作者在
world / volume:<卷id> / card:<卡id>）是两回事：页面范围随每条消息带来，决定这一轮给模型哪些工具和上下文；
对话只决定接着哪段记忆。agent 每次发送时现建（模型和工具随小说、当前模型选择变），记忆靠 thread id 接上。
聊天内容不进写作输入：写章和流程的输入是 context 里的纯函数从文件拼的，从不读这里的消息。

事件 {'event': 名, 'data': {...}}：
  token {text}；working {tool}（模型刚开始产出某个工具调用，只带工具名，每个调用一次，在工具结果事件之前）；changed {change_id, ref, summary}；node_created {ref, id, name, change_id, kind, category?}；
  directions {}（聊天给这一卷的卷纲／这张卡提了三个方向：页面只需刷新建议卡，不画"已改"行）；proposed {points}（聊天提出了待确认的东西——能力与规则的修改、卡上的新线：页面只需刷新建议卡，不画“已改”行）；planned {chapters}（聊天给这张卡规划了章表：页面只需刷新，不画"已改"行，刷新页面后不重放）；open_write {card_ref, idea}；open_world {step}；flow {result}（聊天替作者答了补完流程的问题卡，result 是流程的下一步，同 flows 接口的回复）；card {type, ..., source: 'chat'}（等作者回答，随后是 done）；
  skill_read {names}（聊天查过技巧：历史里只显示一行小字，不含技巧原文）；
  done {pending}；error {message}（出错就以它结束，没有 done）。
"""

import logging
import threading
import warnings
import weakref
from contextlib import contextmanager
from typing import TYPE_CHECKING, Iterator, Optional

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, ToolMessage, trim_messages
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.prebuilt import create_react_agent
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, ValidationError

from novel_platform.chat.scope import parse_chat_scope
from novel_platform.chat.tools import ChatToolContext, build_tools
from novel_platform.errors import InvalidInput, NovelPlatformError
from novel_platform.flow import discussion
from novel_platform.flow.world_replies import AnswerItem
from novel_platform.llm import context
from novel_platform.llm.client import ask, call_failed, load_prompt
from novel_platform.llm.parsing import describe_errors, parse_title
from novel_platform.llm.usage import block_tag
from novel_platform.storage import cardplan, chat_sessions, docs, lines, novels, plan, refs

if TYPE_CHECKING:
    from novel_platform.service import Service

CHAT_WINDOW = 12  # 每次只把最近这么多条消息交给模型
HISTORY_LIMIT = 50  # history 最多返回这么多条
_BLOCK = "聊天"
_INTERRUPT = "__interrupt__"  # langgraph 的暂停在 updates 流和检查点里用的键
_HISTORY_EVENTS = ("changed", "node_created", "skill_read")  # 刷新页面后还要看到的事件；open_* 是一次性的跳转，不重放
_STREAM_MODES = ["messages", "updates"]
_INTERRUPTED = "（这一步被中断了）"
_LIST_MAX = 40  # 摘要里最多列这么多项
CHAT_DB = "chat.db"  # 聊天的检查点库，和流程的 checkpoints.db 分开
SKILL_CELLS = ("10_资料库", "11_作者相关")  # 每个对话都能查的技巧格子
DEDUCE_SKILL_CELLS = ("09_推演与节拍表", *SKILL_CELLS)  # 推演对话多一格
_SKILL_TOOLS = ("read_skill", "list_skills")
_TITLE_SOURCE_MAX = 500  # 起名只看第一句话的前这么多字

_log = logging.getLogger(__name__)


class _QuestionReply(BaseModel):
    """作者对问题卡的回复：{answers: {题 id: {choices, text}}} 或 {skip: true}。"""

    model_config = ConfigDict(extra="forbid")
    answers: dict[str, AnswerItem] = {}
    skip: bool = False


def _skills_forgotten(message):
    """早先轮次查技巧的工具结果换成一句占位：技巧原文很长，用完就不该一直占着上下文。
    用 model_copy 生成新消息，不改检查点里的那一份。"""
    if not isinstance(message, ToolMessage) or message.name not in _SKILL_TOOLS:
        return message
    if message.name == "list_skills":
        return message.model_copy(update={"content": "（看过技巧目录，原文已省略）"})
    names = [n for e in message.artifact or [] if e["event"] == "skill_read" for n in e["data"]["names"]]
    if not names:  # 没查到：结果本来就只有一句话
        return message
    return message.model_copy(update={"content": f"（查过技巧「{'、'.join(names)}」，原文已省略，需要时再查）"})


def _window(state: dict) -> dict:
    """pre_model_hook：只改交给模型的那份，不动记忆里的完整消息。
    本轮（最后一条 human 起）的消息整段保留，不管多长：裁掉它们，模型就看不到作者这一轮的话；
    窗口剩下的名额补历史，历史从 human 消息开始，免得截断在工具调用中间。"""
    messages = state["messages"]
    start = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], HumanMessage)), 0)
    budget = CHAT_WINDOW - (len(messages) - start)
    history = [_skills_forgotten(m) for m in messages[:start]]
    if budget > 0 and history:
        history = trim_messages(history, strategy="last", token_counter=len, max_tokens=budget, start_on="human")
    else:
        history = []
    return {"llm_input_messages": [*history, *messages[start:]]}


def _event(name: str, **data) -> dict:
    return {"event": name, "data": data}


def _tool_events(update: dict) -> Iterator[dict]:
    """一次 updates 里工具产生的事件。恢复暂停时 langgraph 会把同一轮已完成的工具结果再回放一遍（标记 cached），
    那些事件前一段流里已经发过，跳过。"""
    if update.get("__metadata__", {}).get("cached"):
        return
    for message in (update.get("tools") or {}).get("messages", []):
        if isinstance(message, ToolMessage):
            yield from message.artifact or []


def _check_reply(payload: dict, answer: object) -> object:
    """校验对当前卡的回复，返回送给 interrupt 的恢复值。"""
    if payload["type"] == "confirm":
        if answer not in ("primary", "secondary"):
            raise InvalidInput("确认卡只能回复 primary 或 secondary")
        return answer
    try:
        reply = _QuestionReply.model_validate(answer)
    except ValidationError as exc:
        raise InvalidInput(f"回复不合格：{describe_errors(exc)}") from exc
    if reply.skip:
        return {"skip": True}
    discussion.check_answers(reply.answers, payload["card"])
    return {"answers": {qid: item.model_dump() for qid, item in reply.answers.items()}}


def _chapter_line(c: dict) -> str:
    """卡页上下文里的一章。待写章没有内容可读，只给计划（功能、章末情形）。"""
    if c["status"] == plan.PLANNED:
        return f"- 第 {c['position']} 章（待写，还没有内容）功能：{c['task'] or '（没填）'}；章末情形：{c['end_state'] or '（没填）'}"
    partial = "（未写完）" if c["status"] == plan.PARTIAL else ""
    return f"- 第 {c['position']} 章 {c['title']}（{refs.chapter_ref(c['id'])}）{partial}"


def _parse_quote(quote: object) -> Optional[tuple[str, str]]:
    if quote is None:
        return None
    if not isinstance(quote, dict) or not isinstance(quote.get("text"), str) or not quote["text"].strip():
        raise InvalidInput("quote 要有 ref 和非空的 text")
    refs.parse_ref(quote.get("ref"))
    return quote["ref"], quote["text"]


class _Claim:
    """一次占位。释放按它本身认人：旧流结束后才被回收时，不能把后来者的占位放掉。"""

    def __init__(self) -> None:
        self.finalizer: Optional[weakref.finalize] = None


def _pending_card(found) -> Optional[dict]:
    """检查点里停着的 ask_user 卡片内容；没有返回 None。"""
    for _, channel, value in found.pending_writes if found else []:
        if channel == _INTERRUPT:
            return value[0].value
    return None


def _unanswered(messages: list) -> list[dict]:
    """最后一条带工具调用的 AI 消息里还没有 ToolMessage 回应的调用。只看最后一条：补过之后更早的都是齐的。"""
    last = next((i for i in range(len(messages) - 1, -1, -1) if getattr(messages[i], "tool_calls", None)), None)
    if last is None:
        return []
    answered = {m.tool_call_id for m in messages[last + 1 :] if isinstance(m, ToolMessage)}
    return [call for call in messages[last].tool_calls if call["id"] not in answered]


class ChatManager:
    def __init__(self, service: "Service") -> None:
        self._service = service
        self._lock = threading.Lock()
        self._busy: dict[str, _Claim] = {}  # 正在发送或恢复的 thread id -> 占位

    # ---- 对话和页面范围 ----

    def _check_session(self, novel_id: str, session_id: str) -> dict:
        """对话必须存在（小说不存在、对话不存在都报 NotFound）。"""
        return chat_sessions.get(self._service.root, novel_id, session_id)

    def _check_page_scope(self, novel_id: str, page_scope: str) -> tuple[str, Optional[str], Optional[str]]:
        """形状和对象都在入口查一次：小说、卷、卡不存在报 NotFound。"""
        kind, volume, card_id = parse_chat_scope(page_scope)
        novels.novel_dir(self._service.root, novel_id)
        root = self._service.root
        if card_id is not None:
            volume = plan.card_volume(root, novel_id, card_id)
        if volume is not None:
            plan.read_volume(root, novel_id, volume)
        return kind, volume, card_id

    @staticmethod
    def _thread_id(novel_id: str, session_id: str) -> str:
        return f"{novel_id}:chat:{session_id}"

    @contextmanager
    def _saver(self, novel_id: str) -> Iterator[SqliteSaver]:
        """这本书的聊天检查点库，现开现关：不在内存里留账，重启后也不会漏掉什么。"""
        with novels.checkpoints(self._service.root, novel_id, CHAT_DB) as conn:
            yield SqliteSaver(conn)

    def create_session(self, novel_id: str, *, deduce: bool, started_on: str) -> dict:
        """新开一个对话。started_on 是作者此刻所在的页面范围，只用来在列表里写「在哪个页面开始的」。"""
        self._check_page_scope(novel_id, started_on)
        return chat_sessions.create(self._service.root, novel_id, deduce=deduce, started_on=started_on)

    def is_busy(self, novel_id: str, session_id: str) -> bool:
        with self._lock:
            return self._thread_id(novel_id, session_id) in self._busy

    def _claim(self, thread_id: str) -> _Claim:
        with self._lock:
            if thread_id in self._busy:
                raise InvalidInput("这个对话正在回复，请等它结束")
            claim = self._busy[thread_id] = _Claim()
            return claim

    def _release(self, thread_id: str, claim: _Claim) -> None:
        """重复调用无妨；只放自己的占位。"""
        if claim.finalizer is not None:
            claim.finalizer.detach()
        with self._lock:
            if self._busy.get(thread_id) is claim:
                del self._busy[thread_id]

    # ---- 给模型的上下文 ----

    def _pending_question(self, novel_id: str, kind: str, page_scope: str) -> Optional[dict]:
        """这个页面对应的补完流程此刻停在问题卡上就返回它的暂停内容（含遗留作废的判断，见 Service.pending_flow）。
        只有世界观和卷有流程；没配规划指导文件时卷的流程也查不了，都当作没有。"""
        if kind == "card":
            return None
        try:
            found = self._service.pending_flow(novel_id, page_scope)
        except InvalidInput:
            return None
        return found if found["pending"] and found["kind"] == "question" else None

    def _location_and_related(
        self, novel_id: str, kind: str, volume: Optional[str], card_id: Optional[str]
    ) -> tuple[str, str]:
        """当前位置的一句话，和与这个对象相关的内容摘要（世界观：各设定有没有内容；卷：卷纲和各卡预览；卡：卡全文和各章）。"""
        svc = self._service
        root = svc.root
        if kind == "world":
            lines = []
            for d in docs.list_docs(root, novel_id, svc.categories):
                filled = "有内容" if docs.has_content(d["text"]) else "还没写"
                lines.append(f"- {d['name']}（{refs.make_ref(d['kind'], d['id'])}，{d['category']}）：{filled}")
                lines += [f"  - {p['name']}（{refs.make_ref(docs.PERSON, p['id'])}）" for p in d.get("people", [])]
            return "世界观页", "\n".join(lines)
        if kind == "volume":
            outline = plan.read_outline(root, novel_id, volume=volume)
            # 给出卷纲的 ref：模型要改卷纲得有它，卷 id 不会出现在别处
            lines = [
                f"卷纲（{refs.outline_ref(volume)}）：{plan.core_preview(outline) if docs.has_content(outline) else '（还没有）'}",
                "故事卡：",
            ]
            cards = plan.read_cards(root, novel_id, volume=volume)
            lines += [f"- {refs.card_ref(c['id'])} {c['title']}：{c['preview']}" for c in cards[:_LIST_MAX]] or [
                "（还没有）"
            ]
            return f"第 {plan.read_volume(root, novel_id, volume)['position']} 卷的整卷页", "\n".join(lines)
        card = plan.read_card(root, novel_id, card_id, volume=volume)
        # 卡页也要给卷纲的 ref：模型要改卷纲得有它
        lines = [card["body"], "", f"所属卷的卷纲：{refs.outline_ref(volume)}", "", "已有的章："]
        chapters = plan.read_card_chapters(root, novel_id, card_id, statuses=plan.CHAPTER_STATUSES, volume=volume)
        lines += [_chapter_line(c) for c in chapters[:_LIST_MAX]] or ["（还没有）"]
        number = plan.read_volume(root, novel_id, volume)["position"]
        return f"故事卡「{card['title']}」（第 {number} 卷，{refs.card_ref(card_id)}）的页面", "\n".join(lines)

    def _human_message(
        self, novel_id: str, page_scope: str, text: str, quote: object, modifier: object, notes: list[tuple[str, str]]
    ) -> HumanMessage:
        """入口校验作者这一轮的话，拼成给模型的用户消息；作者原话、引用、选中的对象记在 additional_kwargs 里给 history 用。"""
        kind, volume, card_id = self._check_page_scope(novel_id, page_scope)
        if not isinstance(text, str) or not text.strip():
            raise InvalidInput("消息不能为空")
        quoted = _parse_quote(quote)
        picked = None
        if modifier is not None:
            ref = modifier.get("ref") if isinstance(modifier, dict) else None
            picked = (ref, refs.read_ref(self._service.root, novel_id, ref, self._service.categories))
        location, related = self._location_and_related(novel_id, kind, volume, card_id)
        pending = self._pending_question(novel_id, kind, page_scope)
        shown = {
            "text": text.strip(),
            "quote": {"ref": quoted[0], "text": quoted[1]} if quoted else None,
            "modifier": picked[0] if picked else None,
        }
        return HumanMessage(
            content=context.chat_input(location, related, picked, quoted, text, pending, notes),
            additional_kwargs={"chat": shown},
        )

    # ---- agent ----

    def _tool_context(self, novel_id: str, page_scope: str, skill_cells: tuple[str, ...] = ()) -> ChatToolContext:
        svc = self._service
        kind, volume, card_id = parse_chat_scope(page_scope)
        return ChatToolContext(
            svc.root,
            novel_id,
            svc.categories,
            frozenset(s["id"] for s in svc.steps),
            question=self._pending_question(novel_id, kind, page_scope),
            pending_question=lambda: self._pending_question(novel_id, kind, page_scope),
            reply_flow=lambda reply: svc.reply_flow(novel_id, page_scope, reply),
            plan_card=(
                (
                    lambda opinion: svc.plan_card_chapters(
                        novel_id, plan.card_volume(svc.root, novel_id, card_id), card_id, opinion=opinion
                    )
                )
                if kind == "card"
                else None
            ),
            propose_lines=(
                (
                    lambda new_lines, attach: cardplan.propose_lines(
                        svc.root,
                        novel_id,
                        card_id,
                        new_lines,
                        attach,
                        volume=plan.card_volume(svc.root, novel_id, card_id),
                    )
                )
                if kind == "card"
                else None
            ),
            abilities=kind == "world",
            directions={
                "volume": lambda: svc.plan_volume_directions(novel_id, volume),
                "card": lambda: svc.plan_card_directions(
                    novel_id, plan.card_volume(svc.root, novel_id, card_id), card_id
                ),
            }.get(kind),
            propose_beats=(lambda answers: svc.propose_beats(novel_id, volume, answers)) if kind == "volume" else None,
            skill_cells=skill_cells,
        )

    def _system_prompt(self, novel_id: str, deduce: bool = False) -> str:
        """系统提示词（推演对话再加一节）加上这本书的线目录和人物目录：每次发送现取，作者新建了线、人物下一句话就看得到。
        线只列已确认的（待确认的是模型自己提的，作者还没认）。"""
        svc = self._service
        confirmed = [
            {**x, "ref": refs.make_ref(refs.LINE, x["id"])}
            for x in lines.list_lines(svc.root, novel_id)
            if x["state"] == ""
        ]
        people = [
            {"ref": refs.make_ref(docs.PERSON, p["id"]), "name": p["name"], "text": p["body"]}
            for d in docs.list_docs(svc.root, novel_id, svc.categories)
            for p in d.get("people", [])
        ]
        parts = (
            load_prompt("chat_system"),
            load_prompt("chat_deduce") if deduce else "",
            context.chat_directory(confirmed, people),
        )
        return "\n\n".join(p for p in parts if p)

    def _agent(self, novel_id: str, page_scope: str, deduce: bool, model, saver: SqliteSaver):
        cells = DEDUCE_SKILL_CELLS if deduce else SKILL_CELLS
        tools = build_tools(self._tool_context(novel_id, page_scope, cells))
        with warnings.catch_warnings():
            # langgraph 把 create_react_agent 标为弃用（要换成 langchain 包的 create_agent），只是警告；本项目没装 langchain 包，沿用
            warnings.filterwarnings("ignore", message="create_react_agent has been moved")
            return create_react_agent(
                model,
                tools,
                prompt=self._system_prompt(novel_id, deduce),
                pre_model_hook=_window,
                checkpointer=saver,
                version="v2",  # 每个工具调用是独立任务：同轮里 ask_user 暂停再恢复时，已完成的 edit_content 不会重跑
            )

    def _run(
        self,
        novel_id: str,
        page_scope: str,
        session: dict,
        thread_id: str,
        agent_input: object,
        claim: _Claim,
        name_from: Optional[str],
    ) -> Iterator[dict]:
        """跑一段并翻译成事件；出错变成 error 事件，不抛（流已经开始，抛出去客户端只会看到断开）。
        name_from 是这个对话还没有名字时作者的第一句话：这一轮正常结束就用它异步起名。"""
        pending = None
        try:
            model = self._service.get_model()
            # 用量回调放运行配置里：create_react_agent 给模型绑工具后，model.with_config 带的回调就丢了
            config = {
                "configurable": {"thread_id": thread_id},
                "tags": [block_tag(_BLOCK)],
                "callbacks": [self._service.usage_for(novel_id, model)],
            }
            with self._saver(novel_id) as saver:
                agent = self._agent(novel_id, page_scope, session["deduce"], model, saver)
                if isinstance(agent_input, dict):  # 新的一句话；恢复暂停（Command）时未回应的调用正是等着的那张卡
                    self._close_interrupted_calls(agent, saver, config)
                announced: set[tuple] = (
                    set()
                )  # 已发过 working 的调用：(langgraph 步号, 调用序号)，同一调用的后续块不再发
                for mode, chunk in agent.stream(agent_input, config, stream_mode=_STREAM_MODES):
                    if mode == "messages":
                        message, meta = chunk
                        if isinstance(message, AIMessageChunk) and meta.get("langgraph_node") == "agent":
                            if message.text:
                                yield _event("token", text=message.text)
                            for call in message.tool_call_chunks:
                                key = (meta.get("langgraph_step"), call["index"])
                                if call["name"] and key not in announced:
                                    announced.add(key)
                                    yield _event("working", tool=call["name"])
                        continue
                    if _INTERRUPT in chunk:
                        pending = chunk[_INTERRUPT][0].value
                    for event in _tool_events(chunk):
                        yield event
        except Exception as exc:
            _log.warning("聊天出错", exc_info=True)
            message = str(exc) if isinstance(exc, NovelPlatformError) else str(call_failed(exc))
            yield _event("error", message=message)
            return
        finally:
            self._release(thread_id, claim)
        if pending is not None:
            yield {"event": "card", "data": pending}
        if name_from is not None:
            threading.Thread(target=self._name, args=(novel_id, session["id"], name_from), daemon=True).start()
        yield _event("done", pending=pending is not None)

    def _name(self, novel_id: str, session_id: str, first_text: str) -> None:
        """按作者的第一句话给对话起名；名字已经有了就不动。失败不报错：名字留空，前端显示「新对话」。"""
        try:
            model = self._service.model_for(novel_id)
            title = ask(
                model, "chat_title", first_text[:_TITLE_SOURCE_MAX], parse_title, format_retries=1, block="聊天起名"
            )
            chat_sessions.set_title(self._service.root, novel_id, session_id, title, only_if_empty=True)
        except Exception:
            _log.info("聊天起名没成", exc_info=True)

    def _close_interrupted_calls(self, agent, saver: SqliteSaver, config: dict) -> None:
        """上一次流被客户端中途断开时，检查点里可能留着没有 ToolMessage 的工具调用，模型会拒绝这样的历史：补上。
        读检查点本身而不是 agent.get_state：后者会把没提交的暂存结果也算进去，看上去是齐的。"""
        found = saver.get_tuple(config)
        messages = found.checkpoint["channel_values"].get("messages", []) if found else []
        dangling = _unanswered(messages)
        if dangling:
            notes = [ToolMessage(_INTERRUPTED, tool_call_id=c["id"], name=c["name"]) for c in dangling]
            agent.update_state(config, {"messages": notes}, as_node="tools")

    def _start(
        self,
        novel_id: str,
        page_scope: str,
        session: dict,
        agent_input: object,
        name_from: Optional[str] = None,
    ) -> Iterator[dict]:
        """占住这个对话再返回事件流；流没被迭代就被丢掉时 finally 不会跑，所以另外登记一次释放。"""
        thread_id = self._thread_id(novel_id, session["id"])
        claim = self._claim(thread_id)
        events = self._run(novel_id, page_scope, session, thread_id, agent_input, claim, name_from)
        claim.finalizer = weakref.finalize(events, self._release, thread_id, claim)
        claim.finalizer.atexit = False
        return events

    # ---- 对外 ----

    def _pending(self, novel_id: str, thread_id: str) -> Optional[dict]:
        """这个对话是否停在 ask_user 上：有就返回卡片内容。"""
        with self._saver(novel_id) as saver:
            return _pending_card(saver.get_tuple({"configurable": {"thread_id": thread_id}}))

    def send(
        self,
        novel_id: str,
        session_id: str,
        page_scope: str,
        text: str,
        quote: Optional[dict] = None,
        modifier: Optional[dict] = None,
        notes: Optional[list[tuple[str, str]]] = None,
    ) -> Iterator[dict]:
        """作者在 page_scope 这个页面上、对 session_id 这个对话说一句话。入口校验和占位在调用时就做完
        （路由因此能在开流前返回 400/404），之后才开始迭代。
        quote 是 {ref, text}，modifier 是 {ref}，notes 是 [(标签, 说明)]（路由已校验长度），只给这一轮的模型看。"""
        session = self._check_session(novel_id, session_id)
        message = self._human_message(novel_id, page_scope, text, quote, modifier, notes or [])
        if self._pending(novel_id, self._thread_id(novel_id, session_id)) is not None:
            raise InvalidInput("还有一张卡等你回答，请先回答（跳过也行）")
        chat_sessions.touch(self._service.root, novel_id, session_id)  # 先于 _start：touch 失败时不会留下占位
        return self._start(
            novel_id, page_scope, session, {"messages": [message]}, name_from=text if not session["title"] else None
        )

    def answer(self, novel_id: str, session_id: str, page_scope: str, answer: object) -> Iterator[dict]:
        """回答当前停着的卡：问题卡 {answers: {题 id: {choices, text}}} 或 {skip: true}；确认卡 'primary' / 'secondary'。
        page_scope 是回答时作者所在的页面：恢复要重建 agent，工具随页面定。"""
        session = self._check_session(novel_id, session_id)
        self._check_page_scope(novel_id, page_scope)
        payload = self._pending(novel_id, self._thread_id(novel_id, session_id))
        if payload is None:
            raise InvalidInput("没有等你回答的卡")
        # 先校验再恢复：坏值一旦送进去就留在记忆里了
        return self._start(novel_id, page_scope, session, Command(resume=_check_reply(payload, answer)))

    def history(self, novel_id: str, session_id: str) -> dict:
        """{'messages': [...最近 50 条], 'pending': 卡 | None}。消息三种：
        {'role': 'user', text, quote, modifier}、{'role': 'assistant', text}、{'role': 'event', event, data}（已改、新建、查过技巧）。"""
        self._check_session(novel_id, session_id)
        thread_id = self._thread_id(novel_id, session_id)
        with self._saver(novel_id) as saver:
            found = saver.get_tuple({"configurable": {"thread_id": thread_id}})
        items = []
        for message in found.checkpoint["channel_values"].get("messages", []) if found else []:
            if isinstance(message, HumanMessage):
                items.append({"role": "user", **message.additional_kwargs["chat"]})
            elif isinstance(message, AIMessage) and message.text.strip():
                items.append({"role": "assistant", "text": message.text})
            elif isinstance(message, ToolMessage):
                items += [{"role": "event", **e} for e in message.artifact or [] if e["event"] in _HISTORY_EVENTS]
        return {"messages": items[-HISTORY_LIMIT:], "pending": _pending_card(found)}

    def forget(self, novel_id: str, session_id: str) -> None:
        """清掉一个对话的聊天记忆。删对话时调；删书不用调（聊天库在书目录里，随书一起没了）。"""
        with self._saver(novel_id) as saver:
            saver.delete_thread(self._thread_id(novel_id, session_id))
