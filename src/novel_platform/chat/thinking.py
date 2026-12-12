"""回复之前单独想一次：模型自己决定要不要搜写作技巧，写下思考。只产出文字，不读写任何库、不发事件。"""

from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from novel_platform.chat import loop
from novel_platform.chat.running import RunningReply
from novel_platform.errors import LLMError
from novel_platform.llm.client import EMPTY_REPLY, load_prompt
from novel_platform.llm.trace import thinking_of
from novel_platform.skills import library, retrieve

# 想一次最多调这么多次模型：搜好几次技巧也够，又不会没完
_MAX_MODEL_CALLS = 33


@dataclass(frozen=True)
class Thought:
    text: str  # 模型写下的思考（读技巧前后写的都在内）
    summary: str  # 模型内部思考摘要；提供方不给就是空串
    skills: list[str]  # 搜到过的技巧标题，按先后，不重复


def think(model: BaseChatModel, task: str, config: dict) -> Thought:
    """想一次。task 是要想的事，config 是运行配置（回调、标签、metadata）。
    模型调用的异常原样抛出；什么都没写出来抛 LLMError。"""
    found: list[str] = []

    @tool
    def find_skills(query: str) -> str:
        """按话题搜写作技巧，返回最相关的几条的全文。query 写成一句话：这一步要想的事。"""
        skills = retrieve.find(query)
        found.extend(s.name for s in skills)
        return library.render(skills) if skills else "没有找到合适的技巧"

    messages = [HumanMessage(task)]
    # 回复对象只是占位：停止靠 config 里的回调掐断模型，想的字不能记到给作者的回复里
    for _ in loop.run(
        model,
        [find_skills],
        load_prompt("chat_think"),
        history=lambda: list(messages),
        window=lambda shown: (shown, False),
        record=messages.append,
        reply=RunningReply(),
        config=config,
        max_calls=_MAX_MODEL_CALLS,
    ):
        pass  # 它发的事件是给页面看回复用的
    replies = [m for m in messages if isinstance(m, AIMessage)]
    text = "\n\n".join(m.text.strip() for m in replies if m.text.strip())
    if not text:
        raise LLMError(EMPTY_REPLY)
    summary = "\n\n".join(filter(None, (thinking_of(m).strip() for m in replies)))
    return Thought(text, summary, list(dict.fromkeys(found)))
