"""各路由文件共用的小件：请求体的底子、入口字段类型和取服务的依赖。"""

from typing import Annotated, Literal

from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict, StringConstraints

from novel_platform.bookplace import BookPlace
from novel_platform.service import Service

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]  # 空串和纯空白一律 422
Mode = Literal["ask", "auto"]  # 中途问不问作者
TEXT_MAX = 2000  # 作者打的一段话最长多少字


class Body(BaseModel):
    """请求体：多出来的格子一律 422，免得写错名字还以为存上了。"""

    model_config = ConfigDict(extra="forbid")


def _service(request: Request) -> Service:
    return request.app.state.service


def _place(request: Request) -> BookPlace:
    return request.app.state.place


Svc = Annotated[Service, Depends(_service)]
Place = Annotated[BookPlace, Depends(_place)]
