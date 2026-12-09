"""流程图要做的"任务"配置表：世界观每一站一条。

flow/graph 对所有任务一视同仁，只通过 Task 取值；图里没有按目标分支的 if，差异全在这里。
Task 用 frozen dataclass：只在进程内由指导文件生成，不进断点库（图的状态里只放任务 id），用属性访问比字典键清楚。

ctx 是 {root, novel_id, categories, title}：categories 是 {设定名: 类别}（指导文件登记的），
title 每次由图现读（作者可能中途改名）；source 是写卡时记的来源（'ai'）。
state 是图的状态，这里只读它的 answers（按任务 id 分）、idea 和 revisions。
"""

from dataclasses import dataclass
from typing import Callable

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.flow.world_extras import EXTRAS, apply_extras
from novel_platform.llm import context
from novel_platform.llm.parsing import parse_draft
from novel_platform.storage import changes, docs, refs, state

_WORLD_BLOCK = "世界观补完"


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    block: str  # 用量统计的块名
    questions: list  # 指导文件里的固定问题
    max_rounds: int  # 追问次数上限，也是作者"再改改"的次数上限
    skills: tuple  # 回应前程序按名单找的技巧
    draft_role: str  # 起草用的提示词角色
    respond_role: str  # 回应用的提示词角色
    parse: Callable[[str, dict], dict]  # (模型回复, ctx) -> 草稿
    respond_input: Callable[
        [dict, dict, int, str], str
    ]  # (ctx, state, 已问到第几个固定问题, 技巧全文) -> 回应的输入文本
    draft_input: Callable[[dict, dict], str]  # (ctx, state) -> 起草的输入文本
    write: Callable[[dict, dict], dict]  # (ctx, 草稿) -> {'written': [{'ref', 'change_id', ...}]}；写完记这一步完成
    mark_done: Callable[[dict], None]  # ctx -> 不写盘直接记这一步完成（作者跳过整步）
    required: tuple = ()  # 必答题的 id（指导文件里的 required）；暂停内容带上它
    # 起草前要挑哪个环节的写作技巧（book / volume / card / chapter）；空字符串表示这个任务不接技巧。
    # 放在配置里而不在图里按任务分支：图对所有任务一视同仁，只看这个字段。
    skills_stage: str = ""


def scope_of(task: Task, ctx: dict) -> str:
    """暂停内容里的 scope 字符串：世界观是整本书一份。"""
    return "world"


def _answers(state: dict, task_id: str) -> list:
    return state["answers"].get(task_id, [])


def _doc_texts(ctx: dict) -> dict[str, str]:
    """全书设定 {名字: 全文}，含作者新增的派系。"""
    return {d["name"]: d["text"] for d in docs.list_docs(ctx["root"], ctx["novel_id"], ctx["categories"])}


# ---- 世界观：每一站一个任务 ----


def _world_task(step: dict, specs: dict, categories: dict) -> Task:
    names = list(step["docs"])
    brief = {
        "title": step["title"],
        "required": step["required"],
        "docs": [{"name": n, "spec": specs[n]} for n in names],
        "questions": step["questions"],
    }
    new_category = docs.faction_category() if docs.faction_category() in {categories[n] for n in names} else None

    def respond_input(ctx, state, asked, skills_text):
        return context.respond_input(brief, _answers(state, step["id"]), _doc_texts(ctx), asked, skills_text)

    def draft_input(ctx, state):
        answers = _answers(state, step["id"])
        return context.world_draft_input(brief, answers, state["idea"], _doc_texts(ctx), state["revisions"])

    def mark_done(ctx):
        state.mark_world_done(ctx["root"], ctx["novel_id"], step["id"])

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
        mark_done(ctx)
        return {"written": written}

    return Task(
        id=step["id"],
        title=step["title"],
        block=_WORLD_BLOCK,
        questions=step["questions"],
        max_rounds=step["max_rounds"],
        skills=tuple(step["skills"]),
        draft_role="worldbuild_draft",
        respond_role="worldbuild_respond",
        parse=parse,
        respond_input=respond_input,
        draft_input=draft_input,
        write=write,
        mark_done=mark_done,
        required=tuple(step["required"]),
        skills_stage="book",
    )


def world_tasks(guide: dict) -> dict[str, Task]:
    """guide 是 parse_guide 校验过的世界观指导文件；每一步一个任务，id 就是步骤 id。"""
    specs = {d["name"]: d["spec"] for d in guide["docs"]}
    categories = {d["name"]: d["category"] for d in guide["docs"]}
    return {s["id"]: _world_task(s, specs, categories) for s in guide["steps"]}
