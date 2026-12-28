"""审核的几份测试共用的：一张卡、一个阶段，一章一章写下去；假模型能停在某一步。"""

import threading

import builders
from conftest import FakeChat, outline_reply, update_reply
from fake_models import FakeModels
from fastapi.testclient import TestClient
from pydantic import Field

from novel_platform import inbox
from novel_platform.app import create_app
from novel_platform.llm.client import load_prompt
from novel_platform.service import Service
from novel_platform.storage import changes, chapterstore, issues, novels, paragraphs, refs, reviews, route
from novel_platform.storage.models import Card, Chapter
from novel_platform.writing import review_record

BODY = "船家收了刀。\n\n小满在岸上唱歌。\n\n刀柄上刻着一个字。"


class Held(FakeChat):
    """第 nth 次轮到 role 时停住（reached 置位），等 release。sides 之外的也认。"""

    role: str = ""
    nth: int = 1
    reached: threading.Event = Field(default_factory=threading.Event)
    release: threading.Event = Field(default_factory=threading.Event)

    def _call(self, messages: list, stop=None, run_manager=None, **kwargs) -> str:
        if self.role and messages[0].content.startswith(load_prompt(self.role)):
            self.nth -= 1
            if self.nth == 0:
                self.reached.set()
                self.release.wait(20)
        return super()._call(messages, stop, run_manager, **kwargs)


def revised(*paragraphs_: tuple[int, str]) -> str:
    """改稿的回复：第几段改成什么。"""
    return "照说的改。\n" + "\n".join(f"【第 {n} 段】\n为什么：顺过来\n{text}\n" for n, text in paragraphs_)


class Book:
    def __init__(self, root, model=None, **sides) -> None:
        self.root = root
        self.model = model or Held(responses=[])
        self.model.sides |= {
            "chapter_outline": outline_reply("他过了河。"),
            "chapter_write": f"# 过河\n\n{BODY}",
            "chapter_update": update_reply(),
            "chapter_revise": revised((2, "小满在岸上发呆。")),
            **sides,
        }
        self.nid = builders.book(root)
        self.card = builders.card(root, self.nid)
        self.at = root, self.nid, self.card
        self.open()
        self.stage = self.do(route.add_stage, self.card, {"name": "过江", "goal": "把货送过河"}, route.USER)

    def open(self) -> None:
        """开（或重开）软件。"""
        self.svc = Service(self.root, FakeModels(lambda: self.model))
        self.client = TestClient(create_app(self.svc))

    def do(self, act, *args, **kw):
        return builders.do(self.root, self.nid, act, *args, **kw)

    def call(self, method: str, path: str, body: dict | None = None, status: int = 200):
        got = self.client.request(method, f"/api/novels/{self.nid}{path}", json=body)
        assert got.status_code == status, got.text
        return got.json()

    def wait(self) -> None:
        builders.finish_jobs(self.svc, self.nid)

    # ---- 写 ----

    def plan(self, event: str = "过河", *, stage: str | None = None, ends_stage: bool = False, **cells) -> str:
        """卡末尾定一章，写 event 这件事；cells 是 StepCells 的几格。"""
        chapter = builders.planned_chapter(*self.at)

        def act(s) -> None:
            step = route.add_step(s, stage or self.stage, {"event": event, **cells}, route.USER, changes=[])
            route.set_chapters(s, self.card, {chapter: [step]})
            s.get_one(Chapter, chapter).ends_stage = ends_stage

        self.do(act)
        return chapter

    def write(self, event: str = "过河", *, wait: bool = True, **more) -> str:
        """定一章、写完它；wait 为假时不等审核。"""
        chapter = self.plan(event, **more)
        job = builders.start_write(self.svc, self.nid, self.card)
        assert self.svc.jobs.wait(job["id"], 20)
        assert self.svc.jobs.read(self.nid, job["id"])["state"] == "done"
        if wait:
            self.wait()
        return chapter

    def done(self, n: int) -> list[str]:
        """n 章已经写好的（作者自己写的，不调模型）。"""
        chapters = [self.plan(f"第{i + 1}件事") for i in range(n)]
        for i, chapter in enumerate(chapters):
            chapterstore.write_chapter_partial(*self.at, f"章{i + 1}", f"第{i + 1}章的正文。", chapter_id=chapter)
            chapterstore.finish_chapter(*self.at, chapter, f"章{i + 1}", f"第{i + 1}章的正文。")
        return chapters

    def finish_card(self) -> None:
        with novels.session(self.root, self.nid) as s:
            s.get_one(Card, self.card).finished = True

    # ---- 看 ----

    def body(self, chapter: str) -> str:
        return chapterstore.read_chapter(self.root, self.nid, chapter)["body"]

    def paragraph(self, chapter: str, n: int) -> str:
        return paragraphs.split(self.body(chapter))[n]

    def chapter(self, chapter: str) -> dict:
        return chapterstore.read_chapter(self.root, self.nid, chapter)

    def rounds(self, chapter: str) -> list[dict]:
        return chapterstore.read_work(*self.at, chapter)["rounds"]

    def reviews(self) -> list[dict]:
        return review_record.of_card(self.svc, self.nid, self.card)

    def spans(self) -> list[tuple[str, list[str]]]:
        return [(x["why"], x["chapter_ids"]) for x in self.do(reviews.listing, self.card)]

    def job(self) -> dict:
        """最近一件审核。"""
        return [x for x in self.svc.jobs.snapshot(self.nid)["jobs"] if x["kind"] == "review"][-1]

    def items(self, kind: str = "") -> list[dict]:
        return [x for x in inbox.listing(self.svc, self.nid, self.card) if x["id"].startswith(kind)]

    def act(self, item: dict, key: str, status: int = 200, **body) -> dict:
        done = self.call("POST", f"/inbox/{item['id']}/act", {"key": key, **body}, status)
        self.wait()
        return done

    def issues(self) -> list[dict]:
        return self.do(issues.unsolved, self.card)

    def last_change(self, summary: str) -> str:
        rows = changes.read_changes(self.root, self.nid)
        return next(x["change_id"] for x in rows if x["summary"].startswith(summary) and not x["undone"])

    def edit(self, chapter: str, old: str, new: str) -> None:
        """作者自己改正文的一处。"""
        text = refs.read_ref(self.root, self.nid, refs.chapter_ref(chapter))
        changes.apply_write(self.root, self.nid, refs.chapter_ref(chapter), text.replace(old, new), "user")

    def shape(self) -> dict:
        """图和章现在的样子，比对撤得干不干净用。"""
        found = self.do(route.look, self.card)
        chapters = chapterstore.read_card_chapters(*self.at, statuses=chapterstore.CHAPTER_STATUSES)
        drop = {"describe_dirty"}
        stages = [{k: v for k, v in x.items() if k not in drop} for x in found.stages]
        return {"stages": stages, "steps": found.steps, "map": found.chapters, "chapters": chapters}
