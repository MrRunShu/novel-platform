"""流程图要做的"任务"配置表：世界观每一站、卷纲、故事卡各一条。

flow/graph 对所有任务一视同仁，只通过 Task 取值；世界观和规划的差异全在这里，图里没有按目标分支的 if。
Task 用 frozen dataclass：只在进程内由指导文件生成，不进断点库（图的状态里只放任务 id），用属性访问比字典键清楚。

ctx 是 {root, novel_id, volume, categories, title}：categories 是 {设定名: 类别}（指导文件登记的），
title 每次由图现读（作者可能中途改名）；source 是写卡时记的来源（'ai'）。
state 是图的状态，这里只读它的 answers（按任务 id 分）和 idea。
"""

from dataclasses import dataclass
from typing import Callable

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.flow.world_extras import EXTRAS, apply_extras
from novel_platform.llm import context
from novel_platform.llm.parsing import parse_draft, parse_outline, parse_taskcard
from novel_platform.planning.outline_beats import place_idea_beats
from novel_platform.planning.plan_card import earlier_context, questions_note, request_plan
from novel_platform.storage import cardplan, changes, docs, plan, refs, state

_WORLD_BLOCK = "世界观补完"


def _keep_draft(ctx: dict, state: dict, draft: dict, model: BaseChatModel) -> dict:
    return draft


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    block: str  # 用量统计的块名
    scope_kind: str  # 'world' / 'volume'
    questions: list  # 指导文件里的固定首卡
    max_rounds: int  # 追问轮数上限
    draft_role: str  # 起草用的提示词角色
    question_role: str  # 追问用的提示词角色
    parse: Callable[[str, dict], dict]  # (模型回复, ctx) -> 草稿
    question_input: Callable[[dict, dict], str]  # (ctx, state) -> 追问的输入文本
    draft_input: Callable[[dict, dict], str]  # (ctx, state) -> 起草的输入文本
    write: Callable[[dict, dict], dict]  # (ctx, 草稿) -> {'written': [{'ref', 'change_id', ...}]}
    must_ask: bool = False  # 为真时 skip_questions 不能跳过它的问答
    required: tuple = ()  # 必答题的 id（指导文件里的 required）；暂停内容带上它，聊天替作者答题时用来查缺
    # (ctx, state, 草稿, 模型) -> 草稿：起草之后、写盘之前对草稿再加工一步（出错照样走出错暂停）。
    # 现在只有故事卡一个实现（起草后再调一次模型把卡拆成章）；放进配置而不在图里加 if，图才继续对所有任务一视同仁。
    refine: Callable[[dict, dict, dict, BaseChatModel], dict] = _keep_draft
    # 起草前要挑哪个环节的写作技巧（book / volume / card / chapter）；空字符串表示这个任务不接技巧。
    # 放在配置里而不在图里按任务分支：图对所有任务一视同仁，只看这个字段。
    skills_stage: str = ""


def scope_of(task: Task, ctx: dict) -> str:
    """暂停内容里的 scope 字符串：世界观是整本书一份，卷纲和故事卡属于某一卷。"""
    return "world" if task.scope_kind == "world" else f"volume:{ctx['volume']}"


def _answers(state: dict, task_id: str) -> list:
    return state["answers"].get(task_id, [])


def _doc_texts(ctx: dict) -> dict[str, str]:
    """全书设定 {名字: 全文}，含作者新增的派系。"""
    return {d["name"]: d["text"] for d in docs.list_docs(ctx["root"], ctx["novel_id"], ctx["categories"])}


# ---- 世界观：每一站一个任务 ----


def _world_task(step: dict, specs: dict, categories: dict, max_rounds: int) -> Task:
    names = list(step["docs"])
    brief = {
        "title": step["title"],
        "required": step["required"],
        "docs": [{"name": n, "spec": specs[n]} for n in names],
        "questions": step["questions"],
    }
    new_category = docs.faction_category() if docs.faction_category() in {categories[n] for n in names} else None

    def question_input(ctx, state):
        return context.followup_input(brief, _answers(state, step["id"]), _doc_texts(ctx))

    def draft_input(ctx, state):
        return context.draft_input(brief, _answers(state, step["id"]), state["idea"], _doc_texts(ctx))

    def parse(reply, ctx):
        # 新文件不能占用任何已有的设定名
        taken = set(_doc_texts(ctx)) if new_category else None
        drafts = parse_draft(reply, names, taken_names=taken, reserved=EXTRAS)
        for name, text in drafts["docs"].items():  # 写盘时才发现会让整步出错暂停；这里让模型重写一次
            try:
                docs.check_fixed_intro(name, docs.split_doc(text)[0])
            except InvalidInput as exc:
                raise AgentOutputError(f"{name}：{exc}") from exc
        return drafts

    def write(ctx, draft):
        root, novel_id = ctx["root"], ctx["novel_id"]
        categories = ctx["categories"]
        written = []
        for name, text in draft["docs"].items():
            if name in names:
                found = docs.find_by_name(root, novel_id, name, categories)
                ref = refs.make_ref(found["kind"], found["id"])
                summary = f"补完世界观：{step['title']}"
                change_id = changes.apply_write(root, novel_id, ref, text, "ai", categories, summary=summary)
            else:
                made = docs.create_doc(root, novel_id, new_category, name, text, categories)
                ref = refs.make_ref(made["kind"], made["id"])
                summary = f"补完世界观：{step['title']}（新增 {name}）"
                written_text = refs.read_ref(root, novel_id, ref, categories)  # 落盘后的实际内容，撤销要拿它比对
                change_id = changes.record_change(root, novel_id, ref, "ai", summary, None, written_text)
            written.append({"ref": ref, "change_id": change_id})
        apply_extras(ctx, draft["extras"])  # 设定都写好之后：结构建议要拿写好的概述做底
        state.mark_world_done(root, novel_id, step["id"])
        if step["id"] == "core":  # 故事核写完了，接着该作者挑卖点和书名
            state.set_pitch_step(root, novel_id, "point")
        return {"written": written}

    return Task(
        id=step["id"],
        title=step["title"],
        block=_WORLD_BLOCK,
        scope_kind="world",
        questions=step["questions"],
        max_rounds=max_rounds,
        draft_role="worldbuild_draft",
        question_role="worldbuild_followup",
        parse=parse,
        question_input=question_input,
        draft_input=draft_input,
        write=write,
        required=tuple(step["required"]),
        skills_stage="book",
    )


def world_tasks(guide: dict) -> dict[str, Task]:
    """guide 是 parse_guide 校验过的世界观指导文件；每一步一个任务，id 就是步骤 id。"""
    specs = {d["name"]: d["spec"] for d in guide["docs"]}
    categories = {d["name"]: d["category"] for d in guide["docs"]}
    return {s["id"]: _world_task(s, specs, categories, guide["max_rounds"]) for s in guide["steps"]}


# ---- 规划：卷纲、故事卡 ----


def _write_outline(ctx: dict, draft: dict) -> dict:
    ref = refs.outline_ref(ctx["volume"])
    change_id = changes.apply_write(
        ctx["root"], ctx["novel_id"], ref, draft["body"], "ai", ctx["categories"], summary="AI 写了卷纲"
    )
    written = [{"ref": ref, "change_id": change_id}]
    if beat_ids := place_idea_beats(ctx["root"], ctx["novel_id"], ctx["volume"], draft["body"]):
        written.append({"beat_ids": beat_ids})  # 聊天里的"新增 N 个建议节拍"一行；撤销就是把它们都拒绝掉
    return {"written": written}


def _write_card(ctx: dict, draft: dict) -> dict:
    root, novel_id, volume = ctx["root"], ctx["novel_id"], ctx["volume"]
    card = plan.add_card(
        root,
        novel_id,
        draft["id"],
        draft["position"],
        draft["body"],
        source=ctx["source"],
        pending=plan.PENDING_NEW,  # AI 新建的卡先摆成建议卡，作者采纳才算数
        volume=volume,
    )
    try:
        if draft.get("idea"):  # 作者那句原话留在卡上，重新规划时才带得上
            plan.set_card_idea(root, novel_id, card["id"], draft["idea"], volume=volume, by_author=True)
        cardplan.replace_plan(root, novel_id, card["id"], draft["plan"], volume=volume)
    except BaseException:  # 章计划落不了就不留一张没有章的卡：新卡没有章也就写不了
        plan.delete_card(root, novel_id, card["id"], volume=volume)
        raise
    ref = refs.card_ref(card["id"])
    summary = f"新建故事卡：{card['title']}"
    if note := questions_note(draft["plan"]["questions"]):
        summary += "。" + note
    change_id = changes.record_change(root, novel_id, ref, "ai", summary, None, card["body"])
    return {"written": [{"ref": ref, "change_id": change_id, "card_id": card["id"]}]}


def _plan_chapters(ctx: dict, state: dict, draft: dict, model: BaseChatModel) -> dict:
    """故事卡起草之后再调一次模型，把卡拆成单元、章表、人物状态变化、资源变化、新线候选；结果放进草稿的 plan，写盘时一起落笔。
    调用本身和已有卡的重新规划共用 plan_card.request_plan。"""
    result = request_plan(
        ctx["root"],
        ctx["novel_id"],
        ctx["volume"],
        ctx["categories"],
        model,
        card_body=draft["body"],
        idea=state["idea"],
        answers=_answers(state, "card"),
        **earlier_context(ctx["root"], ctx["novel_id"], ctx["volume"], slot=draft["position"]),
    )
    return {**draft, "plan": result, "idea": state["idea"]}


def _parse_new_card(reply: str, ctx: dict) -> dict:
    # 卡 id 在起草时就生成：写盘前整个流程里都用它指这张卡
    card = parse_taskcard(reply)
    return {**card, "id": plan.new_card_id(ctx["root"], ctx["novel_id"])}


# 两个规划任务的全部差异。with_siblings：起草时要对着卷纲和已有的故事卡写，才不会重复、脱节；卷纲是最上层，不需要。
_PLAN_TASKS = {
    "outline": {
        "block": "卷纲",
        "draft_role": "plan_outline_draft",
        "parse": lambda reply, ctx: parse_outline(reply),
        "write": _write_outline,
        "refine": _keep_draft,
        "with_siblings": False,
        "must_ask": False,
        "skills_stage": "volume",
    },
    "card": {
        "block": "故事卡",
        "draft_role": "plan_card_draft",
        "parse": _parse_new_card,
        "write": _write_card,
        "refine": _plan_chapters,
        "with_siblings": True,
        "must_ask": True,  # 写什么故事必须作者说了算，"剩下的你来定"也不能跳过
        "skills_stage": "",  # 起草卡正文不接技巧；拆章（request_plan）里按"卡"层接，新建和重新规划共用，只挑一次
    },
}


def _plan_task(target: dict, max_rounds: int, config: dict) -> Task:
    brief = {k: target[k] for k in ("title", "spec", "required", "questions")}

    def build_input(ctx, state):
        extra = {}
        if config["with_siblings"]:
            extra = {
                "outline": plan.read_outline(ctx["root"], ctx["novel_id"], volume=ctx["volume"]),
                "cards": plan.read_cards(ctx["root"], ctx["novel_id"], volume=ctx["volume"]),
            }
        return context.plan_input(
            brief,
            _doc_texts(ctx),
            _answers(state, target["id"]),
            state["idea"],
            ctx["title"],
            **extra,
        )

    return Task(
        id=target["id"],
        title=target["title"],
        block=config["block"],
        scope_kind="volume",
        questions=target["questions"],
        max_rounds=max_rounds,
        draft_role=config["draft_role"],
        question_role="plan_followup",
        parse=config["parse"],
        question_input=build_input,  # 追问和起草看的是同一份材料
        draft_input=build_input,
        write=config["write"],
        refine=config["refine"],
        must_ask=config["must_ask"],
        required=tuple(target["required"]),
        skills_stage=config["skills_stage"],
    )


def plan_tasks(plan_guide: dict) -> dict[str, Task]:
    """plan_guide 是 parse_plan_guide 校验过的规划指导文件；只建卷纲和故事卡两个任务，章不走这张图。"""
    targets = {t["id"]: t for t in plan_guide["targets"]}
    return {tid: _plan_task(targets[tid], plan_guide["max_rounds"], config) for tid, config in _PLAN_TASKS.items()}
