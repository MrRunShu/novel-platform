"""回复之前单独想一次：模型自己决定读哪几条写作技巧，写下思考。只产出文字，不读写任何库、不发事件。"""

import contextvars
import warnings
from dataclasses import dataclass

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool
from langgraph.prebuilt import create_react_agent

from novel_platform.errors import LLMError
from novel_platform.llm.client import EMPTY_REPLY, load_prompt
from novel_platform.llm.trace import thinking_of
from novel_platform.skills import library

# 只为不让默认的步数上限（25）在读了十来条技巧后把思考换成一句"步数不够"
_STEP_LIMIT = 100


@dataclass(frozen=True)
class Thought:
    text: str  # 模型写下的思考（读技巧前后写的都在内）
    summary: str  # 模型内部思考摘要；提供方不给就是空串
    skills: list[str]  # 读过的技巧名，按先后


def think(model: BaseChatModel, task: str, skills: list[library.Skill], config: dict) -> Thought:
    """想一次。task 是要想的事，skills 是能读的技巧，config 是运行配置（回调、标签、metadata）。
    模型调用的异常原样抛出；什么都没写出来抛 LLMError。"""
    by_name = {s.name: s for s in skills}
    read: list[str] = []

    @tool
    def read_skill(name: str) -> str:
        """读一条写作技巧的全文。name 是技巧目录里的名字，原样写。"""
        if name not in by_name:
            return f"没有这条技巧：{name}"
        read.append(name)
        return library.render([by_name[name]])

    catalog = "\n".join(library.catalog_line(s) for s in skills) or "（没有可读的技巧）"
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="create_react_agent has been moved")
        agent = create_react_agent(
            model, [read_skill], prompt=f"{load_prompt('chat_think')}\n\n## 技巧目录\n{catalog}", version="v2"
        )

    def run() -> list:
        messages = []
        # 要流式跑：作者点停止靠模型吐下一块时的回调掐断
        for mode, chunk in agent.stream(
            {"messages": [HumanMessage(task)]},
            {**config, "recursion_limit": _STEP_LIMIT},
            stream_mode=["messages", "values"],
        ):
            if mode == "values":
                messages = chunk["messages"]
        return messages

    # 在空白上下文里跑：从聊天的工具里调用时，否则会被当成聊天那张图的子图（思考的字混进给作者的回复、记进聊天库）
    replies = [m for m in contextvars.Context().run(run) if isinstance(m, AIMessage)]
    text = "\n\n".join(m.text.strip() for m in replies if m.text.strip())
    if not text:
        raise LLMError(EMPTY_REPLY)
    summary = "\n\n".join(filter(None, (thinking_of(m).strip() for m in replies)))
    return Thought(text, summary, list(dict.fromkeys(read)))
