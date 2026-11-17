"""各路由文件共用的小件：入口字段类型和取服务的依赖。"""

from typing import Annotated

from fastapi import Depends, Request
from pydantic import StringConstraints

from novel_platform.service import Service

NonBlank = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]  # 空串和纯空白一律 422


def _service(request: Request) -> Service:
    return request.app.state.service


Svc = Annotated[Service, Depends(_service)]
