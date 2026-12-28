"""一次改动：开、续记、撤、恢复、列出来。凡是作者以后可能要撤的写入，都放在 recording 里面做。

记的单位是作者眼里的一次改动，不是一个事务：里面开多少个事务、动多少张表都算同一次，撤的时候一起撤。
里面写到的每一格由库触发器自动记（changelog），调用方不用自己存旧值；存在 book.db 里，关掉再开还能撤。

kind 说是哪一类：EDIT 改内容、PLAN 分章、WRITE 写一章、DEDUCE 推演；UNDO、TURN 由程序自己记，不能单独撤。
who 是 user 或 ai。AI 改的还记着是哪个对话的哪句话；推演、写章的编号就是改动自己的 id，写的是哪一章在 target。
"""

import re
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import (
    authors,
    card_names,
    change_names,
    changelog,
    drafts,
    novels,
    page_edits,
    refs,
    restore,
    route,
    timeline,
    transcript,
)
from novel_platform.storage.changelog import TURN, UNDO, ByHand, Change
from novel_platform.storage.files import file_lock
from novel_platform.storage.models import ChangeRecord, ChatSession

EDIT, PLAN, WRITE, DEDUCE = "edit", "plan", "write", "deduce"
# 清理时一定留下的：最近这么多次、这么多天以内的。对话里还显示着的不受这两个数限制，见 prune
KEEP_LATEST = 500
KEEP_DAYS = 30
_TOKEN = re.compile(r"[0-9a-z-]{12,}")  # 对话文件里像改动编号、句子编号的词


# ---- 开、续记 ----


@contextmanager
def recording(
    root: Path,
    novel_id: str,
    *,
    who: str,
    kind: str = EDIT,
    summary: str = "",
    target: str = "",
    detached: bool = False,
    by_hand: ByHand | None = None,
) -> Iterator[Change]:
    """里面的写入算一次改动。给出 Change：id 是以后撤它用的编号；summary、target 可以在里面再填。
    里面什么都没写就不留记录。里面抛异常时已经写进去的照样记着，能撤。

    外面已经开着一次改动时并进那一次（给出的 id 就是外面那次的，summary、target 归外面定）；在聊天的一句话里，这次改动算在那句话头上，退回那句话就一起退。
    detached：不并进去，也不算在任何一句话头上，聊天退回不动它。推演用这个。
    by_hand：作者在页面上直接动手的，写明哪一种，记进「最近的改动」（见 page_edits）；不给就是不算。
    只有页面的写入口给它，聊天的工具一律不给：页面上点的「删除」也可能记在某个对话头上（trace.AI_ROUTES），不能拿有没有句子来分。"""
    authors.check_who(who)
    outer = changelog.current()
    if outer is not None and outer.kind != TURN and not detached:
        yield replace(outer, by_hand=by_hand)  # 给一份抄本：里面填的 summary、target 不算数，算不算页面上改的也归外面定
        return
    session_id = turn_id = ""
    if outer is not None and not detached:
        session_id, turn_id = outer.session_id, outer.turn_id
    change = Change(kind=kind, who=who, summary=summary, target=target, session_id=session_id, turn_id=turn_id)
    change.by_hand = by_hand
    with _writing(root, novel_id, change):
        yield change


@contextmanager
def editing(
    root: Path,
    novel_id: str,
    *,
    by_author: bool,
    summary: str = "",
    target: str = "",
    by_hand: ByHand | None = None,
) -> Iterator[tuple[Session, Change]]:
    """改设定、改书名流派的写入口，页面和聊天都走它：给出一个事务和这次改动。
    by_author：作者在页面上改的、在聊天里让 AI 改的都算他改的；只有 AI 自己的主意不是。by_hand 见 recording。"""
    who = "user" if by_author else "ai"
    with (
        recording(root, novel_id, who=who, summary=summary, target=target, by_hand=by_hand) as change,
        novels.session(root, novel_id) as s,
    ):
        changelog.ensure_row(novels.raw_connection(s))  # 写的和原来一样时也留一行：给出去的 id 总要找得到
        yield s, change


@contextmanager
def continuing(root: Path, novel_id: str, change_id: str) -> Iterator[Change]:
    """接着记进一次已有的改动：隔了一次模型调用、换了线程、重启以后都行。撤那一次就连这里写的一起撤。
    那次改动已经撤了就报 InvalidInput，里面的写入一格也不会进去：连"撤销和这里的写入赶在一起"也拦得住。"""
    with novels.session(root, novel_id) as s:
        row = _row(s, change_id)
        if row.undone_by:
            raise InvalidInput(changelog.UNDONE)
        fields = ("id", "kind", "who", "summary", "target", "session_id", "turn_id", "created")
        change = Change(**{f: getattr(row, f) for f in fields})
    with _writing(root, novel_id, change):
        yield change


@contextmanager
def _writing(root: Path, novel_id: str, change: Change) -> Iterator[None]:
    before = (change.summary, change.target)
    try:
        with changelog.scope(change):
            yield
    except IntegrityError as exc:
        if changelog.UNDONE in str(exc):
            raise InvalidInput(changelog.UNDONE) from exc
        raise
    finally:
        now = (change.summary, change.target)
        if now != before:
            with suppress(NotFound), novels.session(root, novel_id) as s:  # 书在这期间被删了，没有可记的地方
                values = {"summary": change.summary, "target": change.target}
                s.execute(update(ChangeRecord).where(ChangeRecord.id == change.id).values(values))
        if change.by_hand:
            with suppress(NotFound), novels.session(root, novel_id) as s:
                page_edits.add(s, change.id, change.by_hand)


def apply_write(
    root: Path, novel_id: str, ref: str, new_text: str, who: str, *, summary: str = "", by_hand: ByHand | None = None
) -> str:
    """把一样东西的全文换成 new_text，算一次改动，返回它的 id。ref 和 who 先校验，非法时一个字也不写。"""
    refs.parse_ref(ref)
    authors.check_who(who)
    with file_lock:
        exists = refs.ref_exists(root, novel_id, ref)
        old = refs.read_ref(root, novel_id, ref) if exists else ""
        summary = summary or f"{'修改' if exists else '新建'}了 {ref}"
        with recording(root, novel_id, who=who, summary=summary, target=ref, by_hand=by_hand) as change:
            refs.write_ref(root, novel_id, ref, new_text, by_author=who == "user")
            # 写入会规整文本（卡正文去首尾空白等），标作者要按实际存下的内容
            written = refs.read_ref(root, novel_id, ref)
            authors.mark(root, novel_id, ref, written, who, old_text=old)
            with novels.session(root, novel_id) as s:  # 写的和原来一字不差时也留一行：返回的 id 总要找得到
                changelog.ensure_row(novels.raw_connection(s))
    return change.id


# ---- 撤、恢复 ----


class _Ask(Exception):
    """要先问作者：抛出来让整个事务退回。"""

    def __init__(self, kept: list[dict]) -> None:
        self.kept = kept


class _Fine(Exception):
    """只是看看：不用问，照样让整个事务退回。"""


def undo(root: Path, novel_id: str, change_id: str, *, confirm: bool = False) -> dict:
    """撤销一次改动。返回 {done, lost, kept}，后两个是清单（形状见 restore）：
    lost 是后来又改过、一撤就没了的；kept 是撤不回去、会留着的（比如新建的人物已经被别处用到）。
    draft_left 是撤的是「定下来」、可是卡上已经摆着别的草稿，原来那份没摆回来的卡（没有就没有这一格）。
    有任何一项而 confirm 为假时什么都不动，done 为假；confirm 为真照做，lost 里的也盖回去。撤完还能用 redo 恢复。
    路线图上的步要从后往前撤：这次加的步后来被另一次改动拿掉了，先撤那一次；恢复反过来。
    撤不了的（主要改的那样东西已经删了、还被别处用着、放不回去）报 InvalidInput，说清原因。"""
    return _reverse(root, novel_id, change_id, confirm, back=False)


def undo_together(
    root: Path, novel_id: str, change_ids: list[str], *, confirm: bool = False, look: bool = False
) -> dict | None:
    """几次改动一起撤，要么都撤、要么一格不动；change_ids 新的在前，返回值同 undo。
    要先问的，问的是全部几次的。look 是只看看会不会问：同 would_ask，不用问、撤不了都是 None，什么都不动。"""
    lost, kept, left = [], [], []
    try:
        with novels.session_with_files(root, novel_id):
            for change_id in change_ids:
                made = _reverse(root, novel_id, change_id, confirm, back=False)
                lost, kept = [*lost, *made["lost"]], [*kept, *made["kept"]]
                if not made["done"]:  # 接着往前撤，才知道还有没有别的要问；最后整个退回
                    made = _reverse(root, novel_id, change_id, True, back=False)
                left += made.get("draft_left", [])
            if look or (not confirm and (lost or kept)):
                raise _Fine
    except _Fine:
        return {"done": False, "lost": _once(lost), "kept": _once(kept)} if lost or kept else None
    except InvalidInput:
        if look:
            return None
        raise
    return {"done": True, "lost": [], "kept": _once(kept), **({"draft_left": left} if left else {})}


def _once(items: list[dict]) -> list[dict]:
    """几次都碰到的同一处只说一遍。"""
    return [x for n, x in enumerate(items) if x not in items[:n]]


def would_ask(root: Path, novel_id: str, change_id: str, *, back: bool = False) -> dict | None:
    """不带 confirm 去撤（back 是恢复）会先问作者的话，返回要问的那份（同 undo），不用问是 None。什么都不动。"""
    try:
        return _reverse(root, novel_id, change_id, False, back=back, look=True)
    except _Fine:
        return None
    except InvalidInput:  # 撤不了的由真撤的那一次说
        return None


def redo(root: Path, novel_id: str, change_id: str, *, confirm: bool = False) -> dict:
    """把撤销过的改动恢复回来，撤的时候盖掉的后来那些改动也一起回来。返回值同 undo。恢复之后又能撤。"""
    return _reverse(root, novel_id, change_id, confirm, back=True)


def take_back(root: Path, novel_id: str, change_ids: Iterable[str], *, summary: str) -> None:
    """把这几次改动写进去的拿出来，算一次新的改动。和撤销不同：不问，后来又动过的（点过头也算）留着，一条设定里动过一处就整条留着。
    已经撤了的、清理掉了的跳过。"""
    with recording(root, novel_id, who="ai", summary=summary), novels.session_with_files(root, novel_id) as (s, files):
        conn = novels.raw_connection(s)
        there = [change_id for change_id, undone in undone_in(s, change_ids).items() if not undone]
        entries = restore.untouched_since(conn, changelog.entries(conn, there))
        restore.put_back(conn, files, entries, again=True)


def _reverse(root: Path, novel_id: str, change_id: str, confirm: bool, *, back: bool, look: bool = False) -> dict:
    verb = "恢复" if back else "撤销"
    if changelog.is_open(change_id):
        raise InvalidInput(f"这次改动还没做完，做完或者停下来以后才能{verb}")
    try:
        with changelog.scope(None), novels.session_with_files(root, novel_id) as (s, files):
            conn = novels.raw_connection(s)
            row = _row(s, change_id)
            if back != bool(row.undone_by):
                raise InvalidInput("这次改动没有撤销过" if back else "这次改动已经撤销过了")
            if other := changelog.out_of_turn(conn, change_id, back=back):
                raise InvalidInput(
                    f"先{verb}{'前' if back else '后'}面那次「{card_names.shown(s, other)}」：两次动的是同样几步"
                )
            # 撤销自己也记成一次改动；恢复就是把那次撤销倒回去，倒完它就没用了
            taken_back = None if back else Change(UNDO, "user", f"撤销：{row.summary}", row.target)
            source = row.undone_by if back else change_id
            entries = changelog.entries(conn, [source])
            stages = [e["key"]["id"].strip("'") for e in entries if e["tbl"] == "stages" and e["op"] == "i"]
            before = route.numbered(s, stages)
            numbers = timeline.Timeline(s)  # 清单里说的是第几章，要按撤之前算
            with changelog.scope(taken_back):
                if taken_back:
                    changelog.ensure_row(conn)
                tables = {e["tbl"] for e in entries}
                with (
                    drafts.restoring(s, entries, again=back) as left,
                    timeline.anchored(s, tables),
                    route.steady(s, tables) as notes,
                ):
                    kept = restore.put_back(conn, files, entries, overwrite=confirm, again=back)
                blocked = next((k for k in kept if k["reason"] == restore.BUILT_ON), None)
                kept += notes
            kept = restore.named(conn, files, kept, entries, numbers.number)
            if blocked:
                raise InvalidInput(f"不能{verb}：阶段「{blocked['name']}」{blocked['reason']}，先撤后面的")
            route.tell_what_stays(s, kept, before)
            _check_target(row.target, kept, verb)
            if kept and not confirm:
                raise _Ask(kept)
            if look:
                raise _Fine
            undone_by = taken_back.id if taken_back else ""
            conn.execute("UPDATE changes SET undone_by = ? WHERE id = ?", (undone_by, change_id))
            if back:
                changelog.forget(conn, [source])
            return {"done": True, "lost": [], "kept": kept, **({"draft_left": left} if left else {})}
    except _Ask as ask:
        lost = [k for k in ask.kept if k["reason"] == restore.CHANGED]
        return {"done": False, "lost": lost, "kept": [k for k in ask.kept if k not in lost]}


def _check_target(target: str, kept: list[dict], verb: str) -> None:
    """主要改的那样东西动不了，撤别的就没有意义：整个不撤。"""
    where = change_names.row_of(target)
    for k in kept:
        if where == (k["table"], k["key"]) and k["reason"] != restore.CHANGED:
            what = f"{k['label']}「{k['name']}」" if k["name"] else f"原来的{k['label']}"
            by = f"（{k['by']}）" if k.get("by") else ""
            raise InvalidInput(f"不能{verb}：{what}{k['reason']}{by}")


# ---- 查 ----


def _row(s: Session, change_id: str) -> ChangeRecord:
    row = s.get(ChangeRecord, change_id)
    if row is None or row.kind in (TURN, UNDO):
        raise NotFound("找不到这次改动，可能太早，已经清理掉了")
    return row


def read_changes(root: Path, novel_id: str, limit: int = 20) -> list[dict]:
    """最近的改动 [{change_id, time, who, kind, ref, summary, undone}]，新到旧，撤销也列在内。"""
    with novels.session(root, novel_id) as s:
        rows = s.scalars(
            select(ChangeRecord).where(ChangeRecord.kind != TURN).order_by(ChangeRecord.created.desc()).limit(limit)
        ).all()
        return [
            {
                "change_id": r.id,
                "time": r.created,
                "who": r.who,
                "kind": r.kind,
                "ref": r.target,
                "summary": card_names.shown(s, r.summary),
                "undone": bool(r.undone_by),
            }
            for r in rows
        ]


def last_done(root: Path, novel_id: str, kind: str, target: str) -> str | None:
    """最近一次还没撤的、主要改 target 的这一类改动；没有（或已经清掉了）是 None。"""
    with novels.session(root, novel_id) as s:
        mine = (ChangeRecord.kind == kind, ChangeRecord.target == target, ChangeRecord.undone_by == "")
        return s.scalar(select(ChangeRecord.id).where(*mine).order_by(ChangeRecord.created.desc()).limit(1))


def undone_among(root: Path, novel_id: str, change_ids: Iterable[str]) -> dict[str, bool]:
    """{改动 id: 撤了没有}；已经清理掉、不能再撤的不在里面。"""
    with novels.session(root, novel_id) as s:
        return undone_in(s, change_ids)


def undone_in(s: Session, change_ids: Iterable[str]) -> dict[str, bool]:
    """同 undone_among，在调用方的事务里查。"""
    wanted = select(ChangeRecord.id, ChangeRecord.undone_by).where(ChangeRecord.id.in_(list(change_ids)))
    return {change_id: bool(undone_by) for change_id, undone_by in s.execute(wanted)}


def touched_cards(root: Path, novel_id: str, change_id: str) -> set[str]:
    """这次改动碰过哪些卡（含碰过它下面的章、阶段、步）：撤之前要查它们是不是正有活在干。"""
    with novels.session(root, novel_id) as s:
        found = set()
        for e in changelog.entries(novels.raw_connection(s), [change_id]):
            if e["op"] != "f" and e["tbl"] in ("cards", "chapters", "stages", "steps"):
                found.add((e["new"] or e["old"])["id" if e["tbl"] == "cards" else "card_id"].strip("'"))
        return found


def touched_chapters(root: Path, novel_id: str, change_id: str) -> set[str]:
    """这次改动碰过哪几章：章的记录，或它的正文。"""
    with novels.session(root, novel_id) as s:
        entries = changelog.entries(novels.raw_connection(s), [change_id])
    return {PurePosixPath(e["key"]).stem for e in entries if e["op"] == "f"} | {
        e["key"]["id"].strip("'") for e in entries if e["tbl"] == "chapters" and e["op"] != "f"
    }


# ---- 清理 ----


def prune(root: Path, novel_id: str, *, now: datetime | None = None) -> int:
    """删掉太早的改动记录，返回删了几次。留下：最近 KEEP_LATEST 次；KEEP_DAYS 天以内的；
    还在某个对话里显示着的（对话没删，分叉抄过去的也算）。清掉的只是不能再撤，书的内容不动。"""
    cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=KEEP_DAYS)).isoformat(timespec="microseconds")
    with novels.session(root, novel_id) as s:
        latest = select(ChangeRecord.id).order_by(ChangeRecord.created.desc()).limit(KEEP_LATEST)
        old = s.execute(
            select(ChangeRecord.id, ChangeRecord.turn_id, ChangeRecord.undone_by).where(
                ChangeRecord.created < cutoff,
                ChangeRecord.kind != UNDO,  # 撤销跟着它撤的那次走
                ChangeRecord.id.not_in(latest),
                ChangeRecord.session_id.not_in(select(ChatSession.id)),
            )
        ).all()
        alive = list(s.scalars(select(ChatSession.id))) if old else []
    shown = {token for i in alive for token in _TOKEN.findall(transcript.raw_text(root, novel_id, i))}
    gone = [row for row in old if row.id not in shown and row.turn_id not in shown]
    doomed = [i for row in gone for i in (row.id, row.undone_by) if i]
    if not doomed:
        return 0
    with novels.session(root, novel_id) as s:
        changelog.forget(novels.raw_connection(s), doomed)
    return len(gone)
