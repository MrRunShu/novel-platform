"""十家模型服务商、四种接口。加一家：在 PROVIDERS 里加一行；加一种接口：写一个 _make_、一个 _list_ 函数和一个 Interface。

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
from typing import NamedTuple

import httpx
from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from novel_platform.errors import InvalidInput
from novel_platform.storage.model_lists import Listed

EFFORTS = (
    "none",
    "minimal",
    "low",
    "medium",
    "high",
    "xhigh",
    "max",
)  # 从不思考到最高；每个模型有哪几档照官方的，不增不减
_NO_KEY = SecretStr("not-needed")
_log = logging.getLogger(__name__)
_LIMITS = {"timeout": 180, "max_retries": 1}
# 2026-12-25 查过 Google 的弃用页：现在的稳定版。换型号要重建技巧索引（索引记着型号，会自己重建）：不同型号的向量不能放在一起比
GOOGLE_EMBED_MODEL = "gemini-embedding-2"
_LIST_SECONDS = 20  # 作者点了「验证」在等
_CLAUDE_OUTPUT = 32_000  # 不写的话，库对不认识的新模型只要 4096，长一点的章会被截断；思考也算在里面
_ENV_PREFIXES = ("OPENAI_", "ANTHROPIC_", "DEEPSEEK_", "GOOGLE_", "GEMINI_")
_env_lock = threading.Lock()
# LangChain 的资料里，OpenAI 这两档写的是上下文总长；官方写明最多能输入的是后面的数（2026-12-25 核实）
_INPUT_OF_TOTAL = {1_050_000: 922_000, 400_000: 272_000}


class NotAModelService(Exception):
    """这个地址有回应，但回的不是模型列表。"""


@dataclass(frozen=True)
class Interface:
    """一种接口：要装哪个包、怎么建模型对象、怎么问服务商有哪些模型。

    make 收（模型名、密钥、地址、思考强度，空串是不指定）。lister 收（密钥、地址），联网去问；
    出错抛 httpx 的异常或 NotAModelService，密钥不对一定要报错。
    """

    package: str  # pip 里的名字
    module: str
    make: Callable[[str, SecretStr, str, str], BaseChatModel]
    lister: Callable[[str, str], list[Listed]]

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
    efforts: tuple[str, ...] | None = ()  # 能选的思考强度；空是不能选，None 是还没查
    default_effort: str = ""  # 没选时实际是哪一档；空是不知道


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    interface: Interface
    default_url: str  # 空是没有默认地址，要用户填
    models: tuple[tuple[str, ModelFacts], ...] = ()
    needs_key: bool = True
    not_chat: tuple[str, ...] = ()  # 这家的清单里，名字带这些词的也不能聊天写字；通用的见 model_filter

    @property
    def missing_package(self) -> str:
        """还要装哪个包；装好了是空串。"""
        return "" if find_spec(self.interface.module) else self.interface.package

    def build(self, model: str, key: SecretStr | None, base_url: str = "", effort: str = "") -> BaseChatModel:
        """建模型对象，不联网。没装包时抛 ImportError。effort 要是模型支持的，不支持的服务商会拒绝整个请求。"""
        return self.interface.build(model, key or _NO_KEY, self._address(base_url), effort)

    def list_models(self, key: SecretStr | None, base_url: str = "") -> list[Listed]:
        """联网问这家有哪些模型；不花钱，所以也拿它验证密钥。出错时抛什么见 Interface。"""
        return self.interface.lister((key or _NO_KEY).get_secret_value(), self._address(base_url))

    def _address(self, base_url: str) -> str:
        address = base_url or self.default_url
        if not address:  # 不给地址的话，库会用 OpenAI 的，把密钥发到那里
            raise InvalidInput("请填写 API 地址。")
        return address

    def facts(self, model: str) -> ModelFacts:
        """先信 LangChain 随包带的模型资料，它没有的才用自己写的。"""
        own = dict(self.models).get(model, ModelFacts(None))
        if self.missing_package:
            return own
        profile = _profile(self.interface, model)
        efforts = tuple(e for e in EFFORTS if e in profile.get("reasoning_effort_levels", ())) or own.efforts
        size = profile.get("max_input_tokens")
        default = profile.get("reasoning_effort_default") or own.default_effort
        return ModelFacts(_INPUT_OF_TOTAL.get(size, size) or own.context, efforts, default)


@lru_cache(maxsize=512)
def _profile(interface: Interface, model: str) -> dict:
    """资料只挂在建好的模型对象上，所以用假密钥建一个来取。"""
    try:
        return dict(interface.build(model, _NO_KEY, "http://localhost", "").profile or {})
    except Exception:  # noqa: BLE001 建不出来也只是查不到资料；真用到时会再建一次，那时报错
        _log.warning("查不到模型 %s 的资料", model, exc_info=True)
        return {}


def _make_deepseek(model: str, key: SecretStr, url: str, effort: str) -> BaseChatModel:
    from novel_platform.llm.deepseek import ThinkingDeepSeek

    extra = {"reasoning_effort": effort} if effort else {}
    return ThinkingDeepSeek(model=model, api_key=key, base_url=url, stream_usage=True, **_LIMITS, **extra)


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
    from langchain_anthropic import ChatAnthropic

    extra = {"effort": effort} if effort else {}
    built = ChatAnthropic(
        model=model, api_key=key, base_url=url, stream_usage=True, max_tokens=_CLAUDE_OUTPUT, **_LIMITS, **extra
    )
    built.max_tokens = min(_CLAUDE_OUTPUT, (built.profile or {}).get("max_output_tokens") or _CLAUDE_OUTPUT)
    # 它的客户端到第一次用才建，那时环境变量已经放回来了，所以现在就建好
    _ = built._client, built._async_client
    return built


class Embedder(NamedTuple):
    embed_documents: Callable[[list[str]], list[list[float]]]
    embed_query: Callable[[str], list[float]]


def google_embeddings(key: SecretStr, url: str) -> Embedder:
    """Google 的向量接口（技巧检索用）。没有超时：已装的 langchain-google-genai 4.4.3 不认。
    这个型号不看 task_type，哪边是搜的话、哪边是被搜的资料要写在文字里，格式是官方文档定的。"""
    with _provider_env_hidden():
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        google = GoogleGenerativeAIEmbeddings(model=GOOGLE_EMBED_MODEL, google_api_key=key, base_url=url)
    return Embedder(
        lambda texts: google.embed_documents([f"title: none | text: {t}" for t in texts]),
        lambda text: google.embed_query(f"task: search result | query: {text}"),
    )


def _get(url: str, headers: dict[str, str]) -> httpx.Response:
    answer = httpx.get(url, headers=headers, timeout=_LIST_SECONDS)
    if not answer.is_success:  # 不用 raise_for_status：它的报错里没有服务商说的话
        raise httpx.HTTPStatusError(answer.text, request=answer.request, response=answer)
    return answer


def _ask_list(url: str, headers: dict[str, str], field: str, name: str) -> list[dict]:
    """取回列表里的每一项；field 是装列表的字段，name 是每一项里放名字的字段。
    直接发请求，不用各家的库：四种接口都只是带着密钥取一个 JSON，库还会悄悄用上别的软件的环境变量。"""
    answer = _get(url, headers)
    try:
        items = answer.json()[field]
        if isinstance(items, list) and all(isinstance(m[name], str) for m in items):
            return items
    except (ValueError, KeyError, TypeError):
        pass
    raise NotAModelService(url)


def _size(tokens: object) -> int | None:
    return tokens if isinstance(tokens, int) and tokens > 0 else None


def _part(item: dict, name: str) -> dict:
    """一项里的一小块；没有、是空的、不是一块都当空的：兼容 OpenAI 接口的服务各写各的。"""
    part = item.get(name)
    return part if isinstance(part, dict) else {}


def _list_openai(key: str, url: str) -> list[Listed]:
    """OpenAI 自己只给名字；Kimi、OpenRouter 还给长度，OpenRouter 还给输出类型和思考强度。"""

    def one(m: dict) -> Listed:
        levels = _part(m, "reasoning").get("supported_efforts")
        efforts = tuple(e for e in EFFORTS if e in levels) if isinstance(levels, list) else None
        return Listed(m["id"], _size(m.get("context_length")), efforts)

    items = _ask_list(f"{url}/models", {"Authorization": f"Bearer {key}"}, "data", "id")
    return [one(m) for m in items if "text" in (_part(m, "architecture").get("output_modalities") or ["text"])]


def _list_openrouter(key: str, url: str) -> list[Listed]:
    # 它的模型列表谁都能看，看不出密钥对不对，所以另外问一次这把密钥
    _get(f"{url}/key", {"Authorization": f"Bearer {key}"})
    return _list_openai(key, url)


def _list_anthropic(key: str, url: str) -> list[Listed]:
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}

    def one(m: dict) -> Listed:
        levels = _part(_part(m, "capabilities"), "effort")
        efforts = tuple(e for e in EFFORTS if _part(levels, e).get("supported")) if levels else None
        return Listed(m["id"], _size(m.get("max_input_tokens")), efforts)

    items = _ask_list(f"{url}/v1/models?limit=1000", headers, "data", "id")
    return [one(m) for m in items if m.get("lifecycle") != "retired"]  # 停用的也还列着，但已经不能用


def _list_google(key: str, url: str) -> list[Listed]:
    items = _ask_list(f"{url}/v1beta/models?pageSize=1000", {"x-goog-api-key": key}, "models", "name")
    chat = [m for m in items if "generateContent" in m.get("supportedGenerationMethods", [])]
    return [Listed(m["name"].removeprefix("models/"), _size(m.get("inputTokenLimit"))) for m in chat]


_DEEPSEEK = Interface("langchain-deepseek", "langchain_deepseek", _make_deepseek, _list_openai)
_GOOGLE = Interface("langchain-google-genai", "langchain_google_genai", _make_google, _list_google)
_OPENAI = Interface("langchain-openai", "langchain_openai", _make_openai, _list_openai)
_OPENROUTER = Interface("langchain-openai", "langchain_openai", _make_openai, _list_openrouter)
_ANTHROPIC = Interface("langchain-anthropic", "langchain_anthropic", _make_anthropic, _list_anthropic)

_IN_PACKAGE = ModelFacts(None)  # 上下文长度和档位在 LangChain 的模型资料里有，不另写
_CLAUDE = ModelFacts(1_000_000, ("low", "medium", "high"))
_DEEPSEEK_V4 = ModelFacts(
    None, ("none", "low", "high", "max"), "none"
)  # 官方没选时是「高」；这里没选就不思考，见 deepseek.py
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
            ("deepseek-flash", _DEEPSEEK_V4),
            ("deepseek-v4-pro", _DEEPSEEK_V4),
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
        not_chat=("babbage", "davinci", "gpt-3.5-turbo-instruct"),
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
        not_chat=("live", "lyria"),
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
        not_chat=("wan", "wanx", "cosyvoice", "paraformer", "sambert"),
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
        not_chat=("cogview", "cogvideox"),
    ),
    Provider(
        "openrouter",
        "OpenRouter",
        _OPENROUTER,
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
