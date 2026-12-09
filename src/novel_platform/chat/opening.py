"""开书：新书在世界观页走固定的几步（flow/graph 那张流程图），聊天只是它的界面。

作者在聊天里说话或点按钮，这里把它翻译成对流程的回复，再把流程的结果翻译回聊天事件和聊天记忆：
  token {text}（AI 的话：回应、跳过固定问题的原因、要问的问题）
  flow_draft {docs: [{name, text}], can_revise}（起草好了等作者看）
  step {step_id, title, index, total, phase, question, skipped, asked, followups, can_revise}
      phase 是 question / review / done；走完整张图时（done）多一项 next：进整卷的确认卡（next_step.world_done_card）
流程出错（模型调用失败）变成抛出的 LLMError，由调用方发 error 事件；进度留在流程里，作者再说一句就重试。

流程本身不知道聊天：它的检查点在 flow.db，聊天记忆在 chat.db。两边的话由这里同时记进聊天记忆，
开书结束后的世界观页聊天才看得到之前的问答。
"""

from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from novel_platform.chat.running import RunningReply
from novel_platform.chat.scope import WORLD as SCOPE  # 开书流程只管世界观
from novel_platform.errors import LLMError
from novel_platform.flow.view import step_view
from novel_platform.next_step import world_done_card
from novel_platform.storage import state

if TYPE_CHECKING:  # service 先 import 了聊天，运行时 import 它会绕成圈
    from novel_platform.service import Service

# 作者在审稿时只打了这些字：是想存稿，但存稿要点按钮；不调模型，也不当成修改要求
_OK_WORDS = {"可以", "好", "好的", "行", "存", "存下", "ok", "OK"}
SAVE_HINT = "点稿子下面的「存下，下一步」就写进去了"
MOVE_LABELS = {"save": "存下，下一步", "skip_step": "跳过这一步"}
_LEADS = {"save": "已存下。", "skip_step": "这一步先跳过。"}


def _event(name: str, **data) -> dict:
    return {"event": name, "data": data}


def _spoken(paused: dict, *, with_say: bool) -> str:
    """AI 这一轮说的话：回应、跳过了哪些固定问题和原因、要问的问题。"""
    skipped = [f"（先不问第 {s['n']} 题：{s['reason']}）" for s in paused["skipped"]]
    asking = [paused["question"]] if paused["kind"] == "question" else []
    return "\n\n".join(p for p in ([paused["say"]] if with_say else []) + skipped + asking if p)


def _drafted(docs: list[dict]) -> str:
    """AI 消息里记下的稿：之后的聊天读记忆就能看到起草了什么。"""
    names = "、".join(d["name"] for d in docs)
    return "\n\n".join([f"（起草了：{names}）", *(f"## {d['name']}\n{d['text']}" for d in docs)])


class Opening:
    """一次开书的聊天回复（作者说一句话，或点一个按钮）。remember(消息) 把消息追加进聊天记忆。"""

    def __init__(
        self, svc: "Service", novel_id: str, reply: RunningReply, remember: Callable[[list[BaseMessage]], None]
    ) -> None:
        self._svc, self._novel_id, self._reply, self._remember = svc, novel_id, reply, remember
        # 停止时掐断流程里的模型调用，并且停止之后流程的检查点不再写入（见 RunningReply）
        self._run = {"callbacks": [reply.model_guard()], "make_saver": reply.saver}
        self._seen: dict | None = None  # 流程最近一次停下时的内容：走完时用它说明最后一步是哪一步

    def author_said(self, human: HumanMessage) -> Iterator[dict]:
        """作者说了一句话：当作对当前暂停的回应（回答问题、改稿、重试）。"""
        text = human.additional_kwargs["chat"]["text"].strip()
        self._remember([human])  # 先记下作者的话：出错、停止时它也在记忆里
        paused, fresh = self._paused()
        before, out = paused, paused
        if paused.get("pending"):
            action = self._action_for(paused, text, fresh)
            if action is not None:
                out = self._svc.reply_flow(self._novel_id, SCOPE, action, **self._run)
            elif paused["kind"] == "review":
                yield from self._conclude(None, hint=SAVE_HINT)
                return
        yield from self._conclude(out, before=before)

    def pressed(self, move: str, human: HumanMessage) -> Iterator[dict]:
        """作者点了按钮（save / skip_step）。"""
        self._remember([human])
        paused, fresh = self._paused()
        out = paused
        if paused.get("pending") and not (fresh and paused["kind"] == "error"):
            out = self._svc.reply_flow(self._novel_id, SCOPE, {"action": move}, **self._run)
        yield from self._conclude(out, before=paused, lead=_LEADS[move])

    def _paused(self) -> tuple[dict, bool]:
        """让流程停在一个暂停点上。返回 (暂停内容，或流程走完的结果；这是不是这一次刚跑出来的)。
        停止、进程被杀会让流程停在节点中间，不在暂停点上：先从检查点续跑。还没开始就启动。"""
        svc, novel_id = self._svc, self._novel_id
        found = svc.pending_flow(novel_id, SCOPE)
        if found["pending"]:
            return self._noted(found), False
        resumed = svc.resume_flow(novel_id, SCOPE, **self._run)
        if resumed is None:
            done = set(state.world_done(svc.root, novel_id))
            resumed = svc.start_flow(novel_id, SCOPE, [s["id"] for s in svc.steps if s["id"] not in done], **self._run)
        return self._noted(resumed), True

    def _noted(self, out: dict) -> dict:
        if out.get("pending"):
            self._seen = out
        return out

    @staticmethod
    def _action_for(paused: dict, text: str, fresh: bool) -> dict | None:
        """作者这句话对当前暂停意味着什么；None 是不动流程。"""
        kind = paused["kind"]
        if kind == "question":
            return {"action": "answer", "answers": {paused["question_id"]: {"text": text}}}
        if kind == "review":
            return None if text in _OK_WORDS else {"action": "revise", "text": text}
        # 出错：作者再说一句就是重试。但这次刚续跑就出了错，说明刚试过了，先让作者看到错误
        return None if fresh else {"action": "retry"}

    def _conclude(
        self, out: dict | None, *, before: dict | None = None, lead: str = "", hint: str = ""
    ) -> Iterator[dict]:
        """把流程的结果记进聊天记忆，再翻译成事件。出错抛 LLMError。"""
        if out is None:  # 没动流程，只回一句话
            spoken, events = hint, [_event("token", text=hint)]
        elif out.get("done"):
            view = self._finished_view()
            spoken = f"{lead}世界观的 {view['total']} 步都走完了。"
            events = [_event("token", text=spoken), _event("step", **view)]
        elif out["kind"] == "error":
            raise LLMError(out["message"])
        else:
            self._seen = out
            revised = before is not None and before["kind"] == "review" and out["kind"] == "review"  # 回应还是上一次的
            spoken = "\n\n".join(p for p in (lead, _spoken(out, with_say=not revised)) if p)
            events = [_event("token", text=spoken)] if spoken else []
            if out["kind"] == "review":
                events.append(_event("flow_draft", docs=out["docs"], can_revise=out["can_revise"]))
                spoken = "\n\n".join(p for p in (spoken, _drafted(out["docs"])) if p)
            events.append(_event("step", **step_view(out)))
        if spoken:
            self._remember([AIMessage(spoken)])
        if not self._reply.finish():  # 已经停止：停止的一方发过事件，这里什么都不发
            return
        yield from events

    def _finished_view(self) -> dict:
        """整张流程图走完时的 step 事件：最后一步的样子，加上进整卷的确认卡。"""
        last = self._seen
        total = len(last["tasks"]) if last else len(self._svc.steps)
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
            "next": world_done_card(self._svc.root, self._novel_id),
        }
