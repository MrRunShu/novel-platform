"""书的内容路由：书架、设定（含派系和人物）、卷、故事卡、章。

路由都用普通 def：FastAPI 放进线程池执行。id 等的校验在 storage 的入口函数里做，这里不重复。
作者在页面上手写的内容都走 changes.apply_write（who='user'），所以都有改动记录、能撤销。
"""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from novel_platform import bundle, overview, templates
from novel_platform.api.common import NonBlank, Svc
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import cardplan, changes, docs, novels, plan, planview, refs, state

router = APIRouter(prefix="/api")


class TitleIn(BaseModel):
    title: str = ""  # 书名只是显示名，可为空、可重复；strip 在 storage 里做


class BodyIn(BaseModel):
    body: str


class FactionIn(BaseModel):
    name: NonBlank
    intro: str = ""


class PersonIn(BaseModel):
    name: NonBlank
    body: str  # 首行可选"标签：a、b"，其后是描述；是否为空由模板校验


class VolumeNameIn(BaseModel):
    name: str  # 空串表示清除卷名；长度等由 storage 校验


class CardIn(BaseModel):
    position: str = ""  # 合法性由 storage 校验；空串是"未指定"
    body: NonBlank


class StatusIn(BaseModel):
    status: Literal[tuple(plan.STATUSES)]  # 单一来源：取值只在 plan.STATUSES 定义


class ChapterIn(BaseModel):
    title: str
    body: NonBlank


class EndpointIn(BaseModel):
    text: str  # 空串清除终点；长度由 storage 校验


class PlannedChapterIn(BaseModel):
    task: str = ""


class ChapterPlanIn(BaseModel):
    """章计划里作者能改的字段；没给的不动。字段的内容由 plan.update_chapter 校验（检测结果、快照不开放）。"""

    model_config = ConfigDict(extra="forbid")

    task: str | None = None
    end_state: str | None = None
    needs: list[str] | None = None  # 设定、派系、人物的 ref
    withheld: list[dict] | None = None
    summary: str | None = None


class ShiftIn(BaseModel):
    """转折点和人物状态变化（一个"变化"对象的两个类型）；没给的字段新建时取默认，修改时不动。
    各字段的合法性由 cardplan 校验。"""

    kind: str | None = None  # 只有新建时给；建了就不能改
    content: str | None = None
    chapter_id: str | None = None
    person_id: str | None = None
    before: str | None = None
    after: str | None = None
    tag: str | None = None


def _user_write(svc, novel_id: str, ref: str, text: str) -> dict:
    change_id = changes.apply_write(svc.root, novel_id, ref, text, "user", svc.categories)
    return {"ok": True, "change_id": change_id}


# ---- 书 ----


@router.get("/novels")
def list_novels(svc: Svc):
    return [overview.shelf_item(svc.root, entry, svc.steps) for entry in novels.list_all(svc.root)]


@router.post("/novels")
def create_novel(body: TitleIn, svc: Svc):
    return {"novel_id": svc.create_novel(body.title)}


@router.get("/novels/{novel_id}")
def get_novel(novel_id: str, svc: Svc):
    return novels.get_meta(svc.root, novel_id)


@router.put("/novels/{novel_id}")
def rename_novel(novel_id: str, body: TitleIn, svc: Svc):
    novels.rename(svc.root, novel_id, body.title)
    return {"ok": True}


@router.post("/novels/{novel_id}/name-suggestions")
def suggest_names(novel_id: str, svc: Svc):
    """书名候选，可能是空列表（没有设定、或模型没给出合格的）。"""
    return {"names": svc.suggest_book_names(novel_id)}


@router.delete("/novels/{novel_id}")
def delete_novel(novel_id: str, svc: Svc):
    svc.delete_novel(novel_id)
    return {"ok": True}


# ---- 设定、派系、人物 ----


@router.get("/novels/{novel_id}/docs")
def get_docs(novel_id: str, svc: Svc):
    """设定和派系；派系多带结构化的 people，它的 text 是介绍加人物小节的整段 Markdown。"""
    return [
        {
            **d,
            "has_content": docs.has_content(d["text"]),
            "authors": changes.paragraph_authors(svc.root, novel_id, refs.make_ref(d["kind"], d["id"]), d["text"]),
        }
        for d in docs.list_docs(svc.root, novel_id, svc.categories)
    ]


@router.put("/novels/{novel_id}/docs/{doc_id}")
def put_doc(novel_id: str, doc_id: str, body: BodyIn, svc: Svc):
    """设定或派系（整段文本）的 id；人物 id 不算。"""
    kind, _ = docs.find_object(svc.root, novel_id, doc_id)
    if kind == docs.PERSON:
        raise NotFound("找不到这份设定")
    if kind == docs.FACTION and not body.body.strip():  # 整份写入会按名字删人；清空等于一次删光，只改介绍请走 /intro
        raise InvalidInput("派系的整份内容不能为空；要改介绍请只改介绍，人物请逐个修改")
    return _user_write(svc, novel_id, refs.make_ref(kind, doc_id), body.body)


@router.put("/novels/{novel_id}/docs/{faction_id}/intro")
def put_faction_intro(novel_id: str, faction_id: str, body: BodyIn, svc: Svc):
    """只改派系介绍：人物从库里取，不经过前端，所以不会被冲掉。"""
    text = docs.faction_text_with_intro(svc.root, novel_id, faction_id, body.body)
    return _user_write(svc, novel_id, refs.make_ref(docs.FACTION, faction_id), text)


@router.post("/novels/{novel_id}/factions")
def create_faction(novel_id: str, body: FactionIn, svc: Svc):
    made = templates.create_node(
        svc.root,
        novel_id,
        "faction",
        docs.faction_category(),
        body.name,
        body.intro,
        svc.categories,
        "user",
    )
    return {"ref": made["ref"], "change_id": made["change_id"], "id": made["id"]}


@router.post("/novels/{novel_id}/docs/{faction_id}/people")
def create_person(novel_id: str, faction_id: str, body: PersonIn, svc: Svc):
    docs.get_faction(svc.root, novel_id, faction_id)  # 派系的形状和存在先查，报错才是给作者看的话
    parent = refs.make_ref(docs.FACTION, faction_id)
    made = templates.create_node(svc.root, novel_id, "person", parent, body.name, body.body, svc.categories, "user")
    return {"ref": made["ref"], "change_id": made["change_id"], "id": made["id"]}


@router.put("/novels/{novel_id}/docs/{faction_id}/people/{person_id}")
def put_person(novel_id: str, faction_id: str, person_id: str, body: BodyIn, svc: Svc):
    docs.get_faction(svc.root, novel_id, faction_id)  # 派系的形状和存在先查
    if docs.get_person(svc.root, novel_id, person_id)["faction_id"] != faction_id:
        raise NotFound("找不到这个人物")
    return _user_write(svc, novel_id, refs.make_ref(docs.PERSON, person_id), body.body)


# ---- 卷与卷纲 ----


@router.get("/novels/{novel_id}/volumes")
def list_volumes(novel_id: str, svc: Svc):
    return overview.volume_list(svc.root, novel_id)


@router.post("/novels/{novel_id}/volumes")
def create_volume(novel_id: str, svc: Svc):
    return {"id": plan.create_volume(svc.root, novel_id)}


@router.put("/novels/{novel_id}/volumes/{volume}")
def rename_volume(novel_id: str, volume: str, body: VolumeNameIn, svc: Svc):
    plan.set_volume_name(svc.root, novel_id, body.name, volume=volume)
    return {"ok": True}


@router.get("/novels/{novel_id}/volumes/{volume}/outline")
def get_outline(novel_id: str, volume: str, svc: Svc):
    text = plan.read_outline(svc.root, novel_id, volume=volume)
    return {
        "text": text,
        "preview": plan.core_preview(text),
        "authors": changes.paragraph_authors(svc.root, novel_id, refs.outline_ref(volume), text),
    }


@router.put("/novels/{novel_id}/volumes/{volume}/outline")
def put_outline(novel_id: str, volume: str, body: BodyIn, svc: Svc):
    return _user_write(svc, novel_id, refs.outline_ref(volume), body.body)


# ---- 故事卡 ----

_CARDS = "/novels/{novel_id}/volumes/{volume}/cards"


@router.get(_CARDS)
def list_cards(novel_id: str, volume: str, svc: Svc):
    return overview.card_items(svc.root, novel_id, volume)


@router.post(_CARDS)
def create_card(novel_id: str, volume: str, body: CardIn, svc: Svc):
    """作者自己写的卡：add_card 只建文件，改动记录要在这里补（新建的撤销就是删除）。"""
    card_id = plan.new_card_id(svc.root, novel_id)
    card = plan.add_card(svc.root, novel_id, card_id, body.position, body.body, source="self", volume=volume)
    ref = refs.card_ref(card_id)
    change_id = changes.record_change(svc.root, novel_id, ref, "user", f"新建了 {ref}", None, card["body"])
    return {"id": card_id, "change_id": change_id}


@router.get(_CARDS + "/{card_id}")
def get_card(novel_id: str, volume: str, card_id: str, svc: Svc):
    card = plan.read_card(svc.root, novel_id, card_id, volume=volume)
    card_plan = cardplan.read_plan(svc.root, novel_id, card_id, volume=volume)
    return {
        **overview.card_item(svc.root, novel_id, volume, card),
        "plan_text": planview.render_sections(card_plan),
        "authors": changes.paragraph_authors(svc.root, novel_id, refs.card_ref(card_id), card["body"]),
        "target_words": (svc.chapter_task or {}).get("target_words"),
    }


@router.put(_CARDS + "/{card_id}")
def put_card(novel_id: str, volume: str, card_id: str, body: CardIn, svc: Svc):
    """正文走写入口（记改动、能撤销）；位置变更是单独的一次文件改写，不记撤销。
    先改位置：它非法时在任何改动之前就报 400。"""
    card = plan.read_card(svc.root, novel_id, card_id, volume=volume)
    if body.position != card["position"]:
        plan.write_card(svc.root, novel_id, card_id, body.position, card["body"], volume=volume)
    return _user_write(svc, novel_id, refs.card_ref(card_id), body.body)


@router.delete(_CARDS + "/{card_id}")
def delete_card(novel_id: str, volume: str, card_id: str, svc: Svc):
    svc.delete_card(novel_id, card_id, volume=volume)
    return {"ok": True}


@router.put(_CARDS + "/{card_id}/status")
def put_card_status(novel_id: str, volume: str, card_id: str, body: StatusIn, svc: Svc):
    plan.set_card_status(svc.root, novel_id, card_id, body.status, volume=volume)
    return {"ok": True}


@router.post(_CARDS + "/{card_id}/seen")
def mark_seen(novel_id: str, volume: str, card_id: str, svc: Svc):
    """把这张卡现在所有写完的章记为看过（不存在的卡 404，不记）。"""
    done = plan.read_card_chapters(svc.root, novel_id, card_id, statuses=(plan.DONE,), volume=volume)
    state.set_seen(svc.root, novel_id, card_id, [c["id"] for c in done])
    return {"ok": True}


# ---- 章（流式写章在 api_stream）----


def _chapter_item(svc, novel_id: str, c: dict) -> dict:
    """章列表里的一项：计划字段里的 needs 展开成 [{ref, name}]；待写章没有正文，也就没有作者标记。"""
    authors = []
    if c["status"] != plan.PLANNED:
        # 作者标记是按 ref 的整段文本（含标题行）算的，这里用同一个文本才对得上
        authors = changes.paragraph_authors(
            svc.root, novel_id, refs.chapter_ref(c["id"]), plan.chapter_text(c["title"], c["body"])
        )
    return {**c, "needs": cardplan.expand_needs(svc.root, novel_id, c["needs"]), "authors": authors}


def _structure_writable(novel_id: str, volume: str, card_id: str, svc: Svc) -> None:
    """改章结构（加章、章计划、终点、转折点）的路由共用：这张卡正在写章就拒绝。保护只在 Service.ensure_not_writing 一处。"""
    svc.ensure_not_writing(novel_id, volume, card_id)


Writable = [Depends(_structure_writable)]


@router.get(_CARDS + "/{card_id}/plan")
def get_plan(novel_id: str, volume: str, card_id: str, svc: Svc):
    """终点、各章计划、转折点和人物状态变化，加程序算出的警告。"""
    return cardplan.read_plan(svc.root, novel_id, card_id, volume=volume)


@router.put(_CARDS + "/{card_id}/endpoint", dependencies=Writable)
def put_endpoint(novel_id: str, volume: str, card_id: str, body: EndpointIn, svc: Svc):
    plan.set_card_endpoint(svc.root, novel_id, card_id, body.text, volume=volume)
    return {"ok": True}


@router.get(_CARDS + "/{card_id}/chapters")
def list_chapters(novel_id: str, volume: str, card_id: str, svc: Svc):
    """含待写章（status 是 planned/partial/done，前端以它为准；partial 布尔是旧写法）。"""
    rows = plan.read_card_chapters(svc.root, novel_id, card_id, statuses=plan.CHAPTER_STATUSES, volume=volume)
    return [_chapter_item(svc, novel_id, c) for c in rows]


@router.post(_CARDS + "/{card_id}/chapters", dependencies=Writable)
def add_chapter(novel_id: str, volume: str, card_id: str, body: PlannedChapterIn, svc: Svc):
    """在卡末尾加一个待写章（只有计划，没有正文）。"""
    return _chapter_item(
        svc, novel_id, plan.add_planned_chapter(svc.root, novel_id, card_id, volume=volume, task=body.task)
    )


@router.put(_CARDS + "/{card_id}/chapters/{chapter_id}/plan", dependencies=Writable)
def put_chapter_plan(novel_id: str, volume: str, card_id: str, chapter_id: str, body: ChapterPlanIn, svc: Svc):
    plan.update_chapter(svc.root, novel_id, card_id, chapter_id, body.model_dump(exclude_unset=True), volume=volume)
    return {"ok": True}


@router.get(_CARDS + "/{card_id}/chapters/{chapter_id}/bundle")
def get_chapter_bundle(novel_id: str, volume: str, card_id: str, chapter_id: str, svc: Svc):
    """这一章的写章组件：写过的章是开写时存下的快照（当时真发出去的），待写章现拼（将要发的）。
    快照的 {sections, withheld, is_last} 之外带 source：snapshot / preview。"""
    plan.check_chapter_id(chapter_id)  # 格式错报 400；put_chapter 沿用旧行为，格式错的章号按"找不到"
    chapter = plan.read_card_chapter(svc.root, novel_id, card_id, chapter_id, volume=volume)
    if chapter["status"] == plan.PLANNED:
        if svc.chapter_task is None:
            raise InvalidInput("未配置规划指导文件")
        live = bundle.assemble_bundle(
            svc.root, novel_id, volume, card_id, chapter_id, guide=svc.chapter_task, categories=svc.categories
        )
        return {**live, "source": "preview"}
    snapshot = plan.read_bundle(svc.root, novel_id, card_id, chapter_id, volume=volume)
    if snapshot is None:
        raise NotFound("这一章没有写章组件的记录（它是这个功能出现之前写的）")
    return {**snapshot, "source": "snapshot"}


@router.post(_CARDS + "/{card_id}/shifts", dependencies=Writable)
def add_shift(novel_id: str, volume: str, card_id: str, body: ShiftIn, svc: Svc):
    return cardplan.add_shift(svc.root, novel_id, card_id, body.model_dump(exclude_unset=True), volume=volume)


@router.put(_CARDS + "/{card_id}/shifts/{shift_id}", dependencies=Writable)
def put_shift(novel_id: str, volume: str, card_id: str, shift_id: str, body: ShiftIn, svc: Svc):
    cardplan.write_shift(svc.root, novel_id, card_id, shift_id, body.model_dump(exclude_unset=True), volume=volume)
    return {"ok": True}


@router.delete(_CARDS + "/{card_id}/shifts/{shift_id}", dependencies=Writable)
def delete_shift(novel_id: str, volume: str, card_id: str, shift_id: str, svc: Svc):
    cardplan.delete_shift(svc.root, novel_id, card_id, shift_id, volume=volume)
    return {"ok": True}


@router.put(_CARDS + "/{card_id}/chapters/{chapter_id}")
def put_chapter(novel_id: str, volume: str, card_id: str, chapter_id: str, body: ChapterIn, svc: Svc):
    chapter = plan.read_card_chapter(svc.root, novel_id, card_id, chapter_id, volume=volume)
    if chapter["status"] == plan.PLANNED:
        raise InvalidInput(refs.NOT_WRITTEN)
    if chapter["status"] == plan.PARTIAL:  # 手改会把它变成"写完"，先让作者接着写或重写
        raise InvalidInput("这一章还没写完，请先接着写或重写")
    return _user_write(svc, novel_id, refs.chapter_ref(chapter["id"]), plan.chapter_text(body.title, body.body))


@router.delete(_CARDS + "/{card_id}/chapters/{chapter_id}")
def delete_chapter(novel_id: str, volume: str, card_id: str, chapter_id: str, svc: Svc):
    """直接删，不记改动、不能撤销；正在写这张卡时 400。"""
    svc.delete_chapter(novel_id, volume, card_id, chapter_id)
    return {"ok": True}
