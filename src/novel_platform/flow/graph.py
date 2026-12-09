"""合并后的流程图：世界观补完、卷纲、故事卡共用的"问几轮 -> 起草 -> 直接写盘"。

  START -> question -> answer -> question ... -> draft -> commit -> (队列里还有下一个任务? -> question : END)
  question、draft 调模型出错 -> error_pause（等作者 retry / back_round / discard）-> 回到出错的节点
  answer、error_pause 里作者都可以放弃（END）

- 节点只做一件事；读写文件走 storage，拼输入和写盘怎么做由 flow/tasks 的 Task 配置，调模型走 llm.ask。
  图里不出现按目标分支的 if：世界观和规划的差异都在 Task 里。
- 图的状态里只放纯数据；设定、卷纲、故事卡永远从磁盘现读。
- answer、error_pause 用 interrupt() 暂停等人。恢复时节点从头重跑，所以 interrupt 之前不能有副作用；
  写盘只在 commit 里，它在 interrupt 之后。
- 回复的合法性由调用方（service）在 resume 之前校验，这里只管流向。
- 一次运行按 queue 依次做若干任务；answers、cards 按任务 id 分开存，所以切到下一个任务不用清它们，
  只清"当前任务"的字段（round、card、draft）。
"""

from typing import Callable, Optional, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from novel_platform.storage import novels
from novel_platform.flow.discussion import SKIPPED, catch_model_errors, prefill, records, rounds_of
from novel_platform.errors import InvalidInput
from novel_platform.flow.tasks import Task, scope_of
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_followup
from novel_platform.skills.pick import with_skills


# total=False 只是让 TypedDict 允许缺字段；所有字段都由 start_input 初始化，节点里可以直接 state['x'] 读
class FlowState(TypedDict, total=False):
    novel_id: str
    queue: list  # 本次要依次做的任务 id，运行中不变
    index: int  # 正在做 queue 里的第几个（0 起）
    idea: str  # 作者启动时说的话（"有什么想跟我说的"），可空
    skip_questions: bool  # "剩下的你来定"：为真则不再问，直接起草；整次运行保持，must_ask 的任务除外
    round: int  # 正在展示的问题卡是当前任务的第几轮（0 = 指导文件里的固定首卡）
    cards: dict  # {任务 id: [None, 第 1 轮追问卡, …]}，下标就是轮次（首卡取自指导文件，不存副本）
    answers: dict  # {任务 id: [{'id', 'question', 'answer', 'round', 'choices', 'text'}]}
    card: Optional[dict]  # 等作者回答的问题卡 {'questions': [...]}；None 表示不用再问，进起草
    draft: dict  # 当前任务刚起草、还没写盘的稿子（形状由任务的 parse 决定）
    decision: Optional[dict]  # 作者最近一次的回复（出错暂停时额外记 'node'，retry 回到它）
    error: Optional[dict]  # 模型出错时 {'node', 'message'}，没出错为 None
    results: list  # 已写盘的内容 [{'ref', 'change_id', ...}]，所有任务累计
    discarded: bool  # 作者放弃了


def start_input(novel_id: str, queue: list, idea: str = "", skip_questions: bool = False) -> dict:
    """一次新运行的初始状态。同一个 thread_id 的状态通道会在两次运行之间保留（失败残留），
    所以所有运行级字段都在这里显式重置。"""
    if not queue:
        raise InvalidInput("没有要做的任务")
    return {
        "novel_id": novel_id,
        "queue": list(queue),
        "index": 0,
        "idea": idea,
        "skip_questions": skip_questions,
        "round": 0,
        "cards": {},
        "answers": {},
        "card": None,
        "draft": {},
        "decision": None,
        "error": None,
        "results": [],
        "discarded": False,
    }


def build_flow_graph(tasks: dict[str, Task], ctx_base: dict, get_model: Callable[[str], BaseChatModel], checkpointer):
    """tasks 是 {任务 id: Task}（世界观和规划的任务可以放在同一张表里）；
    ctx_base 是 {root, novel_id, volume, categories, ...}，title 由这里每次现读补上；
    get_model(任务 id) 是工厂：没配 key 也能启动，调用时才报错。"""
    root, novel_id = ctx_base["root"], ctx_base["novel_id"]

    def task_of(state: FlowState) -> Task:
        return tasks[state["queue"][state["index"]]]

    def ctx_of() -> dict:
        return {**ctx_base, "title": novels.get_meta(root, novel_id)["title"]}

    def where(state: FlowState, card: Optional[dict]) -> dict:
        """两种暂停共有的内容；前端按它画进度和问题卡。"""
        task = task_of(state)
        return {
            "scope": scope_of(task, ctx_base),
            "task": task.id,
            "title": task.title,
            "index": state["index"],
            "tasks": [{"id": tasks[t].id, "title": tasks[t].title} for t in state["queue"]],
            "card": card,
            "round": state["round"],
            "answers": prefill(state["answers"].get(task.id, []), state["round"]),
            "must_ask": task.must_ask,
            "required": list(task.required),
        }

    def reopen(state: FlowState, target_round: int) -> dict:
        """回到当前任务第 target_round 轮的问题卡：保留这一轮及以前的卡和问答（这一轮的答案留给前端预填），
        丢掉之后的（它们会重新生成）；清掉旧稿，免得带进下一次起草。
        answer（退回上一轮）和 error_pause（出错后退回）都走这里，退回的规则只在这一处写。
        同时恢复提问（skip_questions 置回 False）：作者退回来就是想重新回答，否则"剩下的你来定"会让后面的任务继续不问。"""
        task = task_of(state)
        seen = state["cards"].get(task.id, [None])[: target_round + 1]
        card = {"questions": task.questions} if target_round == 0 else seen[target_round]
        kept = [r for r in state["answers"].get(task.id, []) if r.get("round", 0) <= target_round]
        return {
            "round": target_round,
            "cards": {**state["cards"], task.id: seen},
            "answers": {**state["answers"], task.id: kept},
            "card": card,
            "draft": {},
            "skip_questions": False,
        }

    @catch_model_errors
    def question(state: FlowState) -> dict:
        """决定下一张问题卡，或者决定不再问（card 为 None，路由会进起草）。
        - skip_questions 为真且任务不是 must_ask：不问。
        - 还没有作答记录：发指导文件里的固定首卡，不调模型。
        - 已追问轮数达到 max_rounds：不再调模型。
        - 否则调模型追问；模型说够了（done）就不问。"""
        task = task_of(state)
        history = state["answers"].get(task.id, [])
        if state["skip_questions"] and not task.must_ask:
            return {"card": None}
        if not history:
            return {"card": {"questions": task.questions}, "round": 0}
        if rounds_of(history) >= task.max_rounds:
            return {"card": None}
        text = task.question_input(ctx_of(), state)
        reply = ask(get_model(task.id), task.question_role, text, parse_followup, format_retries=1, block=task.block)
        if reply["done"]:
            return {"card": None}
        cards = state["cards"].get(task.id, [None]) + [reply["card"]]
        return {"card": reply["card"], "cards": {**state["cards"], task.id: cards}, "round": len(cards) - 1}

    def answer(state: FlowState) -> dict:
        """展示问题卡，等作者回答。
        answer：整理成记录并替换本轮旧记录（同一轮不重复堆积）；一题都没答当作 skip，否则 answers 仍为空，
        question 会再发同一张首卡，作者永远出不去。
        skip：本轮只记一条"作者跳过"，然后起草。rest_auto：之后所有不是 must_ask 的任务都不再问。"""
        task = task_of(state)
        round_no = state["round"]
        reply = interrupt({"kind": "question", **where(state, state["card"]), "can_back": round_no > 0})
        action = reply["action"]
        update = {"decision": reply}
        if action == "answer":
            new = records(state["card"], reply["answers"], round_no)
            if new:
                return {**update, "answers": _put_round(state["answers"], task.id, round_no, new)}
            update, action = {"decision": {"action": "skip"}}, "skip"
        if action == "skip":
            skipped = {**SKIPPED, "round": round_no, "choices": [], "text": ""}
            return {**update, "answers": _put_round(state["answers"], task.id, round_no, [skipped])}
        if action == "rest_auto":
            return {**update, "skip_questions": True}
        if action == "back_round":
            return {**update, **reopen(state, round_no - 1)}
        return {**update, "discarded": True}  # discard

    @catch_model_errors
    def draft(state: FlowState) -> dict:
        task = task_of(state)
        ctx = ctx_of()
        text = task.draft_input(ctx, state)
        if task.skills_stage:
            text = with_skills(
                get_model(task.id),
                task.skills_stage,
                text,
                block=task.block,
                genres=novels.get_meta(root, novel_id)["genres"],
            )
        new = ask(
            get_model(task.id),
            task.draft_role,
            text,
            lambda reply: task.parse(reply, ctx),
            format_retries=1,
            block=task.block,
        )
        return {"draft": task.refine(ctx, state, new, get_model(task.id))}

    def commit(state: FlowState) -> dict:
        # 唯一写盘的节点；写完切到下一个任务，清掉当前任务的字段
        written = task_of(state).write(ctx_of(), state["draft"])["written"]
        return {
            "results": state["results"] + written,
            "index": state["index"] + 1,
            "round": 0,
            "card": None,
            "draft": {},
        }

    def error_pause(state: FlowState) -> dict:
        error = state["error"]
        task = task_of(state)
        history = state["answers"].get(task.id, [])
        reply = interrupt(
            {"kind": "error", **where(state, None), "message": error["message"], "can_back": bool(history)}
        )
        update = {"decision": {**reply, "node": error["node"]}, "error": None}
        if reply["action"] == "back_round":  # 退回最后答的那一轮，答案预填
            update.update(reopen(state, rounds_of(history)))
        elif reply["action"] == "discard":
            update["discarded"] = True
        return update

    def after_question(state: FlowState) -> str:
        if state["error"]:
            return "error_pause"
        return "answer" if state["card"] else "draft"

    def after_answer(state: FlowState) -> str:
        return {"answer": "question", "skip": "draft", "rest_auto": "draft", "back_round": "answer", "discard": END}[
            state["decision"]["action"]
        ]

    def after_draft(state: FlowState) -> str:
        return "error_pause" if state["error"] else "commit"

    def after_commit(state: FlowState) -> str:
        return "question" if state["index"] < len(state["queue"]) else END

    def after_error(state: FlowState) -> str:
        return {"retry": state["decision"]["node"], "back_round": "answer", "discard": END}[state["decision"]["action"]]

    g = StateGraph(FlowState)
    for fn in (question, answer, draft, commit, error_pause):
        g.add_node(fn.__name__, fn)
    g.add_edge(START, "question")
    g.add_conditional_edges("question", after_question, ["error_pause", "answer", "draft"])
    g.add_conditional_edges("answer", after_answer, ["question", "draft", "answer", END])
    g.add_conditional_edges("draft", after_draft, ["error_pause", "commit"])
    g.add_conditional_edges("commit", after_commit, ["question", END])
    g.add_conditional_edges("error_pause", after_error, ["question", "draft", "answer", END])
    return g.compile(checkpointer=checkpointer)


def _put_round(answers: dict, task_id: str, round_no: int, new: list) -> dict:
    """替换某任务某一轮的记录，其它轮保留，按轮次排序；同一张卡重复答不会越堆越多。"""
    kept = [r for r in answers.get(task_id, []) if r.get("round", 0) != round_no]
    return {**answers, task_id: sorted(kept + new, key=lambda r: r.get("round", 0))}
