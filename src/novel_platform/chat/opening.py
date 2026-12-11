"""固定步骤的聊天驱动：新书在世界观页走开书的几步，进卷页走「主线」「卷纲」两步（都是 flow/graph 那张流程图），聊天只是它的界面。

作者在聊天里说话或点按钮，这里把它翻译成对流程的回复，再把流程的结果翻译回聊天事件和聊天记忆：
  token {text}（AI 的话：回应、跳过固定问题的原因、要问的问题）
  flow_draft {scope, task, title, version, revisions, docs: [{name, text}], can_revise, preview?}
      （起草好了等作者看；version 是第几版（从 1 起），preview 只有卷页主线有，是给建议卡和线页面画节点的结构）
  step {step_id, title, index, total, phase, question, skipped, asked, followups, can_revise}
      phase 是 question / review / done；走完整张图时（done）多一项 next：世界观是进整卷的确认卡（next_step.world_done_card），卷是 None
流程出错（模型调用失败）变成抛出的 LLMError，由调用方发 error 事件；进度留在流程里，作者再说一句就重试。

流程本身不知道聊天：它的检查点在 flow.db，聊天记忆在 chat.db。两边的话由这里同时记进聊天记忆，
开书结束后的世界观页聊天才看得到之前的问答。
每一版稿都作为一条 AI 消息记下：稿原文和事件放在 additional_kwargs（shown 是给作者看的话，events 是 flow_draft 事件，
页面历史从这里还原），content 里只有话加一行「（起草了：……）」摘要，模型看不到稿全文（每改一次涨一份）。
同一版稿（draft_key 相同：讨论后回到看稿、停止后续跑出同一版）只记一次、只发一次。
"""

import hashlib
import json
from collections.abc import Callable, Iterator, Sequence
from typing import TYPE_CHECKING

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from novel_platform.chat.running import RunningReply
from novel_platform.chat.scope import WORLD, parse_chat_scope
from novel_platform.errors import LLMError
from novel_platform.flow.view import step_view
from novel_platform.next_step import undone_steps, world_done_card, world_steps_done
from novel_platform.storage import state

if TYPE_CHECKING:  # service 先 import 了聊天，运行时 import 它会绕成圈
    from novel_platform.service import Service

# 作者在审稿时只打了这些字：是想存稿，但存稿要点按钮；不调模型，也不当成修改要求
_OK_WORDS = {"可以", "好", "好的", "行", "存", "存下", "ok"}
_TRAILING = " \t\n。．.!！~～，,"
SAVE_HINT = "点稿子下面的「存下，下一步」就写进去了"
MOVE_LABELS = {"save": "存下，下一步", "skip_step": "跳过这一步"}
_LEADS = {"save": "已存下。", "skip_step": "这一步先跳过。"}
# 卷页流程走完时的结束语，按 (最后一步, 存下还是跳过) 查
_VOLUME_ENDS = {
    ("mainline", "save"): "这一卷的主线定好了，接着聊吧。",
    ("mainline", "skip_step"): "主线这一步先跳过，接着聊吧。",
    ("outline", "save"): "这一卷的卷纲定好了，接着聊吧。",
    ("outline", "skip_step"): "卷纲这一步先跳过，接着聊吧。",
}


def _event(name: str, **data) -> dict:
    return {"event": name, "data": data}


def _spoken(paused: dict, *, again: bool) -> str:
    """AI 这一轮说的话：回应、跳过了哪些固定问题和原因、要问的问题。
    again：从看稿或出错回到看稿：跳过固定问题的说明出稿时说过了，只说这次的回应。"""
    if again:
        return paused["say"]
    skipped = [f"（先不问第 {s['n']} 题：{s['reason']}）" for s in paused["skipped"]]
    asking = [paused["question"]] if paused["kind"] == "question" else []
    return "\n\n".join(p for p in [paused["say"], *skipped, *asking] if p)


def _drafted(docs: list[dict], scope: str, has_preview: bool = False) -> str:
    """模型看到的 AI 消息里记下的一行摘要（作者看不到它）。稿全文不进模型的对话记忆（每改一次涨一份）：
    原文在消息的 additional_kwargs 里，页面画得出来。
    has_preview：稿带给页面画的结构（卷页主线的建议卡）；卷页没有它的是卷纲，稿直接在聊天里。"""
    names = "、".join(d["name"] for d in docs)
    if scope == WORLD:
        return f"（起草了：{names}；稿在页面上，存下后可在设定里看到）"
    if not has_preview:
        return f"（起草了：{names}；稿在聊天里，存下后在卷纲里看到）"
    return f"（起草了：{names}；稿在聊天的建议卡里，采纳后在节拍表和线页面里看到）"


def flow_draft_data(paused: dict) -> dict:
    """停在看稿上的流程内容 -> flow_draft 事件的 data。聊天里发的和历史里补的（ChatManager.history）都从这里取。"""
    extra = {"preview": paused["preview"]} if "preview" in paused else {}
    return {
        "scope": paused["scope"],
        "task": paused["task"],
        "title": paused["title"],
        "version": paused["revisions"] + 1,
        "revisions": paused["revisions"],
        "docs": paused["docs"],
        "can_revise": paused["can_revise"],
        **extra,
    }


def draft_key(data: dict) -> tuple:
    """一版稿的标识。带上稿的哈希：出错后退回上一个问题再起草时 revisions 从 0 重数，只比前三项会把新稿当成旧稿。"""
    digest = hashlib.sha256(json.dumps(data["docs"], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    return data["scope"], data["task"], data["revisions"], digest


def _is_ok(text: str) -> bool:
    """作者只打了「可以」之类：去掉首尾空白和结尾的标点再比，英文不分大小写。"""
    return text.strip().rstrip(_TRAILING).strip().lower() in _OK_WORDS


def _with_context(chat: dict, notes: Sequence[tuple[str, str]]) -> str:
    """作者引用的一段、选中的对象、补充说明放在话前面，一起交给流程。"""
    parts = []
    if chat.get("modifier"):
        parts.append(f"（选中：{chat['modifier']}）")
    if chat.get("quote"):
        parts.append(f"（针对：{chat['quote']['text'].strip()}）")
    parts += [f"（补充说明「{label}」：{note.strip()}）" for label, note in notes]
    return "".join([*parts, chat["text"].strip()])


def _joined(first: tuple[str, list[dict]], second: tuple[str, list[dict]]) -> tuple[str, list[dict]]:
    return "\n\n".join(p for p in (first[0], second[0]) if p), [*first[1], *second[1]]


class Opening:
    """一次固定步骤的聊天回复（作者说一句话，或点一个按钮）。scope 是流程的范围（world 或 volume:<卷id>），
    remember(消息) 把消息追加进聊天记忆；drafted() 是这个对话的记忆里已经记过的稿标识（draft_key）。"""

    def __init__(
        self,
        svc: "Service",
        novel_id: str,
        scope: str,
        reply: RunningReply,
        remember: Callable[[list[BaseMessage]], None],
        drafted: Callable[[], set],
    ) -> None:
        self._svc, self._novel_id, self._scope, self._reply, self._remember = svc, novel_id, scope, reply, remember
        self._drafted = drafted
        # 停止时掐断流程里的模型调用，并且停止之后流程的检查点不再写入（见 RunningReply）
        self._run = {"callbacks": [reply.model_guard()], "make_saver": reply.saver}
        self._seen: dict | None = None  # 流程最近一次停下时的内容：走完时用它说明最后一步是哪一步

    def author_said(self, human: HumanMessage, notes: Sequence[tuple[str, str]] = ()) -> Iterator[dict]:
        """作者说了一句话：当作对当前暂停的回应（回答问题、改稿、重试）。
        停止后续跑出了作者没见过的新问题（或稿）时，先把它展示出来，再把这句话当作对它的回答：话不丢。"""
        chat = human.additional_kwargs["chat"]
        text = chat["text"].strip()
        self._remember([human])  # 先记下作者的话：出错、停止时它也在记忆里
        said = _with_context(chat, notes)
        paused, how = self._paused(idea=said)
        if not paused.get("pending"):
            yield from self._conclude(self._present(paused))
            return
        shown = self._present(paused) if how == "resumed" and paused["kind"] != "error" else ("", [])
        action = self._action_for(paused, text, said, how)
        if how == "started" and paused["kind"] == "review":
            # 这次刚启动就停在看稿上（先起草的步）：这句话已经作为想法进了起草，不再当改稿要求重写一遍
            answered = self._present(paused)
        elif action is not None:
            out = self._svc.reply_flow(self._novel_id, self._scope, action, **self._run)
            answered = self._present(out, before=paused)
        elif paused["kind"] == "review":
            answered = SAVE_HINT, [_event("token", text=SAVE_HINT)]
        else:
            answered = self._present(paused)  # 刚续跑就出了错：让作者看到错误
        yield from self._conclude(_joined(shown, answered))

    def pressed(self, move: str, human: HumanMessage) -> Iterator[dict]:
        """作者点了按钮（save / skip_step）。"""
        self._remember([human])
        paused, how = self._paused()
        out = paused
        if paused.get("pending") and not (how == "resumed" and paused["kind"] == "error"):
            out = self._svc.reply_flow(self._novel_id, self._scope, {"action": move}, **self._run)
        yield from self._conclude(self._present(out, before=paused, lead=_LEADS[move]))

    def _paused(self, idea: str = "") -> tuple[dict, str]:
        """让流程停在一个暂停点上。返回 (暂停内容，或流程走完的结果；existing 是本来就停着、
        resumed 是这次从检查点续跑出来的、started 是这次启动的)。
        停止、进程被杀会让流程停在节点中间，不在暂停点上：先从检查点续跑。还没开始就启动。
        idea 是作者这次说的话：卷页启动时第一步是先起草的步（卷纲），它作为作者的想法进起草；别的情况不用它。"""
        svc, novel_id, scope = self._svc, self._novel_id, self._scope
        found = svc.pending_flow(novel_id, scope)
        if found["pending"]:
            return self._noted(found), "existing"
        resumed = svc.resume_flow(novel_id, scope, **self._run)
        if resumed is not None:
            return self._noted(resumed), "resumed"
        if scope != WORLD:
            volume = parse_chat_scope(scope)[1]
            if svc.volume_flow_state(novel_id, volume) != "pending":
                return {"done": True}, "started"
            # 第一步有固定问题（主线）时，作者的话是对第 1 问的回答，不另当想法
            first = svc.volume_opening(novel_id, volume)
            idea = idea if first and first["question"] is None else ""
            return self._noted(svc.start_flow(novel_id, scope, None, idea=idea, **self._run)), "started"
        queue = self._queue()
        if not queue:
            return {"done": True}, "started"
        return self._noted(svc.start_flow(novel_id, scope, queue, **self._run)), "started"

    def _queue(self) -> list[str]:
        """世界观启动时要做的步骤；没有要做的返回空表。"""
        svc, novel_id = self._svc, self._novel_id
        # 设定已有内容但没记完成的老书：这些步算做完，不从头重来盖掉已有的设定
        done = world_steps_done(svc.root, novel_id, svc.steps, svc.categories)
        queue = [s["id"] for s in undone_steps(svc.steps, done)]
        if not queue:
            for step in svc.steps:
                state.mark_world_done(svc.root, novel_id, step["id"])
        return queue

    def _noted(self, out: dict) -> dict:
        if out.get("pending"):
            self._seen = out
        return out

    @staticmethod
    def _action_for(paused: dict, text: str, said: str, how: str) -> dict | None:
        """作者这句话对当前暂停意味着什么；None 是不动流程。text 是他的话，said 是带上引用等之后交给流程的。"""
        kind = paused["kind"]
        if kind == "question":
            return {"action": "answer", "answers": {paused["question_id"]: {"text": said}}}
        if kind == "review":
            return None if _is_ok(text) else {"action": "talk", "text": said}
        # 出错：作者再说一句就是重试。但这次刚续跑就出了错，说明刚试过了，先让作者看到错误
        return None if how == "resumed" else {"action": "retry"}

    def _present(self, out: dict, *, before: dict | None = None, lead: str = "") -> tuple[str, list[dict]]:
        """流程的结果 -> (记进聊天记忆的话，要发的事件)。出错抛 LLMError。"""
        if out.get("done"):
            view = self._finished_view()
            if self._scope == WORLD:
                spoken = f"{lead}世界观的 {view['total']} 步都走完了。"
            else:  # 卷页按最后一步、存下还是跳过各说各的，不套「已存下。」「这一步先跳过。」
                last = self._seen["task"] if self._seen else "outline"
                spoken = _VOLUME_ENDS[(last, "skip_step" if lead == _LEADS["skip_step"] else "save")]
            return spoken, [_event("token", text=spoken), _event("step", **view)]
        if out["kind"] == "error":
            raise LLMError(out["message"])
        self._seen = out
        # 之前停在看稿（讨论、改稿）或出错（重试）、现在停在看稿：跳过固定问题的说明出稿时说过了
        again = before is not None and before["kind"] in ("review", "error") and out["kind"] == "review"
        spoken = "\n\n".join(p for p in (lead, _spoken(out, again=again)) if p)
        events = [_event("token", text=spoken)] if spoken else []
        if out["kind"] == "review":
            events.append(_event("flow_draft", **flow_draft_data(out)))
        return spoken, [*events, _event("step", **step_view(out))]

    def _conclude(self, shown: tuple[str, list[dict]]) -> Iterator[dict]:
        """把这一轮 AI 说的话和新出的稿记进聊天记忆，再发事件。已经记过（或这一轮里重复）的稿不记也不发。"""
        spoken, events = shown
        seen, drafts, kept = self._drafted(), [], []
        for event in events:
            if event["event"] == "flow_draft":
                key = draft_key(event["data"])
                if key in seen:
                    continue
                seen.add(key)
                drafts.append(event)
            kept.append(event)
        if drafts:
            notes = [_drafted(e["data"]["docs"], self._scope, "preview" in e["data"]) for e in drafts]
            content = "\n\n".join(p for p in (spoken, *notes) if p)
            self._remember([AIMessage(content, additional_kwargs={"shown": spoken, "events": drafts})])
        elif spoken:
            self._remember([AIMessage(spoken)])
        if not self._reply.finish():  # 已经停止：停止的一方发过事件，这里什么都不发
            return
        yield from kept

    def _finished_view(self) -> dict:
        """整张流程图走完时的 step 事件：最后一步的样子，世界观再加上进整卷的确认卡。"""
        last = self._seen
        world = self._scope == WORLD
        total = len(last["tasks"]) if last else (len(self._svc.steps) if world else len(self._svc.volume_tasks))
        return {
            "step_id": last["task"] if last else "",
            "title": last["title"] if last else "",
            "index": last["index"] if last else total - 1,
            "total": total,
            "phase": "done",
            "question": None,
            "skipped": [],
            "asked": 0,
            "followups": 0,
            "can_revise": False,
            "next": world_done_card(self._svc.root, self._novel_id) if world else None,
        }
