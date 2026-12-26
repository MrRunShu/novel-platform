"""模板库、蓝本（用哪份模板、融合、我的要求）和新开书的路由。数据的样子在 opening_shapes。

出方案、采纳、开书往下走都在后台做：接口马上返回这时候的样子，后面听 GET /events，变了就重新读。
开始写正文以后，换模板、融合一律 409。
"""

from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from novel_platform.api import opening_shapes as shapes
from novel_platform.api import world_shapes
from novel_platform.api.common import NonBlank, Svc
from novel_platform.asking.ledger import MODES
from novel_platform.errors import InvalidInput
from novel_platform.service import Service
from novel_platform.storage import author_notes, changes, kinds, novels
from novel_platform.world import build, library

router = APIRouter()
_BOOK = "/api/novels/{novel_id}"
_BLEND = _BOOK + "/blueprint/blend"
_OPENING = _BOOK + "/opening"
_SIDES = {"want": author_notes.WANT, "no": author_notes.NO}


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class TemplateIn(_Body):
    id: str


class SaveIn(_Body):
    name: NonBlank
    one: str = ""
    groups: list[str] = []


class MixIn(_Body):
    part: str  # 内置种类或 systems
    id: str


class BlendIn(_Body):
    main: str
    aids: list[str] = []
    say: str = ""


class SayIn(_Body):
    text: str = ""  # 出错、停了要重试就不给


class SourceIn(_Body):
    part: str
    source: str  # main、某份辅模板的 id 或 both


class UndoIn(_Body):
    confirm: bool = False


class ClashIn(_Body):
    key: str  # 空串是重选


class RequirementIn(_Body):
    side: Literal[tuple(_SIDES)]
    text: NonBlank


class RewriteIn(_Body):
    text: NonBlank


class StartIn(_Body):
    words: str = ""
    mode: Literal[tuple(MODES)] = "ask"


class SaidIn(_Body):
    text: NonBlank
    last_reply: str = ""


class AnswerIn(_Body):
    """key 是选项；own 是自己写，字在 text；skip 是这一格 AI 来，rest 是后面都 AI 来。和别的卡同一种回答。"""

    id: str
    key: NonBlank
    text: str = ""


class ReviseIn(_Body):
    slot: str
    key: str = ""
    text: str = ""


class ModeIn(_Body):
    mode: Literal[tuple(MODES)]


# ---- 模板库 ----


@router.get("/api/templates")
def get_library(svc: Svc):
    groups, templates = library.shelf(svc.root), library.templates(svc.root)
    return shapes.shelf([{k: g[k] for k in ("id", "name", "lead")} for g in groups], templates)


@router.get("/api/templates/{template_id}")
def preview(template_id: str, svc: Svc):
    """一份模板的全部设定，样子和 GET /world 一样，不写进任何一本书。自带的问题按推荐的那种算。"""
    return _preview(library.get(svc.root, template_id).choose())


def _preview(t: library.Template) -> dict:
    own = {k.name: {"id": k.name, "initial": k.name[0], **k.model_dump()} for k in t.kinds}
    builtin = {b.name: {"id": i, **b._asdict()} for i, b in kinds.BUILTIN.items()}
    listed = [(kind, e) for kind, rows in t.entries.items() for e in rows]
    ids = {e.name: f"t{n}" for n, (_, e) in enumerate(listed, 1)}
    return {
        "title": t.name,
        "tags": [t.tags.get(key, "") for key in novels.TAGS],
        "has_written": False,
        "last_chapter": 0,
        "kinds": [world_shapes.kind(k) for k in (builtin | own).values()],
        "entries": [world_shapes.template_entry(e, (builtin | own)[kind]["id"], ids) for kind, e in listed],
        "people": [],
        "systems": [world_shapes.system(x) for x in library.numbered(t.systems)],
        "proposals": [],
        "blueprint": {
            "main": t.id,
            "name": t.name,
            "one": t.one,
            "chosen": None,
            "mix": {},
            "blend": None,
            "clashes": [],
        },
        "requirements": {side: [] for side in _SIDES},
    }


# ---- 蓝本 ----


def read_blueprint(svc: Service, novel_id: str) -> tuple[dict, dict, dict[str, str]]:
    """GET /world 里归这里的三样：(blueprint, requirements, 还没定的对不上 {引用: 怎么撞的})。"""
    now = svc.blending.look(novel_id)
    with novels.session(svc.root, novel_id) as s:
        main, mixed = novels.get_book(s, novel_id).world_template, build.mixed(s, novel_id)
        wishes = {side: list(map(shapes.requirement, author_notes.alive(s, kind))) for side, kind in _SIDES.items()}
    shown = shapes.blueprint(now, main, mixed, library.templates(svc.root))
    used = svc.opening.template(novel_id)
    shown["chosen"] = {k: used[k] for k in ("id", "name")} if used and not used["laid"] else None  # 选好了，还没写进书
    return shown, wishes, shapes.clash_of(now["clashes"])


def _shown(svc: Service, novel_id: str, **more) -> dict:
    return {"blueprint": read_blueprint(svc, novel_id)[0], **more}


@router.post(_BOOK + "/blueprint/use")
def use(novel_id: str, body: TemplateIn, svc: Svc):
    """用这一份开始。铺设定、问它自带的问题都由开书往下走，所以和开书返回同一种样子。已经有世界的用 replace。"""
    return shapes.opening(svc.opening.use(novel_id, body.id))


@router.get(_BOOK + "/blueprint/replace")
def would_replace(novel_id: str, id: str, svc: Svc):
    """整份换之前给作者看的 {goes, stays}：会拿走什么、留下什么，每条是 {kind, name}。"""
    return build.would_replace(svc.root, novel_id, id)


@router.post(_BOOK + "/blueprint/replace")
def replace(novel_id: str, body: TemplateIn, svc: Svc):
    """整份换成这一份。换完停着，作者说接着，调 opening/resume。"""
    now = svc.opening.replace(novel_id, body.id)
    return _shown(svc, novel_id, change_id=now["change_id"])


@router.post(_BOOK + "/blueprint/save")
def save_template(novel_id: str, body: SaveIn, svc: Svc):
    """把这本书另存为模板。"""
    groups = [g for g in body.groups if g != library.OWN]
    return {"id": library.save_own(svc.root, novel_id, body.name, groups, body.one).id}


@router.post(_BOOK + "/blueprint/mix")
def mix(novel_id: str, body: MixIn, svc: Svc):
    """这一类换成那份模板的，马上换好；对不上的在后台查。"""
    now = svc.blending.pick(novel_id, body.id, [shapes.part_of(body.part)])
    return _shown(svc, novel_id, change_id=now["change_id"])


@router.post(_BLEND)
def start_blend(novel_id: str, body: BlendIn, svc: Svc):
    svc.blending.propose(novel_id, body.main, body.aids, body.say)
    return _shown(svc, novel_id)


@router.post(_BLEND + "/stop")
def stop_blend(novel_id: str, svc: Svc):
    svc.blending.stop(novel_id)
    return _shown(svc, novel_id)


@router.post(_BLEND + "/redo")
def redo_blend(novel_id: str, body: SayIn, svc: Svc):
    svc.blending.redo(novel_id, body.text)
    return _shown(svc, novel_id)


@router.put(_BLEND + "/source")
def set_blend_source(novel_id: str, body: SourceIn, svc: Svc):
    plan = svc.blending.look(novel_id)["plan"]
    if plan is None:
        raise InvalidInput("现在没有融合方案")
    svc.blending.set_source(novel_id, *shapes.source_of(body.part, body.source, plan))
    return _shown(svc, novel_id)


@router.delete(_BLEND)
def drop_blend(novel_id: str, svc: Svc):
    svc.blending.drop(novel_id)
    return _shown(svc, novel_id)


@router.post(_BLEND + "/adopt")
def adopt_blend(novel_id: str, svc: Svc):
    svc.blending.adopt(novel_id)
    return _shown(svc, novel_id)


@router.post(_BLEND + "/undo")
def undo_blend(novel_id: str, body: UndoIn, svc: Svc):
    """返回里另有 {done, lost, kept}：done 为假时什么都没动，给作者看过清单再带 confirm。"""
    done = svc.blending.undo(novel_id, confirm=body.confirm)
    return _shown(svc, novel_id, **done)


@router.put(_BOOK + "/blueprint/clashes/{clash_id}")
def decide_clash(novel_id: str, clash_id: str, body: ClashIn, svc: Svc):
    now = svc.blending.settle(novel_id, clash_id, body.key)
    return _shown(svc, novel_id, change_id=now["change_id"])


@router.post(_BOOK + "/blueprint/check")
def check_again(novel_id: str, svc: Svc):
    """换过一类以后没查成的，再查一次。"""
    svc.blending.look_again(novel_id)
    return _shown(svc, novel_id)


# ---- 我的要求 ----


@router.post(_BOOK + "/requirements")
def add_requirement(novel_id: str, body: RequirementIn, svc: Svc):
    with changes.editing(svc.root, novel_id, by_author=True, summary="加了一条要求") as (s, change):
        note = author_notes.add(s, _SIDES[body.side], body.text)
        shown = shapes.requirement(note)
    return {**shown, "change_id": change.id}


@router.put(_BOOK + "/requirements/{note_id}")
def rewrite_requirement(novel_id: str, note_id: str, body: RewriteIn, svc: Svc):
    """改一条要求；聊天里「我记成：……」那一行的修改也走这里，拿掉用下面的 DELETE。"""
    with changes.editing(svc.root, novel_id, by_author=True, summary="改了一条要求") as (s, change):
        shown = shapes.requirement(author_notes.rewrite(s, note_id, body.text))
    return {**shown, "change_id": change.id}


@router.delete(_BOOK + "/requirements/{note_id}")
def remove_requirement(novel_id: str, note_id: str, svc: Svc):
    with changes.editing(svc.root, novel_id, by_author=True, summary="拿掉了一条要求") as (s, change):
        author_notes.drop(s, note_id)
    return {"change_id": change.id}


# ---- 开书 ----


@router.get(_OPENING)
def look(novel_id: str, svc: Svc):
    return shapes.opening(svc.opening.look(novel_id))


@router.post(_OPENING)
def start(novel_id: str, body: StartIn, svc: Svc):
    return shapes.opening(svc.opening.start(novel_id, body.words, mode=body.mode))


@router.post(_OPENING + "/said")
def said(novel_id: str, body: SaidIn, svc: Svc):
    """问着问题时作者在页面上打了一句话。聊天里说的由聊天自己转过来，不走这里。"""
    return shapes.opening(svc.opening.said(novel_id, body.text, last_reply=body.last_reply))


@router.post(_OPENING + "/answer")
def answer(novel_id: str, body: AnswerIn, svc: Svc):
    reply = {"own": {"text": body.text}, "skip": {"leave": "this"}, "rest": {"leave": "rest"}}
    return shapes.opening(svc.opening.answer(novel_id, body.id, **reply.get(body.key, {"option": body.key})))


@router.post(_OPENING + "/revise")
def revise(novel_id: str, body: ReviseIn, svc: Svc):
    return shapes.opening(svc.opening.revise(novel_id, body.slot, option=body.key, text=body.text))


@router.put(_OPENING + "/mode")
def set_mode(novel_id: str, body: ModeIn, svc: Svc):
    return shapes.opening(svc.opening.set_mode(novel_id, body.mode))


@router.post(_OPENING + "/stop")
def stop(novel_id: str, svc: Svc):
    return shapes.opening(svc.opening.stop(novel_id))


@router.post(_OPENING + "/resume")
def resume(novel_id: str, svc: Svc):
    return shapes.opening(svc.opening.resume(novel_id))


@router.post(_OPENING + "/fill-hero")
def fill_hero(novel_id: str, svc: Svc):
    """「剩下的 AI 来写」：主角还待定的几格都写上，等作者点头。"""
    now = svc.opening.fill_hero(novel_id)
    return {**shapes.opening(now), "change_id": now["change_id"]}
