"""测试用补充输入：开发时给某个角色（prompts/ 下的文件名）的模型调用额外贴一段文字，或只看将要发出的提示词而不调模型。

总开关是环境变量 NOVEL_TEST_INPUTS=1；没设置时 apply() 原样返回，整个功能等于不存在。
数据只放内存（重启即清），不写库、不写书的目录，所以贴的东西不会混进作品。
"""

import os

from langchain_core.messages import HumanMessage

MARK = "【测试补充，不属于这本书】"

# 在后台跑的角色（写章、分章）：补充文字照样拼进去，但干跑时仍照常调模型。
# 原因：后台活中途抛 DryRun 没有请求可以回，还会留下做了一半的东西。
# 想看写章的提示词，写完用 GET .../requests?chapter=<章id> 看真发出去的那一份。
NO_DRY_RUN_ROLES = frozenset(
    {
        "story_so_far",
        "recall_ask",
        "recall_check",
        "chapter_think",
        "chapter_write",
        "chapter_title",
        "chapter_check",
        "chapter_revise",
        "chapter_update",
        "stage_review",
        "opinion_revise",
        "chapter_merge",
        "card_check",
        "rework_check",
        "opinion_places",
        "chat_title",
        "chapter_split",
        "chapter_outline",
        "outline_sync",
    }
)

_texts: dict[str, str] = {}
_dry_run = False


class DryRun(Exception):
    """干跑：携带本来要发给模型的系统消息和用户消息。不是 NovelPlatformError，在 app.py 单独转成 200。"""

    def __init__(self, system: str, user: str):
        super().__init__("dry run")
        self.system = system
        self.user = user


def enabled() -> bool:
    # 每次现读：测试里用 monkeypatch 改环境变量，不用重新 import
    return os.environ.get("NOVEL_TEST_INPUTS") == "1"


def put(role: str, text: str) -> None:
    _texts[role] = text


def remove(role: str) -> None:
    _texts.pop(role, None)


def all_texts() -> dict[str, str]:
    return dict(_texts)


def adds_to(role: str) -> bool:
    """问这个角色时会不会加上补充的文字：加了的回复不能当成平常的存下来。"""
    return enabled() and bool(_texts.get(role))


def set_dry_run(on: bool) -> None:
    global _dry_run
    _dry_run = on


def apply(role: str, messages: list) -> list:
    """发给模型之前调用：有补充就拼到最后一条用户消息末尾；干跑开着就抛 DryRun。功能关闭时原样返回同一个列表。"""
    if not enabled():
        return messages
    extra = _texts.get(role)
    if extra:
        last = messages[-1]
        messages = [*messages[:-1], HumanMessage(f"{last.content}\n\n{MARK}\n{extra}")]
    if _dry_run and role not in NO_DRY_RUN_ROLES:
        raise DryRun(messages[0].content, messages[-1].content)
    return messages
