"""聊天里的另一半工具：让 AI 在后台干活（起草阶段卡、想这一章写什么、写章、改正文、融合）、记下他的要求。

这些活都由专门的调用去做，这里只负责开始。能不能开始、先后对不对由各自的模块管，拒绝的原因原样回给模型。
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from inspect import signature
from typing import TYPE_CHECKING, Literal

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel

from novel_platform import inbox, outline
from novel_platform.asking.quote import original
from novel_platform.chat import spoken, todo
from novel_platform.chat.page import CARD, VOLUME, Page
from novel_platform.errors import InvalidInput, NotFound, NovelPlatformError
from novel_platform.outline import newcomers
from novel_platform.storage import author_notes, cardstore, chapterstore, deduction, drafts, ids, novels, refs, route
from novel_platform.storage.models import Chapter
from novel_platform.storage.timeline import Timeline
from novel_platform.userskills.offer import Offer
from novel_platform.world import library
from novel_platform.writing import ending, reviewing, rework
from novel_platform.writing.write_chapter import skip_update, start_writing

if TYPE_CHECKING:
    from novel_platform.service import Service

# 所有"没做成"的回话都用这个开头：模型一眼认得出失败了、库里没变，不会对作者说成已保存
NOT_DONE = "失败，库里什么都没改："
_STOPPED = f"{NOT_DONE}作者点了停止，这一步没有执行。"
_ONLY_PROPOSE = (
    f"{NOT_DONE}他没有叫你做这件事。想改设定、人物、故事线，用带 idea 的工具提成等他点头的；别的先用话说给他听。"
)
_KINDS = {
    "想要": (author_notes.WANT, author_notes.ON),
    "不要": (author_notes.NO, author_notes.ON),
    "写得不好": (author_notes.NO, author_notes.RAW),
    "以后用": (author_notes.KEEP, author_notes.ON),
}
_THIS_CARD = "这张卡"
_NO_MORE = "不算了"


@dataclass(frozen=True)
class ToolContext:
    """工具要知道的：哪本书、作者在哪一页、他这一句话和引用的一段。"""

    service: "Service"
    novel_id: str
    page: Page
    said: str = ""
    quoted: str = ""
    seen: frozenset[str] | None = None  # 他发话时摆着的几份草稿的 id，None 是不知道、不查
    offer: Offer | None = None  # 这一轮带着的 Skill，None 是不带
    may_act: Callable[[], bool] = lambda: True  # 每个工具执行前问一句：作者点了停止就返回 False
    only_propose: bool = False  # 这一轮不是作者说话引出来的：要改什么只能提成等他点头的，也不能开始干活

    def tool(self, not_done: str, *, looks: bool = False) -> Callable[[Callable], BaseTool]:
        """把一个函数做成工具。函数里直接抛我们自己的错：这里换成一句「没做成」说给模型听，让它自己改，整轮聊天不断。
        not_done 是没做成时怎么说，里面可以有参数名，如「读不了 {ref}」。作者点了停止以后什么都不做。
        looks：只看、只问，不动书。"""

        def make(func: Callable) -> BaseTool:
            can_propose = "idea" in signature(func).parameters

            @wraps(func)  # 保住签名：langchain 靠它写参数表、认出要注入的参数
            def run(*args, **kwargs):
                if not self.may_act():
                    return _STOPPED, []
                if self.only_propose and not looks:
                    if not can_propose:
                        return _ONLY_PROPOSE, []
                    kwargs["idea"] = True
                try:
                    return func(*args, **kwargs)
                except NovelPlatformError as exc:
                    return _failed(not_done.format(**kwargs), exc)

            return tool(response_format="content_and_artifact")(run)

        return make

    def card(self, ref: str) -> str:
        """ref 说的故事卡的 id；空着就是他现在看的这张。"""
        if ref:
            parsed = refs.parse_ref(ref)
            if parsed.kind != "card":
                raise InvalidInput(f"card 要填故事卡的 ref（card:…）：{ref!r}")
            card_id = parsed.parts[0]
        elif self.page.kind == CARD:
            card_id = self.page.id
        else:
            raise InvalidInput("他现在不在故事卡页，要写明是哪张故事卡（card:…）")
        cardstore.read_card(self.service.root, self.novel_id, card_id)
        return card_id

    def volume(self, ref: str) -> str:
        """ref 说的卷的 id；空着就是他现在看的这一卷。"""
        if ref:
            parsed = refs.parse_ref(ref)
            if parsed.kind != refs.VOLUME:
                raise InvalidInput(f"volume 要填卷的 ref（volume:…）：{ref!r}")
            return parsed.parts[0]
        if self.page.kind == VOLUME:
            return self.page.id
        raise InvalidInput("他现在不在卷纲页，要写明是哪一卷（volume:…）")


class Choice(BaseModel):
    n: int  # 第几条、第几种，从 1 数
    text: str = ""  # 他要改这一条才填：改好以后完整的一句


class Remark(BaseModel):
    chapter: str  # 哪一章（chapter:…）
    sentence: str = ""  # 照抄那一段里的一句；说的是整章就不填
    opinion: str  # 他要怎么改


def event(name: str, /, **data) -> dict:  # name 仅限位置参数：事件数据里自己有 name 字段
    return {"event": name, "data": data}


def _failed(what: str, exc: Exception) -> tuple[str, list]:
    """没做成的回话。重试提示只给模型：作者在界面上看不到 id，存储层的文案因此不能带它。"""
    if isinstance(exc, ids.BadId):
        reason = f"{exc}：id 应是 {ids.ID_LEN} 位小写字母和数字；请原样复制上下文里括号内的 ref 重试"
    elif isinstance(exc, NotFound):
        reason = f"{exc}（格式对，但库里没有这个对象；请原样复制上下文里括号内的 ref 重试）"
    else:
        reason = str(exc)
    return f"{NOT_DONE}{what}：{reason}", []


def started(job: dict) -> tuple[str, list]:
    shown = {"job_id": job["id"], "kind": job["kind"], "label": job["label"]}
    return f"已经开始在后台{job['label']}，还没做完。", [event("started", **shown)]


def work_tools(ctx: ToolContext) -> list[BaseTool]:
    service, novel_id = ctx.service, ctx.novel_id

    def drafting(card_id: str, also: str, start: Callable[[str], dict]) -> tuple[str, list]:
        """开始起草。他这句话由程序原样带上，不靠模型转述；原来摆着的那份就算他没有填。"""
        waiting = [x for x in inbox.listing(service, novel_id, card_id) if x.get("draft")]
        quoted = ctx.quoted and f"（他说的是这一段：「{ctx.quoted}」）"
        text, events = started(start("\n".join(filter(None, [also.strip(), ctx.said.strip(), quoted]))))
        gone = [event("asked", title=x["title"], answer="没有填") for x in waiting]
        return f"{text}他这句话已经带上了。做好以后卡自己会摆出来，你说一句开始了就行。", [*gone, *events]

    def waiting_draft(card_id: str) -> dict | None:
        return next((x for x in inbox.listing(service, novel_id, card_id) if x.get("draft")), None)

    def check_seen(item: dict) -> None:
        """他说的「第一条」是他看着的那一份里的：发话以后换过的，不照新的定。"""
        if ctx.seen is not None and item["draft"]["id"] not in ctx.seen:
            raise InvalidInput("他说这句话以后，摆着的已经换成新的一份了，他还没看过。请他看一眼新的再定")

    @ctx.tool("没开始起草")
    def plan_stage(also: str = "", card: str = ""):
        """起草下一张阶段卡：这一段主角的处境、要办成什么、节奏、转折点。故事卡刚建好，或上一个阶段写完了时用；做好给他看，他点头才算。
        他这句话会自己带上；also：他前几句里说过、这次也要照着的，照抄，没有就不填。card 是哪张故事卡，不填就是他现在看的这张。"""
        card_id = ctx.card(card)
        return drafting(card_id, also, lambda wish: newcomers.first_stage(service, novel_id, card_id, wish))

    @ctx.tool("没开始想")
    def plan_chapter(own: str = "", also: str = "", card: str = ""):
        """定下一章写什么。阶段卡定了、前面的章都写完了时用。
        own：他说了这一章写什么（「下一章写……」），照抄他说内容的那几句，连着的一段，不改字、不添字；程序补成一段给他看，他点头才写。
        他没说写什么、要你出主意的，own 不填，给他三条建议挑。also、card 同 plan_stage。"""
        card_id = ctx.card(card)
        if own.strip():
            if not (words := original(own, ctx.said)):
                raise InvalidInput("own 要从他这句话里照抄，连着的一段")
            return drafting(card_id, also, lambda _: outline.begin(service, novel_id, card_id, {"own": words})["job"])
        return drafting(card_id, also, lambda wish: outline.draft(service, novel_id, card_id, drafts.CHAPTER, wish))

    @ctx.tool("没重来")
    def revise_draft(also: str = "", keep: list[Choice] | None = None, card: str = ""):
        """摆在他面前的阶段卡、这一章的建议、转折点、开写前给他看的那段话，他说了想怎么改、想换成什么样的，照他的话重出一份；正在想的也能带上他这句话从头想。
        他只是问问题、闲聊，不要用。keep：他说要留着的几条（「第一条留着，另外两条换掉」），只有这一章的建议能留，没说就不填。
        also、card 同 plan_stage。"""
        card_id, kept = ctx.card(card), [_choice(x) for x in keep or []]
        if kept and (item := waiting_draft(card_id)):
            check_seen(item)
        return drafting(card_id, also, lambda wish: outline.redo(service, novel_id, card_id, wish, kept))

    @ctx.tool("没定下")
    def settle_draft(
        words: str,
        changed: Literal["没有", "都填了", "填不进去"],
        picked: list[Choice] | None = None,
        own: str = "",
        cells: dict[str, str] | None = None,
        turn: bool = False,
        finish: bool = False,
        ends_stage: bool | None = None,
        card: str = "",
    ):
        """摆在他面前的阶段卡、这一章的建议、转折点、开写前给他看的那段话，他明明白白选好了（「就第一条」「按第二种写」「就这样写」），照他说的替他定下。
        挑好建议、选好转折点以后，程序补成一段「这一章写什么」给他看；定下那段话才开写。选了哪个说得不清楚、还在商量、只是夸一句的，先问他，不要用；还想改的用 revise_draft。
        words：他这句话里拍板的那几个字，照抄。
        changed：他定的同时还说要改哪里（「就第一条，不过船家换成他师父」）——没有；都填了（改进了 picked 的 text 或 cells）；填不进去。
        picked：挑了第几条、第几种，照他说的先后，他要改的把 text 写成改好以后完整的一句；阶段卡不填。
        own：他自己另说的一种写法，照抄，不拿它写改动。
        那段话：picked 只用来改字，写第几句和改好以后完整的一句；cells 能改 weight 哪里细写、stop 停在哪、goal 阶段目标，
        AI 起的新名字写 {原来的名字: 新名字}，不要就写空的；他说先只写第一份，写 {"only_first": "是"}。
        cells：他要改的格子。阶段卡：name 名字、situation 处境、goal 阶段目标、pace 节奏、ending 结尾、turn 转折点；
        上一个阶段的 last_after 写完时、last_ending 结尾、last_outcome 目标。这一章：goal 阶段目标。转折点：what 出了什么事。
        turn：这一章他要写转折点。finish：他不再往下写，这张故事卡到此结束，只有阶段卡能用。
        ends_stage：他说了写完这一章、这个阶段就完了填 true，说了还没完填 false，没说不填。card 同 plan_stage。"""
        spoken.check(words, ctx.said, spoken.SETTLED, "定下")
        chosen, cells = [_choice(x) for x in picked or []], cells or {}
        filled = bool(cells) or any("text" in x for x in chosen)
        if changed == "填不进去":
            raise InvalidInput(
                "他说要改的填不进去，先不定。跟他说清哪一处改不了，问他是照原样定，还是用 revise_draft 重出一份"
            )
        if (changed == "都填了") != filled:
            raise InvalidInput("他要改的没有填进 picked 的 text 或 cells，或填了却说没有改。改好 changed 和要改的再来")
        if (item := waiting_draft(ctx.card(card))) is None:
            raise InvalidInput("现在没有摆着要他定的")
        check_seen(item)
        given = {"picked": chosen, "own": own, "cells": cells, "turn": turn, "finish": finish, "ends_stage": ends_stage}
        body = outline.answer(item["draft"], **given)
        done = inbox.act(service, novel_id, item["id"], inbox.Reply("yes", body=body))
        told, events = started(done["job"]) if done.get("job") else ("", [])
        if done.get("chapter_id") and _ends_stage(done["chapter_id"]):
            told += "写完这一章，这个阶段就完了，跟他说一声。"
        return f"替他定下了。{told}", events

    def _ends_stage(chapter_id: str) -> bool:
        with novels.session(service.root, novel_id) as s:
            return s.get_one(Chapter, chapter_id).ends_stage

    @ctx.tool("没结束")
    def end_stage(words: str, card: str = ""):
        """他说这一段、这个阶段就写到这里了，用它结束现在这个阶段，接着就能定下一张阶段卡；写好的几章会在后台审一遍。
        整张故事卡都不写了，用 plan_stage 起一张，再用 settle_draft 的 finish。他只是说一章写完了的，不要用。words、card 同 settle_draft。"""
        spoken.check(words, ctx.said, spoken.ENDED, "结束这个阶段")
        with novels.session(service.root, novel_id) as s:
            stages = route.look(s, ctx.card(card)).stages
        if not stages:
            raise InvalidInput("还没有定过阶段卡，没有可以结束的")
        done = ending.end_stage(service, novel_id, stages[-1]["id"])
        told, events = started(done["job"]) if done["job"] else ("", [])
        return f"「{stages[-1]['name'] or '这个阶段'}」写到这里结束了，这一次能撤。{told}", events

    @ctx.tool("没去掉")
    def skip_record(words: str, card: str = ""):
        """写完的一章变化没记上，挡着不能往下定，他明明白白说不记了、直接往下时用。先跟他说清：后面的章会不知道那一章变了什么。
        他只是问怎么回事、想再试一次的，不要用，请他在待处理里点「重试」或「从中断处继续」。words：他这句话里拍板的那几个字，照抄。card 同 plan_stage。"""
        spoken.check(words, ctx.said, spoken.SKIPPED, "不记了")
        card_id = ctx.card(card)
        with novels.session(service.root, novel_id) as s:
            order = Timeline(s)
            chapter_id = order.unrecorded(card_id)
            no = order.number(chapter_id)
        if not chapter_id:
            raise InvalidInput("没有哪一章的变化没记上")
        skip_update(service, novel_id, card_id, chapter_id)
        return f"第 {no} 章的变化照他说的不记了，可以接着往下定。这一次能撤。", []

    @ctx.tool("没开始写")
    def write_chapter(chapter: str = "", wish: str = "", rest: bool = False, card: str = ""):
        """写一章正文。chapter 是哪一章（chapter:…），不填就是下一章；已经写好的会整章重写，没写完的接着写。
        wish 照抄他对这一章的要求。rest：他要把剩下的章都写完才填 true。"""
        card_id = ctx.card(card)
        item = {"mode": "new", "chapter_id": None, "idea": wish}
        if chapter:
            chapter_id = refs.parse_ref(chapter).parts[0]
            status = chapterstore.read_card_chapter(service.root, novel_id, card_id, chapter_id)["status"]
            item |= {"mode": _WRITE_MODES[status], "chapter_id": chapter_id}
        return started(start_writing(service, novel_id, card_id, [item], rest=rest))

    @ctx.tool("没开始改")
    def revise_text(remarks: list[Remark], card: str = ""):
        """他嫌写好的正文哪里不好、要重写几段时用；只改点到的那几段，改好先给他看改前改后，他点头才换。
        remarks 每处一条；嫌的是整章的，不指明哪一句。只改几个字、换个名字，直接用 edit_content。"""
        notes = [
            rework.note_on(service.root, novel_id, refs.parse_ref(x.chapter).parts[0], x.sentence, x.opinion)
            if x.sentence
            else {"chapter_id": refs.parse_ref(x.chapter).parts[0], "index": None, "before": "", "text": x.opinion}
            for x in remarks
        ]
        return started(rework.start(service, novel_id, ctx.card(card), notes))

    @ctx.tool("没开始审")
    def review_now(card: str = ""):
        """他说审一下、回头看看写得怎么样时用：在后台把还没审过的几章连起来审一遍（都审过了就再审最后那个阶段），小毛病直接改，
        要动剧情的列出来等他定，不耽误接着写。写完一个阶段会自己审，不用催。card 同 plan_stage。"""
        return started(reviewing.start_asked(service, novel_id, ctx.card(card)))

    @ctx.tool("没开始融合")
    def blend_world(main: str, others: list[str] | None = None, wish: str = ""):
        """用现成的世界模板融合出一个世界：main 打底，others 是掺进来的几份，都写模板的名字；wish 照抄他想要的样子。
        只出方案给他看，他点头才写进书。others 和 wish 至少有一样。开始写正文以后不能用。"""
        main_id, *aids = (_template(name) for name in (main, *(others or [])))
        return started(service.blending.propose(novel_id, main_id, aids, wish)["job"])

    def _template(name: str) -> str:
        shelf = library.templates(service.root)
        found = next((t.id for t in shelf if name.strip() in (t.name, *t.aliases)), None)
        if found is None:
            raise InvalidInput(f"没有叫「{name}」的模板；现在有：{'、'.join(t.name for t in shelf)}")
        return found

    @ctx.tool("没记下")
    def note_author(kind: Literal[(*_KINDS, _THIS_CARD, _NO_MORE)], words: str):
        """记下他对这本书的要求，以后写的时候都会照着。kind：想要（这本书一定要有的）、不要（这本书不要的）、
        写得不好（嫌已经写出来的哪里不好；他后来说清了嫌的是哪一处，再记一次）、以后用（先留着的想法）、
        这张卡（只管他现在看的这张故事卡，往后每一章都要照着的）。words 照抄他的原话。
        不算了：他对这张故事卡的要求里有一条不要了，words 照抄材料里的那一条。"""
        if kind == _NO_MORE:
            with novels.session(service.root, novel_id) as s:
                deduction.drop_wish(s, ctx.card(""), words)
            return "去掉了，以后不照着这一条了。", []
        if not (said := original(words, ctx.said)):
            raise InvalidInput("words 要从他这句话里照抄")
        if kind == _THIS_CARD:
            with novels.session(service.root, novel_id) as s:
                deduction.add_wish(s, ctx.card(""), said)
            return "记下了，写这张故事卡时都会照着。", []
        note_kind, state = _KINDS[kind]
        scope = refs.card_ref(ctx.page.id) if kind == "以后用" and ctx.page.kind == CARD else "book"
        with novels.session(service.root, novel_id) as s:
            note_id = author_notes.add(s, note_kind, said, scope=scope, state=state).id
        if note_kind == author_notes.NO:
            todo.tidy(service, novel_id, note_id, passage=ctx.quoted)
        return "记下了。", []

    return [
        plan_stage,
        plan_chapter,
        revise_draft,
        settle_draft,
        end_stage,
        skip_record,
        write_chapter,
        revise_text,
        review_now,
        blend_world,
        note_author,
    ]


def _choice(x: Choice) -> dict:
    return x.model_dump(exclude_defaults=True) | {"n": x.n}


_WRITE_MODES = {chapterstore.PLANNED: "new", chapterstore.PARTIAL: "continue", chapterstore.DONE: "rewrite"}
