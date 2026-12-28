"""作者在页面上做完一件事，AI 主动回他一次：他改了「我的要求」、处理完一次审核、处理完一批待确认的设定。

什么时候该回由页面判断，这里只看有没有可说的，以及把他做了什么、怎么定的写给 AI。随他平常一句话带去的也是这里写的（carried）。
审核、设定他定了什么记在 page_edits 里（decided），AI 听说过的不再说，所以同一批只回一次。
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from novel_platform import inbox
from novel_platform.chat.todo import HEAD
from novel_platform.errors import NotFound
from novel_platform.llm.context import section
from novel_platform.storage import ids, issues, novels, page_edits, reviews, setting_text, setting_view, timeline
from novel_platform.storage.models import Chapter, Issue
from novel_platform.storage.timeline import Timeline
from novel_platform.writing import route_ideas

if TYPE_CHECKING:
    from novel_platform.service import Service

REQUIREMENTS, REVIEW, SETTINGS = WHY = ("requirements", "review", "settings")
_DONE = {page_edits.ADD: "加了", page_edits.EDIT: "改了", page_edits.DEL: "删了"}
_ISSUE = {issues.SOLVED: "照意见处理了", issues.IGNORED: "他不改", issues.LINE: "他留作故事线"}
_IDEA = {route_ideas.TAKEN: "他采纳了", route_ideas.IGNORED: "他不改"}
_BODIES_MOST, _CLIP = 10, 200
_WHOLE_MOST = 12  # 最多给这么多样的全文
_NAMED = re.compile(r"「([^」]{2,})」")

_ASK = """- 他没有说话，是程序请你就他刚做的事回一次：{text}。写在「他刚才在页面上做的」里。
{what}
- 要改设定，只能提成等他点头的（idea 填 true），不直接改。
- 短，只说和这几处有关的，不客套，不复述材料。摆着等他答的问题不算他答过，不要替他答，也不催他。"""
_WHAT = {
    REQUIREMENTS: "- 用自己的话说一两句，这几条要求你是怎么理解的；对照现在的设定，指出哪几处跟着受影响、哪里对不上，都对得上就直说。",
    REVIEW: "- 说清他定了什么、接下来怎么照办；他自己改过正文的地方，看有没有带出新的对不上，没有就直说没有。",
    SETTINGS: "- 说清他不要的、改掉的，接下来怎么照办。\n"
    "- 对照「这几样现在的样子」和别的设定，看他不要的那件事在别处还有没有留着：人物的介绍、身份、立场，别的设定。"
    "有就指出是哪一处，提一个改法等他点头；没有就不提。",
}


@dataclass(frozen=True)
class Notice:
    """要回的一次。shown 是页面上那一行。"""

    why: str
    count: int
    text: str
    review_id: str = ""
    beside: str = ""  # 要对照着看的，只给 AI

    @property
    def shown(self) -> dict:
        return {"why": self.why, "count": self.count, "text": self.text, "review_id": self.review_id}

    @property
    def todo(self) -> str:
        """这一轮要做的事。"""
        return HEAD + _ASK.format(text=self.text, what=_WHAT[self.why])


def look(service: "Service", novel_id: str, why: str, review_id: str = "") -> Notice | None:
    """现在有没有可说的；没有是 None：都读过了，还没全处理完，开书自己会接着往下说。没有这次审核是 NotFound。"""
    find = {REQUIREMENTS: _requirements, REVIEW: _review, SETTINGS: _settings}[why]
    return find(service, novel_id, review_id)


def _session(service: "Service", novel_id: str):
    return novels.session(service.root, novel_id)


def _requirements(service: "Service", novel_id: str, _: str) -> Notice | None:
    with _session(service, novel_id) as s:
        found = [x.kind for x in page_edits.unread(s) if x.about.startswith("requirement:")]
    if not found:
        return None
    told = "、".join(f"{verb} {found.count(kind)} 条" for kind, verb in _DONE.items() if kind in found)
    return Notice(REQUIREMENTS, len(found), f"你{told}要求")


def _review(service: "Service", novel_id: str, review_id: str) -> Notice | None:
    with _session(service, novel_id) as s:
        row = reviews.read(s, review_id)
        if not page_edits.untold(s, ids.make_ref(page_edits.REVIEW, review_id)):
            return None
        where = _span(s, row["chapter_ids"])
    # 只看要他定的：建议可以一直不理，等它就永远不回了
    if any(x.get("review") == review_id and x["kind"] != "tip" for x in inbox.listing(service, novel_id)):
        return None
    return Notice(REVIEW, len(row["opinions"]) + len(row["ideas"]), f"你处理完了{where}的审核", review_id)


def _settings(service: "Service", novel_id: str, _: str) -> Notice | None:
    """他否掉或改了 AI 写的设定：一批待确认的处理完了，或在页面上单独删了一样。"""
    with _session(service, novel_id) as s:
        marks = [i for i, _ in page_edits.untold(s, page_edits.SETTINGS)]
        done = page_edits.settled(s, marks)
        mine = [x for x in page_edits.unread(s) if x.was_pending or x.refused]
        refused = [*done.dropped, *(line for x in mine for line in x.refused)]
        about = [*(done.about if refused else []), *(ref for x in mine for ref in x.refs)]
        beside = _as_it_is(s, about, refused)
    if inbox.opening_goes_on(service, novel_id):
        return None
    batch = marks or any(x.was_pending for x in mine)
    if batch and any(x["id"].startswith("pending:") for x in inbox.listing(service, novel_id)):
        return None
    changed = sum(x.kind == page_edits.EDIT and not x.refused for x in mine)
    if not (changed or refused):  # 全部原样留下：没有要说的，也不留到下一批里再说
        page_edits.mark_read(service.root, novel_id, marks, "")
        return None
    if not batch:
        return Notice(SETTINGS, len(refused), f"你删了 AI 写的 {len(refused)} 样设定", beside=beside)
    parts = (("留下", len(done.kept)), ("改了", changed), ("删了", len(refused)))
    told = "，".join(f"{verb} {n} 样" for verb, n in parts if n)
    count = len(done.kept) + changed + len(refused)
    return Notice(SETTINGS, count, f"你处理完了待确认的设定：{told}", beside=beside)


def _as_it_is(s: Session, about: list[str], refused: list[str]) -> str:
    """动到的人物、设定，和还提到他不要的那几样的，现在的全文。"""
    settings = setting_view.read(s, setting_view.TALK, timeline.so_far(s))
    names = {name for line in refused for name in _NAMED.findall(line)}
    whole = [*settings.people, *settings.entries, *settings.systems]
    still = [x["ref"] for x in whole if names and any(n in setting_text.whole(x) for n in names)]
    return section("这几样现在的样子", settings.text(list(dict.fromkeys([*about, *still]))[:_WHOLE_MOST]))


# ---- 写给 AI ----


def carried(service: "Service", novel_id: str) -> tuple[str, list[str]]:
    """AI 还没听说的：他在页面上改了什么，审核、待确认的设定他怎么定的。返回 (写给 AI 的一段, 写进去了的是哪几条的编号)。"""
    with _session(service, novel_id) as s:
        found = page_edits.unread(s)
        text, told = page_edits.note(found)
        refused = [
            f"- {line}" for x in found if x.kind != page_edits.DEL and x.changes[0] in told for line in x.refused
        ]
        parts = [text, "其中他不要的、原来是 AI 写的：\n" + "\n".join(refused) if refused else ""]
        if marks := [i for i, _ in page_edits.untold(s, page_edits.SETTINGS)]:
            done = page_edits.settled(s, marks)
            rows = [*(f"- 留下：{x}" for x in done.kept), *(f"- 不要：{x}" for x in done.dropped)]
            parts.append("你提的设定，他定了：\n" + "\n".join(rows) if rows else "")
            told += marks
        found = page_edits.untold(s, f"{page_edits.REVIEW}:")
        for about in dict.fromkeys(at for _, at in found):
            try:
                parts.append(_decided(s, ids.id_of(about)))
            except NotFound:  # 那张卡删了，审核跟着没了
                continue
        told += [i for i, _ in found]
    return "\n\n".join(filter(None, parts)), told


def _decided(s: Session, review_id: str) -> str:
    """这次审核的每条意见，和他怎么定的。"""
    row, rows = reviews.read(s, review_id), []
    for x in row["opinions"]:
        if issue := s.get(Issue, x["issue_id"]):
            how = _ISSUE.get(issue.state, "他还没定")
            place = _span(s, [issue.chapter_id] if issue.chapter_id else x["chapters"])
            rows.append(f"- {place}：{issue.text}" + _suggested(issue.suggestion) + f" → {how}")
    waiting = {x["id"] for x in route_ideas.waiting(s)}
    for x in row["ideas"]:
        gone = "说的那一章已经没有了" if x["state"] == route_ideas.OPEN else _IDEA[x["state"]]
        what = f"{route_ideas.NAMES[x['op']]}：{x['what'] or x['choice'] or x['text']}"
        place = _span(s, x["chapter_ids"] or [x["chapter_id"]])
        rows.append(f"- {place}：{what} → {'他还没定' if x['id'] in waiting else gone}")
    bodies = page_edits.body_edits(s, row["chapter_ids"], row["created"])[-_BODIES_MOST:]
    for chapter_id, was, now in bodies:
        rows.append(f"- {_span(s, [chapter_id])}他自己改了正文：「{was[:_CLIP]}」→「{now[:_CLIP] or '（删掉了）'}」")
    return f"{_span(s, row['chapter_ids'])}的审核，每条意见和他怎么定的：\n" + "\n".join(rows)


def _suggested(how: str) -> str:
    return f"（建议：{how}）" if how else ""


def _span(s: Session, chapter_ids: list[str]) -> str:
    """第 3 章 / 第 3 至 5 章 / 第 3、5 章；都删了是「删掉的章」。"""
    order = Timeline(s)
    rows = [x for i in chapter_ids if (x := s.get(Chapter, i))]
    numbers = sorted(order.shown({"id": x.id, "position": x.position}) for x in rows)
    if not numbers:
        return "删掉的章"
    if len(numbers) > 2 and numbers[-1] - numbers[0] == len(numbers) - 1:
        return f"第 {numbers[0]} 至 {numbers[-1]} 章"
    return f"第 {'、'.join(map(str, numbers))} 章"
