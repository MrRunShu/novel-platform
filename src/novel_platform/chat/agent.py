"""聊天 agent：作者在右边和它说话。它自己讨论、改内容，出成品的大活用工具交给后台去做（见 tools、work_tools）。

全书一份系统提示词、一套工具，从头到尾一字不变，历史只往后加：换页、换阶段，变的只有跟着作者那句话带过去的
（他在哪一页、这一页的材料里变了的几块、这一轮要做的事）。正有事在问他、或有草稿等他定时，这句话先由程序过一遍（见 todo）。

一本书有多个对话（chat_sessions 表存名字等元数据），每个对话的消息记在它自己的会话文件里（见 storage/transcript.py），重启还在。
对话和页面是两回事：页面（page_scope，见 page.py）随每句话带来，对话决定接着哪段记忆。模型每次发送时现取，一轮怎么跑见 loop.py。
每一轮算在作者那一句话头上（storage/turns.py）：AI 改的东西、从这句话开始的大活写的东西，都能按句退回；推演不跟着退。
聊天内容不进写作输入：写章、起草的输入从库里拼，不读这里的消息；要起草时他那句话由程序带过去（见 work_tools）。

事件 {'event': 名, 'data': {...}}：
  notice {uuid, why, count, text, review_id}（不是作者说的话，是程序为他刚做的事请 AI 回一次，只在最前面）；
  token {text}；working {tool}（模型刚开始产出某个工具调用，只带工具名，每个调用一次，在工具结果事件之前）；changed {change_id, ref, summary}；
  proposed {points}（提了要作者点头的东西：刷新待处理）；
  started {job_id, kind, label}（一件大活开始了，进度从后台活的事件流看）；
  card {type, title, options, ..., id}（问作者一件事，回答时带上 id；随后是 done）；
  skill_read {names}（搜过写作技巧：历史里只显示一行小字，不含技巧原文）；
  skill_used {names, chosen?}（AI 用上了作者装的哪几个 Skill；chosen 是作者嘴上指定的那一个 {id, name}）；
  skill_off {names, why}（他指定过的、这本书加载了的 Skill 后来停用、删掉了，没有用上）；
  stopped {}（作者点了停止，随后是 done）；context_summarized {}（较早的对话刚被压缩成摘要）；
  done {pending}；error {message}（出错就以它结束，没有 done）。
不在回复里、由程序随时放进历史的几种（tell）：report（一件大活做完的交代，见 reports）、done（答过的一件待处理）、
rule（作者说的「不要」记成了什么）；unclear（看不出他嫌的是哪一处，只给 AI 看）。放进去时这本书的事件流里有一个 chat {session_id}。

回复在后台线程里跑（见 running.py）：事件流断开不等于停止，停止只走 stop()。对话太长时怎么压缩见 compress.py，记忆怎么还原成页面历史见 memory.py。
"""

import json
import logging
import threading
import time
import uuid
import weakref
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import cached_property, partial
from typing import TYPE_CHECKING

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import ValidationError

from novel_platform import inbox
from novel_platform.chat import compress, loop, memory, notices, todo
from novel_platform.chat import page as pages
from novel_platform.chat.notices import Notice
from novel_platform.chat.page import Page
from novel_platform.chat.reports import chapter_row, report_of, written
from novel_platform.chat.running import RunningReply
from novel_platform.chat.skill_tools import CHAT_ROLE, also_note, off_note, skill_tools
from novel_platform.chat.tools import build_tools, question_card
from novel_platform.chat.work_tools import ToolContext
from novel_platform.errors import Conflict, InputTooLong, InvalidInput, NovelPlatformError
from novel_platform.llm import context, trace
from novel_platform.llm.client import EMPTY_REPLY, ask, call_failed, load_prompt, skills_blamed
from novel_platform.llm.models import Task
from novel_platform.llm.parsing import parse_title
from novel_platform.llm.usage import block_tag, estimate_tokens
from novel_platform.stopping import Stopped, stop_on
from novel_platform.storage import (
    activity,
    card_names,
    changes,
    chat_sessions,
    drafts,
    novels,
    page_edits,
    refs,
    transcript,
    turns,
)
from novel_platform.userskills import chosen
from novel_platform.userskills.book import AUTHOR
from novel_platform.userskills.offer import Offer
from novel_platform.writing import reviewing

if TYPE_CHECKING:
    from novel_platform.service import Service

_BLOCK = "聊天"
_PROMPT = CHAT_ROLE
_HISTORY_EVENTS = (
    "changed",
    "started",
    "skill_read",
    "skill_used",
    "skill_off",
    "asked",
    "confirm",
)  # 刷新页面后还要看到的事件
_TITLE_SOURCE_MAX = 500  # 起名只看第一句话的前这么多字
_STOP_WAIT = 10.0  # 删书前最多等正在进行的回复这么多秒
_EMPTY_AFTER_ANSWER = "模型返回了空内容。你的回答已经记下了，接着说一句就能继续"
_LET_GO_SECONDS = 2.0  # 审核停下以后，最多再等这么久它放手
_STALE_CARD = "这张卡已经过时了（在别处答过，或换了新的卡），请看现在的这一张"

_CARRIED = "edits"  # 记在作者那句话（或回答）上：随它带去了哪几处最近的改动
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Said:
    """作者说的一句话，和他随这句话给的东西。"""

    message: HumanMessage  # 记进会话文件的那一条；材料要到开跑时才拼进去
    picked: tuple[str, str] | None = None  # 选中的对象 (ref, 内容)
    quote: tuple[str, str] | None = None  # 引用的一段 (ref, 原文)
    notes: tuple[tuple[str, str], ...] = ()  # 补充说明 (标签, 说明)
    notice: Notice | None = None  # 不是他说的话，是程序为他刚做的事请 AI 回一次

    @property
    def text(self) -> str:
        return self.message.additional_kwargs["chat"]["text"]

    @property
    def skills(self) -> list[dict]:
        """他这句话指定用哪几个 Skill [{id, name}]。"""
        return self.message.additional_kwargs["chat"].get(chosen.KEY, [])


@dataclass(frozen=True)
class _Answer:
    """作者对停着的那张卡的回答。message 是记下来的 ask_user 的结果；它的 id 就是回答那一行：回答之后 AI 写的东西
    记在它头上（分叉后两边共有提问那句，记在那句上就退不掉）。skills 是引出这张卡的那句话指定的。"""

    message: ToolMessage
    skills: tuple[dict, ...] = ()


def _event(name: str, **data) -> dict:
    return {"event": name, "data": data}


def _parse_quote(quote: object) -> tuple[str, str] | None:
    if quote is None:
        return None
    if not isinstance(quote, dict) or not isinstance(quote.get("text"), str) or not quote["text"].strip():
        raise InvalidInput("quote 要有 ref 和非空的 text")
    refs.parse_ref(quote.get("ref"))
    return quote["ref"], quote["text"]


def _answer_words(card: dict, key: str, text: str) -> str:
    """作者在卡上答了什么；跳过是空串。"""
    options = {x["key"]: x["text"] for x in card["options"]}
    if key == "skip":
        return ""
    if key == "own" and text:
        return text
    if key not in options:
        raise InvalidInput("请选一项，或写上你自己的回答")
    return "，".join(filter(None, [options[key], text]))


class ChatManager:
    def __init__(self, service: "Service") -> None:
        self._service = service
        self._lock = threading.Lock()
        self._busy: dict[str, RunningReply] = {}  # 正在发送或恢复的 thread id -> 这次回复（也就是占位）
        # 回复 -> thread id。当场停掉的回复占位已经放了，后台线程却可能还没退出，删书时要靠这份账等它
        self._held: dict[str, list[dict]] = {}  # 正在拼作者那句话的对话 -> 这期间要放进去的行，等那句话记下再放
        self._replies: weakref.WeakKeyDictionary[RunningReply, str] = weakref.WeakKeyDictionary()

    # ---- 对话 ----

    def _check_session(self, novel_id: str, session_id: str) -> dict:
        """对话必须存在（小说不存在、对话不存在都报 NotFound）。"""
        return chat_sessions.get(self._service.root, novel_id, session_id)

    @staticmethod
    def _thread_id(novel_id: str, session_id: str) -> str:
        return f"{novel_id}:chat:{session_id}"

    def create_session(self, novel_id: str, *, started_on: str) -> dict:
        """新开一个对话。started_on 是作者此刻所在的页面范围，只用来在列表里写「在哪个页面开始的」。"""
        self._page(novel_id, started_on)
        return chat_sessions.create(self._service.root, novel_id, started_on=started_on)

    def is_busy(self, novel_id: str, session_id: str) -> bool:
        with self._lock:
            return self._thread_id(novel_id, session_id) in self._busy

    def _claim(self, thread_id: str, leaves_mark: bool = True) -> RunningReply:
        with self._lock:
            if thread_id in self._busy:
                raise Conflict("这个对话正在回复，请等它结束，或先停止。")
            reply = self._busy[thread_id] = RunningReply(leaves_mark)
            self._replies[reply] = thread_id
            return reply

    def _release(self, thread_id: str, reply: RunningReply) -> None:
        """重复调用无妨；只放自己的占位：旧回复结束得晚时，不能把后来者的占位放掉。"""
        if reply.finalizer is not None:
            reply.finalizer.detach()
        with self._lock:
            if self._busy.get(thread_id) is reply:
                del self._busy[thread_id]

    def _page(self, novel_id: str, page_scope: str) -> Page:
        """形状和对象都在入口查一次：小说、卷、卡不存在报 NotFound。"""
        page = pages.parse(page_scope)
        pages.check(self._service, novel_id, page)
        return page

    # ---- 程序放进对话的 ----

    def tell(self, novel_id: str, event: str, data: dict) -> bool:
        """往作者最近在用的那个对话里放一行。一个对话都没有就算了，返回 False。"""
        sessions = chat_sessions.list_sessions(self._service.root, novel_id)
        if not sessions:
            return False
        session_id = sessions[0]["id"]  # 最近用过的排最前
        row = {"uuid": str(uuid.uuid4()), "event": event, "data": data}
        with self._lock:
            held = self._held.get(self._thread_id(novel_id, session_id))
            if held is not None:
                held.append(row)
                return True
        self._put(novel_id, session_id, row)
        return True

    def _put(self, novel_id: str, session_id: str, row: dict) -> None:
        transcript.record(self._service.root, novel_id, session_id, row)
        self._service.jobs.feed(novel_id).publish("chat", {"session_id": session_id})

    def report(self, novel_id: str, job: dict, following: dict | None = None) -> None:
        """一件大活做完了，把交代放进对话。following 是下一步（见 next_step），写在交代后面，等作者点。"""
        if said := report_of(self._service, novel_id, job):
            onward = {"next": following} if following else {}
            self.tell(novel_id, "report", {"kind": job["kind"], **said, **onward})

    def chapter_written(self, novel_id: str, done: dict) -> None:
        """一路往下写的时候，每写完一章留一行。done 是写章的活 detail.done 里的一项。"""
        row = chapter_row(done)
        told = {"kind": "write", "title": f"写好了{row.pop('text')}", **row, **written(self._service, novel_id, [done])}
        self.tell(novel_id, "report", told)

    # ---- 给模型的 ----

    @cached_property
    def _fixed_tokens(self) -> int:
        """每次调用在对话以外占多少 token：系统提示词和工具说明，全书都一样。"""
        shown = json.dumps(
            loop.defined(build_tools(ToolContext(self._service, "", Page(pages.WORLD)))), ensure_ascii=False
        )
        return estimate_tokens(load_prompt(_PROMPT)) + estimate_tokens(shown)

    def _skill_tokens(self, offer: Offer) -> int:
        """这一轮带的 Skill 在对话以外又占多少：临时加上的一段，和取它的工具。没有是 0。"""
        tools = skill_tools(ToolContext(self._service, "", Page(pages.WORLD), offer=offer))
        shown = json.dumps(loop.defined(tools), ensure_ascii=False) if tools else ""
        return estimate_tokens(
            context.joined(offer.section(_PROMPT), also_note(offer, self._service.skills))
        ) + estimate_tokens(shown)

    def _with_skills(self, novel_id: str, budget: compress.Budget) -> compress.Budget:
        """不在回话的时候算：把这本书带着的 Skill 也算进去。只算，不记、不说。"""
        try:
            offer = self._service.book_skills.offer(novel_id, quiet=True)
            return replace(budget, fixed=budget.fixed + self._skill_tokens(offer))
        except NovelPlatformError:  # Skill 的清单坏了：不为它看不了历史、压缩不了
            return budget

    def _budget(self) -> compress.Budget:
        """聊天回复能用多少，Skill 占的没算在内；没有能用的模型时抛 LLMError。"""
        limits = self._service.models.info(Task.CHAT)
        name = f"{limits.provider}/{limits.model}"
        return compress.Budget(limits.compact_at, limits.full_at, self._fixed_tokens, name)

    @contextmanager
    def _his_words_first(self, novel_id: str, session_id: str) -> Iterator[list[dict]]:
        """作者那句话要过一遍、拼好才记下。这期间程序要放进这个对话的行（替他答上的、刚做完的）先攒着，
        等出去时再放，排在他那句话后面。给出攒着的那几行。"""
        thread_id, held = self._thread_id(novel_id, session_id), []
        with self._lock:
            self._held[thread_id] = held
        try:
            yield held
        finally:
            with self._lock:
                del self._held[thread_id]
            for row in held:
                self._put(novel_id, session_id, row)

    def _compose(
        self,
        novel_id: str,
        page: Page,
        said: _Said,
        earlier: list,
        records: dict[str, list[dict]],
        held: list[dict],
        reply: RunningReply,
    ) -> None:
        """程序先把这句话过一遍，再把这一轮要带的东西拼进去，原地改 said.message（停止时记下的也是改过的这一份）。
        存进记忆后不再变：之后每次请求都是这一次原样在后面接新内容。"""
        last_reply = next((m.text for m in reversed(earlier) if isinstance(m, AIMessage) and m.text.strip()), "")
        if said.notice:  # 他没有说话：不能拿去当他对哪一问的回答
            to_do = said.notice.todo
        else:
            to_do = todo.before_reply(self._service, novel_id, page, said.text, last_reply)
        edits, carried = self._carried(novel_id)
        beside = [said.notice.beside] if said.notice else []
        waiting = inbox.listing(self._service, novel_id)
        had = memory.materials(earlier)
        now = pages.material(self._service, novel_id, page, waiting)
        fresh = {k: v for k, v in now.items() if v != had.get(k)}
        shown = {k: context.changed_rows(had[k], v) if k in had else v for k, v in fresh.items()}
        # 过这句话的时候程序又放进来的也算：刚替他答上的、刚做完的
        spoke = max((i for i, m in enumerate(earlier) if isinstance(m, HumanMessage)), default=0)
        told = earlier[spoke].additional_kwargs.get("told", ()) if earlier else ()
        before = [] if any(isinstance(m, HumanMessage) for m in earlier) else records.get("", [])
        since = [*before, *(x for m in earlier[spoke:] for x in records.get(m.id, ()) if x["uuid"] not in told), *held]
        if question := todo.unclear(since):
            to_do = f"{to_do}\n{question}" if to_do else todo.HEAD + question
        content = context.chat_input(
            where=pages.where(self._service, novel_id, page, waiting),
            blocks=[*shown.values(), *beside],
            picked=said.picked,
            quote=said.quote,
            notes=said.notes,
            since=list(filter(None, map(_happened, self._named(novel_id, since)))),
            edits=edits,
            text="" if said.notice else said.text,
            todo=to_do,
        )
        reply.before_model()  # 期间作者点了停止：不改，停止记下的是原样的这句话
        message = said.message  # 算好了一起换上，和停止之间的空档尽量小
        message.content = content
        message.additional_kwargs = {
            **message.additional_kwargs,
            "material": fresh,
            "changed_only": [k for k in fresh if shown[k] != fresh[k]],
            "told": [x["uuid"] for x in held],
            _CARRIED: carried,
        }

    def _window(
        self,
        novel_id: str,
        session_id: str,
        model,
        budget: Callable[[], compress.Budget],
        skills: Callable[[], str],
        reply: RunningReply,
        config: dict,
    ):
        """loop.run 的 window：太长就压缩（边界记进会话文件），再临时带上 skills 给的那一段。只改交给模型的那份。
        budget 每次现算：作者嘴上指定了一个，这一轮后面占的就不一样了。"""
        root = self._service.root
        # 总结也是这一轮的调用：用量、掐断、轨迹跟着走
        summarize = compress.summarizer(
            model.with_config(callbacks=config["callbacks"], metadata={trace.SESSION_KEY: session_id}), budget().full_at
        )

        def window(messages: list) -> tuple[list, bool]:
            cache = transcript.branch(root, novel_id, session_id).compaction
            shown, new = compress.fit(messages, cache, summarize, budget())
            if new:
                reply.write(lambda: transcript.compacted(root, novel_id, session_id, new))
            return memory.with_section(shown, skills()), bool(new)

        return window

    def _turn_id(self, novel_id: str, session_id: str, human: HumanMessage, reply: RunningReply) -> str:
        """作者这一轮的改动记在哪个 id 头上：新话就是它自己。重试时那句话早已记过、分叉后两边共有，
        记在它头上就退不掉，所以在这个对话里另记一行请求、记在那一行头上。"""
        if all(m.id != human.id for m in self._recorded(novel_id, session_id)):
            return human.id
        line_id, root = str(uuid.uuid4()), self._service.root
        reply.write(lambda: transcript.action(root, novel_id, session_id, line_id, "POST", "重试"))
        return line_id

    def _run(
        self,
        novel_id: str,
        page: Page,
        session: dict,
        thread_id: str,
        turn: _Said | _Answer,
        reply: RunningReply,
        name_from: str | None,
    ) -> Iterator[dict]:
        """跑一轮并翻译成事件；turn 是作者新说的话（重试时是记过的那一句），或对卡的回答。
        出错变成 error 事件，不抛（流已经开始，抛出去客户端只会看到断开）。
        name_from 是这个对话还没有名字时作者的第一句话：这一轮正常结束就用它异步起名。"""
        if reply.dead:  # 还没开跑就被停了，stop() 已经收好尾
            return
        pending = None
        try:
            if isinstance(turn, _Answer):
                turn_id = turn.message.id
            else:
                turn_id = self._turn_id(novel_id, session["id"], turn.message, reply)
            with activity.working(novel_id), turns.during(session["id"], turn_id), chosen.scope(turn.skills):
                try:
                    pending, produced = yield from self._turn(novel_id, page, session, turn, reply)
                    if not (produced or pending or reply.stopped):
                        said = isinstance(turn, _Said)  # 说话能重试，回答卡不能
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
            activity.start(novel_id, partial(self._name, novel_id, session["id"], name_from), "chat-title")
        yield _event("done", pending=pending is not None)

    def _turn(self, novel_id: str, page: Page, session: dict, turn: _Said | _Answer, reply: RunningReply):
        """把作者这一轮给的记进会话文件，再跑聊天循环。返回同 loop.run。"""
        root, session_id = self._service.root, session["id"]

        def history() -> list:
            return memory.messages_of(transcript.branch(root, novel_id, session_id).messages)

        def record(message) -> None:  # 停止时已经当场收尾的回复，什么都不再记
            reply.write(lambda: transcript.append(root, novel_id, session_id, message))

        model, limits = self._service.models.get(Task.CHAT), self._budget()
        offer = self._service.book_skills.offer(novel_id)
        now = limits  # 最近一次调用按多少算的

        def budget() -> compress.Budget:
            nonlocal now
            now = replace(limits, fixed=limits.fixed + self._skill_tokens(offer))
            return now

        usage, tracer = self._service.callbacks_for(novel_id, model)
        seen = self._drafts(novel_id)  # 他发话时摆着的；以后换过的那一份他没看过
        config = {
            "tags": [block_tag(_BLOCK)],
            "metadata": {trace.SESSION_KEY: session_id, **trace.labels(_PROMPT, [block_tag(_BLOCK)])},
            # 掐断用的放在轨迹前：它拦下一次调用时，轨迹还没开始记。
            # 用量放在它前面：它在某一块上掐断时，后面的回调收不到那一块，上面带的用量就丢了
            "callbacks": [usage, reply.model_guard(), tracer],
        }
        before = transcript.branch(root, novel_id, session_id)
        earlier = memory.messages_of(before.messages)
        said = (turn.text, turn.quote[1] if turn.quote else "") if isinstance(turn, _Said) else (turn.message.text, "")
        notice = turn.notice if isinstance(turn, _Said) else None
        if isinstance(turn, _Answer):
            edits, carried = self._carried(novel_id)
            if edits:
                turn.message.content = f"{turn.message.text}\n\n{edits}"
                turn.message.additional_kwargs[_CARRIED] = carried
            record(turn.message)
            yield from turn.message.artifact
        elif all(m.id != turn.message.id for m in earlier):  # 重试时那句话已经在记忆里，照原样接着
            with self._his_words_first(novel_id, session_id) as held:
                self._compose(novel_id, page, turn, earlier, before.records, held, reply)
                record(turn.message)
        if notice:
            yield _event("notice", uuid=turn.message.id, **notice.shown)
        heard = False  # AI 这一轮回过了没有

        def record_reply(message) -> None:
            nonlocal heard
            if isinstance(message, AIMessage):
                message.additional_kwargs["spent"] = now.spent()
            record(message)
            if isinstance(message, AIMessage) and not heard and not reply.dead:
                heard = True
                self._read(novel_id, turn.message.id, history())

        words = "" if notice else said[0]
        off = off_note(self._service.skills, words)

        def skills() -> str:
            return context.joined(offer.section(_PROMPT), also_note(offer, self._service.skills), off)

        try:
            return (
                yield from loop.run(
                    model,
                    build_tools(
                        ToolContext(
                            self._service,
                            novel_id,
                            page,
                            words,
                            said[1],
                            may_act=reply.start_tool,
                            seen=seen,
                            offer=offer,
                            only_propose=notice is not None,
                        )
                    ),
                    load_prompt(_PROMPT),
                    history=history,
                    window=self._window(novel_id, session_id, model, budget, skills, reply, config),
                    record=record_reply,
                    reply=reply,
                    config=config,
                    offer=offer,
                )
            )
        except Exception as exc:
            failed = exc if isinstance(exc, NovelPlatformError) else call_failed(exc)
            if isinstance(failed, InputTooLong):
                with skills_blamed(offer):
                    raise failed from exc
            raise

    def _carried(self, novel_id: str) -> tuple[str, list[str]]:
        """见 notices.carried。写不出来就这一次不带，照样回他的话。"""
        try:
            return notices.carried(self._service, novel_id)
        except Exception:
            _log.warning("没写成他最近改了什么", exc_info=True)
            return "", []

    def _read(self, novel_id: str, turn_id: str, messages: list) -> None:
        """AI 真的回了：随这句话（重试时是记过的那一句）带去的改动算读过。记不成就当没读，不连累这次回复。"""
        try:
            sent = next(m for m in messages if m.id == turn_id).additional_kwargs.get(_CARRIED, [])
            if sent and page_edits.mark_read(self._service.root, novel_id, sent, turn_id):
                self._service.jobs.feed(novel_id).publish("edits", {})
        except Exception:
            _log.warning("没记成 AI 读到了哪些改动", exc_info=True)

    def _drafts(self, novel_id: str) -> frozenset[str]:
        with novels.session(self._service.root, novel_id) as s:
            return frozenset(x["id"] for x in drafts.waiting(s))

    def _record_stop(self, novel_id: str, thread_id: str, reply: RunningReply) -> None:
        """把停止记进记忆：补上还没来得及记下的作者的话和对卡的回答，最后一条标明在这里停了。"""
        root, session_id = self._service.root, thread_id.rsplit(":", 1)[-1]
        recorded = transcript.branch(root, novel_id, session_id).messages
        known = {m.id for m in recorded}

        def append(message) -> None:
            transcript.append(root, novel_id, session_id, message)

        if reply.human is not None and reply.human.id not in known:
            append(reply.human)
        if reply.answered is not None:
            card_id, answer = reply.answered
            waiting = memory.interrupts_of(recorded)
            if waiting and waiting[0] == card_id:
                append(answer)
        partial_id, partial = reply.partial
        if partial_id in known:  # 那段话已经完整记下了，停止标记里不重复
            partial = ""
        append(memory.stopped_message(partial))
        trace.record(root, novel_id, "stop", session=session_id, partial=partial)

    def _name(self, novel_id: str, session_id: str, first_text: str) -> None:
        """按作者的第一句话给对话起名；名字已经有了就不动。失败不报错：名字留空，前端显示「新对话」。"""
        try:
            # 这里是另起的线程，认不出是哪个对话，要明说：轨迹才放进这个对话的文件夹
            model = self._service.model_for(novel_id, Task.CHAT, trace.Job("聊天起名", session_id))
            title = ask(
                model, "chat_title", first_text[:_TITLE_SOURCE_MAX], parse_title, format_retries=1, block="聊天起名"
            )
            chat_sessions.set_title(self._service.root, novel_id, session_id, title, only_if_empty=True)
            self._service.jobs.feed(novel_id).publish("chat", {"session_id": session_id})
        except Exception:
            _log.info("聊天起名没成", exc_info=True)

    def _start(
        self,
        novel_id: str,
        page: Page,
        session: dict,
        turn: _Said | _Answer,
        name_from: str | None = None,
        answered: tuple[str, ToolMessage] | None = None,
        first: Callable[[], None] = lambda: None,
    ) -> Iterator[dict]:
        """占住这个对话再返回事件流；流没被迭代就被丢掉时回复不会开跑，所以另外登记一次释放。
        first 是占住以后、开跑以前要做的：对话正忙被拒绝的那句，什么都不该留下。"""
        human = turn.message if isinstance(turn, _Said) else None
        thread_id = self._thread_id(novel_id, session["id"])
        reply = self._claim(thread_id)
        try:
            first()
        except BaseException:
            self._release(thread_id, reply)
            raise
        reply.answered, reply.human = answered, human
        events = reply.follow(novel_id, self._run(novel_id, page, session, thread_id, turn, reply, name_from))
        reply.finalizer = weakref.finalize(events, self._release, thread_id, reply)
        reply.finalizer.atexit = False
        return events

    # ---- 对外 ----

    def _recorded(self, novel_id: str, session_id: str) -> list:
        """会话文件当前这一支记下的消息（没补半截的工具调用）。"""
        return transcript.branch(self._service.root, novel_id, session_id).messages

    def _waiting_card(self, recorded: list) -> tuple[str, dict] | None:
        """停着等作者的卡 (调用 id, 给页面的卡)；卡的 id 是弹它那条回复的 id，回答时带回来，认得出答的是哪张。"""
        waiting = memory.interrupts_of(recorded)
        if waiting is None:
            return None
        message_id, call = waiting
        try:
            return call["id"], {**question_card(call["args"]), "id": message_id}
        except (InvalidInput, ValidationError, KeyError):
            return None  # 参数不成一张卡（没走到校验就断了）：当没弹过

    def send(
        self,
        novel_id: str,
        session_id: str,
        page_scope: str,
        text: str,
        quote: dict | None = None,
        modifier: dict | None = None,
        notes: list[tuple[str, str]] | None = None,
        *,
        retry: bool = False,
        skills: Sequence[str] = (),
    ) -> Iterator[dict]:
        """作者在 page_scope 这个页面上、对 session_id 这个对话说一句话。入口校验和占位在调用时就做完
        （路由因此能在开流前返回 400/404/409），之后才开始迭代。
        quote 是 {ref, text}，modifier 是 {ref}，notes 是 [(标签, 说明)]（路由已校验长度），只给这一轮的模型看。
        对话里还停着一张问题卡时不拦着：那张卡按没回答处理（卡不挡路）。
        retry 为真是"重试"：从已经记下的那句话接着跑，不再追加一条。
        skills 是他打「/」指定的几个 Skill 的 id：这一句和它引出的活说明是他指定的，也从此归这本书；停用、删掉的抛 InvalidInput。重试时照记下的那句话，不看它。"""
        session, page = self._check_session(novel_id, session_id), self._page(novel_id, page_scope)
        said = self._said(novel_id, text, quote, modifier, notes or [])
        picked = [{"id": x} for x in dict.fromkeys(skills)]
        if len(picked) > chosen.MOST:
            raise InvalidInput(f"一句话最多指定 {chosen.MOST} 个 Skill（现在 {len(picked)} 个），请删掉几个再发")
        if retry:
            recorded = memory.messages_of(self._recorded(novel_id, session_id))
            if (known := memory.retried_message_id(recorded, said.text)) is not None:
                said.message.id = known  # 记过的那一句：接着它跑，不再记一条
                # 那时已经加载过，不再加载；后来停用、去掉了的，这一轮里跟他说一声，照样回话
                said.message.additional_kwargs["chat"][chosen.KEY] = memory.skills_of(recorded)
                picked = []
        found = [self._service.skills.pick(**x) for x in picked]
        if found:
            said.message.additional_kwargs["chat"][chosen.KEY] = found

        def load() -> None:
            for x in found:
                self._service.book_skills.load(novel_id, x["id"], AUTHOR)

        chat_sessions.touch(self._service.root, novel_id, session_id)  # 先于 _start：touch 失败时不会留下占位
        return self._start(novel_id, page, session, said, name_from=None if session["title"] else text, first=load)

    def respond(
        self, novel_id: str, session_id: str, page_scope: str, why: str, review_id: str = ""
    ) -> Iterator[dict] | None:
        """作者在页面上做完一件事，AI 主动回他一次（见 notices），事件流同 send，最前面多一个 notice。没有可说的是 None。
        正在回话、有大活在跑、停着一张问题卡时是 Conflict：不替他把那张卡当成不答。
        上一次没回成、他又点的，接着原来那一行，不再记一条。"""
        session, page = self._check_session(novel_id, session_id), self._page(novel_id, page_scope)
        if why not in notices.WHY:
            raise InvalidInput("没有这种要回的事")
        prefix = self._thread_id(novel_id, "")
        with self._lock:
            talking = any(x.startswith(prefix) for x in self._busy)
        if talking or self._service.jobs.running(novel_id):
            raise Conflict("正在忙别的，等它做完再说")
        recorded = memory.messages_of(self._recorded(novel_id, session_id))
        if self._waiting_card(self._recorded(novel_id, session_id)):
            raise Conflict("正有一件事在问他，等他答了再说")
        notice = notices.look(self._service, novel_id, why, review_id)
        if notice is None:
            return None
        chat = {"text": notice.text, "quote": None, "modifier": None, "notice": notice.shown}
        message = HumanMessage(notice.text, additional_kwargs={"chat": chat}, id=str(uuid.uuid4()))
        last = recorded[-1] if recorded else None
        again = last is not None and transcript.notice_of(last) == notice.shown  # 同样的话上次说过，没回成
        if again and set(self._carried(novel_id)[1]) == set(last.additional_kwargs.get(_CARRIED, [])):
            message.id = last.id
        chat_sessions.touch(self._service.root, novel_id, session_id)
        return self._start(novel_id, page, session, _Said(message, notice=notice))

    def _said(self, novel_id: str, text: str, quote: object, modifier: object, notes: list[tuple[str, str]]) -> _Said:
        """作者原话、引用、选中的对象记在 additional_kwargs 里给 history 用。"""
        if not isinstance(text, str) or not text.strip():
            raise InvalidInput("消息不能为空")
        quoted, picked = _parse_quote(quote), None
        if modifier is not None:
            ref = modifier.get("ref") if isinstance(modifier, dict) else None
            picked = (ref, refs.read_ref(self._service.root, novel_id, ref))
        shown = {
            "text": text.strip(),
            "quote": {"ref": quoted[0], "text": quoted[1]} if quoted else None,
            "modifier": picked[0] if picked else None,
        }
        # id 现在就定：重试、停止时要按它认出这一句
        message = HumanMessage(text.strip(), additional_kwargs={"chat": shown}, id=str(uuid.uuid4()))
        return _Said(message, picked, quoted, tuple(notes))

    def answer(
        self, novel_id: str, session_id: str, page_scope: str, *, card_id: str, key: str, text: str = ""
    ) -> Iterator[dict]:
        """回答当前停着的问题卡：key 是选项的 key、own（自己写，字在 text）或 skip，和待处理是同一种回答。
        page_scope 是回答时作者所在的页面；card_id 是页面上那张卡的 id：和现在停着的对不上就拒绝（另一个标签页里的旧卡）。"""
        session, page = self._check_session(novel_id, session_id), self._page(novel_id, page_scope)
        recorded = self._recorded(novel_id, session_id)
        waiting = self._waiting_card(recorded)
        if waiting is None or waiting[1]["id"] != card_id:
            raise Conflict(_STALE_CARD)
        call_id, card = waiting  # 和 history 给页面的是同一张
        words = _answer_words(card, key, text.strip())  # 先校验再记：坏值不能进记忆
        told = f"作者的回答：{words}" if words else "作者没有选，让你定。"
        skills, lost = self._service.book_skills.sort_out(novel_id, memory.skills_of(recorded))
        for x in lost:  # 不挡着他答：当没指定，说一声
            told += f"\n（他前面指定的 Skill「{x['name']}」{x['why']}，这次没有用上，跟他说一声。）"
        events = [_event("skill_off", names=[x["name"]], why=x["why"]) for x in lost]
        self._service.book_skills.note_told(novel_id, lost)
        note = ToolMessage(
            told,
            tool_call_id=call_id,
            name=memory.ASK_TOOL,
            artifact=[_event("asked", title=card["title"], answer=words or inbox.SKIPPED), *events],
            id=str(uuid.uuid4()),
        )
        turn = _Answer(note, tuple({"id": x["id"], "name": x["name"]} for x in skills))
        return self._start(novel_id, page, session, turn, answered=(card_id, note))

    def stop(self, novel_id: str, session_id: str) -> dict:
        """停掉这个对话正在进行的回复。返回 {stopped: 有没有停到东西, busy: 是否还在收尾（有个工具正在做，做完才停）}。"""
        self._check_session(novel_id, session_id)
        thread_id = self._thread_id(novel_id, session_id)
        with self._lock:
            reply = self._busy.get(thread_id)
        verdict = self._stop(novel_id, thread_id, reply) if reply else "no"
        return {"stopped": verdict != "no", "busy": verdict == "later"}

    def stop_novel_and_wait(self, novel_id: str) -> None:
        """停掉这本书所有对话正在进行的回复，并等后台线程退出：它们还在往书目录里写，Windows 上会让书删不掉。
        等了 _STOP_WAIT 秒还没退出（工具没做完）就报错。"""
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
                if reply.leaves_mark:
                    self._record_stop(novel_id, thread_id, reply)
            finally:
                self._release(thread_id, reply)
                for event in (_event("stopped"), _event("done", pending=False), None):
                    reply.events.put(event)
        return verdict

    def history(self, novel_id: str, session_id: str) -> dict:
        """{'messages': 全部, 'pending': 卡 | None, 'busy': 是否正在回复, 'context_summarized': 较早的对话是否已压缩成摘要,
        'used_tokens': 大约占着多少 token 的上下文}。
        消息四种：{'role': 'user', text, quote, modifier}、{'role': 'notice', uuid, why, count, text, review_id}（程序请 AI 回一次的那一行）、{'role': 'assistant', text}、{'role': 'event', event, data}。
        会话文件有读不出的行时多一项 unreadable_lines: 几行。
        能撤的那一行 data 里有 change_id，撤掉了的带 undone；记录太早、已经清掉的不带 change_id。"""
        self._check_session(novel_id, session_id)
        busy = self.is_busy(novel_id, session_id)  # 先读：读完才结束的回复，页面再轮询一次就拿到了
        root = self._service.root
        recorded = transcript.branch(root, novel_id, session_id)
        messages = memory.messages_of(recorded.messages)
        items = self._named(novel_id, list(memory.history_items(messages, recorded.records, _HISTORY_EVENTS)))
        undone = changes.undone_among(root, novel_id, set(_change_ids(items)))
        waiting = self._waiting_card(recorded.messages)
        found = {
            "messages": [_with_undone(item, undone) for item in items],
            "pending": waiting[1] if waiting and not busy else None,
            "busy": busy,
            "context_summarized": recorded.compaction is not None,
            "used_tokens": self._used(novel_id, messages, recorded.compaction),
        }
        return {**found, "unreadable_lines": recorded.unreadable} if recorded.unreadable else found

    def _named(self, novel_id: str, rows: list[dict]) -> list[dict]:
        """程序放进对话的几行，标题和他的回答里的故事卡写成现在的名字。"""
        with novels.session(self._service.root, novel_id) as s:

            def shown(data: dict) -> dict:
                return data | {k: card_names.shown(s, data[k]) for k in ("title", "answer") if k in data}

            return [{**x, "data": shown(x["data"])} if x.get("event") in ("report", "done") else x for x in rows]

    def _used(self, novel_id: str, messages: list, cache: dict | None) -> int:
        """这个对话占着多少上下文；还没说过话是 0。"""
        if not messages:
            return 0
        try:
            budget = self._budget()
            budget = self._with_skills(novel_id, budget)
        except NovelPlatformError:  # 没有能用的模型、Skill 的清单坏了：历史照样要看得到
            budget = compress.Budget(0, 0, self._fixed_tokens)
        return compress.used_tokens(messages, cache, budget)

    def compact(self, novel_id: str, session_id: str) -> dict:
        """现在就把较早的对话压缩成摘要，不管用了多少。返回 {used_tokens: 现在的用量, stopped: 是不是中途停掉了}，
        停掉的什么都不变；正在回复、没有可压缩的都拒绝。"""
        self._check_session(novel_id, session_id)
        root, thread_id = self._service.root, self._thread_id(novel_id, session_id)
        claim = self._claim(thread_id, leaves_mark=False)  # 压缩期间这个对话不能发话
        try:
            recorded = transcript.branch(root, novel_id, session_id)
            messages, cache = memory.messages_of(recorded.messages), recorded.compaction
            model = self._service.model_for(novel_id, Task.CHAT, trace.Job("压缩对话", session_id))
            budget = self._with_skills(novel_id, self._budget())
            try:
                with stop_on(claim.cancelled):
                    new = compress.compact(messages, cache, compress.summarizer(model, budget.full_at), budget)
            except Stopped:
                return {"used_tokens": self._used(novel_id, messages, cache), "stopped": True}
            if new is None:
                raise InvalidInput("没有可以压缩的内容。")
            claim.write(lambda: transcript.compacted(root, novel_id, session_id, new))
            cache = cache if claim.dead else new
            return {"used_tokens": self._used(novel_id, messages, cache), "stopped": claim.dead}
        finally:
            self._release(thread_id, claim)

    def rewind(self, novel_id: str, session_id: str, turn_id: str) -> list[dict]:
        """退回到作者的某一句之前：这一支从那里接着，书里那之后 AI 改的东西还原。返回没退的清单（见 turns.rewind）。
        这本书还有 AI 的活在跑就拒绝；只剩审核在跑的，先停下它，退完自己接着审：不然写完一段的几分钟里退不了刚说的那句。别的对话当前这一支里也有的句子（分叉前共有的）不撤书里的改动，列在清单里。"""
        self._check_session(novel_id, session_id)
        root = self._service.root
        thread_id = self._thread_id(novel_id, session_id)
        claim = self._claim(thread_id, leaves_mark=False)  # 退回期间这个对话不能发话
        try:
            others = [s["id"] for s in chat_sessions.list_sessions(root, novel_id) if s["id"] != session_id]
            with self._reviews_paused(novel_id):
                return transcript.rewind(
                    root,
                    novel_id,
                    session_id,
                    turn_id,
                    shared_with=others,
                    undo=lambda turn_ids, shared: self._forget(novel_id, turn_ids, shared),
                )
        finally:
            self._release(thread_id, claim)

    def _forget(self, novel_id: str, turn_ids: set[str], shared: set[str]) -> list[dict]:
        kept = turns.rewind(self._service.root, novel_id, turn_ids, shared)
        with novels.session(self._service.root, novel_id) as s:
            page_edits.forget_reading(s, turn_ids)
        return kept

    @contextmanager
    def _reviews_paused(self, novel_id: str) -> Iterator[None]:
        running = self._service.jobs.running(novel_id)
        if not all(job.owner_id.startswith(reviewing.owner("")) for job in running):
            yield  # 还有别的活，反正退不了，不用停审核
            return
        with reviewing.paused(self._service, novel_id):
            if running:
                activity.wait_idle(novel_id, _LET_GO_SECONDS)
            yield

    def fork(self, novel_id: str, session_id: str, turn_id: str) -> dict:
        """从作者的某一句分叉：新对话带着那一句之前的全部，原对话和书的内容都不动。返回新对话。"""
        session = self._check_session(novel_id, session_id)
        root = self._service.root
        made = chat_sessions.create(root, novel_id, started_on=session["started_on"])
        try:
            transcript.fork(root, novel_id, session_id, turn_id, made["id"])
        except InvalidInput:
            chat_sessions.delete(root, novel_id, made["id"])
            raise
        return made


def _happened(row: dict) -> str:
    """程序放进对话的一行，说给 AI 听；不用说的是空串。"""
    data = row["data"]
    if row["event"] == "done":
        return f"他点了：{data['title']} → {data['answer']}"
    if row["event"] == "rule":
        return data["text"]
    return f"{data['title']}：{data.get('body', '')}".rstrip("：") if row["event"] == "report" else ""


def _change_ids(node: object) -> Iterator[str]:
    """一行历史里提到的改动编号，不管在哪一层。"""
    if isinstance(node, dict):
        if node.get("change_id"):
            yield node["change_id"]
        node = list(node.values())
    if isinstance(node, list):
        for x in node:
            yield from _change_ids(x)


def _with_undone(node: object, undone: dict[str, bool]) -> object:
    """带 change_id 的地方标上撤没撤；已经清掉、不能再撤的去掉 change_id。"""
    if isinstance(node, list):
        return [_with_undone(x, undone) for x in node]
    if not isinstance(node, dict):
        return node
    out = {k: _with_undone(v, undone) for k, v in node.items()}
    if "change_id" in out:
        taken_back = undone.get(out["change_id"])
        if taken_back is None:
            del out["change_id"]
        elif taken_back:
            out["undone"] = True
    return out
