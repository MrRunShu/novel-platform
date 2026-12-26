"""给一项任务取配好的模型，并算出它的容量和压缩点。"""

import logging
import threading
import time
from dataclasses import asdict, dataclass
from enum import Enum

import httpx
from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from novel_platform.errors import InvalidInput, LLMError
from novel_platform.llm import model_filter, skill_search, trace
from novel_platform.llm.client import call_failed, is_bad_key, status_of
from novel_platform.llm.providers import PROVIDERS, ModelFacts, NotAModelService, Provider, find
from novel_platform.storage.app_settings import (
    Access,
    AppSettings,
    ModelChoice,
    SettingsStore,
    checked_access,
)
from novel_platform.storage.model_lists import Listed, ModelLists

_log = logging.getLogger(__name__)
_AUTO_STEPS = (80, 70, 60, 40, 20)  # 没选过时从这几档里挑
_AUTO_LIMIT = 200_000  # 历史越长每次调用越贵，所以容量再大也不等到更多才压
_NEARLY_FULL = 95  # 关掉自动压缩后，用到容量的百分之几仍然要压：再涨服务商就报错
_UNKNOWN_CONTEXT = 128_000  # 不知道容量时按这么大防着快装满
_ASK_EVERY = 600  # 同一家的模型清单，这么多秒之内不重复问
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
    effort: str  # 选好的那一档；空是没选，或这个模型不支持
    default_effort: str  # 没选时实际是哪一档；空是不知道
    efforts: tuple[str, ...] | None  # 能选哪几档；None 是还没查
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
        self._lists = ModelLists(store.beside("model_lists.json"))
        self._asked: dict[str, float] = {}  # 每家的清单上次是什么时候问的
        self._checked: set[tuple[str, str]] = set()  # 这次启动查过资料的（服务商，模型）；存着的可能是旧版的库说的
        self._gone: dict[str, set[str]] = {}  # 每家的内置模型里，刚问到的清单上没有的；没问到就不下结论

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
            self._asked[provider_id] = time.monotonic()
            self._keep(provider, listed or [])  # 换了地址，原来那份清单也就不算数了
            self._after_change(provider_id)
        return listed is not None

    def disconnect(self, provider_id: str) -> None:
        with self._changing:
            self._latest[provider_id] = object()
            self.store.disconnect(provider_id)
            self._lists.put_listed(provider_id, [])
            self._after_change(provider_id)

    def refresh(self, provider_id: str) -> None:
        """联网再问一次已连接的一家有哪些模型，问到的从 overview 里看。刚问过就不问；问不到不报错，接着用上次的。"""
        provider = find(provider_id, self._providers)
        access = self.store.access(provider_id)
        if access is None:
            raise InvalidInput("尚未连接该服务商。")
        with self._changing:
            asked = self._asked.get(provider_id)
            if asked is not None and time.monotonic() - asked < _ASK_EVERY:
                return
            self._asked[provider_id] = time.monotonic()
            before = self._latest.get(provider_id)
        try:
            listed = _ask_models(provider, access, "获取模型列表失败")
        except (InvalidInput, LLMError) as exc:
            _log.info("%s：%s", provider.label, exc)
            listed = None
        with self._changing:
            if self._latest.get(provider_id) is not before:  # 等的时候换了密钥、地址，或移除了
                return
            if listed is None:
                self._gone.pop(provider_id, None)
            else:
                self._keep(provider, listed)

    def _keep(self, provider: Provider, listed: list[Listed]) -> None:
        """存下刚问到的清单。"""
        offered = {name for m in listed for name in (m.name, model_filter.undated(m.name))}
        self._gone[provider.id] = {name for name, _ in provider.models if name not in offered} if listed else set()
        self._lists.put_listed(provider.id, model_filter.for_writing(listed, provider.not_chat))

    def look_up(self) -> None:
        """把 overview 里标着 unchecked 的模型资料查好、存下。要加载那几家的库，第一次要几秒。"""
        for view in self.overview()["providers"]:
            provider = find(view["id"], self._providers)
            names = [m["name"] for m in view["models"] if m["unchecked"]]
            if names:
                facts = {name: provider.facts(name) for name in names}
                self._lists.add_looked_up(
                    provider.id, [Listed(n, f.context, f.efforts, f.default_effort) for n, f in facts.items()]
                )
                self._checked.update((provider.id, name) for name in names)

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
        """设置页和聊天输入框下面一栏要的全部数据，可以直接当接口的返回。没有密钥，只有填没填和末尾几位。

        只读存下来的东西，不加载哪一家的库：打开设置的人在等。没查过的模型资料由 look_up 补。
        """
        now = _Now(self.store)
        default, tasks = self._choice_view(now, None), {t.value: self._choice_view(now, t) for t in Task}
        picks = [pick for view in (default, *tasks.values()) for pick in (view["chosen"], view["using"]) if pick]
        in_use = {p.id: [x["model"] for x in picks if x["provider"] == p.id] for p in self._providers}
        return {
            "providers": [self._provider_view(now, p, in_use[p.id]) for p in self._providers],
            "default": default,
            "tasks": tasks,
            "compact_at": now.settings.compact_at,
            "skill_search": {"enabled": not self._skill_search.problem, "problem": self._skill_search.problem},
        }

    def _choice(self, now: _Now, task: Task | None, look_up: bool = True) -> ModelChoice:
        """定下用哪家、哪个模型、多大的思考强度。task=None 是问默认模型。look_up 见 _facts。

        强度先看任务自己的；没设（或模型没有那一档）又用默认模型的，跟着默认模型的。
        """
        own = now.settings.tasks.get(task.value, ModelChoice()) if task else ModelChoice()
        picked = self._picked(now, own)
        wanted = [own.effort] if picked is own else [own.effort, now.settings.default.effort]
        # 没选强度就不查资料：第一次查要导入那家的包，要一两秒
        provider = find(picked.provider, self._providers)
        effort = ""
        if any(wanted):
            levels = self._facts(now.settings, provider, picked.model, look_up).efforts or ()
            effort = next((e for e in wanted if e in levels), "")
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

    def _info(self, settings: AppSettings, choice: ModelChoice, look_up: bool = True) -> ModelInfo:
        provider = find(choice.provider, self._providers)
        facts = self._facts(settings, provider, choice.model, look_up)
        return ModelInfo(
            provider=provider.id,
            provider_label=provider.label,
            model=choice.model,
            effort=choice.effort,
            default_effort=facts.default_effort,
            efforts=facts.efforts,
            context=facts.context,
            compact_at=compact_tokens(facts.context, settings.compact_at),
            full_at=compact_tokens(facts.context, "off"),
            recommended_percent=recommended_percent(facts.context) if facts.context else None,
        )

    def _choice_view(self, now: _Now, task: Task | None) -> dict:
        """chosen 是用户选的原样（可能全空），using 是实际用的；用不了时 using 是 None，problem 说原因。"""
        chosen = now.settings.tasks.get(task.value, ModelChoice()) if task else now.settings.default
        view = {"chosen": chosen.model_dump(), "using": None, "problem": ""}
        try:
            choice = self._choice(now, task, look_up=False)
            view["problem"] = self._problem(now, find(choice.provider, self._providers))
            if not view["problem"]:
                view["using"] = asdict(self._info(now.settings, choice, look_up=False))
        except (LLMError, InvalidInput) as exc:
            view["problem"] = str(exc)
        return view

    def _facts(self, settings: AppSettings, provider: Provider, model: str, look_up: bool = True) -> ModelFacts:
        """用户填的长度最优先：同一个名字，自己搭的服务可能开得更小。再看服务商的清单，它没说的才看查到的资料。

        look_up=False 只看以前查到、存下来的：现查要加载那家的库，最慢的几秒。
        """
        entry = settings.providers.get(provider.id)
        typed = next((m.context for m in entry.models if m.name == model), None) if entry else None
        said = self._lists.listed(provider.id).get(model, Listed(model))
        context, efforts, default = typed or said.context, said.efforts, ""
        if context is None or efforts is None:
            own = dict(provider.models).get(model, ModelFacts(None))
            saved = self._lists.looked_up(provider.id).get(
                model, Listed(model, own.context, own.efforts or None, own.default_effort)
            )
            known = provider.facts(model) if look_up else saved
            context, efforts = context or known.context, known.efforts if efforts is None else efforts
            default = known.default_effort
        return ModelFacts(context, efforts, default)

    def _provider_view(self, now: _Now, provider: Provider, in_use: list[str]) -> dict:
        entry = now.settings.providers.get(provider.id)
        try:
            access = now.access(provider.id)
            tail = access.tail if access else None
        except InvalidInput:  # 钥匙串用不了也要能打开设置页
            tail = None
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
            "models": self._model_rows(now.settings, provider, in_use, connected),
        }

    def _model_rows(self, settings: AppSettings, provider: Provider, in_use: list[str], connected: bool) -> list[dict]:
        """内置的在最前，然后是清单上没有、用户还留着的（手动加的、收藏的、选中的），其余按服务商给的先后。"""
        entry = settings.providers.get(provider.id)
        built_in = [name for name, _ in provider.models]
        own = [m.name for m in entry.models] if entry else []
        kept = [*own, *(entry.favorites if entry else ()), *in_use]
        listed, gone = self._lists.listed(provider.id), self._gone.get(provider.id, ())
        names = dict.fromkeys([*built_in, *(n for n in kept if n not in listed), *listed])

        def row(name: str) -> dict:
            facts = self._facts(settings, provider, name, look_up=False)
            said = listed.get(name, Listed(name))
            # 清单上几百个，只是列着的不查
            matters = connected and name in {*built_in, *own, *in_use} and None in (said.context, said.efforts)
            return {
                "name": name,
                "built_in": name in built_in,
                "own": name in own and name not in built_in,
                "in_use": name in in_use,
                "gone": name in gone,  # 服务商已经不提供
                "unchecked": matters and (provider.id, name) not in self._checked,
                "context": facts.context,
                "efforts": facts.efforts,
            }

        return [row(name) for name in names]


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


def recommended_percent(context: int) -> int:
    """不超过 20 万 token 的最大一档；都超过就用最低的 20%。"""
    return next((p for p in _AUTO_STEPS if context * p <= _AUTO_LIMIT * 100), _AUTO_STEPS[-1])


def compact_tokens(context: int | None, choice: int | str | None) -> int:
    """聊天用到多少 token 时自动压缩。choice 同 AppSettings.compact_at。"""
    if context is None:  # 百分比没有意义，只防着装满
        return _UNKNOWN_CONTEXT * _NEARLY_FULL // 100
    percent = _NEARLY_FULL if choice == "off" else choice or recommended_percent(context)
    return context * percent // 100
