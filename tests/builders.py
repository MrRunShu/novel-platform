"""测试用的公共搭书函数。

为什么有它：存储函数的参数还会变（卡不再必须属于卷、人物分栏）。测试只说「要一本有两卷三卡的书」，怎么调存储函数
收在这里；参数变的时候改这一个文件，不用逐份改测试。

约定：第一个参数是数据目录 root（测试里就是 tmp_path），第二个是书 id，其余都有默认值；返回新对象的 id（字符串）。

    import builders

    nid = builders.book(tmp_path)                    # 空书，没有卷
    card = builders.card(tmp_path, nid)              # 卡，不属于任何卷，排在书下那一列的最后
    vol = builders.volume(tmp_path, nid)             # 新卷，排在书下那一列的最后
    card2 = builders.card(tmp_path, nid, vol, body="# 卡名\n卡纲")   # 要测卷里的卡，写明是哪一卷
    ch = builders.chapter(tmp_path, nid, card)       # 写完的一章
    todo = builders.planned_chapter(tmp_path, nid, card, story="这一章要写的")
    steps = builders.steps(tmp_path, nid, card, "桥断了", "上了船")      # 路线图上的几步，返回步 id
    who = builders.person(tmp_path, nid, "林默")      # 人物的 id；势力按名字找，没有就建
    line = builders.line(tmp_path, nid, "主线")
    seed = builders.seed(tmp_path, nid, "墙上的猎枪")
    place = builders.entry(tmp_path, nid, kinds.PLACE, "灰河镇", intro="一座小镇")   # 一条设定的引用
    hero = builders.character(tmp_path, nid, "岑野", tier="主角")                      # 一个人物的引用

    done = builders.write(svc, nid, card)            # 在后台写下一章并等它结束，看 done.state / done.text / done.done
    with builders.busy_card(svc, nid, card): ...     # 这张卡正有一件大活占着

卡默认不属于任何卷：书可以一卷都没有，这是平常的样子。测试要卷，就自己建卷、把卷传给 card。
"""

import threading
import time
from contextlib import ExitStack
from pathlib import Path

from sqlalchemy import select

from novel_platform.storage import (
    activity,
    cardstore,
    chapterstore,
    characters,
    deduction,
    entries,
    ids,
    kinds,
    lines,
    novels,
    proposals,
    route,
    seeds,
    setting_changes,
    setting_fields,
    shelf,
)
from novel_platform.storage.models import Chapter, Entry, Seed
from novel_platform.storage.timeline import Timeline
from novel_platform.writing.write_chapter import KIND as WRITE_KIND
from novel_platform.writing.write_chapter import start_writing


def book(root: Path, title: str = "测试书") -> str:
    """一本空书，没有卷。"""
    return novels.create(root, title)


def volume(root: Path, novel_id: str, name: str = "") -> str:
    """一卷，排在书下那一列的最后。"""
    return shelf.create_volume(root, novel_id, name)


def card(root: Path, novel_id: str, volume_id: str | None = None, body: str = "# 卡\n卡纲", **fields) -> str:
    """一张故事卡，排在那一列的最后。不说哪一卷就不属于任何卷。fields 原样交给 shelf.add_card（source、pending）。"""
    card_id = cardstore.new_card_id(root, novel_id)
    shelf.add_card(root, novel_id, card_id, body, volume_id=volume_id, **fields)
    return card_id


def chapter(root: Path, novel_id: str, card_id: str, body: str = "正文。", title: str = "章") -> str:
    """一章写完的正文，排在卡末。"""
    return add_card_chapter(root, novel_id, card_id, title, body)["id"]


def add_card_chapter(root: Path, novel_id: str, card_id: str, title: str, body: str, *, source: str = "self") -> dict:
    """同 chapter，返回 {id, position}。source 是谁写的：self 或 ai。"""
    chapter_id = _new_id(root, novel_id)
    done = (title, body, chapterstore.DONE, source)
    return {"id": chapter_id, "position": chapterstore._put_chapter(root, novel_id, card_id, chapter_id, *done)}


def write_partial(root: Path, novel_id: str, card_id: str, title: str, body: str) -> str:
    """写到一半的一章，排在卡末。"""
    chapter_id = _new_id(root, novel_id)
    chapterstore.write_chapter_partial(root, novel_id, card_id, title, body, chapter_id=chapter_id)
    return chapter_id


def chapter_place(root: Path, novel_id: str, chapter_id: str) -> tuple[str, int]:
    """(在哪张卡, 卡里第几章)。"""
    found = chapterstore.read_chapter(root, novel_id, chapter_id)
    return found["card_id"], found["position"]


def _new_id(root: Path, novel_id: str) -> str:
    with novels.session(root, novel_id) as s:
        return ids.new_id(s)


def planned_chapter(
    root: Path, novel_id: str, card_id: str, story: str = "", title: str = "", end_state: str = ""
) -> str:
    """一章还没写的，和 AI 分出来的一样：停在哪已经定了，重新分章会换掉它。排在卡末。要作者加的用 chapterstore.add_planned_chapter。"""
    chapter_id = chapterstore.add_planned_chapter(root, novel_id, card_id, title=title, story=story)["id"]
    with novels.session(root, novel_id) as s:
        row = s.get(Chapter, chapter_id)
        row.source, row.touched = "ai", []
        chapterstore.set_synced(s, chapter_id, end_state)
    return chapter_id


def endpoint(root: Path, novel_id: str, card_id: str, text: str) -> None:
    """作者给这张卡定的终点。"""
    do(root, novel_id, deduction.set_aims, card_id, {"endpoint": text})


def people_on(root: Path, novel_id: str, card_id: str, people: list[str]) -> None:
    """这张卡上记着的出场人物。"""
    with novels.session(root, novel_id) as s:
        cardstore.card_row(s, card_id).people = people


def waiting_in(root: Path, novel_id: str, chapter_id: str) -> list[dict]:
    """这一章名下等作者点头的（形状见 proposals.pending_items）。"""
    return do(root, novel_id, proposals.pending_items, [chapter_id])


def steps(root: Path, novel_id: str, card_id: str, *events: str | dict) -> list[str]:
    """在路线图最后加几步（没有阶段就先建一个），返回步 id。每步给一句出了什么事，或 {route.StepCells 的几格, changes, uses}。"""
    out = []
    with novels.session(root, novel_id) as s:
        found = route.read(s, card_id)
        stage = found.stages[-1]["id"] if found.stages else route.add_stage(s, card_id, {}, route.USER)
        for event in events:
            cells = {"event": event} if isinstance(event, str) else dict(event)
            more = {k: cells.pop(k) for k in ("changes", "uses") if k in cells}
            cells = {"choice": "想办法", "done": True, "result": f"{cells['event']}，过去了", **cells}
            out.append(route.add_step(s, stage, cells, route.AI, changes=more.pop("changes", []), **more))
    return out


def person(root: Path, novel_id: str, name: str = "林默", faction: str = "主角一方", body: str = "") -> str:
    """一个人物，返回 id（要引用用 character）。势力按名字找，没有就建；body 是身份和经历。"""
    with novels.session(root, novel_id) as s:
        found = s.scalar(select(Entry.id).where(Entry.kind_id == kinds.FACTION, Entry.name == faction))
        main = f"entry:{found or entries.create(s, kinds.FACTION, faction)}"
        return characters.create(s, name, main=main, identity=body)


def change(root: Path, novel_id: str, person_id: str, column: str, name: str, place: str, **more) -> str:
    """这个人的一样能力、状态、资源、关系从 place 起变成什么，返回这次变化的 id。place 是章 id 或 setting_changes.OPENING。"""
    with novels.session(root, novel_id) as s:
        return characters.record(s, person_id, column, name, place, **more)


def line(root: Path, novel_id: str, name: str = "主线", role: str = "") -> str:
    """一条线。"""
    return create_line(root, novel_id, name, role)["id"]


def create_line(root: Path, novel_id: str, name: str, role: str = "", **more) -> dict:
    """同 line，返回整条。more 原样交给 lines.new_line（state、used_in、color）。"""
    with novels.session(root, novel_id) as s:
        return lines.line_dict(lines.new_line(s, novel_id, name, role, **more))


def seed(root: Path, novel_id: str, what: str = "墙上的猎枪") -> str:
    """一笔只打算埋的伏笔。"""
    with novels.session(root, novel_id) as s:
        return seeds.new_seed(s, what).id


def entry(root: Path, novel_id: str, kind_id: str, name: str = "灰河镇", **cells) -> str:
    """一条设定，返回引用 "entry:<id>"。cells 原样交给 entries.create。"""
    with novels.session(root, novel_id) as s:
        return f"entry:{entries.create(s, kind_id, name, **cells)}"


def rule(s, entry_id: str, text: str, *, born: str | None = None, pending: bool = False) -> str:
    """一条小规则，返回它的 id。born 是从哪一章起才有；pending 是 AI 补的、等作者点头。"""
    if pending:
        made = entries._add_rule(s, entry_id, text)
        made.state = setting_fields.PENDING
        return made.id
    rule_id = entries.add_rule(s, entry_id, text)
    if born:
        setting_changes.add(s, f"rule:{rule_id}", setting_changes.BORN, born)
    return rule_id


def character(root: Path, novel_id: str, name: str = "岑野", **cells) -> str:
    """一个人物，返回引用 "person:<id>"。cells 原样交给 characters.create。"""
    with novels.session(root, novel_id) as s:
        return f"person:{characters.create(s, name, **cells)}"


def all_seeds(root: Path, novel_id: str) -> list[dict]:
    """全部伏笔的各格，先建的在前，打算埋的也在内。"""
    with novels.session(root, novel_id) as s:
        rows = s.scalars(select(Seed).order_by(Seed.created))
        return [{c.key: getattr(x, c.key) for c in Seed.__table__.columns} for x in rows]


def seed_places(root: Path, novel_id: str) -> list[dict]:
    """每笔伏笔现在排在哪 [{id, what, no, label, gone, at}]，按故事的先后。"""
    with novels.session(root, novel_id) as s:
        order, out = Timeline(s), []
        for x in s.scalars(select(Seed)):
            place = order.place_of(x)
            told = {"no": place.chapter_no, "label": place.label(), "gone": place.gone, "at": place.at}
            out.append({"id": x.id, "what": x.what, **told})
        return sorted(out, key=lambda x: x["at"])


def do(root: Path, novel_id: str, act, *args, **kw):
    """在一个事务里做一件收 Session 的事：do(root, nid, lines.remove, line)。"""
    with novels.session(root, novel_id) as s:
        return act(s, *args, **kw)


# ---- 后台活 ----

_JOB_SECONDS = 30  # 等一件活结束最多这么久：假模型下几十毫秒就完，等满就是卡死了


class Written:
    """一件写章的活结束后的样子：最后的那一行（job）和它从开始到结束发过的事件（events，[(事件名, 数据)]）。"""

    def __init__(self, job: dict, events: list[tuple[str, dict]]) -> None:
        self.job = job
        self.events = events

    @property
    def state(self) -> str:
        return self.job["state"]

    @property
    def error(self) -> str:
        return self.job["error"]

    @property
    def detail(self) -> dict:
        return self.job["detail"]

    @property
    def done(self) -> dict:
        """最后写完的那一章的结果。"""
        return self.detail["done"][-1]

    @property
    def rows(self) -> list[dict]:
        """这件活每一次变化后的整行，按先后。"""
        return [data for name, data in self.events if name == "job"]

    @property
    def steps(self) -> list[str]:
        """走过的步，按先后，相邻重复的只留一个。"""
        steps = [row["step"] for row in self.rows if row["step"]]
        return [step for n, step in enumerate(steps) if n == 0 or steps[n - 1] != step]

    @property
    def started(self) -> dict:
        """第一次进到「正在写」那一刻，说的是哪一章、什么模式、目标字数。"""
        row = next(row for row in self.rows if row["step"] == "writing")
        return {key: row["detail"][key] for key in ("chapter_id", "position", "mode", "target_words")}

    @property
    def titles(self) -> list[str]:
        """逐字输出里发过的章名（每章开头清空的那一次不算）。"""
        return [d["title"] for name, d in self.events if name == "live" and "title" in d and "chapter_id" not in d]

    @property
    def text(self) -> str:
        """逐字输出的正文。"""
        return "".join(data["text"] for name, data in self.events if name == "token")


def finish_jobs(svc, novel_id: str) -> None:
    """等这本书所有在跑的活结束，连它们做完以后接着起的（写完一段的审核、审完再审的）。"""
    for job in svc.jobs.snapshot(novel_id)["jobs"]:
        assert svc.jobs.wait(job["id"], _JOB_SECONDS), f"{job['label']}一直没结束"
    until = time.monotonic() + _JOB_SECONDS
    while svc.jobs.running(novel_id) or activity.busy(novel_id) or novel_id in activity.at_work():
        assert time.monotonic() < until, "有活一直没结束"
        time.sleep(0.005)


def _finish_reviews(svc, novel_id: str, card_id: str) -> None:
    """等这张卡的审核都结束。等的是线程：审完再问一次、接着起下一件，是在那件活结束以后做的。别的卡上的活不管。"""
    while True:
        mine = {f"job-{x['id']}" for x in svc.jobs.snapshot(novel_id)["jobs"] if x["owner_id"] == f"review:{card_id}"}
        threads = [x for x in threading.enumerate() if x.name in mine]
        if not threads:
            return
        for thread in threads:
            thread.join(_JOB_SECONDS)
            assert not thread.is_alive(), "审核一直没结束"


def retry_update(svc, novel_id: str, card_id: str, chapter_id: str) -> dict:
    """补一章没做完的更新，等它结束，返回 {proposed, error}。"""
    job = svc.retry_chapter_update(novel_id, card_id, chapter_id)
    assert svc.jobs.wait(job["id"], _JOB_SECONDS)
    done = svc.jobs.read(novel_id, job["id"])["detail"]["result"]
    return {k: done[k] for k in ("proposed", "error")}


def start_write(svc, novel_id: str, card_id: str, *, items=None, rest=False, auto=False, mode="new", **kw) -> dict:
    """开始写章，不等它，返回这件活。不给 items 就是写一章：mode、chapter_id、idea 说写哪一章、怎么写。"""
    clock = {key: kw.pop(key) for key in ("autosave_every", "clock") if key in kw}
    items = [{"mode": mode, **kw}] if items is None else items
    return start_writing(svc, novel_id, card_id, items, rest=rest, auto=auto, **clock)


def write(svc, novel_id: str, card_id: str, **kw) -> Written:
    """写章并等它结束，写完起的审核也等完（那是另一件活，不在返回的里面）。参数同 start_write。"""
    cursor = svc.jobs.snapshot(novel_id)["cursor"]
    job = start_write(svc, novel_id, card_id, **kw)
    assert svc.jobs.wait(job["id"], _JOB_SECONDS), "写章一直没结束"
    _finish_reviews(svc, novel_id, card_id)
    events = [event[1:] for event in svc.jobs.feed(novel_id).since(cursor)]
    final = next(row for row in svc.jobs.snapshot(novel_id)["jobs"] if row["id"] == job["id"])
    return Written(final, [(name, data) for name, data in events if data.get("id", data.get("job_id")) == job["id"]])


def stop_card(svc, novel_id: str, card_id: str) -> None:
    """点「停止」：叫停这张卡上正在干的活，不等它。"""
    holder = svc.jobs.holder(novel_id, card_id)
    if holder is not None:
        svc.jobs.stop(novel_id, holder["id"])


def busy_card(svc, novel_id: str, card_id: str, label: str = "写第 1 章") -> ExitStack:
    """让这张卡正有一件大活占着（默认装成在写章），返回时已经占上。用 with 包着，或者用完调 close() 放掉。"""
    stack = ExitStack()
    stack.enter_context(svc.jobs.hold(novel_id, card_id, WRITE_KIND, label))
    return stack
