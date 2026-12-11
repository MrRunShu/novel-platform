"""开书流程图：世界观每一步"问固定问题 -> 回应 -> 起草 -> 作者看稿 -> 存下"。

  START -> respond -> answer -> respond ... -> draft -> review -> commit -> (还有下一步? -> respond : END)
  respond 问下一个问题（固定问题原文、改写后的、或追问），或者决定起草；answer 等作者回答。
  respond、draft、consult 调模型出错，或 commit 写库被拒 -> error_pause（等作者 retry / back_round / skip_step / discard）-> 回到出错的节点
  review 等作者看稿：save 写盘；revise 带一句话回 draft 重写；skip_step 丢稿；
    talk（作者说了一句话）-> consult 调一次模型判断是讨论还是改稿：讨论回到 review（稿不动、不扣改稿次数），
    改稿带上这一版看稿以来聊过的话回 draft；改稿次数用完时只回话、不重写
  answer、error_pause、review 里作者都可以 skip_step：丢掉本步还没写盘的内容，记这一步完成，进下一步，不调模型

- 节点只做一件事；读写文件走 storage，拼输入和写盘怎么做由 flow/tasks 的 Task 配置，调模型走 llm.ask。
  模型的回应怎么裁定在 flow/respond：程序为准，不信模型。
- 图的状态里只放纯数据；设定永远从磁盘现读。
- answer、review、error_pause 用 interrupt() 暂停等人。恢复时节点从头重跑，所以 interrupt 之前不能有副作用；
  写盘只在 commit 里，它在 interrupt 之后。
- 回复的合法性由调用方（service）在 resume 之前校验，这里只管流向。
- 一次运行按 queue 依次做若干步；answers 按任务 id 分开存，切到下一步不用清它们，
  只清"当前步"的字段（asked、followups、question、draft、revisions 等）。
"""

from typing import Callable, Optional, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from novel_platform.errors import AgentOutputError, InvalidInput, LLMError, NotFound
from novel_platform.flow.discussion import SKIPPED, answer_text, catch_model_errors
from novel_platform.flow.respond import asking, settle, step_skills
from novel_platform.flow.tasks import Task, scope_of
from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_respond, parse_review_talk
from novel_platform.storage import novels


# total=False 只是让 TypedDict 允许缺字段；所有字段都由 start_input 初始化，节点里可以直接 state['x'] 读
class FlowState(TypedDict, total=False):
    novel_id: str
    queue: list  # 本次要依次做的任务 id，运行中不变
    index: int  # 正在做 queue 里的第几个（0 起）
    idea: str  # 作者启动时说的话（"有什么想跟我说的"），可空
    skip_questions: bool  # "剩下的你来定"：为真则不再问，直接起草；整次运行保持
    asked: int  # 本步已问到第几个固定问题（从 1 起；进入一步即为 1）
    followups: int  # 本步已追问的次数
    say: str  # 对作者上一句话的回应（已删掉问句）
    question: Optional[str]  # 等作者回答的问题；None 表示不用再问，进起草
    question_id: str  # 当前问题的 id：固定问题的 id，追问是 "followup"
    skipped: list  # 回应时跳过的固定问题 [{'n', 'reason'}]，原因给作者看
    adapt_entry: bool  # 进入这一步时让模型判断第 1 题怎么问：上一步是作者存稿进来的才为真
    answers: dict  # {任务 id: [{'id', 'question', 'answer', 'asked', 'followups', 'skipped', 'say'}]}，后四项是问这题时的状态
    draft: dict  # 当前步刚起草、还没写盘的稿子（形状由任务的 parse 决定）
    revisions: list  # 作者看稿后提的修改要求，按先后；每进一步清空
    talks: list  # 这一版稿看稿以来的讨论 [{'author', 'say'}]；改稿时并进修改要求，draft 写完清空
    talk: str  # 作者最近一次在看稿时说的、还没判断完的话：consult 出错重试时从这里取
    decision: Optional[dict]  # 作者最近一次的回复（出错暂停时额外记 'node'，retry 回到它）
    error: Optional[dict]  # 模型出错时 {'node', 'message'}，没出错为 None
    results: list  # 已写盘的内容 [{'ref', 'change_id', ...}]，所有任务累计
    discarded: bool  # 作者放弃了


# 进入一步（刚开始，或写完/跳过上一步之后）时，这一步的字段回到的样子
_FRESH_STEP = {
    "asked": 1,
    "followups": 0,
    "say": "",
    "question": None,
    "question_id": "",
    "skipped": [],
    "draft": {},
    "revisions": [],
    "talks": [],
    "talk": "",
}
_NO_MORE_REVISIONS = "\n\n这一步改稿的次数用完了，点「存下，下一步」，或者跳过这一步。"


def start_input(novel_id: str, queue: list, idea: str = "", skip_questions: bool = False) -> dict:
    """一次新运行的初始状态。同一个 thread_id 的状态通道会在两次运行之间保留（失败残留），
    所以所有运行级字段都在这里显式重置。"""
    if not queue:
        raise InvalidInput("没有要做的任务")
    return {
        **_FRESH_STEP,
        "novel_id": novel_id,
        "queue": list(queue),
        "index": 0,
        "idea": idea,
        "skip_questions": skip_questions,
        "adapt_entry": False,
        "answers": {},
        "decision": None,
        "error": None,
        "results": [],
        "discarded": False,
    }


def build_flow_graph(
    tasks: dict[str, Task],
    ctx_base: dict,
    get_model: Callable[[str], BaseChatModel],
    checkpointer,
    whole: bool = False,
):
    """tasks 是 {任务 id: Task}；
    ctx_base 是 {root, novel_id, categories, ...}，title 由这里每次现读补上；
    get_model(任务 id) 是工厂：没配 key 也能启动，调用时才报错。
    whole：暂停内容里的"第几步 / 共几步"按什么编号。为真（卷页）按整张 tasks 表编号，已做完的步也算在"共几步"里；
    为假（世界观页）按这次运行的队列编号。"""
    root, novel_id = ctx_base["root"], ctx_base["novel_id"]

    def task_of(state: FlowState) -> Task:
        return tasks[state["queue"][state["index"]]]

    def ctx_of() -> dict:
        return {**ctx_base, "title": novels.get_meta(root, novel_id)["title"]}

    def history_of(state: FlowState) -> list:
        return state["answers"].get(task_of(state).id, [])

    def where(state: FlowState) -> dict:
        """各种暂停共有的内容；前端按它画进度、回应和问题。"""
        task = task_of(state)
        listed = list(tasks) if whole else state["queue"]
        return {
            "scope": scope_of(task, ctx_base),
            "task": task.id,
            "title": task.title,
            "index": listed.index(task.id) if whole else state["index"],
            "tasks": [{"id": tasks[t].id, "title": tasks[t].title} for t in listed],
            "say": state["say"],
            "question": state["question"],
            "question_id": state["question_id"],
            "skipped": state["skipped"],
            "asked": state["asked"],
            "followups": state["followups"],
            "revisions": len(state["revisions"]),  # 审稿暂停里 revise 一次就加一：过时检查靠它分出前后两次审稿
            "total": len(task.questions),
            "required": list(task.required),
        }

    def record(state: FlowState, text: str) -> dict:
        """作者对当前问题的回答，连同问这题时的状态一起记：退回时按它还原。"""
        task = task_of(state)
        new = {
            "id": state["question_id"],
            "question": state["question"],
            "answer": text,
            "asked": state["asked"],
            "followups": state["followups"],
            "skipped": state["skipped"],
            "say": state["say"],
        }
        return {**state["answers"], task.id: [*history_of(state), new]}

    def reopen(state: FlowState) -> dict:
        """退回到作者最近回答的那个问题：丢掉这条回答和它之后的东西（旧稿、修改要求），问题和状态还原成问它时的样子。
        answer（退回上一个问题）和 error_pause（出错后退回）都走这里，退回的规则只在这一处写。
        同时恢复提问（skip_questions 置回 False）：作者退回来就是想重新回答，否则"剩下的你来定"会让后面的步骤继续不问。"""
        history = history_of(state)
        last = history[-1]
        return {
            "answers": {**state["answers"], task_of(state).id: history[:-1]},
            "question": last["question"],
            "question_id": last["id"],
            "asked": last["asked"],
            "followups": last["followups"],
            "skipped": last["skipped"],
            "say": last["say"],
            "draft": {},
            "revisions": [],
            "skip_questions": False,
        }

    def next_step(state: FlowState, *, adapt_entry: bool) -> dict:
        """切到队列里的下一步。adapt_entry：这一步第 1 题要不要让模型按已定稿的设定判断怎么问
        （上一步是作者存稿进来的才要；第一步和作者跳过整步之后都直接问原文）。"""
        return {**_FRESH_STEP, "index": state["index"] + 1, "adapt_entry": adapt_entry}

    def skills_text_of(state: FlowState) -> str:
        """本步技巧全文，回应和起草共用：名单怎么给、挑不挑都在 respond.step_skills。
        挑的依据是作者最近一次的回答；还没回答过（刚进入这一步）用步骤标题。"""
        task, history = task_of(state), history_of(state)
        reply_to = history[-1]["answer"] if history else task.title
        genres = novels.get_meta(root, novel_id)["genres"]
        return step_skills(get_model(task.id), task.skills, reply_to, block=task.block, genres=genres)

    @catch_model_errors
    def respond(state: FlowState) -> dict:
        """决定下一个问题，或者决定不再问（question 为 None，路由会进起草）。
        - skip_questions 为真：不问。
        - 一步里的第一个问题：直接问固定问题第 1 个原文；上一步是存稿进来的，调一次模型判断怎么问
          （模型出错就退回问原文，不进出错暂停：这一步作者还什么都没说，没有可重试的东西）。
        - 作者刚回答过：程序先找本步技巧，再调一次模型回应；裁定在 respond.settle。
        - 先起草的步（task.draft_first）刚进入就起草，不调模型回应。"""
        task = task_of(state)
        history = history_of(state)
        if state["skip_questions"] or (task.draft_first and not history):
            return {"question": None}
        entry = not history
        if entry and not state["adapt_entry"]:
            return asking(task.questions, 1, "")
        asked = 0 if entry else state["asked"]
        model = get_model(task.id)
        try:
            text = task.respond_input(ctx_of(), state, asked, skills_text_of(state))
            reply = ask(model, task.respond_role, text, parse_respond, format_retries=1, block=task.block)
        except (LLMError, AgentOutputError):
            if entry:
                return asking(task.questions, 1, "")
            raise
        return settle(reply, task.questions, state["asked"], state["followups"], task.max_rounds, entry=entry)

    def answer(state: FlowState) -> dict:
        """展示问题，等作者回答。
        answer：记下回答；一个字都没写当作 skip，否则 answers 仍为空，respond 会再发同一个问题，作者永远出不去。
        skip：记一条"作者跳过"当作这题的回答，回到 respond：没问的固定问题要带原因才能起草，跳过也绕不开。rest_auto：之后所有步骤都不再问。skip_step：丢掉这一步，进下一步。"""
        reply = interrupt({"kind": "question", **where(state), "can_back": bool(history_of(state))})
        action = reply["action"]
        update = {"decision": reply, "question": None}
        if action == "answer":
            text = answer_text(reply["answers"])
            if text:
                return {**update, "answers": record(state, text)}
            update, action = {"decision": {"action": "skip"}, "question": None}, "skip"
        if action == "skip":
            return {**update, "answers": record(state, SKIPPED["answer"])}
        if action == "rest_auto":
            return {**update, "skip_questions": True}
        if action == "back_round":
            return {"decision": reply, **reopen(state)}
        if action == "skip_step":
            return update
        return {**update, "discarded": True}  # discard

    @catch_model_errors
    def draft(state: FlowState) -> dict:
        task = task_of(state)
        ctx = ctx_of()
        text = task.draft_input(ctx, state)
        if skills_text := skills_text_of(state):
            text = f"## 可用的写作技巧\n{skills_text}\n\n{text}"  # 技巧在前，和别处一样：不变的部分才缓存得上
        new = ask(
            get_model(task.id),
            task.draft_role,
            text,
            lambda reply: task.parse(reply, ctx),
            format_retries=1,
            block=task.block,
        )
        return {"draft": new, "talks": []}

    def review(state: FlowState) -> dict:
        """展示稿子，等作者看完回复。revise 只记下修改要求，重写在 draft 里；talk 只记下这句话，判断在 consult 里。"""
        task = task_of(state)
        docs = [{"name": name, "text": text} for name, text in state["draft"]["docs"].items()]
        reply = interrupt(
            {
                "kind": "review",
                **where(state),
                "docs": docs,
                "can_revise": len(state["revisions"]) < task.max_rounds,
                # 稿里有给页面画的结构（卷页主线）就带上；图不认识它，世界观的稿没有这一项
                **({"preview": state["draft"]["preview"]} if "preview" in state["draft"] else {}),
            }
        )
        if reply["action"] == "revise":
            return {"decision": reply, "revisions": [*state["revisions"], reply["text"]]}
        if reply["action"] == "talk":
            return {"decision": reply, "talk": reply["text"]}
        return {"decision": reply}

    @catch_model_errors
    def consult(state: FlowState) -> dict:
        """作者看稿时说了一句话：调一次模型判断是讨论还是改稿，并回他一句。不取技巧：只多一次轻调用。
        改不改由程序裁定：次数用完了模型说改也不改，只回话。"""
        task = task_of(state)
        # 改动前就停在看稿的老检查点里没有 talks、talk（talk 那时还没有，review 这次刚写进去）
        talks, revisions, text = state.get("talks", []), state["revisions"], state["talk"]
        can_revise = len(revisions) < task.max_rounds
        prompt = context.review_talk_input(task.title, state["draft"]["docs"], talks, text, can_revise)
        verdict = ask(get_model(task.id), "review_talk", prompt, parse_review_talk, format_retries=1, block=task.block)
        say = verdict["say"]
        if verdict["action"] == "revise" and can_revise:
            talked = "；".join(f"作者：{t['author']}／AI：{t['say']}" for t in talks)
            request = f"（看稿时聊过：{talked}）{text}" if talks else text
            return {
                "say": say,
                "revisions": [*revisions, request],
                "talk": "",
                "decision": {"action": "talk", "outcome": "revise"},
            }
        if verdict["action"] == "revise":
            say += _NO_MORE_REVISIONS
        return {
            "say": say,
            "talks": [*talks, {"author": text, "say": say}],
            "talk": "",
            "decision": {"action": "talk", "outcome": "discuss"},
        }

    def commit(state: FlowState) -> dict:
        # 唯一写盘的节点；写完切到下一步，清掉当前步的字段。
        # 写库被拒时不切步、进出错暂停：否则异常直接冒出去，流程停在没有暂停点的地方，作者没有按钮可按。
        # 重试是安全的：主线一个事务写完（被拒就整体回滚），设定是逐份覆盖写；
        # 卷纲一步是"整份覆盖写卷纲 + 放建议节拍 + 记做完"，前两步之后被拒，重试写进去的内容一样，但会多一条改动记录。
        try:
            written = task_of(state).write(ctx_of(), state["draft"])["written"]
        except (InvalidInput, NotFound) as exc:
            return {"error": {"node": "commit", "message": str(exc)}}
        return {"results": state["results"] + written, "error": None, **next_step(state, adapt_entry=True)}

    def skip_step(state: FlowState) -> dict:
        # 不写盘也不调模型：只记这一步完成。稿子随字段清掉
        task_of(state).mark_done(ctx_of())
        return next_step(state, adapt_entry=False)

    def error_pause(state: FlowState) -> dict:
        error = state["error"]
        history = history_of(state)
        reply = interrupt({"kind": "error", **where(state), "message": error["message"], "can_back": bool(history)})
        update = {"decision": {**reply, "node": error["node"]}, "error": None}
        if reply["action"] == "back_round":  # 退回最后回答的那个问题
            update.update(reopen(state))
        elif reply["action"] == "discard":
            update["discarded"] = True
        return update

    def after_respond(state: FlowState) -> str:
        if state["error"]:
            return "error_pause"
        return "answer" if state["question"] else "draft"

    def after_answer(state: FlowState) -> str:
        return {
            "answer": "respond",
            "skip": "respond",
            "rest_auto": "draft",
            "back_round": "answer",
            "skip_step": "skip_step",
            "discard": END,
        }[state["decision"]["action"]]

    def after_draft(state: FlowState) -> str:
        return "error_pause" if state["error"] else "review"

    def after_review(state: FlowState) -> str:
        return {"save": "commit", "revise": "draft", "talk": "consult", "skip_step": "skip_step"}[
            state["decision"]["action"]
        ]

    def after_consult(state: FlowState) -> str:
        if state["error"]:
            return "error_pause"
        return "draft" if state["decision"]["outcome"] == "revise" else "review"

    def after_next_step(state: FlowState) -> str:
        return "respond" if state["index"] < len(state["queue"]) else END

    def after_commit(state: FlowState) -> str:
        return "error_pause" if state["error"] else after_next_step(state)

    def after_error(state: FlowState) -> str:
        return {"retry": state["decision"]["node"], "back_round": "answer", "skip_step": "skip_step", "discard": END}[
            state["decision"]["action"]
        ]

    g = StateGraph(FlowState)
    for fn in (respond, answer, draft, review, consult, commit, skip_step, error_pause):
        g.add_node(fn.__name__, fn)
    g.add_edge(START, "respond")
    g.add_conditional_edges("respond", after_respond, ["error_pause", "answer", "draft"])
    g.add_conditional_edges("answer", after_answer, ["respond", "draft", "answer", "skip_step", END])
    g.add_conditional_edges("draft", after_draft, ["error_pause", "review"])
    g.add_conditional_edges("review", after_review, ["commit", "draft", "consult", "skip_step"])
    g.add_conditional_edges("consult", after_consult, ["error_pause", "draft", "review"])
    g.add_conditional_edges("commit", after_commit, ["error_pause", "respond", END])
    g.add_conditional_edges("skip_step", after_next_step, ["respond", END])
    g.add_conditional_edges(
        "error_pause", after_error, ["respond", "draft", "consult", "commit", "answer", "skip_step", END]
    )
    return g.compile(checkpointer=checkpointer)
