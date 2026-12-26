"""给一项任务取配好的模型，并算出它的容量和压缩点。"""

import threading
from dataclasses import asdict, dataclass
from enum import Enum

import httpx
from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from novel_platform.errors import InvalidInput, LLMError
from novel_platform.llm import skill_search, trace
from novel_platform.llm.client import call_failed, is_bad_key, status_of
from novel_platform.llm.providers import PROVIDERS, Listed, NotAModelService, Provider, find
from novel_platform.storage.app_settings import (
    Access,
    AppSettings,
    ModelChoice,
    SettingsStore,
    checked_access,
)

_AUTO_STEPS = (80, 70, 60, 40, 20)  # 没选过时从这几档里挑
_AUTO_LIMIT = 200_000  # 历史越长每次调用越贵，所以容量再大也不等到更多才压
_NEARLY_FULL = 95  # 关掉自动压缩后，用到容量的百分之几仍然要压：再涨服务商就报错
_UNKNOWN_CONTEXT = 128_000  # 不知道容量时按这么大防着快装满
_NO_LIST = (404, 405, 501)  # 问模型列表时回这几个状态码，是没有这个接口
_NONE_READY = "还没有可用的模型。请在「设置」的「服务商」里连接一家，并选择或添加模型。"


class Task(str, Enum):
    """要用模型的六种活。"""

    CHAT = "chat"
    WORLD = "world"
    PLOT = "plot"
    REVIEW = "review"
    WRITING = "writing"
    AFTER = "after_chapter"


_TASK_NAMES = {
    Task.CHAT: "对话",
    Task.WORLD: "世界观",
    Task.PLOT: "剧情推演",
    Task.REVIEW: "审核",
    Task.WRITING: "正文写作",
    Task.AFTER: "章后更新",
}


@dataclass(frozen=True)
class ModelInfo:
    """一项任务现在用的模型。"""

    provider: str
    provider_label: str
    model: str
    effort: str  # 实际用的那一档；空是由服务商决定，或这个模型不支持
    efforts: tuple[str, ...]
    context: int | None  # 最多能输入多少 token
    compact_at: int  # 用到多少 token 自动压缩
    full_at: int  # 用到多少 token 就快装满了，不压不行
    recommended_percent: int | None  # 没选过压缩点时用的百分比；不知道容量时是 None


class _Now:
    """查一次时看到的设置和密钥。每家的密钥最多读一次：它在系统钥匙串里，不必反复去拿。"""

    def __init__(self, store: SettingsStore):
        self.settings = store.read()
        self._store = store
        self._access: dict[str, Access | None] = {}

    def access(self, provider_id: str) -> Access | None:
        """没连是 None；钥匙串用不了抛 InvalidInput。"""
        if provider_id not in self._access:
            self._access[provider_id] = self._store.access(provider_id)
        return self._access[provider_id]


class Models:
    """设置改了立刻生效：每次都按当前设置认模型，模型对象按密钥和地址缓存。

    store 可以直接拿来改选择、收藏这些；连接和移除服务商要走这里的 connect、disconnect。
    """

    def __init__(self, store: SettingsStore, providers: tuple[Provider, ...] = PROVIDERS):
        self.store = store
        self._providers = providers
        self._skill_search = skill_search.SkillSearch()
        self._built: dict[tuple, tuple] = {}
        self._lock = threading.Lock()
        self._changing = threading.Lock()  # 护着 _latest 和按它决定存不存
        self._latest: dict[str, object] = {}  # 每家最近一次连接或移除；验证要等网络，等完发现不是最近的就作废

    def connect(self, provider_id: str, key: SecretStr | None, base_url: str = "") -> bool:
        """验证密钥，能用才存下；已经连着的就是换密钥和地址。不提供模型列表的服务商没法验证，照样存，返回 False。"""
        provider = find(provider_id, self._providers)
        if provider.needs_key and not (key and key.get_secret_value().strip()):
            raise InvalidInput("请填写 API 密钥。")
        if not (base_url.strip() or provider.default_url):
            raise InvalidInput("请填写 API 地址。")
        access = checked_access(key, base_url)
        this = object()
        with self._changing:
            self._latest[provider_id] = this
        listed = _ask_models(provider, access, "验证失败")
        with self._changing:
            if self._latest[provider_id] is not this:
                raise InvalidInput("验证期间又改过这家服务商，这一次的没有保存。")
            self.store.connect(provider_id, access.key, access.base_url)
            self._after_change(provider_id)
        return listed is not None

    def disconnect(self, provider_id: str) -> None:
        with self._changing:
            self._latest[provider_id] = object()
            self.store.disconnect(provider_id)
            self._after_change(provider_id)

    def available(self, provider_id: str) -> list[Listed] | None:
        """联网问已连接的一家有哪些模型；这家不提供列表是 None。"""
        provider = find(provider_id, self._providers)
        access = self.store.access(provider_id)
        if access is None:
            raise InvalidInput("尚未连接该服务商。")
        return _ask_models(provider, access, "获取模型列表失败")

    def install_skill_search(self) -> None:
        """启动时调一次；之后 Google 的密钥一变，这里自己重装。"""
        google = next((p for p in self._providers if p.id == skill_search.PROVIDER), None)
        if google:
            self._skill_search.install(self.store.access(google.id), google.default_url)

    def _after_change(self, provider_id: str) -> None:
        if provider_id == skill_search.PROVIDER:
            self.install_skill_search()

    def get(self, task: Task) -> BaseChatModel:
        """任务自己没选模型时用默认模型，默认也没选就用最先连上的一家。选好的那个不能用就报错，不悄悄换成别的。"""
        now = _Now(self.store)
        choice = self._choice(now, task)
        provider = find(choice.provider, self._providers)
        if problem := self._problem(now, provider):
            raise LLMError(f"{_TASK_NAMES[task]}用的模型不能用：{problem}")
        access = now.access(provider.id)
        name = (provider.id, choice.model, choice.effort)
        with self._lock:
            made_with, model = self._built.get(name, (None, None))
            if made_with != access:
                model = self._build(provider, choice, access)
                self._built[name] = (access, model)
            return model

    def default_name(self) -> str:
        """默认模型叫什么；没有能用的抛 LLMError。启动时要用，所以不查模型资料。"""
        choice = self._picked(_Now(self.store), ModelChoice())
        return f"{find(choice.provider, self._providers).label} · {choice.model}"

    def info(self, task: Task) -> ModelInfo:
        now = _Now(self.store)
        return self._info(now.settings, self._choice(now, task))

    def overview(self) -> dict:
        """设置页和聊天输入框下面一栏要的全部数据，可以直接当接口的返回。没有密钥，只有填没填和末尾几位。"""
        now = _Now(self.store)
        return {
            "providers": [self._provider_view(now, p) for p in self._providers],
            "default": self._choice_view(now, None),
            "tasks": {t.value: self._choice_view(now, t) for t in Task},
            "compact_at": now.settings.compact_at,
            "skill_search": {"enabled": not self._skill_search.problem, "problem": self._skill_search.problem},
        }

    def _choice(self, now: _Now, task: Task | None) -> ModelChoice:
        """定下用哪家、哪个模型、多大的思考强度。task=None 是问默认模型。

        强度先看任务自己的；没设（或模型没有那一档）又用默认模型的，跟着默认模型的。
        """
        own = now.settings.tasks.get(task.value, ModelChoice()) if task else ModelChoice()
        picked = self._picked(now, own)
        wanted = [own.effort] if picked is own else [own.effort, now.settings.default.effort]
        # 没选强度就不查资料：第一次查要导入那家的包，要一两秒
        provider = find(picked.provider, self._providers)
        effort = next((e for e in wanted if e and e in provider.facts(picked.model).efforts), "")
        return picked.model_copy(update={"effort": effort})

    def _picked(self, now: _Now, own: ModelChoice) -> ModelChoice:
        """自己选的、默认的、最先能用的，依次看。表里没有的服务商（新版软件写的设置）当没选。"""
        known = {p.id: p for p in self._providers}
        picked = next((c for c in (own, now.settings.default) if c.provider in known), None)
        return picked or self._first_usable(now, known)

    def _first_usable(self, now: _Now, known: dict[str, Provider]) -> ModelChoice:
        """最先连上的、能用的那家的第一个模型。一家都不能用时，说第一家缺什么。"""
        problems = []
        for provider_id, entry in now.settings.providers.items():
            if provider := known.get(provider_id):
                names = [name for name, _ in provider.models] + [m.name for m in entry.models]
                if problem := self._problem(now, provider):
                    problems.append(problem)
                elif names:
                    return ModelChoice(provider=provider_id, model=names[0])
        raise LLMError(problems[0] if problems else _NONE_READY)

    def _problem(self, now: _Now, provider: Provider) -> str:
        """已连接的一家现在为什么不能用；能用是空串。"""
        if package := provider.missing_package:
            return f"{provider.label} 需要安装 {package}。"
        access = now.access(provider.id)
        if access is None:
            return f"尚未连接 {provider.label}，请在「设置」的「服务商」里连接。"
        if provider.needs_key and access.key is None:
            return f"尚未填写 {provider.label} 的 API 密钥，请在「设置」的「服务商」里填写。"
        if not (provider.default_url or access.base_url):
            return f"尚未填写 {provider.label} 的 API 地址，请在「设置」的「服务商」里填写。"
        return ""

    def _build(self, provider: Provider, choice: ModelChoice, access: Access) -> BaseChatModel:
        try:
            return provider.build(choice.model, access.key, access.base_url, choice.effort)
        except Exception as exc:  # noqa: BLE001 各家的异常种类不可数
            reason = trace.redact(str(exc))
        # 在 except 外面抛：原来的异常里可能带着密钥
        raise LLMError(f"{provider.label} 的模型 {choice.model} 用不了：{reason}")

    def _info(self, settings: AppSettings, choice: ModelChoice) -> ModelInfo:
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
            full_at=compact_tokens(context, "off"),
            recommended_percent=recommended_percent(context) if context else None,
        )

    def _choice_view(self, now: _Now, task: Task | None) -> dict:
        """chosen 是用户选的原样（可能全空），using 是实际用的；用不了时 using 是 None，problem 说原因。"""
        chosen = now.settings.tasks.get(task.value, ModelChoice()) if task else now.settings.default
        view = {"chosen": chosen.model_dump(), "using": None, "problem": ""}
        try:
            choice = self._choice(now, task)
            view["problem"] = self._problem(now, find(choice.provider, self._providers))
            if not view["problem"]:
                view["using"] = asdict(self._info(now.settings, choice))
        except (LLMError, InvalidInput) as exc:
            view["problem"] = str(exc)
        return view

    def _provider_view(self, now: _Now, provider: Provider) -> dict:
        settings, entry = now.settings, now.settings.providers.get(provider.id)
        try:
            access = now.access(provider.id)
            tail = access.tail if access else None
        except InvalidInput:  # 钥匙串用不了也要能打开设置页
            tail = None
        own = [m.name for m in entry.models] if entry else []
        built_in = [name for name, _ in provider.models]
        connected = entry is not None and (tail is not None or not provider.needs_key)
        return {
            "id": provider.id,
            "label": provider.label,
            "needs_key": provider.needs_key,
            "default_url": provider.default_url,
            "missing_package": provider.missing_package,
            "connected": connected,
            "has_key": tail is not None,
            "key_tail": tail or "",
            "base_url": entry.base_url if entry else "",
            "favorites": entry.favorites if entry else (),
            "models": [
                {
                    "name": name,
                    "own": name not in built_in,
                    # 没连的不查资料：查一次要加载那家的库，最慢的三秒多，刚启动就点设置的人在等
                    "context": _context(settings, provider, name) if connected else None,
                    "efforts": provider.facts(name).efforts if connected else (),
                }
                for name in built_in + [n for n in own if n not in built_in]
            ],
        }


def _ask_models(provider: Provider, access: Access, failed: str) -> list[Listed] | None:
    """这家不提供模型列表是 None：只有自己填地址的才算，默认地址的都提供。别的错都包成给作者看的话，failed 是开头几个字。"""
    if package := provider.missing_package:
        raise InvalidInput(f"{provider.label} 需要安装 {package}。")
    own_address = access.base_url not in ("", provider.default_url)
    try:
        return provider.list_models(access.key, access.base_url)
    except NotAModelService:
        reason = "这个地址不是模型接口，请检查 API 地址。"
    except httpx.ConnectError:
        reason = "连不上这个地址，请检查网络和 API 地址。"
    except Exception as exc:  # noqa: BLE001 服务商会回什么说不准
        if is_bad_key(exc):
            reason = "密钥不正确或没有权限。"
        elif 300 <= (status_of(exc) or 0) < 400:
            reason = "这个地址会跳到别处，请检查 API 地址。"
        elif status_of(exc) not in _NO_LIST:
            reason = str(call_failed(exc))
        elif own_address:
            return None
        else:
            reason = "服务商没有返回模型列表，请稍后重试。"
    # 在 except 外面抛：原来的异常里可能带着密钥
    raise LLMError(f"{failed}：{reason}")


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
