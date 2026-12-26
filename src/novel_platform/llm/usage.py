"""token 用量记录：挂在模型上的回调，每次调用结束把输入输出 token 数（含其中的缓存命中、思考数）记进这本书的 用量.jsonl。
调用半路失败或被停掉时，流式过程中已经收到的用量照记；一点没收到就不记，不估算。"""

import logging
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import BaseMessage
from langchain_core.messages.ai import add_usage

from novel_platform.storage import state

UNCLASSIFIED = "未分类"
_log = logging.getLogger(__name__)


# LangChain 也往标签里塞自己的（如 seq:step:1），所以块名要带前缀才认得出来
_TAG_PREFIX = "块:"


def estimate_tokens(text: str) -> int:
    """估一段文字占多少 token。全软件只有这一种估法。各家的分词差很多，按费得多的算：
    汉字一个字 1.2 个，英文、数字、符号两个字符 1 个。"""
    plain = len(text.encode("ascii", "ignore"))
    return -(-(12 * (len(text) - plain) + 5 * plain) // 10)


def length_for(tokens: int) -> int:
    """这么多 token 里，不管写的是什么，多少个字一定装得下。"""
    return max(0, tokens * 10 // 12)


def head(text: str, tokens: int) -> str:
    """开头这么多 token 的文字。"""
    return text if estimate_tokens(text) <= tokens else text[: length_for(tokens)]


def block_tag(block: str) -> str:
    return _TAG_PREFIX + block


def _is_block_tag(tag: object) -> bool:
    return isinstance(tag, str) and tag.startswith(_TAG_PREFIX) and len(tag) > len(_TAG_PREFIX)


def block_of(tags) -> str:
    """运行标签里的块名（第一个带前缀的）；没有就是"未分类"。"""
    return next((t[len(_TAG_PREFIX) :] for t in tags if _is_block_tag(t)), UNCLASSIFIED)


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _usage_of(message: object) -> dict | None:
    """消息上的 usage_metadata；不是消息、没有或数字不合格时返回 None。"""
    if not isinstance(message, BaseMessage):
        return None
    usage = getattr(message, "usage_metadata", None)
    if not usage or not _count(usage.get("input_tokens")) or not _count(usage.get("output_tokens")):
        return None
    return usage


def details(usage: dict) -> tuple[int, int]:
    """(缓存命中, 思考) token 数，取自用量明细；提供方没给就是 0。"""
    cache = (usage.get("input_token_details") or {}).get("cache_read", 0)
    think = (usage.get("output_token_details") or {}).get("reasoning", 0)
    return (cache if _count(cache) else 0, think if _count(think) else 0)


def _last_usage(response) -> dict | None:
    """最后一条回复的用量。"""
    for generations in reversed(response.generations):
        if generations:
            return _usage_of(getattr(generations[-1], "message", None))
    return None


class UsageHandler(BaseCallbackHandler):
    # 回调默认可能被丢到线程池里异步跑；就地执行才能保证 invoke 和 stream 返回之前用量已经写完
    run_inline = True

    def __init__(self, root: Path, novel_id: str, model_name: str = "", task: str = "") -> None:
        self.root = Path(root)
        self.novel_id = novel_id
        self.model_name = model_name
        self.task = task
        # 还没结束的流式调用已经收到的用量，按 run_id
        self._received: dict = {}

    def on_llm_new_token(self, token, *, chunk=None, run_id=None, **kwargs) -> None:
        usage = _usage_of(getattr(chunk, "message", None))
        if usage is not None:
            # 各家分块给的是增量，加起来才是总数
            self._received[run_id] = add_usage(self._received.get(run_id), usage)

    def on_llm_end(self, response, *, run_id=None, tags=None, **kwargs) -> None:
        self._received.pop(run_id, None)
        self._record(_last_usage(response), tags)

    def on_llm_error(self, error, *, run_id=None, tags=None, **kwargs) -> None:
        # pop：同一次调用只记一次；没收到任何用量的失败调用（含之后要重试的）什么都不记
        self._record(self._received.pop(run_id, None), tags)

    def _record(self, usage: dict | None, tags: list[str] | None) -> None:
        if usage is None:
            return
        # 写盘失败不能变成模型调用失败（LangChain 默认也不抛，但那是它的实现细节）
        try:
            state.append_usage(
                self.root,
                self.novel_id,
                block_of(tags or []),
                self.model_name,
                usage["input_tokens"],
                usage["output_tokens"],
                *details(usage),
                task=self.task,
            )
        except Exception:
            _log.warning("记录 token 用量失败", exc_info=True)
