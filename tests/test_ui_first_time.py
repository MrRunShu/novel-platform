"""第一次用的作者会撞上的：该看见的没摆出来、点了没反应、打的字没了、说的和做的不一样。真服务加无头浏览器，假模型。"""

import re
import threading
from pathlib import Path

import fake_app
import pytest
import test_ui_app
import ui_kit
from test_ui_app import Gate

start, teller = test_ui_app.start, test_ui_app.teller  # 两个夹具
WIDTHS = pytest.mark.parametrize("width", sorted(ui_kit.SIZES))


def landed(page) -> None:
    """有一处正亮着绿圈。"""
    page.wait_for_function("document.getAnimations().some((a) => a.id === 'landed')")


def settle_until(app, title: str) -> None:
    """一件件答下去，直到右边摆出这一件。"""
    for _ in range(80):
        app.leaf.wait_for()
        app.page.wait_for_timeout(250)
        card = app.leaf.element_handle()  # 看的和点的是同一张：中间换了下一张，不能替他答掉
        if title in card.inner_text():
            return
        way = card.query_selector(".ch-opt:enabled, .ui-b1:enabled")
        if way is None or not card.evaluate("(e) => e.isConnected"):
            continue  # 答过的那张正在收走
        way.click()
        app.page.wait_for_function("(e) => !e.isConnected", arg=card)
    raise AssertionError(title)


def clear_loose(app) -> None:
    """预置的书里有一条等点头的新线，在哪一页都摆着：先收下，不挡着后面。"""
    app.press("采纳 1 样")


@WIDTHS
def test_a_new_book_shows_what_it_asks_him_to_agree_to(start, monkeypatch, width):
    """问「可以吗」时看得到内容、左边翻到那里；说清开书到第几件；点子有名字和推荐理由；主角写了什么全摆出来，每一栏都能改能清空；写第一张卡能让 AI 先想一个梗概。"""
    app = start(width)
    page, leaf = app.page, app.leaf
    gate = Gate(monkeypatch)
    real = fake_app.reply_for

    def slow(role, user):
        if role == "twist_ideas" and not gate.release.is_set():
            gate.reached.set()
            gate.release.wait(20)
        return real(role, user)

    monkeypatch.setattr(fake_app, "reply_for", slow)
    app.new_book("捡破烂的")
    page.get_by_text("使用", exact=True).first.click()
    page.wait_for_function("document.querySelector('.ch-opt')")  # 模板自带的几个问题
    while not gate.reached.is_set():
        if (ways := leaf.locator(".ch-opt:enabled")).count():
            ways.first.click()
        page.wait_for_timeout(300)
    app.chat.locator(".ch-pg").get_by_text("开书第 2 件，共 6 件：想哪里和别人不一样").wait_for()
    app.shot("开书_第几件")
    gate.release.set()

    settle_until(app, "想在哪一处和别人不一样")
    first = leaf.locator(".ch-opt").first.inner_text().split("\n")
    assert first[0] == "旧货" and first[-1] == "推荐：改动最小"
    assert page.locator(".ch-pg").count() == 0  # 在等他，不写「正在……」
    app.shot("开书_点子")

    settle_until(app, "整套世界观这样定")
    details = leaf.locator(".ch-kv").all_inner_texts()
    assert len(details) > 3 and all("条：" in x or "套：" in x for x in details), details
    page.locator(".wp-pane [data-card^='entry:']").first.wait_for()  # 左边不再停在模板库
    app.shot("开书_看世界")
    app.button("蓝本", exact=False).first.click()
    app.button("查看 ›", leaf).click()
    landed(page)
    page.locator(".wp-pane [data-card^='entry:']").first.wait_for()

    settle_until(app, "主角这样写")
    told = leaf.locator(".ch-leaf__body").inner_text()
    assert all(x in told for x in ("陆小满", "什么都捡、从不吃亏的旧货贩子", "把全部家当一次退掉")), told
    sheet = page.locator(".wp-pc")
    sheet.get_by_text("陆小满").first.wait_for()  # 左边翻开的就是他
    app.shot("开书_看主角")
    card = leaf.element_handle()
    leaf.locator(".ch-opt").first.click()
    page.wait_for_function("(e) => !e.isConnected", arg=card)
    app.settle(app.report("世界观和主角都定好了"))
    app.chat.locator(".ch-sec--next").get_by_text("写第一张故事卡").wait_for()  # 说清接下来做什么
    app.shot("开书_定好了")

    page.get_by_text("放回", exact=True).click()
    sheet.wait_for(state="detached")
    app.button("查看 ›", app.chat.locator("[data-kind=done]").filter(has_text="主角这样写")).click()
    landed(page)
    app.button("势力与种族", exact=False).first.click()
    app.button("未分配").first.click()
    page.locator("[data-card^='person:'] .wp-pb").first.click()
    assert "待定" not in sheet.inner_text() and "欠的钱一定还" in sheet.inner_text()
    app.shot("主角_全摆出来")
    app.button("修改", sheet).click()  # 清空一栏、改一栏、删一个标签，别的不动
    form = page.locator(".wp-pe")
    cell = lambda name: form.locator(".wp-el").filter(has=page.locator(".wp-l", has_text=name))  # noqa: E731
    cell("立场").locator("textarea, [contenteditable]").first.fill("")
    cell("身份").locator("textarea, [contenteditable]").first.fill("我改的身份")
    cell("性格").locator(".wp-x").first.click()
    app.button("保存", page.locator(".wp-oact--form")).click()
    form.wait_for(state="detached")
    page.reload()
    page.locator(".wp-pc").or_(app.button("势力与种族", exact=False)).first.wait_for()
    if not sheet.count():
        app.button("势力与种族", exact=False).first.click()
        app.button("未分配").first.click()
        page.locator("[data-card^='person:'] .wp-pb").first.click()
    now = sheet.inner_text()
    assert "欠的钱一定还" not in now and "我改的身份" in now and "抠门" not in now and "讲信用" in now, now
    app.shot("主角_改过")

    # 写第一张故事卡：就在聊天栏里填，左边不弹小窗；AI 能先想一个梗概
    app.button("新故事卡", app.chat).last.click()
    story = app.idea("story")
    assert page.locator(".fm-pop").count() == 0
    app.button("AI 生成", story).click()
    page.wait_for_function("document.querySelector('.ch-leaf textarea')?.value === '点子1'")
    app.shot("新故事卡_AI填好")
    app.button("换一个", story).click()
    page.wait_for_function("document.querySelector('.ch-leaf textarea').value !== '点子1'")
    story.get_by_label("梗概").fill("我自己写的")
    assert app.button("换一个", story).count() == 0  # 他写了自己的，不给盖掉的机会


@WIDTHS
def test_a_book_written_from_scratch_says_so_and_asks_before_swapping(start, width):
    app = start(width)
    page, book = app.page, app.new_book("从零来的")
    fake_app.builders.entry(
        app.svc.root, book, fake_app.kinds.PLACE, "公司大厅", intro="夜里灯不灭", source="ai", pending=True
    )
    page.reload()
    world = f"fetch('/api/novels/{book}/world').then((r) => r.json()).then((w) => JSON.stringify([w.entries, w.blueprint.main]))"
    app.button("蓝本", exact=False).first.click()
    assert "从零写的" in page.locator(".wp-ph").inner_text() and "从零写的" in page.locator(".wp-bp").inner_text()
    assert page.get_by_text("这本书还没有蓝本").count() == 0
    app.shot("蓝本_从零写的")
    before = page.evaluate(world)
    app.button("换成这份").first.click()
    asked = page.locator("dialog")
    asked.get_by_text("将换掉").wait_for()
    assert "公司大厅" in asked.inner_text()
    app.shot("蓝本_先问")
    app.button("取消", asked).click()
    assert page.evaluate(world) == before
    app.button("换成这份").first.click()
    app.button("换成这份", asked).click()
    asked.wait_for(state="detached")
    page.get_by_text("主模板", exact=True).first.wait_for()


@WIDTHS
def test_a_card_without_a_name_from_stage_to_chapter(start, monkeypatch, width):
    """没起名的卡到处叫「故事一」；没起草成写明原因、能再来；意见重来时他写过的格子不盖；想到一半能停。"""
    app = start(width)
    page, leaf, bar = app.page, app.leaf, app.next_box
    app.new_book("送货的")
    app.new_card("", "阿吉接了送货的活，货是一只会说话的箱子")
    name = page.locator(".cp-head__name").inner_text()
    assert (
        name.startswith("故事")
        and name in page.locator(".side-row--on").inner_text()
        and name in bar.locator(".ui-next__seg").get_attribute("title")
    )

    real, broken = fake_app.reply_for, [True]
    monkeypatch.setattr(
        fake_app,
        "reply_for",
        lambda role, user: "不是 JSON" if role == "stage_card" and broken else real(role, user),
    )
    app.next("定第一张阶段卡")
    page.locator(".ch-leaf[data-card=error]").wait_for()
    assert "起草阶段卡" in leaf.inner_text()
    app.shot("起草阶段卡_没成")
    broken.clear()
    app.press("从中断处继续")
    stage = app.idea("stage_card")
    stage.get_by_label("处境").fill("欠着三天房钱")
    stage.get_by_label("修改意见").fill("大场面太多")
    app.button("提交，AI 据此重新起草", stage).click()
    page.get_by_text("已照你的意见重排：大场面太多").wait_for()
    assert stage.get_by_label("处境").input_value() == "欠着三天房钱"
    assert stage.get_by_label("修改意见").input_value() == ""
    app.press("确定")

    # 想到一半停下：什么都没存，还能再定
    reached, release = threading.Event(), threading.Event()

    def slow(role, user):
        if role == "chapter_ideas" and not release.is_set():
            reached.set()
            release.wait(20)
        return real(role, user)

    monkeypatch.setattr(fake_app, "reply_for", slow)
    app.next("定第 1 章")
    assert reached.wait(10)
    app.chat.locator(".ch-pg").get_by_text("正在想这一章写什么").wait_for()
    app.shot("正在想这一章写什么")
    app.button("停止", app.chat.locator(".ch-pg")).click()
    release.set()
    app.next("定第 1 章")
    ideas = app.idea("chapter_ideas")
    # 自己写一条，改了还能停、能看着它写
    ideas.get_by_label("自行填写本章内容").fill("他把箱子扔进河里")
    app.press("确认并写作")
    page.locator(".cp-read").wait_for()  # 左边翻到这一章，看着它写
    app.settle(app.report("写好了第 1 章"))
    app.button("‹ 章节").click()
    assert "他把箱子扔进河里" in page.locator(".cp-row[data-chapter]").first.inner_text()
    app.shot("章列表")


@WIDTHS
def test_a_card_he_ignores_folds_and_what_he_typed_on_it_stays(start, width):
    """不理那张卡、直接打字：它收成一行「没有填」；他在上面改到一半的字，换页、刷新都还在；他说了怎么改，AI 重出一份。"""
    app = start(width)
    page = app.page
    app.new_book("送货的")
    app.new_card("送箱子", "阿吉接了送货的活")
    app.next("定第一张阶段卡")
    app.idea("stage_card").get_by_label("阶段目标").fill("把箱子送到塔顶")
    app.button("线库").first.click()
    page.locator(".ch-leaf[data-card=stage_card]").wait_for(state="detached")
    page.locator(".side-row").filter(has_text="送箱子").locator(".side-row__go").click()
    assert app.idea("stage_card").get_by_label("阶段目标").input_value() == "把箱子送到塔顶"
    page.reload()
    assert app.idea("stage_card").get_by_label("阶段目标").input_value() == "把箱子送到塔顶"
    page.wait_for_function("document.querySelector('.ch-tag')?.innerText.includes('送箱子')")
    page.wait_for_timeout(500)  # 对话还在读的时候打的字会被换掉

    app.say("他小时候是不是怕水")  # 闲聊：卡收成一行，点开还在
    slip = page.locator(".ch-slip")
    slip.get_by_text("没有填").wait_for()
    app.shot("不理卡_收成一行")
    slip.click()
    before = app.idea("stage_card").get_by_label("名字").input_value()
    app.button("发送").wait_for()
    app.say("换一份：开头再狼狈一点")
    page.wait_for_function(
        "(was) => { const e = document.querySelector('.ch-leaf[data-card=stage_card] textarea'); return e && e.value !== was; }",
        arg=before,
    )
    page.get_by_text("已照你的意见重排").wait_for()


def test_the_new_story_he_is_typing_survives_and_starts_blank_the_next_time(start):
    app = start()
    page = app.page
    app.new_book("送货的")
    page.locator(".side-plus").first.click()
    app.button("新故事卡", page.get_by_label("故事", exact=True)).click()
    app.idea("story").get_by_label("梗概").fill("阿吉接了送货的活")
    page.locator(".side-row, .side-draft").get_by_text("阿吉接了送货的活").first.wait_for()  # 左边跟着显示
    app.button("线库").first.click()
    assert app.idea("story").get_by_label("梗概").input_value() == "阿吉接了送货的活"
    page.reload()
    app.new_card("送箱子", "阿吉接了送货的活，货是一只箱子", "箱子骂人")
    shown = page.evaluate(
        "(id) => fetch(`/api/novels/${location.hash.split('/')[2]}/cards/${id}`).then((r) => r.json())",
        page.url.split("/")[-1],
    )
    assert [x["text"] for x in shown["scenes"]] == ["箱子骂人"]
    page.locator(".side-plus").first.click()
    app.button("新故事卡", page.get_by_label("故事", exact=True)).click()
    assert app.idea("story").get_by_label("梗概").input_value() == ""


def test_words_not_sent_yet_survive_a_reload_book_by_book(start):
    app = start()
    page = app.page
    stopped = []
    page.on("dialog", lambda d: (stopped.append(d.type), d.accept()))
    world = f"/n/{app.made['novel_id']}/world"
    box = page.locator(".ch-ta")
    app.go(world)
    app.chat.locator("[data-kind=ai]").first.wait_for()
    box.fill("还没想好的一句话")
    page.reload()
    page.wait_for_function("document.querySelector('.ch-ta')?.value === '还没想好的一句话'")
    assert stopped == []
    app.new_book("另一本")
    page.wait_for_timeout(500)
    assert box.input_value() == ""
    app.go(world)
    page.wait_for_function("document.querySelector('.ch-ta')?.value === '还没想好的一句话'")
    box.press("Enter")
    app.chat.locator("[data-kind=author]").get_by_text("还没想好的一句话").wait_for()
    app.button("发送").wait_for()
    page.reload()
    app.chat.locator("[data-kind=author]").get_by_text("还没想好的一句话").wait_for()
    assert box.input_value() == ""


@WIDTHS
def test_an_opinion_on_one_paragraph_changes_only_that_one(start, width):
    """停在一段上浮出「修改」；交了意见那一段写着正在改；改好了先看改前改后，保留原文就一个字不动。"""
    app = start(width)
    page, made = app.page, app.made
    app.go(f"/n/{made['novel_id']}/card/{made['written_card']}")
    clear_loose(app)
    page.locator(".cp-row[data-chapter]").first.click()
    paras = page.locator("p.cp-para")
    paras.first.wait_for()
    before = paras.all_inner_texts()
    paras.first.hover()
    app.shot("正文_悬停")
    app.button("修改", paras.first).click()
    page.locator(".cp-op textarea").fill("写得再狼狈一点")
    page.locator(".cp-op textarea").press("Enter")
    diff = page.locator(".cp-diff")
    diff.wait_for()
    assert "写得再狼狈一点" in diff.inner_text() and diff.count() == 1
    app.shot("正文_改前改后")
    app.button("保留原文", diff).click()
    diff.wait_for(state="detached")
    page.mouse.move(5, 5)
    assert paras.all_inner_texts() == before


@WIDTHS
def test_how_a_stage_ended_is_kept_for_the_ai_and_not_shown(start, width):
    """写完一个阶段，定下一张时上一段怎么收的尾、四种结果不摆给他看，照样存着给 AI 用；结尾那一句在阶段小块里能改。"""
    app = start(width)
    page = app.page
    app.new_book("送货的")
    app.new_card("送箱子", "阿吉接了送货的活")
    app.next("定第一张阶段卡")
    app.idea("stage_card").get_by_label("结尾").fill("他站在塔顶")
    app.press("确定")
    # 自己写一条，写完阶段就完了
    app.next("定第 1 章")
    ideas = app.idea("chapter_ideas")
    ideas.get_by_label("自行填写本章内容").fill("他把箱子扔进河里")
    ideas.get_by_role("checkbox", name="写完这一章，这个阶段就完了").last.click()
    app.press("确认并写作")
    app.settle(app.next_box.get_by_text("定下一张阶段卡", exact=True))
    app.button("‹ 章节").click()

    app.next("定下一张阶段卡")
    stage = app.idea("stage_card")
    assert "办成" not in stage.inner_text() and stage.get_by_label("上一段的结尾").count() == 0
    stage.get_by_label("修改意见").fill("别太急")
    app.button("提交，AI 据此重新起草", stage).click()
    page.get_by_text("已照你的意见重排：别太急").wait_for()
    app.press("确定")
    read = "() => { const [, , book, , card] = location.hash.split('/'); return fetch(`/api/novels/${book}/cards/${card}/route`).then((r) => r.json()).then((x) => x.stages[0]); }"
    first = page.evaluate(read)
    assert first["ended"] and first["ending"] and "办成" in first["outcome"]
    page.locator(".sr-rule__name").first.click()
    panel = page.locator(".sr-panel")
    assert "办成" not in panel.inner_text() and page.locator(".sr-end").get_by_text("办成").count() == 0
    app.shot("写完的阶段")


def test_the_first_press_on_the_box_shows_the_question_waiting_below(start):
    """新书第一次点顶上的框：不弹「还没有开始开书」，把下面「想写什么样的世界」那张卡展开、亮一下。"""
    app = start()
    app.new_book("刚开的书")
    app.leaf.wait_for()
    app.button("收起", app.leaf).click()
    app.leaf.wait_for(state="detached")
    app.next_box.locator("button.ui-next__seg").click()
    app.page.locator(".ch-dock--flash .ch-leaf").wait_for()
    assert app.page.locator(".app-said").count() == 0


@WIDTHS
def test_writing_can_be_left_found_again_and_stopped_half_way(start, monkeypatch, width):
    """正在写的时候：刷新回到那一章，在别的页能点「去看」；停在一半，清单不出下一章，点哪都是接着写这一章；写完重写，先说清、写完能撤。"""
    app = start(width)
    page = app.page
    app.new_book("送货的")
    app.new_card("送箱子", "阿吉接了送货的活")
    app.next("定第一张阶段卡")
    app.press("确定")

    reached, release = threading.Event(), threading.Event()
    real = fake_app.FakeChat._stream

    def slow(model, messages, *args, **kwargs):
        writing = fake_app.role_of(messages[0].content) == "chapter_write"
        for n, chunk in enumerate(real(model, messages, *args, **kwargs)):
            if writing and n == 30 and not release.is_set():
                reached.set()
                release.wait(30)
            yield chunk

    monkeypatch.setattr(fake_app.FakeChat, "_stream", slow)
    app.next("定第 1 章")
    app.idea("chapter_ideas").locator("[data-idea='1'] .ch-ck").click()
    app.press("确认并写作")
    assert reached.wait(20)
    page.locator(".cp-caret").wait_for()
    page.reload()
    page.locator(".cp-read .cp-caret").wait_for()  # 还在这一章，接着看它写
    app.shot("刷新以后还在写")
    app.button("线库").first.click()
    app.next_box.get_by_text("去看").click()
    page.locator(".cp-read").wait_for()
    app.button("停", app.next_box).click()
    release.set()
    page.locator(".cp-broke, .ch-leaf").first.wait_for()
    app.button("‹ 章节").click()
    page.locator(".cp-row[data-chapter]").first.wait_for()
    assert page.locator("[data-next=chapter]").count() == 0
    app.shot("停在一半")
    page.locator(".cp-row[data-chapter]").first.click()
    app.button("从断的地方接着写").click()
    app.settle(app.next_box.get_by_text("定第 2 章", exact=True))

    # 他亲手改过一段再重写：先说清盖掉什么；取消就什么都没动，改过的那段话还在
    page.locator("p.cp-para").first.wait_for()
    app.button("编辑正文").click()
    page.locator(".cp-read [contenteditable], .cp-read textarea").first.fill("他亲手写的一段。")
    app.button("保存", page.locator(".cp-read__top")).click()
    page.locator("p.cp-para").filter(has_text="他亲手写的一段。").wait_for()
    read = "() => [...document.querySelectorAll('p.cp-para')].map((p) => p.innerText).join()"
    page.locator("p.cp-para").first.wait_for()
    before = page.evaluate(read)
    page.locator(".cp-brief__line").click()
    page.locator("textarea.cp-brief__text").fill("他把箱子扔进河里。")
    app.button("按此重写正文").click()
    asked = page.locator("dialog")
    assert "亲手改过的字也会盖掉" in asked.inner_text() and "撤销" in asked.inner_text()
    app.shot("重写_先问")
    app.button("取消", asked).click()
    asked.wait_for(state="detached")
    assert (
        page.locator("textarea.cp-brief__text").input_value() == "他把箱子扔进河里。" and page.evaluate(read) == before
    )
    assert page.locator(".cp-brief [role=alert]").count() == 0
    app.button("按此重写正文").click()
    app.button("重写", asked).click()
    page.locator(".app-said").get_by_text("第 1 章重写好了").wait_for()
    app.shot("重写_写好了")


def test_taking_back_a_settled_card_brings_it_back_with_his_words(start):
    """撤销「定阶段卡」：那张卡连他改过的字摆回来；已经写了章的不给撤，原因就写在那一行下面。想看的场景建好以后还能改。"""
    app = start()
    page = app.page
    app.new_book("送货的")
    app.new_card("送箱子", "阿吉接了送货的活", "箱子骂人", "雨里收摊")
    kg = page.locator(".cp-kg")
    app.button("展开", kg).click()
    app.button("箱子骂人", kg).click()
    kg.locator(".cp-kg__sceneedit input").fill("箱子夸人")
    kg.locator(".cp-kg__sceneedit input").press("Enter")
    app.button("箱子夸人", kg).wait_for()
    app.button("去掉「雨里收摊」", kg).click()
    app.button("雨里收摊", kg).wait_for(state="detached")
    app.button("收起", kg).click()

    app.next("定第一张阶段卡")
    app.idea("stage_card").get_by_label("阶段目标").fill("把箱子送到塔顶")
    app.press("确定")
    settled = app.chat.locator("[data-kind=done]").filter(has_text="第 1 个阶段")
    app.button("撤销", settled.last).click()
    assert app.idea("stage_card").get_by_label("阶段目标").input_value() == "把箱子送到塔顶"
    app.shot("撤销定阶段卡_摆回来")
    app.press("确定")

    app.next("定第 1 章")
    app.idea("chapter_ideas").locator("[data-idea='1'] .ch-ck").click()
    app.press("确认并写作")
    app.settle(app.next_box.get_by_text("定第 2 章", exact=True))
    app.button("撤销", settled.last).click()
    app.chat.locator(".ch-fail").get_by_text("先撤").wait_for()
    app.shot("撤早先的阶段卡_不给撤")
    app.problems.clear()  # 不给撤就是 400


def test_deleting_a_chapter_keeps_the_card_that_is_being_settled(start):
    """定下一章的卡摆着时删掉前面一章：第几章变了，卡还在、还能定。"""
    app = start()
    page, made = app.page, app.made
    app.go(f"/n/{made['novel_id']}/card/{made['written_card']}")
    clear_loose(app)
    app.next_box.locator("button.ui-next__seg").click()
    app.press("确定")
    app.next_box.get_by_text("定第").click()
    ideas = app.idea("chapter_ideas")
    ideas.get_by_label("自行填写本章内容").fill("他把箱子扔进河里")
    page.locator(".cp-row[data-chapter]").first.click()
    app.button("编辑正文").click()
    app.button("删除这一章", page.locator(".cp-read__top")).click()
    app.button("删除这一章", page.locator("dialog")).click()
    page.locator("dialog").wait_for(state="detached")
    assert app.idea("chapter_ideas").get_by_label("自行填写本章内容").input_value() == "他把箱子扔进河里"
    app.press("确认并写作")
    page.locator(".cp-read").wait_for()


@WIDTHS
def test_a_turning_point_can_wait_and_what_he_picked_comes_back(start, width):
    """写转折点前停下来问；他说先不定，前面那几条建议回来，挑过的、改过的字、自己写的都在。"""
    app = start(width)
    app.new_book("送货的")
    app.new_card("送箱子", "阿吉接了送货的活")
    app.next("定第一张阶段卡")
    app.press("确定")
    app.next("定第 1 章")
    ideas = app.idea("chapter_ideas")
    ideas.get_by_label("第 1 条").fill("箱子在桥上开口了")
    ideas.get_by_label("自行填写本章内容").fill("他给家里写信")
    ideas.locator("[data-idea=turn] .ch-ck").click()
    ideas.locator("[data-idea=turn] .ch-tick").click()
    app.press("确认并写作")
    turn = app.idea("turning_point")
    assert turn.get_by_role("checkbox", name="写完这一章，这个阶段就完了").get_attribute("aria-checked") == "true"
    app.button("先不定", turn).click()
    ideas = app.idea("chapter_ideas")
    assert ideas.locator("[data-idea='1'] .ch-ck").get_attribute("aria-checked") == "true"
    assert ideas.get_by_label("第 1 条").input_value() == "箱子在桥上开口了"
    assert ideas.get_by_label("自行填写本章内容").input_value() == "他给家里写信"
    app.shot("转折点_先不定")


def test_the_log_stays_at_the_newest_line(start):
    """下面的卡收走、「正在想」没了、又来了新的一行：还停在最新。作者自己往上翻才离开。"""
    app = start(1280)
    page = app.page
    app.go(f"/n/{app.made['novel_id']}/world")
    app.chat.locator("[data-kind=ai]").first.wait_for()
    for n in range(6):
        app.say(f"第 {n} 句话" + "，箱子又说了一遍它不想去塔顶" * 8)
        app.chat.locator("[data-kind=author]").get_by_text(f"第 {n} 句话").wait_for()
        app.button("发送").wait_for()
        app.chat.locator(".ch-dots").wait_for(state="detached")
    box = page.locator(".ch-box")
    gap = "(b) => b.scrollHeight - b.scrollTop - b.clientHeight"
    # 窗口一下子变高，位置被浏览器往上挪；还没轮到页面反应，新的一行又来了
    left = box.evaluate("""async (b) => {
        const wait = () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
        b.style.overflowAnchor = 'none'; // 真出事时上面的行正好被换掉，浏览器没有东西可以靠
        b.style.flex = '0 0 260px';
        await wait(); await wait();
        b.style.flex = '';
        b.scrollTop;
        const more = document.createElement('div');
        more.style.cssText = 'flex:none;height:300px';
        b.firstElementChild.append(more);
        b.dispatchEvent(new Event('scroll')); // 两帧之间变的，浏览器就先告诉滚动、后告诉变高；这里不碰运气
        await wait(); await wait(); await wait();
        const left = b.scrollHeight - b.scrollTop - b.clientHeight;
        more.remove();
        await wait();
        return left;
    }""")
    assert left < 3 and page.locator(".ch-toend").count() == 0
    box.hover()
    page.mouse.wheel(0, -200)
    page.locator(".ch-toend").wait_for()
    page.wait_for_timeout(1000)
    assert box.evaluate(gap) > 100


@WIDTHS
def test_a_reply_that_needs_a_model_leads_to_the_settings(start, width):
    app = start(width)
    page = app.page
    app.go(f"/n/{app.made['novel_id']}/world")
    app.chat.locator("[data-kind=ai]").first.wait_for()
    app.svc.models.disconnect("demo")
    app.say("在吗")
    app.button("去设置 ›", app.chat).first.wait_for()
    app.shot("没连模型")
    app.button("去设置 ›", app.chat).first.click()
    page.locator("dialog").get_by_text("添加服务商").wait_for()
    app.shot("没连模型_设置")
    app.problems.clear()  # 没连模型那一句本来就发不成


def test_a_candidate_line_is_not_an_empty_library(start):
    app = start()
    page = app.page
    app.new_book("只有候选")
    book = page.url.split("/")[-2]
    from novel_platform.storage import lines

    fake_app.builders.create_line(app.svc.root, book, "爸爸去哪了", "十一年前没回来", state=lines.CANDIDATE)
    app.button("线库").first.click()
    page.locator(".lp-pend").get_by_text("爸爸去哪了").wait_for()
    assert page.get_by_text("暂无故事线").count() == 0


@WIDTHS
def test_every_cell_of_the_volume_plan_can_be_read_and_changed(start, width):
    """AI 照着推的那九格平时收着；点开都看得到，改了就是他写的，刷新还在。"""
    app = start(width)
    page, made = app.page, app.made
    from novel_platform.storage import novels, volumes

    long = "他每过一道关，身边就少一个人。" * 12
    with novels.session(app.svc.root, made["novel_id"]) as s:
        volumes.write_cells(s, made["volume2"], {"shape": "先升后降", "deep": long}, "ai")
    app.go(f"/n/{made['novel_id']}/volume/{made['volume2']}")
    app.button("展开卷纲").click()
    box = page.locator("dialog")
    cells = box.locator("[data-cell]")
    assert cells.count() == 9
    assert "AI 写的" in box.locator("[data-cell=shape]").inner_text()
    app.shot("卷纲_展开")
    pull = box.locator("[data-cell=pull]")
    pull.get_by_role("button").click()
    pull.locator("textarea").fill("船能开多远")
    pull.get_by_role("button", name="保存").click()
    pull.get_by_text("船能开多远").wait_for()
    assert "AI 写的" not in pull.inner_text()
    page.reload()
    app.button("展开卷纲").click()
    pull.get_by_text("船能开多远").wait_for()


def test_see_lands_somewhere_for_every_kind_of_thing(start):
    """「查看 ›」：每一种指得到的东西都点两回。头一回去到那里；第二回人已经在那儿了，也要翻到、亮一下。"""
    app = start()
    page, made, svc = app.page, app.made, app.svc
    nid = made["novel_id"]
    from novel_platform.storage import abilities, novels, route

    with novels.session(svc.root, nid) as s:
        found = route.look(s, made["past_card"])
        marks = {"name": "印记", "layers": [{"name": "几道印", "shared": False}], "items": [{"name": "一道印"}]}
        system = abilities.put_system(s, marks)["id"]
    first_entry = page.locator(".wp-pane [data-card^='entry:']").first
    places = {
        "card": (f"card:{made['card_id']}", page.locator(".cp-row[data-chapter]").first),
        "inbox": (f"inbox:{made['route_card']}", page.locator("[data-land=inbox]")),
        "step": (f"step:{found.steps[2]['id']}", page.locator(".sr-panel").get_by_text("第3夜").first),
        "stage": (f"stage:{found.stages[0]['id']}", page.locator(".sr-panel .sr-stage__hint")),
        "chapter": (f"chapter:{made['past_chapters'][0]}", page.locator(".cp-read")),
        "volume": (f"volume:{made['volume2']}", page.locator(".vp-upper")),
        "line": (f"line:{made['lines']['main']}", page.get_by_text("弄明白那三页是谁加的").first),
        "seed": (f"seed:{made['seeds']['open']}", page.get_by_text("前台抽屉里上了锁的名册").first),
        "kind": ("kind:", first_entry),
        "entry": (made["place"], page.locator(".wp-open").get_by_text("公司大厅").first),
        "person": (f"person:{made['hero']}", page.locator(".wp-pc")),
        "system": (f"system:{system}", page.locator(".wp-pane").get_by_text("一道印").first),
        "template": ("template:road", page.locator(".wp-pvbar").get_by_text("末日车队")),
        "blend": ("blend:", page.locator(".wp-tab.wp-on").get_by_text("融合")),
        "page": ("page:world", first_entry),
        "read": ("", None),  # 正文页没有对话栏，点了就离开这里，不会在同一页再点一回
    }
    source = (Path(__file__).parents[1] / "frontend/js/book/chatRows.js").read_text(encoding="utf-8")
    listed = re.search(r"const PLACES = \[(.*?)\]", source)[1].replace('"', "").split(", ")
    assert set(places) == set(listed), "加了一种引用，这里也要试一遍"
    app.go(f"/n/{nid}/world")
    app.chat.locator("[data-kind=ai]").first.wait_for()
    for kind, (ref, there) in places.items():
        if not ref:
            continue
        svc.chat.tell(nid, "done", {"title": f"看{kind}", "answer": "好", "link": ref})
        see = app.button("查看 ›", app.chat.locator("[data-kind=done]").filter(has_text=f"看{kind}"))
        see.click()
        there.wait_for()
        page.wait_for_timeout(1500)  # 头一回亮的圈灭掉
        see.click()
        landed(page)
        there.wait_for()


@WIDTHS
def test_a_volume_that_is_gone_says_so_and_can_still_be_brought_back(start, width):
    """撤销升级以后，从对话里点「查看」那一卷：说找不到了，不摆出一页改不了的旧东西；那一行还能把它要回来。"""
    app = start(width)
    page, svc, nid = app.page, app.svc, app.made["novel_id"]
    from novel_platform.planning import promote

    card = app.made["written_card"]
    job = promote.start(svc, nid, card, name="渡口", mode="plain")
    assert svc.jobs.wait(job["id"], 20)
    volume = svc.jobs.read(nid, job["id"])["detail"]["volume_id"]
    app.go(f"/n/{nid}/volume/{volume}")
    app.chat.locator("[data-kind=ai]").first.wait_for()
    svc.chat.tell(nid, "done", {"title": "看这一卷", "answer": "好", "link": f"volume:{volume}"})
    page.locator(".vp-upper").wait_for()
    app.button("撤销升级").first.click()
    asked = page.locator("dialog[open]")
    assert "右边对话" in asked.inner_text()
    app.shot("撤销升级_先问")
    app.button("撤销升级", asked).click()
    page.wait_for_url(f"**/card/{card}")
    app.button("关闭", page.locator(".app-said")).click()  # 底下那条「撤销」没了
    app.button("查看 ›", app.chat.locator("[data-kind=done]").filter(has_text="看这一卷")).click()
    page.locator(".ui-two__main").get_by_text("找不到").first.wait_for()
    assert page.locator(".vp-upper").count() == 0
    app.shot("没了的卷")
    row = app.chat.locator("[data-kind=done]").filter(has_text="撤销升级「渡口」")
    app.button("撤销", row).click()
    row.get_by_text("已撤销").wait_for()
    page.locator(".vp-upper").wait_for()
    app.shot("要回来的卷")
    app.problems.clear()  # 找不到就是 404


@WIDTHS
def test_a_chapter_whose_changes_were_not_recorded_asks_him_to_retry(start, monkeypatch, width):
    """写完以后的更新没成：右边说清是哪一章，点「重试」只补更新，正文一个字不动。"""
    app = start(width)
    svc, made = app.svc, app.made
    nid, card = made["novel_id"], made["card_id"]
    from novel_platform.storage import chapterstore

    real, bad = fake_app.reply_for, [True]
    monkeypatch.setattr(
        fake_app, "reply_for", lambda role, user: "不是 JSON" if role == "chapter_update" and bad else real(role, user)
    )
    fake_app.builders.write(svc, nid, card)
    chapter = made["chapter_ids"][0]
    body = chapterstore.read_chapter(svc.root, nid, chapter)["body"]
    app.go(f"/n/{nid}/card/{card}")
    title = app.leaf.locator(".ch-leaf__title")
    title.get_by_text("的变化没记上").wait_for()
    assert re.search(r"第 \d+ 章", title.inner_text()) and "没做完" in app.leaf.inner_text()
    app.shot("变化没记上")
    bad.clear()
    app.press("重试")
    app.report("的变化记上了").wait_for()
    now = chapterstore.read_chapter(svc.root, nid, chapter)
    assert (now["update_error"], now["body"]) == ("", body)


@WIDTHS
def test_the_template_and_the_hero_are_shown_before_he_is_asked_about_them(start, width):
    app = start(width)
    page, leaf = app.page, app.leaf
    app.new_book("公路")
    page.locator("[data-card='template:road']").get_by_text("使用", exact=True).click()
    leaf.locator(".ch-kv").get_by_text("末日车队").wait_for()
    page.locator(".wp-page").get_by_text("已选「末日车队」· 还没写进来").first.wait_for()
    assert "已能用到" not in page.locator(".wp-head").inner_text()
    assert page.get_by_text("未选模板").count() == 0 and page.get_by_text("这本书还没有蓝本").count() == 0
    app.shot("选好模板_还没写进来")
    app.button("查看 ›", leaf).click()
    page.locator(".wp-pvbar").get_by_text("末日车队").wait_for()
    settle_until(app, "主角的底牌")
    body = leaf.locator(".ch-leaf__body").inner_text()
    assert "陆小满" in body and "从不吃亏的旧货贩子" in body
    page.locator(".wp-pc").get_by_text("陆小满").first.wait_for()  # 左边也翻开了
    app.shot("底牌_先看主角")


@WIDTHS
def test_an_ability_shows_its_name_beside_how_good_he_is(start, width):
    app = start(width)
    page, made = app.page, app.made
    app.go(f"/n/{made['novel_id']}/world")
    app.chat.locator("[data-kind=ai]").first.wait_for()
    app.svc.chat.tell(made["novel_id"], "done", {"title": "看主角", "answer": "好", "link": f"person:{made['hero']}"})
    app.button("查看 ›", app.chat.locator("[data-kind=done]").filter(has_text="看主角")).click()
    page.locator(".wp-pc").get_by_text("看懂规则：第一条").wait_for()
    app.shot("能力_带着名字")
    app.button("修改", page.locator(".wp-pc")).click()
    page.locator(".wp-pe").get_by_text("看懂规则：第一条").wait_for()
    page.locator(".wp-pe").get_by_role("textbox", name="一句话").first.fill(
        "说话慢半拍的新员工"
    )  # 预置的人物没写这一格
    app.button("保存", page.locator(".wp-pc")).click()  # 原样存回去，名字和现状都不变
    page.locator(".wp-pe").wait_for(state="detached")
    page.locator(".wp-pc").get_by_text("看懂规则：第一条").wait_for()


def test_he_says_what_he_does_not_like_under_each_one_and_hands_in_once(start):
    """平时没有框；点那段字就在下面写，写完收成一句批注；一次交上去，意见一起说给 AI；说完没改，还是要他定。"""
    app = start()
    app.go(f"/n/{app.made['novel_id']}/world")
    name = app.leaf.locator(".ch-it__name").first.inner_text()
    app.button("采纳 1 样", app.leaf).wait_for()
    assert app.leaf.locator("input").count() == 0
    app.leaf.locator(".ch-it__say").first.click()
    box = app.leaf.get_by_label(f"对「{name}」的意见")
    box.fill("太平了，换一个")
    app.shot("意见_正在写")
    box.press("Enter")
    app.leaf.locator(".ch-note", has_text="太平了，换一个").wait_for()
    app.shot("意见_收成批注")
    app.leaf.get_by_role("checkbox").first.click()
    app.button("都不要", app.leaf).wait_for()
    app.leaf.locator(".ch-it__say").first.click()  # 点一下要回来，写过的还在
    app.button("1 样让 AI 改", app.leaf).click()
    said = app.chat.locator("[data-kind=author]").last
    said.get_by_text(f"{name}：太平了，换一个").wait_for()
    app.button("采纳 1 样", app.leaf).wait_for()
