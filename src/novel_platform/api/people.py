"""人物页的路由：状态、资源、资源变化。作者手加的都直接是已确认的；待确认的走 /pending。"""

from fastapi import APIRouter
from pydantic import BaseModel, StrictFloat, StrictInt

from novel_platform.api.common import NonBlank, Svc
from novel_platform.errors import InvalidInput
from novel_platform.storage import resources

# 增减量只收真正的 JSON 数字：字符串 "12" 不悄悄转成 12，true 也不是 1
Delta = StrictInt | StrictFloat | None

router = APIRouter(prefix="/api/novels/{novel_id}")


class StateIn(BaseModel):
    item: NonBlank  # 项名：立场、等级、身份……
    value: NonBlank
    ref: dict | list | None = None  # 等级指向能力与规则的路径
    chapter_id: str | None = None  # 哪一章变的
    label: str = ""  # 不给章时手写的"第几章"


class ResourceIn(BaseModel):
    name: NonBlank
    note: str = ""
    grade_ref: dict | list | None = None
    unit: str = ""  # 数量的单位（镑、枚）；数量本身是变化的增减量之和


class ResourcePatch(BaseModel):
    name: NonBlank | None = None
    note: str | None = None
    unit: str | None = None
    grade_ref: dict | list | None = None  # 显式传 null 是清掉；没给就不动（按 model_fields_set 区分）


class ChangeIn(BaseModel):
    kind: str  # 获得 / 使用 / 消耗 / 变化
    result: str = ""  # 变化后的状态词，不给按种类取默认
    card_id: str | None = None
    chapter_id: str | None = None
    label: str = ""
    note: str = ""
    delta: Delta = None  # 数量的增减量（正为增、负为减）；不给就不记数量


class ChangePatch(BaseModel):
    note: str | None = None  # 没给的不动
    result: str | None = None
    delta: Delta = None  # 显式传 null 是清掉增减量；没给就不动


@router.get("/people/{person_id}/sheet")
def get_sheet(novel_id: str, person_id: str, svc: Svc):
    return resources.read_person_sheet(svc.root, novel_id, person_id)


@router.post("/people/{person_id}/states")
def add_state(novel_id: str, person_id: str, body: StateIn, svc: Svc):
    return resources.set_state(svc.root, novel_id, person_id, **body.model_dump())


@router.post("/people/{person_id}/resources")
def add_resource(novel_id: str, person_id: str, body: ResourceIn, svc: Svc):
    return resources.add_resource(
        svc.root, novel_id, person_id, body.name, body.note, grade_ref=body.grade_ref, unit=body.unit
    )


@router.put("/resources/{resource_id}")
def edit_resource(novel_id: str, resource_id: str, body: ResourcePatch, svc: Svc):
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    if any(fields.get(k, "") is None for k in ("name", "note", "unit")):
        raise InvalidInput("名字、说明和单位不能传 null")
    return resources.edit_resource(svc.root, novel_id, resource_id, fields)


@router.post("/resources/{resource_id}/changes")
def add_change(novel_id: str, resource_id: str, body: ChangeIn, svc: Svc):
    return resources.add_change(svc.root, novel_id, resource_id, **body.model_dump())


@router.put("/resource-changes/{change_id}")
def edit_change(novel_id: str, change_id: str, body: ChangePatch, svc: Svc):
    fields = {k: getattr(body, k) for k in body.model_fields_set}
    if any(fields.get(k, "") is None for k in ("note", "result")):
        raise InvalidInput("说明和变化后的状态不能传 null")
    return resources.edit_change(svc.root, novel_id, change_id, fields)


@router.delete("/resources/{resource_id}")
def delete_resource(novel_id: str, resource_id: str, svc: Svc):
    resources.delete_resource(svc.root, novel_id, resource_id)
    return {"ok": True}


@router.delete("/resource-changes/{change_id}")
def delete_change(novel_id: str, change_id: str, svc: Svc):
    resources.delete_change(svc.root, novel_id, change_id)
    return {"ok": True}
