"""按链接下载 Skill：换成能下载的地址，挡住这台电脑和内网，钉住查过的地址。一次都不真的联网。"""

import threading
import time

import httpx
import pytest
from skill_kit import main, pack

from novel_platform.errors import InvalidInput
from novel_platform.userskills import links, reading

OUT = "93.184.216.34"


class Net:
    """假的网络。pages 是 {完整地址: 回复}，seen 是真连过的 (连的主机, 认的域名, 证书按哪个域名验)。"""

    def __init__(self, pages: dict[str, httpx.Response], places: dict[str, str] | None = None, proxy: str = ""):
        self.pages, self.places, self.proxy, self.seen, self.asked = pages, places or {}, proxy, [], []

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.seen.append((request.url.host, request.headers["host"], request.extensions.get("sni_hostname")))
        self.headers = request.headers
        return self.pages[f"https://{request.headers['host']}{request.url.raw_path.decode()}"]

    def _lookup(self, host: str) -> list[str]:
        self.asked.append(host)
        return [self.places.get(host, OUT)]

    def fetch(self, url: str) -> links.Fetched:
        transport = httpx.MockTransport(self._answer)
        return links.fetch(url, transport=transport, lookup=self._lookup, proxy=lambda host: self.proxy)


def ok(data: str | bytes, **headers) -> httpx.Response:
    data = data.encode() if isinstance(data, str) else data
    return httpx.Response(200, stream=httpx.ByteStream(data), headers=headers)


def jump(to: str) -> httpx.Response:
    return httpx.Response(302, headers={"location": to})


def test_a_direct_file_is_read_from_the_address_that_was_checked():
    net = Net({"https://a.com/x/%E5%90%AC%E9%9B%AA.md": ok(main())})
    got = net.fetch(" https://a.com/x/听雪.md ")
    assert got.name == "听雪.md" and reading.read([(got.name, got.data)])[0][0].name == "听雪"
    assert net.seen == [(OUT, "a.com", "a.com")]
    assert not {"cookie", "referer", "authorization"} & set(net.headers)


@pytest.mark.parametrize(
    ("url", "real", "inside"),
    [
        ("https://github.com/o/r", "https://github.com/o/r/archive/HEAD.zip", ""),
        ("https://github.com/o/r.git", "https://github.com/o/r/archive/HEAD.zip", ""),
        ("https://github.com/o/r/tree/main/skills/a", "https://github.com/o/r/archive/main.zip", "skills/a"),
        ("https://github.com/o/r/blob/main/a/SKILL.md", "https://raw.githubusercontent.com/o/r/main/a/SKILL.md", ""),
        ("https://b.com/a.zip?x=1", "https://b.com/a.zip?x=1", ""),
    ],
)
def test_pages_become_something_that_can_be_downloaded(url, real, inside):
    got = Net({real: ok("x")}).fetch(url)
    assert (got.data, got.inside) == (b"x", inside)


def test_a_folder_in_a_repository_goes_all_the_way():
    data = pack({"r-main/a/SKILL.md": main("听雪"), "r-main/b/SKILL.md": main("观火"), "r-main/b/x.py": "x"})
    net = Net(
        {
            "https://github.com/o/r/archive/main.zip": jump("https://codeload.github.com/o/r/zip/main"),
            "https://codeload.github.com/o/r/zip/main": ok(data),
        }
    )
    got = net.fetch("https://github.com/o/r/tree/main/b")
    [found], _ = reading.read([(got.name, got.data)], got.inside)
    assert found.name == "观火" and found.programs == ["x.py"] and net.asked == ["github.com", "codeload.github.com"]


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1/a.md",
        "https://192.168.1.1/a.md",
        "https://[::1]/a.md",
        "https://[::ffff:10.0.0.1]/a.md",
        "https://[64:ff9b::7f00:1]/a.md",
        "https://2130706433/a.md",
        "https://127.1/a.md",
        "https://0x7f.0.0.1/a.md",
        "https://198.18.0.1/a.md",
        "https://localhost/a.md",
        "https://localhost./a.md",
        "https://a.localhost/a.md",
        "https://nas/a.md",
        "https://nas.local/a.md",
    ],
)
@pytest.mark.parametrize("proxy", ["", "http://127.0.0.1:7890"])
def test_this_computer_and_the_local_network_are_refused(url, proxy):
    net = Net({}, proxy=proxy)
    with pytest.raises(InvalidInput, match="这台电脑或内网"):
        net.fetch(url)
    assert net.seen == [] == net.asked


@pytest.mark.parametrize("place", ["127.0.0.1", "10.1.2.3", "169.254.169.254", "fe80::1%3", "0.0.0.0", "224.0.0.1"])
def test_a_name_that_points_inside_is_refused(place):
    net = Net({}, places={"evil.com": place})
    with pytest.raises(InvalidInput, match="内网"):
        net.fetch("https://evil.com/a.md")
    assert net.seen == []


def test_every_jump_is_checked_again():
    net = Net({"https://a.com/a.md": jump("https://b.com/a.md")}, places={"b.com": "192.168.0.9"})
    with pytest.raises(InvalidInput, match="内网"):
        net.fetch("https://a.com/a.md")
    assert [x[1] for x in net.seen] == ["a.com"]
    with pytest.raises(InvalidInput, match="https://"):
        Net({"https://a.com/a.md": jump("http://a.com/a.md")}).fetch("https://a.com/a.md")
    with pytest.raises(InvalidInput, match="一直跳转"):
        Net({"https://a.com/a.md": jump("/a.md")}).fetch("https://a.com/a.md")


def test_behind_a_proxy_the_name_is_left_to_the_proxy():
    net = Net({"https://a.com/a.md": ok("x")}, proxy="http://127.0.0.1:7890")
    assert net.fetch("https://a.com/a.md").data == b"x"
    assert net.asked == [] and net.seen == [("a.com", "a.com", None)]


def test_the_made_up_address_of_a_proxy_program_is_let_through():
    net = Net({"https://a.com/a.md": ok("x")}, places={"a.com": "198.18.0.7"})
    assert net.fetch("https://a.com/a.md").data == b"x"


@pytest.mark.parametrize(
    ("url", "why"),
    [
        ("http://a.com/a.md", "https://"),
        ("file:///c:/a.md", "https://"),
        ("a.com/a.md", "https://"),
        ("https://me:pw@a.com/a.md", "用户名或密码"),
        ("https://a.com/page", "认不出来"),
        ("https://github.com/o/r/issues", "认不出来"),
        ("https://", "https://"),
    ],
)
def test_a_link_that_cannot_be_used_says_why(url, why):
    with pytest.raises(InvalidInput, match=why):
        Net({}).fetch(url)


def test_what_comes_back_is_checked(monkeypatch):
    def refused(reply, why):
        with pytest.raises(InvalidInput, match=why):
            Net({"https://a.com/a.md": reply}).fetch("https://a.com/a.md")

    refused(httpx.Response(404), "没有这个文件")
    refused(httpx.Response(500), "回了 500")
    refused(ok("<html>", **{"content-type": "text/html; charset=utf-8"}), "一张网页")
    monkeypatch.setattr(links, "SIZE_MAX", 10)
    refused(ok("x" * 11), "太大")


def test_a_jump_to_nowhere_and_a_strange_answer_are_said():
    for reply in (httpx.Response(302), jump("https://[bad/a.md")):
        with pytest.raises(InvalidInput, match="跳去哪里|内网"):
            Net({"https://a.com/a.md": reply}).fetch("https://a.com/a.md")


class Slow(httpx.BaseTransport):
    """一直不回，等人来断开。"""

    def __init__(self) -> None:
        self.closed = threading.Event()

    def handle_request(self, request):
        self.closed.wait(20)
        raise httpx.ReadError("断开了")

    def close(self) -> None:
        self.closed.set()


def test_the_whole_thing_is_cut_off_when_time_is_up(monkeypatch):
    monkeypatch.setattr(links, "_SECONDS", 0.2)
    slow, start = Slow(), time.monotonic()
    with pytest.raises(InvalidInput, match="还没完"):
        links.fetch("https://a.com/a.md", transport=slow, lookup=lambda host: [OUT], proxy=lambda host: "")
    assert slow.closed.wait(2) and time.monotonic() - start < 5

    held, start = threading.Event(), time.monotonic()  # 卡在查域名上
    given = {"transport": Slow(), "proxy": lambda host: ""}
    with pytest.raises(InvalidInput, match="还没完"):
        links.fetch("https://a.com/a.md", lookup=lambda host: [OUT] if held.wait(20) else [], **given)
    held.set()
    assert time.monotonic() - start < 5


def test_no_network_is_said():
    def down(request):
        raise httpx.ConnectError("断了")

    def unknown(host):
        raise OSError("没有这个域名")

    given = {"transport": httpx.MockTransport(down), "proxy": lambda host: ""}
    with pytest.raises(InvalidInput, match="连不上「a.com」"):
        links.fetch("https://a.com/a.md", lookup=lambda host: [OUT], **given)
    with pytest.raises(InvalidInput, match="找不到「a.com」"):
        links.fetch("https://a.com/a.md", lookup=unknown, **given)
