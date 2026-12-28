"""表单在库里的一生：开、收下作者的话、给候选、停、接着。规矩在 ledger。

收 Session 的函数和调用方的改动在同一个事务里；said 中间要等模型，不能一直占着写锁，所以自己开事务。
"""

import secrets
from dataclasses import dataclass
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from novel_platform.asking import ledger
from novel_platform.asking.ledger import Heard, Move, Part
from novel_platform.asking.read import read, whole_sentence
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import author_notes, ids, novels
from novel_platform.storage.files import stamp
from novel_platform.storage.models import AuthorNote, Form, FormSlot


@dataclass(frozen=True)
class Option:
    text: str
    effect: str = ""  # 选了会怎样
    id: str = ""  # 开表单的人自己要认的 id，会原样出现在格子的 choice 里


@dataclass(frozen=True)
class Slot:
    """要问的一格。给了 options 就直接让作者选，没给就先开放地问。

    how：ask 照常问 / key 关键的格，mode 是 key 时也问 / quiet 从不问，直接用候选 / once 只问一次，不追问、不自动填。
    again 是第二次问用的另一种问法；从不问和只问一次的不用写。
    """

    key: str
    title: str
    again: str = ""
    options: tuple[Option, ...] = ()  # 推荐的排前面
    how: str = ledger.ASK


def open_form(s: Session, name: str, about: str, slots: list[Slot], *, scope: str = "book", mode: str = "ask") -> dict:
    """开一张表单，按 slots 的先后问。name 由开的人起，同一 scope 里不能有两张同名的没问完。"""
    _check(slots, mode)
    if s.scalar(select(Form.id).where(Form.name == name, Form.scope == scope, Form.state != "done")):
        raise InvalidInput("这件事已经在问了，还没问完")
    form = Form(id=ids.new_id(s), name=name, scope=scope, about=about, mode=mode, state="asking", created=stamp())
    for position, slot in enumerate(slots, 1):
        row = FormSlot(
            key=slot.key, position=position, title=slot.title, again=slot.again, how=slot.how, candidates=[], halves=[]
        )
        row.candidates = _candidates(row, slot.options, ready=True)
        form.slots.append(row)
    s.add(form)
    s.flush()  # 各列的默认值这时才填上
    return _advance(s, form)


def _check(slots: list[Slot], mode: str) -> None:
    if not slots or len({x.key for x in slots}) < len(slots):
        raise InvalidInput("表单至少要有一格，格子的 key 不能重复")
    _check_mode(mode)
    if any(x.how not in ledger.HOWS for x in slots):
        raise InvalidInput("没有这种问法")
    if bad := [x.key for x in slots if x.how in (ledger.ASK, ledger.KEY) and x.again in ("", x.title)]:
        raise InvalidInput(f"这几格缺第二种问法，或和第一种一样：{'、'.join(bad)}")


def _check_mode(mode: str) -> None:
    if mode not in ledger.MODES:
        raise InvalidInput("没有这种问法")


def _candidates(row: FormSlot, options, *, ready: bool = False) -> list[dict]:
    return ledger.new_candidates(row, [(o.text, o.effect, o.id) for o in options], ready=ready)


def said(
    root: Path,
    novel_id: str,
    form_id: str,
    text: str,
    model: BaseChatModel,
    *,
    last_reply: str = "",
    earlier: list[str] = (),
) -> dict:
    """作者打了一句话。last_reply 是 AI 上一句，帮模型看懂他在接什么；model 取 Task.CHAT 的。读不懂也不报错：整句留着，问题还摆着。"""
    text = text.strip()
    if not text:
        raise InvalidInput("还没有写内容")
    with novels.session(root, novel_id) as s:
        form = _running(s, form_id)
        ask_id = _ask_id(form)
        before = [slot for i in earlier for slot in _get(s, i).slots]
        told = author_notes.unsayable(s)
    parts = read(form, text, model, last_reply, before, told)
    revised = [p for p in parts or [] if p.sure and p.slot in {x.key for x in before}]
    with novels.session(root, novel_id) as s:
        form = _running(s, form_id)
        if parts is None:
            heard = Heard()
            heard.keep(text, author_notes.UNSORTED)
        else:
            heard = ledger.apply(form, text, [p for p in parts if p not in revised], quoted=[p.words for p in revised])
            heard.answered |= bool(revised)
        # 等模型的时候他在别处答过，问题已经换了：新问题他还没看，不算问过一次
        moved_on = _ask_id(form) != ask_id
        stay = "wait" if parts is None or moved_on else ledger.instead_of_asking(form, heard)
        turn = _advance(s, form, heard, stay)
        turn["heard"]["revised"] = _revised(revised, before)
        return turn


def _revised(parts: list[Part], slots: list[FormSlot]) -> list[dict]:
    titles, shown = {x.key: x.title for x in slots}, {"kind", "slot", "value", "words", "choice"}
    return [{**p.model_dump(include=shown), "title": titles[p.slot]} for p in parts]


def changed_mind(
    root: Path, novel_id: str, form_ids: list[str], text: str, model: BaseChatModel, *, last_reply: str = ""
) -> dict:
    """没有问题在等他时他说了一句。返回形状同 said 的 heard：revised 是他要改以前答过的哪几格，由调用方去改；
    同一句里别的话（不要什么、想要什么、随口想到的）在这里就记下。"""
    with novels.session(root, novel_id) as s:
        forms = [_get(s, i) for i in form_ids]
        slots = [slot for form in forms for slot in form.slots]
        told = author_notes.unsayable(s)
    if not forms:
        return _heard_shape(Heard())
    *_, latest = forms
    parts = read(latest, text, model, last_reply, [x for x in slots if x not in latest.slots], told)
    if parts is None:
        return _heard_shape(Heard())
    revised = [p for p in parts if p.sure and p.kind in ("change", "reject", "his")]
    heard = ledger.beside(text, [p for p in parts if p not in revised], quoted=[p.words for p in revised])
    with novels.session(root, novel_id) as s:
        return _heard_shape(heard, _keep(s, heard, latest.scope), revised=_revised(revised, slots))


def recall(root: Path, novel_id: str, form_id: str, words: str, model: BaseChatModel) -> dict:
    """刚开的表单，先拿作者以前说过的话把说清楚了的几格填上，免得问他说过的事。没读懂就照常问。"""
    with novels.session(root, novel_id) as s:
        form = _running(s, form_id)
    parts = read(form, words, model) or []
    told = [p for p in parts if p.kind in ("answer", "change") and p.sure and p.enough]
    with novels.session(root, novel_id) as s:
        form = _running(s, form_id)
        ledger.apply(form, "", [p for p in told if not _slot(form, p.slot).by])
        return _advance(s, form, stay="" if ledger.current(form) is None else "wait")


def change(s: Session, form_id: str, key: str, *, value: str, words: str, choice: str = "") -> None:
    """作者改了以前答过的一格，那张表单可以已经问完。旧的那句记成「被换掉的」。"""
    form = _get(s, form_id)
    options = {c["id"]: c["text"] for c in _slot(form, key).candidates}
    if choice and choice not in options:
        raise InvalidInput("没有这个选项")
    part = Part(kind="change", slot=key, words=words, value=value or options.get(choice, ""), choice=choice, sure=True)
    _advance(s, form, ledger.apply(form, "", [part]))


def reopen(s: Session, form_id: str, key: str, *, refused: bool) -> None:
    """以前定过的一格清空重新问，那张表单可以已经问完。refused 是他嫌定的那个不好；不是就只是不要 AI 替他定。"""
    form, heard = _get(s, form_id), Heard()
    heard.let_go(_slot(form, key))
    (ledger.refuse if refused else ledger.give_back)(_slot(form, key))
    _advance(s, form, heard)


def _slot(form: Form, key: str) -> FormSlot:
    found = next((x for x in form.slots if x.key == key), None)
    if found is None:
        raise NotFound("找不到这一格")
    return found


def answer(s: Session, form_id: str, ask_id: str, *, option: str = "", text: str = "", leave: str = "") -> dict:
    """作者在问题卡上答：选项 id、自己填的字、leave（this 这一格你来 / rest 后面都你来），三样给一样。"""
    form = _running(s, form_id)
    if form.state != "asking" or _ask_id(form) != ask_id:
        raise InvalidInput("这个问题已经答过了")
    here, text = {"slot": form.pending["slot"], "sure": True}, text.strip()
    if option:
        shown = {o["id"]: o["text"] for o in form.pending["options"]}
        if option not in shown:
            raise InvalidInput("没有这个选项")
        part = Part(kind="answer", words=shown[option], choice=option, **here)
    elif text:
        part = whole_sentence(form, text) or Part(kind="answer", words=text, **here)
    elif leave in ("this", "rest"):
        part = Part(kind="leave", words="", rest=leave == "rest", **here)
    else:
        raise InvalidInput("还没有回答")
    return _advance(s, form, ledger.apply(form, "", [part]))


def choices(question: dict) -> list[dict]:
    """问题卡上摆的几项 [{key, text, effect}]。question 是 answer、look 这些返回的那一样。"""
    return [{"key": x["id"], "text": x["text"], "effect": x["effect"]} for x in question["options"]]


def picked(key: str, text: str = "") -> dict:
    """他在卡上点的那一项 -> answer 收的参数：own 自己写，skip 这一件你来定，rest 后面都你来，别的是选项。"""
    said = {"own": {"text": text}, "skip": {"leave": "this"}, "rest": {"leave": "rest"}}
    return said.get(key, {"option": key})


def offer(s: Session, form_id: str, options: dict[str, list[Option]]) -> dict:
    """交上想好的候选 {格子 key: 候选}，推荐的排前面。交了哪几格收哪几格，还缺的在返回的 need 里继续要。
    作者不要过的、重复的会去掉。正问着的那一格一个新的都没有，就把他不要的重新摆出来，让他挑或自己说，总比卡住强。
    候选不用了（他已经自己答了）就不收。"""
    form = _running(s, form_id)
    if form.state != "suggesting":
        return look(s, form_id)
    for n, row in enumerate(ledger.next_move(form).slots):
        known = {c["text"] for c in row.candidates}
        if fresh := [o for o in options.get(row.key, ()) if o.text not in known]:
            row.candidates = [*_candidates(row, fresh), *row.candidates]
        elif n == 0 and row.candidates:
            row.candidates = [{**c, "dropped": False} for c in row.candidates]
            row.asked = 0  # 当没问过：不然会当他一直不答，由 AI 填上一个他说过不要的
        elif n == 0:
            raise InvalidInput("还没有想出选项，请重试")
        else:
            continue
        row.halves = [{**h, "used": True} for h in row.halves]
    return _advance(s, form)


def look(s: Session, form_id: str) -> dict:
    """现在到哪了，什么都不改。"""
    return _as_it_stands(_get(s, form_id))


def adjust(s: Session, form_id: str, *, paused: bool | None = None, mode: str | None = None) -> dict:
    """停、接着、换问法（mode），给了哪样改哪样。换成让 AI 填的，正问着的那一格也交给它。"""
    form = _get(s, form_id)
    if paused is not None:
        form.paused = paused
    if mode is not None:
        _check_mode(mode)
        if mode == "auto":
            ledger.hand_over(form)
        form.mode = mode
    if form.paused:
        return _as_it_stands(form)
    here = ledger.current(form)
    return _advance(s, form, stay="" if here and ledger.skipped_by_mode(form, here) else "wait")


def _get(s: Session, form_id: str) -> Form:
    form = s.get(Form, form_id)
    if form is None:
        raise NotFound("找不到这件要问的事")
    return form


def _running(s: Session, form_id: str) -> Form:
    form = _get(s, form_id)
    if form.paused:
        raise InvalidInput("这件事已经停了，先点「接着」")
    return form


def _ask_id(form: Form) -> str:
    return form.pending["ask_id"] if form.pending else ""


def _as_it_stands(form: Form) -> dict:
    return _turn(form, Move("wait") if form.state == "asking" else ledger.next_move(form), Heard())


def _advance(s: Session, form: Form, heard: Heard | None = None, stay: str = "") -> dict:
    """往下走到要等别人的地方：等作者、等候选，或者问完了。stay 见 ledger.next_move。"""
    heard = heard or Heard()
    by_ai = []
    while (move := ledger.next_move(form, stay)).kind == "fill":
        ledger.fill_by_ai(move.slots[0], heard)
        by_ai.append(move.slots[0].key)
    if move.kind == "ask":
        _put_question(form, move.slots[0])
    form.state = {"suggest": "suggesting", "done": "done"}.get(move.kind, "asking")
    return _turn(form, move, heard, by_ai, _keep(s, heard, form.scope))


def _keep(s: Session, heard: Heard, scope: str) -> list[AuthorNote]:
    """他说的存下来，他说不算数的那几句收回。想要、不要和道理管整本书；别的想法记下是聊哪一处（scope）时说的。"""
    for note_id in heard.unsaid:
        author_notes.drop(s, note_id)
    return [
        author_notes.add(s, scope=scope if note["kind"] == author_notes.KEEP else "book", **note)
        for note in heard.notes
    ]


def _put_question(form: Form, slot: FormSlot) -> None:
    just_asked = form.pending and form.pending["title"] == slot.title
    form.pending = {
        "ask_id": secrets.token_hex(6),
        "slot": slot.key,
        "title": (just_asked and slot.again) or slot.title,
        "options": [{k: c[k] for k in ("id", "text", "effect")} for c in ledger.live(slot)],
    }
    slot.asked += 1


def _turn(form: Form, move: Move, heard: Heard, by_ai=(), notes=()) -> dict:
    return {
        "form_id": form.id,
        "name": form.name,
        "scope": form.scope,
        "mode": form.mode,
        "paused": form.paused,
        "move": move.kind,
        "question": form.pending if form.state == "asking" else None,
        "need": [
            {
                "key": x.key,
                "title": x.title,
                "halves": [h["words"] for h in x.halves],
                "refused": [c["text"] for c in x.candidates if c["dropped"]],
            }
            for x in (move.slots if move.kind == "suggest" else ())
        ],
        "slots": [{k: getattr(x, k) for k in ("key", "title", "value", "choice", "words", "by")} for x in form.slots],
        "heard": _heard_shape(heard, notes, by_ai=list(by_ai)),
    }


def _heard_shape(
    heard: Heard, notes: list[AuthorNote] = (), *, by_ai: list[str] = (), revised: list[dict] = ()
) -> dict:
    """revised 是他改了主意的几格，见 _revised。"""
    return {
        **{k: getattr(heard, k) for k in ("filled", "halves", "asks", "works", "left", "returned", "unsaid")},
        "by_ai": by_ai,
        "notes": [{"id": n.id, "kind": n.kind, "words": n.words, "origin": n.origin} for n in notes],
        "revised": revised,
    }
