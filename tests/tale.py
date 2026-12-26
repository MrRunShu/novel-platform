"""一本书、一张卡、一个会讲故事的假模型：推演、阶段卡、卷纲、故事线的测试都在它上面做。用 conftest 里的 tale 取。"""

import sqlite3

import builders
from conftest import PLAN_GUIDE
from fake_models import FakeModels
from fake_story import Teller

from novel_platform import deduce
from novel_platform.deduce import Answer
from novel_platform.service import Service
from novel_platform.storage import characters, issues, novels, route, setting_view, timeline
from novel_platform.storage import setting_changes as sc

AIMS = {"opening": "身无分文，被赶下船", "endpoint": "站在对岸", "pace": "轻松"}


class Tale:
    """一本书、一张空卡、主角开场有 30 枚银币。"""

    def __init__(self, root, teller: Teller) -> None:
        self.root, self.teller = root, teller
        self.nid = builders.book(root)
        self.card = builders.card(root, self.nid, body="# 过江\n他要过江")
        self.hero = builders.character(root, self.nid, "岑野", tier="主角", intro="摆渡的")
        with self.session() as s:
            characters.add_item(s, self.hero.partition(":")[2], "资源", "银币", sc.OPENING, unit="枚", delta=30)
        self.open()

    def open(self) -> None:
        """开（或重开）软件。"""
        self.models = FakeModels(lambda: self.teller)
        self.svc = Service(self.root, self.models, plan_guide=PLAN_GUIDE)
        self.svc.jobs.on_done = self.svc.chat.report  # 只看推演：完全不问的推完不接着分章

    def session(self):
        return novels.session(self.root, self.nid)

    def wait(self, job: dict) -> dict:
        assert self.svc.jobs.wait(job["id"], 30), "一直没停"
        return self.svc.jobs.read(self.nid, job["id"])

    def push(self, mode="auto", **kw) -> dict:
        return self.wait(deduce.start(self.svc, self.nid, self.card, mode=mode, aims=AIMS, **kw))

    def reroute(self, n: int, back: int | None = None, mode="auto", **kw) -> dict:
        ids = [x["id"] for x in self.steps]
        kw |= {"rejoin_id": ids[back - 1]} if back else {}
        return self.wait(deduce.reroute(self.svc, self.nid, self.card, ids[n - 1], mode=mode, **kw))

    def answer(self, job: dict, key="", **kw) -> dict:
        return self.wait(
            deduce.answer(self.svc, self.nid, self.card, job["detail"]["question"]["id"], Answer(key, **kw))
        )

    def resume(self, **kw) -> dict:
        return self.wait(deduce.resume(self.svc, self.nid, self.card, **kw))

    def stop(self, job: dict) -> dict:
        self.svc.jobs.stop(self.nid, job["id"])
        return self.wait(job)

    @property
    def route(self) -> route.Route:
        with self.session() as s:
            return route.read(s, self.card)

    @property
    def steps(self) -> list[dict]:
        return self.route.steps

    @property
    def look(self) -> dict:
        return deduce.look(self.svc, self.nid, self.card)

    @property
    def account(self) -> dict:
        return self.look["run"]["account"]

    def issues(self, *, weak=False) -> list[dict]:
        with self.session() as s:
            return [x for x in issues.unsolved(s, self.card) if x["weak"] == weak]

    def settings(self) -> dict[str, bool]:
        """{设定、人物的名字: 还等着点头}"""
        with self.session() as s:
            found = setting_view.read(s, setting_view.AUTHOR, timeline.LATEST)
            return {x["name"]: x.get("pending", False) for x in [*found.entries, *found.people]}

    def dump(self) -> list:
        """书里会跟着撤销变的全部内容。"""
        conn = sqlite3.connect(self.root / self.nid / "book.db")
        try:
            names = [x for (x,) in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            skip = {"changes", "change_log", "jobs", "deductions", "file_token"}
            conn.execute("UPDATE books SET line_serial = 0")  # 发号用的，只增不减；不提交
            return [(x, sorted(map(repr, conn.execute(f'SELECT * FROM "{x}"')))) for x in names if x not in skip]
        finally:
            conn.close()
