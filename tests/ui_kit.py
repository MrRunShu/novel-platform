"""浏览器检查共用的东西：一次测试只开一个浏览器、一个本机服务器，五份 test_ui_*.py 都用它。

同一种窗口宽的标签页放在同一个浏览器环境里，vue 和字体只从网上取一次（以前每条测试各取一次，占了大半时间）。
开头只查一次取不取得到 vue：取不到（断网）全部标成「没测」并发一条警告；字体取不到不算失败。
设了环境变量 UI_GALLERY_SHOTS=<文件夹> 就把截图存进去，人工对照画布用。
"""

import json
import os
import re
import sys
import threading
import urllib.request
import warnings
from pathlib import Path

import pytest

GALLERY = Path(__file__).parent / "ui_gallery"
sys.path.insert(0, str(GALLERY))
import serve

SCAN_JS = (GALLERY / "scan.js").read_text(encoding="utf-8")
SHOTS = os.environ.get("UI_GALLERY_SHOTS")
SIZES = {1600: 1000, 1280: 800}
LOCAL = "127.0.0.1"
VUE_URL = re.search(r'"vue":\s*"([^"]+)"', (GALLERY / "index.html").read_text(encoding="utf-8"))[1]


def sync_api_error() -> type[Exception]:
    """playwright 没装时这份文件也要能导入，所以用到才取。"""
    from playwright.sync_api import Error

    return Error


class Site:
    """开着的浏览器和服务器。url(路径) 是演示页的地址，tab(宽) 开一个新标签页。"""

    def __init__(self, browser, port: int):
        self._browser = browser
        self._port = port
        self._contexts: dict[int, object] = {}

    def url(self, path: str) -> str:
        return f"http://{LOCAL}:{self._port}{path}"

    def tab(self, width: int):
        if width not in self._contexts:
            self._contexts[width] = self._browser.new_context(viewport={"width": width, "height": SIZES[width]})
        return self._contexts[width].new_page()


@pytest.fixture(scope="session")
def ui_site():
    sync_api = pytest.importorskip("playwright.sync_api")
    try:
        urllib.request.urlopen(VUE_URL, timeout=8).close()
    except OSError as exc:
        warnings.warn(f"浏览器检查没测：取不到 vue（{exc}）", stacklevel=1)
        pytest.skip("没测：取不到 vue（没有网络）")
    server = serve.make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with sync_api.sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch()
        except sync_api.Error as exc:
            pytest.skip(f"没有可用的 Playwright 浏览器：{exc}")
        yield Site(chromium, server.server_address[1])
        chromium.close()
    server.shutdown()
    server.server_close()


class Gallery:
    """一个打开了演示页的标签页，记着页面上出过的所有错。"""

    def __init__(self, site: Site, path: str, width: int, query: str = ""):
        self.problems: list[str] = []
        self.width = width
        self.page = site.tab(width)
        self.page.add_init_script("localStorage.clear()")  # 同一个环境里别的测试打到一半的字，别带过来
        self.page.on("pageerror", lambda e: self.problems.append(f"脚本报错：{e}"))
        self.page.on("console", self._console)
        self.page.on("requestfailed", lambda r: LOCAL in r.url and self.problems.append(f"文件没加载成功：{r.url}"))
        self.page.on(
            "response",
            lambda r: r.status >= 400 and LOCAL in r.url and self.problems.append(f"HTTP {r.status}：{r.url}"),
        )
        self.page.goto(site.url(path) + query, wait_until="load")
        try:
            self.page.wait_for_function("window.__galleryReady === true", timeout=20000)
        except sync_api_error():
            raise AssertionError(f"演示页没有起来：{self.problems}") from None
        # 字体到齐、出场的动画放完再动手，不然量到的是半路上的位置
        self.page.evaluate("document.fonts.ready.then(() => true)")
        self.page.wait_for_timeout(250)

    def _console(self, message) -> None:
        # 外面的东西（字体）取不到不算我们的错
        outside = message.location.get("url", "").startswith("http") and LOCAL not in message.location["url"]
        if message.type == "error" and not outside:
            self.problems.append(f"控制台报错：{message.text}")

    def all_problems(self) -> list[str]:
        thrown = self.page.evaluate("[...(window.__galleryErrors || []), ...(window.__galleryWarnings || [])]")
        return self.problems + thrown

    def scan(self) -> list[dict]:
        return json.loads(self.page.evaluate(SCAN_JS))

    def log(self) -> str:
        return self.page.locator(".g-log").inner_text()

    def map(self, name: str):
        box = self.page.locator(f"[data-map='{name}']")
        box.scroll_into_view_if_needed()
        return box

    def shot(self, name: str, locator=None) -> None:
        if not SHOTS:
            return
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        (locator or self.page).screenshot(path=str(Path(SHOTS) / f"{name}_{self.width}.png"))

    def close(self) -> None:
        self.page.close()


def show_cases(path: str, scan: bool = False):
    """造一个 show 夹具：show(名字) 打开那一种情况，返回 (Gallery, 那一格)；不给名字就全部摆开。
    两种窗口宽各跑一遍。结束时检查页面没有报过错；scan 为真时再量一遍出框和重叠。"""

    @pytest.fixture(params=sorted(SIZES), ids=lambda w: f"{w}宽")
    def show(request, ui_site):
        opened = []

        def go(name: str = "", query: str = ""):
            g = Gallery(ui_site, path, request.param, f"?case={name}{query}")
            opened.append(g)
            return g, g.page.locator(f"[data-case='{name}']")

        yield go
        problems = [p for g in opened for p in g.all_problems()]
        found = [r for g in opened for r in g.scan()] if scan else []
        for g in opened:
            g.close()
        assert problems == [], problems
        assert found == [], found

    return show


def settle(page) -> None:
    """等弹层的淡入动画放完再量位置（动画时它在下面 12 像素）。"""
    page.wait_for_timeout(300)


def greys_out(button, clicks: int = 1) -> bool:
    """点下去以后它马上变灰了吗。点和看在页面里一次做完：分两次的话，机器忙时假后端早就回来了。"""
    return button.evaluate(
        "async (b, n) => { for (let i = 0; i < n; i++) b.click(); await new Promise((r) => setTimeout(r)); return b.disabled; }",
        clicks,
    )


def center(locator) -> tuple[float, float]:
    box = locator.bounding_box()
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def inside(inner: dict, outer: dict, slack: float = 1) -> bool:
    return (
        inner["x"] >= outer["x"] - slack
        and inner["y"] >= outer["y"] - slack
        and inner["x"] + inner["width"] <= outer["x"] + outer["width"] + slack
        and inner["y"] + inner["height"] <= outer["y"] + outer["height"] + slack
    )
