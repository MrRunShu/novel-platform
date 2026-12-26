"""聊天里的另一半工具：让 AI 在后台干活（推演、改走向、分章、写章、融合）、把他说的话转给推演、记下他的要求。

这些活都由专门的调用去做，这里只负责开始。能不能开始、先后对不对由各自的模块管，拒绝的原因原样回给模型。
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import wraps
from typing import TYPE_CHECKING, Literal

from langchain_core.tools import BaseTool, tool
from pydantic import BaseModel

from novel_platform import deduce, inbox
from novel_platform.asking.quote import original
from novel_platform.chat import todo
from novel_platform.chat.page import CARD, VOLUME, Page
from novel_platform.errors import InvalidInput, NotFound, NovelPlatformError
from novel_platform.planning import chapters
from novel_platform.storage import author_notes, cardstore, chapterstore, deduction, ids, novels, refs
from novel_platform.world import library
from novel_platform.writing import rework
from novel_platform.writing.write_chapter import start_writing

if TYPE_CHECKING:
    from novel_platform.service import Service

# 所有"没做成"的回话都用这个开头：模型一眼认得出失败了、库里没变，不会对作者说成已保存
NOT_DONE = "失败，库里什么都没改："
_STOPPED = f"{NOT_DONE}作者点了停止，这一步没有执行。"
_KINDS = {
    "想要": (author_notes.WANT, author_notes.ON),
    "不要": (author_notes.NO, author_notes.ON),
    "写得不好": (author_notes.NO, author_notes.RAW),
    "以后用": (author_notes.KEEP, author_notes.ON),
}
_NO_MORE = "不算了"


@dataclass(frozen=True)
class ToolContext:
    """工具要知道的：哪本书、作者在哪一页、他这一句话和引用的一段。"""

    service: "Service"
    novel_id: str
    page: Page
    said: str = ""
    quoted: str = ""
    may_act: Callable[[], bool] = lambda: True  # 每个工具执行前问一句：作者点了停止就返回 False

    def tool(self, not_done: str) -> Callable[[Callable], BaseTool]:
        """把一个函数做成工具。函数里直接抛我们自己的错：这里换成一句「没做成」说给模型听，让它自己改，整轮聊天不断。
        not_done 是没做成时怎么说，里面可以有参数名，如「读不了 {ref}」。作者点了停止以后什么都不做。"""

        def make(func: Callable) -> BaseTool:
            @wraps(func)  # 保住签名：langchain 靠它写参数表、认出要注入的参数
            def run(*args, **kwargs):
                if not self.may_act():
                    return _STOPPED, []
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


class Remark(BaseModel):
    chapter: str  # 哪一章（chapter:…）
    sentence: str  # 照抄那一段里的一句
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

    @ctx.tool("没开始推演")
    def start_push(
        card: str = "",
        opening: str = "",
        ending: str = "",
        pace: Literal["", "轻松", "紧张"] = "",
        steps: int = 0,
        stop_at: str = "",
        auto: bool = False,
    ):
        """开始推演一张故事卡的剧情，或接着没推完的往下推。要先定好 opening（开头主角的处境）、ending（推到哪算完）、pace（节奏）：
        卡上已经有的不填，他要换掉才填，会先请他点头；缺的你先替他想好，合成一句话问他行不行。steps 推几步就停，0 是推到终点。
        stop_at：他说了这一次推哪些事、推到哪件事为止，照抄他那段话；ending 是整张卡讲到哪算完，两样别混。auto：他说了这次推演中途不用问他才填 true；推完都会停下来。card 不填就是他现在看的这张。"""
        far = {"steps": steps or None, "stop_at": stop_at}
        mode = "auto" if auto else "ask"
        reply = inbox.Reply("yes", opening=opening, endpoint=ending, pace=pace, mode=mode, **far)
        card_id = ctx.card(card)
        if shown := inbox.swap_card(service, novel_id, card_id, reply):
            return f"{shown['body']}。给他看了，等他点头，还没开始。", [event("confirm", card=shown)]
        return started(inbox.push(service, novel_id, card_id, reply)["job"])

    @ctx.tool("没给出确认卡")
    def write_to_end(card: str = ""):
        """他要把一张故事卡剩下的全交给你、一路写到写完时用（推演、分章、写正文接着做）；只说推演、只说写某几章的不算。
        先给他一张确认卡，他点了才开始。"""
        shown = inbox.relay_card(service, novel_id, ctx.card(card))
        if shown is None:
            raise InvalidInput("这张故事卡现在接不下去：已经写完，或有别的事在等他、正在做")
        return "确认卡已经给他看了，等他自己点，还没开始。", [event("confirm", card=shown)]

    @ctx.tool("没改成")
    def reroute(step: str, choice: str = "", event: str = "", why: str = "", rejoin: str = "", card: str = ""):
        """改推好的剧情。step 是哪一步（step:…），填 stage:… 是把那个阶段整个重推。choice：这一步改成这样选；event：在这一步后面加一件事；都不填就从这一步起重想。
        why 写他的理由。rejoin：改到哪一步接回去（step:…），不填就一直重推到终点。"""
        if step.startswith("stage:"):
            return started(deduce.repush_stage(service, novel_id, ids.id_of(step), mode="ask"))
        card_id, rejoin_id = ctx.card(card), ids.id_of(rejoin) if rejoin else ""
        written = deduce.preview(service.root, novel_id, card_id, ids.id_of(step), rejoin_id)["chapters"]
        job = deduce.reroute(
            service,
            novel_id,
            card_id,
            ids.id_of(step),
            mode="ask",
            choice=choice,
            event=event,
            why=why,
            rejoin_id=rejoin_id,
        )
        text, events = started(job)
        if written:
            text += f"告诉他：第 {'、'.join(map(str, written))} 章已经写了，改完会对不上。"
        return text, events

    @ctx.tool("没转成")
    def tell_push(words: str, key: str = ""):
        """把他说的话转给这张故事卡的推演，正推着、停下来问他、停了都行。他说到剧情该怎么走：words 照抄他那几个字，key 不填，接着推时会照着来；闲聊不转。
        停下来问他，他这句话已经说明选哪条：key 填那个选项的，words 照抄他说选它的那几个字；
        问的是写到什么算完、他用自己的话说的，key 填 own。"""
        card_id = ctx.card("")
        job = service.jobs.holder(novel_id, card_id)
        if not original(words, ctx.said):
            raise InvalidInput("他没有说过这句话，words 要照抄")
        question = (job and job["detail"].get("question")) or {"about": "", "options": []}
        own = key == "own" and question["about"] == "ending"
        if not own and key not in [x["key"] for x in question["options"]]:  # 没说选哪个，就是在提要求
            deduce.say(service, novel_id, card_id, words)
            still = "那一问没有替他选，还等着他。" if question["options"] else ""
            return f"记在这张故事卡上了，接着推、重推、写正文都照着。{still}", []
        if not todo.can_answer_by_words(question):
            raise InvalidInput("这一问要他自己点，不能替他定")
        reply = inbox.Reply(key, text=words) if own else inbox.Reply(key, reason=ctx.said)
        inbox.act(service, novel_id, f"ask:{question['id']}", reply)
        return "已经替他答上，后台接着往下做了。", []

    @ctx.tool("没开始分章")
    def split_chapters(opinion: str = "", card: str = ""):
        """把一张故事卡推好的剧情分成章，每章写一段要写什么；重新分也用它。写好的章、他改过的章不动。
        opinion 照抄他对怎么分的意见，没说就不填。已经有没写的章时，分好先给他看，他点头才换。"""
        return started(chapters.start(service, novel_id, ctx.card(card), opinion))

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
        remarks 每处一条。只改几个字、换个名字，直接用 edit_content。"""
        notes = [
            rework.note_on(service.root, novel_id, refs.parse_ref(x.chapter).parts[0], x.sentence, x.opinion)
            for x in remarks
        ]
        return started(rework.start(service, novel_id, ctx.card(card), notes))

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
    def note_author(kind: Literal[(*_KINDS, _NO_MORE)], words: str):
        """记下他对这本书的要求，以后写的时候都会照着。kind：想要（这本书一定要有的）、不要（这本书不要的）、
        写得不好（嫌已经写出来的哪里不好；他后来说清了嫌的是哪一处，再记一次）、以后用（先留着的想法）。words 照抄他的原话。
        不算了：他对这张故事卡的要求里有一条不要了，words 照抄材料里的那一条。"""
        if kind == _NO_MORE:
            with novels.session(service.root, novel_id) as s:
                deduction.drop_wish(s, ctx.card(""), words)
            return "去掉了，以后不照着这一条了。", []
        if not (said := original(words, ctx.said)):
            raise InvalidInput("words 要从他这句话里照抄")
        note_kind, state = _KINDS[kind]
        scope = refs.card_ref(ctx.page.id) if kind == "以后用" and ctx.page.kind == CARD else "book"
        with novels.session(service.root, novel_id) as s:
            note_id = author_notes.add(s, note_kind, said, scope=scope, state=state).id
        if note_kind == author_notes.NO:
            todo.tidy(service, novel_id, note_id, passage=ctx.quoted)
        return "记下了。", []

    return [
        start_push,
        write_to_end,
        reroute,
        tell_push,
        split_chapters,
        write_chapter,
        revise_text,
        blend_world,
        note_author,
    ]


_WRITE_MODES = {chapterstore.PLANNED: "new", chapterstore.PARTIAL: "continue", chapterstore.DONE: "rewrite"}
