"""格子账的规矩：作者这句话记到哪、下一步做什么。不碰库、不调模型，只看表单和它的格子。"""

from dataclasses import dataclass, field
from itertools import takewhile
from typing import Literal

from novel_platform.asking.quote import left_out, says_nothing
from novel_platform.llm.parsing import Reply
from novel_platform.storage import author_notes
from novel_platform.storage.mdsections import bare
from novel_platform.storage.models import Form, FormSlot

ASK, KEY, QUIET, ONCE = HOWS = ("ask", "key", "quiet", "once")
HIS = "his"  # 他说过不要 AI 替他定这一格：只问，不替他填；开表单时不能这么写
EXAMPLE = "（这是打比方，里面的数目和名字不算数）"  # 记下的话带着它，以后谁读到都知道不是定下的事
MODES = ("ask", "key", "auto")
_HIS_OWN = ("author", "picked")  # 一格是他自己答的，不是 AI 填的
_MOST_ASKED = 2  # 他说了半句还不够填的，问过这么多次就给候选；候选也给过了，就由 AI 填
_MANY_IDEAS = 3  # 一句话里有这么多别的想法，说明他正说在兴头上，先听


class Part(Reply):
    """作者一句话里的一段。read 保证 slot、choice 都是真有的。"""

    kind: Literal[
        "answer", "change", "idea", "want", "theme", "no", "unsay", "leave", "reject", "his", "ask", "work", "off"
    ]
    words: str  # 原话，一字不改
    sure: bool
    slot: str = ""
    value: str = ""
    choice: str = ""
    enough: bool = True  # 说得够不够填这一格
    for_book: bool = False  # 「不要」说的是这本书要不要某样东西，不是嫌哪一段写得不好
    rest: bool = False  # 要 AI 代劳的是不是后面全部
    which: list[str] = []  # 不算数的是他前面说过的哪几条，read 换成了那几条话的 id
    example: bool = False  # 这一段是他打的比方，不是定下的事


@dataclass
class Heard:
    """作者这一轮说的，都落到了哪里。"""

    notes: list[dict] = field(default_factory=list)  # author_notes.add 的参数
    filled: list[str] = field(default_factory=list)
    halves: list[str] = field(default_factory=list)
    asks: list[str] = field(default_factory=list)  # 他问 AI 的
    works: list[str] = field(default_factory=list)  # 他让 AI 去做的别的活
    left: list[str] = field(default_factory=list)  # 他说「随便、不知道」的那几格
    returned: list[str] = field(default_factory=list)  # 他不要 AI 替他定、已经清空的那几格
    unsaid: list[str] = field(default_factory=list)  # 他说不算数的那几条话的 id
    ideas: int = 0
    answered: bool = False  # 回应了正在问的那一格

    def keep(self, words: str, origin: str = author_notes.SAID, *, example: bool = False) -> None:
        if not says_nothing(words):
            note = {"kind": author_notes.KEEP, "words": words, "origin": origin}
            self.notes.append(note | _marked(words, example))

    def let_go(self, slot: FormSlot) -> None:
        """他自己定过的这一格不要了：记成换掉的，不再当成他的主意。"""
        if slot.by in _HIS_OWN:
            old = {"kind": author_notes.KEEP, "words": slot.words or slot.value, "origin": author_notes.REPLACED}
            self.notes.append(old | {"state": author_notes.OLD})

    def idea(self, words: str, *, example: bool = False) -> None:
        self.keep(words, example=example)
        self.ideas += 1


@dataclass(frozen=True)
class Move:
    kind: Literal["ask", "wait", "listen", "suggest", "fill", "done"]
    slots: tuple[FormSlot, ...] = ()


# ---- 看 ----


def live(slot: FormSlot) -> list[dict]:
    """还能选的候选，推荐的在前。"""
    return [c for c in slot.candidates if not c["dropped"]]


def current(form: Form) -> FormSlot | None:
    """这会儿在说的那一格：问着的，或者正在等它的候选。"""
    if form.state == "suggesting":
        return next_move(form).slots[0]
    return next((x for x in form.slots if form.pending and x.key == form.pending["slot"] and not x.by), None)


def choices_shown(form: Form, slot: FormSlot) -> bool:
    return bool(form.pending and form.pending["slot"] == slot.key and form.pending["options"])


def skipped_by_mode(form: Form, slot: FormSlot) -> bool:
    if slot.how == HIS:
        return slot.left_to_ai
    return form.mode == "auto" or (form.mode == "key" and slot.how == ASK)


def hand_over(form: Form) -> None:
    """后面全交给 AI。以前说过不要替他定的，这回也算数。"""
    form.mode = "auto"
    for slot in form.slots:
        slot.left_to_ai = slot.left_to_ai or (slot.how == HIS and not slot.by)


def _for_ai(form: Form, slot: FormSlot) -> bool:
    return (
        slot.left_to_ai
        or slot.how == QUIET
        or skipped_by_mode(form, slot)
        or (slot.how not in (ONCE, HIS) and slot.asked >= _MOST_ASKED and choices_shown(form, slot))
    )


def _lacks_options(slot: FormSlot) -> bool:
    """没有能选的，或者作者后来又说了半句，现有的候选还没用上它。"""
    return not live(slot) or any(not h["used"] for h in slot.halves)


# ---- 下一步 ----


def next_move(form: Form, instead_of_asking: str = "") -> Move:
    """instead_of_asking（wait / listen）：正问着的那一格这一轮不再问，改做它。"""
    left = [x for x in form.slots if not x.by]
    if not left:
        return Move("done")
    slot = left[0]
    question_is_out = form.state == "asking" and slot is current(form)
    if instead_of_asking and question_is_out:
        return Move(instead_of_asking, (slot,))
    for_ai = _for_ai(form, slot)
    if (for_ai or slot.candidates or slot.halves or slot.asked >= _MOST_ASKED) and _lacks_options(slot):
        # 连着几格都要 AI 填的，一次说全，省得一格调一次模型
        also = takewhile(lambda x: _for_ai(form, x) and _lacks_options(x), left[1:]) if for_ai else ()
        return Move("suggest", (slot, *also))
    if for_ai:
        return Move("fill", (slot,))
    if question_is_out and slot.how == ONCE:
        return Move("wait", (slot,))
    return Move("ask", (slot,))


def instead_of_asking(form: Form, heard: Heard) -> str:
    """听完这一轮，不该接着问的时候该做什么；空是照常往下问。要在 apply 之后、往下走之前算。
    他没有在答：聊别的、反问、没听懂，都不算问过一次，问题就摆在那里，不换个问法再问，更不替他填。"""
    if heard.answered:
        return ""
    return "listen" if heard.ideas >= _MANY_IDEAS else "wait"


# ---- 记 ----


def apply(form: Form, text: str, parts: list[Part], *, quoted: list[str] = ()) -> Heard:
    """把作者的话记进格子；要另存的放进返回值。text 是整句原话，哪一段都没引到的也留着；quoted 是别处已经收下的几段。"""
    heard, here = Heard(), current(form)
    slots = {x.key: x for x in form.slots}
    for part in parts:
        slot = slots.get(part.slot)
        if not part.sure and part.kind != "unsay":
            heard.idea(part.words, example=part.example)
        elif part.kind in ("answer", "change"):
            heard.answered |= _take(slot, part, heard) and slot is here
        elif part.kind == "reject":
            heard.let_go(slot)
            refuse(slot)
            heard.answered |= slot is here
        elif part.kind == "his":
            give_back(slot)
            heard.returned.append(slot.title)
        elif part.kind == "leave":
            _leave(form, slot, part, heard)
            heard.answered |= part.rest or slot is here
        else:
            _jot(part, heard)
    for piece in left_out(text, [*quoted, *(p.words for p in parts)]):
        heard.keep(piece, author_notes.UNSORTED)
    return heard


def beside(text: str, parts: list[Part], *, quoted: list[str]) -> Heard:
    """没有在问哪一格时，他这句话里除了改主意以外还说了什么；quoted 是改主意的几段。"""
    heard = Heard()
    for part in parts:
        _jot(part.model_copy(update={"kind": "idea"}) if part.kind == "answer" else part, heard)
    if quoted:  # 一段都没改的是平常聊天，没归类的不用留
        for piece in left_out(text, [*quoted, *(p.words for p in parts)]):
            heard.keep(piece, author_notes.UNSORTED)
    return heard


def _jot(part: Part, heard: Heard) -> None:
    """不是说哪一格的一段。"""
    if part.kind == "unsay":
        heard.unsaid += part.which
    elif part.kind == "idea" or not part.sure:
        heard.idea(part.words, example=part.example)
    elif part.kind == "want":
        heard.notes.append({"kind": author_notes.WANT, "words": part.words} | _marked(part.words, part.example))
        heard.ideas += 1
    elif part.kind == "theme":
        heard.notes.append({"kind": author_notes.THEME, "words": part.words})
    elif part.kind == "no":
        state = author_notes.ON if part.for_book else author_notes.RAW
        heard.notes.append({"kind": author_notes.NO, "words": part.words, "state": state})
    elif part.kind == "ask":
        heard.asks.append(part.words)
    elif part.kind == "work":
        heard.works.append(part.words)


def _marked(words: str, example: bool) -> dict:
    return {"rule": f"{words}{EXAMPLE}"} if example else {}


def _take(slot: FormSlot, part: Part, heard: Heard) -> bool:
    """作者说的填进这一格，返回收没收下。"""
    option = next((c for c in slot.candidates if c["id"] == part.choice), None) if part.choice else None
    his_own = slot.by in _HIS_OWN
    half = not part.enough and option is None and part.kind == "answer"
    # 顺口提到的不改他自己定过的；半句不盖掉整句，只问一次的也不为半句再问
    if (his_own and part.kind == "answer") or (half and (slot.by or slot.how == ONCE)):
        heard.idea(part.words, example=part.example)
        return False
    if half:
        if not slot.halves:
            slot.asked = 0  # 他接话了，重新算次数；只重算一次，不然会一直问下去
        slot.halves = [*slot.halves, {"words": part.words + (EXAMPLE if part.example else ""), "used": False}]
        heard.halves.append(part.words)
        return True
    if his_own:
        heard.let_go(slot)
    if option:
        for other in live(slot):
            if other is not option and not other["ready"]:
                heard.keep(other["text"], "unpicked")
    value = _picked(option["text"], part.value) if option else part.value or part.words
    _fill(slot, heard, value=value, words=part.words, by="picked" if option else "author", choice=part.choice)
    heard.filled.append(slot.key)
    return True


def _picked(option: str, more: str) -> str:
    """选了现成的一项，照那一项的原文记，代价这些才不会丢；他另外加的接在后面。"""
    if not more or bare(more) in bare(option):
        return option
    return more if bare(option) in bare(more) else f"{option}（{more}）"


def fill_by_ai(slot: FormSlot, heard: Heard) -> None:
    best = live(slot)[0]
    _fill(slot, heard, value=best["text"], words="", by="ai", choice=best["id"])


def _fill(slot: FormSlot, heard: Heard, *, value: str, words: str, by: str, choice: str) -> None:
    slot.value, slot.words, slot.by, slot.choice = value, words, by, choice
    for half in slot.halves:
        if half["words"] not in value:
            heard.keep(half["words"])
    slot.halves = []


def give_back(slot: FormSlot) -> None:
    """他不要 AI 替他定：清空，以后只问不填。候选留着给他挑。"""
    slot.value = slot.words = slot.by = slot.choice = ""
    slot.left_to_ai, slot.asked, slot.how = False, 0, HIS


def refuse(slot: FormSlot) -> None:
    """眼前的候选全不要；已经填了的清空，旧的那个也不要。AI 填的被他说不要，以后也只问不填。"""
    slot.candidates = [{**c, "dropped": True} for c in slot.candidates]
    if slot.by and all(c["text"] != slot.value for c in slot.candidates):
        slot.candidates = [*slot.candidates, {**new_candidates(slot, [(slot.value, "", "")])[0], "dropped": True}]
    if slot.by == "ai":
        slot.how = HIS
    slot.value = slot.words = slot.by = slot.choice = ""
    slot.left_to_ai, slot.asked = False, 0  # 新想的他还没看过，重新算


def _leave(form: Form, slot: FormSlot | None, part: Part, heard: Heard) -> None:
    """看过选项还说随便，就由 AI 填；还没看过选项的，马上给选项，不再开放地问一遍。"""
    if part.rest:
        hand_over(form)
    elif slot:
        heard.left.append(slot.key)
        slot.asked = max(slot.asked, _MOST_ASKED)
        if slot.how == ONCE or choices_shown(form, slot):
            slot.left_to_ai = True


def new_candidates(slot: FormSlot, options: list[tuple[str, str, str]], *, ready: bool = False) -> list[dict]:
    """把 (文字, 选了会怎样, id) 编成候选；没给 id 的接着已有的往下编号。"""
    start = len(slot.candidates) + 1
    return [
        {"id": id_ or f"o{n}", "text": text, "effect": effect, "ready": ready, "dropped": False}
        for n, (text, effect, id_) in enumerate(options, start)
    ]
