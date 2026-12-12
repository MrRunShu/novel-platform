"""聊天 agent：和作者在"和 AI 聊"里对话，能读改内容、新建节点、弹卡问作者、把作者带去写章或世界观页。聊整卷、聊故事卡也是它：按页面换提示词、材料和工具（见 _Mode）。新书开书、进卷页定主线不走 agent：作者的话和按钮交给固定流程（opening.py）。
世界观页（推演对话除外）先想后答：作者说一句话或答一张卡，先单独想一次（见 thinking.py），把写下的思考交给回复那次调用。

一本书有多个对话（chat_sessions 表存名字等元数据），每个对话的消息存在这本书的 chat.db 检查点里
（thread id = <小说>:chat:<对话id>），重启还在。对话（session）和页面范围（page_scope：这一次发话时作者在
world / volume:<卷id> / card:<卡id>）是两回事：页面范围随每条消息带来，决定这一轮给模型哪些工具和上下文；
对话只决定接着哪段记忆。agent 每次发送时现建（模型和工具随小说、当前模型选择变），记忆靠 thread id 接上。
聊天内容不进写作输入：写章和规划的输入是 context 里的纯函数从文件拼的，从不读这里的消息。

事件 {'event': 名, 'data': {...}}：
  token {text}；working {tool}（模型刚开始产出某个工具调用，只带工具名，每个调用一次，在工具结果事件之前）；changed {change_id, ref, summary}；node_created {ref, id, name, change_id, kind, category?}；
  book_changed {verb, what}（改了书名题材：没有撤销）；
  beats_placed {volume, beat_ids}（改卷纲时放出了待确认的节拍；撤销是把它们拒绝掉）；
  beats_edited {change_id, volume, summary}（聊天批量改了某一卷的节拍，任何页面的聊天都可能发：撤销走 /beats/undo/<change_id>）；card_created {card_id, volume, ref, change_id, title, note}（新故事卡页建出了建议卡：页面跳到新卡页）；
  directions {}（聊天给这一卷的卷纲／这张卡提了三个方向：页面只需刷新建议卡，不画"已改"行）；proposed {points}（聊天提出了待确认的东西——能力与规则的修改、卡上的新线：页面只需刷新建议卡，不画“已改”行）；planned {chapters}（聊天给这张卡规划了章表：页面只需刷新，不画"已改"行，刷新页面后不重放）；open_write {card_ref, idea}；open_world {step, title}（请页面打开世界观聊天接着聊这一站）；card {type, ..., source: 'chat', interrupt_id}（等作者回答，回答时带上 interrupt_id；随后是 done）；
  skill_read {names}（聊天用 find_skills 搜过技巧：历史里只显示一行小字，不含技巧原文）；
  thinking {}（开始回复前的思考）；thought {skills, text}（想完了：搜到过的技巧标题，写下的思考加模型内部思考摘要）；
  think_failed {reason}（这次没想成，照常回复）；
  draft {draft_id, ref, name, title, text}（专门起草出了一稿，还没写进库：页面把全文画成一条消息；写进库时的 changed / node_created 带同一个 draft_id）；
  step {step_id, title, index, total, phase, question, skipped, asked, followups, can_revise}、flow_draft {scope, task, title, version, revisions, docs, can_revise, preview?}（开书、卷页的固定流程：流程停在哪一步、起草好的每一版稿；见 opening.py，这时作者的话不经过 agent。历史里的 flow_draft 另带 live：现在还能不能存它）；
  stopped {}（作者点了停止，随后是 done）；context_summarized {}（较早的对话刚被压缩成摘要）；
  done {pending}；error {message}（出错就以它结束，没有 done）。

回复在后台线程里跑（见 running.py）：事件流断开不等于停止，停止只走 stop()。对话太长时怎么压缩见 compress.py，记忆怎么还原成页面历史见 memory.py。
"""

import logging
import threading
import time
import uuid
import warnings
import weakref
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Iterator, Optional

from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, RemoveMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import START, StateGraph
from langgraph.prebuilt import create_react_agent
from langgraph.prebuilt.chat_agent_executor import AgentState
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, ValidationError
from typing_extensions import NotRequired

from novel_platform.chat import compress, memory, opening, thinking
from novel_platform.chat.question_card import AnswerItem, check_answers
from novel_platform.chat.running import RunningReply, Stopped
from novel_platform.chat.scope import WORLD, parse_chat_scope
from novel_platform.chat.tools import ChatToolContext, answer_text, build_tools
from novel_platform.errors import InvalidInput, NotFound, NovelPlatformError
from novel_platform.llm import context, trace
from novel_platform.llm.client import EMPTY_REPLY, ask, call_failed, load_prompt
from novel_platform.llm.parsing import describe_errors, parse_title
from novel_platform.llm.usage import block_tag
from novel_platform.next_step import is_opening, new_card_route
from novel_platform.planning.plan_card import ENGINE_DOC
from novel_platform.skills import library, retrieve
from novel_platform.storage import (
    abilities,
    ability_proposal,
    beats,
    cardplan,
    changes,
    chat_sessions,
    docs,
    lines,
    novels,
    plan,
    proposals,
    refs,
    seeds,
)

if TYPE_CHECKING:
    from novel_platform.service import Service

_BLOCK = "聊天"
_THINK_BLOCK = "聊天思考"
_THINK_ROLE = "chat_think"
_THINK_EVENTS = ("thought", "think_failed")
_INTERRUPT = "__interrupt__"  # langgraph 的暂停在 updates 流和检查点里用的键
_HISTORY_EVENTS = (
    "changed",
    "node_created",
    "book_changed",
    "beats_placed",
    "beats_edited",
    "card_created",
    "skill_read",
    "draft",
    "flow_draft",
    *_THINK_EVENTS,
)  # 刷新页面后还要看到的事件；open_* 是一次性的跳转，不重放
_STREAM_MODES = ["messages", "updates", "custom"]
_LIST_MAX = 40  # 摘要里最多列这么多项
CHAT_DB = "chat.db"  # 聊天的检查点库，在这本书的目录里
_FULL_DOCS = ("大纲", ENGINE_DOC)  # 聊整卷、聊卡时给全文的设定，其余只给目录
_UNDOABLE_EVENTS = ("changed", "node_created", "card_created")
_TITLE_SOURCE_MAX = 500  # 起名只看第一句话的前这么多字
_STOP_WAIT = 10.0  # 删书前最多等正在进行的回复这么多秒
_EMPTY_AFTER_ANSWER = "模型返回了空内容。你的回答已经记下了，接着说一句就能继续"
_STALE_CARD = "这张卡已经过时了（在别处答过，或换了新的卡），请看现在的这一张"

_log = logging.getLogger(__name__)


with warnings.catch_warnings():
    warnings.simplefilter("ignore")  # AgentState 和 create_react_agent 一样被标了弃用，见 _agent

    class _ChatState(AgentState):
        summary: NotRequired[dict]  # 较早对话的摘要缓存，见 compress.py


class _QuestionReply(BaseModel):
    """作者对问题卡的回复：{answers: {题 id: {choices, text}}} 或 {skip: true}。"""

    model_config = ConfigDict(extra="forbid")
    answers: dict[str, AnswerItem] = {}
    skip: bool = False


@dataclass(frozen=True)
class Page:
    """这一次请求时作者面前的页面：决定给模型哪些工具和上下文。"""

    scope: str  # world / volume:<卷id> / card:<卡id>
    new_card: bool = False  # 范围是整卷、但作者其实在"新故事卡"页（卡还没建出来）


@dataclass(frozen=True)
class _Mode:
    """这一轮聊的是哪一种：差别（多一节哪份提示词、附什么材料、技巧怎么给、有没有开书工具）只在这里定。"""

    prompt: str = ""  # 接在 chat_system 后面的提示词名
    skill_tool: bool = True  # 有 find_skills 工具：模型想查技巧时自己搜
    opening: bool = False  # 固定步骤（开书、卷页的主线）：作者的话和按钮交给流程，不走 agent
    volume_material: bool = False  # 附这一卷的材料（大纲、故事引擎、设定目录、卷纲全文）
    outline_guide: bool = False  # 材料里再带卷纲各节写法和新故事卡页的路由
    skills_each_turn: bool = False  # 作者每说一句新话，程序按话题搜一次技巧，只给这一轮的模型调用（不存进记忆）
    doing: str = ""  # 检索文字里的"在做什么"
    thinks: bool = False  # 世界观页：先想后答，系统提示只用 chat_world，技巧由思考自己用 find_skills 搜

    @property
    def base(self) -> str:
        """系统提示词打头的那一份，也是轨迹里回复调用的角色名。"""
        return "chat_world" if self.thinks else "chat_system"


_PLAIN = _Mode()
_DEDUCE = _Mode("chat_deduce")
_WORLD = _Mode(thinks=True)
# 固定步骤（开书、卷页的主线）由流程回答（opening.py），不用 agent 的提示词和工具；只是路由用
_OPENING = _Mode(opening=True)
_VOLUME = _Mode("chat_volume", volume_material=True, outline_guide=True, skills_each_turn=True, doing="陪作者聊这一卷")
_CARD = _Mode("chat_card", volume_material=True, skills_each_turn=True, doing="陪作者聊故事卡")


def _event(name: str, **data) -> dict:
    return {"event": name, "data": data}


def _with_turn_skills(messages: list, skills_text: str) -> list:
    """交给模型的消息里，最后一条作者消息换成带着这一轮技巧的拷贝；其余原样。
    只改交给模型的这一份（messages 是 compress.context_for 的结果，拷贝了），检查点里的消息不动，所以技巧不进历史。"""
    at = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], HumanMessage)), None)
    if at is None:
        return messages
    content = context.with_turn_extras(messages[at].content, "", skills_text)
    return [*messages[:at], messages[at].model_copy(update={"content": content}), *messages[at + 1 :]]


def _tool_events(update: dict) -> Iterator[dict]:
    """一次 updates 里工具产生的事件。恢复暂停时 langgraph 会把同一轮已完成的工具结果再回放一遍（标记 cached），
    那些事件前一段流里已经发过，跳过。"""
    if update.get("__metadata__", {}).get("cached"):
        return
    for message in (update.get("tools") or {}).get("messages", []):
        if isinstance(message, ToolMessage):
            yield from message.artifact or []


def _card_data(waiting) -> dict:
    """给页面的卡：暂停的内容加上它的 id，回答时带回来，认得出答的是哪张。"""
    return {**waiting.value, "interrupt_id": waiting.id}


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
    check_answers(reply.answers, payload["card"])
    return {"answers": {qid: item.model_dump() for qid, item in reply.answers.items()}}


def _flow_scopes(items: list[dict], extra_scopes: list[Optional[str]]) -> list[str]:
    """history 要查的流程范围：这个对话里出过稿的范围，加上 extra_scopes（对话开始的页面、取历史的页面）里的 world / volume:。"""
    scopes = list(dict.fromkeys(i["data"]["scope"] for i in items if i.get("event") == "flow_draft"))
    for scope in extra_scopes:
        if scope and parse_chat_scope(scope)[0] in ("world", "volume") and scope not in scopes:
            scopes.append(scope)
    return scopes


def _pressed(move: str) -> str:
    """作者在固定步骤里点了按钮时记进聊天记忆的那句话。"""
    return f"（点了「{opening.MOVE_LABELS[move]}」）"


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


class ChatManager:
    def __init__(self, service: "Service") -> None:
        self._service = service
        self._lock = threading.Lock()
        self._busy: dict[str, RunningReply] = {}  # 正在发送或恢复的 thread id -> 这次回复（也就是占位）
        # 回复 -> thread id。当场停掉的回复占位已经放了，后台线程却可能还没退出，删书时要靠这份账等它
        self._replies: "weakref.WeakKeyDictionary[RunningReply, str]" = weakref.WeakKeyDictionary()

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
    def _saver(self, novel_id: str, reply: Optional[RunningReply] = None) -> Iterator[SqliteSaver]:
        """这本书的聊天检查点库，现开现关：不在内存里留账，重启后也不会漏掉什么。
        跑模型时传 reply：停止后那次运行写不进来。"""
        with novels.checkpoints(self._service.root, novel_id, CHAT_DB) as conn:
            yield reply.saver(conn) if reply else SqliteSaver(conn)

    def create_session(self, novel_id: str, *, deduce: bool, started_on: str) -> dict:
        """新开一个对话。started_on 是作者此刻所在的页面范围，只用来在列表里写「在哪个页面开始的」。"""
        self._check_page_scope(novel_id, started_on)
        return chat_sessions.create(self._service.root, novel_id, deduce=deduce, started_on=started_on)

    def is_busy(self, novel_id: str, session_id: str) -> bool:
        with self._lock:
            return self._thread_id(novel_id, session_id) in self._busy

    def _claim(self, thread_id: str) -> RunningReply:
        with self._lock:
            if thread_id in self._busy:
                raise InvalidInput("这个对话正在回复，请等它结束")
            reply = self._busy[thread_id] = RunningReply()
            self._replies[reply] = thread_id
            return reply

    def _release(self, thread_id: str, reply: RunningReply) -> None:
        """重复调用无妨；只放自己的占位：旧回复结束得晚时，不能把后来者的占位放掉。"""
        if reply.finalizer is not None:
            reply.finalizer.detach()
        with self._lock:
            if self._busy.get(thread_id) is reply:
                del self._busy[thread_id]

    # ---- 给模型的上下文 ----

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
        self, novel_id: str, page: Page, text: str, quote: object, modifier: object, notes: list[tuple[str, str]]
    ) -> HumanMessage:
        """入口校验作者这一轮的话，拼成给模型的用户消息；作者原话、引用、选中的对象记在 additional_kwargs 里给 history 用。"""
        kind, volume, card_id = self._check_page_scope(novel_id, page.scope)
        if not isinstance(text, str) or not text.strip():
            raise InvalidInput("消息不能为空")
        quoted = _parse_quote(quote)
        picked = None
        if modifier is not None:
            ref = modifier.get("ref") if isinstance(modifier, dict) else None
            picked = (ref, refs.read_ref(self._service.root, novel_id, ref, self._service.categories))
        location, related = self._location_and_related(novel_id, kind, volume, card_id)
        if page.new_card:
            location = f"{location}里的“新故事卡”页（这张新卡还没建出来）"
        shown = {
            "text": text.strip(),
            "quote": {"ref": quoted[0], "text": quoted[1]} if quoted else None,
            "modifier": picked[0] if picked else None,
        }
        return HumanMessage(
            content=context.chat_input(location, related, picked, quoted, text, notes),
            additional_kwargs={"chat": shown},
            id=str(uuid.uuid4()),  # 重试、停止时要按 id 认出这一句
        )

    # ---- agent ----

    def _mode(self, novel_id: str, page: Page, deduce: bool) -> _Mode:
        if deduce:
            return _DEDUCE
        kind = parse_chat_scope(page.scope)[0]
        if kind == "card" or (kind == "volume" and page.new_card):
            return _CARD
        if kind == "volume":
            # 这一卷的固定步骤（主线、卷纲）还要走（Service.volume_flow_state 说了算）：交给流程；否则照旧自由聊天
            volume = parse_chat_scope(page.scope)[1]
            return _OPENING if self._service.volume_flow_state(novel_id, volume) == "pending" else _VOLUME
        return _OPENING if is_opening(self._service.root, novel_id, self._service.steps) else _WORLD

    def _tool_context(
        self,
        novel_id: str,
        page: Page,
        mode: _Mode = _Mode(skill_tool=False),
        reply: Optional[RunningReply] = None,
        think: Optional[Callable] = None,
    ) -> ChatToolContext:
        svc = self._service
        page_scope = page.scope
        kind, volume, card_id = parse_chat_scope(page_scope)
        return ChatToolContext(
            svc.root,
            novel_id,
            svc.categories,
            {s["id"]: s["title"] for s in svc.steps},
            volume=volume if page.new_card else "",
            create_card=(
                (
                    lambda outline, position, idea: svc.create_card(
                        novel_id, volume, outline=outline, position=position, idea=idea
                    )
                )
                if kind == "volume" and page.new_card
                else None
            ),
            may_act=reply.start_tool if reply else lambda: True,
            think=think,
            draft=lambda target, brief, said, previous: svc.draft_content(
                novel_id, target, brief=brief, said=said, previous=previous
            ),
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
            # 新故事卡页没有放整卷方向卡和节拍表的地方：给了这两个工具，作者看不到结果
            directions=None
            if page.new_card
            else {
                "volume": lambda: svc.plan_volume_directions(novel_id, volume),
                "card": lambda: svc.plan_card_directions(
                    novel_id, plan.card_volume(svc.root, novel_id, card_id), card_id
                ),
            }.get(kind),
            propose_beats=(
                (lambda answers: svc.propose_beats(novel_id, volume, answers))
                if kind == "volume" and not page.new_card
                else None
            ),
            outline_volume=volume if kind == "volume" and not page.new_card else "",
            # 用到时才查：故事卡页建工具时不去查卡所在的卷
            page_volume={
                "volume": lambda: volume,
                "card": lambda: plan.card_volume(svc.root, novel_id, card_id),
            }.get(kind, lambda: ""),
            skill_tool=mode.skill_tool,
            question_cards=not mode.thinks,
        )

    def _volume_material(self, novel_id: str, page_scope: str, outline_guide: bool) -> str:
        svc = self._service
        _, volume, card_id = parse_chat_scope(page_scope)
        if card_id is not None:
            volume = plan.card_volume(svc.root, novel_id, card_id)
        entries = [
            {"name": d["name"], "ref": refs.make_ref(d["kind"], d["id"]), "text": d["text"]}
            for d in docs.list_docs(svc.root, novel_id, svc.categories)
        ]
        by_name = {d["name"]: d for d in entries}
        extra = {}
        if outline_guide:
            console = plan.read_volume_console(svc.root, novel_id, volume)
            names = {x["id"]: x["name"] for x in lines.list_lines(svc.root, novel_id)}
            extra = {
                "tone": console["tone"],
                "volume_lines": [
                    {"name": names[i], "ref": refs.make_ref(refs.LINE, i)} for i in console["line_ids"] if i in names
                ],
                # 只给已确认的：待采纳的是 AI 的提议，作者还没认（主线节点存下即已确认）
                "beats": [b for b in beats.list_beats(svc.root, novel_id, volume) if b["state"] == ""],
                "seeds": seeds.unclosed_seeds(svc.root, novel_id),
            }
        return context.planning_material(
            [by_name[n] for n in _FULL_DOCS if n in by_name],
            [d for d in entries if d["name"] not in _FULL_DOCS],
            refs.outline_ref(volume),
            plan.read_outline(svc.root, novel_id, volume=volume),
            outline_spec=svc.outline_task["spec"] if outline_guide and svc.outline_task else "",
            new_card_route=new_card_route(novel_id, volume) if outline_guide else "",
            **extra,
        )

    def _turn_skills(
        self,
        novel_id: str,
        page: Page,
        session: dict,
        history: list,
        said: str,
    ) -> str:
        """这一轮另带的技巧全文：整卷、故事卡按作者这句话的话题搜一次（作者说一句新话时搜；答卡恢复那次调用也要，见 _run）。
        返回的文字只交给这一轮的模型调用，不进记忆（见 _agent 的 window）。搜不到、搜不成就是空串，照常回答。"""
        mode = self._mode(novel_id, page, session["deduce"])
        if not mode.skills_each_turn:
            return ""
        svc = self._service
        try:
            kind, volume, card_id = parse_chat_scope(page.scope)
            if kind == "card":  # 卡的 scope 里没有卷 id，要查出它在哪一卷
                volume = plan.card_volume(svc.root, novel_id, card_id)
            location = self._location_and_related(novel_id, kind, volume, card_id)[0]
            query = context.chat_pick_input(f"{mode.doing}（{location}）", memory.recent_talk(history), said)
            scored = retrieve.find_scored(query)
        except Exception as exc:
            _log.warning("这一轮没搜成技巧", exc_info=True)
            # 轨迹里也记一笔：不然事后只看到「这一轮没有检索记录」，分不清是没搜还是搜坏了
            trace.record(svc.root, novel_id, "skills_failed", session=session["id"], error=repr(exc)[:300])
            return ""
        found = [skill for skill, _ in scored]
        # 排查轨迹里记下搜了什么、搜到了谁、各自多像：事后能看出每一轮为什么是这几个技巧（轨迹不发给模型）
        trace.record(
            svc.root,
            novel_id,
            "skills_picked",
            session=session["id"],
            names=[s.name for s in found],
            query=query[: retrieve.QUERY_CHARS],
            scores=[round(score, 3) for _, score in scored],
        )
        return library.render(found) if found else ""

    def _resumed_turn_skills(self, novel_id: str, page: Page, session: dict, messages: list) -> str:
        """答卡恢复时这一轮的技巧：作者那句话早已存进记忆（里面没有技巧），按它重搜一次。"""
        at = next((i for i in range(len(messages) - 1, -1, -1) if isinstance(messages[i], HumanMessage)), None)
        if at is None:
            return ""
        said = messages[at].additional_kwargs["chat"]["text"]
        return self._turn_skills(novel_id, page, session, messages[:at], said)

    def _think_task(self, novel_id: str, history: list, said: str) -> str:
        """想一次要看的东西：对话、没入库的稿、这本书现在的内容、作者这一轮给的。"""
        svc = self._service
        entries = docs.list_docs(svc.root, novel_id, svc.categories)
        try:
            overview = ability_proposal.overview_doc(svc.root, novel_id, svc.categories)
            rules = context.abilities_text(overview["text"], abilities.with_ids(svc.root, novel_id))
        except NotFound:  # 没有"能力与规则"这份设定的书
            overview, rules = None, ""
        meta = novels.get_meta(svc.root, novel_id)
        book = f"书名：{meta['title'] or '（还没起）'}；题材：{'、'.join(meta['genres']) or '（还没定）'}"
        return context.chat_think_input(
            talk=memory.talk(history),
            drafts=[(d["title"], d["text"]) for d in memory.open_drafts(history)],
            book=book,
            settings=[
                (d["name"], docs.split_doc(d["text"])[0] if d["kind"] == docs.FACTION else d["text"])
                for d in entries
                if not overview or d["id"] != overview["id"]  # 概述跟着能力与规则那一段给
            ],
            people=[(f"{p['name']}（{d['name']}）", refs.person_text(p)) for d in entries for p in d.get("people", [])],
            abilities=rules,
            proposal=ability_proposal.pending(svc.root, novel_id),
            said=said,
        )

    def _think(self, novel_id: str, session_id: str, reply: RunningReply, history: list, said: str) -> tuple[str, dict]:
        """回复前单独想一次。history 是之前的消息，said 是作者这一轮给的东西（带标题）。
        返回 (写下的思考，没想成是空串, 给页面的事件)；作者点了停止抛 Stopped。"""
        svc = self._service
        reply.before_model()
        try:
            task = self._think_task(novel_id, history, said)
            model = svc.get_model()
            usage, tracer = svc.callbacks_for(novel_id, model)
            tags = [block_tag(_THINK_BLOCK)]
            config = {
                "tags": tags,
                "metadata": {trace.SESSION_KEY: session_id, **trace.labels(_THINK_ROLE, tags)},
                "callbacks": [usage, reply.model_guard(), tracer],  # 顺序同 _run
            }
            thought = thinking.think(model, task, config)
        except Stopped:
            raise
        except Exception as exc:
            if reply.stopped:
                raise Stopped from exc
            _log.warning("这一轮没想成", exc_info=True)
            reason = str(exc) if isinstance(exc, NovelPlatformError) else str(call_failed(exc))
            return "", _event("think_failed", reason=reason)
        shown = thought.text
        if thought.summary:
            shown += f"\n\n## 模型内部思考摘要\n{thought.summary}"
        return thought.text, _event("thought", skills=thought.skills, text=shown)

    def _card_thinker(self, novel_id: str, session_id: str, reply: RunningReply) -> Callable:
        """给 ask_user 工具用的"答卡后想一次"（见 ChatToolContext.think）。"""

        def think(history: list, answered: str) -> tuple[str, dict]:
            return self._think(novel_id, session_id, reply, history, context.card_said(answered))

        return think

    def _system_prompt(self, novel_id: str, mode: _Mode = _PLAIN) -> str:
        """系统提示词：世界观页只用 chat_world；其余是 chat_system 加这一模式的一节（推演、整卷、故事卡），整卷、故事卡再加「每轮会附上按话题搜的技巧」的说明。
        同一模式下一字不变：它排在整段对话历史前面，一变历史就整段缓存不上。会变的材料、目录见 _turn_material，每轮的技巧见 _agent。"""
        if mode.thinks:
            return load_prompt(mode.base)
        skills = load_prompt("chat_skills") if mode.skills_each_turn else ""
        parts = (load_prompt(mode.base), load_prompt(mode.prompt) if mode.prompt else "", skills)
        return "\n\n".join(p for p in parts if p)

    def _turn_material(self, novel_id: str, page: Page, mode: _Mode) -> str:
        """随作者这一轮的话带的材料（这一卷的材料）加这本书的线和人物目录，两块之间空一行；都没有是空串。
        每次现取，作者新建了线、人物下一句话就看得到。线只列已确认的（待确认的是模型自己提的，作者还没认）。"""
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
        material = self._volume_material(novel_id, page.scope, mode.outline_guide) if mode.volume_material else ""
        return "\n\n".join(p for p in (material, context.chat_directory(confirmed, people)) if p)

    def _with_turn_extras(
        self, novel_id: str, page: Page, session: dict, new: HumanMessage, earlier: list, reply: RunningReply
    ) -> Optional[dict]:
        """作者新说的一句话：带上和上一次不同的材料，以及这一轮回复前的思考（世界观页）。
        原地改 new（它就是 reply.human，停止时记下的是改过的这一份），存进记忆后不再变：之后每次请求都是这一次原样在后面接新内容。
        技巧不在这里：它只给这一轮的模型调用，不存进记忆（见 _agent 的 window）。
        返回思考要发给页面的事件，没想过是 None。"""
        mode = self._mode(novel_id, page, session["deduce"])
        material = self._turn_material(novel_id, page, mode)
        last = memory.last_material(earlier)
        # 这一页没有材料而历史里带过：明说一句，免得模型把旧材料当成这一页的
        carried = material or (context.NO_MATERIAL if last else "")
        carried = carried if carried != last else ""
        thought, shown = "", None
        if mode.thinks:
            thought, shown = self._think(novel_id, session["id"], reply, earlier, context.author_part(new.content))
        content = context.with_turn_extras(new.content, carried, "", thought)
        extras = {**({"material": carried} if carried else {}), **({"think": shown} if shown else {})}
        reply.before_model()  # 想期间作者点了停止：不改，停止记下的是原样的这句话
        # 算好了一起换上，和停止之间的空档尽量小
        new.content, new.additional_kwargs = content, {**new.additional_kwargs, **extras}
        return shown

    def _agent(
        self,
        novel_id: str,
        page: Page,
        deduce: bool,
        model,
        saver: SqliteSaver,
        reply: Optional[RunningReply] = None,
        think: Optional[Callable] = None,
        turn_skills: str = "",
    ):
        """turn_skills 是这一轮的技巧全文（见 _turn_skills）：同一轮里每次调用模型都插同一份，所以一轮之内前后一字不差。"""
        mode = self._mode(novel_id, page, deduce)
        tools = build_tools(self._tool_context(novel_id, page, mode, reply, think))

        def summarize(text: str) -> str:
            # 用不带回调的原模型：在图里调用，用量和轨迹回调从运行配置继承，不能记两遍
            return ask(model, "chat_summary", text, str.strip, block="聊天压缩")

        def window(state: dict) -> dict:
            """pre_model_hook：只改交给模型的那份，不动记忆里的完整消息。"""
            if reply is not None:
                reply.before_model()
            messages, cache = compress.context_for(state["messages"], state.get("summary"), summarize)
            if turn_skills:
                messages = _with_turn_skills(messages, turn_skills)
            return {"llm_input_messages": messages, **({"summary": cache} if cache else {})}

        with warnings.catch_warnings():
            # langgraph 把 create_react_agent 标为弃用（要换成 langchain 包的 create_agent），只是警告；本项目没装 langchain 包，沿用
            warnings.filterwarnings("ignore", message="create_react_agent has been moved")
            return create_react_agent(
                model,
                tools,
                prompt=self._system_prompt(novel_id, mode),
                pre_model_hook=window,
                state_schema=_ChatState,
                checkpointer=saver,
                version="v2",  # 每个工具调用是独立任务：同轮里 ask_user 暂停再恢复时，已完成的 edit_content 不会重跑
            )

    def _stream(self, agent, agent_input: object, config: dict, reply: RunningReply) -> Iterator[dict]:
        """跑 agent 并翻译成事件。返回 (停着的卡或 None, 这一轮有没有任何产出)。"""
        pending, produced = None, False
        announced: set[tuple] = set()  # 已发过 working 的调用：(langgraph 步号, 调用序号)，同一调用的后续块不再发
        for mode, chunk in agent.stream(agent_input, config, stream_mode=_STREAM_MODES):
            if mode == "custom":  # 工具中途发给页面的事件
                if not reply.stopped:
                    yield chunk
                continue
            if mode == "messages":
                message, meta = chunk
                if isinstance(message, AIMessageChunk) and meta.get("langgraph_node") == "agent":
                    if reply.stopped:
                        # 停了之后的字不要。这里不能抛：丢下还在跑的图，掐不断模型（掐断见 RunningReply.model_guard）
                        continue
                    if message.text:
                        produced = produced or bool(message.text.strip())
                        reply.add_text(message.id, message.text)
                        yield _event("token", text=message.text)
                    for call in message.tool_call_chunks:
                        key = (meta.get("langgraph_step"), call["index"])
                        if call["name"] and key not in announced:
                            announced.add(key)
                            produced = True
                            yield _event("working", tool=call["name"])
                continue
            if (chunk.get("pre_model_hook") or {}).get("summary"):
                yield _event("context_summarized")
            if _INTERRUPT in chunk:
                pending = _card_data(chunk[_INTERRUPT][0])
            for event in _tool_events(chunk):
                produced = produced or event["event"] not in _THINK_EVENTS  # 想过不算回复过
                yield event
        return pending, produced

    def _run(
        self,
        novel_id: str,
        page: Page,
        session: dict,
        thread_id: str,
        agent_input: object,
        reply: RunningReply,
        name_from: Optional[str],
    ) -> Iterator[dict]:
        """跑一段并翻译成事件；出错变成 error 事件，不抛（流已经开始，抛出去客户端只会看到断开）。
        name_from 是这个对话还没有名字时作者的第一句话：这一轮正常结束就用它异步起名。"""
        if reply.dead:  # 还没开跑就被停了，stop() 已经收好尾
            return
        pending = None
        try:
            try:
                model = self._service.get_model()
                mode = self._mode(novel_id, page, session["deduce"])
                # 回调放运行配置里：create_react_agent 给模型绑工具后，model.with_config 带的回调就丢了
                usage, tracer = self._service.callbacks_for(novel_id, model)
                config = {
                    "configurable": {"thread_id": thread_id},
                    "tags": [block_tag(_BLOCK)],
                    "metadata": {trace.SESSION_KEY: session["id"], **trace.labels(mode.base, [block_tag(_BLOCK)])},
                    # 掐断用的放在轨迹前：它拦下一次调用时，轨迹还没开始记。
                    # 用量放在它前面：它在某一块上掐断时，后面的回调收不到那一块，上面带的用量就丢了
                    "callbacks": [usage, reply.model_guard(), tracer],
                }
                with self._saver(novel_id, reply) as saver:
                    if isinstance(agent_input, dict):  # 新的一句话；答卡恢复（Command）不带材料
                        new = agent_input["messages"][0]
                        earlier = [m for m in memory.messages_of(saver.get_tuple(config)) if m.id != new.id]
                        turn_skills = self._turn_skills(
                            novel_id, page, session, earlier, new.additional_kwargs["chat"]["text"]
                        )
                        if mode.thinks:
                            yield _event("thinking")
                        if shown := self._with_turn_extras(novel_id, page, session, new, earlier, reply):
                            yield shown
                    else:  # 恢复：作者那句话已在记忆里、里面没有技巧，这一次调用也要带，按那句话重搜
                        turn_skills = self._resumed_turn_skills(
                            novel_id, page, session, memory.messages_of(saver.get_tuple(config))
                        )
                    think = self._card_thinker(novel_id, session["id"], reply) if mode.thinks else None
                    agent = self._agent(novel_id, page, session["deduce"], model, saver, reply, think, turn_skills)
                    if isinstance(agent_input, dict):  # 恢复暂停时未回应的调用正是等着的那张卡
                        self._close_calls(agent, saver, config, memory.SKIPPED_BY_SAYING)
                    pending, produced = yield from self._stream(agent, agent_input, config, reply)
                    if not (produced or pending or reply.stopped):
                        self._drop_empty_reply(agent, saver, config)
                        said = isinstance(agent_input, dict)  # 说话能重试，回答卡不能
                        yield _event("error", message=EMPTY_REPLY if said else _EMPTY_AFTER_ANSWER)
                        return
            except Stopped:
                pass
            except Exception as exc:
                _log.warning("聊天出错", exc_info=True)
                if not reply.stopped:
                    message = str(exc) if isinstance(exc, NovelPlatformError) else str(call_failed(exc))
                    yield _event("error", message=message)
                    return
            if reply.stopped:
                if reply.dead:  # stop() 当场收过尾、发过事件了
                    return
                self._record_stop(novel_id, thread_id, reply)
                pending = None
            reply.finish()
        finally:
            self._release(thread_id, reply)
        if reply.stopped:
            yield _event("stopped")
        if pending is not None:
            yield {"event": "card", "data": pending}
        if name_from is not None:
            threading.Thread(target=self._name, args=(novel_id, session["id"], name_from), daemon=True).start()
        yield _event("done", pending=pending is not None)

    def _drop_empty_reply(self, agent, saver: SqliteSaver, config: dict) -> None:
        """空回复不留在记忆里：重试时模型看到的最后一条还是作者的话（或卡的回答）。"""
        messages = memory.messages_of(saver.get_tuple(config))
        if messages and isinstance(messages[-1], AIMessage) and not messages[-1].tool_calls:
            agent.update_state(config, {"messages": [RemoveMessage(id=messages[-1].id)]}, as_node="agent")

    def _record_stop(self, novel_id: str, thread_id: str, reply: RunningReply) -> None:
        """把停止记进记忆：补齐半截的工具调用，补上还没来得及记下的作者的话，最后一条标明在这里停了。"""
        config = {"configurable": {"thread_id": thread_id}}
        with self._saver(novel_id) as saver:
            agent = self._agent(novel_id, reply.page, reply.deduce, self._service.get_model(), saver)
            self._close_calls(agent, saver, config, reply.answered or memory.INTERRUPTED)
            known = {m.id for m in memory.messages_of(saver.get_tuple(config))}
            new = [reply.human] if reply.human is not None and reply.human.id not in known else []
            partial_id, partial = reply.partial
            if partial_id in known:  # 那段话已经完整记下了，停止标记里不重复
                partial = ""
            agent.update_state(config, {"messages": [*new, memory.stopped_message(partial)]}, as_node="agent")
        session_id = thread_id.rsplit(":", 1)[-1]
        trace.record(self._service.root, novel_id, "stop", session=session_id, partial=partial)

    def _name(self, novel_id: str, session_id: str, first_text: str) -> None:
        """按作者的第一句话给对话起名；名字已经有了就不动。失败不报错：名字留空，前端显示「新对话」。"""
        try:
            # 这里是另起的线程，认不出是哪个对话，要明说：轨迹才放进这个对话的文件夹
            model = self._service.model_for(novel_id, trace.Job("聊天起名", session_id))
            title = ask(
                model, "chat_title", first_text[:_TITLE_SOURCE_MAX], parse_title, format_retries=1, block="聊天起名"
            )
            chat_sessions.set_title(self._service.root, novel_id, session_id, title, only_if_empty=True)
        except Exception:
            _log.info("聊天起名没成", exc_info=True)

    def _close_calls(self, agent, saver: SqliteSaver, config: dict, ask_note: str) -> None:
        """停止、出错或没回答的卡会在记忆里留下没有返回的工具调用，模型会拒绝这样的历史：补上。
        读检查点本身而不是 agent.get_state：后者会把没提交的暂存结果也算进去，看上去是齐的。"""
        notes = memory.closing_results(saver.get_tuple(config), ask_note)
        if notes:
            agent.update_state(config, {"messages": notes}, as_node="tools")

    def _start(
        self,
        novel_id: str,
        page: Page,
        session: dict,
        agent_input: object,
        name_from: Optional[str] = None,
        answered: str = "",
    ) -> Iterator[dict]:
        """占住这个对话再返回事件流；流没被迭代就被丢掉时回复不会开跑，所以另外登记一次释放。"""
        human = agent_input["messages"][0] if isinstance(agent_input, dict) else None
        thread_id, reply = self._claim_for(novel_id, page, session, human, answered)
        return self._follow(
            thread_id, reply, self._run(novel_id, page, session, thread_id, agent_input, reply, name_from)
        )

    def _claim_for(
        self, novel_id: str, page: Page, session: dict, human: Optional[HumanMessage], answered: str = ""
    ) -> tuple[str, RunningReply]:
        thread_id = self._thread_id(novel_id, session["id"])
        reply = self._claim(thread_id)
        reply.page, reply.deduce, reply.answered, reply.human = page, session["deduce"], answered, human
        return thread_id, reply

    def _follow(self, thread_id: str, reply: RunningReply, work: Iterator[dict]) -> Iterator[dict]:
        events = reply.follow(work)
        reply.finalizer = weakref.finalize(events, self._release, thread_id, reply)
        reply.finalizer.atexit = False
        return events

    def _start_opening(
        self,
        novel_id: str,
        page: Page,
        session: dict,
        human: HumanMessage,
        say: Callable[[opening.Opening], Iterator[dict]],
        name_from: Optional[str] = None,
    ) -> Iterator[dict]:
        """固定步骤（开书、卷页的主线）的一次回复：作者的话或按钮交给流程（见 opening.py），占位、停止、出错、起名同普通回复。
        流程的范围就是页面的范围（world 或 volume:<卷id>）。say 拿到这次回复的 Opening，返回它的事件。"""
        thread_id, reply = self._claim_for(novel_id, page, session, human)

        def remember(messages: list) -> None:
            self._remember(novel_id, thread_id, reply, messages)

        def drafted() -> set:
            messages = memory.messages_of(self._checkpoint(novel_id, thread_id))
            return {opening.draft_key(d) for d in memory.flow_drafts(messages)}

        work = say(opening.Opening(self._service, novel_id, page.scope, reply, remember, drafted))
        return self._follow(thread_id, reply, self._run_opening(novel_id, session, thread_id, reply, name_from, work))

    def _run_opening(
        self,
        novel_id: str,
        session: dict,
        thread_id: str,
        reply: RunningReply,
        name_from: Optional[str],
        work: Iterator[dict],
    ) -> Iterator[dict]:
        """跑开书这一轮并发出它的事件；出错变成 error 事件（进度留在流程里，作者再说一句就重试），不抛。"""
        if reply.dead:
            return
        try:
            try:
                yield from work
            except Stopped:
                pass
            except Exception as exc:
                if not reply.stopped:
                    _log.warning("开书出错", exc_info=True)
                    message = str(exc) if isinstance(exc, NovelPlatformError) else str(call_failed(exc))
                    yield _event("error", message=message)
                    return
            if reply.dead:  # stop() 已经收过尾、发过事件了
                return
        finally:
            self._release(thread_id, reply)
        if name_from is not None:
            threading.Thread(target=self._name, args=(novel_id, session["id"], name_from), daemon=True).start()
        yield _event("done", pending=False)

    def _remember(self, novel_id: str, thread_id: str, reply: RunningReply, messages: list) -> None:
        """直接往聊天记忆里追加消息（开书是流程在回答，不经过 agent）。停止之后写不进去。
        只建一张带同样状态字段、只有一个空节点的图来写：不建 agent、不建工具、不要模型（没配 key 开书也要能记）。"""
        graph = StateGraph(_ChatState)
        graph.add_node("agent", lambda state: {})
        graph.add_edge(START, "agent")
        with self._saver(novel_id, reply) as saver:
            graph.compile(checkpointer=saver).update_state(
                {"configurable": {"thread_id": thread_id}}, {"messages": messages}, as_node="agent"
            )

    # ---- 对外 ----

    def _checkpoint(self, novel_id: str, thread_id: str):
        with self._saver(novel_id) as saver:
            return saver.get_tuple({"configurable": {"thread_id": thread_id}})

    def send(
        self,
        novel_id: str,
        session_id: str,
        page_scope: str,
        text: str,
        quote: Optional[dict] = None,
        modifier: Optional[dict] = None,
        notes: Optional[list[tuple[str, str]]] = None,
        *,
        new_card_page: bool = False,
        retry: bool = False,
        passed: Optional[list[dict]] = None,
    ) -> Iterator[dict]:
        """作者在 page_scope 这个页面上、对 session_id 这个对话说一句话。入口校验和占位在调用时就做完
        （路由因此能在开流前返回 400/404），之后才开始迭代。
        quote 是 {ref, text}，modifier 是 {ref}，notes 是 [(标签, 说明)]（路由已校验长度），只给这一轮的模型看。
        passed 是这句话越过的待处理卡的记录 [{key, title, lines}]，原样记下给 history。
        对话里还停着一张聊天问题卡时不拦着：那张卡按没回答处理（卡不挡路）。
        retry 为真是"重试"：从已经记下的那句话接着跑，不再追加一条。"""
        session = self._check_session(novel_id, session_id)
        page = Page(page_scope, new_card_page)
        message = self._human_message(novel_id, page, text, quote, modifier, notes or [])
        if passed:
            message.additional_kwargs["chat"]["passed"] = passed
        if retry:
            found = self._checkpoint(novel_id, self._thread_id(novel_id, session_id))
            recorded = memory.retried_message_id(memory.messages_of(found), text.strip())
            if recorded is not None:
                message.id = recorded  # 同一个 id：记忆里原地替换
        chat_sessions.touch(self._service.root, novel_id, session_id)  # 先于 _start：touch 失败时不会留下占位
        name_from = text if not session["title"] else None
        if self._mode(novel_id, page, session["deduce"]).opening:  # 开书由流程回答，不走 agent
            return self._start_opening(
                novel_id,
                page,
                session,
                message,
                lambda talk: talk.author_said(message, notes or []),
                name_from=name_from,
            )
        return self._start(novel_id, page, session, {"messages": [message]}, name_from=name_from)

    def step(self, novel_id: str, session_id: str, move: str, page_scope: str = WORLD) -> Iterator[dict]:
        """固定步骤里作者点了按钮：save（存下这一步的稿，进下一步）或 skip_step（跳过这一步）。事件同 send。
        page_scope 是按钮所在的页面（世界观页开书，或卷页的主线）。
        记进聊天记忆的是一句"（点了「…」）"，之后的聊天看得到作者做过这个选择。"""
        session = self._check_session(novel_id, session_id)
        self._check_page_scope(novel_id, page_scope)
        page = Page(page_scope)
        if not self._mode(novel_id, page, session["deduce"]).opening:
            raise InvalidInput("现在没有进行中的固定步骤")
        label = _pressed(move)
        human = HumanMessage(
            content=label,
            additional_kwargs={"chat": {"text": label, "quote": None, "modifier": None}},
            id=str(uuid.uuid4()),
        )
        chat_sessions.touch(self._service.root, novel_id, session_id)
        return self._start_opening(novel_id, page, session, human, lambda talk: talk.pressed(move, human))

    def answer(
        self,
        novel_id: str,
        session_id: str,
        page_scope: str,
        answer: object,
        *,
        new_card_page: bool = False,
        interrupt_id: str,
    ) -> Iterator[dict]:
        """回答当前停着的卡：问题卡 {answers: {题 id: {choices, text}}} 或 {skip: true}；确认卡 'primary' / 'secondary'。
        page_scope 是回答时作者所在的页面：恢复要重建 agent，工具随页面定。
        interrupt_id 是页面上那张卡的 id：和现在停着的对不上就拒绝（另一个标签页里的旧卡）。"""
        session = self._check_session(novel_id, session_id)
        self._check_page_scope(novel_id, page_scope)
        waiting = memory.interrupts_of(self._checkpoint(novel_id, self._thread_id(novel_id, session_id)))
        if not waiting:
            raise InvalidInput("没有等你回答的卡")
        card = waiting[0]  # 和 history 给页面的是同一张
        page = Page(page_scope, new_card_page)
        # 开书里的问题由流程问，页面上不会再有问题卡；留下的是旧的
        if card.id != interrupt_id or (
            card.value["type"] == "question" and self._mode(novel_id, page, session["deduce"]).opening
        ):
            raise InvalidInput(_STALE_CARD)
        # 先校验再恢复：坏值一旦送进去就留在记忆里了
        value = _check_reply(card.value, answer)
        # 按暂停的 id 恢复：旧数据里同时停着两张卡时，不指明是哪张会一直报错
        return self._start(
            novel_id,
            page,
            session,
            Command(resume={card.id: value}),
            answered=answer_text(card.value, value),
        )

    def stop(self, novel_id: str, session_id: str) -> dict:
        """停掉这个对话正在进行的回复。返回 {stopped: 有没有停到东西, busy: 是否还在收尾（有个工具正在做，做完才停）}。"""
        self._check_session(novel_id, session_id)
        thread_id = self._thread_id(novel_id, session_id)
        with self._lock:
            reply = self._busy.get(thread_id)
        verdict = self._stop(novel_id, thread_id, reply) if reply else "no"
        return {"stopped": verdict != "no", "busy": verdict == "later"}

    def stop_novel_and_wait(self, novel_id: str) -> None:
        """停掉这本书所有对话正在进行的回复，并等后台线程退出：它们开着聊天库，Windows 上会让书删不掉。
        等了 _STOP_WAIT 秒还没退出（工具没做完、模型迟迟不吐字）就报错。"""
        prefix = self._thread_id(novel_id, "")
        with self._lock:
            busy = [(t, r) for t, r in self._busy.items() if t.startswith(prefix)]
            replies = [r for r, t in self._replies.items() if t.startswith(prefix)]
        for thread_id, reply in busy:
            self._stop(novel_id, thread_id, reply)
        deadline = time.monotonic() + _STOP_WAIT
        for reply in replies:
            if not reply.wait_ended(max(0.0, deadline - time.monotonic())):
                raise InvalidInput("还在回复，稍后再删")

    def _stop(self, novel_id: str, thread_id: str, reply: RunningReply) -> str:
        """停一次回复，能当场收尾的就收；返回值同 RunningReply.request_stop。"""
        verdict = reply.request_stop()
        if verdict == "now":
            try:
                self._record_stop(novel_id, thread_id, reply)
            finally:
                self._release(thread_id, reply)
                for event in (_event("stopped"), _event("done", pending=False), None):
                    reply.events.put(event)
        return verdict

    def history(self, novel_id: str, session_id: str, page_scope: Optional[str] = None) -> dict:
        """{'messages': 全部, 'pending': 卡 | None, 'busy': 是否正在回复, 'context_summarized': 较早的对话是否已压缩成摘要}。
        消息三种：{'role': 'user', text, quote, modifier}、{'role': 'assistant', text}、{'role': 'event', event, data}
        （已改、新建、放了节拍、改了节拍、建了卡、查过技巧、停止过、聊天问题卡的问和答、固定流程的每一版稿）。
        能撤销的几种 data 带 undoable：现在还能不能撤。flow_draft 的 data 带 live：是不是流程现在停着等作者存的那一版。
        page_scope 是作者取历史时所在的页面：它的流程正停在看稿、这个对话里却没有这一版时（新对话、老数据），在末尾补上；
        流程停在出错暂停时，末尾补一项 flow_error {scope, message, retry_text}（报错本身不进记忆）。"""
        session = self._check_session(novel_id, session_id)
        if page_scope is not None:
            self._check_page_scope(novel_id, page_scope)
        busy = self.is_busy(novel_id, session_id)  # 先读：读完才结束的回复，页面再轮询一次就拿到了
        found = self._checkpoint(novel_id, self._thread_id(novel_id, session_id))
        messages = memory.messages_of(found)
        root, categories = self._service.root, self._service.categories
        items = list(memory.history_items(messages, _HISTORY_EVENTS))
        for item in items:
            data = item.get("data")
            if item.get("event") in _UNDOABLE_EVENTS:
                undoable = changes.can_undo(root, novel_id, data["change_id"], categories)
            elif item.get("event") == "beats_placed":  # 撤销是拒绝节拍：还有待确认的才撤得了
                table = beats.list_beats(root, novel_id, data["volume"])
                undoable = any(b["id"] in data["beat_ids"] and b["state"] == proposals.PENDING for b in table)
            elif item.get("event") == "beats_edited":
                undoable = beats.can_undo_edit(root, novel_id, data["change_id"])
            else:
                continue
            item["data"] = {**data, "undoable": undoable}
        scopes = _flow_scopes(items, [session["started_on"], page_scope])
        items += self._mark_live_drafts(novel_id, items, scopes)
        items += self._paused_errors(novel_id, items, scopes)
        waiting = memory.interrupts_of(found)
        # 开书里的问题由流程问：老会话里停着的问题卡页面答不了，不再给出
        old_card = waiting and waiting[0].value["type"] == "question" and self._opening_session(novel_id, session)
        return {
            "messages": items,
            "pending": _card_data(waiting[0]) if waiting and not busy and not old_card else None,
            "busy": busy,
            "context_summarized": bool(found and found.checkpoint["channel_values"].get("summary")),
        }

    def _paused_as(self, novel_id: str, scope: str, kind: str) -> Optional[dict]:
        """这个范围的流程现在停在 kind 这种暂停（review 看稿、error 出错）上的内容；没停在这种暂停、
        或卷已删掉（历史不该因此打不开）返回 None。"""
        try:
            found = self._service.pending_flow(novel_id, scope, lock=False)
        except (NotFound, InvalidInput):
            return None
        return found if found["pending"] and found["kind"] == kind else None

    def _paused_errors(self, novel_id: str, items: list[dict], scopes: list[str]) -> list[dict]:
        """流程停在出错暂停的范围，各补一项 flow_error（只给页面，不写进记忆）：出错时的红色报错不进记忆，
        作者离开页面再回来也要看得到它和「重试」。retry_text 是这个对话里作者最后一句话（重试就是带 retry 重发它），没有是空串。"""
        said = [i["text"] for i in items if i.get("role") == "user"]
        added = []
        for scope in scopes:
            paused = self._paused_as(novel_id, scope, "error")
            if paused is not None:
                data = {"scope": scope, "message": paused["message"], "retry_text": said[-1] if said else ""}
                added.append({"role": "event", "event": "flow_error", "data": data})
        return added

    def _mark_live_drafts(self, novel_id: str, items: list[dict], scopes: list[str]) -> list[dict]:
        """给历史里每个 flow_draft 补 live 和 saved（原地改），返回要补在末尾的项。
        saved：这一步最后一版、已不再等作者，而且它之后作者在这个对话里点的第一个按钮是「存下」（不是跳过）。
        scopes 是要查的流程范围（见 _flow_scopes）。
        一个范围里只有最后一版、且和流程现在停着的那一版（步骤、改稿次数、稿内容）都对得上才 live；
        流程停在看稿、最后一版却对不上（或这个对话里没有）时，按流程现在的内容补一项（只给页面，不写进记忆）。"""
        drafts = [i for i in items if i.get("event") == "flow_draft"]
        last: dict[str, dict] = {}
        for item in drafts:
            item["data"] = {**item["data"], "live": False}
            last[item["data"]["scope"]] = item
        added = []
        for scope in scopes:
            paused = self._paused_as(novel_id, scope, "review")
            if paused is None:
                continue
            live = opening.flow_draft_data(paused)
            item = last.get(scope)
            if item is not None and all(item["data"][k] == live[k] for k in ("task", "revisions", "docs")):
                item["data"]["live"] = True
            else:
                added.append({"role": "event", "event": "flow_draft", "data": {**live, "live": True, "saved": False}})
        last_of_step = {
            (i["data"]["scope"], i["data"]["task"]): n for n, i in enumerate(items) if i.get("event") == "flow_draft"
        }
        for item in drafts:
            item["data"]["saved"] = False
        for n in last_of_step.values():
            data = items[n]["data"]
            moves = (_pressed("save"), _pressed("skip_step"))  # 中间聊过的话不算，只看之后点的第一个按钮
            pressed = next((m["text"] for m in items[n + 1 :] if m.get("role") == "user" and m["text"] in moves), None)
            data["saved"] = not data["live"] and pressed == _pressed("save")
        return added

    def _opening_session(self, novel_id: str, session: dict) -> bool:
        """这个对话是不是在开书的世界观页开的普通对话（推演和别的页面的不算）。"""
        svc = self._service
        return not session["deduce"] and session["started_on"] == WORLD and is_opening(svc.root, novel_id, svc.steps)

    def forget(self, novel_id: str, session_id: str) -> None:
        """清掉一个对话的聊天记忆。删对话时调；删书不用调（聊天库在书目录里，随书一起没了）。"""
        with self._saver(novel_id) as saver:
            saver.delete_thread(self._thread_id(novel_id, session_id))
