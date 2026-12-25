"""十家模型服务商、四种接口。加一家：在 PROVIDERS 里加一行；加一种接口：写一个 _make_ 函数和一个 Interface。

各家的包都在用到时才导入：没装的那几家只是不能选，不影响启动。
"""

import logging
import os
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from importlib.util import find_spec

from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from novel_platform.errors import InvalidInput

EFFORTS = ("low", "medium", "high")  # 界面只有这三档；模型多出来的档位（minimal、xhigh…）不给选
_NO_KEY = SecretStr("not-needed")
_log = logging.getLogger(__name__)
_LIMITS = {"timeout": 180, "max_retries": 1}
_ENV_PREFIXES = ("OPENAI_", "ANTHROPIC_", "DEEPSEEK_", "GOOGLE_", "GEMINI_")
_env_lock = threading.Lock()
# LangChain 的资料里，OpenAI 这两档写的是上下文总长；官方写明最多能输入的是后面的数（2026-12-25 核实）
_INPUT_OF_TOTAL = {1_050_000: 922_000, 400_000: 272_000}


@dataclass(frozen=True)
class Interface:
    """一种接口：要装哪个包、怎么建模型对象。make 收（模型名、密钥、地址、思考强度，空串是不指定）。"""

    package: str  # pip 里的名字
    module: str
    make: Callable[[str, SecretStr, str, str], BaseChatModel]

    def build(self, model: str, key: SecretStr, base_url: str, effort: str) -> BaseChatModel:
        with _provider_env_hidden():
            return self.make(model, key, base_url, effort)


@contextmanager
def _provider_env_hidden() -> Iterator[None]:
    """建模型对象时暂时拿掉各家的环境变量。

    各家的库会从里面读地址、密钥、组织编号和附加的请求头，有些没有参数能关；这些值属于用户的别的软件，发出去就是泄露。
    代理（HTTPS_PROXY 等）不动：连不上外网的人靠它。
    """
    with _env_lock:
        hidden = {k: v for k, v in os.environ.items() if k.startswith(_ENV_PREFIXES)}
        for name in hidden:
            del os.environ[name]
        try:
            yield
        finally:
            os.environ.update(hidden)


@dataclass(frozen=True)
class ModelFacts:
    context: int | None  # 最多能输入多少 token；None 是不知道
    efforts: tuple[str, ...] = ()  # 能选的思考强度；空是不能选


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    interface: Interface
    default_url: str  # 空是没有默认地址，要用户填
    models: tuple[tuple[str, ModelFacts], ...] = ()
    needs_key: bool = True

    @property
    def missing_package(self) -> str:
        """还要装哪个包；装好了是空串。"""
        return "" if find_spec(self.interface.module) else self.interface.package

    def build(self, model: str, key: SecretStr | None, base_url: str = "", effort: str = "") -> BaseChatModel:
        """建模型对象，不联网。没装包时抛 ImportError；思考强度模型不支持就不传，免得服务商拒绝整个请求。"""
        address = base_url or self.default_url
        if not address:  # 不给地址的话，库会用 OpenAI 的，把密钥发到那里
            raise InvalidInput("请填写 API 地址。")
        effort = effort if effort in self.facts(model).efforts else ""
        return self.interface.build(model, key or _NO_KEY, address, effort)

    def facts(self, model: str) -> ModelFacts:
        """先信 LangChain 随包带的模型资料，它没有的才用自己写的。"""
        own = dict(self.models).get(model, ModelFacts(None))
        if self.missing_package:
            return own
        profile = _profile(self.interface, model)
        levels = profile.get("reasoning_effort_levels") or own.efforts
        size = profile.get("max_input_tokens")
        return ModelFacts(_INPUT_OF_TOTAL.get(size, size) or own.context, tuple(e for e in EFFORTS if e in levels))


@lru_cache(maxsize=512)
def _profile(interface: Interface, model: str) -> dict:
    """资料只挂在建好的模型对象上，所以用假密钥建一个来取。"""
    try:
        return dict(interface.build(model, _NO_KEY, "http://localhost", "").profile or {})
    except Exception:  # noqa: BLE001 建不出来也只是查不到资料；真用到时会再建一次，那时报错
        _log.warning("查不到模型 %s 的资料", model, exc_info=True)
        return {}


def _make_deepseek(model: str, key: SecretStr, url: str, effort: str) -> BaseChatModel:
    from langchain_deepseek import ChatDeepSeek

    # 关掉思考：官方要求带工具的对话把 reasoning_content 原样发回，否则返回 400，而 ChatDeepSeek 不会发回（2026-12-25 核实）
    extra = {"extra_body": {"thinking": {"type": "disabled"}}, **({"reasoning_effort": effort} if effort else {})}
    return ChatDeepSeek(model=model, api_key=key, base_url=url, stream_usage=True, **_LIMITS, **extra)


def _make_google(model: str, key: SecretStr, url: str, effort: str) -> BaseChatModel:
    from langchain_google_genai import ChatGoogleGenerativeAI

    extra = {"reasoning_effort": effort} if effort else {}
    built = ChatGoogleGenerativeAI(model=model, api_key=key, base_url=url, **_LIMITS, **extra)
    profile = built.profile or {}
    if profile.get("reasoning_output") or profile.get("reasoning_effort_levels"):
        # 轨迹要记思考摘要。思考块不进 message.text，作者看到的文字不受影响。不会思考的模型收到这一项会报错
        built.include_thoughts = True
    return built


def _make_openai(model: str, key: SecretStr, url: str, effort: str) -> BaseChatModel:
    from langchain_openai import ChatOpenAI

    extra = {"reasoning_effort": effort} if effort else {}
    # stream_usage：地址不是 OpenAI 自己的时，库默认不要用量，聊天就不知道用了多少上下文
    return ChatOpenAI(model=model, api_key=key, base_url=url, stream_usage=True, **_LIMITS, **extra)


def _make_anthropic(model: str, key: SecretStr, url: str, effort: str) -> BaseChatModel:
    # 没核实：本机没装 langchain-anthropic，这里的参数名是凭记忆写的，装上以后要先试
    from langchain_anthropic import ChatAnthropic

    extra = {"effort": effort} if effort else {}
    built = ChatAnthropic(model=model, api_key=key, base_url=url, stream_usage=True, **_LIMITS, **extra)
    # 它的客户端到第一次用才建，那时环境变量已经放回来了，所以现在就建好
    _ = built._client, built._async_client
    return built


_DEEPSEEK = Interface("langchain-deepseek", "langchain_deepseek", _make_deepseek)
_GOOGLE = Interface("langchain-google-genai", "langchain_google_genai", _make_google)
_OPENAI = Interface("langchain-openai", "langchain_openai", _make_openai)
_ANTHROPIC = Interface("langchain-anthropic", "langchain_anthropic", _make_anthropic)

_IN_PACKAGE = ModelFacts(None)  # 上下文长度和档位在 LangChain 的模型资料里有，不另写
_CLAUDE = ModelFacts(1_000_000, EFFORTS)
_KIMI_K3 = ModelFacts(1_048_576, ("low", "high"))

# 核实过没有（2026-12-25 对着各家公开文档查的）：
# - 地址、模型名：都查到了。Gemini 三个模型的长度官方页没写，用的是 LangChain 资料里的。
# - 官方只写了总长、没单独写最多能输入多少的（通义、Kimi、智谱、OpenRouter、DeepSeek、Claude），填的是总长。
PROVIDERS: tuple[Provider, ...] = (
    Provider(
        "deepseek",
        "DeepSeek",
        _DEEPSEEK,
        "https://api.deepseek.com",
        (
            ("deepseek-flash", _IN_PACKAGE),
            ("deepseek-v4-pro", _IN_PACKAGE),
        ),
    ),
    Provider(
        "claude",
        "Claude",
        _ANTHROPIC,
        "https://api.anthropic.com",
        (("claude-opus-5-6", _CLAUDE), ("claude-sonnet-5-6", _CLAUDE), ("claude-haiku-5-5", _CLAUDE)),
    ),
    Provider(
        "openai",
        "OpenAI",
        _OPENAI,
        "https://api.openai.com/v1",
        (
            ("gpt-6-sol", _IN_PACKAGE),
            ("gpt-6-luna", _IN_PACKAGE),
            ("gpt-5.6", _IN_PACKAGE),
            ("gpt-5.4-mini", _IN_PACKAGE),
        ),
    ),
    Provider(
        "google",
        "Google Gemini",
        _GOOGLE,
        "https://generativelanguage.googleapis.com",
        (
            ("gemini-3.6-flash", _IN_PACKAGE),
            ("gemini-3.1-pro-preview", _IN_PACKAGE),
            ("gemini-3.5-flash-lite", _IN_PACKAGE),
        ),
    ),
    Provider(
        "qwen",
        "通义千问",
        _OPENAI,
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        (
            ("qwen-plus", ModelFacts(1_000_000)),
            ("qwen-flash", ModelFacts(1_000_000)),
            ("qwen4-max", ModelFacts(1_000_000)),
        ),
    ),
    Provider(
        "kimi", "Kimi", _OPENAI, "https://api.moonshot.cn/v1", (("kimi-k3.1-pro", _KIMI_K3), ("kimi-k3", _KIMI_K3))
    ),
    Provider(
        "zhipu",
        "智谱",
        _OPENAI,
        "https://open.bigmodel.cn/api/paas/v4",
        (("glm-4.7", ModelFacts(200_000)), ("glm-4.6", ModelFacts(200_000))),
    ),
    Provider(
        "openrouter",
        "OpenRouter",
        _OPENAI,
        "https://openrouter.ai/api/v1",
        (("google/gemini-3.6-flash", ModelFacts(1_048_576)), ("openai/gpt-4o-mini", ModelFacts(128_000))),
    ),
    Provider("local", "本地模型", _OPENAI, "http://localhost:11434/v1", needs_key=False),
    Provider("custom", "自定义", _OPENAI, ""),
)


def find(provider_id: str, providers: tuple[Provider, ...] = PROVIDERS) -> Provider:
    for provider in providers:
        if provider.id == provider_id:
            return provider
    raise InvalidInput(f"没有这家服务商：{provider_id}")
