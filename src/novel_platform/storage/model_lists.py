"""各家有哪些模型、查到过的模型资料。和设置放在一起，单独一个文件；第一次要用时才读。

丢了只是再问、再查一次，所以文件坏了、没有都当没有，写不进去也不报错。
"""

import logging
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from novel_platform.storage import files

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Listed:
    """一个模型和它的资料。None 是不知道。"""

    name: str
    context: int | None = None  # 最多能输入多少 token
    efforts: tuple[str, ...] | None = None  # 能选的思考强度；空是不能选
    default_effort: str = ""  # 没选时实际是哪一档；空是不知道


_Models = dict[str, dict[str, Listed]]  # 服务商 -> 模型名 -> 模型


@dataclass(frozen=True)
class _Saved:
    listed: _Models = field(default_factory=dict)  # 服务商自己列的
    looked_up: _Models = field(default_factory=dict)  # 从各家的库里查到的


_FILE = TypeAdapter(_Saved)


class ModelLists:
    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()
        self._saved: _Saved | None = None  # None 是还没读

    def listed(self, provider: str) -> Mapping[str, Listed]:
        """上次问到的清单，按服务商给的先后；没问过是空的。"""
        return self._now().listed.get(provider, {})

    def looked_up(self, provider: str) -> Mapping[str, Listed]:
        """查到过的资料。"""
        return self._now().looked_up.get(provider, {})

    def put_listed(self, provider: str, models: Iterable[Listed]) -> None:
        """换掉这一家的清单。"""
        with self._lock:
            now = self._read()
            self._write(_Saved({**now.listed, provider: {m.name: m for m in models}}, now.looked_up))

    def add_looked_up(self, provider: str, models: Iterable[Listed]) -> None:
        with self._lock:
            now = self._read()
            merged = {**now.looked_up.get(provider, {}), **{m.name: m for m in models}}
            self._write(_Saved(now.listed, {**now.looked_up, provider: merged}))

    def _now(self) -> _Saved:
        with self._lock:
            return self._read()

    def _read(self) -> _Saved:
        if self._saved is None:
            try:
                self._saved = _FILE.validate_python(files.read_json(self._path) or {})
            except ValidationError:
                self._saved = _Saved()
        return self._saved

    def _write(self, new: _Saved) -> None:
        self._saved = new
        try:
            files.write_json(self._path, _FILE.dump_python(new, mode="json"))
        except OSError:
            _log.warning("模型清单没存下，下次启动会再问", exc_info=True)
