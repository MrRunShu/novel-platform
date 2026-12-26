"""真的页面接着真的后台（假模型）走一遍：建书、定世界、推演、分章、写一章、读、设置；两个窗口、断网、撤销、删除。

服务是 fake_app 起的，数据在临时文件夹里。每条测试完了查一遍：没有 4xx/5xx、控制台没有报错。
"""

import json
import socket
import threading

import fake_app
import pytest
import stress_book
import ui_kit
import uvicorn
from conftest import FakeChat
from fake_story import thought
from test_old_books import _old_book as old_book
from ui_kit import ui_site  # noqa: F401

WAIT = 15000


class App:
    """跑着的软件和一个窗口。tab() 再开一个窗口。"""

    def __init__(self, site, root, width: int):
        self.asgi, self.made = fake_app.build(root)
        self.svc = self.asgi.state.service
        listener = socket.socket()
        listener.bind((ui_kit.LOCAL, 0))
        self.home = f"http://{ui_kit.LOCAL}:{listener.getsockname()[1]}/"
        self._server = uvicorn.Server(uvicorn.Config(self.asgi, log_level="error"))
        self._thread = threading.Thread(target=self._server.run, kwargs={"sockets": [listener]}, daemon=True)
        self._thread.start()
        self._site, self.width = site, width
        self.problems: list[str] = []
        self.pages = []
        self.page = self.tab()

    def tab(self):
        page = self._site.tab(self.width)
        page.set_default_timeout(WAIT)
        page.on("pageerror", lambda e: self.problems.append(f"脚本报错：{e}"))
        page.on("console", lambda m: m.type in ("error", "warning") and self.problems.append(f"控制台：{m.text}"))
        page.on("response", lambda r: r.status >= 400 and self.problems.append(f"HTTP {r.status}：{r.url}"))
        self.pages.append(page)
        return page

    def go(self, path: str, page=None):
        page = page or self.page
        page.goto(f"{self.home}#{path}")
        page.locator(".app .side-nav").wait_for()
        return page

    def button(self, name: str, within=None, exact=True):
        return (within or self.page).get_by_role("button", name=name, exact=exact)

    @property
    def desk(self):
        return self.page.locator(".app-desk")

    def shot(self, name: str):
        self.page.wait_for_timeout(300 if ui_kit.SHOTS else 0)
        ui_kit.Gallery.shot(self, name)

    def scan(self):
        """量一遍：切字、出框、重叠。"""
        return json.loads(self.page.evaluate(ui_kit.SCAN_JS))

    def new_book(self, name: str) -> str:
        self.go("/")
        self.button("＋ 新建小说").last.click()
        self.page.locator("dialog input").fill(name)
        self.button("创建").click()
        self.page.wait_for_url("**/world")
        return self.page.url.split("/")[-2]

    def new_card(self, name: str, premise: str) -> None:
        self.page.locator(".side-plus").first.click()
        self.button("新故事卡").click()
        self.page.locator(".fm-pop textarea").fill(premise)
        self.page.locator(".fm-pop input").fill(name)
        self.button("创建").click()
        self.page.wait_for_url("**/card/*")

    def push(self, opening: str, ending: str) -> None:
        self.button("开始推演", self.page.locator(".cp-next")).click()
        self.desk.locator("textarea").nth(0).fill(opening)
        self.desk.locator("textarea").nth(1).fill(ending)
        self.desk.get_by_text("轻松").click()
        self.button("开始推").click()

    def answer_until(self, done) -> list[str]:
        """右边问一个就点头一个选项，直到 done 出现。返回问过什么。"""
        asked = []
        option, title = self.desk.locator(".ch-opt"), self.desk.locator(".ch-leaf__title")
        for _ in range(60):
            option.or_(done).first.wait_for()
            if done.count():
                return asked
            asked.append(title.inner_text())
            option.first.click()
            self.page.wait_for_function(
                "(t) => document.querySelector('.ch-leaf__title')?.innerText !== t", arg=asked[-1]
            )
        raise AssertionError(asked)

    def close(self):
        for page in self.pages:
            page.close()
        self.svc.jobs.close_streams()  # 事件流一直开着，不先关掉服务器退不出去
        self._server.should_exit = True
        self._thread.join(10)


@pytest.fixture
def teller(monkeypatch):
    made = fake_app.fake_story.Teller()
    monkeypatch.setattr(fake_app, "_teller", made)
    return made


@pytest.fixture
def start(ui_site, tmp_path, teller):  # noqa: F811
    opened = []

    def go(width: int = 1600) -> App:
        opened.append(App(ui_site, tmp_path, width))
        return opened[-1]

    yield go
    for app in opened:
        app.close()
    assert [p for app in opened for p in app.problems] == []


class Gate:
    """写章逐字出到一半停住，等放行。"""

    def __init__(self, monkeypatch, at: int = 60):
        self.reached, self.release = threading.Event(), threading.Event()
        real = FakeChat._stream

        def stream(model, messages, *args, **kwargs):
            writing = fake_app.role_of(messages[0].content) == "plan_chapter_draft"
            for n, chunk in enumerate(real(model, messages, *args, **kwargs)):
                if writing and n == at and not self.release.is_set():
                    self.reached.set()
                    self.release.wait(20)
                yield chunk

        monkeypatch.setattr(FakeChat, "_stream", stream)


@pytest.mark.parametrize("width", sorted(ui_kit.SIZES))
def test_a_book_from_nothing_to_its_first_chapter(start, teller, monkeypatch, width):
    app = start(width)
    page = app.page
    book = app.new_book("山里挖出一座城")

    # 选模板，把停下来问的都答了
    page.get_by_text("使用", exact=True).first.click()
    asked = app.answer_until(page.get_by_text("主模板", exact=True))
    asked += app.answer_until(page.locator(".app:not(:has(.app-desk))"))
    assert "整套世界观这样定，可以吗？" in asked and "主角这样写，可以吗？" in asked
    app.shot("世界_选完模板")

    # 改一条设定
    app.button("地点", exact=False).first.click()
    page.locator("[data-card^='entry:']").first.click()
    app.button("修改").click()
    page.locator(".wp-ef [contenteditable]").first.click()
    page.keyboard.press("Control+End")
    page.keyboard.type("晚上有人摆摊卖烤鱼。")
    app.button("保存").click()
    page.get_by_text("晚上有人摆摊卖烤鱼。").first.wait_for()
    page.get_by_text("放回", exact=True).click()

    # 建一个人物
    app.button("势力与种族", exact=False).first.click()
    app.button("冒险者公会").first.click()
    app.button("＋ 新建人物").first.click()
    page.locator(".wp-new input").first.fill("阿吉")
    page.locator(".wp-new [contenteditable]").first.click()
    page.keyboard.type("公会里跑腿的少年")
    app.button("创建").click()
    page.locator("[data-card^='person:']").filter(has_text="阿吉").wait_for()
    app.shot("世界_人物")

    # 融合：出方案、采纳、撤销，和没做过一样
    world = f"fetch('/api/novels/{book}/world').then(r => r.json()).then(w => JSON.stringify([w.entries, w.systems, w.people, w.blueprint.main, w.blueprint.mix]))"
    app.button("蓝本", exact=False).first.click()
    page.get_by_role("tab", name="融合").click()
    before = page.evaluate(world)
    app.button("＋ 选辅").click()
    page.locator(".wt-pick .wt-opt").filter(has_text="领主流").click()
    app.button("选好了").click()
    page.get_by_label("用一句话说想要的样子").fill("白天做买卖，夜里守城墙")
    page.locator(".wt-card .ui-ai").click()
    app.button("采纳，写进书").wait_for()
    app.shot("世界_融合方案")
    assert page.evaluate(world) == before
    app.button("采纳，写进书").click()
    page.locator(".wt-done").wait_for()
    assert page.evaluate(world) != before
    app.button("撤销这次融合").click()
    page.locator(".wt-done").wait_for(state="detached")
    assert page.evaluate(world) == before

    # 建卡，推演：停一次、接着，问一次、答了
    app.new_card("会说话的箱子", "阿吉接了送货的活，货是一只会说话的箱子")
    app.shot("故事卡_空白")
    teller.ends_at, teller.hold_on = 6, ("deduce_think", 2)
    teller.odd[("deduce_think", 3)] = thought("桥断了", 走向不同=True)
    app.push("欠着三天房钱", "把箱子送到塔顶")
    assert teller.reached.wait(10)
    app.button("停止", page.locator(".cp-next")).click()
    teller.release.set()
    app.button("从中断处继续").click()
    app.desk.get_by_text("他怎么办？").wait_for()
    page.wait_for_timeout(400)
    app.shot("故事卡_等选")
    app.desk.locator(".ch-opt").nth(1).click()
    plan = app.button("规划章节")
    plan.wait_for()
    assert page.locator(".cp-head__progress").inner_text() == "6 步 · 未分章"

    # 改走向：换一条没选的，先看会连累谁，再接回去
    page.get_by_role("button", name="第 1 步", exact=False).first.click()
    page.locator(".rt-panel .rt-opt").nth(1).click()
    page.get_by_text("接回以后，后面这几步会受影响：").wait_for()
    app.shot("故事卡_改走向")
    page.locator(".rt-panel textarea").nth(1).fill("想更热闹一点")
    page.locator(".rt-panel .ui-ai").click()
    page.locator(".cp-form").wait_for(state="detached")
    app.answer_until(plan)

    # 分章，写第 1 章：看着它一个字一个字出来，停下，再接着写完
    plan.click()
    app.button("写第 1 章").click()
    gate = Gate(monkeypatch)
    app.button("写这一章").click()
    assert gate.reached.wait(10)
    page.locator(".cp-para").first.wait_for()
    app.shot("故事卡_正在写")
    app.button("停止", page.locator(".cp-next")).click()
    gate.release.set()
    app.button("继续生成").click()
    page.locator(".cp-num--done.cp-num--cur").wait_for()
    app.shot("故事卡_写完一章")

    # 正文、总览
    app.button("正文").first.click()
    page.locator(".rp-p").first.wait_for()
    app.shot("正文")
    app.button("总览").first.click()
    page.get_by_text("全书已写 1 章", exact=False).wait_for()
    app.shot("总览")

    # 设置：填假密钥、选模型
    app.button("设置", exact=False).last.click()
    app.button("备用服务商").click()
    page.get_by_label("API 密钥").fill("demo-second-key")
    app.button("验证并保存").click()
    page.get_by_text("•••• ••••", exact=False).wait_for()
    page.get_by_role("button", name="收藏", exact=False).first.click()
    page.get_by_role("radio", name="模型分配").click()
    app.shot("设置_模型分配")
    page.get_by_role("button", name="默认模型").click()
    page.get_by_role("option", name="备用服务商 · 备用模型").click()
    app.button("关闭").click()
    page.locator(".side-ai__model").get_by_text("备用模型").wait_for()

    # 换到别的书，再回来
    page.locator(".side-book").click()
    page.locator(".side-bk").filter(has_text="未命名").click()
    page.wait_for_url(f"**/n/{app.made['novel_id']}")
    page.locator(".op-title").get_by_text("未命名").wait_for()
    app.go("/")
    app.shot("书架")
    page.locator(".sp-book").filter(has_text="山里挖出一座城").locator(".sp-go").click()
    page.locator(".op-title").get_by_text("山里挖出一座城").wait_for()


def test_two_windows_on_the_same_book_and_a_dropped_connection(start):
    app = start()
    book = app.made["novel_id"]
    here, there = app.go(f"/n/{book}/world"), app.go(f"/n/{book}/world", app.tab())
    for page in (here, there):
        page.get_by_role("button", name="地点").first.click()
        page.locator("[data-card^='entry:']").first.wait_for()

    def add(page, name):
        page.get_by_role("button", name="＋ 新建一条").first.click()
        page.locator(".wp-new input").first.fill(name)
        page.locator(".wp-new [contenteditable]").first.click()
        page.keyboard.type("卖烤鱼的地方")
        page.get_by_role("button", name="创建", exact=True).click()

    add(here, "夜市")
    there.get_by_text("夜市", exact=True).first.wait_for()

    # 断网：说一声；这时候存不上，打的字还在。接上以后别处的改动自己补上，再点一次就存好了
    app.go(f"/n/{book}/world", there).get_by_role("button", name="地点").first.click()
    here.context.set_offline(True)
    try:
        there.get_by_role("button", name="＋ 新建一条").first.click()
        there.locator(".wp-new input").first.fill("码头")
        there.locator(".wp-new [contenteditable]").first.click()
        there.keyboard.type("船从这里开")
        there.get_by_role("button", name="创建", exact=True).click()
        there.get_by_text("连不上本机的服务", exact=False).wait_for()
        assert there.locator(".wp-new input").first.input_value() == "码头"
    finally:
        here.context.set_offline(False)
    app.svc.jobs.feed(book)
    app.problems = [p for p in app.problems if "ERR_INTERNET_DISCONNECTED" not in p]
    there.get_by_role("button", name="创建", exact=True).click()
    here.get_by_text("码头", exact=True).first.wait_for()
    assert here.locator(".app-lost").count() == 0


def test_what_changed_can_be_taken_back_and_what_is_deleted_is_gone(start):
    app = start()
    page, made = app.page, app.made
    app.go(f"/n/{made['novel_id']}/card/{made['route_card']}")

    # 自己加一步、删一步，都能撤
    page.get_by_role("switch", name="剧情路线图").click()
    page.locator(".rt-mini button").first.click()
    app.button("＋ 加一步").click()
    page.locator(".rt-panel textarea").nth(0).fill("塔门锁着")
    page.locator(".rt-panel textarea").nth(1).fill("翻窗进去")
    app.button("加上").click()
    steps = page.locator(".cp-head__progress")
    steps.get_by_text("5 步").wait_for()
    page.locator(".app-said").get_by_role("button", name="撤销").click()
    steps.get_by_text("4 步").wait_for()
    page.locator(".app-said").get_by_text("已撤销").wait_for()

    # 删章、删卡、删卷：都说清删了就没了
    page.locator(".side-row").filter(has_text="已写过的卡").locator(".side-row__go").click()
    page.locator(".cp-chrow").first.click()
    app.button("删除", page.locator(".cp-sheet__top")).click()
    page.get_by_text("删除后无法恢复。").wait_for()
    app.button("删除这一章").click()
    page.locator(".cp-chapters__empty").wait_for()

    def remove(name, action):
        row = page.locator(".side-row").filter(has_text=name)
        row.hover()
        row.locator(".side-row__more").click()
        page.locator(".side-menu__del").click()
        page.get_by_text("删除后无法恢复。").wait_for()
        app.button(action).click()
        row.wait_for(state="detached")

    remove("已写过的卡", "删除故事卡")
    page.locator(".op-title").wait_for()  # 正看着的卡没了，回到总览
    remove("旧档案", "删除这一卷")


def test_typed_words_survive_leaving_the_page_and_a_failed_save(start):
    app = start()
    page, made = app.page, app.made
    card = f"/n/{made['novel_id']}/card/{made['card_id']}"
    app.go(card)
    page.locator(".cp-outline .cp-hover").hover()
    app.button("修改", page.locator(".cp-outline")).click()
    page.locator(".cp-outline textarea").fill("新员工发现箱子会说话")
    app.button("世界观").first.click()
    page.locator(".wp-page").wait_for()
    page.go_back()
    box = page.locator(".cp-outline textarea")
    assert box.input_value() == "新员工发现箱子会说话"
    page.route("**/console", lambda r: r.fulfill(status=400, json={"detail": "正在写第 1 章，请等它完成"}))
    app.button("保存").click()
    page.locator(".cp-outline").get_by_text("正在写第 1 章，请等它完成").wait_for()
    assert box.input_value() == "新员工发现箱子会说话"
    page.unroute("**/console")
    app.problems.clear()  # 刚才那一次是故意的
    app.button("保存").click()
    page.locator(".cp-outline__text").get_by_text("新员工发现箱子会说话").wait_for()


def test_an_item_added_elsewhere_is_not_lost_when_saving_a_person(start):
    app = start()
    page, made = app.page, app.made
    base = f"/api/novels/{made['novel_id']}/world"
    app.go(f"/n/{made['novel_id']}/world")
    app.button("势力与种族", exact=False).first.click()
    app.button("夜班组").first.click()
    page.locator("[data-card^='person:']").first.click()
    app.button("修改").click()
    person = made["hero"].removeprefix("person:")
    change = {
        "target": f"person:{person}",
        "track": "new:state",
        "chapter_id": made["past_chapters"][0],
        "to": "发烧",
        "good": False,
    }
    page.evaluate(
        "([url, body]) => fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })",
        [f"{base}/changes", change],
    )
    page.locator(".wp-nameinput").fill("林小默")
    page.get_by_label("一句话").first.click()
    page.keyboard.type("说话慢半拍的新员工")
    app.button("保存").click()
    page.get_by_text("刚保存「林小默」", exact=False).wait_for()
    [hero] = [
        p for p in page.evaluate("(url) => fetch(url).then((r) => r.json())", base)["people"] if p["id"] == person
    ]
    assert "发烧" in [i["name"] for i in hero["items"]]


def test_old_books_and_missing_books_say_so(start, tmp_path):
    app = start()
    old_book(tmp_path)
    app.go("/")
    app.page.get_by_text("这是旧版的书，请用旧版软件打开").wait_for()
    app.page.goto(f"{app.home}#/n/{'0' * 32}")
    app.page.get_by_text("找不到这本小说").wait_for()
    app.button("回到书架").click()
    app.page.locator(".sp-book").first.wait_for()
    app.problems.clear()  # 那本书确实不在，404 是对的


def test_nothing_is_cut_off_or_overlapping(start, tmp_path):
    """真数据下各页量一遍：平常的一本，和每一格都填到上限的一本。"""
    full = stress_book.build(tmp_path)
    app = start(1280)
    made = app.made
    plain, stress = f"/n/{made['novel_id']}", f"/n/{full['novel_id']}"
    paths = [
        "/",
        plain,
        f"{plain}/world",
        f"{plain}/read",
        f"{plain}/card/{made['route_card']}",
        f"{plain}/card/{made['past_card']}",
    ]
    paths += [
        stress,
        f"{stress}/world",
        f"{stress}/read",
        f"{stress}/card/{full['cards'][0]}",
        f"{stress}/card/{full['cards'][5]}",
    ]
    found = {}
    for path in paths:
        app.go(path)
        app.page.locator(".sp-hero, .op-title, .wp-sheet, .rp-article, .cp-next").first.wait_for()
        app.page.wait_for_timeout(400)  # 出场的动画放完
        app.shot(
            "量一遍_"
            + [
                "书架",
                "总览",
                "世界",
                "正文",
                "推好的卡",
                "写完的卡",
                "满_总览",
                "满_世界",
                "满_正文",
                "满_卡",
                "满_写完的卡",
            ][paths.index(path)]
        )
        if bad := [x for x in app.scan() if "rp-no" not in x["el"]]:  # 大号章号的字框自带空白
            found[path] = bad
    assert found == {}
