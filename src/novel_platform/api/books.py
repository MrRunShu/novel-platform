"""书的内容路由：书架、设定（含派系和人物）、卷、故事卡、章。

路由都用普通 def：FastAPI 放进线程池执行。id 等的校验在 storage 的入口函数里做，这里不重复。
作者在页面上手写的内容都走 changes.apply_write（who='user'），所以都有改动记录、能撤销。
"""

from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from novel_platform import overview, templates
from novel_platform.api.common import NonBlank, Svc
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.flow.view import flow_summary
from novel_platform.planning.annotate import TARGET_KINDS
from novel_platform.storage import (
    abilities,
    ability_proposal,
    booktext,
    cardplan,
    changes,
    docs,
    lines,
    novels,
    plan,
    planview,
    refs,
    seeds,
    state,
)
from novel_platform.writing import merge
from novel_platform.writing import bundle

router = APIRouter(prefix="/api")


class TitleIn(BaseModel):
    title: str = ""  # 书名只是显示名，可为空、可重复；strip 在 storage 里做


class GenresIn(BaseModel):
    genres: list[str]  # 是否在名单里、个数由 novels.set_genres 校验


class BodyIn(BaseModel):
    body: str


class ReviewSwitchIn(BaseModel):
    on: StrictBool


class FoundSeedIn(BaseModel):
    chapter_id: str | None = None  # planted 为真时必给
    what: NonBlank
    planted: StrictBool


class InsertCardIn(BaseModel):
    title: NonBlank
    story: NonBlank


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


class PlanGenerateIn(BaseModel):
    opinion: str = Field("", max_length=plan.IDEA_MAX)  # 作者对这次规划的意见，原话原样进规划输入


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
    lines: list[dict] | None = None  # 涉及的线 [{line_id, note, closes_line}]；所属单元 unit_id 不开放
    summary: str | None = None
    switches: list[str] | None = None  # 这一章勾选的"有什么戏"，名字在 GET /api/skill-switches 的名单里
    tension: StrictInt | None = None  # 张力分 0–5（0＝没填）；StrictInt 挡掉 true、"3"，范围由 plan 校验
    plant: list[dict] | None = None  # 本章计划埋的伏笔 [{id?, what, plan_close, line_id}]，整体替换；不落在章的列上
    close: list[dict] | None = None  # 本章计划收的伏笔 [{seed_id}]，整体替换


class VolumeConsoleIn(BaseModel):
    """卷的控制台；没给的格子不动，各格的合法性由 plan 校验。"""

    model_config = ConfigDict(extra="forbid")

    idea: str | None = None
    tone: str | None = None
    line_ids: list[str] | None = None


class AnswerItemIn(BaseModel):
    index: int  # 问题在卡的 questions 里的序号，从 0 起
    answer: str


class CardConsoleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idea: str | None = None
    people: list[str] | None = None  # 对应的人物 id
    attached_lines: list[str] | None = None  # [线 id]
    answers: list[AnswerItemIn] | None = None
    core: str | None = None  # 卡纲正文里的"核心"段，经写入口记改动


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


class PickIn(BaseModel):
    index: int  # 选了第几个方向，从 0 起；序号对不对由 outline_plan 认领时校验


class NoteTargetIn(BaseModel):
    kind: Literal[TARGET_KINDS]
    chapter_id: str | None = None  # head 以外都要给；这章在不在这张卡里由 annotate 校验


class NoteIn(BaseModel):
    """一条批注：指向哪里、作者原话。label（界面上的显示名）是前端自己的事，后端按 target 重新描述，所以不收。"""

    target: NoteTargetIn
    text: NonBlank = Field(max_length=1000)


class AnnotationsIn(BaseModel):
    notes: list[NoteIn] = Field(min_length=1, max_length=20)


def _user_write(svc, novel_id: str, ref: str, text: str) -> dict:
    change_id = changes.apply_write(svc.root, novel_id, ref, text, "user", svc.categories)
    return {"ok": True, "change_id": change_id}


def _user_edit(novel_id: str, volume: str, card_id: str, svc: Svc):
    """作者亲手改这张卡（卡纲、终点、章计划、转折点、加章删章）就是认可它。只挂在用户的写路由上；
    AI 改的路径不经过路由，所以不会触发。
    认可放在处理函数成功返回之后：被拒绝的修改（如卡纲格式不对的 400）没有改到任何东西，不该认可，
    否则还会清掉 replan 卡的 snapshot，让"拒绝重新规划"失效。处理函数抛错时异常会从 yield 处抛进来，
    后面的认可就不执行。scope="function" 让这段收尾在响应发出之前跑完：默认的 request 范围是响应发出之后，
    前端收到响应立刻重取列表，会抢在认可之前读到旧的"待采纳"。"""
    yield
    svc.mark_accepted(novel_id, volume, card_id)


UserEdit = [Depends(_user_edit, scope="function")]


# ---- 书 ----


@router.get("/novels")
def list_novels(svc: Svc):
    return [overview.shelf_item(svc.root, entry, svc.steps, svc.categories) for entry in novels.list_all(svc.root)]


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


@router.put("/novels/{novel_id}/genres")
def put_genres(novel_id: str, body: GenresIn, svc: Svc):
    novels.set_genres(svc.root, novel_id, body.genres)
    return {"genres": novels.get_meta(svc.root, novel_id)["genres"]}


@router.delete("/novels/{novel_id}")
def delete_novel(novel_id: str, svc: Svc):
    svc.delete_novel(novel_id)
    return {"ok": True}


# ---- 正文：从头读到尾、导出 ----


@router.get("/novels/{novel_id}/book")
def get_book(novel_id: str, svc: Svc):
    """按卷、按卡顺序排的已并入的章，带全书章号（形状见 booktext.read_book）。"""
    return booktext.read_book(svc.root, novel_id)


@router.get("/novels/{novel_id}/book.txt")
def download_book(novel_id: str, svc: Svc):
    data = booktext.read_book(svc.root, novel_id)
    name = quote(f"{data['title'] or '未命名'}.txt", safe="")  # HTTP 头只能是 ASCII，中文名按 RFC 5987 编码
    return Response(
        booktext.book_txt(data),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=\"book.txt\"; filename*=UTF-8''{name}"},
    )


@router.get("/novels/{novel_id}/review")
def get_review_switch(novel_id: str, svc: Svc):
    return {"on": novels.get_review_on(svc.root, novel_id)}


@router.put("/novels/{novel_id}/review")
def put_review_switch(novel_id: str, body: ReviewSwitchIn, svc: Svc):
    novels.set_review_on(svc.root, novel_id, body.on)
    return {"on": body.on}


# ---- 设定、派系、人物 ----


@router.get("/novels/{novel_id}/docs")
def get_docs(novel_id: str, svc: Svc):
    """设定和派系；派系多带结构化的 people，它的 text 是介绍加人物小节的整段 Markdown；
    每个人物再带 line_ids（相关的线）、resource_count（没用完的资源数）、stance（立场）。"""
    return overview.doc_items(svc.root, novel_id, svc.categories)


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


@router.post("/novels/{novel_id}/enter-volume")
def enter_volume(novel_id: str, svc: Svc):
    """确认卡、总览建议位的"进入正文创作"：没有卷先建第一卷，返回该进的那一卷（见 Service.enter_volume）。"""
    return svc.enter_volume(novel_id)


@router.put("/novels/{novel_id}/volumes/{volume}")
def rename_volume(novel_id: str, volume: str, body: VolumeNameIn, svc: Svc):
    plan.set_volume_name(svc.root, novel_id, body.name, volume=volume)
    return {"ok": True}


@router.get("/novels/{novel_id}/volumes/{volume}/outline")
def get_outline(novel_id: str, volume: str, svc: Svc):
    """卷页加载时调。volume_flow 是这一卷固定流程（主线、卷纲）走到哪（off / done / pending / waiting，见 Service.volume_flow_state）；
    pending 时 flow 是流程当前停在哪（还没启动是 None）；流程还没启动时 flow_opening 是要做的第一步（见 Service.volume_opening），
    页面拿它画步骤条、给空对话当开场。"""
    text = plan.read_outline(svc.root, novel_id, volume=volume)
    volume_flow = svc.volume_flow_state(novel_id, volume)
    flow = opening = None
    if volume_flow == "pending":
        # lock=False 同总览：不等正在跑模型的那一步
        flow = flow_summary(svc.pending_flow(novel_id, f"volume:{volume}", lock=False))
        if flow is None:
            opening = svc.volume_opening(novel_id, volume)
    return {
        "text": text,
        **plan.read_volume_console(svc.root, novel_id, volume),
        "preview": plan.core_preview(text),
        "authors": changes.paragraph_authors(svc.root, novel_id, refs.outline_ref(volume), text),
        "volume_flow": volume_flow,
        "flow": flow,
        "flow_opening": opening,
    }


@router.put("/novels/{novel_id}/volumes/{volume}/outline")
def put_outline(novel_id: str, volume: str, body: BodyIn, svc: Svc):
    return _user_write(svc, novel_id, refs.outline_ref(volume), body.body)


@router.put("/novels/{novel_id}/volumes/{volume}/console")
def put_volume_console(novel_id: str, volume: str, body: VolumeConsoleIn, svc: Svc):
    """卷控制台里作者填的格子：想法、基调、涉及的线。"""
    plan.set_volume_console(svc.root, novel_id, volume, body.model_dump(exclude_unset=True))
    return {"ok": True}


# 卷纲的"让 AI 提方向"：提方向 -> 选一个（写一份卷纲草稿）-> 采纳／拒绝。草稿和方向从 /suggestions 现算
_OUTLINE_PLAN = "/novels/{novel_id}/volumes/{volume}/outline"


@router.post(_OUTLINE_PLAN + "/directions")
def propose_outline_directions(novel_id: str, volume: str, svc: Svc):
    """让 AI 给这一卷的卷纲提三个方向，返回 {directions}；卷纲正在问答中 400。可能耗时几十秒。"""
    return svc.plan_volume_directions(novel_id, volume)


@router.post(_OUTLINE_PLAN + "/directions/clear")
def clear_outline_directions(novel_id: str, volume: str, svc: Svc):
    """ "都不要，我自己写"。"""
    svc.clear_volume_directions(novel_id, volume)
    return {"ok": True}


@router.post(_OUTLINE_PLAN + "/propose")
def propose_outline(novel_id: str, volume: str, body: PickIn, svc: Svc):
    """选定一个方向，AI 写一份卷纲草稿存起来（不落卷纲），返回 {proposal}。可能耗时几十秒。"""
    return svc.plan_volume_outline(novel_id, volume, body.index)


@router.post(_OUTLINE_PLAN + "/accept")
def accept_outline(novel_id: str, volume: str, svc: Svc):
    """采纳卷纲草稿：落卷纲、放建议节拍，返回 {change_id, beat_ids}；已经没有草稿 400。"""
    return svc.accept_outline(novel_id, volume)


@router.post(_OUTLINE_PLAN + "/reject")
def reject_outline(novel_id: str, volume: str, svc: Svc):
    svc.reject_outline(novel_id, volume)
    return {"ok": True}


# ---- 故事卡 ----

_CARDS = "/novels/{novel_id}/volumes/{volume}/cards"


@router.get(_CARDS)
def list_cards(novel_id: str, volume: str, svc: Svc):
    return overview.card_items(svc.root, novel_id, volume)


@router.get("/novels/{novel_id}/volumes/{volume}/suggestions")
def list_suggestions(novel_id: str, volume: str, svc: Svc):
    """聊天里的建议项：待采纳的卡、AI 提的方向、写好等采纳的卷纲（形状见 overview.suggestion_feed）。
    卡页的聊天只显示这张卡自己的，由前端过滤。"""
    return overview.suggestion_feed(svc.root, novel_id, volume)


@router.get(_CARDS + "/{card_id}/proposals")
def card_proposals(novel_id: str, volume: str, card_id: str, svc: Svc):
    """这张卡名下模型提的、等作者确认的线记录、资源变化、新线候选各几条，加明细 items。聊天里那一句"等你确认"从条数现算。"""
    return cardplan.pending_proposals(svc.root, novel_id, card_id, volume=volume)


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
        "body_shown": plan.without_section(card["body"], plan.WHY_SECTION),  # 展开页正文：why 有独立小块，不重复
        "authors": changes.paragraph_authors(svc.root, novel_id, refs.card_ref(card_id), card["body"]),
        "target_words": (svc.chapter_task or {}).get("target_words"),
        "pending_lines": cardplan.pending_lines(svc.root, novel_id, card_id, volume=volume),
    }


@router.put(_CARDS + "/{card_id}", dependencies=UserEdit)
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


@router.put(_CARDS + "/{card_id}/console")
def put_card_console(novel_id: str, volume: str, card_id: str, body: CardConsoleIn, svc: Svc):
    """卡控制台里作者填的格子：想法、对应的人物、挂的线、待回答的答案、核心。
    只有亲手改了想法或核心才认可这张卡；回答 AI 的问题、挂人挂线不算（Service.accept_if_edited）。"""
    fields = body.model_dump(exclude_unset=True)
    core = fields.pop("core", None)
    new_body = None
    if core is not None:  # 核心先算好：不合法就在任何改动之前报错
        new_body = plan.with_core(plan.read_card(svc.root, novel_id, card_id, volume=volume)["body"], core)
    plan.set_card_console(svc.root, novel_id, card_id, fields, volume=volume)
    if new_body is not None:
        _user_write(svc, novel_id, refs.card_ref(card_id), new_body)
    svc.accept_if_edited(novel_id, volume, card_id, body.model_dump(exclude_unset=True))
    return {"ok": True}


@router.post(_CARDS + "/{card_id}/merge-check")
def review_card(novel_id: str, volume: str, card_id: str, svc: Svc):
    """并入正文前的检查：{review_on, items, ai_error}（形状见 merge.check_card）。只提示，不拦。"""
    svc.ensure_not_writing(novel_id, volume, card_id)
    return merge.check_card(svc, novel_id, volume, card_id)


@router.post(_CARDS + "/{card_id}/review/seed")
def add_review_seed(novel_id: str, volume: str, card_id: str, body: FoundSeedIn, svc: Svc):
    """审核清单的「记成伏笔」。"""
    plan.read_card(svc.root, novel_id, card_id, volume=volume)
    if body.chapter_id is not None:
        plan.read_card_chapter(svc.root, novel_id, card_id, body.chapter_id, volume=volume)
    seed_id = seeds.add_found(svc.root, novel_id, body.what, body.chapter_id, planted=body.planted)
    return {"ok": True, "seed_id": seed_id}


@router.post(_CARDS + "/{card_id}/review/insert-card")
def insert_review_card(novel_id: str, volume: str, card_id: str, body: InsertCardIn, svc: Svc):
    """审核清单的「补一张故事卡」：建一张插在这张卡前面的建议卡并拆章，返回 {card_id, ref, change_id, title, note, chapters}。
    可能耗时几十秒。"""
    return svc.insert_card_before(novel_id, volume, card_id, title=body.title, story=body.story)


@router.post(_CARDS + "/{card_id}/merge")
def merge_card(novel_id: str, volume: str, card_id: str, svc: Svc):
    """作者看过检查后并入正文（卡状态设成已并入正文）。这是唯一能设成已并入的入口。"""
    svc.ensure_not_writing(novel_id, volume, card_id)
    merge.merge_card(svc, novel_id, volume, card_id)
    return {"ok": True}


@router.post(_CARDS + "/{card_id}/accept")
def accept_card(novel_id: str, volume: str, card_id: str, svc: Svc):
    """采纳：认可这张卡，返回最新的卡。不是结构修改，写章期间也允许。"""
    return overview.card_item(svc.root, novel_id, volume, svc.accept(novel_id, volume, card_id))


@router.post(_CARDS + "/{card_id}/seen")
def mark_seen(novel_id: str, volume: str, card_id: str, svc: Svc, focus: bool = False):
    """作者进了这张卡：把现在所有写完的章记为看过，并记下这张卡进过（不存在的卡 404，不记）。
    focus=true 是进了聚焦页：卡和各章的"✦ AI 刚改"一起清掉。"""
    plan.mark_entered(svc.root, novel_id, card_id, volume=volume)
    if focus:
        plan.clear_ai_touched(svc.root, novel_id, card_id, volume=volume)
    done = plan.read_card_chapters(svc.root, novel_id, card_id, statuses=(plan.DONE,), volume=volume)
    state.set_seen(svc.root, novel_id, card_id, [c["id"] for c in done])
    return {"ok": True}


# ---- 章（流式写章在 api_stream）----


def _chapter_item(svc, novel_id: str, c: dict, chapter_seeds: dict | None = None) -> dict:
    """章列表里的一项：计划字段里的 needs 展开成 [{ref, name}]、lines 解析成线名等（已删的线不列）；待写章没有正文，也就没有作者标记。
    chapter_seeds 是这一章的伏笔 {plant, close}：列章时调用方一次查好整张卡的再分发；不给就现查。"""
    authors = []
    if c["status"] != plan.PLANNED:
        # 传 ref 的整段文本（含标题行）；changes 自己把标题行排除在作者标记之外
        authors = changes.paragraph_authors(
            svc.root, novel_id, refs.chapter_ref(c["id"]), plan.chapter_text(c["title"], c["body"])
        )
    return {
        **c,
        "needs": cardplan.expand_needs(svc.root, novel_id, c["needs"]),
        "lines": lines.resolve_uses(svc.root, novel_id, c["lines"]),
        "seeds": chapter_seeds or seeds.seeds_of_chapter(svc.root, novel_id, c["id"]),
        "authors": authors,
    }


def _structure_writable(novel_id: str, volume: str, card_id: str, svc: Svc) -> None:
    """改章结构（加章、章计划、终点、转折点）的路由共用：这张卡正在写章就拒绝。保护只在 Service.ensure_not_writing 一处。"""
    svc.ensure_not_writing(novel_id, volume, card_id)


Writable = [Depends(_structure_writable)]


@router.post(_CARDS + "/{card_id}/reject", dependencies=Writable)
def reject_card(novel_id: str, volume: str, card_id: str, svc: Svc):
    """拒绝建议卡（只有待采纳的卡能拒绝）。"""
    svc.reject(novel_id, volume, card_id)
    return {"ok": True}


@router.post(_CARDS + "/{card_id}/restore", dependencies=Writable)
def restore_card(novel_id: str, volume: str, card_id: str, svc: Svc):
    """撤销拒绝。"""
    svc.restore_rejected(novel_id, volume, card_id)
    return {"ok": True}


@router.get(_CARDS + "/{card_id}/plan")
def get_plan(novel_id: str, volume: str, card_id: str, svc: Svc):
    """终点、各章计划、转折点和人物状态变化，加程序算出的警告。"""
    return cardplan.read_plan(svc.root, novel_id, card_id, volume=volume)


@router.post(_CARDS + "/{card_id}/plan/generate", dependencies=Writable)
def generate_plan(novel_id: str, volume: str, card_id: str, svc: Svc, body: PlanGenerateIn | None = None):
    """让 AI 给这张卡规划（重新规划）章表，可带作者的意见；有写好或写到一半的章、或正在写章就 400。返回 {chapters, summary}。"""
    return svc.plan_card_chapters(novel_id, volume, card_id, opinion=body.opinion if body else "")


@router.get(_CARDS + "/{card_id}/plan/status")
def get_plan_status(novel_id: str, card_id: str, svc: Svc):
    """这张卡的规划被校验打回、正在重问第几次（前端等待提示轮询）；没有进行中的重问是 {retry: 0}。"""
    return {"retry": svc.plan_retry(novel_id, card_id)}


@router.post(_CARDS + "/{card_id}/directions", dependencies=Writable)
def propose_card_directions(novel_id: str, volume: str, card_id: str, svc: Svc):
    """让 AI 给这张还没有章的卡提三个方向，返回 {directions, beats}（beats 是节拍表为空时顺带建议的节拍，不落库）；已经有章 400。"""
    return svc.plan_card_directions(novel_id, volume, card_id)


@router.post(_CARDS + "/{card_id}/directions/pick", dependencies=Writable)
def pick_card_direction(novel_id: str, volume: str, card_id: str, body: PickIn, svc: Svc):
    """选定一个方向，按它规划章表（结果是待采纳的建议卡），返回 {chapters, summary}。"""
    return svc.plan_card_with_direction(novel_id, volume, card_id, body.index)


@router.post(_CARDS + "/{card_id}/directions/clear", dependencies=Writable)
def clear_card_directions(novel_id: str, volume: str, card_id: str, svc: Svc):
    svc.clear_card_directions(novel_id, volume, card_id)
    return {"ok": True}


@router.put(_CARDS + "/{card_id}/endpoint", dependencies=Writable + UserEdit)
def put_endpoint(novel_id: str, volume: str, card_id: str, body: EndpointIn, svc: Svc):
    plan.set_card_endpoint(svc.root, novel_id, card_id, body.text, volume=volume)
    return {"ok": True}


@router.post(_CARDS + "/{card_id}/annotations/apply", dependencies=Writable)
def apply_annotations(novel_id: str, volume: str, card_id: str, body: AnnotationsIn, svc: Svc):
    """让 AI 按批注改这张卡的章计划；AI 的路径，不认可这张卡。返回 {change_id, summary, touched}。"""
    return svc.apply_annotations(novel_id, volume, card_id, [n.model_dump() for n in body.notes])


@router.post(_CARDS + "/{card_id}/annotations/undo/{change_id}", dependencies=Writable)
def undo_annotations(novel_id: str, volume: str, card_id: str, change_id: str, svc: Svc):
    """撤销一次按批注改；这几处之后被手改过就 400。"""
    svc.undo_plan_change(novel_id, volume, card_id, change_id)
    return {"ok": True}


@router.get(_CARDS + "/{card_id}/chapters")
def list_chapters(novel_id: str, volume: str, card_id: str, svc: Svc):
    """含待写章（status 是 planned/partial/done，前端以它为准；partial 布尔是旧写法）。"""
    rows = plan.read_card_chapters(svc.root, novel_id, card_id, statuses=plan.CHAPTER_STATUSES, volume=volume)
    by_chapter = seeds.seeds_of_card_chapters(svc.root, novel_id, [c["id"] for c in rows])
    return [_chapter_item(svc, novel_id, c, by_chapter[c["id"]]) for c in rows]


@router.post(_CARDS + "/{card_id}/chapters", dependencies=Writable + UserEdit)
def add_chapter(novel_id: str, volume: str, card_id: str, body: PlannedChapterIn, svc: Svc):
    """在卡末尾加一个待写章（只有计划，没有正文）。"""
    return _chapter_item(
        svc, novel_id, plan.add_planned_chapter(svc.root, novel_id, card_id, volume=volume, task=body.task)
    )


@router.put(_CARDS + "/{card_id}/chapters/{chapter_id}/plan", dependencies=Writable + UserEdit)
def put_chapter_plan(novel_id: str, volume: str, card_id: str, chapter_id: str, body: ChapterPlanIn, svc: Svc):
    seeds.update_chapter_plan(
        svc.root, novel_id, card_id, chapter_id, body.model_dump(exclude_unset=True), volume=volume
    )
    return {"ok": True}


@router.get(_CARDS + "/{card_id}/seeds")
def get_card_seeds(novel_id: str, volume: str, card_id: str, svc: Svc):
    """卡纲控制台的"伏笔 N"：全书没收的伏笔（标出计划在这张卡收的）和这张卡计划收的伏笔。"""
    return seeds.card_seeds(svc.root, novel_id, card_id, volume=volume)


@router.get(_CARDS + "/{card_id}/chapters/{chapter_id}/proposals")
def chapter_proposals(novel_id: str, volume: str, card_id: str, chapter_id: str, svc: Svc):
    """这一章写完后模型提的、等作者确认的东西（线记录、新线候选、资源变化），章页下方的"待确认"条用。"""
    return cardplan.chapter_pending_items(svc.root, novel_id, card_id, chapter_id, volume=volume)


@router.post(_CARDS + "/{card_id}/chapters/{chapter_id}/update/retry")
def retry_chapter_update(novel_id: str, volume: str, card_id: str, chapter_id: str, svc: Svc):
    """写完后更新失败的章再试一次（作者点了才做，不自动重试）。返回 {proposed: {records, resources, lines}, error}；
    这一章没有失败的更新、卡正在写章、这一章正在更新都是 400。"""
    return svc.retry_chapter_update(novel_id, volume, card_id, chapter_id)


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


@router.get(_CARDS + "/{card_id}/chapters/{chapter_id}/marks")
def get_chapter_marks(novel_id: str, volume: str, card_id: str, chapter_id: str, svc: Svc):
    """这一章里线的标记：{record_id, line_id, line_name, serial, closes_seed, closes_line, plants, text, start, end, status}；位置只读不改。"""
    chapter = plan.read_card_chapter(svc.root, novel_id, card_id, chapter_id, volume=volume)
    return lines.chapter_marks(svc.root, novel_id, chapter["id"], chapter["body"])


@router.post(_CARDS + "/{card_id}/shifts", dependencies=Writable + UserEdit)
def add_shift(novel_id: str, volume: str, card_id: str, body: ShiftIn, svc: Svc):
    return cardplan.add_shift(svc.root, novel_id, card_id, body.model_dump(exclude_unset=True), volume=volume)


@router.put(_CARDS + "/{card_id}/shifts/{shift_id}", dependencies=Writable + UserEdit)
def put_shift(novel_id: str, volume: str, card_id: str, shift_id: str, body: ShiftIn, svc: Svc):
    cardplan.write_shift(svc.root, novel_id, card_id, shift_id, body.model_dump(exclude_unset=True), volume=volume)
    return {"ok": True}


@router.delete(_CARDS + "/{card_id}/shifts/{shift_id}", dependencies=Writable + UserEdit)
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


@router.delete(_CARDS + "/{card_id}/chapters/{chapter_id}", dependencies=UserEdit)
def delete_chapter(novel_id: str, volume: str, card_id: str, chapter_id: str, svc: Svc):
    """直接删，不记改动、不能撤销；正在写这张卡时 400。"""
    svc.delete_chapter(novel_id, volume, card_id, chapter_id)
    return {"ok": True}


# ---- 能力与规则：整份读写 ----


@router.get("/novels/{novel_id}/abilities")
def get_abilities(novel_id: str, svc: Svc):
    return abilities.get_abilities(svc.root, novel_id)


@router.put("/novels/{novel_id}/abilities")
def put_abilities(novel_id: str, body: dict, svc: Svc):
    """整份校验后存下，返回补好 id 的整份；不合格一个字也不存（400）。"""
    return abilities.put_abilities(svc.root, novel_id, body)


@router.get("/novels/{novel_id}/abilities/proposal")
def get_abilities_proposal(novel_id: str, svc: Svc):
    """聊天里的 AI 提的、等作者确认的修改（没有是 null）。聊天里的建议卡和能力与规则页顶部都从它现算。"""
    return ability_proposal.get(svc.root, novel_id)


@router.post("/novels/{novel_id}/abilities/proposal/accept")
def accept_abilities_proposal(novel_id: str, svc: Svc):
    """采纳：结构经整份校验落库，概述写进那份设定；校验不过 400，提议留着。"""
    return ability_proposal.accept(svc.root, novel_id, svc.categories)


@router.post("/novels/{novel_id}/abilities/proposal/reject")
def reject_abilities_proposal(novel_id: str, svc: Svc):
    ability_proposal.reject(svc.root, novel_id)
    return {"ok": True}


@router.post("/novels/{novel_id}/abilities/undo/{change_id}")
def undo_abilities_change(novel_id: str, change_id: str, svc: Svc):
    """撤销一次采纳里的结构改动（还原整份旧文档）；之后又被改过就 400。概述的撤销走通用的 /undo。"""
    ability_proposal.undo(svc.root, novel_id, change_id)
    return {"ok": True}
