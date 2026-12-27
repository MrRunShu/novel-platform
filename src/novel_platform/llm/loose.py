"""模型的回复常有小毛病：真假写成字、几样连成一串、编号后面又抄一遍名字、原句的标点抄错。能认的在这里理顺，别处不再各理一遍。

用法：格子的类型用下面这几种，再用 parsing.read_loose 读。
只理写法，不猜意思：编号认不出、原文去掉标点空白还是找不到的，照样算不合格。
"""

import logging
import re
import unicodedata
from typing import Annotated, Any, TypeVar

from pydantic import BaseModel, BeforeValidator, StrictBool, StrictInt, ValidationError

from novel_platform.errors import AgentOutputError, describe_errors
from novel_platform.storage.mdsections import bare, original

_log = logging.getLogger(__name__)
_T = TypeVar("_T")

# ---- 整份回复 ----

# 去掉标点和后面括号里补的话以后，整句是这几种的，当没写
_BLANK = re.compile(
    r"(暂时|目前|这里)?(无|没有?|暂无|不需要|不适用|没有?(合适|像样|特别)的?|(没有?)?想不?出来?(合适|像样)?的?|null|none|空)?(转折点)?"
)
_QUOTE = "原文"  # 抄的是正文：正文里正好就是「没有。」的，不能当没写


def tidy(data: Any) -> Any:
    """没写的格子去掉：null、空的、写成「无」的，和整项都空着的。整个都没写是 None。"""
    if isinstance(data, str):
        return None if _BLANK.fullmatch(bare(_ASIDE.sub("", _unwrap(data))).lower()) else data
    if isinstance(data, list):
        return [x for x in map(tidy, data) if x is not None]
    if isinstance(data, dict):
        kept = {k: x for k, v in data.items() if (x := _quote(v) if k == _QUOTE else tidy(v)) is not None}
        return kept if any(x is not False and x != [] for k, x in kept.items() if k != _QUOTE) else None
    return data


def _quote(said: Any) -> Any:
    return None if isinstance(said, str) and not said.strip() else said


def fit(model: type[BaseModel], data: dict, what: str, dropped: list[str] | None = None) -> Any:
    """data -> model 的实例；what 是报错时怎么叫它。不合格抛 AgentOutputError。
    dropped 给了就是没有机会再问了：不合格的那几条、那几格丢掉，别的照收，丢了什么写进去；丢了还是不成的才抛。"""
    data = tidy(data) or {}
    while True:
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            if dropped is None or not _drop_one(model, data, exc.errors()[0], dropped):
                raise AgentOutputError(f"{what}不合格：{describe_errors(exc)}") from exc


def _drop_one(model: type[BaseModel], data: dict, error: dict, dropped: list[str]) -> bool:
    """去掉报错的那一条；说不出是第几条的，那一格不是必须有才整格去掉。没有可去的返回假。"""
    cell, *inside = error["loc"] or ("",)
    if cell not in data:
        return False
    items = data[cell]
    if inside and isinstance(items, list) and isinstance(inside[0], int) and inside[0] < len(items):
        gone = items.pop(inside[0])
    elif any(cell in (name, x.alias) and not x.is_required() for name, x in model.model_fields.items()):
        gone = data.pop(cell)
    else:
        return False
    tell(dropped, cell, _brief(gone), error["msg"])
    return True


def _brief(gone: Any) -> str:
    """一条里最说得清是哪一条的那句话。"""
    if isinstance(gone, dict):
        return max((x for k, x in gone.items() if isinstance(x, str) and k != "原文"), key=len, default="")
    return gone if isinstance(gone, str) else ""


_SHOWN = 20


def tell(dropped: list[str], label: str, text: str, why: str) -> None:
    """丢了一条：给作者看的写进 dropped，原因记日志。"""
    short = text[:_SHOWN] + ("……" if len(text) > _SHOWN else "")
    dropped.append(f"{label}「{short}」" if short else label)
    _log.warning("回复里丢了一条：%s「%s」，%s", label, text, why)


# ---- 一格的写法 ----

_YES = {"true": True, "是": True, "对": True, "yes": True, "1": True}
_YES |= {"false": False, "否": False, "不是": False, "不对": False, "no": False, "0": False}
_NUMBER = re.compile(r"第?\s*(\d+)\s*[步条个章]?")
_ASIDE = re.compile(r"[（(\[【][^（）()\[\]【】]*[）)\]】]?")  # 括号里补的话
_WRAPPED = re.compile(
    r"(^|[、，,/／;；|])\s*[（(\[【]([^（）()\[\]【】]+)[）)\]】]\s*(?=$|[、，,/／;；|。.])"
)  # 整个括起来的
_BETWEEN = re.compile(r"[、，,/／;；|\s]+")
_OPEN = r"[\s（(\[【「]*"
# 编号后面跟着「-F3」「～F3」的是一段范围，说不清是哪几个，不认
_CODE = re.compile(_OPEN + r"([A-Za-z]+)(\d+)(?![A-Za-z0-9])(?!\s*[-~～—到至]+\s*[A-Za-z]?\d)")
_AFTER_CODE = re.compile(r"(?<=\d)\s*[（(][^）)]*[）)]")  # 编号后面括号里的话，里面提到的编号不算
_NEXT_CODE = re.compile(r"[、，,/;；|\s和及与]+(?=" + _OPEN + r"[A-Za-z]+\d)")


def _yes(said: Any) -> Any:
    known = str(said) if isinstance(said, int) and not isinstance(said, bool) else said
    return _YES.get(bare(known).lower(), said) if isinstance(known, str) else said


def _number(said: Any) -> Any:
    if isinstance(said, str) and (found := _NUMBER.fullmatch(unicodedata.normalize("NFKC", said).strip(" 。."))):
        return int(found[1])
    return int(said) if isinstance(said, float) and said.is_integer() else said


def _unwrap(said: str) -> str:
    return _WRAPPED.sub(r"\1\2", said.strip())


def _plain(said: Any) -> Any:
    return _ASIDE.sub("", _unwrap(said)).strip(" \n。.") if isinstance(said, str) else said


def _code(said: Any) -> Any:
    if not isinstance(said, str):
        return said
    found = _CODE.match(unicodedata.normalize("NFKC", said))
    return f"{found[1].upper()}{found[2]}" if found else said.strip()


def _each(split):
    """单写一个的当成一串；一项里连着几样的用 split 拆开。"""

    def take(said: Any) -> Any:
        said = said if isinstance(said, list) else [said]
        return [y for x in said for y in (split(x) if isinstance(x, str) else [x])]

    return take


def _words(said: str) -> list[str]:
    return [x for x in _BETWEEN.split(_ASIDE.sub("", _unwrap(said)).strip(" \n。.")) if x]


def _codes(said: str) -> list[str]:
    return _NEXT_CODE.split(_AFTER_CODE.sub("", unicodedata.normalize("NFKC", said)))


Yes = Annotated[StrictBool, BeforeValidator(_yes)]
Number = Annotated[StrictInt, BeforeValidator(_number)]
Numbers = Annotated[list[Number], BeforeValidator(_each(re.compile("[、，,;；]").split))]
Code = Annotated[str, BeforeValidator(_code)]  # 材料里的编号
Codes = Annotated[list[Code], BeforeValidator(_each(_codes))]
Pick = Annotated[_T, BeforeValidator(_plain)]  # 几种里的一种，后面带括号补一句也认
Picks = Annotated[list[_T], BeforeValidator(_each(_words))]
Many = Annotated[list[_T], BeforeValidator(lambda said: [said] if isinstance(said, dict) else said)]


# ---- 原文 ----

_ENDINGS = "。！？!?…”’」』"


def quote_in(body: str, said: str) -> str:
    """模型抄的一句，在正文里是哪一句：先逐字找，找不到再不看标点空白找。返回正文里的原句，没有这一句是空串。"""
    if not said or said in body:
        return said
    found = original(said, body)
    if not found:
        return ""
    end = body.index(found) + len(found)
    tail = next((n for n, c in enumerate(body[end:]) if c not in _ENDINGS), len(body) - end)
    return body[end - len(found) : end + tail]
