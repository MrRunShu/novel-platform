"""模型：怎么拿到 ChatDeepSeek，以及所有 Agent 角色共用的一次调用 ask()。"""

import logging
import threading
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Iterator

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from novel_platform.storage import novels
from novel_platform.errors import AgentOutputError, InvalidInput, LLMError
from novel_platform.llm import test_input, trace
from novel_platform.llm.usage import block_tag

_log = logging.getLogger(__name__)
PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"


def deepseek(api_key: str, model: str = "deepseek-chat") -> BaseChatModel:
    """只用 deepseek-chat：deepseek-reasoner 不支持工具和结构化输出。"""
    if not api_key:
        raise LLMError("未配置 DEEPSEEK_API_KEY（见 .env.example）")
    from langchain_deepseek import ChatDeepSeek

    return ChatDeepSeek(model=model, api_key=api_key, timeout=180, max_retries=1, stream_usage=True)


def gemini(api_key: str, model: str) -> BaseChatModel:
    if not api_key:
        raise LLMError("未配置 GOOGLE_API_KEY（见 .env.example）")
    if not model:
        raise LLMError("未配置 GOOGLE_MODEL（见 .env.example）")
    from langchain_google_genai import ChatGoogleGenerativeAI

    # include_thoughts：轨迹要记思考摘要。思考块不进 message.text，作者看到的文字不受影响
    return ChatGoogleGenerativeAI(model=model, api_key=api_key, timeout=180, max_retries=1, include_thoughts=True)


# 提供方清单：id、显示名、密钥和默认型号取自 Settings 的哪个字段、密钥的环境变量名、创建函数。唯一一处定义。
PROVIDERS = (
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "key_field": "deepseek_api_key",
        "model_field": "deepseek_model",
        "env_key": "DEEPSEEK_API_KEY",
        "factory": deepseek,
    },
    {
        "id": "google",
        "label": "Google Gemini",
        "key_field": "google_api_key",
        "model_field": "google_model",
        "env_key": "GOOGLE_API_KEY",
        "factory": gemini,
    },
)
_BY_ID = {p["id"]: p for p in PROVIDERS}


def make_model(settings) -> BaseChatModel:
    """按 settings.llm_provider 选模型提供方。"""
    p = _BY_ID.get(settings.llm_provider)
    if p is None:
        raise LLMError(f"LLM_PROVIDER 必须是 {' / '.join(_BY_ID)}：{settings.llm_provider!r}")
    return p["factory"](getattr(settings, p["key_field"]), getattr(settings, p["model_field"]))


def describe_model(settings) -> str:
    """ "<provider> / <型号>"，不含任何 key。
    启动时打印给用户，让他在终端确认读到的配置；make_model 是第一次调用才创建，没配好要到那时才报错。"""
    if settings.llm_provider == "deepseek":
        return f"deepseek / {settings.deepseek_model}"
    if settings.llm_provider == "google":
        return f"google / {settings.google_model or '（未设置）'}"
    return f"{settings.llm_provider} / （未知）"


class ModelSelector:
    """运行时选模型：密钥只来自 settings（.env），页面只选"哪家 + 型号"，存在 root/settings.json；
    没有页面选择时用 settings 里的 LLM_PROVIDER 和对应型号。"""

    def __init__(self, settings, root: Path):
        self._settings = settings
        self._root = Path(root)
        self._cache: dict = {}
        self._lock = threading.Lock()

    def current(self) -> dict:
        choice = novels.read_model_choice(self._root)
        if choice and choice["provider"] in _BY_ID:
            return {"provider": choice["provider"], "model": choice["model"], "source": "页面选择"}
        provider = self._settings.llm_provider
        p = _BY_ID.get(provider)
        model = getattr(self._settings, p["model_field"]) if p else ""
        return {"provider": provider, "model": model, "source": "环境变量"}

    def options(self) -> list:
        s = self._settings
        return [
            {
                "id": p["id"],
                "label": p["label"],
                "has_key": bool(getattr(s, p["key_field"])),
                "default_model": getattr(s, p["model_field"]),
            }
            for p in PROVIDERS
        ]

    def choose(self, provider: str, model: str) -> dict:
        p = _BY_ID.get(provider)
        if p is None:
            raise InvalidInput(f"未知的模型提供方：{provider!r}")
        model = (model or "").strip()
        if not model:
            raise InvalidInput("型号不能为空")
        if not getattr(self._settings, p["key_field"]):
            raise InvalidInput(f"未配置 {p['env_key']}，请先在 .env 里加上并重启")
        novels.write_model_choice(self._root, provider, model)
        return self.current()

    def get_model(self) -> BaseChatModel:
        cur = self.current()
        return self._model(cur["provider"], cur["model"])

    def get_pick_model(self) -> BaseChatModel:
        """挑写作技巧用的模型。SKILL_PICK_MODEL 是按 .env 里 LLM_PROVIDER 那一家填的型号：
        没填、或页面换到了别家，就用主模型。"""
        provider = self.current()["provider"]
        name = self._settings.skill_pick_model
        if not name or provider != self._settings.llm_provider:
            return self.get_model()
        return self._model(provider, name)

    def _model(self, provider: str, model: str) -> BaseChatModel:
        key = (provider, model)
        with self._lock:
            if key not in self._cache:  # make_model 抛错就不进缓存
                p = _BY_ID.get(provider)
                fields = {"llm_provider": provider}
                if p:
                    fields[p["model_field"]] = model
                self._cache[key] = make_model(replace(self._settings, **fields))
            return self._cache[key]

    def describe(self) -> str:
        cur = self.current()
        return f"{cur['provider']} / {cur['model'] or '（未设置）'}（{cur['source']}）"


def load_prompt(name: str) -> str:
    """读 prompts/{name}.md。读这个目录的文件只在这里写一处。"""
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


EMPTY_REPLY = "模型返回了空内容，请重试"
_LIMITED = "被限流或额度用完了，请稍后重试，或检查账户额度"
_TIMED_OUT = "等模型回复超时了，请重试；反复超时就检查网络"
_ORIGINAL_MAX = 300  # 提示后面括号里的原文最多这么长

# 调用失败按 HTTP 状态码归类成人话和该怎么做：(最小码, 最大码, 说明)。认不出的归到"调用模型失败：原说明"
_STATUS_HINTS = (
    (402, 402, "账户余额不足，请充值后重试"),  # 在 401–403 之前：先匹配到的算
    (401, 403, "API key 无效或没有权限，请检查 .env 里的 key 后重启"),
    (429, 429, _LIMITED),
    (500, 599, "模型服务商那边出错了，请稍后重试"),
)
# 没有状态码时按异常类型名归类：不 import 各家的异常类（项目支持多个提供方），名字里带这些词就算
_NAME_HINTS = (
    ("Timeout", _TIMED_OUT),
    ("Connection", "连不上模型服务，请检查网络后重试"),
)
# 有些提供方的异常既没有状态码、类型名也看不出来，只能看原文（小写后找这些词）
_TEXT_HINTS = (
    (("429", "quota", "rate limit", "resource_exhausted", "resource exhausted", "too many requests"), _LIMITED),
    (("timed out", "timeout", "deadline"), _TIMED_OUT),
    (("no generations", "empty response", "no content"), EMPTY_REPLY),
)


def call_failed(exc: Exception) -> LLMError:
    """调用模型失败的统一说法（写章、规划、聊天都走这里）：openai / httpx / google 的异常种类很多，包成我们自己的类型。"""
    full = trace.redact(str(exc))  # 先过滤再截断：截在 key 中间就认不出了
    original = full[:_ORIGINAL_MAX]
    code = getattr(exc, "status_code", None)
    by_status = (h for low, high, h in _STATUS_HINTS if isinstance(code, int) and low <= code <= high)
    by_name = (h for word, h in _NAME_HINTS if word in type(exc).__name__)
    by_text = (h for words, h in _TEXT_HINTS if any(w in original.lower() for w in words))
    hint = next(by_status, None) or next(by_name, None) or next(by_text, None)
    if hint is None:
        return LLMError(f"调用模型失败：{full}")
    return LLMError(f"{hint}（{original}）" if original else hint)


def _config(tags: list[str], role: str) -> dict:
    """运行配置：tags 带块名（用量统计按它归块），metadata 给排查轨迹认块名和角色。"""
    return {"tags": tags, "metadata": trace.labels(role, tags)}


def invoke_text(model: BaseChatModel, messages: list, *, tags: list[str], role: str = "") -> str:
    """调用一次模型，返回回复文本。tags 交给回调（用量统计按它归块）；调用失败和空回复都包成 LLMError。
    role 是提示词名：排查轨迹记它，测试补充输入按它找该角色的补充文字（见 test_input.py）。"""
    messages = test_input.apply(role, messages)
    try:
        reply = model.invoke(messages, config=_config(tags, role)).text
    except Exception as exc:
        raise call_failed(exc) from exc
    if not reply:
        raise LLMError(EMPTY_REPLY)
    return reply


def stream_text(model: BaseChatModel, messages: list, *, tags: list[str], role: str = "") -> Iterator[str]:
    """流式调用一次模型，逐块给出文本。出错和一块文本都没有的空回复，规则和 invoke_text 相同。"""
    messages = test_input.apply(role, messages)
    got_text = False
    try:
        # closing：消费方半路放弃时立刻断开和模型的连接，不等垃圾回收
        with closing(model.stream(messages, config=_config(tags, role))) as chunks:
            for chunk in chunks:
                if chunk.text:
                    got_text = True
                    yield chunk.text
    except Exception as exc:
        raise call_failed(exc) from exc
    if not got_text:
        raise LLMError(EMPTY_REPLY)


def ask(
    model: BaseChatModel,
    role: str,
    user: str,
    parse: Callable[[str], Any],
    format_retries: int = 0,
    *,
    block: str = "",
    system: str | None = None,
    on_retry: Callable[[int], None] | None = None,
):
    """用 prompts/{role}.md 作系统提示词问一次模型，把回复交给 parse。parse 抛 AgentOutputError 时再问 format_retries 次，
    重问的用户消息末尾带上上一次不合格的原因（不带上次的回复），原因也记一条日志：原样重问只能靠运气。
    block 是用量统计的块名，空则记为"未分类"。提示词里有 {{占位符}} 要先填的，调用方自己填好传 system。
    on_retry(n) 在每次重问前调用（n 从 1 起），给要向作者显示进度的调用方用。"""
    system = load_prompt(role) if system is None else system
    message = user
    for attempt in range(format_retries + 1):
        reply = invoke_text(
            model,
            [SystemMessage(system), HumanMessage(message)],
            tags=[block_tag(block)] if block else [],
            role=role,
        )
        try:
            return parse(reply)
        except AgentOutputError as exc:
            # 只重试"格式不对"。调用失败（LLMError）不会走到这里：网络或鉴权问题，再试也没用。
            if attempt == format_retries:
                raise
            _log.warning("%s 的回复不合格，第 %d 次重问：%s", role, attempt + 1, exc)
            if on_retry:
                on_retry(attempt + 1)
            message = f"{user}\n\n上次输出不合格：{exc}\n请改正后重新输出，格式不变。"
