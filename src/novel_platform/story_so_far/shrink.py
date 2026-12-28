"""把几份材料缩成一段。缩过的存在这本书的文件夹里，按给模型看的字认；整个文件随时可以删，用到时重缩。"""

import logging
import re
from collections.abc import Callable
from functools import partial
from hashlib import sha1
from pathlib import Path

from langchain_core.language_models import BaseChatModel

from novel_platform.errors import AgentOutputError, LLMError, ServiceDown
from novel_platform.llm import test_input
from novel_platform.llm.client import ask, load_prompt
from novel_platform.llm.context import clipped
from novel_platform.storage.files import file_lock, read_json, write_json

CACHE_NAME = ".story_so_far.json"
_ROLE = "story_so_far"
_KEPT = 1000  # 最多存几段，满了先丢这次没用到的；这次用到的再多也都留着，不然每次都要重缩
_LOOSE = 1.5  # 比要的字数多出这么多还收
_SHORT = 0.2  # 不到要的字数的这么多，就是没好好缩：材料本来就短的不会拿来缩
_REFUSED = re.compile(
    r"\W*(很?抱歉|对不起，我|我(无法|不能|没办法)|无法(提供|协助|完成)|作为(一个|一名)?(AI|人工智能)|sorry|I('m| am) sorry|I can('t|not))",
    re.I,
)
_log = logging.getLogger(__name__)


class Shrinker:
    """这一次拼前情用的。服务用不了时不再一段一段去试，剩下的都当没缩成；只有这一段缩不成的，接着试下一段。"""

    def __init__(
        self,
        book: Path,
        model: BaseChatModel,
        total: int,
        tell: Callable[[int, int], None] | None,
        failed: set[str] | None,
    ) -> None:
        """total 是最多要缩几段，tell、failed 见 layers.read。"""
        self._path, self._model, self._total, self._tell = book / CACHE_NAME, model, total, tell
        self._failed = set() if failed is None else failed
        self._own = not test_input.adds_to(_ROLE)  # 开发时临时加了字缩出来的，不能混进书里
        self._known = _load(self._path) if self._own else {}
        self._used, self._nth, self._down = [], 0, False

    def __call__(self, parts: list[str], size: int) -> str | None:
        """缩成大约 size 个字；没缩成是 None。"""
        self._nth += 1
        told = "\n\n".join(f"### {n}\n{x}" for n, x in enumerate(parts, 1))
        user = f"## 材料\n\n{told}\n\n## 字数\n\n{size} 个字以内"
        key = sha1(f"{load_prompt(_ROLE)}\n{user}".encode()).hexdigest()
        self._used.append(key)
        if self._own and key not in self._known:
            self._known = _load(self._path) | self._known  # 别的活可能刚缩好
        if key in self._known or key in self._failed or self._down:
            return self._known.get(key)
        if self._tell:
            self._tell(self._nth, self._total)
        lenient = partial(_read, size=size, strict=False)
        try:
            text = ask(self._model, _ROLE, user, partial(_read, size=size), 1, block="前情", lenient=lenient)
        except (AgentOutputError, LLMError) as exc:  # 被叫停不在内，照样往外抛
            _log.warning("有一段前情没缩成，先用概述截短了顶着：%s", exc)
            if isinstance(exc, ServiceDown):
                self._down = True
            else:
                self._failed.add(key)
            return None
        self._known[key] = text
        if self._own:
            _change(self._path, lambda now: {**now, key: text})  # 缩好一段存一段：中途停了，缩过的不用重来
        return text

    def tidy(self) -> None:
        """拼完了叫一次：存得太多时，丢掉这次没用到的里最早的。"""
        if self._own and len(self._known) > _KEPT:
            _change(self._path, self._trimmed)

    def _trimmed(self, now: dict[str, str]) -> dict[str, str]:
        used = {x: now[x] for x in self._used if x in now}
        others = [x for x in now if x not in used]
        room = max(_KEPT - len(used), 0)
        return {x: now[x] for x in others[len(others) - room :]} | used if room < len(others) else now


def _read(reply: str, *, size: int, strict: bool = True) -> str:
    text = "".join(x.strip() for x in reply.splitlines())
    if len(text) < size * _SHORT:
        raise AgentOutputError(f"只写了 {len(text)} 个字，太短了，要写成 {size} 个字左右的一段话")
    if _REFUSED.match(text):
        raise AgentOutputError("要写的是缩好的剧情，不是别的话")
    if strict and len(text) > size * _LOOSE:
        raise AgentOutputError(f"写了 {len(text)} 个字，要在 {size} 个字以内")
    return clipped(text, int(size * _LOOSE))


def _load(path: Path) -> dict[str, str]:
    found = read_json(path)
    return {k: v for k, v in found.items() if isinstance(v, str)} if isinstance(found, dict) else {}


def _change(path: Path, change: Callable[[dict[str, str]], dict[str, str]]) -> None:
    """先读一遍再写：别的活同时缩的不会丢。"""
    try:
        with file_lock:
            write_json(path, change(_load(path)))
    except OSError:
        _log.warning("缩好的前情没有存下来：%s", path, exc_info=True)
