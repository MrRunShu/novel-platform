"""放书的文件夹的路由：在哪、打开、换一个。规矩都在 bookplace.py；HoldWhileMoving 在换的时候把别的请求挡在外面。"""

import os
import re

from fastapi import APIRouter, Request
from starlette.responses import JSONResponse

from novel_platform import folder_dialog
from novel_platform.api.common import Body, NonBlank, Place, Svc
from novel_platform.bookplace import MOVING
from novel_platform.storage import novels

router = APIRouter(prefix="/api/storage")


class OpenIn(Body):
    novel_id: str = ""  # 不给是放全部书的那个文件夹


class FolderIn(Body):
    dir: NonBlank


class MoveIn(FolderIn):
    copy_books: bool  # 假是只换位置，书留在原处


@router.get("")
def get_storage(svc: Svc, place: Place):
    return place.view(svc.root)


@router.post("/open")
def open_storage(body: OpenIn, svc: Svc, place: Place):
    """在资源管理器里打开放书的文件夹。打不开的书也能看它的文件夹。"""
    place.check(svc.root)
    folder = novels.any_dir(svc.root, body.novel_id) if body.novel_id else svc.root
    folder.mkdir(parents=True, exist_ok=True)  # 一本书都没建过时，文件夹还不存在
    os.startfile(folder.resolve())  # 不用 webbrowser：中文路径会被浏览器当成要搜索的字
    return {"ok": True}


@router.post("/pick")
def pick_folder(svc: Svc, place: Place):
    """弹出系统的选文件夹窗口，等他选完。dir 是选中的；取消是空串；弹不出窗口是 null，页面改让他粘贴路径。"""
    place.ensure_movable(svc)
    return {"dir": folder_dialog.ask(svc.root.absolute())}


@router.post("/look")
def look_at_folder(body: FolderIn, svc: Svc, place: Place):
    """这个文件夹能不能用，不能就 400 说原因。books 是现在的位置里有几本书：有就先问他要不要带过去。"""
    return place.look(svc, body.dir)


@router.post("/move")
def move_books(body: MoveIn, request: Request, place: Place):
    """换过去，当场生效。没成就还用原来的。old 是原来的位置，那边的书一本不动。"""
    return place.move(request.app.state, body.dir, copy=body.copy_books)


_TOUCHES_BOOKS = re.compile(r"/api/(?:novels|templates)(?:/.*)?")
_STAYS_OPEN = re.compile(r"/api/novels/[^/]+/events")  # 事件流一直开着，开起来以后不碰书


class HoldWhileMoving:
    """ASGI 中间件，数着正在碰书的请求；正在换放书的文件夹时，新来的一律 409。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or not _TOUCHES_BOOKS.fullmatch(scope["path"]):
            return await self.app(scope, receive, send)
        place = scope["app"].state.place
        if not place.enter():
            return await JSONResponse({"error": "Conflict", "detail": MOVING}, 409)(scope, receive, send)
        counted = True

        def leave() -> None:
            nonlocal counted
            if counted:
                counted = False
                place.leave()

        async def watch(message) -> None:
            if _STAYS_OPEN.fullmatch(scope["path"]):
                leave()
            await send(message)

        try:
            await self.app(scope, receive, watch)
        finally:
            leave()
