"""这本书在用哪几个 Skill 的路由：看、加、去掉。装在全软件的那一份在 skills.py，规矩在 userskills/book.py。"""

from fastapi import APIRouter

from novel_platform.api.common import Body, Svc
from novel_platform.userskills.book import AUTHOR

router = APIRouter(prefix="/api/novels/{novel_id}/skills")


@router.get("")
def list_loaded(novel_id: str, svc: Svc):
    """{skills: [{id, name, use 用在哪, by: author 作者 / auto 按题材自动 / ai, why 现在为什么用不了，用得了是空串}]}，先加载的在前。"""
    return {"skills": svc.book_skills.listing(novel_id)}


class LoadIn(Body):
    skill_id: str


@router.post("")
def load(novel_id: str, body: LoadIn, svc: Svc):
    """加上一个，回同 list_loaded。停用、删掉的是 400；去掉过的，这样加得回来。"""
    svc.book_skills.load(novel_id, body.skill_id, AUTHOR)
    return list_loaded(novel_id, svc)


@router.delete("/{skill_id}")
def drop(novel_id: str, skill_id: str, svc: Svc):
    """去掉一个，回同 list_loaded。以后只有作者自己加得回来。"""
    svc.book_skills.drop(novel_id, skill_id)
    return list_loaded(novel_id, svc)
