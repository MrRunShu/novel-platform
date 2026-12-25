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
from novel_platform.storage import authors, changes, docs, refs, state

WORLD = "world"  # 暂停内容里的 scope：流程只有世界观这一种，整本书一份
_WORLD_BLOCK = "世界观补完"


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    block: str  # 用量统计的块名
    questions: list  # 指导文件里的固定问题
    max_rounds: int  # 追问次数上限，也是作者"再改改"的次数上限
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


def _answers(state: dict, task_id: str) -> list:
    return state["answers"].get(task_id, [])


def _doc_texts(ctx: dict) -> dict[str, str]:
    """全书设定 {名字: 全文}，含作者新增的派系。"""
    return {d["name"]: d["text"] for d in docs.list_docs(ctx["root"], ctx["novel_id"], ctx["categories"])}


# 主角所在的派系文件（不是本步指导文件里登记的）在「本步任务」里的说明
_PROTAGONIST_FACTION_SPEC = (
    "主角现在在这个派系文件里，本步要改主角就改这份。文件最前面是派系介绍，照原样保留；"
    "之后每个人物一个小节，格式和上面的人物文件一样；其他人物照原样保留，只改本步要改的地方。"
)


def _protagonist_factions(ctx: dict, names: list[str]) -> list[str]:
    """有标签「主角」的人物所在、且不在 names 里的派系名（按设定顺序）。
    开书第 2 步可能把主角写进新派系文件；之后改人物的步骤要能改到这份，否则模型只能把主角写成"新文件"，和已有设定重名。"""
    found = docs.list_docs(ctx["root"], ctx["novel_id"], ctx["categories"])
    return [
        d["name"]
        for d in found
        if d["kind"] == docs.FACTION and d["name"] not in names and any("主角" in p["tags"] for p in d["people"])
    ]


def _world_task(step: dict, specs: dict, categories: dict) -> Task:
    fixed_names = list(step["docs"])
    new_category = docs.faction_category() if docs.faction_category() in {categories[n] for n in fixed_names} else None

    def step_names(ctx) -> list[str]:
        """本步可改的文件：指导文件登记的；写人物的步再加上主角现在所在的派系文件。每次现算（主角可能刚移过去）。"""
        return fixed_names + (_protagonist_factions(ctx, fixed_names) if new_category else [])

    def brief(ctx) -> dict:
        return {
            "title": step["title"],
            "required": step["required"],
            "docs": [{"name": n, "spec": specs.get(n, _PROTAGONIST_FACTION_SPEC)} for n in step_names(ctx)],
            "questions": step["questions"],
        }

    def respond_input(ctx, state, asked, skills_text):
        return context.respond_input(brief(ctx), _answers(state, step["id"]), _doc_texts(ctx), asked, skills_text)

    def draft_input(ctx, state):
        answers = _answers(state, step["id"])
        return context.world_draft_input(brief(ctx), answers, state["idea"], _doc_texts(ctx), state["revisions"])

    def mark_done(ctx):
        state.mark_world_done(ctx["root"], ctx["novel_id"], step["id"])

    def parse(reply, ctx):
        # 新文件不能占用任何已有的设定名
        taken = set(_doc_texts(ctx)) if new_category else None
        drafts = parse_draft(reply, step_names(ctx), taken_names=taken, reserved=EXTRAS)
        for name, text in drafts["docs"].items():  # 写盘时才发现会让整步出错暂停；这里让模型重写一次
            if (categories.get(name) or new_category) != docs.faction_category():
                continue  # 不登记的名字只会是派系：主角所在的派系文件或新派系
            try:
                docs.check_faction_text(name, text)
            except InvalidInput as exc:
                raise AgentOutputError(f"{name}：{exc}") from exc
        return drafts

    def write(ctx, draft):
        root, novel_id = ctx["root"], ctx["novel_id"]
        categories = ctx["categories"]
        written = []
        for name, text in draft["docs"].items():
            found = docs.find_by_name(root, novel_id, name, categories)
            if found:  # 指导文件登记的，或主角所在的派系文件
                ref = refs.make_ref(found["kind"], found["id"])
                summary = f"补完世界观：{step['title']}"
                change_id = changes.apply_write(root, novel_id, ref, text, "ai", categories, summary=summary)
            else:
                summary = f"补完世界观：{step['title']}（新增 {name}）"
                with changes.recording(root, novel_id, who="ai", summary=summary) as change:
                    made = docs.create_doc(root, novel_id, new_category, name, text, categories)
                    ref = change.target = refs.make_ref(made["kind"], made["id"])
                    authors.mark(root, novel_id, ref, refs.read_ref(root, novel_id, ref, categories), "ai")
                change_id = change.id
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
        draft_role="worldbuild_draft",
        respond_role="worldbuild_respond",
        parse=parse,
        respond_input=respond_input,
        draft_input=draft_input,
        write=write,
        mark_done=mark_done,
        required=tuple(step["required"]),
    )


def world_tasks(guide: dict) -> dict[str, Task]:
    """guide 是 parse_guide 校验过的世界观指导文件；每一步一个任务，id 就是步骤 id。"""
    specs = {d["name"]: d["spec"] for d in guide["docs"]}
    categories = {d["name"]: d["category"] for d in guide["docs"]}
    return {s["id"]: _world_task(s, specs, categories) for s in guide["steps"]}
