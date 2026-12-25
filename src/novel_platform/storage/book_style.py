"""这本书的写法四格：第几人称、贴多近、感情路线、尺度。开书时 AI 先猜，作者一句话就能改；写章照它写。"""

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from novel_platform.errors import InvalidInput, describe_errors
from novel_platform.storage import novels


class Style(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    person: str = Field(min_length=1, max_length=100, title="第几人称")
    distance: str = Field(min_length=1, max_length=100, title="贴多近")
    romance: str = Field(min_length=1, max_length=100, title="感情路线")
    limits: str = Field(min_length=1, max_length=100, title="尺度")


TITLES = {key: cell.title for key, cell in Style.model_fields.items()}


def read(s: Session, novel_id: str) -> dict[str, str]:
    """{格子: 写法}，先后同 TITLES；还没定的格子没有。"""
    stored = novels.get_book(s, novel_id).style
    return {key: stored[key] for key in TITLES if key in stored}


def edit(s: Session, novel_id: str, changed: dict[str, str]) -> None:
    """作者改几格，没给的不动。"""
    current = dict.fromkeys(TITLES, "还没定") | read(s, novel_id)
    try:
        checked = Style.model_validate(current | changed).model_dump()
    except ValidationError as exc:
        raise InvalidInput(describe_errors(exc, TITLES)) from exc
    _store(s, novel_id, {key: checked[key] for key in changed})


def guess(s: Session, novel_id: str, style: Style) -> None:
    """AI 猜的只填空着的格子。"""
    here = read(s, novel_id)
    _store(s, novel_id, {key: value for key, value in style if key not in here})


def _store(s: Session, novel_id: str, cells: dict[str, str]) -> None:
    book = novels.get_book(s, novel_id)
    book.style = {**book.style, **cells}


def text(s: Session, novel_id: str) -> str:
    """写成给模型看的几行；一格都没有是空。"""
    return "\n".join(f"- {TITLES[key]}：{value}" for key, value in read(s, novel_id).items())
