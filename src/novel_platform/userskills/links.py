"""按作者粘贴的链接，把 Skill 下载到内存里。只认 https；不许连这台电脑和内网，每次跳转都重新查一遍。

没有代理时，先查出域名的地址、检查，再连查过的那个地址：只查不钉住，域名中途换个指向就绕过去了。
系统设了代理时由代理去连，这里查到的地址不算数，只看域名本身。
"""

import ipaddress
import re
import socket
import time
import unicodedata
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote, unquote

import httpx

from novel_platform.errors import InvalidInput
from novel_platform.userskills.reading import SIZE_MAX, too_big

_SECONDS = 30.0
_HOPS = 5  # 最多跟着跳几次
_KINDS = (".md", ".zip")
_HEADERS = {"User-Agent": "Mozilla/5.0", "Accept": "*/*", "Accept-Encoding": "identity"}
_UNKNOWN = (
    "这个链接认不出来。能用的有：GitHub 的仓库、文件夹、文件页，和直接指向 .md、.zip 的链接。别的请先下载下来，再选文件"
)
_INSIDE = "这个链接指向这台电脑或内网，不能用"
_FAKE = ipaddress.ip_network("198.18.0.0/15")  # 有的代理软件把外网域名都解析到这里，再由它转出去
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_OUR_NAMES = ("localhost", "local", "internal", "intranet", "lan", "home", "corp", "home.arpa")
_NUMBER = re.compile(r"(?:0x[0-9a-f]*|\d+)(?:\.(?:0x[0-9a-f]*|\d+)){0,3}", re.IGNORECASE)


@dataclass(frozen=True)
class Fetched:
    """name 是文件名；inside 是只要压缩包里的哪个文件夹，空是全部。两样都原样交给 reading.read。"""

    name: str
    data: bytes
    inside: str = ""


def lookup(host: str) -> list[str]:
    """这个域名的地址。"""
    return list(dict.fromkeys(x[4][0] for x in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))


def system_proxy(host: str) -> str:
    """系统给 https 设的代理；没设、或设了这个域名不走代理，是空串。"""
    found = urllib.request.getproxies()
    proxy = found.get("https") or found.get("all") or ""
    if not proxy or urllib.request.proxy_bypass(host):
        return ""
    return proxy if "://" in proxy else f"http://{proxy}"


def fetch(
    url: str,
    *,
    transport: httpx.BaseTransport | None = None,
    lookup: Callable[[str], list[str]] = lookup,
    proxy: Callable[[str], str] = system_proxy,
) -> Fetched:
    """下载。认不出、不让连、下不来、太大，都抛 InvalidInput 说清。后面三样只有测试才换。"""
    address, inside = _downloadable(_parsed(url.strip()))
    deadline = time.monotonic() + _SECONDS
    try:
        for _ in range(_HOPS + 1):
            found = _once(address, deadline, transport, lookup, proxy)
            if isinstance(found, bytes):
                return Fetched(_name_of(address), found, inside)
            address = _parsed(str(address.join(found)))
    except httpx.TimeoutException as exc:
        raise InvalidInput(f"下载超过 {_SECONDS:.0f} 秒还没完，停下了。请检查网络，或下载下来再选文件") from exc
    except (httpx.HTTPError, httpx.InvalidURL, ImportError, OSError, ValueError) as exc:
        raise InvalidInput(f"下载失败，连不上「{address.host}」。请检查网络和代理，或下载下来再选文件") from exc
    raise InvalidInput("这个链接一直跳转，没有下载")


def _parsed(url: str) -> httpx.URL:
    try:
        found = httpx.URL(url)
        host = found.host
    except (httpx.InvalidURL, UnicodeError, ValueError, TypeError) as exc:
        raise InvalidInput(_UNKNOWN) from exc
    if found.scheme != "https" or not host:
        raise InvalidInput("只能用 https:// 开头的链接")
    if found.userinfo:
        raise InvalidInput("链接里带着用户名或密码，不能用")
    return found


def _downloadable(url: httpx.URL) -> tuple[httpx.URL, str]:
    """(能直接下载的地址, 只要压缩包里的哪个文件夹)。"""
    if url.host in ("github.com", "www.github.com"):
        owner, _, rest = url.path.strip("/").partition("/")
        repo, _, rest = rest.partition("/")
        kind, _, rest = rest.partition("/")
        ref, _, path = rest.partition("/")
        repo = repo.removesuffix(".git")
        if owner and repo and (not kind or (kind == "tree" and ref)):
            archive = f"https://github.com/{quote(owner)}/{quote(repo)}/archive/{quote(ref or 'HEAD')}.zip"
            return httpx.URL(archive), path.strip("/")
        if repo and kind in ("blob", "raw") and path.lower().endswith(_KINDS):
            raw = "/".join(map(quote, (owner, repo, ref, path)))
            return httpx.URL(f"https://raw.githubusercontent.com/{raw}"), ""
    if not url.path.lower().endswith(_KINDS):
        raise InvalidInput(_UNKNOWN)
    return url, ""


def _name_of(url: httpx.URL) -> str:
    return unquote(url.path.rstrip("/").rpartition("/")[2]) or "下载的文件"


def _once(address: httpx.URL, deadline: float, transport, lookup, proxy) -> bytes | str:
    """连一次，返回内容；要跳转就返回跳去哪里。"""
    host = address.host.rstrip(".")
    _refuse_ours(host)
    through = proxy(host)
    left = _left(deadline)
    headers, more, target = dict(_HEADERS), {}, address
    if not through:
        target = address.copy_with(host=_safe_address(host, lookup))
        port = f":{address.port}" if address.port else ""
        headers["Host"] = f"{address.raw_host.decode('ascii')}{port}"
        more = {"extensions": {"sni_hostname": address.raw_host.decode("ascii")}}  # 证书照原来的域名验
    # trust_env 关掉：用不用代理上面已经定了，也不带这台电脑上存着的登录信息
    given = {"transport": transport} if transport else {"proxy": through or None}
    with (
        httpx.Client(trust_env=False, follow_redirects=False, timeout=left, **given) as client,
        client.stream("GET", target, headers=headers, **more) as reply,
    ):
        if reply.is_redirect:
            return reply.headers["location"]
        _check_reply(reply, address)
        return _body(reply, deadline)


def _check_reply(reply: httpx.Response, address: httpx.URL) -> None:
    if reply.status_code in (401, 403, 404):
        raise InvalidInput(f"链接打不开：没有这个文件，或要登录才能看（{address.host} 回了 {reply.status_code}）")
    if reply.status_code != 200:
        raise InvalidInput(f"链接打不开：{address.host} 回了 {reply.status_code}，请稍后重试")
    if reply.headers.get("content-type", "").lower().startswith("text/html"):
        raise InvalidInput("这个链接打开是一张网页，不是文件。请先下载下来，再选文件")
    if reply.headers.get("content-encoding", "identity").lower() != "identity":
        raise InvalidInput("对方发来的内容又压了一层，没有读。请先下载下来，再选文件")


def _body(reply: httpx.Response, deadline: float) -> bytes:
    parts, size = [], 0
    for part in reply.iter_raw():
        size += len(part)
        if size > SIZE_MAX:
            raise too_big("链接里的文件")
        parts.append(part)
        _left(deadline)
    return b"".join(parts)


def _left(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise httpx.ReadTimeout("到时间了")
    return left


# ---- 不许连这台电脑和内网 ----


def _refuse_ours(host: str) -> None:
    """只看域名本身：写死的地址，和一看就是自己人的名字。"""
    host = unicodedata.normalize("NFKC", host).lower().rstrip(".")
    if any(host == x or host.endswith(f".{x}") for x in _OUR_NAMES):
        raise InvalidInput(_INSIDE)
    written = _written_address(host)
    if written is not None and not _outside(written):
        raise InvalidInput(_INSIDE)
    if written is None and "." not in host:  # 外面的网站没有不带点的
        raise InvalidInput(_INSIDE)


def _written_address(host: str):
    """域名的位置上直接写着地址就返回它。127.1、2130706433、0x7f000001 这些怪写法系统也认。"""
    try:
        return ipaddress.ip_address(host.strip("[]").partition("%")[0])
    except ValueError:
        pass
    if not _NUMBER.fullmatch(host):
        return None
    try:
        return ipaddress.ip_address(socket.inet_aton(host))
    except (OSError, ValueError) as exc:
        raise InvalidInput(_INSIDE) from exc


def _safe_address(host: str, lookup: Callable[[str], list[str]]) -> str:
    """查出地址、每一个都查过，返回要连的那一个。"""
    if written := _written_address(host):  # 前面查过了
        return str(written)
    try:
        found = lookup(host)
    except (OSError, UnicodeError) as exc:
        raise InvalidInput(f"找不到「{host}」这个网站，请检查链接和网络") from exc
    places = [ipaddress.ip_address(x.partition("%")[0]) for x in found]
    if not places or any(not _outside(x) and x not in _FAKE for x in places):
        raise InvalidInput(_INSIDE)
    return str(places[0])


def _outside(place: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if place.version == 6:  # 有几种 IPv6 地址里包着一个 IPv4 地址，连的其实是它
        inner = place.ipv4_mapped or place.sixtofour
        if place in _NAT64:
            inner = ipaddress.IPv4Address(int(place) & 0xFFFFFFFF)
        if inner is not None:
            return _outside(inner)
    return place.is_global and not (place.is_multicast or place.is_reserved or place.is_unspecified)
