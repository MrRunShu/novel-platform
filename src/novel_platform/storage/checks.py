"""几种对象共用的格子校验和标记：文字格、名字、来源、涉及的线、"作者改过"。各模块自己独有的校验留在各自那里。"""

from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, NotFound
from novel_platform.storage import ids
from novel_platform.storage.models import Line

SOURCES = ("self", "ai")  # 卡或章是作者自己写的、还是 AI 起草的；默认第一个
AUTHOR_SOURCE = SOURCES[0]  # 重新规划时，来源是它的章是作者亲手加的，必须沿用
TEXT_MAX = 500  # 本章任务、章末情形、卡的终点各自的字数上限
IDEA_MAX = 2000  # 作者对一张卡的想法，和聊天里"写这一章"的要求同一个上限


def check_source(source) -> str:
    if source not in SOURCES:
        raise InvalidInput(f"来源必须是 {' / '.join(SOURCES)}：{source!r}")
    return source


def check_text(value, label: str, limit: int) -> str:
    """计划里的文字格：必须是文字，去首尾空白，空串合法（表示还没填）。"""
    if not isinstance(value, str):
        raise InvalidInput(f"{label}必须是文字")
    value = value.strip()
    if len(value) > limit:
        raise InvalidInput(f"{label}最长 {limit} 字")
    return value


def check_name(value, label: str, limit: int) -> str:
    """只占一行的名字：去首尾空白，空串合法（表示没起名）。"""
    if not isinstance(value, str):
        raise InvalidInput(f"{label}必须是文字")
    value = value.strip()
    if "\n" in value or "\r" in value:
        raise InvalidInput(f"{label}不能换行")
    if len(value) > limit:
        raise InvalidInput(f"{label}最长 {limit} 字")
    return value


def touch(row, cell: str) -> None:
    """记下作者亲手改过这一格，规划落笔时不再覆盖它（卡上记 idea、endpoint、story 三格，卷上记 idea）。"""
    if cell not in row.touched:
        row.touched = [*row.touched, cell]


def put_idea(row, text) -> None:
    """卡和卷的"我的想法"共用：空串表示清除；记成作者改过，规划不再覆盖。"""
    row.idea = check_text(text, "想法", IDEA_MAX)
    touch(row, "idea")


def check_line_ids(s: Session, value) -> list[str]:
    """涉及的线：线要存在；重复的去掉。"""
    if not isinstance(value, list):
        raise InvalidInput("涉及的线必须是列表")
    out = []
    for line_id in value:
        ids.check_id(line_id, "线")
        if s.get(Line, line_id) is None:
            raise NotFound("找不到涉及的线")
        if line_id not in out:
            out.append(line_id)
    return out
