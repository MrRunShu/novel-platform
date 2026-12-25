"""密钥在测试里放哪：只在内存里。绝不碰真的系统钥匙串（Windows 凭据），那里是用户自己的东西。"""

import os
from typing import ClassVar

import keyring
from keyring.backend import KeyringBackend
from pydantic import SecretStr


class MemoryKeys:
    """app_settings.KeyStore 的内存版。"""

    def __init__(self, keys: dict[str, str] | None = None):
        self.keys = dict(keys or {})

    def get(self, provider: str) -> SecretStr | None:
        key = self.keys.get(provider)
        return SecretStr(key) if key else None

    def set(self, provider: str, key: SecretStr) -> None:
        self.keys[provider] = key.get_secret_value()

    def delete(self, provider: str) -> None:
        self.keys.pop(provider, None)


class OffLimits(KeyringBackend):
    """一碰就报错。touched 记下来：报错可能被软件接住，测试最后要查它。"""

    priority = 0
    touched: ClassVar[list] = []

    def _refuse(self, *names) -> None:
        self.touched.append(names[:2])
        raise RuntimeError("测试里不许碰系统钥匙串")

    get_password = set_password = delete_password = _refuse


def lock_keyring() -> None:
    """这个进程和它起的子进程都碰不到真的钥匙串。"""
    keyring.set_keyring(OffLimits())
    os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.fail.Keyring"
