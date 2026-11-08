"""模型：怎么拿到 ChatDeepSeek，以及所有 Agent 角色共用的一次调用 ask()。"""

from pathlib import Path
from typing import Any, Callable

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from novel_platform.errors import AgentOutputError, LLMError

PROMPTS_DIR = Path(__file__).with_name("prompts")


def deepseek(api_key: str, model: str = "deepseek-chat") -> BaseChatModel:
    """只用 deepseek-chat：deepseek-reasoner 不支持工具和结构化输出。"""
    if not api_key:
        raise LLMError("未配置 DEEPSEEK_API_KEY（见 .env.example）")
    from langchain_deepseek import ChatDeepSeek

    return ChatDeepSeek(model=model, api_key=api_key, timeout=180, max_retries=1)


def gemini(api_key: str, model: str) -> BaseChatModel:
    if not api_key:
        raise LLMError("未配置 GOOGLE_API_KEY（见 .env.example）")
    if not model:
        raise LLMError("未配置 GOOGLE_MODEL（见 .env.example）")
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(model=model, api_key=api_key, timeout=180, max_retries=1)


def make_model(settings) -> BaseChatModel:
    """按 settings.llm_provider 选模型提供方。"""
    if settings.llm_provider == "deepseek":
        return deepseek(settings.deepseek_api_key, settings.deepseek_model)
    if settings.llm_provider == "google":
        return gemini(settings.google_api_key, settings.google_model)
    raise LLMError(f"LLM_PROVIDER 必须是 deepseek / google：{settings.llm_provider!r}")


def ask(model: BaseChatModel, role: str, user: str, parse: Callable[[str], Any], format_retries: int = 0):
    """用 prompts/{role}.md 作系统提示词问一次模型，把回复交给 parse。parse 抛 AgentOutputError 时再问 format_retries 次。"""
    system = (PROMPTS_DIR / f"{role}.md").read_text(encoding="utf-8")
    for attempt in range(format_retries + 1):
        try:
            reply = model.invoke([SystemMessage(system), HumanMessage(user)]).text
        except Exception as exc:  # openai / httpx 的异常种类很多，统一包成我们自己的类型
            raise LLMError(f"调用模型失败: {exc}") from exc
        if not reply:
            raise LLMError("模型返回了空内容")
        try:
            return parse(reply)
        except AgentOutputError:
            # 只重试"格式不对"。调用失败（LLMError）不会走到这里：网络或鉴权问题，再试也没用。
            if attempt == format_retries:
                raise
