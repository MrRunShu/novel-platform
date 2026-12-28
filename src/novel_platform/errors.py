from collections.abc import Mapping

from pydantic import ValidationError


class NovelPlatformError(Exception):
    """本项目所有自定义异常的基类。"""


class NotFound(NovelPlatformError):
    """要找的小说、故事卡不存在（章挂在故事卡下，没有单独的“章不存在”，卡不存在才报这个）。消息里写清是哪一种。"""


class InvalidInput(NovelPlatformError):
    """调用方给的值不合法：novel_id 的形状不对、设定文件名不认识。"""


class Conflict(InvalidInput):
    """这会儿做不了，什么都没改：有活占着，要改的东西已经和他看到的不一样了，或同一件事刚在别处处理过。消息说清怎么办。"""


class Locked(InvalidInput):
    """已经开始写正文，世界的底子不能再换。"""


class BookVersionError(NovelPlatformError):
    """这本书打不开：库坏了或是空的，版本太旧、太新，或升级没做成。消息给作者看，写清是哪一种。"""


# ---- LLM / Agent ----
class LLMError(NovelPlatformError):
    """调用模型失败（网络、鉴权、空响应）。"""


class ServiceDown(LLMError):
    """模型服务这会儿用不了：连不上、超时、限流、额度用完、密钥不对。换一段话去问也一样不成。"""


class InputTooLong(LLMError):
    """这次要发给模型的东西太长，它收不下。"""


class AgentOutputError(NovelPlatformError):
    """模型返回的内容不符合约定格式，无法解析。"""


# ---- 数据格式的错，写成一句中文 ----
_LABELS = {"title": "标题"}  # 模型回复里常见字段的叫法


def describe_errors(exc: ValidationError, labels: Mapping[str, str] = _LABELS) -> str:
    """把 pydantic 的错误整理成一行中文说明：位置：原因；位置：原因。校验函数抛的 ValueError，pydantic 会在前面加
    英文的 "Value error, "，作者看到的是中文原因，去掉它。labels 是格子的中文叫法；没列的原样显示。"""
    parts = []
    for err in exc.errors():
        loc = ".".join(labels.get(p, str(p)) if isinstance(p, str) else str(p) for p in err["loc"])
        # 校验函数抛的 ValueError 已经是中文原因；pydantic 自带的类型、长度错误是英文，按类型换成中文
        msg = err["msg"].removeprefix("Value error, ") if err["type"] == "value_error" else _type_reason(err["type"])
        parts.append(f"{loc}：{msg}" if loc else msg)
    return "；".join(parts)


def _type_reason(err_type: str) -> str:
    if err_type == "missing":
        return "模型没有给出这一项"
    if err_type in ("extra_forbidden", "no_such_attribute"):
        return "没有这一格"
    if err_type.endswith("_too_short") or err_type == "too_short":
        return "太短或是空的"
    if err_type.endswith("_too_long") or err_type == "too_long":
        return "太长"
    return "格式不对"
