"""全软件一份的设置：连了哪些服务商、默认模型和各项任务用什么模型、聊天什么时候自动压缩。

设置文件里没有密钥。密钥单独放在 KeyStore 后面：现在是设置文件旁边的一个本机文件，换成系统钥匙串时只换这个类。
"""

import json
import logging
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, TypeVar
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from novel_platform.errors import InvalidInput

if os.name == "nt":
    import msvcrt
else:
    import fcntl

T = TypeVar("T")
_log = logging.getLogger(__name__)
_TAIL = 4
_TAIL_MIN_KEY = 12  # 比这短的密钥不给看末尾：四位已经占掉太多
_RETRY_SECONDS = 1.0  # 杀毒软件、别的程序短暂占着文件时，重试这么久
_LOCK_SECONDS = 10.0  # 等另一个进程写完最多等这么久
_PAUSE = 0.005
_lock = threading.RLock()  # 放模块级：同一个文件可能有两个实例

Effort = Literal["", "low", "medium", "high"]


class _Part(BaseModel):
    # 多出来的字段当成坏文件报出来：悄悄忽略的话，下一次写入就把它丢了
    model_config = ConfigDict(frozen=True, extra="forbid")


class ModelChoice(_Part):
    """都空是没选。"""

    provider: str = ""
    model: str = ""


class TaskChoice(ModelChoice):
    """没选模型时 effort 仍然算数：用默认模型，只改思考强度。"""

    effort: Effort = ""


class OwnModel(_Part):
    """用户手动加的模型。context 是最多能输入多少 token，空着是不知道。"""

    name: str = Field(min_length=1)
    context: int | None = Field(default=None, gt=0)


class ProviderEntry(_Part):
    base_url: str = ""  # 空是用这家的默认地址
    models: tuple[OwnModel, ...] = ()


class AppSettings(_Part):
    providers: dict[str, ProviderEntry] = {}  # 按连接的先后排
    default: ModelChoice = ModelChoice()
    tasks: dict[str, TaskChoice] = {}  # 有哪些任务由 llm.models.Task 定
    compact_at: Literal[20, 40, 60, 70, 80, 90, "off"] | None = None  # 用到容量的百分之几；空是没选过


@dataclass(frozen=True)
class Access:
    """连一家服务商要用的东西。"""

    base_url: str
    key: SecretStr | None


class KeyStore(Protocol):
    """SettingsStore 调用时已经拿着锁，实现里不用再锁。"""

    def get(self, provider: str) -> SecretStr | None: ...

    def set(self, provider: str, key: SecretStr) -> None: ...

    def delete(self, provider: str) -> None:
        """没有这一家也不报错。"""


class FileKeyStore:
    """密钥放在本机一个 JSON 文件里，明文；靠用户目录的权限保护。文件坏了时读会报错，写会直接盖掉它。"""

    def __init__(self, path: Path):
        self._path = Path(path)

    def get(self, provider: str) -> SecretStr | None:
        key = self._read().get(provider)
        return SecretStr(key) if key else None

    def set(self, provider: str, key: SecretStr) -> None:
        _write_durably(self._path, json.dumps({**self._read_or_empty(), provider: key.get_secret_value()}))

    def delete(self, provider: str) -> None:
        if self._path.exists():
            left = {k: v for k, v in self._read_or_empty().items() if k != provider}
            _write_durably(self._path, json.dumps(left))

    def _read(self) -> dict[str, str]:
        text = _read_text(self._path)
        keys = {} if text is None else _parse_keys(text)
        if keys is None:
            raise InvalidInput(f"密钥文件已损坏，请重新填写 API 密钥：{self._path}")
        return keys

    def _read_or_empty(self) -> dict[str, str]:
        """只给写用：坏了的文件救不回来，留着它用户就没法重新填。"""
        return _parse_keys(_read_text(self._path) or "{}") or {}


def _parse_keys(text: str) -> dict[str, str] | None:
    """坏了返回 None，不抛 JSON 的异常：它带着整份原文。"""
    try:
        keys = json.loads(text)
    except ValueError:
        return None
    return keys if isinstance(keys, dict) and all(isinstance(v, str) for v in keys.values()) else None


class SettingsStore:
    """设置的读和改。每次改都是锁住、整份读出、改、原子写回：多个线程、多个进程同时改都不会互相盖掉。

    读出来的 AppSettings 里没有密钥。密钥原文只从 access() 出去，包在 SecretStr 里。
    读不了、写不了、文件坏了都抛 InvalidInput。这里不认识有哪些服务商，连接请走 llm.models.Models.connect。
    """

    def __init__(self, path: Path, keys: KeyStore | None = None):
        self._path = Path(path)
        self._keys = keys or FileKeyStore(self._path.with_name("api_keys.json"))
        self._depth = 0  # 同一个线程里嵌套拿锁的层数，由 _lock 保护
        self._seen: set[SecretStr] = set()  # 见过的密钥，给 redact 用

    def read(self) -> AppSettings:
        """没有文件是全空的设置；文件坏了要报出来，当成没设置的话下一次写入会把用户的设置盖掉。"""
        if not self._path.parent.exists():  # 还没存过：不为了读去建文件夹和锁文件
            return AppSettings()
        with self._locked():
            text = _read_text(self._path)
        if text is None:
            return AppSettings()
        try:
            return AppSettings.model_validate_json(text)
        except ValidationError:
            pass
        raise InvalidInput(f"设置文件已损坏，请修正或删除后重试：{self._path}")

    def access(self, provider: str) -> Access | None:
        """没连这家返回 None。地址和密钥一起取：分两次取，中间被改了就会把新密钥发到旧地址。"""
        if provider not in self.read().providers:
            return None
        with self._locked():
            entry = self.read().providers.get(provider)
            return Access(entry.base_url, self._key(provider)) if entry else None

    def key_tail(self, provider: str) -> str | None:
        """None 是没填密钥；密钥太短时是空串。"""
        access = self.access(provider)
        if access is None or access.key is None:
            return None
        text = access.key.get_secret_value()
        return text[-_TAIL:] if len(text) >= _TAIL_MIN_KEY else ""

    def redact(self, text: str) -> str:
        """把密钥原文从一段文字里去掉。写日志、给页面看服务商的报错之前过一遍。永远不抛错：文件读不了时去掉见过的那些。"""
        try:
            for provider in self.read().providers:
                self.access(provider)
        except Exception:  # noqa: BLE001 它常在处理别的错误时用，自己再抛就把那个错误盖住了
            _log.warning("读不到存着的密钥，只能去掉这次运行里见过的")
        with _lock:
            keys = [k.get_secret_value() for k in self._seen]
        # 先换长的：一把密钥可能是另一把的开头
        for key in sorted(keys, key=len, reverse=True):
            text = text.replace(key, "（密钥已隐藏）")
        return text

    def connect(self, provider: str, key: SecretStr | None, base_url: str = "") -> None:
        """连一家服务商，或换掉它的密钥和地址；手动加的模型留着。不验证密钥能不能用。"""
        key = _clean_key(key)
        base_url = _clean_url(base_url)
        with self._locked():
            old = self.read().providers.get(provider, ProviderEntry())
            # 先删旧密钥、最后存新密钥：中途断电最多是没填密钥，不会把一把密钥配到另一个地址上
            self._keys.delete(provider)
            self._change(
                lambda s: {"providers": {**s.providers, provider: old.model_copy(update={"base_url": base_url})}}
            )
            if key:
                self._seen.add(key)
                self._keys.set(provider, key)

    def disconnect(self, provider: str) -> None:
        """移除一家：密钥、手动加的模型、用到它的分配一起清掉。"""
        with self._locked():
            self._keys.delete(provider)
            self._change(
                lambda s: {
                    "providers": {k: v for k, v in s.providers.items() if k != provider},
                    **_without(s, lambda c: c.provider == provider),
                }
            )

    def put_model(self, provider: str, name: str, context: int | None = None) -> None:
        """手动加一个模型；已经有了就改它的上下文长度。"""
        model = _checked(OwnModel, name=name.strip(), context=context)

        def change(s: AppSettings) -> dict:
            entry = _entry(s, provider)
            names = [m.name for m in entry.models]
            models = [model if m.name == model.name else m for m in entry.models]
            models += [] if model.name in names else [model]
            return {"providers": {**s.providers, provider: entry.model_copy(update={"models": tuple(models)})}}

        self._change(change)

    def remove_model(self, provider: str, name: str) -> None:
        """移除手动加的模型，用到它的分配一起清掉。"""

        def change(s: AppSettings) -> dict:
            entry = _entry(s, provider)
            left = tuple(m for m in entry.models if m.name != name)
            return {
                "providers": {**s.providers, provider: entry.model_copy(update={"models": left})},
                **_without(s, lambda c: (c.provider, c.model) == (provider, name)),
            }

        self._change(change)

    def set_default(self, provider: str = "", model: str = "") -> None:
        """没单独选模型的任务用它；都不给就是取消。"""
        choice = _choice(ModelChoice, provider, model)
        self._change(lambda s: {"default": choice}, needs=provider)

    def assign(self, task: str, provider: str = "", model: str = "", effort: Effort = "") -> None:
        """给一项任务选模型和思考强度；都不给就是取消选择。"""
        choice = _choice(TaskChoice, provider, model, effort=effort)
        self._change(lambda s: {"tasks": {**s.tasks, task: choice}}, needs=provider)

    def set_compact_at(self, value: int | str | None) -> None:
        """20／40／60／70／80／90、"off"，或 None（跟着模型走）。"""
        checked = _checked(AppSettings, compact_at=value).compact_at
        self._change(lambda s: {"compact_at": checked})

    def _change(self, change: Callable[[AppSettings], dict], needs: str = "") -> None:
        """change 收现在的设置，返回要换掉的字段。needs 是必须已经连上的服务商。"""
        with self._locked():
            settings = self.read()
            if needs:
                _entry(settings, needs)
            new = AppSettings.model_validate({**dict(settings), **change(settings)})
            _write_durably(self._path, new.model_dump_json(indent=2) + "\n")

    def _key(self, provider: str) -> SecretStr | None:
        key = self._keys.get(provider)
        if key:
            self._seen.add(key)
        return key

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """线程之间用 _lock，进程之间用旁边的 .lock 文件；同一个线程可以嵌套。进程死了，系统会放开文件锁。"""
        with _lock:
            if self._depth:
                yield
                return
            with _readable_errors(self._path):
                self._path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self._path.with_name(self._path.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                _hold(fd, self._path)
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
            finally:
                os.close(fd)  # 关掉就放开了锁


def _entry(settings: AppSettings, provider: str) -> ProviderEntry:
    if provider not in settings.providers:
        raise InvalidInput("尚未连接该服务商。")
    return settings.providers[provider]


def _choice(cls: type[T], provider: str, model: str, **more) -> T:
    if bool(provider) != bool(model):
        raise InvalidInput("服务商和模型要一起选。")
    return _checked(cls, provider=provider, model=model, **more)


def _without(settings: AppSettings, gone: Callable[[ModelChoice], bool]) -> dict:
    """去掉不能再用的模型选择，思考强度留着。"""

    def clear(choice: T) -> T:
        return choice.model_copy(update={"provider": "", "model": ""}) if gone(choice) else choice

    return {"tasks": {t: clear(c) for t, c in settings.tasks.items()}, "default": clear(settings.default)}


def _checked(cls: type[T], **data) -> T:
    try:
        return cls(**data)
    except ValidationError as exc:
        fields = "、".join(str(e["loc"][0]) for e in exc.errors())
    raise InvalidInput(f"设置的值不对：{fields}")


def _clean_key(key: SecretStr | None) -> SecretStr | None:
    text = key.get_secret_value().strip() if key else ""
    # 请求头只能放这些字符；放过去的话，编码报错会带着密钥原文
    if not all("!" <= c <= "~" for c in text):
        raise InvalidInput("API 密钥里不能有空格、中文或换行。")
    return SecretStr(text) if text else None


def _clean_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        ok = parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        ok = False
    # 地址会原样显示出来，不许把密钥藏在里面
    if not ok or parts.username or parts.password or parts.query or parts.fragment:
        raise InvalidInput("API 地址要以 http:// 或 https:// 开头，不能带账号、密钥或参数。")
    return url


@contextmanager
def _readable_errors(path: Path) -> Iterator[None]:
    try:
        yield
    except OSError as exc:
        raise InvalidInput(f"读写设置失败，文件可能被别的程序占用：{path}（{exc.strerror or exc}）") from exc


def _patiently(do: Callable[[], T]) -> T:
    """Windows 上文件被别人短暂打开时会 PermissionError，等一下再试。"""
    end = time.monotonic() + _RETRY_SECONDS
    while True:
        try:
            return do()
        except PermissionError:
            if time.monotonic() >= end:
                raise
            time.sleep(_PAUSE)


def _hold(fd: int, path: Path) -> None:
    """锁住这个已经打开的锁文件。不用 msvcrt 自带的等待：它一秒才试一次。"""
    end = time.monotonic() + _LOCK_SECONDS
    while True:
        try:
            if os.name == "nt":
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            if time.monotonic() >= end:
                raise InvalidInput(f"另一个程序正在修改设置，请稍后重试：{path}") from None
            time.sleep(_PAUSE)


def _read_text(path: Path) -> str | None:
    """没有文件返回 None；不是 UTF-8 的返回空串，由解析的人报文件坏了。"""

    def read() -> str | None:
        try:
            return path.read_text(encoding="utf-8-sig")  # 用记事本改过的文件开头有 BOM
        except FileNotFoundError:
            return None
        except UnicodeDecodeError:
            return ""

    with _readable_errors(path):
        return _patiently(read)


def _write_durably(path: Path, text: str) -> None:
    """写到旁边的临时文件、落到磁盘后再整个换上去。调用的人要拿着锁。

    不用 files.write_text：它换名之前不 fsync，断电可能留下一个空文件。
    """
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with _readable_errors(path):
        for left in path.parent.glob(f"{path.name}.*.tmp"):  # 拿着锁还在的，是断电留下的；里面可能有密钥
            left.unlink(missing_ok=True)
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            _patiently(lambda: os.replace(tmp, path))
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
