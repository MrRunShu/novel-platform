"""设置窗口：分类、服务商和模型清单。真服务加无头浏览器，服务商是假的，不联网。"""

import threading

import pytest
import test_ui_app
import ui_kit

from novel_platform.llm import models as models_module
from novel_platform.llm.providers import Provider
from novel_platform.storage.model_lists import Listed

start, teller = test_ui_app.start, test_ui_app.teller  # 两个夹具
SCREENS = pytest.mark.parametrize(("width", "height"), [(1600, 1000), (1280, 800), (1280, 700)])
OLD = ["示例模型", *(f"旧的-{n}" for n in range(30))]


class Lists:
    """假服务商的清单：names 是现在有的；问的人要等 go 才有回音。"""

    def __init__(self, monkeypatch):
        self.names, self.go = OLD, threading.Event()
        self.go.set()
        monkeypatch.setattr(Provider, "list_models", lambda *_: self._answer())
        monkeypatch.setattr(models_module, "_ASK_EVERY", 0)

    def _answer(self):
        assert self.go.wait(20)
        if self.names is None:
            raise ConnectionError("断网了")
        return [Listed(n) for n in self.names]


@pytest.fixture
def lists(monkeypatch):
    return Lists(monkeypatch)


def open_settings(app):
    app.button("设置", exact=False).last.click()
    return app.page.locator("dialog[open]")


def open_demo(app):
    dialog = open_settings(app)
    dialog.get_by_role("radio", name="服务商").click()
    dialog.locator(".st-prov--row", has_text="示例服务商").click()
    return dialog


@SCREENS
def test_the_last_list_shows_at_once_and_news_is_added_without_moving(start, lists, width, height):
    app = start(width)
    page = app.page
    page.set_viewport_size({"width": width, "height": height})
    app.go("/")
    lists.names, lists.go = [*OLD[1:5], "刚出的", *OLD[5:], "又一个"], threading.Event()
    dialog = open_demo(app)
    names = dialog.locator(".st-model__name")
    assert names.all_inner_texts() == OLD  # 还没问到，先是上次的
    updating = dialog.locator(".st-updating")
    updating.wait_for()
    # 滚到中间、选一个，然后新的才来
    row = dialog.locator(".st-model", has_text="旧的-20")
    row.locator(".st-model__pick").click()
    dialog.locator(".st-model__pick--on", has_text="旧的-20").wait_for()
    top, box = row.bounding_box()["y"], dialog.locator(".st-models").bounding_box()
    app.shot(f"正在更新_{height}")
    lists.go.set()
    updating.wait_for(state="detached")
    names.filter(has_text="刚出的").wait_for()
    assert abs(row.bounding_box()["y"] - top) < 1.5 and dialog.locator(".st-models").bounding_box() == box
    assert dialog.locator(".st-model__pick--on").inner_text().startswith("旧的-20")
    after = names.all_inner_texts()
    assert after[-1] == "又一个" and [n for n in after if n not in ("刚出的", "又一个")] == OLD
    gone = dialog.locator(".st-model--gone")
    assert gone.locator(".st-model__name").all_inner_texts() == ["示例模型"]
    assert "服务商已不提供" in gone.inner_text() and gone.locator(".st-model__pick").is_disabled()
    row.scroll_into_view_if_needed()
    app.shot(f"更新完_{height}")


def test_when_the_list_cannot_be_got_nothing_is_said(start, lists):
    app = start()
    app.go("/")
    lists.names = None
    dialog = open_demo(app)
    with app.page.expect_response("**/models/refresh"):
        dialog.locator(".st-back").click()
        dialog.locator(".st-prov--row").first.click()
    dialog.locator(".st-updating").wait_for(state="detached")
    assert dialog.locator(".st-model__name").all_inner_texts() == OLD
    assert dialog.locator("[role=alert], .st-model--gone").count() == 0


def test_the_model_in_use_stays_chosen_when_it_is_withdrawn(start, lists):
    app = start()
    app.svc.models.store.set_default("demo", "示例模型")
    app.go("/")
    lists.names = OLD[1:]
    dialog = open_demo(app)
    dialog.locator(".st-model--gone").wait_for()
    assert dialog.locator(".st-model--gone .st-model__pick--on").count() == 1
    app.shot("在用的下架了")
    dialog.locator(".st-back").click()
    dialog.get_by_role("radio", name="模型分配").click()
    default = dialog.locator(".st-row", has_text="未单独指定").locator(".st-row__model")
    assert default.locator(".ui-sel__btn .ui-one").inner_text() == "示例模型"
    default.locator(".ui-sel__btn").click()
    options = default.locator(".ui-sel__opt").all_inner_texts()
    assert "服务商已不提供" in options[0] and len(options) == 13  # 一家最多 12 个，再加「更多模型」
    app.shot("下拉")
    app.page.keyboard.press("Escape")
    task = dialog.locator(".st-job", has_text="世界观").locator(".st-row__model")
    task.locator(".ui-sel__btn").click()
    assert not any("示例模型" in t for t in task.locator(".ui-sel__opt").all_inner_texts())  # 没在用它的，不能再选


@SCREENS
def test_every_page_fits_the_screen_and_can_always_be_closed(start, width, height):
    app = start(width)
    page = app.page
    page.set_viewport_size({"width": width, "height": height})
    app.go("/")
    screen = {"x": 0, "y": 0, "width": width, "height": height}

    def check(name: str) -> None:
        page.wait_for_timeout(350)  # 出场的动画放完再量
        assert ui_kit.inside(dialog.bounding_box(), screen)
        assert ui_kit.inside(app.button("关闭", dialog).bounding_box(), dialog.bounding_box())
        nav, box = dialog.locator(".st-nav").bounding_box(), dialog.bounding_box()
        assert abs(nav["width"] / box["width"] - 164 / 860) < 0.001 and nav["height"] == box["height"]
        app.shot(f"{name}_{height}")

    dialog = open_settings(app)
    dialog.get_by_text("默认模型", exact=True).wait_for()  # 连着一家：先是模型分配
    check("模型分配")
    dialog.locator(".st-note").last.scroll_into_view_if_needed()
    assert ui_kit.inside(dialog.locator(".st-note").last.bounding_box(), dialog.bounding_box())
    dialog.get_by_role("radio", name="服务商").click()
    check("服务商")
    dialog.locator(".st-prov", has_text="备用服务商").click()
    check("添加一家")
    dialog.get_by_label("API 密钥").fill("demo-second-key")
    app.button("验证并保存").click()
    dialog.locator(".st-ok").wait_for()  # 连上以后留在这一家
    assert dialog.locator(".st-title b").inner_text() == "备用服务商"
    check("连上了")
    app.button("存储", dialog).click()
    dialog.locator(".st-key__path").wait_for()
    check("存储")
    assert dialog.locator(".st-head").inner_text() == "存储"
    app.button("关闭", dialog).click()
    assert dialog.count() == 0


def test_with_nothing_connected_the_providers_come_first(start):
    app = start()
    app.svc.models.disconnect("demo")
    app.go("/")
    dialog = open_settings(app)
    dialog.locator(".st-prov").first.click()
    dialog.get_by_label("API 密钥").fill("demo-key-again")
    app.button("验证并保存").click()
    dialog.locator(".st-ok").wait_for()
    app.button("关闭", dialog).click()
    open_settings(app).get_by_text("默认模型", exact=True).wait_for()


def test_the_chat_bar_leads_to_the_right_place(start, lists):
    app = start()
    page = app.page
    app.svc.models.store.assign("chat", "demo", "旧的-3")  # 谁都不知道它多长
    app.go(f"/n/{app.made['novel_id']}/world")
    bar = page.locator(".ctb")
    bar.locator(".ctb__btn").first.click()
    assert bar.locator(".ctb__opt").count() == 13
    app.shot("聊天栏")
    bar.locator(".ctb__opt--more").click()
    dialog = page.locator("dialog[open]")
    dialog.locator(".st-prov--row").wait_for()
    app.button("关闭", dialog).click()
    bar.locator(".ctb__btn").last.click()
    app.button("填写此模型的上下文长度 ›", bar).click()
    assert dialog.locator(".st-title b").inner_text() == "示例服务商"
    size = dialog.locator(".st-model", has_text="旧的-3").first.get_by_label("上下文长度")
    size.fill("64000")
    size.press("Enter")
    page.wait_for_function("document.querySelectorAll('.st-model__rm').length === 1")
    app.button("关闭", dialog).click()
    bar.locator(".ctb__btn", has_text="%").wait_for()
