"""点真页面更改放书的文件夹：真的起服务（start_app 那条路，设置在临时文件夹里），只有模型和选文件夹的窗口是假的。"""

import shutil
import socket
import threading

import pytest
import ui_kit
import uvicorn
from conftest import FakeChat
from fake_keys import MemoryKeys

from novel_platform import app as app_module
from novel_platform import folder_dialog
from novel_platform.storage import db, novels

WAIT = 15000


class Software:
    """这台电脑上的软件：能关掉再打开，设置和书都还在。"""

    def __init__(self, site, home, width: int):
        self.home, self.width, self._site = home, width, site
        self.problems: list[str] = []
        self.start()
        self.page = self.tab()

    def start(self) -> None:
        self.asgi = app_module.create_app()
        listener = socket.socket()
        listener.bind((ui_kit.LOCAL, 0))
        self.url = f"http://{ui_kit.LOCAL}:{listener.getsockname()[1]}/"
        self._server = uvicorn.Server(uvicorn.Config(self.asgi, log_level="error"))
        self._thread = threading.Thread(target=self._server.run, kwargs={"sockets": [listener]}, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.asgi.state.service.jobs.close_streams()
        self._server.should_exit = True
        self._thread.join(10)
        db.dispose_all(self.asgi.state.service.root)

    def tab(self):
        page = self._site.tab(self.width)
        page.set_default_timeout(WAIT)
        page.on("pageerror", lambda e: self.problems.append(f"脚本报错：{e}"))
        page.on("response", lambda r: r.status >= 400 and self.problems.append(f"HTTP {r.status}：{r.url}"))
        return page

    def button(self, name: str, within=None):
        return (within or self.page).get_by_role("button", name=name, exact=True)

    def shelf(self) -> None:
        self.page.goto(self.url)
        self.page.locator(".side-nav").wait_for()

    def settings(self):
        """打开「设置 → 存储」。"""
        self.page.locator(".side-ai").click()
        dialog = self.page.locator("dialog.st-dialog")
        dialog.get_by_text("存储", exact=True).click()
        dialog.locator(".st-key__path").wait_for()
        return dialog

    def new_book(self, name: str) -> str:
        self.shelf()
        self.button("＋ 新建小说").last.click()
        self.page.locator("dialog input").fill(name)
        self.button("创建").click()
        self.page.wait_for_url("**/world")
        return self.page.url.split("/")[-2]

    def shot(self, name: str) -> None:
        self.page.wait_for_timeout(300 if ui_kit.SHOTS else 0)
        ui_kit.Gallery.shot(self, name)

    def fits(self) -> None:
        assert ui_kit.Gallery.scan(self) == []


@pytest.fixture(params=sorted(ui_kit.SIZES))
def software(request, ui_site, tmp_path, monkeypatch):
    home = tmp_path / "软件"
    home.mkdir()
    monkeypatch.chdir(home)
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.setenv("SETTINGS_DIR", str(tmp_path / "设置"))
    monkeypatch.setattr("novel_platform.config.load_dotenv", lambda: None)
    monkeypatch.setattr(app_module, "KeyringStore", MemoryKeys)
    monkeypatch.setattr(app_module.Models, "get", lambda self, task: FakeChat(responses=["好"]))
    monkeypatch.setattr(folder_dialog, "ask", lambda start: pytest.fail("测试里不许弹窗"))
    made = Software(ui_site, home, request.param)
    yield made
    made.page.close()
    made.stop()
    assert made.problems == []


def _title(root, novel_id: str) -> str:
    return novels.get_meta(root, novel_id)["title"]


def test_books_move_with_a_copy_and_stay_there_after_a_restart(software, tmp_path, monkeypatch):
    app, page = software, software.page
    old, new = app.home / "data" / "novels", tmp_path / "我的小说"
    new.mkdir()
    nid = app.new_book("山里挖出一座城")
    other = app.tab()  # 另一个窗口也开着这本书
    other.goto(f"{app.url}#/n/{nid}/world")
    other.locator(".side-nav").wait_for()

    # 更改：等他选的时候按钮不能再点；取消了什么都不变
    choosing, chosen = threading.Event(), []
    monkeypatch.setattr(folder_dialog, "ask", lambda start: (choosing.wait(10), chosen.pop())[1])
    dialog = app.settings()
    assert dialog.locator(".st-key__path").inner_text() == str(old)
    app.shot("现在的位置")
    chosen.append("")
    app.button("更改", dialog).click()
    dialog.get_by_text("请在弹出的窗口里选文件夹").wait_for()
    assert app.button("更改", dialog).is_disabled()
    app.shot("等他选")
    choosing.set()
    dialog.get_by_text("请在弹出的窗口里选文件夹").wait_for(state="detached")
    assert dialog.locator(".st-ask, .st-err").count() == 0

    # 选好：问书要不要带走；复制过去，回到书架，书还在
    chosen.append(str(new))
    app.button("更改", dialog).click()
    dialog.get_by_text("现在的位置里有 1 本书").wait_for()
    app.fits()
    app.shot("问书怎么处理")
    copying = threading.Event()
    real_copy = db.copy_to
    monkeypatch.setattr(db, "copy_to", lambda *a: (copying.wait(10), real_copy(*a)))
    app.button("把书复制过去", dialog).click()
    dialog.get_by_text("正在复制并核对").wait_for()
    assert all(app.button(x, dialog).is_disabled() for x in ("更改", "把书复制过去", "只换位置，书留在原处"))
    app.shot("正在复制")
    copying.set()
    dialog.get_by_text("已经换好，书都复制过来了").wait_for()
    assert str(old) in dialog.locator(".st-done").inner_text()
    assert dialog.locator(".st-key__path").inner_text() == str(new)
    app.fits()
    app.shot("换好了")
    for window in (page, other):
        window.locator(".sp-name").get_by_text("山里挖出一座城").wait_for()
    other.close()

    # 改一处：存进新位置，旧的那份没变
    page.keyboard.press("Escape")
    app.shot("书架还在")
    page.locator(".sp-book").first.hover()
    page.locator(".sp-more").first.click()
    app.button("改名").click()
    page.locator(".sp-rename input").fill("山里挖出两座城")
    page.locator(".sp-rename input").press("Enter")
    page.locator(".sp-name").get_by_text("山里挖出两座城").wait_for()
    assert (_title(new, nid), _title(old, nid)) == ("山里挖出两座城", "山里挖出一座城")
    db.dispose_all(old)

    # 关掉再打开：还在新位置
    app.stop()
    app.start()
    app.shelf()
    page.locator(".sp-name").get_by_text("山里挖出两座城").wait_for()
    assert app.settings().locator(".st-key__path").inner_text() == str(new)


def test_without_a_window_he_pastes_the_path_and_a_lost_folder_is_said(software, tmp_path, monkeypatch):
    app, page = software, software.page
    new = tmp_path / "移动硬盘"
    new.mkdir()
    app.new_book("山里挖出一座城")
    monkeypatch.setattr(folder_dialog, "ask", lambda start: None)
    dialog = app.settings()
    app.button("更改", dialog).click()
    path = dialog.locator(".st-search input")
    path.fill(str(tmp_path / "没有这个"))
    app.button("用这个", dialog).click()
    dialog.get_by_text("找不到这个文件夹").wait_for()
    app.fits()
    app.shot("粘贴路径")
    path.fill(str(new))
    app.button("用这个", dialog).click()
    app.button("只换位置，书留在原处", dialog).click()
    dialog.get_by_text("原来的 1 本书没有动").wait_for()
    page.keyboard.press("Escape")
    app.button("＋ 新建小说").last.wait_for()
    assert page.locator(".sp-name").count() == 0
    assert [p for p in app.problems if "HTTP 400" not in p] == []

    # 文件夹不见了：照样打得开，说清楚；插回来点重试就好
    app.stop()
    shutil.rmtree(new)
    app.start()
    app.shelf()
    page.get_by_text("找不到放书的文件夹").wait_for()
    assert str(new) in page.locator(".ui-state--error").inner_text() and not new.exists()
    app.shot("找不到文件夹_书架")
    dialog = app.settings()
    dialog.get_by_text("找不到放书的文件夹").wait_for()
    app.fits()
    app.shot("找不到文件夹_设置")
    page.keyboard.press("Escape")
    new.mkdir()
    app.button("重试").click()
    page.locator(".sp-hero--new").wait_for()
    app.problems.clear()  # 上面那几次 400、404 是故意的


def test_a_place_given_at_start_cannot_be_changed_here(software, tmp_path, monkeypatch):
    app = software
    app.stop()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "指定的"))
    app.start()
    app.shelf()
    dialog = app.settings()
    assert app.button("更改", dialog).is_disabled()
    dialog.get_by_text("启动时指定了位置").wait_for()
    app.fits()
    app.shot("启动时指定了位置")
