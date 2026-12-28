"""作者说了一句话，AI 回他以前程序先做的：正有事在问他，就先看这句话是不是在答。
结果写成「这一轮要做的事」随这句话带给聊天 AI。没有事在等他，就是平常聊天，什么都不做。
"""

import contextvars
import logging
import re
from functools import partial
from typing import TYPE_CHECKING

from novel_platform import asking, inbox, outline
from novel_platform.chat.page import CARD, VOLUME, WORLD, Page
from novel_platform.errors import InvalidInput
from novel_platform.llm.models import Task
from novel_platform.planning import volume_plan
from novel_platform.planning.tidy_no import tidy_no
from novel_platform.storage import activity, author_notes, changelog, novels
from novel_platform.storage import jobs as job_store

if TYPE_CHECKING:
    from novel_platform.service import Service

_log = logging.getLogger(__name__)
HEAD = "## 这一轮要做的事（以最近一次为准）\n"


def before_reply(service: "Service", novel_id: str, page: Page, text: str, last_reply: str) -> str:
    """返回「这一轮要做的事」，没有就是空串。last_reply 是 AI 上一句话。要在这句话的 turns.during 里调。"""
    try:
        if page.kind == WORLD:
            return _opening(service, novel_id, text, last_reply)
        if page.kind == VOLUME:
            return _volume(service, novel_id, page.id, text, last_reply)
        if page.kind == CARD:
            return _card(service, novel_id, page.id, text, last_reply)
    except InvalidInput as exc:  # 问题刚在别处答了、活刚做完：照平常聊
        _log.info("这句话没转成：%s", exc)
    return ""


# ---- 开书 ----


def _opening(service: "Service", novel_id: str, text: str, last_reply: str) -> str:
    opening = service.opening
    now = opening.look(novel_id)
    if now["fresh"]:
        now = opening.start(novel_id, text)
    elif now["question"] and not now["question"]["paused"]:
        now = opening.said(novel_id, text, last_reply=last_reply)
    elif now["step"]:
        return _mind(service, novel_id, text, last_reply)
    else:  # 没走开书，或都走完了
        return ""
    heard = now["question"]
    if heard is None:
        return ""
    _tidy_heard(service, novel_id, heard["heard"])
    offer = "\n- 他连着两回说随便了：顺便问一句，后面的要不要都由你来定。" if now["hand_over"] else ""
    return asking.brief(heard) + offer


def _mind(service: "Service", novel_id: str, text: str, last_reply: str) -> str:
    """开书没有在等他答（多半正干着活）：这句话要是改主意，当场照新的做；没做成的，不让聊天 AI 说成做了。"""
    try:
        heard = service.opening.changed_mind(novel_id, text, last_reply=last_reply)
    except InvalidInput as exc:
        return f"{HEAD}- 他想改以前定下的，这一回没有改成：{exc} 照实告诉他，不要说已经改了。"
    if heard is None:  # 刚好走完了
        return ""
    _tidy_heard(service, novel_id, heard)
    lines = asking.beside(heard)
    if not (heard["revised"] or heard["unsaid"]):
        lines.append(
            "世界观和主角还没定完，由程序接着做，照常聊就行。他这句话要是想换世界、换点子，程序没听出换成哪一样，"
            "什么都还没换：请他说清楚要换成什么，不要说已经换了，也不要自己动手去改那些设定。"
        )
    return HEAD + "\n".join(f"- {line}" for line in lines)


def _tidy_heard(service: "Service", novel_id: str, heard: dict) -> None:
    """heard 见 asking.said。"""
    for note in heard["notes"]:
        if note["kind"] == author_notes.NO:
            tidy(service, novel_id, note["id"])


# ---- 卷纲那三件事 ----


def _volume(service: "Service", novel_id: str, volume_id: str, text: str, last_reply: str) -> str:
    if volume_plan.look(service, novel_id, volume_id)["question"] is None:
        return ""
    heard = volume_plan.said(service, novel_id, volume_id, text, last_reply)["heard"]
    _tidy_heard(service, novel_id, heard["heard"])
    return asking.brief(heard)


# ---- 故事卡：摆着的草稿，升级、重推一步停下来问的 ----


def _card(service: "Service", novel_id: str, card_id: str, text: str, last_reply: str) -> str:
    job = service.jobs.holder(novel_id, card_id)
    if job and job["state"] == job_store.WAITING:
        return _asked(service, novel_id, job, text, last_reply)
    thinking = job is not None and job["kind"] == outline.KIND
    waiting = [x["title"] for x in inbox.listing(service, novel_id, card_id) if x.get("draft")]
    if not (thinking or waiting):
        return ""
    now = f"正在后台{job['label']}" if thinking else f"摆在他面前、等他定的是「{waiting[0]}」，点卡上的、嘴上说定都算"
    then = "带上他这句话从头想" if thinking else "照他的话重出一份"
    return (
        f"{HEAD}- {now}。他这句话要是说了想怎么改、想换成什么样的，就用 revise_draft {then}，不要只在嘴上答应。\n"
        "- 他只是闲聊、问问题，照常聊，什么都不用动，那张卡还摆着。" + ("" if thinking else _SETTLE)
    )


_SETTLE = (
    "\n- 他明明白白选好了（「就第一条」「按第二种写」「就这样定」），用 settle_draft 替他定下，不用他再去点。"
    "他说「你定」「随便」，你就挑一个定下，说清挑了哪个、为什么。"
    "听不准选的是哪一个、是不是真的定了，先问一句，不要替他定。"
)


def _asked(service: "Service", novel_id: str, job: dict, text: str, last_reply: str) -> str:
    question = job["detail"]["question"]
    if key := picked_in(question, text, last_reply):
        inbox.act(service, novel_id, f"ask:{question['id']}", inbox.Reply(key))
        chosen = next(x["text"] for x in question["options"] if x["key"] == key)
        return f"{HEAD}- {job['label']}停下来问他「{question['title']}」，他选了「{chosen}」，已经替他答上，后台接着往下做了。用一句话接住就行。"
    options = "\n".join(f"  - {x['key']}：{x['text']}{x['effect'] and '，' + x['effect']}" for x in question["options"])
    return (
        f"{HEAD}- {job['label']}停在{question['place']}，在等他定：{question['title']}{question.get('body', '')}\n{options}\n"
        "- 这一问要他自己点，你不能替他答。照他的话正常聊；他像是在答，就请他在下面点一下，有话可以写在里面。"
    )


_FILLER = re.compile(r"^(?:那就|那|就|我选|选|我要|嗯+|哦+)|(?:吧|啊|呀|啦|了|呗|嘛|的)$")
_COUNT = "123456一二三四五六"
_NTH = re.compile(r"第([一二三四五六1-6])[个条项种]?|([1-6])")
_SAYS = {"yes": {"好", "可以", "行", "同意", "要"}, "no": {"不要", "不行", "不用"}}


def picked_in(question: dict, text: str, last_reply: str = "") -> str:
    """整句话就是哪个选项，返回它的 key；带了别的话、在反问都是空串，宁可让他自己点。
    AI 上一句在问别的事时，「要」「好」「第一个」答的多半是那一句，也不算。"""
    said, options = _bare(text), question["options"]
    if not said or re.search(r"[？?]|吗$", text.strip()):
        return ""
    words = next((x["key"] for x in options if said in _SAYS.get(x["key"], ())), "")
    if re.search(r"[？?]", last_reply) and (words or _NTH.fullmatch(said)):
        return ""
    if key := next((x["key"] for x in options if said == _bare(x["text"])), words):
        return key
    nth = _NTH.fullmatch(said)
    at = _COUNT.index(nth[1] or nth[2]) % 6 if nth else len(options)
    return options[at]["key"] if at < len(options) else ""


def _bare(text: str) -> str:
    """去掉标点和语气词。"""
    bare, before = re.sub(r"[\W_]+", "", text), ""
    while bare != before:
        before, bare = bare, _FILLER.sub("", bare) or bare
    return bare


# ---- 作者说的「不要」 ----


def tidy(service: "Service", novel_id: str, note_id: str, *, passage: str = "") -> None:
    """在后台把一条「不要」理成能照做的规则，在对话里说一声记成了什么；passage 是他嫌的那一段。
    找不出是哪一处，就留一条 unclear 给聊天 AI，由它找机会问。不等它；没理成也不要紧，原话已经记下了。"""
    turn = changelog.current()

    def work() -> None:
        try:
            with activity.working(novel_id), changelog.scope(turn):
                model = service.model_for(novel_id, Task.AFTER, "整理不要")
                said_in = {"session_id": turn.session_id, "turn_id": turn.turn_id}
                with novels.session(service.root, novel_id) as s:
                    words = author_notes.words(s, note_id)
                got = tidy_no(service.root, novel_id, note_id, model, passage, **said_in)
            if got and "rule" in got:
                service.chat.tell(novel_id, "rule", {"note_id": note_id, "text": f"我记成：{got['rule']}"})
            elif got:
                service.chat.tell(novel_id, "unclear", {"words": words, "question": got["question"]})
        except Exception:
            _log.warning("「不要」没理成", exc_info=True)

    # 空的上下文：和这一轮回复脱开，他点停止也不停它
    activity.start(novel_id, partial(contextvars.Context().run, work), f"tidy-{note_id}")


def unclear(records: list[dict]) -> str:
    """他嫌过、还没说清是哪一处的：请聊天 AI 问一句。records 是上一句话以后程序放进对话的行；没有就是空串。"""
    rows = [
        f"- 他说过「{x['data']['words']}」，还不清楚嫌的是哪一处。这一轮不急着办别的事，就顺口问一句："
        f"{x['data']['question']}他说清了，用 note_author 再记一次。"
        for x in records
        if x["event"] == "unclear"
    ]
    return "\n".join(rows[-1:])
