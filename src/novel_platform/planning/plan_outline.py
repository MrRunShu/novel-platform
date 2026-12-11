"""卷纲和故事卡的"让 AI 提几个方向"：两步、各一次独立的模型调用（不是能对话的 agent），输入全由程序从存下来的数据拼。
第一步提三个方向存起来（卷：卷上；卡：卡上）；第二步用选定的方向，卷写一份卷纲草稿存起来等作者采纳，
卡走既有的 plan_card 规划（方向只是它的一项独立输入）。哪条触发路径（按钮、聊天工具）都只调 Service 的方法，方法再调这里。
"""

from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.llm import context
from novel_platform.llm.client import ask
from novel_platform.llm.parsing import parse_direction_beats, parse_directions, parse_outline_proposal
from novel_platform.planning.outline_beats import place_idea_beats
from novel_platform.planning.plan_card import earlier_context, line_library, roster
from novel_platform.skills.retrieve import make_query, with_skills
from novel_platform.storage import beats, changes, docs, novels, outline_plan, plan, refs, seeds

_DIRECTIONS_BLOCK = "提方向"
TASK_DIRECTIONS = "提卷纲方向"  # 检索文字开头的任务说明；固定成常量，测试按它断言
TASK_OUTLINE = "起草卷纲"
_OUTLINE_BLOCK = "卷纲"


def _earlier_volumes(root: Path, novel_id: str, volume: str) -> list[dict]:
    """前面各卷：{no, name, core, endpoint}；终点取这一卷最后一张已认可的卡的终点。"""
    position = plan.read_volume(root, novel_id, volume)["position"]
    out = []
    for v in plan.list_volumes(root, novel_id):
        if v["position"] >= position:
            continue
        outline = plan.read_outline(root, novel_id, volume=v["id"])
        approved = [c for c in plan.read_cards(root, novel_id, volume=v["id"]) if c["pending"] == plan.NO_PENDING]
        out.append(
            {
                "no": v["position"],
                "name": v["name"],
                "core": plan.core_text(outline) if outline.strip() else "",
                "endpoint": approved[-1]["endpoint"] if approved else "",
            }
        )
    return out


def _material(root: Path, novel_id: str, categories: dict[str, str]) -> tuple[dict, dict, dict[str, str]]:
    """(设定 {名字: 全文}, {people, library}, {已确认的线名: id})：两步共用的、和这一卷无关的书里材料。"""
    book = roster(root, novel_id, categories)
    library, line_ids = line_library(root, novel_id)
    texts = {d["name"]: d["text"] for d in docs.list_docs(root, novel_id, categories)}
    return texts, {"people": book["people"], "library": library}, line_ids


def request_directions(
    root: Path,
    novel_id: str,
    volume: str,
    categories: dict[str, str],
    model: BaseChatModel,
    *,
    card_id: str | None = None,
) -> tuple[list[dict], list[dict]]:
    """调一次模型提三个方向（不合格当格式错误重问，最多再问 2 次），返回 (方向 [{title, desc}], 节拍建议)。不写盘。
    card_id 给了就是给这张卡提，否则是给这一卷的卷纲提。给卡提方向时，输入里多卷纲、这一卷还没合成卡的节拍、没收的伏笔三段
    （这张卡讲什么属于卷纲层）；这一卷一个已确认的节拍都没有时，模型可以顺带建议几个节拍（storage.beats 字段的字典，
    只在响应里给作者看，不落库）。给卷纲提方向时节拍建议恒为空。"""
    texts, book, line_ids = _material(root, novel_id, categories)
    earlier = _earlier_volumes(root, novel_id, volume)
    stored = plan.read_planning_inputs(root, novel_id, volume, card_id)
    if card_id is None:
        info = plan.read_volume(root, novel_id, volume)
        console = plan.read_volume_console(root, novel_id, volume)
        target, target_text, idea, outline, cards = (
            "卷纲",
            f"第 {info['position']} 卷 {info['name']}".strip(),
            console["idea"],
            "",
            [],
        )
        beat_args, table_empty = {}, False
    else:
        card = plan.read_card(root, novel_id, card_id, volume=volume)
        target, target_text, idea = "故事卡", card["body"], stored["idea"]
        outline = plan.read_outline(root, novel_id, volume=volume)
        cards = earlier_context(root, novel_id, volume, card_id=card_id)["earlier_cards"]
        confirmed = [b for b in beats.list_beats(root, novel_id, volume) if b["state"] == ""]
        table_empty = not confirmed
        beat_args = {
            "beats": [b for b in confirmed if b["card"] is None],
            "beat_table_empty": table_empty,
            "seeds": seeds.unclosed_seeds(root, novel_id),
        }
    text = context.directions_input(
        target=target,
        target_text=target_text,
        idea=idea,
        tone=stored["tone"],
        outline=outline,
        docs=texts,
        book=book,
        earlier_volumes=earlier,
        earlier_cards=cards,
        **beat_args,
    )
    query = make_query(
        TASK_DIRECTIONS,
        genres=novels.get_meta(root, novel_id)["genres"],
        fields=[("对象", target_text), ("作者的想法", idea)],
    )
    text = with_skills(text, query=query)
    return ask(
        model,
        "plan_outline_directions",
        text,
        lambda reply: (parse_directions(reply), parse_direction_beats(reply, line_ids) if table_empty else []),
        format_retries=2,
        block=_DIRECTIONS_BLOCK,
    )


def outline_input(
    root: Path,
    novel_id: str,
    volume: str,
    categories: dict[str, str],
    task: dict,
    *,
    direction: dict | None = None,
    idea: str = "",
    beats: list[dict] = (),
    current: str = "",
    revisions: list[str] = (),
) -> str:
    """写卷纲的输入（不含技巧）："让 AI 提方向"选定方向后写卷纲、卷页流程的卷纲一步共用这一份材料。
    task 是规划指导文件里卷纲那个目标；idea 不空时接在卷控制台的想法后面（流程里作者说的话）；
    beats、current、revisions 见 context.outline_plan_input。"""
    texts, book, _ = _material(root, novel_id, categories)
    console = plan.read_volume_console(root, novel_id, volume)
    said = "\n".join(p for p in (console["idea"].strip(), idea.strip()) if p)
    return context.outline_plan_input(
        task,
        texts,
        said,
        console["tone"],
        novels.get_meta(root, novel_id)["title"],
        direction,
        book,
        _earlier_volumes(root, novel_id, volume),
        beats=beats,
        current=current,
        revisions=revisions,
    )


def request_outline(
    root: Path,
    novel_id: str,
    volume: str,
    categories: dict[str, str],
    model: BaseChatModel,
    *,
    task: dict,
    direction: dict,
) -> dict:
    """按选定的方向调一次模型写卷纲草稿，返回 {body}（不合格当格式错误重问，最多再问 2 次）。不写盘。
    task 是规划指导文件里卷纲那个目标。"""
    text = outline_input(root, novel_id, volume, categories, task, direction=direction)
    info = plan.read_volume(root, novel_id, volume)
    query = make_query(
        TASK_OUTLINE,
        genres=novels.get_meta(root, novel_id)["genres"],
        fields=[
            ("卷名", info["name"]),
            ("方向", direction_text(direction)),
            ("作者的想法", plan.read_volume_console(root, novel_id, volume)["idea"]),
        ],
    )
    text = with_skills(text, query=query)
    return ask(model, "plan_outline_draft", text, parse_outline_proposal, format_retries=2, block=_OUTLINE_BLOCK)


def propose_directions(
    root, novel_id, volume, categories, model, *, card_id: str | None = None
) -> tuple[list[dict], list[dict]]:
    """提方向并存起来（覆盖旧的）；返回 (这三个方向, 节拍建议)，节拍建议不存。"""
    found, suggested = request_directions(root, novel_id, volume, categories, model, card_id=card_id)
    kind, owner = (outline_plan.CARD, card_id) if card_id else (outline_plan.VOLUME, volume)
    outline_plan.put(root, novel_id, kind, owner, found, volume=volume)
    return found, suggested


def propose_outline(root, novel_id, volume, categories, model, *, task: dict, index: int) -> dict:
    """选定第 index 个方向，写卷纲草稿存起来等作者采纳。先认领方向再调模型，失败就把方向还回去。"""
    direction, kept = outline_plan.claim(root, novel_id, outline_plan.VOLUME, volume, index, volume=volume)
    try:
        draft = request_outline(root, novel_id, volume, categories, model, task=task, direction=direction)
        proposal = {"direction": direction, "body": draft["body"]}
        outline_plan.put_proposal(root, novel_id, volume, proposal)
    except BaseException:
        outline_plan.restore(root, novel_id, outline_plan.VOLUME, volume, kept, volume=volume)
        raise
    return proposal


def write_ai_outline(
    root: Path, novel_id: str, volume: str, categories: dict[str, str], body: str, summary: str
) -> dict:
    """把 AI 写的卷纲落进这一卷（记改动、可撤销），再按它的“主线”一节放待确认的建议节拍。返回 {change_id, beat_ids}。
    "让 AI 提方向"采纳卷纲、卷页流程的卷纲一步存下都走这里（采纳时只有写卷纲失败才还回草稿，所以两步分开调）。"""
    change_id = _write_outline(root, novel_id, volume, categories, body, summary)
    return {"change_id": change_id, "beat_ids": place_idea_beats(root, novel_id, volume, body)}


def _write_outline(root: Path, novel_id: str, volume: str, categories: dict[str, str], body: str, summary: str) -> str:
    """整份覆盖写这一卷的卷纲，记 AI 的改动（可撤销），返回改动 id。"""
    return changes.apply_write(root, novel_id, refs.outline_ref(volume), body, "ai", categories, summary=summary)


def accept_outline(root: Path, novel_id: str, volume: str, categories: dict[str, str]) -> dict:
    """采纳卷纲草稿：落进卷纲（记改动、可撤销），再放待确认的建议节拍。先原子取走草稿，所以连点只落一次；落卷纲失败就还回去。
    返回 {change_id, beat_ids}。"""
    proposal = outline_plan.take_proposal(root, novel_id, volume)
    try:
        change_id = _write_outline(root, novel_id, volume, categories, proposal["body"], "AI 写了卷纲")
    except BaseException:
        outline_plan.restore_proposal(root, novel_id, volume, proposal)
        raise
    # 卷纲已经落下：放建议节拍出错也不还回草稿，否则作者再点采纳会把同一份卷纲写第二遍
    return {"change_id": change_id, "beat_ids": place_idea_beats(root, novel_id, volume, proposal["body"])}


def reject_outline(root: Path, novel_id: str, volume: str) -> None:
    """拒绝：清掉草稿。已经没有也不报错（重复点没有害处）。"""
    outline_plan.put_proposal(root, novel_id, volume, None)


def direction_text(direction: dict) -> str:
    """选定的方向写进规划输入的样子："标题：说明"。"""
    return f"{direction['title']}：{direction['desc']}"
