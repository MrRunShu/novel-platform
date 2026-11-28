"""测试用补充输入的路由，只在 NOVEL_TEST_INPUTS=1 时由 app.py 挂载（见 llm/test_input.py）。"""

from fastapi import APIRouter
from pydantic import BaseModel

from novel_platform.llm import test_input

router = APIRouter(prefix="/api")


class TextIn(BaseModel):
    text: str


class DryRunIn(BaseModel):
    on: bool


@router.put("/test-input/{role}")
def put_text(role: str, body: TextIn):
    test_input.put(role, body.text)
    return {"role": role, "chars": len(body.text)}


@router.get("/test-input")
def list_texts():
    return {"texts": test_input.all_texts()}


@router.delete("/test-input/{role}")
def delete_text(role: str):
    test_input.remove(role)
    return {"role": role}


@router.put("/test-input-dry-run")
def put_dry_run(body: DryRunIn):
    test_input.set_dry_run(body.on)
    return {"dry_run": body.on}
