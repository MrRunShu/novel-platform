"""作者说了一句话，AI 回他以前程序先做的：正有事在问他，就先看这句话是不是在答；推演正跑着，就转给它。
结果写成「这一轮要做的事」随这句话带给聊天 AI。没有事在等他，就是平常聊天，什么都不做。
"""

import contextvars
import logging
import re
import threading
from typing import TYPE_CHECKING

from novel_platform import asking, deduce, inbox
from novel_platform.chat.page import CARD, VOLUME, WORLD, Page
from novel_platform.errors import InvalidInput
from novel_platform.llm.models import Task
from novel_platform.planning import promote, volume_plan
from novel_platform.planning.tidy_no import tidy_no
from novel_platform.storage import activity, author_notes, changelog
from novel_platform.storage import jobs as job_store

if TYPE_CHECKING:
    from novel_platform.service import Service

_log = logging.getLogger(__name__)
_HEAD = "## 这一轮要做的事（以最近一次为准）\n"


def before_reply(service: "Service", novel_id: str, page: Page, text: str, last_reply: str) -> str:
    """返回「这一轮要做的事」，没有就是空串。last_reply 是 AI 上一句话。要在这句话的 turns.during 里调。"""
    try:
        if page.kind == WORLD:
            return _opening(service, novel_id, text, last_reply)
        if page.kind == VOLUME:
            return _volume(service, novel_id, page.id, text, last_reply)
        if page.kind == CARD:
            return _push(service, novel_id, page.id, text, last_reply)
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
    else:
        return ""
    heard = now["question"]
    if heard is None:
        return ""
    _tidy_heard(service, novel_id, heard)
    offer = "\n- 他连着两回说随便了：顺便问一句，后面的要不要都由你来定。" if now["hand_over"] else ""
    return asking.brief(heard) + offer


def _tidy_heard(service: "Service", novel_id: str, heard: dict) -> None:
    for note in heard["heard"]["notes"]:
        if note["kind"] == author_notes.NO:
            tidy(service, novel_id, note["id"])


# ---- 卷纲那三件事 ----


def _volume(service: "Service", novel_id: str, volume_id: str, text: str, last_reply: str) -> str:
    if volume_plan.look(service, novel_id, volume_id)["question"] is None:
        return ""
    heard = volume_plan.said(service, novel_id, volume_id, text, last_reply)["heard"]
    _tidy_heard(service, novel_id, heard)
    return asking.brief(heard)


# ---- 推演、升级 ----


def _push(service: "Service", novel_id: str, card_id: str, text: str, last_reply: str) -> str:
    job = service.jobs.holder(novel_id, card_id)
    if job is None or job["kind"] not in (deduce.KIND, promote.KIND):
        return ""
    if job["state"] == job_store.RUNNING:
        if job["kind"] == promote.KIND:
            return ""
        deduce.say(service, novel_id, card_id, text)
        return f"{_HEAD}- 剧情正在后台推，他这句话已经转过去了，想下一步时会照着来。用一句话接住就行；他要是在问你什么，就答他。"
    question = job["detail"]["question"]
    if picked := picked_in(question, text, last_reply):
        key, more = picked
        inbox.act(service, novel_id, f"ask:{question['id']}", inbox.Reply(key, text=more, reason=more))
        chosen = next(x["text"] for x in question["options"] if x["key"] == key)
        return f"{_HEAD}- {job['label']}停下来问他「{question['title']}」，他选了「{chosen}」，已经替他答上，后台接着往下做了。用一句话接住就行。"
    options = "\n".join(f"  - {x['key']}：{x['text']}{x['effect'] and '，' + x['effect']}" for x in question["options"])
    told = f"{_HEAD}- {job['label']}停在{question['place']}，在等他定：{question['title']}{question.get('body', '')}\n{options}\n"
    if can_answer_by_words(question):
        return (
            told
            + "- 他这句话要是明说了选哪一条，用 answer_question 替他答上。没明说就别替他选，照他的话正常聊，问题还摆在那里，不用再问一遍。"
        )
    return told + "- 他这句话没有点明选哪个。照他的话正常聊，别替他定；像是在答又说不准，就问一句是选哪个。"


def can_answer_by_words(question: dict) -> bool:
    """能不能由聊天 AI 从他的话里认出选了哪条。要加规矩、开新线、处理漏洞、收进设定的不行，要他自己点或原样说出来。"""
    return question["about"] in ("way", "ending") and not question.get("adds")


_CLAUSE = re.compile(r"[^，,。.！!；;、\s]+")
_FILLER = re.compile(r"^(?:那就|那|就|我选|选|我要|嗯)|(?:吧|啊|呀|啦|了|呗|嘛|的)$")
_COUNT = "123456一二三四五六"
_NTH = re.compile(r"第([一二三四五六1-6])[个条项种]?|([1-6])")
_SAYS = {"yes": {"好", "好的", "可以", "行", "同意", "要"}, "no": {"不要", "不行", "不用"}}


def picked_in(question: dict, text: str, last_reply: str = "") -> tuple[str, str] | None:
    """他这句话里原样点了哪个选项 (key, 附的别的话)；没有、点了不止一个、是在反问都是 None，宁可让他自己点。
    AI 上一句在问别的事时，「要」「好」答的多半是那一句，也不算。"""
    if re.search(r"[？?]|吗$", text.strip()) or re.search(r"[？?]", last_reply):
        return None
    hit = {}
    for clause in _CLAUSE.findall(text):
        if key := _option_of(question["options"], clause):
            hit[key] = clause
    if len(hit) != 1:
        return None
    [(key, clause)] = hit.items()
    return key, text.replace(clause, "", 1).strip("，,。.！!；;、 \n")


def _option_of(options: list[dict], clause: str) -> str:
    bare = _FILLER.sub("", clause)
    for x in options:
        if x["text"] in (clause, bare) or {clause, bare} & _SAYS.get(x["key"], set()):
            return x["key"]
    nth = _NTH.fullmatch(bare)
    at = _COUNT.index(nth[1] or nth[2]) % 6 if nth else len(options)
    return options[at]["key"] if at < len(options) else ""


# ---- 作者说的「不要」 ----


def tidy(service: "Service", novel_id: str, note_id: str, *, passage: str = "", told: str = "") -> None:
    """在后台把一条「不要」理成能照做的规则，在对话里说一声记成了什么；passage 是他嫌的那一段；找不出是哪一处就问他一句，told 是他的回答。
    不等它；没理成也不要紧，原话已经记下了。"""
    turn = changelog.current()

    def work() -> None:
        try:
            with activity.working(novel_id), changelog.scope(turn):
                model = service.model_for(novel_id, Task.AFTER, "整理不要")
                said = {"told": told, "session_id": turn.session_id, "turn_id": turn.turn_id}
                got = tidy_no(service.root, novel_id, note_id, model, passage, **said)
            if got and "rule" in got:
                service.chat.tell(novel_id, "rule", {"note_id": note_id, "text": f"我记成：{got['rule']}"})
            elif got and not told:
                service.chat.tell(novel_id, "ask_no", {"note_id": note_id, "text": got["question"]})
        except Exception:
            _log.warning("「不要」没理成", exc_info=True)

    # 空的上下文：和这一轮回复脱开，他点停止也不停它
    threading.Thread(target=contextvars.Context().run, args=(work,), daemon=True, name=f"tidy-{note_id}").start()
