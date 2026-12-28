"""书的内容路由：书架、卷、故事卡、章。设定和人物在 world.py。

路由都用普通 def：FastAPI 放进线程池执行。id 等的校验在 storage 的入口函数里做，这里不重复。
作者在页面上手写的内容都走 changes.apply_write（who='user'），所以都有改动记录、能撤销。
每个写入口都要说明算不算「最近的改动」、是哪一种（by_hand，见 storage/page_edits.py）。
"""

from contextlib import contextmanager
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field, model_validator

from novel_platform import overview
from novel_platform.api.common import TEXT_MAX, Body, NonBlank, Place, Svc
from novel_platform.storage import (
    authors,
    booktext,
    card_names,
    cardstore,
    changes,
    chapter_plans,
    chapterstore,
    mdsections,
    novels,
    page_edits,
    refs,
    route,
    shelf,
    volumestore,
)
from novel_platform.storage.changelog import ByHand
from novel_platform.writing import rework

router = APIRouter(prefix="/api")


class TitleIn(BaseModel):
    title: str = ""  # 书名只是显示名，可为空、可重复；strip 在 storage 里做


Scenes = Annotated[list[Annotated[NonBlank, Field(max_length=TEXT_MAX)]], Field(max_length=50)]  # 想看的场景，一句一个


class CardIn(BaseModel):
    """没给的不动。scenes 是改好以后的整串，写过的几个要原样带上，见 cardstore.set_scenes。"""

    body: NonBlank | None = None
    scenes: Scenes | None = None

    @model_validator(mode="after")
    def _says_something(self) -> "CardIn":
        if self.body is None and self.scenes is None:
            raise ValueError("没写要改什么")
        return self


class NewCardIn(BaseModel):
    body: NonBlank
    volume_id: str | None = None  # 建在哪一卷里；不给就不属于任何卷
    before_id: str | None = None  # 排在那一列的哪一项前面；不给排最后
    scenes: Scenes = []  # 每个只写一次


class MoveIn(BaseModel):
    id: str  # 要挪的卡或卷
    volume_id: str | None = None  # 挪进哪一卷（只对卡）；不给是书下那一列
    before_id: str | None = None  # 排在那一列的哪一项前面；不给排最后


class OutlineIn(Body):
    """一章的章名、章纲、写哪几步；没给的不动。内容由 chapterstore、route 校验。"""

    title: str | None = None
    story: str | None = None
    step_ids: list[str] | None = None


class CardConsoleIn(Body):
    core: str  # 卡纲正文里的「核心」段


class ParagraphIn(BaseModel):
    """正文里的一段。before 是作者看到的原文，对不上就不改。"""

    chapter_id: str
    index: int = Field(ge=0)  # 这一章第几段，从 0 数；空一行是分段
    before: NonBlank


class ParagraphEditIn(ParagraphIn):
    value: str  # 改成什么；空的是删掉这一段


class ParagraphsIn(BaseModel):
    edits: list[ParagraphEditIn] = Field(min_length=1, max_length=50)


class OpinionIn(BaseModel):
    """作者对正文的一条意见。index、before 说是哪一段（见 ParagraphIn），都不给是说整章，改哪几段由 AI 挑。"""

    chapter_id: str
    index: int | None = Field(None, ge=0)
    before: str = ""
    text: NonBlank = Field(max_length=1000)

    @model_validator(mode="after")
    def _says_which(self) -> "OpinionIn":
        if (self.index is None) != (not self.before.strip()):
            raise ValueError("说的是哪一段，index 和 before 要一起给")
        return self


class OpinionsIn(BaseModel):
    notes: list[OpinionIn] = Field(min_length=1, max_length=20)


def _user_write(svc, novel_id: str, ref: str, text: str, by_hand: ByHand) -> dict:
    change_id = changes.apply_write(svc.root, novel_id, ref, text, "user", by_hand=by_hand)
    return {"ok": True, "change_id": change_id}


def _user_edit(novel_id: str, card_id: str, svc: Svc):
    """作者亲手改这张卡（卡纲、章纲、加章删章）就是认可它。只挂在用户的写路由上；
    AI 改的路径不经过路由，所以不会触发。
    认可放在处理函数成功返回之后：被拒绝的修改（如卡纲格式不对的 400）没有改到任何东西，不该认可。处理函数抛错时异常会从 yield 处抛进来，
    后面的认可就不执行。scope="function" 让这段收尾在响应发出之前跑完：默认的 request 范围是响应发出之后，
    前端收到响应立刻重取列表，会抢在认可之前读到旧的"待采纳"。"""
    yield
    cardstore.accept_card(svc.root, novel_id, card_id)


UserEdit = [Depends(_user_edit, scope="function")]


# ---- 书 ----


@router.get("/novels")
def list_novels(svc: Svc, place: Place):
    """书架。打不开的书原样给出 {novel_id, title, created_at, problem}，没有进度那些项。找不到放书的文件夹是 404。"""
    place.check(svc.root)
    return [
        entry if "problem" in entry else overview.shelf_item(svc.root, entry) for entry in novels.list_all(svc.root)
    ]


@router.post("/novels")
def create_novel(body: TitleIn, svc: Svc, place: Place):
    place.check(svc.root)
    return {"novel_id": novels.create(svc.root, body.title)}


@router.get("/novels/{novel_id}")
def get_novel(novel_id: str, svc: Svc):
    return novels.get_meta(svc.root, novel_id)


@router.put("/novels/{novel_id}")
def rename_novel(novel_id: str, body: TitleIn, svc: Svc):
    with changes.editing(
        svc.root, novel_id, by_author=True, summary="改了书名", by_hand=page_edits.direct("book:#title")
    ) as (s, _):
        novels.rename(s, body.title)
    return {"ok": True}


@router.delete("/novels/{novel_id}")
def delete_novel(novel_id: str, svc: Svc):
    svc.delete_novel(novel_id)
    return {"ok": True}


# ---- 正文：从头读到尾、导出 ----


@router.get("/novels/{novel_id}/book.txt")
def download_book(novel_id: str, svc: Svc):
    data = booktext.read_book(svc.root, novel_id)
    name = quote(f"{data['title'] or '未命名'}.txt", safe="")  # HTTP 头只能是 ASCII，中文名按 RFC 5987 编码
    return Response(
        booktext.book_txt(data),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=\"book.txt\"; filename*=UTF-8''{name}"},
    )


# ---- 卷与卷纲 ----


@router.get("/novels/{novel_id}/shelf")
def get_shelf(novel_id: str, svc: Svc):
    """书下那一列，按故事的先后：卷（带它的卡）和不属于任何卷的故事卡（形状见 overview.story_list）。"""
    return overview.story_list(svc.root, novel_id)


@router.post("/novels/{novel_id}/shelf/move")
def move_on_shelf(novel_id: str, body: MoveIn, svc: Svc):
    """把一张卡或一卷挪个位置；卡可以挪进一卷、挪出来。"""
    is_volume = body.id in [x["id"] for x in volumestore.list_volumes(svc.root, novel_id)]
    ref = refs.volume_ref(body.id) if is_volume else refs.card_ref(body.id)
    by_hand = page_edits.direct(f"{ref}#place")
    with changes.recording(svc.root, novel_id, who="user", summary="挪了位置", target=ref, by_hand=by_hand):
        shelf.move(svc.root, novel_id, body.id, volume_id=body.volume_id, before_id=body.before_id)
    return {"ok": True}


# ---- 故事卡 ----

_CARDS = "/novels/{novel_id}/cards"  # 单张卡的接口不带卷：卡可以不属于任何卷


@router.post(_CARDS)
def create_card(novel_id: str, body: NewCardIn, svc: Svc):
    """作者自己写的卡，可以不属于任何卷：新建的撤销就是删除。"""
    card_id = cardstore.new_card_id(svc.root, novel_id)
    ref = refs.card_ref(card_id)
    said = mdsections.core_text(body.body) or body.scenes  # 只起了个名字的空卡，没有要告诉 AI 的
    by_hand = page_edits.told(ref) if said else None
    summary = f"新建了 {ref}"
    with changes.recording(svc.root, novel_id, who="user", summary=summary, target=ref, by_hand=by_hand) as change:
        card = shelf.add_card(
            svc.root,
            novel_id,
            card_id,
            body.body,
            volume_id=body.volume_id,
            before_id=body.before_id,
            source="self",
            scenes=body.scenes,
        )
        authors.mark(svc.root, novel_id, ref, card["body"], "user")
    told = {"title": "新故事卡", "answer": f"建好了{card_names.mark(card_id)}", "link": ref}
    svc.chat.tell(novel_id, "done", {**told, "change_id": change.id})
    return {"id": card_id, "change_id": change.id}


@router.get(_CARDS + "/{card_id}")
def get_card(novel_id: str, card_id: str, svc: Svc):
    return cardstore.read_card(svc.root, novel_id, card_id)


@router.put(_CARDS + "/{card_id}", dependencies=UserEdit)
def put_card(novel_id: str, card_id: str, body: CardIn, svc: Svc):
    """改卡纲、想看的场景，一起改算一次改动，能撤。正文走写入口。"""
    before = cardstore.read_card(svc.root, novel_id, card_id)["body"]  # 卡不存在是 404：写入口只认已有的对象
    ref = refs.card_ref(card_id)
    if body.scenes is None:
        renamed = mdsections.with_title(before, "") == mdsections.with_title(body.body, "")
        by_hand = page_edits.direct(f"{ref}#title") if renamed else page_edits.told(ref)
        return _user_write(svc, novel_id, ref, body.body, by_hand)
    summary = "改了想看的场景" if body.body is None else "改了卡纲和想看的场景"
    by_hand = page_edits.told(f"{ref}#scenes" if body.body is None else ref)
    with changes.recording(svc.root, novel_id, who="user", summary=summary, target=ref, by_hand=by_hand) as change:
        with changes.editing(svc.root, novel_id, by_author=True) as (s, _):
            cardstore.set_scenes(s, card_id, body.scenes)
        if body.body is not None:
            changes.apply_write(svc.root, novel_id, ref, body.body, "user")
    return {"ok": True, "change_id": change.id}


@router.delete(_CARDS + "/{card_id}")
def delete_card(novel_id: str, card_id: str, svc: Svc):
    svc.delete_card(novel_id, card_id)
    return {"ok": True}


@router.put(_CARDS + "/{card_id}/console", dependencies=UserEdit)
def put_card_core(novel_id: str, card_id: str, body: CardConsoleIn, svc: Svc):
    """只改卡纲里的「核心」段，别的不动。"""
    text = mdsections.with_core(cardstore.read_card(svc.root, novel_id, card_id)["body"], body.core)
    ref = refs.card_ref(card_id)
    return _user_write(svc, novel_id, ref, text, page_edits.told(ref))


# ---- 章（写章在 jobs.py）----


def _structure_writable(novel_id: str, card_id: str, svc: Svc) -> None:
    """改章结构（加章、章纲）的路由共用：这张卡正在写章就拒绝。保护只在 Service.ensure_card_free 一处。"""
    svc.ensure_card_free(novel_id, card_id)


Writable = [Depends(_structure_writable)]


@router.post(_CARDS + "/{card_id}/rework")
def rework_paragraphs(novel_id: str, card_id: str, body: OpinionsIn, svc: Svc):
    """让 AI 照作者的意见改，马上返回这件活。活的 detail.places 是要改哪几处、改到哪了；改完不写进正文，
    在待处理里（rework:…）等他一处处定。"""
    return {"job": rework.start(svc, novel_id, card_id, [x.model_dump() for x in body.notes])}


@router.put(_CARDS + "/{card_id}/paragraphs", dependencies=Writable + UserEdit)
def put_paragraphs(novel_id: str, card_id: str, body: ParagraphsIn, svc: Svc):
    """只改正文的某几段，别的一字不动，算作者改的。有一段和 before 对不上就都不改，回 409。"""
    edits, chapters = [x.model_dump() for x in body.edits], {x.chapter_id for x in body.edits}
    ref = refs.chapter_ref(*chapters) if len(chapters) == 1 else refs.card_ref(card_id)
    by_hand = page_edits.direct(f"{ref}#body")
    return {"change_id": rework.put_paragraphs(svc.root, novel_id, card_id, edits, by_hand=by_hand)}


@router.post(_CARDS + "/{card_id}/chapters", dependencies=Writable + UserEdit)
def add_chapter(novel_id: str, card_id: str, body: OutlineIn, svc: Svc):
    """作者在卡末尾加一个待写章；step_ids 说它写哪几步。"""
    said = {"title": body.title or "", "story": body.story or ""}
    by_hand = page_edits.told()
    with _recording(svc, novel_id, card_id, "加了一章", by_hand) as change:
        chapter_id = chapterstore.add_planned_chapter(svc.root, novel_id, card_id, **said)["id"]
        by_hand.about = refs.chapter_ref(chapter_id)
        _put_steps(svc, novel_id, card_id, chapter_id, body.step_ids)
    return {"id": chapter_id, "change_id": change.id}


@router.put(_CARDS + "/{card_id}/chapters/{chapter_id}/outline", dependencies=Writable + UserEdit)
def put_chapter_outline(novel_id: str, card_id: str, chapter_id: str, body: OutlineIn, svc: Svc):
    """改章名、章纲、写哪几步。写好的章也能改，正文不变。"""
    said = {"title": body.title, "story": body.story}
    ref, renamed = refs.chapter_ref(chapter_id), body.story is None and body.step_ids is None
    by_hand = page_edits.direct(f"{ref}#title") if renamed else page_edits.told(ref)
    with _recording(svc, novel_id, card_id, "改了一章的章纲", by_hand) as change:
        chapterstore.edit_outline(svc.root, novel_id, card_id, chapter_id, **said)
        _put_steps(svc, novel_id, card_id, chapter_id, body.step_ids)
    return {"change_id": change.id}


@contextmanager
def _recording(svc, novel_id: str, card_id: str, summary: str, by_hand: ByHand):
    """作者的一次改动，要么全成、要么一格不改。"""
    target = refs.card_ref(card_id)
    change = changes.recording(svc.root, novel_id, who="user", summary=summary, target=target, by_hand=by_hand)
    with change as made, novels.session_with_files(svc.root, novel_id):
        yield made


def _put_steps(svc, novel_id: str, card_id: str, chapter_id: str, step_ids: list[str] | None) -> None:
    if step_ids is not None:
        with novels.session(svc.root, novel_id) as s:
            chapter_plans.report_untold(s, card_id, chapter_id, left=step_ids)
            route.set_chapters(s, card_id, {chapter_id: step_ids})


@router.post(_CARDS + "/{card_id}/chapters/{chapter_id}/update/retry")
def retry_chapter_update(novel_id: str, card_id: str, chapter_id: str, svc: Svc):
    """写完后更新失败的章再试一次（作者点了才做，不自动重试），返回 {job}；又失败了，原因还记在章上。
    这一章没有失败的更新是 400，卡正在写章、这一章正在更新是 409。"""
    return {"job": svc.retry_chapter_update(novel_id, card_id, chapter_id)}


@router.delete(_CARDS + "/{card_id}/chapters/{chapter_id}", dependencies=UserEdit)
def delete_chapter(novel_id: str, card_id: str, chapter_id: str, svc: Svc):
    """直接删，不记改动、不能撤销；正在写这张卡时 400。"""
    svc.delete_chapter(novel_id, card_id, chapter_id)
    return {"ok": True}
