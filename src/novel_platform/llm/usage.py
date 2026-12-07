"""token 用量记录：挂在模型上的回调，每次调用结束把输入输出 token 数记进这本书的 用量.jsonl。"""

import logging
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage

from novel_platform.storage import state

UNCLASSIFIED = "未分类"
_log = logging.getLogger(__name__)


# LangGraph 会往节点里的调用上塞自己的标签（如 seq:step:1），所以块名要带前缀才认得出来
_TAG_PREFIX = "块:"


def block_tag(block: str) -> str:
    return _TAG_PREFIX + block


def _is_block_tag(tag: object) -> bool:
    return isinstance(tag, str) and tag.startswith(_TAG_PREFIX) and len(tag) > len(_TAG_PREFIX)


def block_of(tags) -> str:
    """运行标签里的块名（第一个带前缀的）；没有就是"未分类"。"""
    return next((t[len(_TAG_PREFIX) :] for t in tags if _is_block_tag(t)), UNCLASSIFIED)


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _last_usage(response) -> dict | None:
    """最后一条消息的 usage_metadata；没有、不是消息或数字不合格时返回 None。"""
    for generations in reversed(response.generations):
        if not generations:
            continue
        message = getattr(generations[-1], "message", None)
        if not isinstance(message, BaseMessage):
            return None
        usage = getattr(message, "usage_metadata", None)
        if not usage or not _count(usage.get("input_tokens")) or not _count(usage.get("output_tokens")):
            return None
        return usage
    return None


class UsageHandler(BaseCallbackHandler):
    # 回调默认可能被丢到线程池里异步跑；就地执行才能保证 invoke 和 stream 返回之前用量已经写完
    run_inline = True

    def __init__(self, root: Path, novel_id: str, model_name: str = "") -> None:
        self.root = Path(root)
        self.novel_id = novel_id
        self.model_name = model_name

    def on_llm_end(self, response, **kwargs) -> None:
        # 写盘失败不能变成模型调用失败（LangChain 默认也不抛，但那是它的实现细节）
        try:
            usage = _last_usage(response)
            if usage is None:
                return
            block = block_of(kwargs.get("tags") or [])
            state.append_usage(
                self.root, self.novel_id, block, self.model_name, usage["input_tokens"], usage["output_tokens"]
            )
        except Exception:
            _log.warning("记录 token 用量失败", exc_info=True)
