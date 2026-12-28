"""写一章时看得到的全部东西，只在这里挑：想、写、改都从 Material 拿，页面上看到的也是同一份。

给得要少。状态、资源、线、伏笔、卡纲都不给，要紧的已经讲在这一章的那段话里；秘密、以后的打算、备用的、没点头的，
在 setting_view 那里就挡掉了，这张卡后面才露面的由这里挡。名单和查全文用的是同一份挡过的设定。
"""

from collections.abc import Callable
from functools import cached_property
from pathlib import Path

from sqlalchemy.orm import Session

from novel_platform import recall
from novel_platform.llm.client import load_prompt
from novel_platform.llm.context import joined, section
from novel_platform.skills import library, retrieve
from novel_platform.skills.switches import derived_switches
from novel_platform.storage import (
    author_notes,
    book_style,
    chapterstore,
    deduction,
    novels,
    route,
    seeds,
    setting_view,
    timeline,
)
from novel_platform.storage import setting_fields as fields
from novel_platform.story_so_far import Recap
from novel_platform.writing.check import HARD_LIMIT, LENGTH

# 分段的标题
_TITLES = {
    "style": "文风",
    "skill": "写作技巧",
    "settings": "相关设定",
    "roster": "其他设定（每样一句话）",
    "so_far": "前情",
    "recalled": "前文里相关的原文",
    "previous": "上一章",
    "spec": "这次要写",
    "title": "章名",
    "story": "这一章要写的",
    "names": "这一章头一次出现的名字（作者点过头的，照着叫）",
    "end_state": "停在",
    "turning": "转折点怎么写",
    "thought": "你的打算",
    "asked": "作者对整本书的要求（和这一章有关的照着写）",
    "wishes": "作者对这张故事卡的要求（和这一章有关的照着写，后面才会发生的先不写）",
    "idea": "作者的要求",
}

_MOST_RECALLED = 14  # 一章最多攒几块前文，没实测过：给多了，写的人会忙着照应旧事
_RECALLED_ENOUGH = "前文已经够了，不再给你搜。照手上有的想。"


class Material:
    def __init__(
        self,
        root: Path,
        novel_id: str,
        card_id: str,
        chapter_id: str,
        *,
        idea: str = "",
        thought: str = "",
        looked: list[dict] = (),
        recalled: list[recall.Passage] = (),
        so_far: Recap | None = None,
    ) -> None:
        """idea 是作者这次的要求；thought、looked 是动笔前想好的打算、
        那时查过全文的设定 [{ref, name}]；recalled 是那时搜到的前文。
        so_far 是前面的剧情；不给的话只能要别的几段，要到它时报错，不悄悄漏掉。"""
        self._book, self._card_id = (root, novel_id), card_id
        self.idea, self.thought, self.looked = idea, thought, list(looked)
        self.recalled = list(recalled)
        self._so_far = so_far
        self.chapter = chapterstore.read_card_chapter(root, novel_id, card_id, chapter_id)
        with novels.session(root, novel_id) as s:
            self._route = route.look(s, card_id)
            self._withheld = self._route.withheld(chapter_id)
            self._needs = self._route.needs(chapter_id)
            mine = next(x["step_ids"] for x in self._route.chapters if x["id"] == chapter_id)
            self._turning = any(self._route.step(x)["turning"] for x in mine)
            self._style = book_style.text(s, novel_id)
            told = author_notes.told(s, author_notes.WANT, author_notes.NO)
            self._asked = "\n".join(f"- {label}：{x}" for label, x in told)
            self._wishes = "\n".join(f"- {x}" for x in deduction.wishes(s, card_id))
            self._settings = self._read_settings(s)
        names = chapterstore.read_work(root, novel_id, card_id, chapter_id)["names"]
        self._names = "\n".join(f"- {x['name']}{x['what'] and '：'}{x['what']}" for x in names)

    def _read_settings(self, s: Session) -> setting_view.Settings:
        """这一章开始时、写章看得到的设定。人物的各项只读给全文的那几个人的：全书的变化大半在那里。"""
        before = timeline.before_chapter(self.chapter["id"])
        return setting_view.read(s, setting_view.WRITE, before, self._chosen, hide=self._withheld)

    def look_up(self, names: list[str]) -> str:
        """名单上这几样的全文，和它们怎么变过来的。查过的，动笔时照样给全文。"""
        found = [x for x in self._settings.roster() if x["name"] in names]
        new = ({"ref": x["ref"], "name": x["name"]} for x in found)
        self.looked += [x for x in new if x not in self.looked]
        with novels.session(*self._book) as s:
            self._settings = self._read_settings(s)
        missing = [f"名单上没有「{x}」。" for x in names if x not in {y["name"] for y in found}]
        return "\n\n".join([*filter(None, [self._settings.text([x["ref"] for x in found], history=True)]), *missing])

    def look_back(self, queries: list[str], only: int = 0) -> str:
        """去前文里搜，返回这一回搜到的，给模型看。only 是只翻全书第几章，0 是前面都找。
        搜到过的，动笔时照样给；攒满了，先到的留着，后面的不要。"""
        here = self.chapter["id"]
        if only:
            last = self._previous_chapter
            if last and timeline.chapter_place(*self._book, last["id"]).chapter_no == only:
                return f"第 {only} 章就是上一章，材料里有全文。"
            if not recall.searchable(*self._book, here, only):
                return f"没有第 {only} 章，或者还没写到。"
        if len(self.recalled) >= _MOST_RECALLED:
            return _RECALLED_ENOUGH
        found = recall.find(*self._book, here, queries, only)
        new = [x for x in found if x not in self.recalled]
        kept = new[: _MOST_RECALLED - len(self.recalled)]
        self.recalled = sorted([*self.recalled, *kept], key=recall.place)
        shown = recall.render([x for x in found if x in self.recalled]) or "前文里没有搜到。"
        return joined(shown, _RECALLED_ENOUGH if len(kept) < len(new) else "")

    def gist(self) -> str:
        """这一章的大概，想去前文里问什么时看：前面的剧情只说大概，上一章也是；设定每样一句话，给了全文的也在内。"""
        return joined(
            section("名单（每样一句话）", "\n".join(_roster_line(x, self._previous) for x in self._settings.roster())),
            section(_TITLES["so_far"], self._recap().text()),
            self.text("story", "end_state"),
        )

    def so_far(self) -> str:
        """前面的剧情；上一章另外有全文，不再讲。"""
        last = self._previous_chapter
        return self._recap().text(without={last["id"]} if last else ())

    def _recap(self) -> Recap:
        if self._so_far is None:  # 这是代码写漏了，不是作者能改的
            raise RuntimeError("这份写章材料没有带前情：拼的时候要给 so_far")
        return self._so_far

    def sections(self, *keys: str) -> list[dict]:
        """[{key, title, text}]，空的不出现；keys 是只要哪几段，不给是全部。"""
        texts = {key: write() for key, write in self._texts().items() if not keys or key in keys}
        return [{"key": key, "title": _TITLES[key], "text": text} for key, text in texts.items() if text]

    def text(self, *keys: str) -> str:
        return joined(*(section(x["title"], x["text"]) for x in self.sections(*keys)))

    def for_writing(self) -> str:
        """动笔时给的。技巧不给：想的时候看过，用得上的已经化进打算里了。"""
        return self.text(*(key for key in _TITLES if key != "skill"))

    def snapshot(self) -> dict:
        """存在章上、给页面看的一份：{sections, withheld, is_last, skill_names, derived_switches}。withheld 是到这一章还不该露面的。"""
        return {
            "sections": self.sections(),
            "withheld": [{"ref": ref, "name": self._route.name(ref)} for ref in self._withheld],
            "is_last": self._is_last,
            "skill_names": [x.name for x in self._skills],
            "derived_switches": self._switches,
        }

    # ---- 各段 ----

    def _texts(self) -> dict[str, Callable[[], str]]:
        """每一段怎么写出来，按给模型的先后：垫底的材料在前，这一章要做的事离动笔最近。用到才算，搜技巧、读上一章都不便宜。"""
        chapter = self.chapter
        return {
            "style": lambda: "\n\n".join(filter(None, [self._style, load_prompt("writing_style").strip()])),
            "skill": lambda: library.render(self._skills),
            "settings": lambda: self._settings.text(self._chosen),
            "roster": lambda: "\n".join(
                _roster_line(x, self._previous) for x in self._settings.roster() if x["ref"] not in self._chosen
            ),
            "so_far": self.so_far,
            "recalled": lambda: recall.render(self.recalled),
            "previous": lambda: self._previous,
            "spec": lambda: f"{LENGTH}，最多不超过 {HARD_LIMIT}。",
            "title": lambda: chapter["title"],
            "story": lambda: chapter["story"].strip(),
            "names": lambda: self._names,
            "end_state": lambda: self.end_state,
            "turning": lambda: load_prompt("turning_write").strip() if self._turning else "",
            "thought": lambda: self.thought,
            "asked": lambda: self._asked,
            "wishes": lambda: self._wishes,
            "idea": lambda: self.idea,
        }

    @property
    def _chosen(self) -> list[str]:
        """给全文的：这一章要用的，和动笔前查过的。"""
        return [*self._needs, *(x["ref"] for x in self.looked)]

    @property
    def end_state(self) -> str:
        """作者改过那段话、还没重对上的，旧的停在哪不作数。"""
        return self.chapter["end_state"].strip() if self.chapter["story_synced"] else ""

    @cached_property
    def _previous_chapter(self) -> dict | None:
        return previous(*self._book, self.chapter["id"])

    @property
    def _previous(self) -> str:
        return _whole(self._previous_chapter)

    # ---- 技巧 ----

    @property
    def _is_last(self) -> bool:
        return self._route.chapters[-1]["id"] == self.chapter["id"]

    @cached_property
    def _switches(self) -> list[str]:
        root, novel_id = self._book
        return derived_switches(
            book_chapter_no=timeline.chapter_place(root, novel_id, self.chapter["id"]).chapter_no,
            is_first=self.chapter["position"] == 1,
            is_last=self._is_last,
            tags=novels.get_meta(root, novel_id)["tags"],
            seeds=seeds.seeds_of_chapter(root, novel_id, self.chapter["id"]),
        )

    @cached_property
    def _skills(self) -> list[library.Skill]:
        """按这章有什么戏搜一次；用到时才搜，改稿不用这一份。"""
        fields = [
            ("这章有什么戏", "、".join(self._switches)),
            ("章纲", self.chapter["story"]),
            ("停在", self.end_state),
        ]
        tags = novels.get_meta(*self._book)["tags"]
        return retrieve.find(retrieve.make_query("写章", tags=tags, fields=fields))


def _roster_line(x: dict, before: str) -> str:
    """before 是上一章：那里在场的人多半还在，标出来，要写到他就去查全文。"""
    here = "，上一章在场" if x["ref"].startswith(f"{fields.PERSON}:") and x["name"] in before else ""
    return f"- {x['name']}（{x['kind']}{here}）" + (f"：{x['line']}" if x["line"] else "")


def _whole(chapter: dict | None) -> str:
    return f"{chapter['title']}\n\n{chapter['body'].strip()}" if chapter else ""


def previous(root: Path, novel_id: str, chapter_id: str) -> dict | None:
    """故事里排在这一章前面、最近写完的一章。"""
    return timeline.written_before(root, novel_id, chapter_id)[0]
