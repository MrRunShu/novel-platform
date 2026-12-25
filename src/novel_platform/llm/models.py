"""给一项任务取配好的模型，并算出它的容量和压缩点。"""

import threading
from dataclasses import asdict, dataclass
from enum import Enum

from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from novel_platform.errors import InvalidInput, LLMError
from novel_platform.llm.providers import PROVIDERS, Provider, find
from novel_platform.storage.app_settings import Access, AppSettings, ModelChoice, SettingsStore, TaskChoice

_AUTO_STEPS = (80, 70, 60, 40, 20)  # 没选过时从这几档里挑
_AUTO_LIMIT = 200_000  # 历史越长每次调用越贵，所以容量再大也不等到更多才压
_NEARLY_FULL = 95  # 关掉自动压缩后，用到容量的百分之几仍然要压：再涨服务商就报错
_UNKNOWN_CONTEXT = 128_000  # 不知道容量时按这么大防着快装满
_NONE_READY = "还没有可用的模型。请在「设置」的「服务商」里连接一家，并选择或添加模型。"


class Task(str, Enum):
    """要用模型的六种活。"""

    CHAT = "chat"
    WORLD = "world"
    PLOT = "plot"
    REVIEW = "review"
    WRITING = "writing"
    AFTER = "after_chapter"


@dataclass(frozen=True)
class ModelInfo:
    """一项任务现在用的模型。"""

    provider: str
    provider_label: str
    model: str
    effort: str  # 空是没选，或这个模型不支持
    efforts: tuple[str, ...]
    context: int | None  # 最多能输入多少 token
    compact_at: int  # 用到多少 token 自动压缩
    recommended_percent: int | None  # 没选过压缩点时用的百分比；不知道容量时是 None


class Models:
    """设置改了立刻生效：每次都按当前设置认模型，模型对象按密钥和地址缓存。"""

    def __init__(self, store: SettingsStore, providers: tuple[Provider, ...] = PROVIDERS):
        self._store = store
        self._providers = providers
        self._built: dict[tuple, tuple] = {}
        self._lock = threading.Lock()

    def connect(self, provider_id: str, key: SecretStr | None, base_url: str = "") -> None:
        """连一家服务商，或换掉它的密钥和地址。不验证密钥能不能用。"""
        provider = find(provider_id, self._providers)
        if provider.needs_key and not (key and key.get_secret_value().strip()):
            raise InvalidInput("请填写 API 密钥。")
        if not (base_url.strip() or provider.default_url):
            raise InvalidInput("请填写 API 地址。")
        self._store.connect(provider_id, key, base_url)

    def get(self, task: Task) -> BaseChatModel:
        """任务自己没选模型时用默认模型，默认也没选就用最先连上的一家。选好的那个不能用就报错，不悄悄换成别的。"""
        settings = self._store.read()
        choice = self._choice(settings, task)
        provider = find(choice.provider, self._providers)
        if problem := self._problem(settings, provider):
            raise LLMError(problem)
        access = self._store.access(provider.id)
        if access is None:  # 刚刚被移除
            raise LLMError(f"尚未连接 {provider.label}。")
        name = (provider.id, choice.model, choice.effort)
        with self._lock:
            made_with, model = self._built.get(name, (None, None))
            if made_with != access:
                model = self._build(provider, choice, access)
                self._built[name] = (access, model)
            return model

    def info(self, task: Task) -> ModelInfo:
        settings = self._store.read()
        return self._info(settings, self._choice(settings, task))

    def overview(self) -> dict:
        """设置页和聊天输入框下面一栏要的全部数据，可以直接当接口的返回。没有密钥，只有填没填和末尾几位。"""
        settings = self._store.read()
        return {
            "providers": [self._provider_view(settings, p) for p in self._providers],
            "default": self._choice_view(settings, None),
            "tasks": {t.value: self._choice_view(settings, t) for t in Task},
            "compact_at": settings.compact_at,
        }

    def _choice(self, settings: AppSettings, task: Task | None) -> TaskChoice:
        """定下用哪家、哪个模型、多大的思考强度。task=None 是问默认模型。表里没有的服务商（新版软件写的设置）当没选。"""
        known = {p.id: p for p in self._providers}
        own = settings.tasks.get(task.value, TaskChoice()) if task else TaskChoice()
        picked = next((c for c in (own, settings.default) if c.provider in known), None)
        if picked is None:
            picked = self._first_usable(settings, known)
        efforts = known[picked.provider].facts(picked.model).efforts
        effort = own.effort if own.effort in efforts else ""
        return TaskChoice(provider=picked.provider, model=picked.model, effort=effort)

    def _first_usable(self, settings: AppSettings, known: dict[str, Provider]) -> ModelChoice:
        for provider_id, entry in settings.providers.items():
            if provider := known.get(provider_id):
                names = [name for name, _ in provider.models] + [m.name for m in entry.models]
                if names and not self._problem(settings, provider):
                    return ModelChoice(provider=provider_id, model=names[0])
        raise LLMError(_NONE_READY)

    def _problem(self, settings: AppSettings, provider: Provider) -> str:
        """已连接的一家现在为什么不能用；能用是空串。"""
        if package := provider.missing_package:
            return f"{provider.label} 需要安装 {package}。"
        if provider.needs_key and self._store.key_tail(provider.id) is None:
            return f"尚未填写 {provider.label} 的 API 密钥，请在「设置」的「服务商」里填写。"
        entry = settings.providers.get(provider.id)
        if not (provider.default_url or (entry and entry.base_url)):
            return f"尚未填写 {provider.label} 的 API 地址，请在「设置」的「服务商」里填写。"
        return ""

    def _build(self, provider: Provider, choice: TaskChoice, access: Access) -> BaseChatModel:
        try:
            return provider.build(choice.model, access.key, access.base_url, choice.effort)
        except Exception as exc:  # noqa: BLE001 各家的异常种类不可数
            reason = self._store.redact(str(exc))
        # 在 except 外面抛：原来的异常里可能带着密钥
        raise LLMError(f"{provider.label} 的模型 {choice.model} 用不了：{reason}")

    def _info(self, settings: AppSettings, choice: TaskChoice) -> ModelInfo:
        provider = find(choice.provider, self._providers)
        context, efforts = _context(settings, provider, choice.model), provider.facts(choice.model).efforts
        return ModelInfo(
            provider=provider.id,
            provider_label=provider.label,
            model=choice.model,
            effort=choice.effort,
            efforts=efforts,
            context=context,
            compact_at=compact_tokens(context, settings.compact_at),
            recommended_percent=recommended_percent(context) if context else None,
        )

    def _choice_view(self, settings: AppSettings, task: Task | None) -> dict:
        """chosen 是用户选的原样（可能全空），using 是实际用的；用不了时 using 是 None，problem 说原因。"""
        chosen = settings.tasks.get(task.value, TaskChoice()) if task else settings.default
        view = {"chosen": chosen.model_dump(), "using": None, "problem": ""}
        try:
            choice = self._choice(settings, task)
            view["problem"] = self._problem(settings, find(choice.provider, self._providers))
            if not view["problem"]:
                view["using"] = asdict(self._info(settings, choice))
        except (LLMError, InvalidInput) as exc:
            view["problem"] = str(exc)
        return view

    def _provider_view(self, settings: AppSettings, provider: Provider) -> dict:
        entry = settings.providers.get(provider.id)
        try:
            tail = self._store.key_tail(provider.id)
        except InvalidInput:  # 密钥文件坏了也要能打开设置页，不然没地方重新填
            tail = None
        own = [m.name for m in entry.models] if entry else []
        built_in = [name for name, _ in provider.models]
        return {
            "id": provider.id,
            "label": provider.label,
            "needs_key": provider.needs_key,
            "default_url": provider.default_url,
            "missing_package": provider.missing_package,
            "connected": entry is not None and (tail is not None or not provider.needs_key),
            "has_key": tail is not None,
            "key_tail": tail or "",
            "base_url": entry.base_url if entry else "",
            "models": [
                {
                    "name": name,
                    "own": name not in built_in,
                    "context": _context(settings, provider, name),
                    "efforts": provider.facts(name).efforts,
                }
                for name in built_in + [n for n in own if n not in built_in]
            ],
        }


def _context(settings: AppSettings, provider: Provider, model: str) -> int | None:
    """用户填的最优先：同一个名字，自己搭的服务可能开得更小。"""
    entry = settings.providers.get(provider.id)
    typed = next((m.context for m in entry.models if m.name == model), None) if entry else None
    return typed or provider.facts(model).context


def recommended_percent(context: int) -> int:
    """不超过 20 万 token 的最大一档；都超过就用最低的 20%。"""
    return next((p for p in _AUTO_STEPS if context * p <= _AUTO_LIMIT * 100), _AUTO_STEPS[-1])


def compact_tokens(context: int | None, choice: int | str | None) -> int:
    """聊天用到多少 token 时自动压缩。choice 同 AppSettings.compact_at。"""
    if context is None:  # 百分比没有意义，只防着装满
        return _UNKNOWN_CONTEXT * _NEARLY_FULL // 100
    percent = _NEARLY_FULL if choice == "off" else choice or recommended_percent(context)
    return context * percent // 100
