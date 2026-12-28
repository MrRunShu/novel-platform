"""停下来问作者：四种问题怎么摆，答了以后怎么办。都在调用方的事务里做。

way    这一步往哪边走。这一步还带出新线、拦路的规矩时合成一张：adds 写会加上什么，选了路就是要了，「换一件事」是不要
new    没有路要选，只问带出来的要不要
issue  一个漏洞怎么处理
ingest 推完了，新东西收不收

每次只问一格，用格子账的「只问一次」：等着的时候聊别的不会替他定。聊天、待处理、图上点的是同一个问题，
谁先答算谁的（jobs.answer 比编号）。回答的形状四处一样：{key, text, reason, picks}。只有 way 能自己写（key 是 own，字在 text）
和让 AI 定（skip）；别的必须点选项，text 是附的一句话。作者在聊天里打的字算哪个选项，由聊天那边认，这里不猜。
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from novel_platform import asking
from novel_platform.asking import Option, Slot
from novel_platform.deduce import brought, repush
from novel_platform.deduce.desk import Desk
from novel_platform.deduce.next_action import Progress, to_approve
from novel_platform.errors import InvalidInput
from novel_platform.jobs import Ask
from novel_platform.storage import ids, issues, route, tiers
from novel_platform.storage.models import Form, Issue, Line
from novel_platform.storage.route import AI, USER, Route

YES, NO, FIX, LINE, RAISE, IGNORE = "yes", "no", "fix", "line", "raise", "ignore"
OWN, SKIP = "own", "skip"
_LINE_NAME = 20
_AGAIN = Option("换一件事", "这些都不要，重新想这一步", NO)


@dataclass
class Answer:
    key: str = ""
    text: str = ""
    reason: str = ""
    picks: list[str] | None = None


def _ask(desk: Desk, about: str, title: str, options: tuple[Option, ...], place: str, **shown) -> Ask:
    drop_form(desk.s, desk.p)  # 停下以后接着推，重新问一遍
    slot = Slot(about, title, how="once", options=options)
    scope = ids.make_ref("card", desk.route.card_id)
    turn = asking.open_form(desk.s, "推演", "推演停下来，等作者定", [slot], scope=scope)
    question = turn["question"]
    desk.p.asking = {"about": about, "form_id": turn["form_id"], "ask_id": question["ask_id"]}
    own = {"free_text": about == "way", "skippable": about == "way", "note": about in ("new", "issue")}
    return Ask(
        place, {"type": "question", "about": about, "title": title, "options": asking.choices(question), **own, **shown}
    )


def drop_form(s: Session, p: Progress) -> None:
    """收掉还摆着的那个问题。"""
    if p.asking and (form := s.get(Form, p.asking["form_id"])):
        s.delete(form)
        s.flush()
    p.asking = None


# ---- 问 ----


def _adds(desk: Desk, step: dict) -> list[dict]:
    """这一步会加上的新线、拦路的规矩。"""
    return [brought.describe(desk, ref) for ref in to_approve(step, desk.p)]


def ask_way(desk: Desk) -> Ask:
    step = desk.route.step(desk.p.step_id)
    adds = _adds(desk, step)
    options = [Option(x["text"], x["effect"]) for x in step["options"]] + ([_AGAIN] if adds else [])
    shown = {"body": step["event"], "adds": adds, "link": f"step:{step['id']}"}
    return _ask(desk, "way", "他怎么办？", tuple(options), f"第 {step['n']} 步", **shown)


def ask_new(desk: Desk) -> Ask:
    step = desk.route.step(desk.p.step_id)
    adds = _adds(desk, step)
    names = "、".join(f"「{x['name']}」" for x in adds)
    title = f"这一步会加上{names}，要吗？"
    options = (Option("要", "现在就写进去，后面的剧情照着它来", YES), _AGAIN)
    shown = {"body": step["event"] or step["options"][0]["text"], "adds": adds, "link": f"step:{step['id']}"}
    return _ask(desk, "new", title, options, f"第 {step['n']} 步", **shown)


def how_to_fix(place: str, suggestion: str) -> tuple[str, str]:
    """「改」这个选项怎么写：(字, 会怎样)。改法会交给 AI 照着写，要让他看出来，不是推倒重来。"""
    if suggestion:
        return "照这个改法改", f"AI 照上面的改法重写{place}，别的步不动；你附了话，也照你说的"
    return "改掉它", f"AI 重写{place}，别的步不动；你附了话，就照你说的"


def ask_issue(desk: Desk) -> Ask:
    issue = desk.s.get(Issue, desk.p.queue[0])
    n = desk.route.step(issue.step_id)["n"]
    options = (
        Option(*how_to_fix(f"第 {n} 步", issue.suggestion), FIX),
        Option("留作故事线", "有意留着的谜才选它：放进线库，以后再揭开", LINE),
        Option("忽略", "我觉得说得通，以后不再提", IGNORE),
    )
    shown = {"body": issue.text, "quote": issue.quote, "suggestion": issue.suggestion, "link": f"step:{issue.step_id}"}
    return _ask(desk, "issue", f"第 {n} 步有个问题", options, f"第 {n} 步的问题", **shown)


def ask_ingest(desk: Desk, things: list[dict]) -> Ask:
    options = (Option("收下", "写进设定和线库", YES), Option("不要", "", NO))
    title = f"推演带出来 {len(things)} 样新东西，收进设定吗？"
    return _ask(desk, "ingest", title, options, "收尾", items=things)


# ---- 答 ----


def take(desk: Desk, answer: Answer) -> None:
    """把作者的回答记进图和进度；接着干什么由 next_action 重新算。"""
    asked = desk.p.asking
    if asked["about"] != "way" and answer.key in (OWN, SKIP):
        raise InvalidInput("请点一个选项，想说的写在后面")
    given = {OWN: {"text": answer.text}, SKIP: {"leave": "this"}}.get(answer.key, {"option": answer.key})
    slot = asking.answer(desk.s, asked["form_id"], asked["ask_id"], **given)["slots"][0]
    if slot["by"]:
        desk.p.asking = None
    else:  # 他把摆出来的都否了，这张表单问不下去了
        drop_form(desk.s, desk.p)
    settle = {"way": _take_way, "new": _take_new, "issue": _take_issue, "ingest": _take_ingest}
    settle[asked["about"]](desk, answer, slot)
    desk.s.flush()


def _take_way(desk: Desk, answer: Answer, slot: dict) -> None:
    step = desk.route.step(desk.p.step_id)
    adds = to_approve(step, desk.p)
    if slot["choice"] == NO or (adds and not slot["by"]):
        _another(desk, adds, answer.text)
    elif not slot["by"]:  # 自己写的是「都不要」这类话
        ways = "」「".join(x["text"] for x in step["options"])
        repush.rethink(desk.s, desk.p, step["id"], f"作者看过「{ways}」，都不要，换几条别的路")
    else:
        for ref in adds:
            brought.accept(desk, ref)
        by = AI if slot["by"] == AI else USER
        note = answer.reason or (answer.text if answer.key != OWN else "")
        pick(desk.s, step, slot["value"], by, note)
        if by == AI:
            desk.p.picked.append(step["id"])


def pick(s: Session, step: dict, text: str, by: str, why: str = "") -> None:
    """这一步第一次选定。已经选过、要改走的用 route.choose。"""
    taken = next((x for x in step["options"] if x["text"] == text), {})
    rest = [x for x in step["options"] if x is not taken]
    cells = {"options": rest, "choice_why": why or taken.get("why", "")}
    if step["done"] is not None:  # 作者清空了选择，留下的结果是跟着原来那条路的
        cells |= repush.BLANK_RESULT
    route.edit_step(s, step["id"], cells, AI)
    route.edit_step(s, step["id"], {"choice": text, "choice_by": by}, by)


def _take_new(desk: Desk, answer: Answer, slot: dict) -> None:
    adds = to_approve(desk.route.step(desk.p.step_id), desk.p)
    if slot["choice"] == NO:
        _another(desk, adds, answer.text)
        return
    if answer.text:
        desk.said(answer.text)
    for ref in adds:
        brought.accept(desk, ref, answer.text if len(adds) == 1 else "")  # 有几样时说不清补充的是哪一样


def _another(desk: Desk, refs: list[str], wish: str) -> None:
    """带出来的都不要，这一步换一件事。"""
    names = "、".join(f"「{brought.describe(desk, ref)['name']}」" for ref in refs)
    note = f"作者不要{names or '这件事'}，换一件事。{wish}"
    for ref in refs:
        brought.refuse(desk, ref)
    desk.said(note, once=True)
    repush.rethink(desk.s, desk.p, desk.p.step_id, note)


def _take_issue(desk: Desk, answer: Answer, slot: dict) -> None:
    issue_id = desk.p.queue.pop(0)
    if slot["choice"] == FIX:
        start_fix(desk.s, desk.p, desk.route, issue_id, answer.text)
    else:
        settle_issue(desk.s, desk.novel_id, issue_id, slot["choice"], answer.text)


def settle_issue(s: Session, novel_id: str, issue_id: str, key: str, note: str = "") -> None:
    """不重推的几种处理：留作故事线、照建议给人升档、忽略。"""
    if key == IGNORE:
        issues.ignore(s, issue_id)
        return
    if key == RAISE:
        tiers.raise_tier(s, issue_id)
        return
    line_id = issues.keep_as_line(s, novel_id, issue_id, issues.open_one(s, issue_id).text[:_LINE_NAME])
    if note:
        s.get(Line, line_id).role += f"（作者补充：{note}）"


def start_fix(s: Session, p: Progress, found: Route, issue_id: str, wish: str = "") -> None:
    """解决一个问题：重推它说的那一步，再接回下一步。"""
    step_id = issues.open_one(s, issue_id).step_id
    # 这一步要整个换掉：它身上别的毛病也得一起说，不然跟着旧的一步没了
    here = [x for x in issues.unsolved(s, found.card_id) if x["step_id"] == step_id]
    here = [x for x in here if x["id"] == issue_id or not x["weak"]]
    told = []
    for x in here:
        told += [f"原来这一步的问题：{x['text']}", x["suggestion"] and f"可以这样改：{x['suggestion']}"]
    rejoin = found.following(step_id)
    guide, rejoin_id = "\n".join(filter(None, [*told, wish])), rejoin["id"] if rejoin else ""
    fixing = "；".join(x["text"] for x in here)
    p.stretch = repush.replace(s, found, step_id, rejoin_id, guide, fixing=fixing)
    p.next_step()


def _take_ingest(desk: Desk, answer: Answer, slot: dict) -> None:
    chosen = [x for x in brought.waiting(desk) if answer.picks is None or x["ref"] in answer.picks]
    for x in chosen:
        if slot["choice"] == YES:
            brought.accept(desk, x["ref"])
        else:
            _refuse_used(desk, x)
    desk.p.ingested = True


def _refuse_used(desk: Desk, x: dict) -> None:
    """推完了才说不要。用着它的步不当场重推，各记一个问题：作者点「解决」才动。"""
    brought.refuse(desk, x["ref"])
    if x["kind"] == "故事线":  # 线没了，步只是不再属于它
        return
    for n in x["steps"]:
        text = f"作者不要「{x['name']}」，这一步还在用它"
        issues.add(desk.s, "不要的设定", text, step_id=desk.route.steps[n - 1]["id"], about=[x["ref"]])
