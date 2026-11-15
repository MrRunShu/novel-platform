"""「章节规划」的 LangGraph 图：先用问题卡和作者讨论，再起草卷纲或故事卡，作者审阅同意后才写盘。

  START -> question -> answer -> question ... -> draft -> review -> commit -> END
  调模型的节点（question 追问、draft）出错 -> error_pause（等作者 retry / 退回 / 放弃）-> 回到出错的节点
  answer、review、error_pause 里作者都可以放弃（END）或退回前面的问题卡

- 节点只做一件事；读写文件走 storage.py，拼输入走 context.py，调模型走 llm.ask，解析走 parsing.py。
- 图的状态里只放纯数据：卷纲和已有故事卡永远从磁盘现读，不在状态里攒副本；draft 只放当前还没写盘的稿子。
- answer、review、error_pause 用 interrupt() 暂停等人。恢复时节点从头重跑，所以 interrupt 之前不能有副作用；
  写盘只在 commit 里，它在 interrupt 之后。
- 回复的合法性由调用方（service）在 resume 之前校验，这里只管流向。

一张图服务四个目标：outline（卷纲，一卷一份整段文字）、card（故事卡，一次一张）、
chapter（章，挂在某张故事卡下，一次一章）和 card_edit（按作者的意见改一张已有的故事卡）。
它们的区别都放在 TARGETS 配置表里，图里不出现 if target == 'card' 这类分支：
将来多一个目标只加一行配置，不用改流程。
"""

from pathlib import Path
from typing import Callable, Optional, TypedDict

from langchain_core.language_models import BaseChatModel
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from novel_platform import context, storage
from novel_platform.discussion import catch_model_errors, rounds_of, records, prefill, SKIPPED
from novel_platform.errors import InvalidInput
from novel_platform.llm import ask, load_prompt
from novel_platform.parsing import parse_chapter, parse_outline, parse_taskcard, parse_followup


# total=False 只是让 TypedDict 允许缺字段；所有字段都由 start_input 初始化，节点里可以直接 state['x'] 读
class PlanState(TypedDict, total=False):
    novel_id: str
    target: str  # 'outline' / 'card' / 'chapter' / 'card_edit'
    card_id: str  # chapter、card_edit 目标用：这一章属于 / 要改哪张故事卡；其余目标为 ''
    idea: str  # 作者的一句话想法（写章时是这一章的要求），可空
    round: int  # 正在展示的问题卡是第几轮（0 = 指导文件里的固定首卡）
    cards: list  # 下标就是轮次：cards[0] 是 None 占位（首卡取自指导文件，不存副本），之后是模型追问出的卡
    answers: list  # 平铺的问答记录，每条 {'id', 'question', 'answer', 'round', 'choices', 'text'}，格式同 discussion.records 的输出
    card: Optional[dict]  # 等作者回答的问题卡 {'questions': [...]}；None 表示不用再问，进起草
    draft: dict  # 当前草稿：outline 是 {'body'}；card 是 {'id', 'position', 'body'}，id 在首次起草时生成，重写沿用；chapter 是 {'title', 'body'}；card_edit 是 {'position', 'body'}（改的是已有的卡，id 取 card_id）
    feedback: str  # 作者对上一版草稿的修改意见
    revision: int  # 已重写几次
    decision: Optional[dict]  # 作者最近一次的回复（出错暂停时额外记 'node'，retry 回到它）
    error: Optional[dict]  # 模型出错时 {'node', 'message'}，没出错为 None
    result: Optional[
        dict
    ]  # 走完后的结果：同意写盘后是 {'target', 'id'}（outline 没有 id 则只有 target；chapter 是 {'target', 'card_id', 'no'}；card_edit 是 {'target', 'card_id'}）；放弃是 {'discarded': True}


def start_input(novel_id: str, target: str, idea: str, card_id: str = "", guide: Optional[dict] = None) -> dict:
    """一次新运行的初始状态。同一个 thread_id 的状态通道会在两次运行之间保留（失败残留），
    所以所有运行级字段都在这里显式重置。
    目标配置有 seed_answer_id 时，作者启动时写的话（idea）预填成首卡那道题的第 0 轮回答：
    question 节点见已有回答就不再展示首卡，直接让模型判断够不够；回到首卡时意见还在，可以改。"""
    answers = []
    seed_id = TARGETS.get(target, {}).get("seed_answer_id")
    if seed_id:
        if guide is None:
            raise InvalidInput(f"目标 {target!r} 需要规划指导文件才能预填回答")
        question = next((q["question"] for q in plan_task(guide, target)["questions"] if q["id"] == seed_id), None)
        if question is None:
            raise InvalidInput(f"规划指导文件里目标 {target!r} 缺少 id 为 {seed_id!r} 的题")
        text = idea.strip()
        answers = [{"id": seed_id, "question": question, "answer": text, "round": 0, "choices": [], "text": text}]
    return {
        "novel_id": novel_id,
        "target": target,
        "card_id": card_id,
        "idea": idea,
        "round": 0,
        "cards": [None],
        "answers": answers,
        "card": None,
        "draft": {},
        "feedback": "",
        "revision": 0,
        "decision": None,
        "error": None,
        "result": None,
    }


def plan_task(guide: dict, target: str) -> dict:
    """本次要生成什么：从规划指导文件取该目标，组成 context.plan_input 的 task 参数。"""
    for item in guide["targets"]:
        if item["id"] == target:
            return {
                "title": item["title"],
                "spec": item["spec"],
                "required": item["required"],
                "questions": item["questions"],
            }
    raise InvalidInput(f"没有这个规划目标: {target!r}")


def _write_outline(root: Path, novel_id: str, state: dict) -> dict:
    storage.write_outline(root, novel_id, state["draft"]["body"])
    return {}


def _write_card(root: Path, novel_id: str, state: dict) -> dict:
    draft = state["draft"]
    storage.add_card(root, novel_id, draft["id"], draft["position"], draft["body"])
    return {"id": draft["id"]}


def _write_card_edit(root: Path, novel_id: str, state: dict) -> dict:
    draft = state["draft"]
    storage.write_card(root, novel_id, state["card_id"], draft["position"], draft["body"])
    return {"card_id": state["card_id"]}


def _write_chapter(root: Path, novel_id: str, state: dict) -> dict:
    draft = state["draft"]
    chapter = storage.add_card_chapter(root, novel_id, state["card_id"], draft["title"], draft["body"])
    return {"card_id": state["card_id"], "no": chapter["no"]}


def _revision_args(state: dict, revising: bool) -> dict:
    """重写时才带上一版稿子和作者的修改意见；追问时（revising 为 False）两者都不带。
    previous 为 None 表示没有上一版，不能传空稿子，否则会被当成有上一版。"""
    if not revising:
        return {"feedback": "", "previous": None}
    return {"feedback": state["feedback"], "previous": state["draft"] if state["feedback"] else None}


# 下面三个函数是 TARGETS 里的 input：把这个目标要给模型看的东西拼成文本，追问和起草共用。
# ctx 是 {'root', 'novel_id', 'doc_names', 'task', 'title'}；revising 在追问时为 False、起草时为 True。
def _plan_text(ctx: dict, state: dict, revising: bool, outline, cards) -> str:
    args = _revision_args(state, revising)
    previous = args["previous"]["body"] if args["previous"] else None
    docs = storage.read_docs(ctx["root"], ctx["novel_id"], ctx["doc_names"])
    return context.plan_input(
        ctx["task"],
        docs,
        state["answers"],
        state["idea"],
        ctx["title"],
        outline=outline,
        cards=cards,
        feedback=args["feedback"],
        previous=previous,
    )


def _outline_input(ctx: dict, state: dict, revising: bool) -> str:
    return _plan_text(ctx, state, revising, None, None)  # 卷纲是最上层，不需要参考别的规划文件


def _card_input(ctx: dict, state: dict, revising: bool) -> str:
    # 故事卡要对着卷纲和已有的故事卡写，才不会重复、脱节
    return _plan_text(
        ctx,
        state,
        revising,
        storage.read_outline(ctx["root"], ctx["novel_id"]),
        storage.read_cards(ctx["root"], ctx["novel_id"]),
    )


def _card_as_draft_text(position: str, body: str) -> str:
    """旧卡和上一版草稿都写成起草输出的格式，模型照着改，建议位置才不会在改的过程中丢掉。"""
    return f"【建议位置】\n{position or '不指定'}\n【故事卡】\n{body}"


def _edit_card_text(ctx: dict, state: dict, revising: bool) -> str:
    """改已有的故事卡。不走 _revision_args：这个目标第一次起草时就有“上一版”（旧卡）。
    三种状态，previous / feedback 各取：
    - 追问（revising 为 False）：previous 是旧卡，feedback 为空，模型只判断意见够不够清楚；
    - 首次起草（revising 且作者还没提重写意见）：previous 是旧卡，feedback 是作者的改卡意见；
    - 重写（revising 且有 state['feedback']）：previous 是上一版草稿，feedback 是对草稿的意见，在草稿上接着改而不是回到旧卡。
    意见取第 0 轮里的 change 回答；作者在首卡点了跳过时那条被换成“作者跳过”，退回启动时的原话。"""
    root, novel_id = ctx["root"], ctx["novel_id"]
    old = storage.read_card(root, novel_id, state["card_id"])
    opinion = next((a["answer"] for a in state["answers"] if a["round"] == 0 and a["id"] == "change"), state["idea"])
    previous, feedback = _card_as_draft_text(old["position"], old["body"]), ""
    if revising and state["feedback"]:
        previous, feedback = _card_as_draft_text(state["draft"]["position"], state["draft"]["body"]), state["feedback"]
    elif revising:
        feedback = opinion
    docs = storage.read_docs(root, novel_id, ctx["doc_names"])
    others = [c for c in storage.read_cards(root, novel_id) if c["id"] != state["card_id"]]  # 留着自己，模型会躲开自己
    return context.plan_input(
        ctx["task"],
        docs,
        state["answers"],
        "",
        ctx["title"],
        outline=storage.read_outline(root, novel_id),
        cards=others,
        feedback=feedback,
        previous=previous,
    )


def _chapter_input(ctx: dict, state: dict, revising: bool) -> str:
    root, novel_id = ctx["root"], ctx["novel_id"]
    docs = storage.read_docs(root, novel_id, ctx["doc_names"])
    return context.chapter_input(
        ctx["task"],
        docs,
        storage.read_outline(root, novel_id),
        storage.read_card(root, novel_id, state["card_id"]),
        storage.read_card_chapters(root, novel_id, state["card_id"]),
        load_prompt("writing_skill"),
        state["answers"],
        state["idea"],
        **_revision_args(state, revising),
    )


# 四个目标的全部差异。图的流程对它们一视同仁，只通过这张表取值。
# editable：作者能不能直接改稿子；章不能，只能提意见让模型重写。
# locks_card：进行中的这次规划占着 card_id 那张卡，删卡前要先放弃它。
# seed_answer_id：启动时把作者写的话预填成首卡这道题的回答（见 start_input）。
TARGETS = {
    "outline": {
        "draft_role": "plan_outline_draft",
        "parse": parse_outline,
        "has_id": False,
        "editable": True,
        "locks_card": False,
        "input": _outline_input,
        "write": _write_outline,
    },
    "card": {
        "draft_role": "plan_card_draft",
        "parse": parse_taskcard,
        "has_id": True,
        "editable": True,
        "locks_card": False,
        "input": _card_input,
        "write": _write_card,
    },
    "chapter": {
        "draft_role": "plan_chapter_draft",
        "parse": parse_chapter,
        "has_id": False,
        "editable": False,
        "locks_card": True,
        "input": _chapter_input,
        "write": _write_chapter,
    },
    "card_edit": {
        "draft_role": "plan_card_draft",
        "parse": parse_taskcard,
        "has_id": False,
        "editable": True,
        "locks_card": True,
        "seed_answer_id": "change",
        "input": _edit_card_text,
        "write": _write_card_edit,
    },
}


def build_plan_graph(
    plan_guide: dict, root: Path, novel_id: str, doc_names: list, get_model: Callable[[], BaseChatModel], checkpointer
):
    """plan_guide 是 parse_plan_guide 校验过的规划指导文件；root、novel_id 定位这本小说；
    doc_names 是起草时作为背景带上的设定文件名；get_model 是工厂：没配 key 也能启动，调用时才报错。"""
    # 追问轮数由指导文件定；question 节点要用它判断是否还能追问
    guide_max_rounds = plan_guide["max_rounds"]

    def task_of(state: PlanState) -> dict:
        return plan_task(plan_guide, state["target"])

    def cfg_of(state: PlanState) -> dict:
        return TARGETS[state["target"]]

    def can_back(state: PlanState) -> bool:
        return bool(state["answers"])

    def _reopen(state: PlanState, target_round: int) -> dict:
        """回到第 target_round 轮的问题卡：保留这一轮及以前的卡和问答（这一轮的答案留给前端预填），
        丢掉之后的（它们会重新生成）；清掉修改意见和旧稿，免得带进下一次起草。
        answer（退回上一轮）、review（退回最后一轮）、error_pause（出错后退回）都走这里，退回的规则只在这一处写。"""
        if target_round == 0:  # 首卡不存副本，永远取指导文件里的固定卡
            card = {"questions": task_of(state)["questions"]}
        else:
            card = state["cards"][target_round]
        return {
            "round": target_round,
            "cards": state["cards"][: target_round + 1],
            "answers": [r for r in state["answers"] if r.get("round", 0) <= target_round],
            "card": card,
            "feedback": "",
            "draft": {},
            "revision": 0,
        }

    def model_input(state: PlanState, revising: bool) -> str:
        """给模型的输入文本，怎么拼由目标配置里的 input 定。书名每次现读（作者可能中途改名）。"""
        ctx = {
            "root": root,
            "novel_id": novel_id,
            "doc_names": doc_names,
            "task": task_of(state),
            "title": storage.get_meta(root, novel_id)["title"],
        }
        return cfg_of(state)["input"](ctx, state, revising)

    @catch_model_errors
    def question(state: PlanState) -> dict:
        """决定下一张问题卡，或者决定不再问。

        契约：
        - 读 state 的 target、idea、answers、cards、round；返回要更新的字段。
        - 无作答记录（rounds_of(answers) == 0 且 answers 为空）：用指导文件里该目标的固定首卡
          plan_task(plan_guide, target)['questions']，不调模型，返回 card={'questions': ...}、round=0。
        - 已追问轮数（rounds_of(answers)）>= guide_max_rounds：不再调模型，返回 card=None（进起草）。
        - 否则用 model_input(state, False) 拼输入（不带上一版稿子和修改意见），再
          ask(get_model(), 'plan_followup', text, parse_followup, format_retries=1)。
        - 模型判 done：返回 card=None（进起草）。
        - 否则把新卡追加进 cards，返回 card=新卡、cards=追加后的列表、round=len(cards)-1。
        - card 为 None 表示不用再问，路由会进起草；出错由 catch_model_errors 记进 error。
        """
        if state["answers"] == []:
            return {"card": {"questions": plan_task(plan_guide, state["target"])["questions"]}}
        if rounds_of(state["answers"]) >= guide_max_rounds:
            return {"card": None}
        text = model_input(state, False)
        new = ask(get_model(), "plan_followup", text, parse_followup, format_retries=1)
        cards = state["cards"] + [new["card"]]
        if new["done"]:
            return {"card": None}
        return {"card": new["card"], "cards": cards, "round": len(cards) - 1}

    def answer(state: PlanState) -> dict:
        """展示问题卡，等作者回答。

        契约：
        - interrupt({'kind': 'question', 'target': state['target'], 'card': state['card'], 'round': state['round'],
          'answers': prefill(state['answers'], state['round']), 'can_back': state['round'] > 0})。
        - 按 reply['action']：
          'answer'：用 discussion.records(state['card'], reply['answers'], state['round']) 整理后替换本轮记录
            （同一轮不重复堆积：先去掉旧的本轮记录再并入，按轮次排序）；
          'skip'：本轮记一条 discussion.SKIPPED（补上 round、choices、text）；
          'back_round'：返回 _reopen(state, state['round'] - 1)；
          'discard'：返回 {'result': {'discarded': True}}。
        - 所有分支都要返回 'decision': reply。
        - 'answer' 但整张卡一题都没答（records 为空）：当作 'skip' 处理，decision 也记成 {'action': 'skip'}。
          否则 answers 仍为空，question 会再发同一张首卡，作者永远出不去（世界观的 answer 节点同样处理）。
        - interrupt 之前不能有副作用（恢复时节点从头重跑）。
        """
        reply = interrupt(
            {
                "kind": "question",
                "target": state["target"],
                "card_id": state.get("card_id", ""),
                "card": state["card"],
                "round": state["round"],
                "answers": prefill(state["answers"], state["round"]),
                "can_back": state["round"] > 0,
            }
        )
        new = []
        if reply["action"] == "answer":
            new = records(state["card"], reply["answers"], state["round"])
            if not new:  # 整张卡一题都没答，当作跳过：只改动作，下面的 skip 分支统一记「作者跳过」
                reply = {"action": "skip"}
        if reply["action"] == "skip":
            new = [{**SKIPPED, "round": state["round"], "choices": [], "text": ""}]
        if reply["action"] == "back_round":
            return {"decision": reply, **_reopen(state, state["round"] - 1)}
        if reply["action"] == "discard":
            return {"decision": reply, "result": {"discarded": True}}
        old = [a for a in state["answers"] if a["round"] != state["round"]]
        merged = sorted(old + new, key=lambda r: r["round"])
        return {"decision": reply, "answers": merged}

    @catch_model_errors
    def draft(state: PlanState) -> dict:
        cfg = cfg_of(state)
        text = model_input(state, True)
        new = ask(get_model(), cfg["draft_role"], text, cfg["parse"], format_retries=1)
        if cfg["has_id"]:  # 重写沿用第一次起草时生成的 id
            new = {**new, "id": state["draft"].get("id") or storage.new_card_id(root, novel_id)}
        return {"draft": new}

    def review(state: PlanState) -> dict:
        """展示草稿，等作者审阅。

        契约：
        - interrupt({'kind': 'review', 'target': state['target'], 'draft': state['draft'], 'revision': state['revision'],
          'round': rounds_of(state['answers']), 'can_back': can_back(state)})。
        - 按 reply['action']：
          'approve'：只记 decision；
          'object'：feedback=reply['feedback']、revision=state['revision'] + 1；
          'edit'：draft 换成 {**state['draft'], 'body': reply['body']}，reply 里有 'position' 时再更新 'position'
            （outline 目标没有 position，不要给它加）；
          'back_round'：返回 _reopen(state, rounds_of(state['answers']))；
          'discard'：返回 {'result': {'discarded': True}}。
        - 所有分支都要返回 'decision': reply。
        - interrupt 之前不能有副作用。
        """
        reply = interrupt(
            {
                "kind": "review",
                "target": state["target"],
                "card_id": state.get("card_id", ""),
                "draft": state["draft"],
                "revision": state["revision"],
                "round": rounds_of(state["answers"]),
                "can_back": can_back(state),
            }
        )
        if reply["action"] == "object":
            return {"decision": reply, "feedback": reply["feedback"], "revision": state["revision"] + 1}
        if reply["action"] == "discard":
            return {"decision": reply, "result": {"discarded": True}}
        if reply["action"] == "back_round":
            return {"decision": reply, **_reopen(state, rounds_of(state["answers"]))}
        if reply["action"] == "edit":
            new_draft = {**state["draft"], "body": reply["body"]}
            if "position" in reply:
                new_draft["position"] = reply["position"]
            return {"decision": reply, "draft": new_draft}
        return {"decision": reply}

    def commit(state: PlanState) -> dict:
        # 唯一写盘的节点
        result = {"target": state["target"], **cfg_of(state)["write"](root, novel_id, state)}
        return {"result": result}

    def error_pause(state: PlanState) -> dict:
        error = state["error"]
        reply = interrupt(
            {
                "kind": "error",
                "target": state["target"],
                "card_id": state.get("card_id", ""),
                "message": error["message"],
                "can_back": can_back(state),
            }
        )
        update = {"decision": {**reply, "node": error["node"]}, "error": None}
        if reply["action"] == "back_round":  # 退回最后答的那一轮，答案预填
            update.update(_reopen(state, rounds_of(state["answers"])))
        elif reply["action"] == "discard":
            update["result"] = {"discarded": True}
        return update

    def after_question(state: PlanState) -> str:
        if state["error"]:
            return "error_pause"
        return "answer" if state["card"] else "draft"

    def after_answer(state: PlanState) -> str:
        return {"answer": "question", "skip": "draft", "back_round": "answer", "discard": END}[
            state["decision"]["action"]
        ]

    def after_draft(state: PlanState) -> str:
        return "error_pause" if state["error"] else "review"

    def after_review(state: PlanState) -> str:
        return {"approve": "commit", "object": "draft", "edit": "review", "back_round": "answer", "discard": END}[
            state["decision"]["action"]
        ]

    def after_error(state: PlanState) -> str:
        return {"retry": state["decision"]["node"], "back_round": "answer", "discard": END}[state["decision"]["action"]]

    g = StateGraph(PlanState)
    for fn in (question, answer, draft, review, commit, error_pause):
        g.add_node(fn.__name__, fn)
    g.add_edge(START, "question")
    g.add_conditional_edges("question", after_question, ["error_pause", "answer", "draft"])
    g.add_conditional_edges("answer", after_answer, ["question", "draft", "answer", END])
    g.add_conditional_edges("draft", after_draft, ["error_pause", "review"])
    g.add_conditional_edges("review", after_review, ["commit", "draft", "review", "answer", END])
    g.add_edge("commit", END)
    g.add_conditional_edges("error_pause", after_error, ["question", "draft", "answer", END])
    return g.compile(checkpointer=checkpointer)
