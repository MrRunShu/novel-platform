"""大活读到了作者最近的哪几处改动：看每一次真的发给模型的内容，调用成功了才记。和用量、轨迹挂在同一处（Service.callbacks_for）。

聊天回复不归这里：那一段是程序随他的话带去的，带了哪几处当场就知道（见 chat/agent.py）。
"""

import logging
from collections.abc import Callable
from pathlib import Path

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage

from novel_platform.llm import trace
from novel_platform.storage import page_edits
from novel_platform.storage.files import stamp

# 照着书里的内容想、写、审的几种调用（提示词名）。起名、听懂一句话、整理这类小调用不在内：它们看到了，写书的那几个不一定看到
_READERS = {
    "world_base", "world_check", "world_rewrite", "hero", "blend_plan", "blend_items", "slot_options", "growth_ask",
    "card_ideas", "volume_fill", "volume_options", "volume_step", "idea_review",
    "stage_card", "stage_turn", "stage_expand", "chapter_ideas", "chapter_brief", "newcomers", "turning_point", "twist_ideas", "turning_write",
    "deduce_think", "deduce_result", "deduce_twist",
    "chapter_split", "chapter_outline", "chapter_think", "chapter_write", "chapter_revise", "chapter_merge",
    "opinion_revise", "opinion_places", "stage_review", "chapter_check", "card_check",
}  # fmt: skip
_log = logging.getLogger(__name__)


class ReadHandler(BaseCallbackHandler):
    """出什么错都只记日志、当没读：不能让记这一笔连累写作。"""

    run_inline = True  # 同 UsageHandler：返回之前记完

    def __init__(self, root: Path, novel_id: str, tell: Callable[[], None]) -> None:
        """tell 是有没读的变成读过以后通知页面。"""
        self.root = Path(root)
        self.novel_id = novel_id
        self.tell = tell
        self.since = stamp()  # 这件活从这时起才拼要发的内容
        self._found: dict = {}  # 还没回完的调用 -> 里面有哪几次改动

    def on_chat_model_start(self, serialized, messages, *, run_id, metadata=None, **kwargs) -> None:
        if trace.role_of(metadata) not in _READERS:
            return
        try:
            sent = "\n".join(x.text for x in messages[0] if not isinstance(x, AIMessage))
            if found := page_edits.shown_in(self.root, self.novel_id, sent, self.since):
                self._found[run_id] = found
        except Exception:
            _log.warning("没看成这次读到了哪些改动", exc_info=True)

    def on_llm_end(self, response, *, run_id, **kwargs) -> None:
        found = self._found.pop(run_id, None)
        if not found or not any(x.text.strip() for x in response.generations[0]):
            return
        try:
            if page_edits.mark_read(self.root, self.novel_id, found, str(run_id)):
                self.tell()
        except Exception:
            _log.warning("没记成这次读到了哪些改动", exc_info=True)

    def on_llm_error(self, error, *, run_id, **kwargs) -> None:
        self._found.pop(run_id, None)
