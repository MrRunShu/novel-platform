"""世界观补完起草回复里除了设定文件之外的"结构块"，写盘时按标签交给各自的处理函数（一张表，不在图里分支）。

块的内容是模型写的 JSON，只能当建议：解析不了、对不上当前内容的，记日志跳过，不挡补完（作者已经说过的话都在设定正文里）。
设定文件先写盘、结构块后处理：能力与规则的提议要拿"概述写好之后"的内容做底，顺序反了采纳时会判成"被改过"。
"""

import logging
from pathlib import Path

from novel_platform.errors import NovelPlatformError
from novel_platform.llm.parsing import extract_json
from novel_platform.storage import ability_proposal, novels, resources

_log = logging.getLogger(__name__)


def _propose_structure(ctx: dict, data: dict) -> None:
    """能力与规则的结构建议 {summary, ops}：存成待确认修改（和聊天里 propose_abilities 是同一个入口），作者采纳才落库。"""
    ability_proposal.propose(
        ctx["root"], ctx["novel_id"], str(data.get("summary", "")), {"ops": data.get("ops")}, ctx["categories"]
    )


def _dicts(value) -> list[dict]:
    """模型写的列表里只取字典项：形状不对的项不值得为它报错。"""
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _propose_gold(ctx: dict, data: dict) -> None:
    """金手指 {资源: [{人物, 名称, 说明}], 状态: [{人物, 项, 值}]}：都以待确认的形式放进人物页。用不上的条目记日志跳过。"""
    _, skipped = resources.propose_holdings(
        ctx["root"], ctx["novel_id"], ctx["categories"], _dicts(data.get("资源")), _dicts(data.get("状态"))
    )
    for reason in skipped:
        _log.warning("金手指里这一条跳过：%s", reason)


def _set_genres(ctx: dict, data: list) -> None:
    """题材 ["悬疑", ...]：名单外的词丢掉，最多留 3 个；一个都不剩就保持作者原来的题材。"""
    kept, _ = novels.keep_genres(data)
    if kept:
        novels.set_genres(ctx["root"], ctx["novel_id"], kept)


# 保留标签 -> (块里 JSON 的外形, 处理函数(ctx, 解析好的 JSON))
EXTRAS = {
    "结构建议": (dict, _propose_structure),
    "金手指": (dict, _propose_gold),
    "题材": (list, _set_genres),
}


def apply_extras(ctx: dict, extras: dict[str, str]) -> None:
    for tag, (kind, handler) in EXTRAS.items():
        if tag not in extras:
            continue
        try:
            handler(ctx, extract_json(extras[tag], kind))
        except NovelPlatformError as exc:
            _log.warning("世界观补完的【%s】没能用上，已跳过：%s", tag, exc, exc_info=True)
