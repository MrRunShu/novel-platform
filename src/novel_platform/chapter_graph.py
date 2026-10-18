"""「生成一章」的 LangGraph 图：每一章都由用户审阅后决定，系统只提醒、不替用户做主。

  load -> write -> check -> review --approve--> save -> END
    ^                          |  \\--discard--> END（不存）
    +-------------revise------+

- 节点只做一件事：读 / 写 / 查 / 等人审阅 / 存；读写故事状态走 storage.py，拼输入走 context.py，调模型走 llm.ask。
- 图的状态里只放纯数据（字符串、字典、列表）：checkpointer 要把它序列化进断点库。
- check 的结论（含冲突）只是给人看的提醒，图里没有任何"因为冲突而放弃"的分支。
- review 节点用 interrupt() 暂停等人。恢复时它会从头重跑，所以 interrupt 之前不能有副作用；写库全在 save 里。
- revise 回到 load 而不是直接回 write：重写的输入（含上一版草稿和修改意见）由 load 统一拼，
  拼法只在 context.writer_input 一处；暂停期间用户改过的事实也会被重新读到。
- 取舍：save 若失败（例如库被锁），这次的草稿和选择就放弃，重新 generate；不为这种罕见情况再做一套恢复逻辑。
  同理，重写时模型报错，流程停在失败节点，断点里不再有待审阅的章：用户要重新 generate。
- 以后 Agent 需要工具：在图里加节点，或在某个节点里局部用 langchain 的 create_agent。
"""

from typing import Callable, Optional, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from novel_platform import context, storage
from novel_platform.llm import ask
from novel_platform.parsing import parse_chapter, parse_verdicts

_TAIL_CHARS = 500  # 给下一章衔接用的"上一章结尾"长度


class ChapterState(TypedDict, total=False):
    novel_id: str
    instruction: str
    writer_input: str
    facts: list[dict]  # 本次核对用的已确认事实
    draft: Optional[dict]  # {"title", "body", "new_facts"}
    previous_draft: Optional[dict]  # 用户要求重写时，被推翻的上一版草稿；第一次写为 None
    revision_feedback: str  # 用户对上一版的修改意见；第一次写为空
    revision: int  # 已经重写了几次
    verdicts: list[dict]  # [{"fact_id", "verdict", "quote"}]，只是提醒
    decision: Optional[dict]  # 用户的决定：{"action": "approve", "accepted": [...]} / {"action": "revise", "feedback"} / {"action": "discard"}
    chapter: Optional[dict]  # 存下来的章节；没存则为 None


def start_input(novel_id: str, instruction: str) -> dict:
    """一次新运行的初始状态。同一个 thread_id 的状态通道会在两次运行之间保留（失败残留），
    所以所有运行级字段都在这里显式重置，不留上一次的 draft / verdicts / decision / 修改意见。"""
    return {
        "novel_id": novel_id, "instruction": instruction,
        "writer_input": "", "facts": [], "draft": None, "previous_draft": None, "revision_feedback": "", "revision": 0,
        "verdicts": [], "decision": None, "chapter": None,
    }


def pending_review(graph, cfg) -> Optional[dict]:
    """是否在等用户审阅的唯一定义：真正停在 interrupt() 上才算，返回审阅界面所需的内容；否则 None。
    模型报错、解析失败、进程被杀留下的失败检查点 next 也非空，但它们的任务里没有 interrupt，不算。"""
    for task in graph.get_state(cfg).tasks:
        for it in task.interrupts:
            return it.value
    return None


def build_chapter_graph(db, get_model: Callable[[], BaseChatModel], checkpointer):
    """db 是这本小说的故事库连接（节点里读写故事状态）；get_model 是工厂：没配 key 也能启动，调用时才报错。"""

    def load(state: ChapterState) -> dict:
        snap = storage.snapshot(db)
        last = storage.last_chapter(db)
        tail = last["body"][-_TAIL_CHARS:] if last else ""
        text = context.writer_input(
            snap, storage.next_chapter_no(db), state.get("instruction", ""), tail,
            state.get("previous_draft"), state.get("revision_feedback", ""),
        )
        return {"writer_input": text, "facts": context.confirmed_facts(snap)}

    def write(state: ChapterState) -> dict:
        return {"draft": ask(get_model(), "chapter_write", state["writer_input"], parse_chapter, format_retries=1)}

    def check(state: ChapterState) -> dict:
        facts = state["facts"]
        if not facts:
            # 没有事实可核对：不调用模型，省钱，也避免模型对着空清单"编"出问题。
            return {"verdicts": []}
        # 解析要知道事实清单（才能发现漏判），所以收进 lambda。格式不对重试一次：草稿已经花了钱。
        return {
            "verdicts": ask(
                get_model(),
                "consistency_check",
                context.check_input(facts, state["draft"]["body"]),
                lambda reply: parse_verdicts(reply, facts),
                format_retries=1,
            )
        }

    def review(state: ChapterState) -> dict:
        # interrupt 之前不能有副作用：恢复时本节点从头重跑，这次 interrupt() 直接返回用户给的值。
        # 决定的合法性由调用方在 resume 之前校验。
        draft = state["draft"]
        revision = state.get("revision", 0)
        decision = interrupt({
            "draft": draft,
            "verdicts": state["verdicts"],
            "checked_facts": [{"id": f["id"], "text": f["text"]} for f in state["facts"]],
            "revision": revision,
        })
        if decision["action"] == "revise":  # 重写时 draft 会被覆盖，先留一份给模型看
            return {
                "decision": decision, "previous_draft": draft,
                "revision_feedback": decision["feedback"].strip(), "revision": revision + 1,
            }
        return {"decision": decision}

    def after_review(state: ChapterState) -> str:
        return {"approve": "save", "revise": "load", "discard": END}[state["decision"]["action"]]

    def save(state: ChapterState) -> dict:
        d = state["draft"]
        accepted = set(state["decision"].get("accepted", []))
        facts = [(t, i in accepted) for i, t in enumerate(d["new_facts"])]
        return {"chapter": storage.add_chapter_with_facts(db, d["title"], d["body"], facts)}

    g = StateGraph(ChapterState)
    for name, fn in (("load", load), ("write", write), ("check", check), ("review", review), ("save", save)):
        g.add_node(name, fn)
    g.add_edge(START, "load")
    g.add_edge("load", "write")
    g.add_edge("write", "check")
    g.add_edge("check", "review")
    g.add_conditional_edges("review", after_review, ["save", "load", END])
    g.add_edge("save", END)
    return g.compile(checkpointer=checkpointer)
