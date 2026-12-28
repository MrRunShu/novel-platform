"""一本书加载了哪几个 Skill：谁加载的都一样，归这本书，一直带着，直到作者去掉。

每一次模型调用带哪几个、怎么说，都由这里交出去的 Offer 定，见 offer.py。装着什么在 store，这本书加载了什么在 storage/bookskills。
认是不是同一个：先比 id，装着的里面没有这个 id 了再比名字，删了重装的接得回来，去掉过的也还是去掉的。
"""

import threading
from collections.abc import Callable, Collection, Iterable
from pathlib import Path

from novel_platform.errors import NotFound
from novel_platform.storage import bookskills
from novel_platform.storage.bookskills import AI, AUTHOR, AUTO, SELF_MOST
from novel_platform.userskills.offer import MOST, Offer
from novel_platform.userskills.store import Shelf, same_name

__all__ = ["AI", "AUTHOR", "AUTO", "SELF_MOST", "BookSkills"]

Tell = Callable[[str, str, dict], bool]  # (书, 事件名, 内容) -> 说出去了没有，见 ChatManager.tell
_OFF, _GONE, _DROPPED = "停用了", "删掉了", "从这本书去掉了"


class BookSkills:
    """要写库，别在这本书的会话里面调。"""

    def __init__(self, root: Path, shelf: Shelf, tell: Tell = lambda *_: False) -> None:
        self.shelf = shelf
        self._root, self._tell = root, tell
        self._saying = threading.Lock()  # 几件活同时发现用不了，只说一次

    def offer(self, novel_id: str, taken: Iterable[dict] = (), *, quiet: bool = False) -> Offer:
        """干一件事时带上的，交给 ask。taken 见 Offer。加载了、现在用不了的，在对话里跟作者说一次；
        quiet 是只算一算：什么都不说、不记。"""
        rows = self.rows(novel_id)  # 清单坏了在这里就报错
        if not quiet:
            self._follow(novel_id, rows)
            self.say_lost(novel_id, [x for x in rows if x["why"] and not x["dropped"]])
        return Offer(self, novel_id, taken, quiet=quiet)

    # ---- 看 ----

    def rows(self, novel_id: str) -> list[dict]:
        """加载过的，先加载的在前 [{key 表里记的 id, id 现在的 id, name 现在的名字, by, dropped 作者去掉了, told,
        why 现在为什么用不了，用得了是空串, skill 装着的那一份，同 Shelf.listing 的一项，没有是 None}]。"""
        listed, stored = self.shelf.listing(), bookskills.rows(self._root, novel_id)
        free = [x for x in listed if x["id"] not in {y["id"] for y in stored}]
        out = []
        for x in stored:
            skill = _matching(listed, free, x)
            why = _GONE if skill is None else "" if skill["on"] else _OFF
            now = {"id": skill["id"], "name": skill["name"]} if skill else {}
            out.append({**x, "key": x["id"], **now, "skill": skill, "why": why})
        return out

    def listing(self, novel_id: str) -> list[dict]:
        """给页面的 [{id, name 现在的名字, use 用在哪, by 谁加载的, why 现在为什么用不了，用得了是空串}]。"""
        return [
            {**{k: x[k] for k in ("id", "name", "by", "why")}, "use": x["skill"]["use"] if x["skill"] else ""}
            for x in self.rows(novel_id)
            if not x["dropped"]
        ]

    def sort_out(self, novel_id: str, picked: Iterable[dict]) -> tuple[list[dict], list[dict]]:
        """以前指定过、用过的几个 [{id, name}]，分成 (现在还能用的，同 Shelf.listing 的一项, 用不了的 [{id, name, why}])。
        作者从这本书去掉的也算用不了。"""
        listed, gone = self.shelf.listing(), [x for x in self.rows(novel_id) if x["dropped"]]
        good, lost = {}, []
        for x in picked:
            skill = _matching(listed, listed, x)
            if any(x["id"] in (y["key"], y["id"]) or (skill and skill["id"] == y["id"]) for y in gone):
                why = _DROPPED
            else:
                why = _GONE if skill is None else "" if skill["on"] else _OFF
            if why:
                lost.append({"id": x["id"], "name": skill["name"] if skill else x.get("name", ""), "why": why})
            else:
                good[skill["id"]] = skill
        return list(good.values()), lost

    # ---- 改 ----

    def load(self, novel_id: str, skill_id: str, by: str) -> bool:
        """从现在起归这本书，返回加上了没有。停用、删掉的抛 InvalidInput。作者（by 是 AUTHOR）加的没有上限，去掉过的也加得回来；
        别的合起来最多 SELF_MOST 个，作者去掉过的加不回来。"""
        found, rows = self.shelf.pick(skill_id), self.rows(novel_id)
        key = next((x["key"] for x in rows if x["id"] == found["id"]), found["id"])
        done = bookskills.load(self._root, novel_id, key, found["name"], by)
        if done:
            self.shelf.touch(found["id"])
        return done

    def load_fitting(self, novel_id: str, kinds: Collection[str]) -> None:
        """软件按题材自动带：分类属于 kinds 的，头几个加载上。这本书已经有的、作者去掉过的都算在数里，不另补。
        以前按别的题材自动带的先拿掉；作者点过名的已经算他加的，不动。"""
        rows, old = self.rows(novel_id), []
        for x in rows:
            if x["by"] == AUTO and not x["dropped"] and (x["skill"] or {}).get("category") not in kinds:
                old.append(x["key"])
        if old:
            bookskills.forget(self._root, novel_id, old)
        known = {x["id"] for x in rows if x["key"] not in old}
        fitting = [x for x in self.shelf.enabled() if x["category"] in kinds]
        new = [x for x in fitting if x["id"] not in known]
        for x in self.shelf.lately(new)[: max(0, MOST - (len(fitting) - len(new)))]:
            self.load(novel_id, x["id"], AUTO)

    def drop(self, novel_id: str, skill_id: str) -> None:
        """作者去掉它：不再带，软件和 AI 都不能再加回来。"""
        found = next((x for x in self.rows(novel_id) if x["id"] == skill_id and not x["dropped"]), None)
        if found is None:
            raise NotFound("这本书没有在用这个 Skill")
        bookskills.drop(self._root, novel_id, found["key"])

    def _follow(self, novel_id: str, rows: list[dict]) -> None:
        """记下现在的 id 和名字：以后那一份删掉了，还说得出、认得出是哪一个。"""
        before = {x["id"]: x["name"] for x in bookskills.rows(self._root, novel_id)}
        moved = {x["key"]: (x["id"], x["name"]) for x in rows if x["skill"] and before.get(x["id"]) != x["name"]}
        if moved:
            bookskills.follow(self._root, novel_id, moved)

    # ---- 用不了了，跟他说 ----

    def say_lost(self, novel_id: str, lost: list[dict]) -> None:
        """lost 每项 {id, name, why}。这本书加载过的，同一个原因只说一次；没有对话可说的，留着下次说。"""
        if not lost:
            return
        with self._saying:
            rows = self.rows(novel_id)
            for x in lost:
                row = _row_of(rows, x["id"])
                if row and row["told"] == x["why"]:
                    continue
                said = self._tell(novel_id, "skill_off", {"names": [x["name"]], "why": x["why"]})
                if said and row:
                    bookskills.set_told(self._root, novel_id, {row["key"]: x["why"]})

    def note_told(self, novel_id: str, lost: list[dict]) -> None:
        """这几个别处已经跟他说过了。每项同 say_lost。"""
        rows = self.rows(novel_id)
        told = {row["key"]: x["why"] for x in lost if (row := _row_of(rows, x["id"]))}
        if told:
            bookskills.set_told(self._root, novel_id, told)

    def note_read(self, novel_id: str, skill_ids: Collection[str]) -> None:
        """这几个的全文真读出来了：说过用不了的，下次再用不了要重新说。"""
        told = {x["key"]: "" for x in self.rows(novel_id) if x["told"] and x["id"] in skill_ids}
        if told:
            bookskills.set_told(self._root, novel_id, told)


def _matching(listed: list[dict], free: list[dict], wanted: dict) -> dict | None:
    """wanted 是装着的哪一个：id 对得上的；没有这个 id 了，free 里同名的。"""
    return next((x for x in listed if x["id"] == wanted["id"]), None) or next(
        (x for x in free if same_name(x["name"], wanted.get("name", ""))), None
    )


def _row_of(rows: list[dict], skill_id: str) -> dict | None:
    return next((x for x in rows if skill_id in (x["key"], x["id"])), None)
