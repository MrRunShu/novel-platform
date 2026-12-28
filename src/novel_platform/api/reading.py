"""只读的几样：正文页的目录、一章的正文、写这一章时带了什么。"""

from fastapi import APIRouter

from novel_platform.api.common import Svc
from novel_platform.errors import InvalidInput
from novel_platform.storage import booktext, chapterstore, kinds, novels, paragraphs, route
from novel_platform.writing import finished

router = APIRouter(prefix="/api/novels/{novel_id}")


@router.get("/toc")
def get_toc(novel_id: str, svc: Svc):
    """全书的章按故事的先后，不带正文（形状见 booktext.toc）。"""
    return booktext.toc(svc.root, novel_id)


@router.get("/card-of/{ref}")
def card_of(novel_id: str, ref: str, svc: Svc):
    """步、阶段、章在哪张故事卡上。"""
    kind, _, obj_id = ref.partition(":")
    if kind == "chapter":
        return {"card_id": chapterstore.read_chapter(svc.root, novel_id, obj_id)["card_id"]}
    find = {"step": route.step_card, "stage": route.stage_card}.get(kind)
    if find is None:
        raise InvalidInput("只有步、阶段、章在故事卡上")
    with novels.session(svc.root, novel_id) as s:
        return {"card_id": find(s, obj_id)}


@router.get("/chapters/{chapter_id}")
def get_chapter(novel_id: str, chapter_id: str, svc: Svc):
    """hand_edited 是有没有作者亲手改过的段：重写会盖掉，页面先问一句。"""
    chapter = chapterstore.read_chapter(svc.root, novel_id, chapter_id)
    cells = {k: chapter[k] for k in ("id", "card_id", "title", "status", "body", "update_error")}
    return cells | {"hand_edited": paragraphs.hand_edited(svc.root, novel_id, chapter)}


@router.get("/chapters/{chapter_id}/finished")
def get_finished(novel_id: str, chapter_id: str, svc: Svc):
    """「写好了」的卡：查过哪几样、改了哪几处（形状见 writing/finished.py）。"""
    return finished.card(svc.root, novel_id, chapter_id)


@router.get("/chapters/{chapter_id}/material")
def get_material(novel_id: str, chapter_id: str, svc: Svc):
    """{needs, withheld, techniques, materials, work}：要用的设定、这一章不发的、用了哪些技巧、开写时交给 AI 的分段，
    和它是怎么写出来的（形状见 chapterstore.NEW_WORK）。techniques、materials 来自开写时的快照，没写过的章是空的：现拼一份要去搜技巧，打开页面时不该花这个时间。"""
    card_id = chapterstore.read_chapter(svc.root, novel_id, chapter_id)["card_id"]
    with novels.session(svc.root, novel_id) as s:
        found = route.read(s, card_id)
        needs, withheld = found.needs(chapter_id), found.withheld(chapter_id)
        heads = kinds.names_of(s, [*needs, *withheld])
    named = [[{"ref": ref, "head": heads[ref], "name": found.name(ref)} for ref in refs] for refs in (needs, withheld)]
    snapshot = chapterstore.read_bundle(svc.root, novel_id, card_id, chapter_id) or {}
    return {
        "needs": named[0],
        "withheld": named[1],
        "techniques": snapshot.get("skill_names", []),
        "materials": [{"label": x["title"], "text": x["text"]} for x in snapshot.get("sections", [])],
        "work": chapterstore.read_work(svc.root, novel_id, card_id, chapter_id),
    }
