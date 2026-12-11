"""回复之前单独想一次：模型自己决定要不要搜写作技巧，写下思考。只产出文字，不读写任何库、不发事件。"""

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
from novel_platform.skills import library, retrieve

# 只为不让默认的步数上限（25）在搜了好几次技巧后把思考换成一句"步数不够"
_STEP_LIMIT = 100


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

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="create_react_agent has been moved")
        agent = create_react_agent(model, [find_skills], prompt=load_prompt("chat_think"), version="v2")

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
    return Thought(text, summary, list(dict.fromkeys(found)))
