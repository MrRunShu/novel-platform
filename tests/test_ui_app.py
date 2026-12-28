"""真的页面接着真的后台（假模型）走一遍：建书、定世界、定阶段卡、一章一章写、读、设置；两个窗口、断网、撤销、删除。

服务是 fake_app 起的，数据在临时文件夹里。每条测试完了查一遍：没有 4xx/5xx、控制台没有报错。
"""

import json
import re
import socket
import threading

import fake_app
import pytest
import stress_book
import ui_kit
import uvicorn
from conftest import FakeChat
from test_old_books import _old_book as old_book

sync_api = pytest.importorskip("playwright.sync_api")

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
    def chat(self):
        return self.page.locator(".ui-two__chat")

    @property
    def leaf(self):
        """右边摊开着、等他动手的那一张卡。"""
        return self.page.locator(".ch-leaf")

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

    def new_card(self, name: str, premise: str, *scenes: str) -> None:
        """侧栏点「新故事卡」，在聊天栏那张卡上填好、建好。"""
        self.page.locator(".side-plus").first.click()
        self.button("新故事卡", self.page.get_by_label("故事", exact=True)).click()
        self.fill_story(name, premise, *scenes)

    def fill_story(self, name: str, premise: str, *scenes: str) -> None:
        story = self.idea("story")
        story.get_by_label("梗概").fill(premise)
        story.get_by_label("卡名").fill(name)
        for scene in scenes:
            story.get_by_label("想看的场景").fill(scene)
            story.get_by_label("想看的场景").press("Enter")
        self.button("建好这张卡", story).click()
        self.page.wait_for_url("**/card/*")
        story.wait_for(state="detached")

    def idea(self, kind: str):
        """右边摊开的那张卡，是这一种：story、stage_card、chapter_ideas、turning_point。"""
        card = self.page.locator(f".ch-leaf[data-card={kind}]")
        card.wait_for()
        return card

    def next(self, name: str):
        """聊天栏最上面那个框写着这一步了，就点它。定这一章的空框自己摆出来了的，不用点。"""
        if re.fullmatch(r"定第 \d+ 章", name):
            box = self.page.locator(".ch-leaf[data-card=chapter_ideas]")
            self.next_box.get_by_text(name, exact=True).or_(box).first.wait_for()
            if box.count():
                return
        self.next_box.get_by_text(name, exact=True).click()

    @property
    def own(self):
        """定这一章那张卡上，他自己写的框。"""
        return self.idea("chapter_ideas").get_by_label("这一章写什么")

    def ask_ideas(self):
        """在定这一章的框上请 AI 出三条主意。"""
        card = self.idea("chapter_ideas")
        self.button("让 AI 出主意", card).click()
        card.locator("[data-idea='3']").wait_for()
        return card

    def start_writing(self) -> None:
        """这一章写什么定好了：点「下一步」，看过 AI 补完的那段话，开始写。"""
        self.button("下一步", self.idea("chapter_ideas")).click()
        self.button("开始写", self.idea("chapter_brief")).click()
        self.page.locator(".ch-leaf[data-card=chapter_brief]").wait_for(state="detached")

    @property
    def next_box(self):
        return self.page.locator(".ui-next")

    def say(self, text: str) -> None:
        self.page.locator(".ch-ta").fill(text)
        self.page.locator(".ch-send[aria-label=发送]").wait_for()  # AI 还在说上一句时不能发
        self.page.locator(".ch-ta").press("Enter")

    def press(self, name: str) -> None:
        """点右边那张卡上的一个按钮，等它收走。"""
        self.leaf.wait_for()
        card = self.leaf.element_handle()
        self.leaf.get_by_role("button", name=name, exact=True).click()
        self.page.wait_for_function("(e) => !e.isConnected", arg=card)

    def settle(self, done) -> list[str]:
        """右边摆出一件就答一件（选头一个、都收下），直到 done 出现、也没有别的要答。返回答过什么。"""
        asked = []
        slip = self.page.locator(".ch-slip")
        for _ in range(60):
            self.leaf.or_(slip).or_(done).first.wait_for()
            self.page.wait_for_timeout(300)  # 刚答完的那张正在收走，下一张还在路上
            if slip.count():
                slip.click()
            if self.leaf.count():
                asked.append(self.leaf.locator(".ch-leaf__title").first.inner_text())
                card = self.leaf.element_handle()
                if not self.leaf.locator(".ch-opt").count() and (own := self.leaf.get_by_label("自行填写")).count():
                    own.fill("车队里谁说了算，谁就先挨饿")
                self.leaf.locator(".ch-opt, .ui-b1").first.click()
                self.page.wait_for_function("(e) => !e.isConnected", arg=card)
            elif done.count():
                return asked
        raise AssertionError(asked)

    def report(self, title: str):
        """AI 干完一件大活留下的那份交代。"""
        return self.chat.locator("[data-kind=report]").filter(has_text=title)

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
def start(ui_site, tmp_path, teller):
    opened = []

    def go(width: int = 1600) -> App:
        opened.append(App(ui_site, tmp_path, width))
        return opened[-1]

    yield go
    for app in opened:
        app.close()
    assert [p for app in opened for p in app.problems] == []


class Gate:
    """AI 在聊天里回一段长话，逐字出到一半停住，等放行。"""

    TEXT = "".join(f"第{n}箱货送到了。" for n in range(1, 40))

    def __init__(self, monkeypatch, at: int = 60):
        self.reached, self.release = threading.Event(), threading.Event()
        real_reply, real_stream = fake_app.reply_for, FakeChat._stream

        def stream(model, messages, *args, **kwargs):
            talking = fake_app.role_of(messages[0].content) == "chat_system"
            for n, chunk in enumerate(real_stream(model, messages, *args, **kwargs)):
                if talking and n == at and not self.release.is_set():
                    self.reached.set()
                    self.release.wait(20)
                yield chunk

        monkeypatch.setattr(
            fake_app, "reply_for", lambda role, user: self.TEXT if role == "chat_system" else real_reply(role, user)
        )
        monkeypatch.setattr(FakeChat, "_stream", stream)


@pytest.mark.parametrize("width", sorted(ui_kit.SIZES))
def test_a_book_from_the_first_word_to_the_second_card(start, teller, width):
    """作者全程只点页面、在右边说话：开书、主角、第一张卡、定阶段卡、写两章（第二章是转折点）、收下变化、结束这张卡、改一段、升级为卷、第二张卡、线库、撤销、退回。"""
    app = start(width)
    page, desk = app.page, app.leaf
    app.new_book("山里挖出一座城")
    app.shot("流程_新书")

    # 说一句就开书；问的时候说点别的，问题还摆着；有一题随便
    app.say("我想写末日公路，跟着车队逃命")
    app.chat.locator("[data-kind=ai]").first.wait_for()
    app.chat.locator(".ch-dots").wait_for(state="detached")
    question = page.locator(".ch-leaf[data-card=question]")
    question.or_(page.locator(".ch-leaf[data-card=template] .ch-opt")).first.wait_for()
    page.wait_for_timeout(500)
    if not question.count():  # 没认出他要哪种世界，先请他挑一份模板
        app.press("不用模板，从零开始")
        question.wait_for()
    first = desk.locator(".ch-leaf__title").inner_text()
    app.say("不要恐怖片，车队里要有个修车的老头")
    page.locator(".ch-slip").filter(has_text=first).click()
    app.press("跳过")
    done = app.report("世界观和主角都定好了")
    asked = app.settle(done)
    assert "主角这样写，可以吗？" in asked
    app.shot("流程_开完书")

    # 第一张卡：带一个想看的场景；建好以后阶段卡自己出来，改一格
    app.new_card("会说话的箱子", "阿吉接了送货的活，货是一只会说话的箱子", "箱子在集市上骂人")
    app.idea("stage_card").get_by_label("阶段目标").fill("把箱子送到塔顶")
    app.shot("流程_定阶段卡")
    app.press("确定")

    # 第 1 章挑一条，看它是怎么写出来的
    app.next("定第 1 章")
    ideas = app.ask_ideas()
    assert ideas.get_by_label("阶段目标").input_value() == "把箱子送到塔顶"
    ideas.locator("[data-idea='1'] .ch-ck").click()
    app.start_writing()
    app.settle(app.report("写好了第 1 章"))
    page.locator(".cp-process__line").click()
    page.locator(".cp-process__sec[data-sec=changed]").wait_for()
    app.shot("流程_写章过程")

    # 第 2 章从交代里点：写转折点，先停下来问他怎么选；写完这一章阶段就完了
    app.button("定第 2 章", app.report("写好了第 1 章")).click()
    ideas = app.ask_ideas()
    ideas.locator("[data-idea=turn] .ch-ck").click()
    ideas.locator("[data-idea='3'] .ch-ck").click()
    app.press("下一步")
    turning = app.idea("turning_point")
    app.shot("流程_等选")
    turning.locator("[data-way='2'] .ch-tpo__mk").click()
    app.press("下一步")
    app.press("开始写")
    asked = app.settle(app.report("写好了第 2 章"))
    assert any("新内容，采纳吗" in x for x in asked)  # 阶段写完，新出场的人才拿来问

    # 阶段写完了：下一张先说上一段怎么收的；不往下写了，结束这张故事卡
    app.button("总览").first.click()
    app.button("定阶段卡", page.locator(".op-next__row"), exact=False).click()  # 总览上的按钮不光过来，还真的开始定
    assert "写完了，主角的变化" in app.idea("stage_card").inner_text()
    app.shot("流程_定下一张阶段卡")
    app.press("结束这张故事卡")
    app.settle(app.next_box.get_by_text("写下一张故事卡", exact=True))

    # 对一段提意见，只改那一段，看过改前改后再采用；采用以前正文不变
    page.locator(".cp-row[data-chapter]").first.click()
    para = page.locator("p.cp-para").nth(1)
    before = para.inner_text()
    para.hover()
    app.button("修改", para).click()
    page.locator(".cp-op textarea").fill("写得再狼狈一点")
    app.button("提交，AI 据此修改这一段").click()
    desk.get_by_text("改好了 1 处，看过再采用").wait_for()
    app.shot("流程_改前改后")
    assert before.removesuffix("修改").strip() in page.locator(".cp-diff__old").inner_text()
    app.press("采用 1 处")
    page.wait_for_function("(t) => document.querySelectorAll('p.cp-para')[1].innerText !== t", arg=before)
    app.settle(app.next_box.get_by_text("写下一张故事卡", exact=True))

    # 升级为卷，只问一件；第二张卡建在这一卷里
    app.button("‹ 章节").click()
    app.button("升级为卷").click()
    app.press("升级")
    desk.get_by_text("这一卷写到什么算完？").wait_for()
    app.settle(app.report("升级为卷了"))
    app.report("升级为卷了").get_by_role("button", name="查看 ›").click()
    page.locator(".vp-text").first.wait_for()
    app.shot("流程_卷纲")
    app.button("＋ 新建故事卡").click()
    app.fill_story("塔里不收货", "塔里的人不认这只箱子")
    page.locator(".cp-head__name").get_by_text("塔里不收货").wait_for()

    # 线库：建一条线，把写过的一件事归给它，再看；图上也画着它
    app.button("线库").first.click()
    app.button("＋ 新建故事线").click()
    page.locator(".lp-inline--top input").first.fill("箱子里是谁")
    page.locator(".lp-inline--top textarea, .lp-inline--top input").nth(1).fill("弄清箱子里说话的是谁")
    app.button("创建").click()
    page.locator(".lp-name").get_by_text("箱子里是谁").wait_for()
    page.evaluate(
        """async (name) => {
          const base = `/api/novels/${location.hash.split("/")[2]}`, get = (x) => fetch(base + x).then((r) => r.json());
          const line = (await get("/lines")).lines.find((l) => l.name === name);
          const flat = (await get("/shelf")).flatMap((x) => x.cards || [x]);
          const { steps } = await get(`/cards/${flat.find((c) => c.title === "会说话的箱子").id}/route`);
          await fetch(`${base}/steps/line`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ step_ids: [steps[0].id], line_id: line.id }) });
        }""",
        "箱子里是谁",
    )
    page.locator(".side-row").filter(has_text="会说话的箱子").locator(".side-row__go").click()
    page.locator(".sr-legend").get_by_text("箱子里是谁").wait_for()
    app.button("线库").first.click()
    page.locator(".lp-row, [data-row]").filter(has_text="箱子里是谁").first.click()
    page.locator(".lp-track, .lp-map").first.wait_for()
    app.shot("流程_线库")

    # 撤销一处；退回一句，那以后 AI 改的都还原，推演留着
    app.say("改名：过江记")
    changed = app.chat.locator("[data-kind=change]").last
    page.locator(".side-book__name").get_by_text("过江记").wait_for()
    app.button("撤销", changed).click()
    page.locator(".side-book__name").get_by_text("山里挖出一座城").wait_for()
    changed.get_by_text("已撤销").wait_for()
    app.say("改名：渡口")
    page.locator(".side-book__name").get_by_text("渡口").wait_for()
    app.chat.locator(".ch-dots").wait_for(state="detached")
    said = app.chat.locator("[data-kind=author]").last
    said.hover()
    app.button("更多操作", said).click()
    app.button("退回到这里", said).click()
    app.button("退回", page.locator("dialog")).click()
    page.locator(".side-book__name").get_by_text("山里挖出一座城").wait_for()
    page.wait_for_function("() => document.querySelector('.ch-ta').value === '改名：渡口'")  # 原话放回输入框


def test_a_world_from_a_template_edited_blended_and_undone(start):
    """用一份模板开书；改一条设定、建一个人物；融合一次再撤销，和没做过一样；设置里连一家、选模型；换书再回来。"""
    app = start()
    page = app.page
    book = app.new_book("山里挖出一座城")
    page.get_by_text("使用", exact=True).first.click()
    asked = app.settle(app.report("世界观和主角都定好了"))
    assert "主角这样写，可以吗？" in asked
    page.locator(".wp-pc").get_by_text("陆小满").first.wait_for()  # 问主角行不行时，左边自己翻到他
    app.button("蓝本", exact=False).first.click()
    page.get_by_text("主模板", exact=True).first.wait_for()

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

    # 设置：填假密钥、选模型
    app.button("设置", exact=False).last.click()
    page.get_by_role("radio", name="服务商").click()
    app.button("备用服务商").click()
    page.get_by_label("API 密钥").fill("demo-second-key")
    app.button("验证并保存").click()
    page.get_by_text("•••• ••••", exact=False).wait_for()
    names = page.locator(".st-model__name").all_inner_texts()
    page.locator(".st-model__pick").last.click()
    page.locator(".st-model__pick--on", has_text=names[-1]).wait_for()
    assert len(names) > 1 and page.locator(".st-model__name").all_inner_texts() == names  # 选中的留在原位，不跳到第一行
    page.get_by_role("button", name="收藏", exact=False).first.click()
    app.button("‹ 全部服务商").click()
    page.get_by_role("radio", name="模型分配").click()
    app.shot("设置_模型分配")

    # 选什么都不挪位置；没单独设的跟着默认模型的强度
    def places():
        return page.locator(".st-row, .st-row .ui-sel").evaluate_all(
            "(all) => all.map((e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map(Math.round); })"
        )

    def choose(row: str, column: str, option: str):
        cell = page.locator(".st-row", has_text=row).locator(f".st-row__{column}")
        cell.get_by_role("button").click()
        cell.get_by_role("option", name=option).click()

    def effort_of(row: str):
        return page.locator(".st-row", has_text=row).locator(".st-row__effort .ui-sel__btn")

    before = places()
    choose("未单独指定", "model", "备用模型")
    sync_api.expect(effort_of("世界观")).to_have_text("自动")
    choose("未单独指定", "effort", "中")
    sync_api.expect(effort_of("世界观")).to_have_text("中")
    assert places() == before
    choose("正文写作", "effort", "高")
    choose("审核", "model", "示例模型")
    sync_api.expect(effort_of("正文写作")).to_have_text("高")
    sync_api.expect(effort_of("审核")).to_have_text("不支持")
    sync_api.expect(effort_of("世界观")).to_have_text("中")
    assert places() == before
    app.shot("设置_模型分配_选好以后")
    app.button("关闭", page.locator("dialog")).click()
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


def test_settings_open_at_once_even_when_they_are_slow_to_read(start):
    """刚启动时设置要读几秒：点了窗口马上出来，写着正在读取，读到了自己换上；没读到能重试。"""
    app = start()
    app.page.add_init_script("""
        const send = window.fetch;
        window.__settings = "slow";
        window.fetch = async (url, options) => {
          if (String(url).endsWith("/api/settings") && window.__settings) {
            await new Promise((go) => (window.__go = go));
            if (window.__settings === "broken") throw new TypeError("断了");
          }
          return send(url, options);
        };
    """)
    app.go("/")
    app.page.reload()
    app.button("设置", exact=False).last.click()
    dialog = app.page.locator("dialog[open]")
    dialog.get_by_text("正在读取").wait_for(timeout=1000)
    dialog.get_by_role("button", name="存储").wait_for()  # 左边的分类照常在
    app.page.evaluate("() => { __settings = 'broken'; __go(); }")
    dialog.get_by_role("button", name="重试").click()
    app.page.wait_for_function("__settings === 'broken'")
    app.page.evaluate("() => { __settings = ''; __go(); }")
    dialog.get_by_text("默认模型", exact=True).wait_for()


def test_words_said_before_the_new_book_has_its_conversation_are_kept(start):
    """一进新书就说话：那个空对话还没开好，这句话和回复也不能不见，也不多开一个。"""
    app = start()
    app.page.add_init_script("""
        const send = window.fetch;
        window.fetch = async (url, options) => {
          const got = await send(url, options);
          if (options?.method === "POST" && String(url).endsWith("/chat-sessions")) await new Promise((done) => setTimeout(done, 1500));
          return got;
        };
    """)
    book = app.new_book("刚开的书")
    app.say("我想写末日公路，跟着车队逃命")
    app.chat.locator("[data-kind=ai]").first.wait_for()
    app.page.wait_for_timeout(1500)
    assert app.chat.locator("[data-kind=author]").count() == 1 and app.chat.locator("[data-kind=ai]").count() == 1
    assert (
        app.page.evaluate(
            "(id) => fetch(`/api/novels/${id}/chat-sessions`).then((r) => r.json()).then((x) => x.length)", book
        )
        == 1
    )


def test_a_reply_survives_leaving_the_page_and_a_dropped_connection(start, monkeypatch):
    """回到一半：换页、断网、再接上，一个字不漏也不重；打到一半的话跟着走；停止就停在那里。"""
    app = start()
    page = app.page
    world = f"/n/{app.made['novel_id']}/world"
    app.go(world)
    gate = Gate(monkeypatch)
    app.button("女骑士的悲剧", exact=False).click()
    app.button("＋ 新对话").click()
    app.say("货都送到了吗")
    assert gate.reached.wait(10)
    last = app.chat.locator("[data-kind=ai]").last
    last.get_by_text("第1箱货送到了。", exact=False).wait_for()
    page.locator(".ch-ta").fill("打到一半的话")
    app.button("总览").first.click()
    page.locator(".op-title").wait_for()
    app.button("线库").first.click()
    assert "第1箱货送到了。" in last.inner_text() and page.locator(".ch-ta").input_value() == "打到一半的话"

    page.context.set_offline(True)
    page.wait_for_timeout(300)
    gate.release.set()
    page.wait_for_timeout(1500)
    page.context.set_offline(False)
    page.wait_for_function(
        "(text) => [...document.querySelectorAll('[data-kind=ai]')].at(-1).innerText.trim() === text", arg=gate.TEXT
    )
    app.button("发送").wait_for()
    assert app.chat.locator("[data-kind=ai]").count() == 1 and page.locator(".ch-ta").input_value() == "打到一半的话"
    app.problems = [p for p in app.problems if "ERR_INTERNET_DISCONNECTED" not in p]

    gate.release.clear()
    gate.reached.clear()
    app.say("再说一遍")
    assert gate.reached.wait(10)
    page.wait_for_timeout(700)  # 停止钮刚出现时不认点击，免得双击发送误停
    app.button("停止回复").click()
    app.chat.get_by_text("已停止").wait_for()
    gate.release.set()
    said = app.chat.locator("[data-kind=ai]").last.inner_text()
    page.wait_for_timeout(500)
    assert 0 < len(said) < len(gate.TEXT) and app.chat.locator("[data-kind=ai]").last.inner_text() == said


def test_what_changed_can_be_taken_back_and_what_is_deleted_is_gone(start):
    app = start()
    page, made = app.page, app.made
    app.go(f"/n/{made['novel_id']}/card/{made['route_card']}")

    # 改卡纲能撤
    app.button("修改", page.locator(".cp-kg")).click()
    page.locator(".cp-kg textarea").fill("塔门锁着，他翻窗进去")
    app.button("保存", page.locator(".cp-kg")).click()
    outline = page.locator(".cp-kg__text")
    outline.get_by_text("塔门锁着").wait_for()
    page.locator(".app-said").get_by_role("button", name="撤销").click()
    outline.get_by_text("一个人守到天亮").wait_for()
    page.locator(".app-said").get_by_text("已撤销").wait_for()

    # 删章、删卡、删卷：都说清删了就没了
    page.locator(".side-row").filter(has_text="已写过的卡").locator(".side-row__go").click()
    page.locator(".cp-row[data-chapter]").first.click()
    app.button("编辑正文").click()
    app.button("删除这一章", page.locator(".cp-read__top")).click()
    page.get_by_text("删除后无法恢复。").wait_for()
    app.button("删除这一章", page.locator("dialog")).click()
    page.locator(".cp-read").wait_for(state="detached")
    page.locator(".cp-row[data-chapter]").wait_for(state="detached")  # 一章不剩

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
    app.button("修改", page.locator(".cp-kg")).click()
    page.locator(".cp-kg textarea").fill("新员工发现箱子会说话")
    app.button("世界观").first.click()
    page.locator(".wp-page").wait_for()
    page.go_back()
    app.button("修改", page.locator(".cp-kg")).click()
    box = page.locator(".cp-kg textarea")
    assert box.input_value() == "新员工发现箱子会说话"
    page.route("**/console", lambda r: r.fulfill(status=400, json={"detail": "正在写第 1 章，请等它完成"}))
    app.button("保存").click()
    page.locator(".cp-kg").get_by_text("正在写第 1 章，请等它完成").wait_for()
    assert box.input_value() == "新员工发现箱子会说话"
    page.unroute("**/console")
    app.problems.clear()  # 刚才那一次是故意的
    app.button("保存").click()
    page.locator(".cp-kg__text").get_by_text("新员工发现箱子会说话").wait_for()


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
        f"{plain}/lines",
        f"{plain}/volume/{made['volume2']}",
    ]
    paths += [
        stress,
        f"{stress}/world",
        f"{stress}/read",
        f"{stress}/card/{full['cards'][0]}",
        f"{stress}/card/{full['cards'][5]}",
        f"{stress}/lines",
        f"{stress}/volume/{full['volume']}",
    ]
    found = {}
    for path in paths:
        app.go(path)
        app.page.locator(".sp-hero, .op-title, .wp-sheet, .rp-article, .cp-low, .lp-scroll, .vp-upper").first.wait_for()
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
                "线库",
                "卷纲",
                "满_总览",
                "满_世界",
                "满_正文",
                "满_卡",
                "满_写完的卡",
                "满_线库",
                "满_卷纲",
            ][paths.index(path)]
        )
        if bad := [x for x in app.scan() if "rp-no" not in x["el"]]:  # 大号章号的字框自带空白
            found[path] = bad
    assert found == {}
