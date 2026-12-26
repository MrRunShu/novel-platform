"""设置的路由：连服务商、加模型、六项任务各用什么模型、什么时候自动压缩对话。
不在某本书下面，请求体不会被操作记录写进书的目录。改动都返回改完以后的整份设置，页面不用再取一次。返回里没有密钥。"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, SecretStr

from novel_platform.api.common import NonBlank
from novel_platform.llm.models import Models, Task
from novel_platform.storage.app_settings import Effort

router = APIRouter(prefix="/api/settings")


def _models(request: Request) -> Models:
    return request.app.state.service.models


ModelsDep = Annotated[Models, Depends(_models)]


class ConnectIn(BaseModel):
    key: SecretStr | None = None
    base_url: str = ""


class OwnModelIn(BaseModel):
    name: NonBlank
    context: int | None = None  # 最多能输入多少 token


class FavoriteIn(BaseModel):
    name: NonBlank
    on: bool


class ChoiceIn(BaseModel):
    """都空是取消选择。"""

    provider: str = ""
    model: str = ""
    effort: Effort = ""


class CompactAtIn(BaseModel):
    value: int | Literal["off"] | None  # 用到容量的百分之几；None 是跟着模型走


@router.get("")
def get_settings(models: ModelsDep):
    return models.overview()


@router.post("/look-up")
def look_up(models: ModelsDep):
    """查好标着 unchecked 的模型资料。要加载那几家的库，可能要几秒：页面在后台调。"""
    models.look_up()
    return models.overview()


@router.put("/providers/{provider}")
def connect(provider: str, body: ConnectIn, models: ModelsDep):
    """联网验证密钥，能用才存。verified 为假：这家不提供模型列表，没法验证，已经照样存下。"""
    verified = models.connect(provider, body.key, body.base_url)
    return {**models.overview(), "verified": verified}


@router.delete("/providers/{provider}")
def disconnect(provider: str, models: ModelsDep):
    models.disconnect(provider)
    return models.overview()


@router.post("/providers/{provider}/models/refresh")
def refresh_models(provider: str, models: ModelsDep):
    """联网问这家现在有哪些模型。刚问过、问不到都照常返回，清单还是上次的。"""
    models.refresh(provider)
    return models.overview()


@router.put("/providers/{provider}/models")
def put_model(provider: str, body: OwnModelIn, models: ModelsDep):
    """加一个模型；同名的改它的上下文长度。"""
    models.store.put_model(provider, body.name, body.context)
    return models.overview()


@router.delete("/providers/{provider}/models")
def remove_model(provider: str, name: str, models: ModelsDep):
    models.store.remove_model(provider, name)
    return models.overview()


@router.put("/providers/{provider}/favorites")
def set_favorite(provider: str, body: FavoriteIn, models: ModelsDep):
    models.store.set_favorite(provider, body.name, body.on)
    return models.overview()


@router.put("/tasks/{task}")
def assign(task: Task, body: ChoiceIn, models: ModelsDep):
    models.store.assign(task.value, body.provider, body.model, body.effort)
    return models.overview()


@router.put("/default")
def set_default(body: ChoiceIn, models: ModelsDep):
    models.store.set_default(body.provider, body.model, body.effort)
    return models.overview()


@router.put("/compact-at")
def set_compact_at(body: CompactAtIn, models: ModelsDep):
    models.store.set_compact_at(body.value)
    return models.overview()
