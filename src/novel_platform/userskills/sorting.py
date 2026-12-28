"""作者装 Skill 时没选分类的，装好以后在后台请 AI 归进一类，顺带判它用在哪几步。问不成、答得不合格都不报错，
就留在「未分类」、当全程都用。

只把名字和「什么时候用」发给模型。等 AI 的时候作者自己改了分类，以他的为准（见 Shelf.sort_into）。
"""

import logging
import re
import threading
from collections.abc import Callable

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import AgentOutputError, NovelPlatformError
from novel_platform.llm.client import ask
from novel_platform.llm.context import bulleted
from novel_platform.llm.parsing import Reply, read_reply
from novel_platform.userskills import reading, roles
from novel_platform.userskills.reading import Found
from novel_platform.userskills.store import ALL, NO_CATEGORY, Shelf, builtin_categories, same_name

_NEW_NAME = re.compile(r"\w{2,6}")  # 新起的名字
_QUOTES = "「」『』\"'“”"
_log = logging.getLogger(__name__)


class _Sorted(Reply):
    category: str = ""
    use: str = ""


class Sorter:
    def __init__(self, shelf: Shelf, model: Callable[[], BaseChatModel]) -> None:
        self._shelf, self._model = shelf, model
        self._turn = threading.Lock()  # 一个一个来：后一个看得到前一个新起的分类，不会起两个意思一样的

    def add(self, found: Found, when: str, category: str = "", from_where: str = "") -> dict:
        """同 Shelf.add，马上返回。新装的、又没有分类的，另起一个线程去归。"""
        before = {x["id"] for x in self._shelf.listing()}
        made = self._shelf.add(found, when, category, from_where)
        if made["category"] == NO_CATEGORY and made["id"] not in before:
            self._shelf.wait_for_sorting(made["id"])
            threading.Thread(target=self._sort, args=(made,), name="归类 Skill", daemon=True).start()
        return made

    def _sort(self, skill: dict) -> None:
        try:
            with self._turn:
                self._shelf.sort_into(skill["id"], *self._ask(skill))
        except NovelPlatformError as exc:
            _log.info("Skill 没归成类：%s", exc)
        except Exception:  # noqa: BLE001 在后台，哪一种错都不该留下「正在归类」
            _log.warning("Skill 没归成类", exc_info=True)
        self._shelf.stop_sorting(skill["id"])

    def _ask(self, skill: dict) -> tuple[str, str]:
        there = list(dict.fromkeys([*builtin_categories(), *self._shelf.categories()]))
        there = [x for x in there if x != NO_CATEGORY]
        text = (
            f"## 名字\n{reading.one_line(skill['name'])}\n\n## 什么时候用\n{reading.one_line(skill['when'])}"
            f"\n\n## 现有的分类\n{bulleted(there)}"
        )
        return ask(self._model(), "skill_category", text, lambda reply: _sorted(reply, there), block="Skill 归类")


def _sorted(reply: str, there: list[str]) -> tuple[str, str]:
    """(分类, 用在哪)。用在哪写得不对就是空的，不为它丢掉分类。"""
    said = read_reply(_Sorted, reply, "归类的回复")
    use = reading.one_line(said.use).strip(_QUOTES)
    return _category(said.category, there), use if use in roles.USES else ""


def _category(said: str, there: list[str]) -> str:
    """现有的那一个，或一个合格的新名字。"""
    said = reading.one_line(said).strip(_QUOTES)
    names = (said, said.removesuffix("类"))
    if known := next((x for x in there if any(same_name(x, name) for name in names)), None):
        return known
    if not _NEW_NAME.fullmatch(said) or said in (ALL, NO_CATEGORY):
        raise AgentOutputError(f"「{said}」不能当分类的名字")
    return said
