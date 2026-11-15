"""「世界观补完」的 LangGraph 图：详细模式一步一步问，快速模式直接起草；设定写进文件，系统只提醒、不替作者做主。

  详细：START -> question -> answer -> question ... -> draft -> step_review -> commit_step -> 下一步 question
  快速：START -> draft -> commit_step -> 下一步 draft ... -> final_review -> confirm -> END
  调模型的节点（question 追问、draft、final_review）出错 -> error_pause（等作者 retry）-> 回到出错的节点
  作者意见（审阅页的反对、跳回页的写意见，共用一条路）：-> question（带意见和当前稿子；done 或出卡 -> answer）-> draft -> step_review
  跳回改已定稿的站：goto -> step_edit（停放跳走前那一站的进行状态）-> ... -> come_home（还原，回到跳走前的暂停节点）

- 节点只做一件事；读写设定走 storage.py，拼输入走 context.py，调模型走 llm.ask，解析走 parsing.py。
- 图的状态里只放纯数据：设定永远从磁盘现读，不在状态里攒副本；draft 只放当前这一步刚起草、还没写盘的新稿。
- answer、step_review、confirm、error_pause 用 interrupt() 暂停等人。恢复时节点从头重跑，所以 interrupt 之前不能有副作用；
  写盘全在 commit_step 里，它在 interrupt 之后。
- 回复的合法性由调用方（service）在 resume 之前校验，这里只管流向。
"""

from pathlib import Path
from typing import Callable, Optional, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from novel_platform import context, storage
from novel_platform.discussion import SKIPPED, catch_model_errors, prefill, records, rounds_of
from novel_platform.errors import InvalidInput
from novel_platform.llm import ask
from novel_platform.parsing import parse_docs, parse_followup, parse_issues


# total=False 只是让 TypedDict 允许缺字段；所有字段都由 start_input 初始化，节点里可以直接 state['x'] 读
class WorldState(TypedDict, total=False):
    novel_id: str
    mode: str  # 'detailed' / 'quick'
    idea: str  # 作者的一句话想法（快速模式用）
    step: int  # 当前第几步（下标）
    rounds: int  # 本步已追问几轮
    round: int  # 正在展示的问题卡是本步第几轮（0 = 指导文件里的固定卡）
    cards: (
        dict  # {步骤 id: [None, 第 1 轮追问卡, 第 2 轮…]}，下标就是轮次；用列表不用字典，断点库序列化后整数键会变字符串
    )
    return_node: str  # 跳走前所在的暂停节点，跳回页的出口都回到它
    return_step: int  # 跳走前的站（下标）
    parked: Optional[dict]  # 跳走期间停放的「跳走前那一站」的进行状态（见 _IDLE 的字段）；None = 没跳走
    answers: dict  # {步骤 id: [{'id', 'question', 'answer', 'round', 'choices', 'text'}]}
    card: Optional[dict]  # 等作者回答的问题卡 {'questions': [...]}
    suggestions: list  # 本步的建议（追问判断 done 时给出）
    draft: dict  # {文件名: 全文}：本步刚起草、还没写盘的新稿
    feedback: str  # 作者对当前稿子的意见；非空 = 本站正在走意见流程，直到写盘或退回上一轮才清掉
    issues: list  # 通读发现的漏洞
    focus_issue: Optional[dict]  # 从通读页某条问题跳去改时，那条问题；可编辑页带出来给作者对照
    decision: Optional[dict]  # 作者最近一次的回复（出错暂停时记 retry 要回到的节点）
    error: Optional[dict]  # 模型出错时 {'node', 'message'}，没出错为 None


def step_index(guide: dict, step_id: str) -> int:
    """步骤 id 在指导文件 steps[] 里的下标；没有这一步抛 InvalidInput。定位步骤只在这一处写。"""
    for index, step in enumerate(guide["steps"]):
        if step["id"] == step_id:
            return index
    raise InvalidInput(f"没有这个步骤: {step_id!r}")


def doc_step(guide: dict, doc: str) -> Optional[str]:
    """某份设定文件属于哪一步（取第一个拥有它的步骤的 id）；没有步骤拥有它返回 None。文件到步骤的映射只在这一处写。"""
    for step in guide["steps"]:
        if doc in step["docs"]:
            return step["id"]
    return None


def start_input(novel_id: str, mode: str, idea: str, step_index: int = 0) -> dict:
    """一次新运行的初始状态。同一个 thread_id 的状态通道会在两次运行之间保留（失败残留），
    所以所有运行级字段都在这里显式重置。step_index 指定从第几步开始（下标），缺省第 1 步。"""
    return {
        "novel_id": novel_id,
        "mode": mode,
        "idea": idea,
        "step": step_index,
        "rounds": 0,
        "round": 0,
        "cards": {},
        "return_node": "",
        "return_step": 0,
        "answers": {},
        "card": None,
        "suggestions": [],
        "draft": {},
        "feedback": "",
        "issues": [],
        "focus_issue": None,
        "decision": None,
        "error": None,
        "parked": None,
    }


def step_task(guide: dict, step_id: str) -> dict:
    """本步任务：从指导文件的 steps[] 和顶层 docs[].spec 组出来，拼成文本由 context 负责。"""
    step = next(s for s in guide["steps"] if s["id"] == step_id)
    specs = {d["name"]: d["spec"] for d in guide["docs"]}
    return {
        "title": step["title"],
        "required": step["required"],
        "docs": [{"name": name, "spec": specs[name]} for name in step["docs"]],
        "questions": step["questions"],
    }


def _card_at(state: WorldState, step: dict, round_no: int) -> dict:
    """某一步第 round_no 轮的问题卡：第 0 轮是指导文件里的固定卡（不存副本），其余从 state['cards'] 取。"""
    if round_no == 0:
        return {"questions": step["questions"]}
    return state["cards"][step["id"]][round_no]


def _put_round(answers: dict, step_id: str, round_no: int, records: list) -> dict:
    """替换某一步某一轮的记录，其它轮保留，按轮次排序；同一张卡重复答不会越堆越多。"""
    kept = [r for r in answers.get(step_id, []) if r.get("round", 0) != round_no]
    return {**answers, step_id: sorted(kept + records, key=lambda r: r.get("round", 0))}


def _missing(step: dict, records: list) -> list:
    """用本步 required 对比已答项，生成一句「还缺：…」；没缺返回空列表。"""
    answered = {r["id"] for r in records}
    headers = [q["header"] for q in step["questions"] if q["id"] in step["required"] and q["id"] not in answered]
    return ["还缺：" + "、".join(headers)] if headers else []


# 跳走时要停放的、属于「正在进行的那一站」的标量状态；answers / cards 按步骤 id 分开存，跳去别的站不会碰到它们
_SNAPSHOT_KEYS = ("answers", "cards")
_IDLE = {"card": None, "round": 0, "rounds": 0, "draft": {}, "feedback": "", "suggestions": []}


def _jump(state: WorldState, node: str, target: int, issue: Optional[dict] = None) -> dict:
    """跳去改已定稿的站 target：把跳走前那一站的进行状态停放起来，跳过去的站从空白开始（意见流程会用到这些字段）。
    focus_issue 每次跳走都重置：非通读页跳走时清掉上一次残留的问题。"""
    parked = {key: state.get(key, idle) for key, idle in _IDLE.items()}
    parked["snapshot"] = {
        key: state.get(key, {}) for key in _SNAPSHOT_KEYS
    }  # 放弃修改时还原：意见轮会往被改的站写答案和卡
    return {
        **_IDLE,
        "parked": parked,
        "return_node": node,
        "return_step": state["step"],
        "step": target,
        "focus_issue": issue,
    }


def build_worldbuild_graph(
    guide: dict, root: Path, novel_id: str, get_model: Callable[[], BaseChatModel], checkpointer
):
    """guide 是 parse_guide 校验过的指导文件；root、novel_id 定位这本小说（节点里读写设定）；
    get_model 是工厂：没配 key 也能启动，调用时才报错。"""
    steps = guide["steps"]
    total = len(steps)
    doc_names = [d["name"] for d in guide["docs"]]

    def where(state: WorldState) -> dict:
        """暂停内容里共有的位置信息；通读 / 出错时步骤已走完，取最后一步。"""
        index = min(state["step"], total - 1)
        away = bool(state.get("parked"))
        return {
            "step": steps[index]["id"],
            "index": index,
            "total": total,
            "title": steps[index]["title"],
            "current": state["return_step"] if away else state["step"],  # 跳走时，进度条上的「当前」是跳走前那一站
            "away": away,
            "steps": [{"title": s["title"], "id": s["id"]} for s in steps],
        }

    def names_of(state: WorldState) -> list:
        return [d["name"] for d in step_task(guide, steps[state["step"]]["id"])["docs"]]

    def current_docs(state: WorldState) -> dict:
        """本站眼下的稿子：没写盘的新稿（或作者在跳回页编辑框里的文字）优先，否则是磁盘上的。"""
        return state["draft"] or storage.read_docs(root, novel_id, names_of(state))

    @catch_model_errors
    def question(state: WorldState) -> dict:
        step = steps[state["step"]]
        records = state["answers"].get(step["id"], [])
        opinion = state.get("feedback", "")  # 有作者意见：问的是「怎么改」，不受固定卡和轮数上限约束
        if not records and not opinion:  # 固定问题还没发过：直接用指导文件里的问题，不调模型
            return {"card": {"questions": step["questions"]}, "suggestions": [], "round": 0}
        rounds = max(state.get("rounds", 0), rounds_of(records))  # 老断点没有 rounds，用记录里的最大轮次兜底
        if rounds >= guide["max_rounds"] and not opinion:  # 追问上限由程序卡住，不再调模型
            return {"card": None, "suggestions": _missing(step, records)}
        text = context.followup_input(
            step_task(guide, step["id"]),
            records,
            storage.read_docs(root, novel_id, doc_names),
            current_docs(state) if opinion else None,
            opinion,
        )
        reply = ask(get_model(), "worldbuild_followup", text, parse_followup, format_retries=1)
        if reply["done"]:
            return {"card": None, "suggestions": reply["suggestions"]}
        step_id = step["id"]
        old_cards = state.get("cards", {})
        seen = old_cards.get(step_id, [None])
        cards = {
            **old_cards,
            step_id: seen + [None] * (rounds + 1 - len(seen)) + [reply["card"]],
        }  # 下标 = 轮次；跳回改的站可能没存过卡
        return {"card": reply["card"], "suggestions": [], "rounds": rounds + 1, "round": rounds + 1, "cards": cards}

    def after_question(state: WorldState) -> str:
        if state["error"]:
            return "error_pause"
        return "answer" if state["card"] else "draft"

    def _reopen_round(state: WorldState, target: int) -> dict:
        """回到本步第 target 轮的问题卡：保留第 target 轮及以前的卡和问答（第 target 轮的答案用来预填），
        丢掉之后的（它们会重新生成）；清掉反对意见和旧稿，免得带进下一次起草。target 由调用方算好。"""
        step = steps[state["step"]]
        step_id = step["id"]
        cards = {**state["cards"], step_id: state["cards"].get(step_id, [None])[: target + 1]}
        kept = [r for r in state["answers"].get(step_id, []) if r.get("round", 0) <= target]
        return {
            "round": target,
            "rounds": target,
            "cards": cards,
            "card": _card_at({**state, "cards": cards}, step, target),
            "answers": {**state["answers"], step_id: kept},
            "feedback": "",
            "draft": {},
            "suggestions": [],
        }

    def answer(state: WorldState) -> dict:
        step_id = steps[state["step"]]["id"]
        round_no = state.get("round", 0)
        reply = interrupt(
            {
                "kind": "question",
                **where(state),
                "card": state["card"],
                "opinion": bool(state.get("feedback")),
                "round": round_no,
                "answers": prefill(state["answers"].get(step_id, []), round_no),
            }
        )
        action = reply["action"]
        if action == "answer":
            new = records(state["card"], reply["answers"], round_no)
            if new:
                return {"decision": reply, "answers": _put_round(state["answers"], step_id, round_no, new)}
            reply, action = {"action": "skip"}, "skip"  # 全空回答当作作者跳过，不再发同一张卡
        if action == "skip":
            skipped = {**SKIPPED, "round": round_no, "choices": [], "text": ""}
            return {
                "decision": reply,
                "answers": _put_round(state["answers"], step_id, round_no, [skipped]),
                "suggestions": [],
            }
        if action == "back_round":  # 当前这张卡还没答，退到上一轮
            return {"decision": reply, **_reopen_round(state, round_no - 1)}
        if action == "goto":
            return {**_jump(state, "answer", step_index(guide, reply["step"])), "decision": reply}
        if action == "rest_auto":
            return {"decision": reply, "mode": "quick"}
        if action == "cancel":  # 只有跳回期间才放得进来（service 校验）：放弃本次修改
            return {"decision": reply}
        # back：回到上一步的审阅；已答的不清空，磁盘上的文件就是它的稿子
        return {"decision": reply, "step": state["step"] - 1, "rounds": 0, "draft": {}, "suggestions": []}

    def after_answer(state: WorldState) -> str:
        action = state["decision"]["action"]
        if action == "answer" and state.get("feedback"):  # 意见卡答完直接按意见重写，不再追问
            return "draft"
        return {
            "answer": "question",
            "skip": "draft",
            "rest_auto": "draft",
            "back": "step_review",
            "back_round": "answer",
            "goto": "step_edit",
            "cancel": "come_home",
        }[action]

    @catch_model_errors
    def draft(state: WorldState) -> dict:
        step_id = steps[state["step"]]["id"]
        names = names_of(state)
        text = context.draft_input(
            step_task(guide, step_id),
            state["answers"].get(step_id, []),
            state["idea"] if state["mode"] == "quick" else "",
            storage.read_docs(root, novel_id, doc_names),
            state["feedback"],
            current_docs(state),  # 有意见时它是被反对的上一版
        )
        new = ask(get_model(), "worldbuild_draft", text, lambda reply: parse_docs(reply, names), format_retries=1)
        return {"draft": new}

    def after_draft(state: WorldState) -> str:
        if state["error"]:
            return "error_pause"
        # 跳回改的站，重写后也要作者看过才写盘，快速模式也一样
        return "step_review" if state["mode"] == "detailed" or state.get("parked") else "commit_step"

    def step_edit(state: WorldState):
        docs = storage.read_docs(root, novel_id, names_of(state))
        reply = interrupt({"kind": "step_edit", **where(state), "docs": docs, "issue": state.get("focus_issue")})
        action = reply["action"]
        if action == "object":  # 不写盘：编辑框里的文字当「当前稿子」，带意见走意见流程
            return {"decision": reply, "draft": reply["docs"], "feedback": reply["feedback"]}
        if action == "next":
            if state["step"] + 1 < state["return_step"]:  # 翻到下一站的跳回页
                return {"decision": reply, "step": state["step"] + 1, "focus_issue": None}
            return {"decision": {"action": "cancel"}}  # 下一站就是跳走前那一站：等于回去
        if action == "save":
            storage.write_docs(root, novel_id, reply["docs"], doc_names)
        return {"decision": reply}  # save / cancel：回到跳走前的页面

    def after_step_edit(state: WorldState) -> str:
        action = state["decision"]["action"]
        if action == "object":
            return "question"
        return "step_edit" if action == "next" else "come_home"

    def come_home(state: WorldState) -> dict:
        """跳回期间的所有出口都经过这里：还原跳走前那一站的进行状态，回到跳走前的暂停节点。不清空、不重问。"""
        home = dict(state.get("parked") or {})  # 老断点停在旧版 step_edit 时没有 parked
        snapshot = home.pop("snapshot", None)
        if state["decision"]["action"] == "cancel" and snapshot:  # 放弃：被改的那一站的问答也回到跳走时的样子
            home.update(snapshot)
        return {**home, "parked": None, "step": state["return_step"], "focus_issue": None}

    def after_come_home(state: WorldState) -> str:
        return state["return_node"]

    def step_review(state: WorldState) -> dict:
        # draft 为空（从下一步 back 回来）时，本步的文件就在磁盘上
        docs = current_docs(state)
        records = state["answers"].get(steps[state["step"]]["id"], [])
        reply = interrupt(
            {
                "kind": "step_review",
                **where(state),
                "docs": docs,
                "suggestions": state["suggestions"],
                "round": rounds_of(records),
            }
        )
        if reply["action"] == "object":
            return {"decision": reply, "feedback": reply["feedback"]}
        if reply["action"] == "back_round":  # 退回「最后答的那一轮」，这张卡作者答过，答案预填
            return {"decision": reply, **_reopen_round(state, rounds_of(records))}
        if reply["action"] == "goto":
            return {**_jump(state, "step_review", step_index(guide, reply["step"])), "decision": reply}
        return {"decision": reply}  # approve / cancel

    def after_step_review(state: WorldState) -> str:
        return {
            "approve": "commit_step",
            "object": "question",
            "back_round": "answer",
            "goto": "step_edit",
            "cancel": "come_home",
        }[state["decision"]["action"]]

    def commit_step(state: WorldState) -> dict:
        # 唯一写盘的节点；draft 为空（从下一步 back 回来后直接同意）则没有新稿可写
        if state["draft"]:
            storage.write_docs(root, novel_id, state["draft"], doc_names)
        return {
            "draft": {},
            "step": state["step"] + 1,
            "rounds": 0,
            "round": 0,
            "feedback": "",
            "suggestions": [],
            "card": None,
        }

    def after_commit(state: WorldState) -> str:
        if state.get("parked"):  # 跳回改的站写完盘，不往下走，回到跳走前的页面
            return "come_home"
        if state["step"] >= total:
            return "final_review"
        return "draft" if state["mode"] == "quick" else "question"

    @catch_model_errors
    def final_review(state: WorldState) -> dict:
        docs = storage.read_docs(root, novel_id, doc_names)
        text = context.review_input(docs)
        issues = ask(get_model(), "worldbuild_review", text, lambda reply: parse_issues(reply, docs), format_retries=1)
        return {"issues": [{**issue, "step": doc_step(guide, issue["doc"])} for issue in issues]}

    def after_final_review(state: WorldState) -> str:
        return "error_pause" if state["error"] else "confirm"

    def confirm(state: WorldState) -> dict:
        reply = interrupt({"kind": "final", **where(state), "issues": state["issues"]})
        if reply["action"] == "redo":  # 从该步的固定卡重来，其他步骤的文件原样保留
            step_id = reply["step"]
            return {
                "decision": reply,
                "step": step_index(guide, step_id),
                "rounds": 0,
                "answers": {**state["answers"], step_id: []},
                "cards": {**state.get("cards", {}), step_id: [None]},
                "mode": "detailed",
                "draft": {},
                "feedback": "",
                "suggestions": [],
                "card": None,
                "issues": [],
                "round": 0,
            }
        if reply["action"] == "goto":
            issue = None if reply.get("issue") is None else state["issues"][reply["issue"]]
            return {**_jump(state, "confirm", step_index(guide, reply["step"]), issue), "decision": reply}
        return {"decision": reply}

    def after_confirm(state: WorldState) -> str:
        if state["decision"]["action"] == "confirm":
            return END
        elif state["decision"]["action"] == "goto":
            return "step_edit"
        else:
            return "question"

    def error_pause(state: WorldState) -> dict:
        error = state["error"]
        reply = interrupt({"kind": "error", **where(state), "message": error["message"]})
        return {"decision": {**reply, "node": error["node"]}, "error": None}

    def after_error(state: WorldState) -> str:
        return state["decision"]["node"]

    def start_route(state: WorldState) -> str:
        return "draft" if state["mode"] == "quick" else "question"

    g = StateGraph(WorldState)
    nodes = (
        question,
        answer,
        draft,
        step_review,
        commit_step,
        final_review,
        confirm,
        error_pause,
        step_edit,
        come_home,
    )
    for fn in nodes:
        g.add_node(fn.__name__, fn)
    g.add_conditional_edges(START, start_route, ["draft", "question"])
    g.add_conditional_edges("question", after_question, ["error_pause", "answer", "draft"])
    g.add_conditional_edges(
        "answer", after_answer, ["question", "draft", "step_review", "step_edit", "answer", "come_home"]
    )
    g.add_conditional_edges("step_edit", after_step_edit, ["step_edit", "question", "come_home"])
    g.add_conditional_edges("come_home", after_come_home, ["answer", "step_review", "confirm"])
    g.add_conditional_edges("draft", after_draft, ["error_pause", "step_review", "commit_step"])
    g.add_conditional_edges(
        "step_review", after_step_review, ["commit_step", "question", "step_edit", "answer", "come_home"]
    )
    g.add_conditional_edges("commit_step", after_commit, ["final_review", "draft", "question", "come_home"])
    g.add_conditional_edges("final_review", after_final_review, ["error_pause", "confirm"])
    g.add_conditional_edges("confirm", after_confirm, [END, "question", "step_edit"])
    g.add_conditional_edges("error_pause", after_error, ["question", "draft", "final_review"])
    return g.compile(checkpointer=checkpointer)
