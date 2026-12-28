"""一本书加载了哪几个 Skill：谁加载的都一样，归这本书，一直带着，直到作者去掉。

每一次模型调用带哪几个、怎么说，都由这里交出去的 Offer 定，见 offer.py。装着什么在 store，这本书加载了什么在 storage/bookskills。
"""

from collections.abc import Callable, Collection, Iterable
from pathlib import Path

from novel_platform.errors import NotFound
from novel_platform.storage import bookskills
from novel_platform.storage.bookskills import AI, AUTHOR, AUTO
from novel_platform.userskills.offer import MOST, Offer
from novel_platform.userskills.store import Shelf

__all__ = ["AI", "AUTHOR", "AUTO", "BookSkills"]

Tell = Callable[[str, str, dict], bool]  # (书, 事件名, 内容) -> 说出去了没有，见 ChatManager.tell


class BookSkills:
    """要写库，别在这本书的会话里面调。"""

    def __init__(self, root: Path, shelf: Shelf, tell: Tell = lambda *_: False) -> None:
        self.shelf = shelf
        self._root, self._tell = root, tell

    def offer(self, novel_id: str, taken: Iterable[dict] = (), *, quiet: bool = False) -> Offer:
        """干一件事时带上的，交给 ask。taken 见 Offer。加载了、现在用不了的，在对话里跟作者说一次；quiet 是不说。"""
        listed = self.shelf.listing()  # 清单坏了在这里就报错
        if not quiet:
            on = {x["id"]: x["on"] for x in listed}
            lost = {x["id"]: "" if on.get(x["id"]) else self.shelf.why_not(x["id"]) for x in self.loaded(novel_id)}
            self.say_lost(novel_id, lost)
        return Offer(self, novel_id, taken)

    # ---- 看 ----

    def loaded(self, novel_id: str) -> list[dict]:
        """先加载的在前，停用、删掉的也在内 [{id, name, by, told}]。"""
        return [x for x in bookskills.rows(self._root, novel_id) if not x["dropped"]]

    def dropped(self, novel_id: str) -> set[str]:
        """作者去掉的那几个的 id：名单上也不列，不然 AI 又会翻。"""
        return {x["id"] for x in bookskills.rows(self._root, novel_id) if x["dropped"]}

    def listing(self, novel_id: str) -> list[dict]:
        """给页面的 [{id, name 现在的名字, use 用在哪, by 谁加载的, why 现在为什么用不了，用得了是空串}]。"""
        there = {x["id"]: x for x in self.shelf.listing()}
        return [
            {
                "id": x["id"],
                "name": there.get(x["id"], x)["name"],
                "use": there.get(x["id"], {}).get("use", ""),
                "by": x["by"],
                "why": self.shelf.why_not(x["id"]),
            }
            for x in self.loaded(novel_id)
        ]

    def usable(self, novel_id: str, picked: Iterable[dict]) -> list[dict]:
        """以前指定过的几个 [{id, name}]，现在还能用的。作者从这本书去掉的不算；停用、删掉的不算，跟他说一声。"""
        gone, out, lost = self.dropped(novel_id), [], {}
        for x in picked:
            if x["id"] in gone:
                continue
            if why := self.shelf.why_not(x["id"]):
                lost[x["id"]] = why
            else:
                out.append(x)
        self.say_lost(novel_id, lost)
        return out

    # ---- 改 ----

    def load(self, novel_id: str, skill_id: str, by: str) -> None:
        """从现在起归这本书。停用、删掉的抛 InvalidInput。作者去掉过的，by 是 AUTHOR 才加得回来，别的不动。"""
        found = self.shelf.pick(skill_id)
        bookskills.load(self._root, novel_id, found["id"], found["name"], by)
        self.shelf.touch(skill_id)

    def load_fitting(self, novel_id: str, kinds: Collection[str]) -> None:
        """软件按题材自动带：分类属于 kinds 的，头几个加载上。这本书已经有的、作者去掉过的都算在数里，不另补。"""
        fitting = [x for x in self.shelf.enabled() if x["category"] in kinds]
        known = {x["id"] for x in bookskills.rows(self._root, novel_id)}
        new = [x for x in fitting if x["id"] not in known]
        for x in self.shelf.lately(new)[: max(0, MOST - (len(fitting) - len(new)))]:
            self.load(novel_id, x["id"], AUTO)

    def drop(self, novel_id: str, skill_id: str) -> None:
        """作者去掉它：不再带，软件和 AI 都不能再加回来。"""
        if not bookskills.drop(self._root, novel_id, skill_id):
            raise NotFound("这本书没有在用这个 Skill")

    # ---- 用不了了，跟他说 ----

    def say_lost(self, novel_id: str, lost: dict[str, str]) -> None:
        """lost 是 {id: 为什么用不了，空是用得了}。同一个原因只说一次；没有对话可说的，留着下次说。"""
        rows = {x["id"]: x for x in self.loaded(novel_id)}
        news = {i: why for i, why in lost.items() if i in rows and rows[i]["told"] != why}
        said = {
            i: why
            for i, why in news.items()
            if not why or self._tell(novel_id, "skill_off", {"names": [rows[i]["name"]], "why": why})
        }
        self.note_lost(novel_id, said)

    def note_lost(self, novel_id: str, told: dict[str, str]) -> None:
        """这几个别处已经跟他说过了。"""
        if told:
            bookskills.set_told(self._root, novel_id, told)
