"""作者装的写作 Skill 的路由：看清单、先看后装、改、删、开关。全软件一份，不在某本书下面。规矩在 userskills 包。

装分两步：look 把传来的、写的、链接上的读成几个，给作者看全文，不装；他点了再用回来的临时编号装其中一个。
"""

import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException

from novel_platform.api.common import Body, Svc
from novel_platform.errors import InvalidInput, NotFound
from novel_platform.userskills import links, reading, recommended, store
from novel_platform.userskills.reading import Found

router = APIRouter(prefix="/api/skills")

_KEPT_SECONDS = 600.0
_KEPT_MOST = 8  # 同时留着几份看过没装的，再多就扔最早的：每一份都占着内存
_WRAPPING = 1024 * 1024  # 表单本身的字也要占地方
_CELLS = ("name", "when", "body", "url", "recommended", "paths")


class Looked:
    """看过、还没装的几份，只在内存里留十分钟。"""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._kept: dict[str, tuple[float, list[Found], str]] = {}  # 临时编号 -> (什么时候过期, 读出来的, 从哪来)

    def keep(self, found: list[Found], from_where: str) -> str:
        token = uuid.uuid4().hex
        with self._lock:
            self._drop_old()
            while len(self._kept) >= _KEPT_MOST:
                del self._kept[next(iter(self._kept))]
            self._kept[token] = (self._clock() + _KEPT_SECONDS, found, from_where)
        return token

    def take(self, token: str, n: int) -> tuple[Found, str]:
        """第 n 个（从 1 数）和它从哪来。"""
        with self._lock:
            self._drop_old()
            kept = self._kept.get(token)
        if kept is None:
            raise InvalidInput("放得太久，已经过期了，请重新选一次")
        if not 1 <= n <= len(kept[1]):
            raise InvalidInput("没有这一个，请重新选一次")
        return kept[1][n - 1], kept[2]

    def _drop_old(self) -> None:
        now = self._clock()
        self._kept = {k: x for k, x in self._kept.items() if x[0] > now}


_looked = Looked()


# ---- 看 ----


@router.get("")
def list_skills(svc: Svc):
    """skills 是清单，categories 是真有 Skill 的分类，builtin_categories 是可以选的自带分类；
    recommended 是跟着软件放的推荐 [{id, name, when, category, added 装过同名的没有}]；
    sorting 是 AI 正在归类的那几个的 id。"""
    return {
        "sorting": svc.skills.being_sorted(),  # 先看它再读清单：反过来的话，刚好在中间归好的那个会漏掉
        "skills": svc.skills.listing(),
        "categories": svc.skills.categories(),
        "builtin_categories": store.builtin_categories(),
        "recommended": [{**x, "added": bool(svc.skills.named(x["name"]))} for x in recommended.listing()],
    }


@router.get("/{skill_id}")
def get_skill(skill_id: str, svc: Svc):
    """清单里的一项，另有 body 全文、files 参考文件名、programs 不运行的程序名、
    license 开头写的许可（没写是空串）。"""
    return svc.skills.get(skill_id)


@router.get("/{skill_id}/file")
def get_file(skill_id: str, path: str, svc: Svc):
    """一份参考文件的全文。"""
    return {"text": svc.skills.text(skill_id, path)}


@router.get("/look/{token}/{n}/file")
def look_at_file(token: str, n: int, path: str):
    """看过、还没装的第 n 个，它带的一份参考文件的全文。"""
    found, _ = _looked.take(token, n)
    if path not in found.files:
        raise NotFound(f"「{found.name}」没有「{path}」这份参考文件")
    return {"text": found.files[path]}


# ---- 装 ----


class _Given:
    """look 收到的表单：files 是 [(路径, 内容)]，cells 是文字的几格。"""

    def __init__(self, files: list[tuple[str, bytes]], cells: dict[str, str]) -> None:
        self.files, self.cells = files, cells


async def _given(request: Request) -> _Given:
    """边收边数：不等整份收完才发现太大。"""
    received = 0

    async def receive():
        nonlocal received
        message = await request.receive()
        received += len(message.get("body", b""))
        if received > reading.SIZE_MAX + _WRAPPING:
            raise reading.too_big("上传的文件")
        return message

    try:
        # 每份文件可以带一格 paths，所以格子也放这么多；一格最长的是自己写的正文
        most = {"max_files": reading.COUNT_MAX, "max_fields": reading.COUNT_MAX + len(_CELLS)}
        async with Request(request.scope, receive).form(**most) as form:
            uploads = [x for x in form.getlist("files") if isinstance(x, UploadFile)]
            paths = [x for x in form.getlist("paths") if isinstance(x, str)]
            if unknown := set(form) - {"files", *_CELLS}:
                raise InvalidInput(f"没有这几格：{'、'.join(sorted(unknown))}")
            if paths and len(paths) != len(uploads):
                raise InvalidInput("文件和路径的数目对不上，请重新选一次")
            names = paths or [x.filename or "" for x in uploads]
            files = [(name, await x.read()) for name, x in zip(names, uploads)]
            cells = {x: v for x in _CELLS[:-1] if isinstance(v := form.get(x), str)}
    except HTTPException as exc:
        raise InvalidInput(f"上传的东西读不了：一次最多 {reading.COUNT_MAX} 份文件，表单要完整") from exc
    return _Given(files, cells)


@router.post("/look")
def look(given: Annotated[_Given, Depends(_given)], svc: Svc):
    """读出里面有几个 Skill，不装。表单四选一：files（可以带同样多的 paths，是文件夹里的相对路径）；url；
    recommended（推荐的哪一份的 id）；name、when、body（自己写的）。
    回 {token, from_where, origin, found, bad}，origin 只有推荐的才有：{author, license, url}。token 十分钟有效；bad 是里面不合格、装不了的 [{name, why}]。
    整份读不了、超了、一个能用的都没有是 400，说清是哪一条。"""
    own = {k: v for k, v in given.cells.items() if k in ("name", "when", "body")}
    url, wanted, origin = given.cells.get("url", "").strip(), given.cells.get("recommended", ""), None
    if sum(map(bool, (given.files, url, wanted, any(x.strip() for x in own.values())))) != 1:
        raise InvalidInput("选文件、粘贴链接、自己写，一次只能用一种")
    if wanted:
        one, about = recommended.get(wanted)
        found, bad, from_where = [one], [], recommended.FROM
        origin = about.model_dump(include={"author", "license", "url"})
    elif url:
        fetched = links.fetch(url)
        found, bad = reading.read([(fetched.name, fetched.data)], fetched.inside)
        from_where = url.partition("?")[0].partition("#")[0]  # 问号后面可能带着钥匙
    elif given.files:
        found, bad = reading.read(given.files)
        from_where = given.files[0][0].replace("\\", "/").strip("/").partition("/")[0]
    else:
        found, bad = [reading.written(**{x: own.get(x, "") for x in ("name", "when", "body")})], []
        from_where = "自己写的"
    return {
        "token": _looked.keep(found, from_where),
        "from_where": from_where,
        "origin": origin,
        "found": [_shown(n, x) for n, x in enumerate(found, 1)],
        "bad": bad,
    }


def _shown(n: int, x: Found) -> dict:
    return {
        "n": n,
        "name": x.name,
        "when": x.when,
        "body": x.body,
        "files": sorted(x.files),
        "programs": x.programs,
        "license": x.license,
        "from_file": x.from_file,
        "notes": x.notes,
    }


class AddIn(Body):
    token: str
    n: int = 1  # look 回来的第几个
    name: str | None = None  # 名字、什么时候用，作者改过才给
    when: str | None = None
    category: str = ""


@router.post("")
def add(body: AddIn, svc: Svc):
    """装上 look 看过的一个，回清单里的一项。同名的换掉，开关留着，没给分类的分类也留着。
    新装的没给分类，由 AI 在后台归一类，归好以前在 list_skills 的 sorting 里。"""
    found, from_where = _looked.take(body.token, body.n)
    if body.name is not None:
        found = replace(found, name=body.name)
    when = found.when if body.when is None else body.when
    return svc.sorter.add(found, when, body.category, from_where)


# ---- 改 ----


class EditIn(Body):
    """给了的才改。category 空串是未分类；use 是用在哪，取值见 userskills/roles.USES。"""

    name: str | None = None
    when: str | None = None
    body: str | None = None
    category: str | None = None
    use: str | None = None


@router.put("/{skill_id}")
def edit(skill_id: str, body: EditIn, svc: Svc):
    """回清单里的一项。和别的重名是 409。"""
    return svc.skills.edit(skill_id, **body.model_dump())


@router.delete("/{skill_id}")
def remove(skill_id: str, svc: Svc):
    svc.skills.remove(skill_id)
    return {"ok": True}


class OnIn(Body):
    on: bool


@router.put("/{skill_id}/on")
def turn(skill_id: str, body: OnIn, svc: Svc):
    return svc.skills.turn(skill_id, body.on)
