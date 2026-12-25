"""停下来问作者：四种问题怎么摆，答了以后怎么办。都在调用方的事务里做。

每次只问一格，用格子账的「只问一次」：等着的时候聊别的不会替他定。聊天、待处理、图上点的是同一个问题，
谁先答算谁的（jobs.answer 比编号）。回答的形状四处一样：{key, text, reason, picks}，key 是选项的 key、
own（自己写，字在 text）、skip（你来定）。
"""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from novel_platform import asking
from novel_platform.asking import Option, Slot
from novel_platform.deduce import repush
from novel_platform.deduce.desk import Desk
from novel_platform.deduce.next_action import Progress, to_approve
from novel_platform.errors import InvalidInput
from novel_platform.jobs import Ask
from novel_platform.storage import ids, issues, kinds, lines, route, setting_edit
from novel_platform.storage import setting_fields as fields
from novel_platform.storage.models import Entry, Form, Issue, Line
from novel_platform.storage.route import AI, USER, Route

YES, NO, FIX, LINE, IGNORE = "yes", "no", "fix", "line", "ignore"
_LINE_NAME = 20


@dataclass
class Answer:
    key: str = ""
    text: str = ""
    reason: str = ""
    picks: list[str] | None = None


def _ask(desk: Desk, about: str, title: str, options: tuple[Option, ...], place: str, ref: str = "", **shown) -> Ask:
    if old := desk.p.asking and desk.s.get(Form, desk.p.asking["form_id"]):  # 停下以后接着推，重新问一遍
        desk.s.delete(old)
        desk.s.flush()
    slot = Slot(about, title, how="once", options=options)
    scope = ids.make_ref("card", desk.route.card_id)
    turn = asking.open_form(desk.s, "推演", "推演停下来，等作者定", [slot], scope=scope)
    question = turn["question"]
    desk.p.asking = {"about": about, "ref": ref, "form_id": turn["form_id"], "ask_id": question["ask_id"]}
    options = [{"key": x["id"], "text": x["text"], "effect": x["effect"]} for x in question["options"]]
    return Ask(place, {"type": "question", "about": about, "title": title, "options": options, **shown})


# ---- 问 ----


def ask_way(desk: Desk) -> Ask:
    step = desk.route.step(desk.p.step_id)
    options = tuple(Option(x["text"], x["effect"]) for x in step["options"])
    shown = {"body": step["event"], "link": f"step:{step['id']}", "free_text": True, "skippable": True}
    return _ask(desk, "way", "他怎么办？", options, f"第 {step['n']} 步", step["id"], **shown)


def ask_new(desk: Desk) -> Ask:
    step = desk.route.step(desk.p.step_id)
    thing = to_approve(step, desk.p)[0]
    kind, _, obj_id = thing["ref"].partition(":")
    if kind == "line":
        line = desk.s.get(Line, obj_id)
        title, body = f"开一条新的故事线「{line.name}」？", line.role
        yes, no = "以后的剧情会接着推进它", "换一件事，重新想这一步"
    else:
        rule = desk.s.get(Entry, obj_id)
        title, body = f"加一条会拦住主角的规矩「{rule.name}」？", rule.intro
        yes, no = "现在就写进设定，以后都要守", "换一件事，重新想这一步"
    options = (Option("要", yes, YES), Option("不要", no, NO))
    shown = {"body": body, "why": step["event"], "link": f"step:{step['id']}", "free_text": True}
    return _ask(desk, "new", title, options, f"第 {step['n']} 步", thing["ref"], **shown)


def ask_issue(desk: Desk) -> Ask:
    issue = desk.s.get(Issue, desk.p.queue[0])
    n = desk.route.step(issue.step_id)["n"]
    options = (
        Option("解决", f"重新推演第 {n} 步，再接回后面", FIX),
        Option("留作故事线", "线库里多一条候选", LINE),
        Option("忽略", "以后不再提", IGNORE),
    )
    shown = {"body": issue.text, "quote": issue.quote, "suggestion": issue.suggestion, "link": f"step:{issue.step_id}"}
    return _ask(desk, "issue", f"第 {n} 步有个问题", options, f"第 {n} 步的问题", issue.id, free_text=True, **shown)


def ask_ingest(desk: Desk, things: list[dict]) -> Ask:
    options = (Option("收下", "写进设定和线库", YES), Option("不要", "", NO))
    title = f"推演带出来 {len(things)} 样新东西，收进设定吗？"
    return _ask(desk, "ingest", title, options, "收尾", items=things, free_text=False)


# ---- 答 ----


def take(desk: Desk, answer: Answer) -> None:
    """把作者的回答记进图和进度；接着干什么由 next_action 重新算。"""
    asked = desk.p.asking
    given = {"leave": "this"} if answer.key == "skip" else {"option": answer.key}
    if answer.key == "own":
        given = {"text": answer.text}
    slot = asking.answer(desk.s, asked["form_id"], asked["ask_id"], **given)["slots"][0]
    if not slot["by"]:  # 他把摆出来的都否了，这张表单问不下去了
        desk.s.delete(desk.s.get(Form, asked["form_id"]))
    desk.p.asking = None
    settle = {"way": _take_way, "new": _take_new, "issue": _take_issue, "ingest": _take_ingest}
    settle[asked["about"]](desk, asked["ref"], answer, slot)
    desk.s.flush()


def _take_way(desk: Desk, step_id: str, answer: Answer, slot: dict) -> None:
    if not slot["by"]:  # 自己写的是「都不要」这类话
        repush.rethink(
            desk.s, desk.p, step_id, f"作者看过「{'」「'.join(_ways(desk, step_id))}」，都不要，换几条别的路"
        )
        return
    by = AI if slot["by"] == AI else USER
    pick(desk.s, desk.route.step(step_id), slot["value"], by, answer.reason)
    if by == AI:
        desk.p.picked.append(step_id)


def _ways(desk: Desk, step_id: str) -> list[str]:
    return [x["text"] for x in desk.route.step(step_id)["options"]]


def pick(s: Session, step: dict, text: str, by: str, why: str = "") -> None:
    """这一步第一次选定。已经选过、要改走的用 route.choose。"""
    taken = next((x for x in step["options"] if x["text"] == text), {})
    rest = [x for x in step["options"] if x is not taken]
    route.edit_step(s, step["id"], {"options": rest, "choice_why": why or taken.get("why", "")}, AI)
    route.edit_step(s, step["id"], {"choice": text, "choice_by": by}, by)


def _take_new(desk: Desk, ref: str, answer: Answer, slot: dict) -> None:
    kind, _, obj_id = ref.partition(":")
    if slot["choice"] == YES:
        if kind == "line":
            lines.accept(desk.root, desk.novel_id, obj_id)
            desk.p.lines.remove(obj_id)
        else:
            setting_edit.accept(desk.s, obj_id)
            desk.p.fresh.append(ref)
        desk.p.kept.append(_named(desk, ref))
        return
    note = f"作者不要「{_named(desk, ref)}」，换一件事。"
    if kind != "line":
        setting_edit.reject(desk.s, obj_id)
    desk.said(note)
    repush.rethink(desk.s, desk.p, desk.p.step_id, f"{note}{answer.text or answer.reason}")
    desk.p.redone = False


def _named(desk: Desk, ref: str) -> str:
    kind, _, obj_id = ref.partition(":")
    return desk.s.get(Line, obj_id).name if kind == "line" else desk.route.name(ref)


def _take_issue(desk: Desk, issue_id: str, answer: Answer, slot: dict) -> None:
    desk.p.queue.remove(issue_id)
    if slot["choice"] == IGNORE:
        issues.ignore(desk.s, issue_id)
    elif slot["choice"] == LINE:
        keep_as_line(desk.s, desk.novel_id, issue_id)
    else:
        start_fix(desk.s, desk.p, desk.route, issue_id, answer.text or answer.reason)


def keep_as_line(s: Session, novel_id: str, issue_id: str) -> None:
    issues.keep_as_line(s, novel_id, issue_id, s.get(Issue, issue_id).text[:_LINE_NAME])


def start_fix(s: Session, p: Progress, found: Route, issue_id: str, wish: str = "") -> None:
    """解决一个问题：重推它说的那一步，再接回下一步。"""
    issue = s.get(Issue, issue_id)
    n = found.step(issue.step_id)["n"]
    guide = "\n".join(
        filter(None, [f"原来这一步的问题：{issue.text}", issue.suggestion and f"可以这样改：{issue.suggestion}", wish])
    )
    rejoin_id = found.steps[n]["id"] if n < len(found.steps) else ""
    p.stretch = repush.replace(s, found, issue.step_id, rejoin_id, guide, fixing=issue.text)
    p.step_id = ""


def _take_ingest(desk: Desk, _: str, answer: Answer, slot: dict) -> None:
    if slot["choice"] not in (YES, NO):
        raise InvalidInput("请选收下或不要")
    things = waiting(desk)
    chosen = [x for x in things if answer.picks is None or x["ref"] in answer.picks]
    (ingest if slot["choice"] == YES else _refuse)(desk, chosen)
    desk.p.ingested = True


def waiting(desk: Desk) -> list[dict]:
    """推演带出来、还没点头的 [{ref, kind, name, text, steps 第几步用着}]。"""
    out = []
    for step in desk.route.steps:
        for x in step["new"]:
            if x["pending"]:
                row = fields.target(desk.s, x["ref"])
                used = [y["n"] for y in desk.route.steps if any(u["ref"] == x["ref"] for u in y["uses"])]
                kind = kinds.row(desk.s, row.kind_id).name if isinstance(row, Entry) else "人物"
                out.append({"ref": x["ref"], "kind": kind, "name": x["name"], "text": row.intro, "steps": used})
    for line_id in desk.p.lines:
        line = desk.s.get(Line, line_id)
        used = [y["n"] for y in desk.route.steps if y["line_id"] == line_id]
        out.append({"ref": f"line:{line_id}", "kind": "故事线", "name": line.name, "text": line.role, "steps": used})
    return out


def ingest(desk: Desk, things: list[dict]) -> None:
    """收进设定和线库。"""
    for x in things:
        kind, _, obj_id = x["ref"].partition(":")
        if kind == "line":
            lines.accept(desk.root, desk.novel_id, obj_id)
            desk.p.lines.remove(obj_id)
        else:
            setting_edit.accept(desk.s, obj_id)
            desk.p.fresh.append(x["ref"])
        desk.p.kept.append(x["name"])


def _refuse(desk: Desk, things: list[dict]) -> None:
    """不要。用着它的步不当场重推，各记一个问题：作者点「解决」才动。"""
    for x in things:
        kind, _, obj_id = x["ref"].partition(":")
        if kind == "line":
            lines.reject(desk.root, desk.novel_id, obj_id)
            desk.p.lines.remove(obj_id)
            continue
        setting_edit.reject(desk.s, obj_id)
        for n in x["steps"]:
            text = f"作者不要「{x['name']}」，这一步还在用它"
            issues.add(desk.s, "不要的设定", text, step_id=desk.route.steps[n - 1]["id"], about=[x["ref"]])
