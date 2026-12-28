"""写出一章的正文：重对停在哪 → 想这章怎么写 → 流式写，隔几秒存成半成品 → 写齐了落笔。

落笔以后章就是写完的，后面查、改、更新断在哪里都不影响它；没做完的由章上的 update_error 标着。
还没写齐时被叫停或出错：已写的存成半成品，还没出首字就原样不动。
"""

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool

from novel_platform import recall
from novel_platform.jobs import Job
from novel_platform.llm.client import ask, load_prompt, stream_text
from novel_platform.llm.models import Task
from novel_platform.llm.usage import block_tag
from novel_platform.planning.chapters import sync_outline
from novel_platform.stopping import Stopped
from novel_platform.storage import (
    authors,
    cardstore,
    changelog,
    chapter_notes,
    chapterstore,
    mdsections,
    novels,
    proposals,
    refs,
)
from novel_platform.userskills.offer import Offer
from novel_platform.writing import recall_ask
from novel_platform.writing.bundle import Material
from novel_platform.writing.check import BLOCK, TARGET_WORDS
from novel_platform.writing.desk import Desk

UNFINISHED = "写完后的检查和更新还没做完。"  # 落笔时先记在章上，都做完才清掉
_ROLE = "chapter_write"
GO_ON = "接着做"  # 停在落笔以后的，待处理里那个按钮
_GO_ON = "这一章你已经写了下面这些。从最后一个字接着往下写，写过的不重复，也不用再写章名。"
_TITLE_BODY_CHARS = 600  # 补章名时只给模型正文的开头：起个章名不需要整章
_TITLE_MAX = 12  # 回复超过这个字数就当没起成（模型多半是在解释，不是在给章名）
_log = logging.getLogger(__name__)


@dataclass
class Order:
    """要写的一章。mode 是实际的写法：new 新写、continue 接着写、rewrite 重写。
    thought、looked、recalled、skills_taken 是停下以前已经想好的，和想的时候查过、搜到、用上的。"""

    mode: str
    chapter: dict
    idea: str = ""
    thought: str = ""
    looked: list[dict] = ()
    recalled: list[dict] = ()
    skills_taken: list[dict] = ()

    @property
    def chapter_id(self) -> str:
        return self.chapter["id"]


@dataclass(frozen=True)
class Pace:
    """隔多少秒存一次盘，看哪个钟。"""

    autosave_every: float
    clock: Callable[[], float]


def write_draft(desk: Desk, order: Order, change: changelog.Change, pace: Pace) -> None:
    """写到落笔为止。写不成抛出：被叫停是 Stopped，别的是出错。change 是包着这一章的那次改动。"""
    draft = _Draft(desk, order)
    try:
        for task in (Task.WRITING, Task.REVIEW, Task.AFTER):  # 不能写完了才发现审核用的那家没连上
            desk.model(task)
        going_on = order.mode == "continue"
        sync_outline(desk.job, desk.service, desk.card_id, order.chapter_id, desk.call, going_on=going_on)
        order.chapter = chapterstore.read_card_chapter(*desk.at, order.chapter_id)  # 那段话可能刚写出来
        draft.material, draft.offer = _think(desk, order)
        _tell_lost(desk, draft.offer.drop_lost())
        thinking = {**_thinking(draft.material), **_used(draft.offer)}
        desk.job.progress("writing", target_words=TARGET_WORDS, **thinking)
        _stream(desk, order, draft, pace)
        title, body = draft.parts()
        title = title or _new_title(desk, order, body)
        draft.land(title, body.strip(), change)
    except Exception:
        if not draft.landed:
            _give_up(desk.job, order, draft, change)
        raise


# ---- 想 ----


def _think(desk: Desk, order: Order) -> tuple[Material, Offer]:
    """动笔前先想一遍，返回带着打算的写章材料，和记着用上了哪几个的 Skill。接着写的、停下以前想过的，不再想第二遍。"""
    work = chapterstore.read_work(*desk.at, order.chapter_id) if order.mode == "continue" else chapterstore.NEW_WORK
    if order.thought:
        given = {"thought": order.thought, "looked": order.looked, "recalled": order.recalled}
    else:
        given = {key: work[key] for key in ("thought", "looked", "recalled")}
    # 停下的这段时间里，他可能挪了卡、删了章
    given["recalled"] = recall.still_before(desk.root, desk.novel_id, order.chapter_id, given["recalled"])
    offer = desk.offer(taken=order.skills_taken if order.thought else work["skills_taken"])
    if not given["thought"]:
        desk.job.progress("thinking")
    material = desk.material(order.chapter_id, so_far=True, idea=order.idea or work["idea"], **given)
    if material.thought:
        return material, offer

    @tool
    def look_up(names: list[str]) -> str:
        """看几样设定现在的全文，和怎么变过来的。names 照抄「相关设定」「其他设定」里的名字，一次可以看几样。"""
        return material.look_up(names)

    @tool
    def look_back(words: list[str], chapter: int | None = None) -> str:
        """去更早的章里搜原文。words 每项写一件想知道的事，用当时正文里会写到的词，一次可以搜几件。
        chapter 是只翻全书第几章，材料里说的章号都能填；不填就前面的章都找。"""
        return material.look_back(words, chapter or 0)

    look_up.handle_validation_error = look_back.handle_validation_error = True
    material.look_back(recall_ask.questions(desk, material))
    model = desk.model(Task.WRITING)
    given = {"block": BLOCK, "tools": [look_up, look_back], "offer": offer}
    material.thought = ask(model, "chapter_think", material.text(), str.strip, **given)
    return material, offer


def _thinking(material: Material) -> dict:
    """想的时候定下的几格，记在活和章上，接着写时要。"""
    return {"thought": material.thought, "looked": material.looked, "recalled": material.recalled}


# ---- 写 ----


class _TitleSplitter:
    """模型输出的第一行是"# 标题"：标题一完整就发 title，其后只发正文；第一行不是标题就全当正文。"""

    def __init__(self) -> None:
        self._head = ""
        self._decided = False
        self._lead = False  # 标题后的空行不算正文，要吃掉

    def _body(self, text: str) -> list[tuple[str, str]]:
        if self._lead:
            text = text.lstrip("\n")
            self._lead = not text
        return [("token", text)] if text else []

    def feed(self, chunk: str) -> list[tuple[str, str]]:
        if self._decided:
            return self._body(chunk)
        self._head += chunk
        head = self._head
        if len(head) < 2 and "# ".startswith(head):
            return []  # 还看不出第一行是不是标题
        if not head.startswith("# "):
            self._decided = True
            return [("token", head)]
        newline = head.find("\n")
        if newline < 0:
            return []
        self._decided, self._lead = True, True
        return [("title", head[2:newline].strip())] + self._body(head[newline + 1 :])

    def flush(self) -> list[tuple[str, str]]:
        """流结束时还没凑出完整第一行：整段输出只有标题，或只有一两个字。"""
        if self._decided or not self._head:
            return []
        self._decided = True
        if self._head.startswith("# "):
            return [("title", self._head[2:].strip())]
        return [("token", self._head)]


_NUMBER = re.compile(r"\s*第\s*[0-9０-９零〇一二两三四五六七八九十百千]+\s*章[ \t\u3000:：·、—-]*")
_TITLE_LINE = re.compile(r"\s*#{1,6}[ \t][^\n]*(\n\s*|$)")
_ONLY_TITLE = re.compile(r"\s*(#[^\n]*)?\s*")  # 到现在只出了标题那一行，还没到正文
_SENTENCE_ENDS = tuple("。！？…”」』")


def _went_on(written: str, reply: str) -> str:
    """接着写到一半的正文 written 写出来的 reply，接在它后面该是什么：说了不用再写章名，还是写了的，那一行去掉。"""
    if not (title := _TITLE_LINE.match(reply)):
        return reply
    rest = reply[title.end() :]
    return f"\n\n{rest}" if rest and written.rstrip().endswith(_SENTENCE_ENDS) else rest


class _Draft:
    """正在写的这一章：模型到目前为止输出的原文，和由它拼出的标题、正文。"""

    def __init__(self, desk: Desk, order: Order) -> None:
        self._desk, self._order = desk, order
        self.raw = ""
        self.landed = False
        self.material: Material | None = None
        self.offer: Offer | None = None
        self._stored = False

    def parts(self) -> tuple[str, str]:
        old = self._order.chapter
        if self._order.mode == "continue":  # 直接接在已写的正文后面。说了不用写章名，还是写了的去掉
            return old["title"], old["body"] + _went_on(old["body"], self.raw)
        title, body = mdsections.parse_chapter_text(self.raw)
        return old["title"] or _no_number(title), body

    def save(self) -> None:
        """自动存盘，停止、出错时补存。"""
        with self._desk.job.saving():
            self._store()

    def _store(self) -> None:
        """把到目前为止写的存成半成品。"""
        if not self._stored:
            self._replace_old()
            self._stored = True
        title, body = self.parts()
        chapterstore.write_chapter_partial(*self._desk.at, title, body, chapter_id=self._order.chapter_id)
        self._mark_ai()  # 停止后再接着写：这些段落得已经是 ai，否则写完时会被当成"没标记的旧内容"算作者的

    def _mark_ai(self) -> None:
        at, ref = (self._desk.root, self._desk.novel_id), refs.chapter_ref(self._order.chapter_id)
        authors.mark(*at, ref, refs.read_ref(*at, ref), "ai")

    def _replace_old(self) -> None:
        """第一次存盘，旧正文从这时起才不算数：没等到首字就停下的话，原章和跟着它的东西都原样不动。"""
        desk, material = self._desk, self.material
        work = {
            "idea": material.idea,
            **_thinking(material),
            **_used(self.offer),
        }
        work |= chapterstore.kept_work(*desk.at, self._order.chapter_id)
        fields = {"update_error": "", "bundle": material.snapshot(), "work": {**chapterstore.NEW_WORK, **work}}
        if self._order.mode == "rewrite":  # 换成新写的正文了，不再是跟不上剧情的那一份
            fields["out_of_date"] = False
        chapterstore.update_chapter(*desk.at, self._order.chapter_id, fields)
        if self._order.mode != "new":  # 旧正文的待确认提议作废，已确认记录的位置也对不上新正文了
            with novels.session(desk.root, desk.novel_id) as s:
                proposals.drop_proposals(s, [self._order.chapter_id], clear_positions=True)
                chapter_notes.drop(s, self._order.chapter_id)

    def land(self, title: str, body: str, change: changelog.Change) -> None:
        """正文齐了：存成写完的章，标上后面的事没做完，活同时换到查这一步。"""
        desk, chapter_id = self._desk, self._order.chapter_id
        used = _used(self.offer)  # 落笔时才带上的（改文字的那几个）也算进去
        with desk.job.saving("checking", chars=len(body), change_id=change.id, **used):
            self._store()  # finish_chapter 只覆盖已有的章；写得太快还没自动存过盘时，先让这一章存在
            chapterstore.update_chapter(*desk.at, chapter_id, {"summary": "", "update_error": UNFINISHED})
            chapterstore.finish_chapter(*desk.at, chapter_id, title, body)
            self._mark_ai()
            if added := _add_people(desk, body):
                change.summary += f"，出场人物加了{'、'.join(added)}"
        self.landed = True


def _stream(desk: Desk, order: Order, draft: _Draft, pace: Pace) -> None:
    user, going_on = draft.material.for_writing(), order.mode == "continue"
    if going_on:
        user = f"{user}\n\n## 接着写\n{_GO_ON}\n\n{order.chapter['body']}"
    splitter, shown = _TitleSplitter(), 0

    def show(pieces: list[tuple[str, str]]) -> None:
        for name, piece in pieces:
            if name == "title":
                desk.job.live(title=draft.parts()[0])
            else:
                desk.job.token(piece)

    def show_more() -> None:
        """接着写的：正文多出来的那一截。"""
        nonlocal shown
        more = _went_on(order.chapter["body"], draft.raw)
        desk.job.token(more[shown:])
        shown = len(more)

    messages = [SystemMessage(load_prompt(_ROLE)), HumanMessage(user)]
    saved_at = pace.clock()
    given = {"tags": [block_tag(BLOCK)], "role": _ROLE, "offer": draft.offer}
    for text in stream_text(desk.model(Task.WRITING), messages, **given):
        draft.raw += text
        if not going_on:
            show(splitter.feed(text))
        elif not _ONLY_TITLE.fullmatch(draft.raw):
            show_more()
        now = pace.clock()
        if now - saved_at >= pace.autosave_every:
            draft.save()
            saved_at = now
    if not going_on:
        show(splitter.flush())


def _used(offer: Offer) -> dict:
    """记在活和章上的两格：给作者看的名字，和接着写时要的。"""
    return {"skills": offer.used, "skills_taken": offer.taken}


def _tell_lost(desk: Desk, lost: list[str]) -> None:
    """想的时候用过、动笔时给不了的 Skill，马上写进要告诉作者的话：等写完再记，中途停了就没了。"""
    if not lost:
        return
    detail = desk.service.jobs.read(desk.novel_id, desk.job.id)["detail"]
    told = f"第 {detail['position']} 章想的时候用过的 Skill {'、'.join(lost)}，写正文时没有带上"
    if told not in detail["notes"]:  # 接着写的，上一回已经说过
        desk.job.progress(notes=[*detail["notes"], told])


def _give_up(job: Job, order: Order, draft: _Draft, change: changelog.Change) -> None:
    """写不下去了（停止、出错）：把已写的存成半成品，把下场记到活上。
    记不上（活已经被收走、书没了）只记日志：不能盖过正在传的那个错误。"""
    try:
        if draft.raw:
            draft.save()
            change.summary += "（中途停止）"
        covered = draft.raw and order.mode == "rewrite"  # 原章被半成品盖住了，要给作者一个回得去的按钮
        job.progress(chars=len(draft.parts()[1]), change_id=change.id if covered else None)
    except Exception:
        _log.warning("补存写到一半的章失败", exc_info=True)


def _add_people(desk: Desk, body: str) -> list[str]:
    """写完后把正文里出现的人物并进这张卡的"对应的人物"，返回新加了谁。失败只记日志：不能让写好的章变成"写章出错"。"""
    try:
        return cardstore.add_people_named_in(*desk.at, body)
    except Exception:
        _log.warning("写章后更新出场人物失败", exc_info=True)
        return []


# ---- 章名 ----


def _no_number(title: str) -> str:
    """去掉 AI 写在章名前面的「第三章」：第几章由软件写，跟着先后变。只写了这几个字的就是没起名。"""
    return _NUMBER.sub("", title, count=1).strip() if _NUMBER.match(title) else title.strip()


def _new_title(desk: Desk, order: Order, body: str) -> str:
    """没有章名、模型也没写时补一个；起不成、被叫停就用“第 N 章”。失败只记日志，不能让写好的章变成“写章出错”。"""
    title = ""
    try:
        if order.mode != "continue":  # 接着写的输出本来就没有标题行
            title = _ask_title(desk.model(Task.WRITING), order.chapter["story"], body)
    except Stopped:
        pass
    except Exception:
        _log.warning("补章名失败", exc_info=True)
    return title or f"第 {order.chapter['position']} 章"


def _ask_title(model: BaseChatModel, story: str, body: str) -> str:
    """回复里只留章名：取第一行，去掉“# ”、引号、书名号、句号；太长的当没起成。"""
    user = f"## 章纲\n{story}\n\n## 正文开头\n{body[:_TITLE_BODY_CHARS]}"

    def parse(reply: str) -> str:
        lines = reply.strip().splitlines()
        title = lines[0].strip().lstrip("#").strip(" \t\"'“”‘’《》「」『』。.") if lines else ""
        title = _no_number(title)
        return title if len(title) <= _TITLE_MAX else ""

    return ask(model, "chapter_title", user, parse, block=BLOCK)
