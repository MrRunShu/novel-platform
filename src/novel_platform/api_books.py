"""书的内容路由：书架、设定（含派系和人物）、卷、故事卡、章。

路由都用普通 def：FastAPI 放进线程池执行。id、卷号、章号等的校验在 storage 的入口函数里做，这里不重复。
作者在页面上手写的内容都走 changes.apply_write（who='user'），所以都有改动记录、能撤销。
"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

from novel_platform import overview, templates
from novel_platform.api_common import NonBlank, Svc
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import changes, docs, novels, plan, refs, state

router = APIRouter(prefix="/api")


class TitleIn(BaseModel):
    title: NonBlank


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


class SeenIn(BaseModel):
    n: int  # 合法性由 state 校验


class ChapterIn(BaseModel):
    title: str
    body: NonBlank


def _ref_card(volume: str, card_id: str) -> str:
    return f"card:{volume}:{card_id}"


def _ref_chapter(volume: str, card_id: str, no: int) -> str:
    return f"chapter:{volume}:{card_id}:{no}"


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


@router.delete("/novels/{novel_id}")
def delete_novel(novel_id: str, svc: Svc):
    svc.delete_novel(novel_id)
    return {"ok": True}


# ---- 设定、派系、人物 ----


@router.get("/novels/{novel_id}/docs")
def get_docs(novel_id: str, svc: Svc):
    return [
        {
            **d,
            "has_content": docs.has_content(d["text"]),
            "authors": changes.paragraph_authors(svc.root, novel_id, f"doc:{d['name']}", d["text"]),
        }
        for d in docs.list_docs(svc.root, novel_id, svc.categories)
    ]


@router.put("/novels/{novel_id}/docs/{name}")
def put_doc(novel_id: str, name: str, body: BodyIn, svc: Svc):
    return _user_write(svc, novel_id, f"doc:{name}", body.body)


@router.post("/novels/{novel_id}/factions")
def create_faction(novel_id: str, body: FactionIn, svc: Svc):
    made = templates.create_node(
        svc.root,
        novel_id,
        "faction",
        templates.load_templates().faction_category(),
        body.name,
        body.intro,
        svc.categories,
        "user",
    )
    return {"ref": made["ref"], "change_id": made["change_id"]}


@router.post("/novels/{novel_id}/docs/{name}/people")
def create_person(novel_id: str, name: str, body: PersonIn, svc: Svc):
    made = templates.create_node(svc.root, novel_id, "person", name, body.name, body.body, svc.categories, "user")
    return {"ref": made["ref"], "change_id": made["change_id"]}


@router.put("/novels/{novel_id}/docs/{name}/people/{person}")
def put_person(novel_id: str, name: str, person: str, body: BodyIn, svc: Svc):
    ref = f"person:{name}:{person}"
    if not refs.ref_exists(svc.root, novel_id, ref, svc.categories):  # 写入口遇到不存在的人物会新建，这里不要
        raise NotFound(f"人物{person}")
    return _user_write(svc, novel_id, ref, body.body)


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
        "authors": changes.paragraph_authors(svc.root, novel_id, f"outline:{volume}", text),
    }


@router.put("/novels/{novel_id}/volumes/{volume}/outline")
def put_outline(novel_id: str, volume: str, body: BodyIn, svc: Svc):
    return _user_write(svc, novel_id, f"outline:{volume}", body.body)


# ---- 故事卡 ----

_CARDS = "/novels/{novel_id}/volumes/{volume}/cards"


@router.get(_CARDS)
def list_cards(novel_id: str, volume: str, svc: Svc):
    return overview.card_items(svc.root, novel_id, volume)


@router.post(_CARDS)
def create_card(novel_id: str, volume: str, body: CardIn, svc: Svc):
    """作者自己写的卡：add_card 只建文件，改动记录要在这里补（新建的撤销就是删除）。"""
    card_id = plan.new_card_id(svc.root, novel_id, volume=volume)
    card = plan.add_card(svc.root, novel_id, card_id, body.position, body.body, source="self", volume=volume)
    ref = _ref_card(volume, card_id)
    change_id = changes.record_change(svc.root, novel_id, ref, "user", f"新建了 {ref}", None, card["body"])
    return {"id": card_id, "change_id": change_id}


@router.get(_CARDS + "/{card_id}")
def get_card(novel_id: str, volume: str, card_id: str, svc: Svc):
    card = plan.read_card(svc.root, novel_id, card_id, volume=volume)
    return {
        **overview.card_item(svc.root, novel_id, volume, card),
        "authors": changes.paragraph_authors(svc.root, novel_id, _ref_card(volume, card_id), card["body"]),
        "target_words": (svc.chapter_task or {}).get("target_words"),
        "chapter_plan": plan.chapter_plan(card["body"]),
    }


@router.put(_CARDS + "/{card_id}")
def put_card(novel_id: str, volume: str, card_id: str, body: CardIn, svc: Svc):
    """正文走写入口（记改动、能撤销）；位置变更是单独的一次文件改写，不记撤销。
    先改位置：它非法时在任何改动之前就报 400。"""
    card = plan.read_card(svc.root, novel_id, card_id, volume=volume)
    if body.position != card["position"]:
        plan.write_card(svc.root, novel_id, card_id, body.position, card["body"], volume=volume)
    return _user_write(svc, novel_id, _ref_card(volume, card_id), body.body)


@router.delete(_CARDS + "/{card_id}")
def delete_card(novel_id: str, volume: str, card_id: str, svc: Svc):
    svc.delete_card(novel_id, card_id, volume=volume)
    return {"ok": True}


@router.put(_CARDS + "/{card_id}/status")
def put_card_status(novel_id: str, volume: str, card_id: str, body: StatusIn, svc: Svc):
    plan.set_card_status(svc.root, novel_id, card_id, body.status, volume=volume)
    return {"ok": True}


@router.post(_CARDS + "/{card_id}/seen")
def mark_seen(novel_id: str, volume: str, card_id: str, body: SeenIn, svc: Svc):
    plan.read_card(svc.root, novel_id, card_id, volume=volume)  # 不存在的卡不记
    state.set_seen(svc.root, novel_id, volume, card_id, body.n)
    return {"ok": True}


# ---- 章（流式写章在 api_stream）----


@router.get(_CARDS + "/{card_id}/chapters")
def list_chapters(novel_id: str, volume: str, card_id: str, svc: Svc):
    return [
        {
            **c,
            # 作者标记是按 ref 的整段文本（含标题行）算的，这里用同一个文本才对得上
            "authors": changes.paragraph_authors(
                svc.root,
                novel_id,
                _ref_chapter(volume, card_id, c["no"]),
                plan.chapter_text(c["title"], c["body"], c["partial"]),
            ),
        }
        for c in plan.read_card_chapters(svc.root, novel_id, card_id, volume=volume)
    ]


@router.put(_CARDS + "/{card_id}/chapters/{no}")
def put_chapter(novel_id: str, volume: str, card_id: str, no: int, body: ChapterIn, svc: Svc):
    chapter = next(
        (c for c in plan.read_card_chapters(svc.root, novel_id, card_id, volume=volume) if c["no"] == no), None
    )
    if chapter is None:
        raise NotFound(f"故事卡 {card_id} 的第 {no} 章")
    if chapter["partial"]:  # 手改会把它变成"写完"，先让作者接着写或重写
        raise InvalidInput("这一章还没写完，请先接着写或重写")
    return _user_write(svc, novel_id, _ref_chapter(volume, card_id, no), plan.chapter_text(body.title, body.body))
