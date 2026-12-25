"""给模型层测试用的一道拦：只许连本机。连别处当场报错，而且测试一定失败（被测的代码可能把那个错误接住）。

用法：测试文件里 `from only_local import only_local  # noqa: F401`，对整个文件生效。
"""

import socket

import pytest

_LOCAL = ("127.0.0.1",)


@pytest.fixture(autouse=True)
def only_local(monkeypatch):
    blocked = []

    def guard(real):
        def call(*args, **kw):
            address = next(
                (a for a in args if isinstance(a, tuple)), args[0]
            )  # connect 收 (主机, 端口)，getaddrinfo 收主机
            host = address[0] if isinstance(address, tuple) else address
            if host not in _LOCAL:
                blocked.append(host)
                raise OSError(f"测试里不许连外网：{host}")
            return real(*args, **kw)

        return call

    monkeypatch.setattr(socket.socket, "connect", guard(socket.socket.connect))
    monkeypatch.setattr(socket.socket, "connect_ex", guard(socket.socket.connect_ex))
    monkeypatch.setattr(socket, "getaddrinfo", guard(socket.getaddrinfo))
    # 走代理的话连的是本机代理，拦不住。设成 * 之后，系统设置里的代理也不会用
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "*")
    yield blocked
    assert not blocked, f"测试连了外网：{blocked}"
