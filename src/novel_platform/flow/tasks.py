"""流程图要做的"任务"配置表：世界观每一站一条，卷页的固定两步「主线」「卷纲」各一条。

flow/graph 对所有任务一视同仁，只通过 Task 取值；图里没有按目标分支的 if，差异全在这里。
Task 用 frozen dataclass：只在进程内由指导文件生成，不进断点库（图的状态里只放任务 id），用属性访问比字典键清楚。

ctx 是 {root, novel_id, categories, title}，卷流程另带 volume（卷 id）：categories 是 {设定名: 类别}（指导文件登记的），
title 每次由图现读（作者可能中途改名）；source 是写卡时记的来源（'ai'）。
state 是图的状态，这里只读它的 answers（按任务 id 分）、idea 和 revisions。
"""

from dataclasses import dataclass
from typing import Callable

from novel_platform.errors import AgentOutputError, InvalidInput
from novel_platform.flow.world_extras import EXTRAS, apply_extras
from novel_platform.llm import context
from novel_platform.llm.parsing import parse_draft, parse_mainline, parse_outline_proposal
from novel_platform.planning import plan_outline
from novel_platform.storage import beats, changes, docs, lines, plan, refs, seeds, state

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
    # 为真的步没有固定问题，刚进入就起草（卷纲）；它的 respond_role、respond_input 不会被调用
    draft_first: bool = False


def scope_of(task: Task, ctx: dict) -> str:
    """暂停内容里的 scope 字符串：卷流程的 ctx 带 volume（卷 id），是 "volume:<卷id>"；否则是世界观，整本书一份。"""
    return f"volume:{ctx['volume']}" if "volume" in ctx else "world"


def _answers(state: dict, task_id: str) -> list:
    return state["answers"].get(task_id, [])


def _doc_texts(ctx: dict) -> dict[str, str]:
    """全书设定 {名字: 全文}，含作者新增的派系。"""
    return {d["name"]: d["text"] for d in docs.list_docs(ctx["root"], ctx["novel_id"], ctx["categories"])}


# ---- 世界观：每一站一个任务 ----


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
    )


def world_tasks(guide: dict) -> dict[str, Task]:
    """guide 是 parse_guide 校验过的世界观指导文件；每一步一个任务，id 就是步骤 id。"""
    specs = {d["name"]: d["spec"] for d in guide["docs"]}
    categories = {d["name"]: d["category"] for d in guide["docs"]}
    return {s["id"]: _world_task(s, specs, categories) for s in guide["steps"]}


# ---- 卷页：固定两步「主线」「卷纲」 ----

_MAINLINE_BLOCK = "卷纲主线"
_MAINLINE_DOCS = ("大纲", "故事引擎")  # 定主线要看的设定


def _main_line(all_lines: list[dict]) -> dict | None:
    """书里已确认的主线（全书只有一条）；还没有是 None。"""
    return next((x for x in all_lines if x["is_main"] and x["state"] == ""), None)


def _mainline_material(ctx: dict) -> dict:
    """主线一步要给模型看的材料，全从库里现读（见 context._mainline_material）。"""
    root, novel_id, volume = ctx["root"], ctx["novel_id"], ctx["volume"]
    texts = _doc_texts(ctx)
    all_lines = lines.list_lines(root, novel_id)
    main = _main_line(all_lines)
    volumes = plan.list_volumes(root, novel_id)
    here = next(v for v in volumes if v["id"] == volume)
    previous_end = None
    if main and here["position"] > 1:
        before = next(v for v in volumes if v["position"] == here["position"] - 1)
        on_main = [
            b
            for b in beats.list_beats(root, novel_id, before["id"])
            if b["state"] == "" and (b["line"] or {}).get("id") == main["id"]
        ]
        previous_end = on_main[-1] if on_main else None
    return {
        "volume_no": here["position"],
        "volume_name": here["name"],
        "outline": texts.get(_MAINLINE_DOCS[0], ""),
        "engine": texts.get(_MAINLINE_DOCS[1], ""),
        "previous_end": previous_end,
        "beats": [b for b in beats.list_beats(root, novel_id, volume) if b["state"] == ""],
        "seeds": seeds.unclosed_seeds(root, novel_id),
        "main_name": main["name"] if main else None,
        "line_names": [x["name"] for x in all_lines],
    }


def mainline_task(step: dict) -> Task:
    """step 是规划指导文件里校验过的 mainline 一节。ctx 里要有 volume（卷 id）。
    存下时一个事务写完线和节拍（beats.add_mainline），并在同一事务里记这一卷主线做完。"""

    def respond_input(ctx, state, asked, skills_text):
        material = _mainline_material(ctx)
        return context.mainline_respond_input(
            step["questions"], _answers(state, step["id"]), asked, material, skills_text
        )

    def draft_input(ctx, state):
        material = _mainline_material(ctx)
        return context.mainline_draft_input(_answers(state, step["id"]), state["idea"], material, state["revisions"])

    def parse(reply, ctx):
        # preview 是给页面画线的：parse_mainline 只认得回复，颜色、卷、伏笔原文这些库里的东西在这里补
        root, novel_id = ctx["root"], ctx["novel_id"]
        unclosed = seeds.unclosed_seeds(root, novel_id)
        all_lines = lines.list_lines(root, novel_id)
        main = _main_line(all_lines)
        draft = parse_mainline(
            reply,
            {x["code"]: x["id"] for x in unclosed},
            {x["name"] for x in all_lines},
            main["name"] if main else None,
        )
        what = {x["code"]: x["what"] for x in unclosed}
        preview = draft["preview"]
        preview.update(
            new=main is None,
            serial=main["serial"] if main else lines.next_serial(root, novel_id),
            role=main["role"] if main else preview["role"],
            volume=plan.read_volume(root, novel_id, ctx["volume"]),
            nodes=[{**n, "close_what": what.get(n["close"], "")} for n in preview["nodes"]],
        )
        return draft

    def write(ctx, draft):
        saved = beats.add_mainline(ctx["root"], ctx["novel_id"], ctx["volume"], draft["nodes"], draft["line"])
        ref = refs.make_ref(refs.LINE, saved["line"]["id"])
        # 节拍不走设定的改动记录，所以没有 change_id
        return {"written": [{"ref": ref, "change_id": None, "beats": [b["id"] for b in saved["beats"]]}]}

    def mark_done(ctx):
        plan.mark_volume_step_done(ctx["root"], ctx["novel_id"], ctx["volume"], step["id"])

    return Task(
        id=step["id"],
        title=step["title"],
        block=_MAINLINE_BLOCK,
        questions=step["questions"],
        max_rounds=step["max_rounds"],
        skills=tuple(step["skills"]),
        draft_role="mainline_draft",
        respond_role="mainline_respond",
        parse=parse,
        respond_input=respond_input,
        draft_input=draft_input,
        write=write,
        mark_done=mark_done,
    )


_OUTLINE_BLOCK = "卷纲"
_OUTLINE_SUMMARY = "AI 写了卷纲"  # 改动记录里的说明，和"让 AI 提方向"采纳卷纲时一样


def _no_respond(ctx, state, asked, skills_text):
    # 先起草的步刚进入就起草（graph.respond 开头拦下），不会走到回应；真被调到说明图改坏了，要立刻看见
    raise RuntimeError("先起草的步骤不回应")


def volume_outline_task(step: dict, spec: str) -> Task:
    """step 是规划指导文件里校验过的卷纲一步（draft_first，没有固定问题）；spec 是规划指导文件里卷纲目标的写法说明。
    一进这一步就按这一卷已确认的节拍（主线）、现有卷纲、作者的话起草；存下时整份覆盖写卷纲（记改动、可撤销）并放建议节拍。"""
    task_brief = {"title": step["title"], "spec": spec}

    def draft_input(ctx, state):
        root, novel_id, volume = ctx["root"], ctx["novel_id"], ctx["volume"]
        return plan_outline.outline_input(
            root,
            novel_id,
            volume,
            ctx["categories"],
            task_brief,
            idea=state["idea"],
            beats=[b for b in beats.list_beats(root, novel_id, volume) if b["state"] == ""],
            current=plan.read_outline(root, novel_id, volume=volume),
            revisions=state["revisions"],
        )

    def parse(reply, ctx):
        return {"docs": {step["title"]: parse_outline_proposal(reply)["body"]}}

    def mark_done(ctx):
        plan.mark_volume_step_done(ctx["root"], ctx["novel_id"], ctx["volume"], step["id"])

    def write(ctx, draft):
        root, novel_id, volume = ctx["root"], ctx["novel_id"], ctx["volume"]
        body = draft["docs"][step["title"]]
        saved = plan_outline.write_ai_outline(root, novel_id, volume, ctx["categories"], body, _OUTLINE_SUMMARY)
        mark_done(ctx)
        return {"written": [{"ref": refs.outline_ref(volume), "change_id": saved["change_id"]}]}

    return Task(
        id=step["id"],
        title=step["title"],
        block=_OUTLINE_BLOCK,
        questions=step["questions"],
        max_rounds=step["max_rounds"],
        skills=tuple(step["skills"]),
        draft_role="plan_outline_draft",
        respond_role="",
        parse=parse,
        respond_input=_no_respond,
        draft_input=draft_input,
        write=write,
        mark_done=mark_done,
        draft_first=True,
    )


def volume_tasks(plan_guide: dict) -> dict[str, Task]:
    """plan_guide 是 parse_plan_guide 校验过的规划指导文件；按 volume_steps 的先后建卷页的任务表（有序），id 就是步骤 id。"""
    outline_spec = next(t["spec"] for t in plan_guide["targets"] if t["id"] == "outline")
    makers = {
        "mainline": mainline_task,
        "outline": lambda step: volume_outline_task(step, outline_spec),
    }
    return {s["id"]: makers[s["id"]](s) for s in plan_guide["volume_steps"]}
