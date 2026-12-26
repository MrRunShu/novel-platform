"""全软件一份的设置：连了哪些服务商、默认模型和各项任务用什么模型、聊天什么时候自动压缩、书放在哪。

设置文件里没有密钥。密钥单独放在 KeyStore 后面：软件用系统的钥匙串，测试用内存里的。
"""

import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, TypeVar
from urllib.parse import urlsplit

import keyring
from keyring.errors import NoKeyringError
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from novel_platform.errors import InvalidInput

if os.name == "nt":
    import msvcrt
else:
    import fcntl

T = TypeVar("T")
KEYRING_SERVICE = "novel-platform"  # 改了它，用户存着的密钥就都找不到了
_KEY_MAX = 1280  # Windows 的一条凭据最多 2560 字节，存的时候一个字符占两字节
_TAIL = 4
_TAIL_MIN_KEY = 12  # 比这短的密钥不给看末尾：四位已经占掉太多
_RETRY_SECONDS = 1.0  # 杀毒软件、别的程序短暂占着文件时，重试这么久
_LOCK_SECONDS = 10.0  # 等另一个进程写完最多等这么久
_PAUSE = 0.005
_SECRET_MIN = 8  # 比这短的不是真的密钥（本地服务随手填的 ollama 之类），去掉它会把正常的字也挖空
_lock = threading.RLock()  # 放模块级：同一个文件可能有两个实例
_seen: set[str] = set()  # 这次运行里经手过的密钥，给 hide_keys 用

Effort = Literal["", "none", "minimal", "low", "medium", "high", "xhigh", "max"]


class _Part(BaseModel):
    # 多出来的字段当成坏文件报出来：悄悄忽略的话，下一次写入就把它丢了
    model_config = ConfigDict(frozen=True, extra="forbid")


class ModelChoice(_Part):
    """都空是没选。没选模型时 effort 仍然算数：用默认模型，只改思考强度。"""

    provider: str = ""
    model: str = ""
    effort: Effort = ""


class OwnModel(_Part):
    """用户手动加的模型。context 是最多能输入多少 token，空着是不知道。"""

    name: str = Field(min_length=1)
    context: int | None = Field(default=None, gt=0)


class ProviderEntry(_Part):
    base_url: str = ""  # 空是用这家的默认地址
    models: tuple[OwnModel, ...] = ()
    favorites: tuple[str, ...] = ()  # 收藏的模型名
    keyless: bool = False  # 地址换了、密钥还没换好：存着的那把是旧地址的，不能用


class AppSettings(_Part):
    books_dir: str = ""  # 放书的文件夹，在设置里换过才有
    providers: dict[str, ProviderEntry] = {}  # 按连接的先后排
    default: ModelChoice = ModelChoice()
    tasks: dict[str, ModelChoice] = {}  # 有哪些任务由 llm.models.Task 定
    compact_at: Literal[20, 40, 60, 70, 80, 90, "off"] | None = None  # 用到容量的百分之几；空是没选过


@dataclass(frozen=True)
class Access:
    """连一家服务商要用的东西。"""

    base_url: str
    key: SecretStr | None

    @property
    def tail(self) -> str | None:
        """密钥的末尾几位，能给人看；None 是没填，密钥太短时是空串。"""
        if self.key is None:
            return None
        text = self.key.get_secret_value()
        return text[-_TAIL:] if len(text) >= _TAIL_MIN_KEY else ""


def hide_keys(text: str) -> str:
    """把经手过的密钥原文从一段文字里去掉，还没存下的也算。写日志、给页面看服务商的报错之前过一遍。"""
    with _lock:
        keys = sorted(_seen, key=len, reverse=True)  # 先换长的：一把密钥可能是另一把的开头
    for key in keys:
        text = text.replace(key, "（密钥已隐藏）")
    return text


def checked_access(key: SecretStr | None, base_url: str) -> Access:
    """用户填的密钥和地址：去掉首尾空白，不合格就拒绝。之后 hide_keys 认得这把密钥。"""
    return Access(_clean_url(base_url), _remember(_clean_key(key)))


def _remember(key: SecretStr | None) -> SecretStr | None:
    if key and len(text := key.get_secret_value()) >= _SECRET_MIN:
        with _lock:
            _seen.add(text)
    return key


class KeyStore(Protocol):
    """SettingsStore 调用时已经拿着锁，实现里不用再锁。"""

    def get(self, provider: str) -> SecretStr | None: ...

    def set(self, provider: str, key: SecretStr) -> None: ...

    def delete(self, provider: str) -> None:
        """没有这一家也不报错。"""


class KeyringStore:
    """密钥放在系统的钥匙串里（Windows 是凭据管理器）。没有能用的钥匙串就报错，不退回明文文件。"""

    def get(self, provider: str) -> SecretStr | None:
        text = _in_keyring(keyring.get_password, *_entry_name(provider))
        return SecretStr(text) if text else None

    def set(self, provider: str, key: SecretStr) -> None:
        _in_keyring(keyring.set_password, *_entry_name(provider), key.get_secret_value())

    def delete(self, provider: str) -> None:
        if self.get(provider):
            _in_keyring(keyring.delete_password, *_entry_name(provider))


def _entry_name(provider: str) -> tuple[str, str]:
    """(服务名, 用户名)。每家一个服务名：几家共用一个的话，Windows 上每存一把都要把上一把挪走重写。"""
    return f"{KEYRING_SERVICE}/{provider}", provider


def _in_keyring(do: Callable[..., T], *args: str) -> T:
    try:
        return do(*args)
    except NoKeyringError:
        problem = "这台电脑没有可用的系统钥匙串，无法保存或读取 API 密钥。请启用系统的钥匙串或凭据管理器后重试。"
    except Exception as exc:  # noqa: BLE001 各个系统的钥匙串抛的种类不一样
        problem = f"读写系统钥匙串失败，请确认它没有被锁住或禁用后重试。原因：{hide_keys(str(exc))}"
    # 在 except 外面抛：原来的异常里可能带着密钥
    raise InvalidInput(problem)


class SettingsStore:
    """设置的读和改。每次改都是锁住、整份读出、改、原子写回：多个线程、多个进程同时改都不会互相盖掉。

    读出来的 AppSettings 里没有密钥。密钥原文只从 access() 出去，包在 SecretStr 里。
    读不了、写不了、文件坏了都抛 InvalidInput。这里不认识有哪些服务商，连接请走 llm.models.Models.connect。
    """

    def __init__(self, path: Path, keys: KeyStore):
        self._path = Path(path)
        self._keys = keys
        self._depth = 0  # 同一个线程里嵌套拿锁的层数，由 _lock 保护

    def beside(self, name: str) -> Path:
        """和设置放在一起的另一个文件。"""
        return self._path.with_name(name)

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
            if entry is None:
                return None
            return Access(entry.base_url, None if entry.keyless else _remember(self._keys.get(provider)))

    def connect(self, provider: str, key: SecretStr | None, base_url: str = "") -> None:
        """连一家服务商，或换掉它的密钥和地址；手动加的模型留着。不验证密钥能不能用。"""
        access = checked_access(key, base_url)
        with self._locked():
            before = self.read()
            entry = before.providers.get(provider)
            if entry and entry.base_url == access.base_url and not entry.keyless:
                self._put_key(provider, access.key)
                return
            new = (entry or ProviderEntry()).model_copy(update={"base_url": access.base_url})
            # 三步走：先记下新地址、标明存着的那把密钥不能用，再换密钥，最后去掉标记。
            # 断在哪一步都不会把旧密钥发到新地址；密钥没存成就整个放回去
            self._put_entry(provider, new.model_copy(update={"keyless": True}))
            try:
                self._put_key(provider, access.key)
            except Exception:
                self._change(lambda s: dict(before))
                raise
            self._put_entry(provider, new.model_copy(update={"keyless": False}))

    def _put_key(self, provider: str, key: SecretStr | None) -> None:
        if key:
            self._keys.set(provider, key)
        else:
            self._keys.delete(provider)

    def _put_entry(self, provider: str, entry: ProviderEntry) -> None:
        self._change(lambda s: {"providers": {**s.providers, provider: entry}})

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
            left = {
                "models": tuple(m for m in entry.models if m.name != name),
                "favorites": tuple(f for f in entry.favorites if f != name),
            }
            return {
                "providers": {**s.providers, provider: entry.model_copy(update=left)},
                **_without(s, lambda c: (c.provider, c.model) == (provider, name)),
            }

        self._change(change)

    def set_favorite(self, provider: str, name: str, on: bool) -> None:
        def change(s: AppSettings) -> dict:
            entry = _entry(s, provider)
            names = tuple(f for f in entry.favorites if f != name) + ((name,) if on else ())
            return {"providers": {**s.providers, provider: entry.model_copy(update={"favorites": names})}}

        self._change(change)

    def set_default(self, provider: str = "", model: str = "", effort: Effort = "") -> None:
        """没单独选模型的任务用它；都不给就是取消。"""
        choice = _choice(provider, model, effort)
        self._change(lambda s: {"default": choice}, needs=provider)

    def assign(self, task: str, provider: str = "", model: str = "", effort: Effort = "") -> None:
        """给一项任务选模型和思考强度；都不给就是取消选择。"""
        choice = _choice(provider, model, effort)
        self._change(lambda s: {"tasks": {**s.tasks, task: choice}}, needs=provider)

    def set_books_dir(self, path: Path) -> None:
        self._change(lambda s: {"books_dir": str(path)})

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
            # 没动过的不写：多出一格，这台电脑上旧一点的软件会把整份设置当成坏的
            _write_durably(self._path, new.model_dump_json(indent=2, exclude_defaults=True) + "\n")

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


def _choice(provider: str, model: str, effort: str) -> ModelChoice:
    if bool(provider) != bool(model):
        raise InvalidInput("服务商和模型要一起选。")
    return _checked(ModelChoice, provider=provider, model=model, effort=effort)


def _without(settings: AppSettings, gone: Callable[[ModelChoice], bool]) -> dict:
    """去掉不能再用的模型选择。任务改用默认模型，单独设的思考强度留着；默认模型的强度是给那个模型设的，一起去掉。"""
    return {
        "tasks": {t: ModelChoice(effort=c.effort) if gone(c) else c for t, c in settings.tasks.items()},
        "default": ModelChoice() if gone(settings.default) else settings.default,
    }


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
    if len(text) > _KEY_MAX:
        raise InvalidInput(f"API 密钥太长（{len(text)} 个字符，最多 {_KEY_MAX} 个），请检查是不是多粘了内容。")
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
        for left in path.parent.glob(f"{path.name}.*.tmp"):  # 拿着锁还在的，是断电留下的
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
