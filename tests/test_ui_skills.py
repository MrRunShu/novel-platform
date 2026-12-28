"""写作 Skill 的页面：设置里装、写、改、删，聊天里打「/」指定，用完写一行小字。真服务加无头浏览器，模型是假的，不联网取 Skill。"""

import json
import threading
import time

import builders
import fake_app
import pytest
import test_ui_app
import ui_kit
from skill_kit import install, main, pack
from test_ui_first_time import settle_until

from novel_platform.storage import chapterstore, entries, kinds, novels

start, teller = test_ui_app.start, test_ui_app.teller  # 两个夹具

LONG = "写到一卷收尾同时又要给下一卷埋下由头的时候该怎么安排的一套办法（修订）"


@pytest.fixture
def app(start):
    made = start(1600)
    made.go("/")
    return made


def open_skills(app):
    app.button("设置", exact=False).last.click()
    dialog = app.page.locator("dialog[open]")
    app.button("Skill", dialog).click()
    dialog.locator(".sk").wait_for()
    return dialog


def choose(app, dialog, *files, label="选择文件") -> None:
    """像在系统窗口里选好一样。files 是 [(名字, 内容)]。"""
    given = [{"name": name, "mimeType": "text/plain", "buffer": data} for name, data in files]
    dialog.get_by_label(label, exact=True).set_input_files(given)


def names(dialog) -> list[str]:
    return dialog.locator(".sk-row b").all_inner_texts()


def said(dialog, text: str) -> None:
    dialog.locator(".sk-said", has_text=text).wait_for()


def write(app, dialog, name: str, when: str, body: str) -> None:
    app.button("自己编写", dialog).click()
    dialog.get_by_label("名称").fill(name)
    dialog.get_by_label("什么时候用").fill(when)
    dialog.get_by_label("内容").fill(body)


def test_from_nothing_to_writing_changing_and_removing_one(app):
    page, dialog = app.page, open_skills(app)
    dialog.get_by_text("Skill 是写好的写作方法").wait_for()
    app.shot("Skill_一个没装")
    assert app.scan() == []

    # 自己写：没填完不能存；Esc 只退一屏，写到一半的还在；取消才不要
    write(app, dialog, "打斗节奏", "写打斗的时候", "")
    save = app.button("保存", dialog)
    assert save.is_disabled()
    page.keyboard.press("Escape")
    app.button("自己编写", dialog).click()
    assert dialog.get_by_label("名称").input_value() == "打斗节奏"
    dialog.get_by_label("内容").fill("# 打斗节奏\n\n## 打的时候\n\n- 一句只写一个动作\n- 紧要处用短句")
    app.shot("Skill_自己编写")
    assert app.scan() == []
    save.click()
    said(dialog, "已添加「打斗节奏」")
    app.shot("Skill_清单_一个")
    assert names(dialog) == ["打斗节奏"] and not dialog.locator(".sk-cats, .sk-in--search").count()

    # 看全文、换分类、新建分类
    dialog.locator(".sk-row__main").click()
    dialog.get_by_role("heading", name="打的时候").wait_for()
    app.shot("Skill_看全文")
    pick = dialog.locator(".sk-pick__btn")
    page.wait_for_function("document.querySelector('.sk-pick__btn').innerText === '未分类'")  # AI 没归出来
    pick.click()
    app.shot("Skill_换分类")
    assert app.scan() == []
    dialog.get_by_role("option", name="玄幻").click()
    page.wait_for_function("document.querySelector('.sk-pick__btn').innerText === '玄幻'")
    pick.click()
    page.keyboard.press("Escape")  # 只收菜单
    assert not dialog.locator(".sk-menu").count() and pick.is_visible()
    pick.click()
    dialog.get_by_label("新建分类").fill("我的文风")
    dialog.get_by_label("新建分类").press("Enter")
    page.wait_for_function("document.querySelector('.sk-pick__btn').innerText === '我的文风'")

    # 修改：存好还在这一页，内容是新的
    app.button("修改", dialog).click()
    dialog.get_by_label("什么时候用").fill("写打斗、追逐的时候")
    app.button("保存", dialog).click()
    said(dialog, "已保存")
    dialog.locator(".sk-when", has_text="写打斗、追逐的时候").wait_for()

    # 停用、删除
    switch = dialog.get_by_role("switch")
    switch.click()
    page.wait_for_function("document.querySelector('.sk-switch').getAttribute('aria-checked') === 'false'")
    assert not app.svc.skills.listing()[0]["on"]
    app.button("删除", dialog).click()
    app.shot("Skill_删除确认")
    page.keyboard.press("Escape")
    assert app.button("修改", dialog).is_visible()
    app.button("删除", dialog).click()
    app.button("删除", dialog).click()
    said(dialog, "已删除「打斗节奏」")
    dialog.get_by_text("Skill 是写好的写作方法").wait_for()
    assert app.svc.skills.listing() == []
    page.keyboard.press("Escape")
    page.wait_for_selector("dialog[open]", state="detached")


def test_a_file_is_read_whole_before_it_is_added_and_replaces_by_name(app):
    dialog = open_skills(app)
    extra = {"听雪/SKILL.md": main(), "听雪/口气.md": "## 爱反问的\n\n你觉得我会信？", "听雪/check.py": "x"}
    choose(app, dialog, ("听雪.zip", pack(extra)))
    dialog.get_by_text("来自「听雪.zip」，还没有添加").wait_for()
    assert "附带的程序不会运行" in dialog.locator(".sk-foot").inner_text()
    assert "check.py" in dialog.locator(".sk-files em").inner_text()
    app.shot("Skill_装之前看全文")
    assert app.scan() == []
    app.button("口气.md", dialog).click()
    dialog.get_by_text("你觉得我会信？").wait_for()
    assert app.svc.skills.listing() == []
    app.button("取消", dialog).click()
    choose(app, dialog, ("听雪.zip", pack(extra)))
    app.button("添加", dialog).click()
    said(dialog, "已添加「听雪」")
    dialog.locator(".sk-row__main").click()
    app.button("口气.md", dialog).click()
    dialog.get_by_text("你觉得我会信？").wait_for()

    # 同名：说清会换掉，按钮也写「替换」。没有 SKILL.md 的单份 .md 也收
    app.button("‹ 全部 Skill", dialog).click()
    app.button("添加", dialog).click()
    choose(app, dialog, ("听雪.md", main(body="换过的内容").encode()))
    dialog.get_by_text("已有同名 Skill，添加后替换原来的。").wait_for()
    app.shot("Skill_同名替换")
    app.button("替换", dialog).click()
    said(dialog, "已替换「听雪」")
    dialog.locator(".sk-row__main").click()
    dialog.get_by_text("换过的内容").wait_for()

    # 没写什么时候用的，补上才能装
    app.button("‹ 全部 Skill", dialog).click()
    app.button("添加", dialog).click()
    choose(app, dialog, ("观火.md", "# 观火\n\n慢慢看。".encode()))
    put = app.button("添加", dialog)
    dialog.locator(".sk-origin b", has_text="观火").wait_for()
    assert put.is_disabled()
    dialog.get_by_label("什么时候用").fill("写火的时候")
    put.click()
    said(dialog, "已添加「观火」")
    assert names(dialog) == ["听雪", "观火"]


def test_several_in_one_are_picked_one_by_one_and_bad_ones_say_why(app):
    dialog = open_skills(app)
    data = pack({"a/SKILL.md": main("听雪"), "b/SKILL.md": main("观火"), "c/SKILL.md": main("太长", body="长" * 20001)})
    choose(app, dialog, ("一包.zip", data))
    dialog.get_by_text("找到 2 个").wait_for()
    assert "20001 字，最多 20000 字" in dialog.locator(".sk-bad").inner_text()
    app.shot("Skill_好几个")
    assert app.scan() == []
    app.button("添加听雪", dialog).click()
    said(dialog, "已添加「听雪」")
    dialog.locator(".sk-row__done").wait_for()
    dialog.locator(".sk-row__main", has_text="观火").click()
    app.button("添加", dialog).click()
    said(dialog, "已添加「观火」")
    assert names(dialog) == ["听雪", "观火"]  # 都装完了，回到清单


def test_what_cannot_be_read_says_why_in_the_same_place(app):
    dialog = open_skills(app)
    with app.page.expect_response("**/api/skills/look"):
        choose(app, dialog, ("读书笔记.zip", pack({"笔记.txt": "x"})))
    alert = dialog.locator(".sk-err")
    alert.get_by_text("里面没有 SKILL.md，也没有别的 .md 文件").wait_for()
    app.shot("Skill_读不了")
    app.button("粘贴链接", dialog).click()
    assert not alert.count()
    read = app.button("读取", dialog)
    assert read.is_disabled()
    dialog.get_by_label("链接").fill("https://127.0.0.1/a.md")
    read.click()
    alert.get_by_text("内网").wait_for()
    app.shot("Skill_链接读不了")
    app.button("取消", dialog).click()
    assert app.button("自己编写", dialog).is_visible() and not alert.count()
    assert sum(p.startswith("HTTP 400") for p in app.problems) == 2
    app.problems.clear()


def test_a_folder_comes_whole(app, tmp_path):
    dialog = open_skills(app)
    folder = tmp_path / "选的文件夹" / "听雪"
    (folder / "refs").mkdir(parents=True)
    (folder / "SKILL.md").write_text(main(), encoding="utf-8")
    (folder / "refs" / "例.md").write_text("例子在这", encoding="utf-8")
    dialog.get_by_label("选文件夹").set_input_files(folder)
    dialog.get_by_text("来自「听雪」").wait_for()
    app.button("refs/例.md", dialog).click()
    dialog.get_by_text("例子在这").wait_for()


@pytest.mark.parametrize("width", sorted(ui_kit.SIZES))
def test_many_have_a_search_and_categories_that_fit(start, width):
    app = start(width)
    kinds = [
        "通用",
        "西幻",
        "玄幻",
        "仙侠",
        "都市异能",
        "末日",
        "无限流",
        "科幻",
        "游戏",
        "历史武侠",
        "给第二本书准备的",
        "",
    ]
    for n, kind in enumerate(kinds):
        made = install(app.svc, LONG if n == 2 else f"写法{n}", when=f"第{n}种场面" + "很长" * (50 if n == 2 else 0))
        app.svc.skills.edit(made["id"], category=kind, body="## 做法\n\n" + "一句只写一个动作。" * 600)
    app.go("/")
    dialog = open_skills(app)
    dialog.get_by_label("搜索").wait_for()
    app.shot("Skill_满九个")
    assert app.scan() == []
    more = dialog.locator(".sk-cat--more")
    more.click()
    app.shot("Skill_更多分类")
    dialog.get_by_role("menuitem", name="未分类").click()
    assert more.inner_text() == "未分类" and names(dialog) == ["写法11"]
    app.button("全部", dialog).click()
    dialog.get_by_label("搜索").fill("第7种")
    assert names(dialog) == ["写法7"]
    dialog.get_by_label("搜索").fill("没有的")
    dialog.get_by_text("没有找到").wait_for()
    dialog.get_by_label("搜索").fill("一卷收尾")
    dialog.locator(".sk-row__main").click()
    dialog.locator(".sk-text h2").wait_for()
    app.shot("Skill_长名字长内容")
    assert app.scan() == []


def test_a_broken_list_says_so_and_can_be_tried_again(app):
    install(app.svc)
    listing = app.svc.skills._root / "清单.json"
    good = listing.read_text(encoding="utf-8")
    listing.write_text("坏的", encoding="utf-8")
    app.button("设置", exact=False).last.click()
    dialog = app.page.locator("dialog[open]")
    app.button("Skill", dialog).click()
    dialog.get_by_text("清单坏了").wait_for()
    app.shot("Skill_清单坏了")
    listing.write_text(good, encoding="utf-8")
    app.button("重试", dialog).click()
    dialog.locator(".sk-row", has_text="听雪").wait_for()
    assert app.problems and all("HTTP 400" in p or "控制台" in p for p in app.problems)
    app.problems.clear()


# ---- 聊天 ----


@pytest.fixture
def talk(start):
    """开着故事卡页，装了三个开着的、一个停用的。sent 是发出去的每一句。"""
    app = start(1600)
    for name, when in (
        ("打斗节奏", "写打斗、追逐这类动作场面时"),
        ("对话带动作", "一段里对话很多，显得干的时候"),
        ("打斗", "写打戏"),
    ):
        install(app.svc, name, when)
    install(app.svc, "古风用词", "写古代背景时", on=False)
    app.sent = []
    app.page.on(
        "request",
        lambda r: r.method == "POST" and "/chat/" in r.url and app.sent.append(json.loads(r.post_data or "{}")),
    )
    app.go(f"/n/{app.made['novel_id']}/lines")
    app.box = app.page.locator("textarea.ch-ta")
    app.menu = app.page.locator(".ch-sk")
    app.lit = app.page.locator(".ch-write__under .ch-skword")
    app.page.locator("[data-kind=ai]").wait_for()  # 对话读出来了、要他定的卡摆好了再动手：不然框会挪位置
    app.leaf.wait_for()
    return app


def test_picking_with_the_keyboard_and_sending_two(talk):
    app, page, box, menu = talk, talk.page, talk.box, talk.menu
    box.click()
    page.keyboard.type("写下一章，/")
    menu.locator(".ch-sk__row").first.wait_for()
    assert menu.locator("b").all_inner_texts() == ["打斗节奏", "对话带动作", "打斗"]  # 停用的不出现
    app.shot("打斜杠_清单")
    page.keyboard.type("打斗")
    assert menu.locator("b").all_inner_texts() == ["打斗", "打斗节奏"]  # 一字不差的排第一
    app.shot("打斜杠_筛")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("ArrowUp")
    assert menu.locator(".ch-sk__row--on b").inner_text() == "打斗节奏"
    page.keyboard.press("Enter")
    assert box.input_value() == "写下一章，/打斗节奏 " and not menu.count() and app.sent == []
    page.keyboard.type("/对")
    page.keyboard.press("Tab")
    page.keyboard.type("慢一点")
    assert box.input_value() == "写下一章，/打斗节奏 /对话带动作 慢一点"
    assert app.lit.all_inner_texts() == ["/打斗节奏", "/对话带动作"]
    app.shot("标亮两个")

    # 停在名字上弹小卡
    page.mouse.move(*ui_kit.center(app.lit.first))
    tip = page.locator(".ch-sktip")
    tip.wait_for()
    assert tip.inner_text().split("\n") == ["/打斗节奏", "写打斗、追逐这类动作场面时"]
    app.shot("标亮_小卡")
    page.mouse.move(5, 5)
    tip.wait_for(state="detached")

    page.keyboard.press("Enter")
    said = page.locator("[data-kind=author]").last
    page.locator("[data-kind=ai] .ui-skills").wait_for()
    ids = {x["name"]: x["id"] for x in app.svc.skills.listing()}
    assert app.sent[-1]["skills"] == [ids["打斗节奏"], ids["对话带动作"]]
    for _ in range(2):  # 刷新以后也是
        assert said.locator(".ch-skword").all_inner_texts() == ["/打斗节奏", "/对话带动作"]
        assert page.locator(".ui-skills").all_inner_texts() == ["用了 Skill：打斗节奏、对话带动作"]
        app.shot("发出去以后")
        page.reload()
        page.locator("[data-kind=ai] .ui-skills").wait_for()


def test_a_name_with_one_letter_gone_is_no_longer_one(talk):
    app, page, box = talk, talk.page, talk.box
    box.click()
    page.keyboard.type("/对")
    app.menu.locator(".ch-sk__row").click()
    assert app.lit.count() == 1
    page.keyboard.press("Control+z")
    assert box.input_value() == "/对"
    page.keyboard.press("Control+y")
    page.keyboard.type("写慢一点")
    for _ in range(5):  # 光标停在名字中间，打字不跳
        page.keyboard.press("ArrowLeft")
    page.keyboard.press("Backspace")
    assert not app.lit.count() and box.input_value() == "/对话带动 写慢一点"
    app.shot("改坏一个字")
    page.keyboard.press("Escape")
    page.keyboard.press("Enter")
    page.locator("[data-kind=ai]").wait_for()
    app.chat.locator(".ch-dots").wait_for(state="detached")
    assert app.sent[-1]["skills"] == [] and not page.locator(".ui-skills, .ch-u .ch-skword").count()


def test_escape_waves_it_away_and_other_slashes_are_left_alone(talk):
    app, page, box = talk, talk.page, talk.box
    box.click()
    page.keyboard.type("/")
    app.menu.wait_for()
    page.keyboard.press("Escape")
    page.keyboard.type("打")
    assert not app.menu.count()
    page.keyboard.press("Enter")
    page.locator("[data-kind=author]", has_text="/打").wait_for()
    page.locator(".ch-send[aria-label=发送]").wait_for()
    page.keyboard.type("/")
    app.menu.wait_for()
    box.fill("")
    page.keyboard.type("https:/")
    assert not app.menu.count()
    page.keyboard.type(" /没有这个")
    assert not app.menu.count()
    page.keyboard.press("Enter")  # 不拦着：照样发得出去
    page.locator("[data-kind=author]", has_text="没有这个").wait_for()
    page.keyboard.type("/打")  # 换了一句，上一句按过 Esc 的不算数
    app.menu.wait_for()
    page.mouse.click(400, 400)
    app.menu.wait_for(state="detached")


def test_choosing_words_with_an_input_method(talk):
    """用浏览器的调试口子装成中文输入法：选字时的回车、上下键不归清单，也不发送；选到一半的字看得见。"""
    app, page, box = talk, talk.page, talk.box
    ime = page.context.new_cdp_session(page)
    box.click()
    page.keyboard.type("/")
    app.menu.wait_for()
    ime.send("Input.imeSetComposition", {"text": "da'dou", "selectionStart": 6, "selectionEnd": 6})
    enter = {"key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 229, "nativeVirtualKeyCode": 229}
    ime.send("Input.dispatchKeyEvent", {"type": "rawKeyDown", **enter})
    assert app.sent == [] and box.input_value() == "/da'dou"
    ime.send("Input.insertText", {"text": "打斗"})
    assert app.menu.locator("b").all_inner_texts() == ["打斗", "打斗节奏"]
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    ime.send("Input.imeSetComposition", {"text": "xie", "selectionStart": 3, "selectionEnd": 3})
    under, clear = page.locator(".ch-write__under"), "rgba(0, 0, 0, 0)"
    color = "(e) => getComputedStyle(e).color"
    assert under.inner_text().rstrip("\u200b") == "/打斗节奏 xie" and box.evaluate(color) != clear  # 选字时框自己画字
    app.shot("输入法选到一半")
    ime.send("Input.insertText", {"text": "写"})
    assert box.input_value() == "/打斗节奏 写" and app.sent == []
    assert under.inner_text().rstrip("\u200b") == "/打斗节奏 写" and box.evaluate(color) == clear


def test_the_lit_layer_lies_exactly_under_the_words(talk):
    """每一行的字和框里的对得上，框滚动时也是。量法：两层在同一个宽度下，内容高、滚到哪都一样。"""
    page, box = talk.page, talk.box
    box.fill("/打斗节奏 " + "这一段写到城门口，人很多，Wait for it 看不清谁在喊。" * 12 + "\n/对话带动作 收尾")
    same = """() => { const t = document.querySelector("textarea.ch-ta"), u = document.querySelector(".ch-write__under");
      const css = (e) => ["fontFamily", "fontSize", "lineHeight", "letterSpacing", "padding", "whiteSpace", "overflowWrap", "wordBreak"].map((k) => getComputedStyle(e)[k]);
      return { wide: t.clientWidth - u.clientWidth, tall: t.scrollHeight - u.scrollHeight, top: t.scrollTop - u.scrollTop, css: JSON.stringify(css(t)) === JSON.stringify(css(u)), scrolled: t.scrollTop }; }"""
    for top in (0, 60, 9999):
        box.evaluate("(e, top) => (e.scrollTop = top)", top)
        page.wait_for_timeout(100)
        found = page.evaluate(same)
        assert found | {"scrolled": 0} == {"wide": 0, "tall": 0, "top": 0, "css": True, "scrolled": 0}
    assert found["scrolled"] > 0
    talk.shot("标亮_滚动")


def test_none_installed_leads_to_the_page_that_adds_one(start):
    app = start(1280)
    app.go(f"/n/{app.made['novel_id']}/lines")
    app.page.locator("textarea.ch-ta").click()
    app.page.keyboard.type("/")
    menu = app.page.locator(".ch-sk")
    menu.get_by_text("还没有 Skill").wait_for()
    app.shot("打斜杠_一个没装")
    app.button("去添加 ›", menu).click()
    dialog = app.page.locator("dialog[open]")
    dialog.get_by_text("Skill 是写好的写作方法").wait_for()
    write(app, dialog, "听雪", "写雪的时候", "慢")
    app.button("保存", dialog).click()
    said(dialog, "已添加「听雪」")
    app.button("关闭", dialog).click()
    app.page.locator("textarea.ch-ta").fill("")
    app.page.locator("textarea.ch-ta").press("/")
    menu.locator("b", has_text="听雪").wait_for()
    app.svc.skills.turn(app.svc.skills.listing()[0]["id"], False)
    app.page.locator("textarea.ch-ta").fill("")
    app.page.locator("textarea.ch-ta").press("/")
    menu.get_by_text("没有启用的 Skill").wait_for()


def test_one_turned_off_elsewhere_is_told_and_the_words_come_back(talk):
    app, page, box = talk, talk.page, talk.box
    box.click()
    page.keyboard.type("/对")
    page.keyboard.press("Enter")
    app.svc.skills.turn(next(x["id"] for x in app.svc.skills.listing() if x["name"] == "对话带动作"), False)
    page.keyboard.press("Enter")
    page.locator(".ch-in .ch-fail").get_by_text("停用着，用不了").wait_for()
    assert box.input_value() == "/对话带动作"
    app.lit.wait_for(state="detached")
    app.button("去设置 ›").click()
    page.locator("dialog[open] .sk-row", has_text="对话带动作").wait_for()
    app.problems.clear()


def test_the_card_the_chapter_and_the_answer_all_say_what_was_used(start, monkeypatch):
    """从指定到用完：阶段卡底部、回话下面、写章过程旁边都有一行小字。"""
    app = start(1600)
    page = app.page
    install(app.svc, "打斗节奏", "写打斗时")
    nid = builders.book(app.svc.root, "送货")
    card = builders.card(app.svc.root, nid, body="# 会说话的箱子\n\n## 核心\n阿吉接了送货的活")
    app.go(f"/n/{nid}/card/{card}")
    page.locator(".ch-ta").wait_for()
    app.say("/打斗节奏 定阶段卡")
    stage = app.idea("stage_card")
    stage.locator(".ui-skills").wait_for()
    assert stage.locator(".ui-skills").inner_text() == "用了 Skill：打斗节奏"
    app.shot("阶段卡_用了")
    app.press("确定")
    app.say("/打斗节奏 定下一章")
    ideas = app.idea("chapter_ideas")
    ideas.locator(".ui-skills").wait_for()
    app.shot("这一章_用了")
    old = ideas.locator("[data-idea='1'] textarea").element_handle()
    app.button("换一批", ideas).click()  # 在同一张卡上重来，还照着它
    page.wait_for_function("(e) => !e.isConnected || e.value.startsWith('第2批')", arg=old)
    assert ideas.locator(".ui-skills").inner_text() == "用了 Skill：打斗节奏"
    ideas.locator("[data-idea='1'] .ch-ck").click()
    app.start_writing()
    app.report("写好了第 1 章").wait_for()
    process = page.locator(".cp-process__row")
    process.wait_for()
    assert process.locator(".ui-skills").inner_text() == "用了 Skill：打斗节奏"  # 从卡上点的也有：已经归这本书了
    [chapter] = chapterstore.read_card_chapters(app.svc.root, nid, card)
    again = ("write_chapter", {"chapter": f"chapter:{chapter['id']}"})
    monkeypatch.setattr(fake_app, "_asked_for", lambda text, messages: again)
    app.say("/打斗节奏 重写第 1 章")
    process.locator(".ui-skills").wait_for()
    page.locator(".cp-tag--ai").wait_for(state="detached")
    assert process.locator(".ui-skills").inner_text() == "用了 Skill：打斗节奏"
    process.scroll_into_view_if_needed()
    app.shot("写章过程_用了")


def test_what_the_ai_took_by_itself_is_told_under_its_answer(talk, monkeypatch):
    real = fake_app._asked_for
    monkeypatch.setattr(
        fake_app, "_asked_for", lambda text, m: ("read_skill", {"name": "打斗"}) if "看看" in text else real(text, m)
    )
    talk.say("看看怎么写")
    line = talk.page.locator("[data-kind=ai] .ui-skills")
    line.wait_for()
    assert line.inner_text() == "用了 Skill：打斗"


def test_right_after_a_word_and_what_an_input_method_types(talk):
    app, page, box, menu = talk, talk.page, talk.box, talk.menu
    box.click()
    page.keyboard.type("这章用/")
    menu.wait_for()
    app.shot("汉字后面打斜杠")
    page.keyboard.type("打斗")
    page.keyboard.press("Enter")
    assert box.input_value() == "这章用/打斗 " and app.lit.all_inner_texts() == ["/打斗"]
    for typed in ("／对", "、对"):
        box.fill("")
        page.keyboard.insert_text(typed)
        menu.locator("b", has_text="对话带动作").wait_for()
        page.keyboard.press("Tab")
        assert box.input_value() == "/对话带动作 "
    for typed in ("他/她", "2026/12/27", "刀、枪"):
        box.fill("")
        page.keyboard.type(typed)
        assert not menu.count(), typed


def test_a_name_just_picked_is_settled_even_when_a_longer_one_begins_with_it(talk):
    app, page, box = talk, talk.page, talk.box
    install(app.svc, "打斗 慢镜头", "写慢动作")
    box.click()
    page.keyboard.type("/")
    app.menu.locator("b", has_text="打斗 慢镜头").wait_for()
    page.keyboard.type("打斗")
    page.keyboard.press("Enter")
    assert box.input_value() == "/打斗 " and not app.menu.count()
    page.keyboard.press("Enter")
    page.locator("[data-kind=author]", has_text="/打斗").wait_for()
    assert len(app.sent[-1]["skills"]) == 1


def test_why_it_was_not_sent_goes_away_once_the_words_change(talk):
    app, page, box = talk, talk.page, talk.box
    for n in range(5):
        install(app.svc, f"第{n}个")
    box.click()
    page.keyboard.type("/第")
    app.menu.locator("b", has_text="第4个").wait_for()
    box.fill("/打斗 " + " ".join(f"/第{n}个" for n in range(5)))
    page.keyboard.press("Enter")
    fail = page.locator(".ch-in .ch-fail")
    fail.get_by_text("最多指定 5 个").wait_for()
    page.keyboard.press("Backspace")
    fail.wait_for(state="detached")
    app.problems.clear()


# ---- 推荐、和从头点一遍挑出来的 ----


def test_recommended_ones_are_added_one_after_another(app):
    dialog = open_skills(app)
    rows = dialog.locator(".sk-row")
    rows.first.wait_for()
    assert rows.count() >= 14 and dialog.locator(".sk-cat").first.inner_text() == "全部"
    app.shot("Skill_推荐")
    assert app.scan() == []
    app.button("游戏", dialog).click()
    app.shot("Skill_推荐_一类")
    dialog.locator(".sk-row__main", has_text="全民领主当英雄").click()
    dialog.get_by_text("来自推荐，还没有添加").wait_for()
    dialog.get_by_text("自己整理", exact=True).wait_for()
    assert not dialog.get_by_text("查看原文").count()
    app.button("‹ Skill", dialog).click()
    app.button("全部", dialog).click()
    dialog.locator(".sk-row__main", has_text="去AI味").click()
    dialog.get_by_text("作者 tance-mang，MIT 许可").wait_for()
    app.shot("Skill_推荐_看全文")
    assert app.scan() == []
    app.button("添加", dialog).click()
    said(dialog, "已添加「去AI味」")
    app.button("添加对白", dialog).click()  # 留在这一页接着挑
    said(dialog, "已添加「对白」")
    assert dialog.locator(".sk-row__done").count() == 2
    app.shot("Skill_推荐_已添加")
    dialog.locator(".sk-row__main", has_text="对白").click()
    dialog.get_by_text("来自推荐，已添加").wait_for()
    app.button("返回", dialog).click()
    app.button("‹ 全部 Skill", dialog).click()
    assert names(dialog) == ["去AI味", "对白"]


def test_a_head_written_loosely_is_filled_in_and_the_name_can_be_changed(app):
    dialog = open_skills(app)
    text = "---\nname: 听雪\ndescription: 用在这些时候: 写打斗, 写追逐\n---\n慢慢写"
    choose(app, dialog, ("a.md", text.encode()))
    dialog.get_by_text("写得不标准").wait_for()
    assert dialog.get_by_label("什么时候用").input_value() == "用在这些时候: 写打斗, 写追逐"
    dialog.get_by_label("名称").fill("听雨")
    app.shot("Skill_开头不标准")
    app.button("添加", dialog).click()
    said(dialog, "已添加「听雨」")


def test_two_switches_one_right_after_the_other_both_count(app, monkeypatch):
    for name in ("听雪", "观火"):
        install(app.svc, name)
    real = app.svc.skills.turn
    monkeypatch.setattr(app.svc.skills, "turn", lambda *a: (time.sleep(0.6), real(*a))[1])
    dialog = open_skills(app)
    first, second = dialog.get_by_role("switch", name="听雪"), dialog.get_by_role("switch", name="观火")
    first.click()
    second.click()
    dialog.locator(".sk-switch[aria-checked=false]").nth(1).wait_for()
    assert not any(x["on"] for x in app.svc.skills.listing())


def test_making_a_category_that_is_there_already_just_closes_the_menu(app):
    install(app.svc)
    page, dialog = app.page, open_skills(app)
    dialog.locator(".sk-row__main").click()
    dialog.locator(".sk-pick__btn").click()
    dialog.get_by_label("新建分类").fill("未分类")
    page.keyboard.press("Enter")
    page.wait_for_timeout(200)
    assert not dialog.locator(".sk-menu").count()
    dialog.locator(".sk-pick__btn").click()
    dialog.get_by_label("新建分类").fill("全部")
    page.keyboard.press("Enter")
    dialog.locator(".sk-err").get_by_text("不能当分类的名字").wait_for()
    app.problems.clear()


# ---- 清单上直接改分类、AI 归类、每一列对齐 ----

LEFTS = """(selector) => [...new Set([...document.querySelectorAll(selector)].map((e) => {
  const range = document.createRange();
  range.selectNodeContents(e);
  return Math.round(range.getBoundingClientRect().left);
}))]"""


def chip(dialog, name: str):
    return dialog.locator(".sk-row", has_text=name).locator(".sk-pick__btn")


SHOWS = """([name, category]) => [...document.querySelectorAll(".sk-row")]
  .some((r) => r.innerText.includes(name) && r.querySelector(".sk-pick__btn")?.innerText === category)"""


def shows(page, name: str, category: str) -> None:
    page.wait_for_function(SHOWS, arg=[name, category])


def test_what_was_added_without_a_category_is_sorted_and_the_page_follows(app):
    dialog = open_skills(app)
    write(app, dialog, "御剑", "写仙侠里的打斗", "一剑一句")
    app.button("保存", dialog).click()
    shows(app.page, "御剑", "仙侠")
    app.shot("Skill_AI归好类")
    # 一包好几个的：装过的那一行也写着归到了哪，能改
    app.button("添加", dialog).click()
    data = pack({"a/SKILL.md": main("听雪", "写诗词的时候"), "b/SKILL.md": main("观火")})
    choose(app, dialog, ("一包.zip", data))
    app.button("添加听雪", dialog).click()
    shows(app.page, "听雪", "诗词")
    app.shot("Skill_好几个_装了一个")
    assert app.scan() == []
    chip(dialog, "听雪").click()
    dialog.get_by_role("option", name="玄幻").click()
    shows(app.page, "听雪", "玄幻")
    assert {x["name"]: x["category"] for x in app.svc.skills.listing()} == {"御剑": "仙侠", "听雪": "玄幻"}


def test_while_it_is_being_sorted_he_can_pick_himself(app, monkeypatch):
    gate = threading.Event()
    real = fake_app.reply_for
    monkeypatch.setattr(
        fake_app, "reply_for", lambda role, user: (role != "skill_category" or gate.wait(20)) and real(role, user)
    )
    dialog = open_skills(app)
    write(app, dialog, "御剑", "写仙侠里的打斗", "一剑一句")
    app.button("保存", dialog).click()
    shows(app.page, "御剑", "归类中…")
    app.shot("Skill_归类中")
    chip(dialog, "御剑").click()
    dialog.get_by_role("option", name="玄幻").click()
    shows(app.page, "御剑", "玄幻")
    gate.set()
    app.page.wait_for_timeout(1500)
    assert app.svc.skills.listing()[0]["category"] == "玄幻" and chip(dialog, "御剑").inner_text() == "玄幻"


def in_window(page) -> bool:
    """菜单整个露在窗口里，最上面那层就是它。"""
    return page.evaluate("""() => {
      const menu = document.querySelector(".sk-menu--pick");
      const r = menu.getBoundingClientRect();
      const corners = [[r.left + 6, r.top + 20], [r.right - 6, r.top + 20], [r.left + 6, r.bottom - 20], [r.right - 6, r.bottom - 20]];
      return r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth && r.height > 150
        && corners.every(([x, y]) => menu.contains(document.elementFromPoint(x, y)));
    }""")


def test_the_category_is_changed_right_on_the_row(app):
    for n in range(12):
        made = install(app.svc, f"写法{n}")
        app.svc.skills.edit(made["id"], category="玄幻" if n == 3 else "给第二本书准备的" if n == 4 else "")
    page, dialog = app.page, open_skills(app)
    shows(page, "写法0", "未分类")
    app.shot("Skill_清单_行上改分类")
    assert app.scan() == []
    last = chip(dialog, "写法11")
    last.hover()
    assert "点击更换分类" in last.get_attribute("title")
    for size in ({"width": 1600, "height": 1000}, {"width": 820, "height": 520}):
        page.set_viewport_size(size)
        for name in ("写法0", "写法5", "写法11"):
            chip(dialog, name).scroll_into_view_if_needed()
            chip(dialog, name).click()
            assert in_window(page), (size, name)
            app.shot(f"Skill_行上的菜单_{size['width']}_{name}")
            page.keyboard.press("Escape")
            assert not dialog.locator(".sk-menu").count()
    page.set_viewport_size({"width": 1600, "height": 1000})
    assert dialog.locator(".sk-title").count() == 0  # 没有连带点开那一行

    # 键盘：回车打开、上下挑、回车定，焦点还在这一行上
    last.focus()
    page.keyboard.press("Enter")
    page.keyboard.press("ArrowUp")
    page.keyboard.press("Enter")
    page.wait_for_function("document.activeElement.classList.contains('sk-pick__btn')")
    assert app.svc.skills.listing()[11]["category"] == "给第二本书准备的"

    # 正看着这一类：换走一个说一声去了哪；空了就回到全部
    app.button("玄幻", dialog).click()
    assert names(dialog) == ["写法3"]
    shows(page, "写法3", "玄幻")
    chip(dialog, "写法3").click()
    dialog.get_by_label("新建分类").fill("我的文风")
    page.keyboard.press("Enter")
    said(dialog, "「写法3」已移到「我的文风」")
    app.shot("Skill_换走以后")
    assert len(names(dialog)) == 12
    shows(page, "写法3", "我的文风")

    # 没存成：说清原因，还是原来那一类
    chip(dialog, "写法5").click()
    dialog.get_by_label("新建分类").fill("全部")
    page.keyboard.press("Enter")
    dialog.locator(".sk-err").get_by_text("不能当分类的名字").wait_for()
    shows(page, "写法5", "未分类")
    app.problems.clear()


@pytest.mark.parametrize("width", sorted(ui_kit.SIZES))
def test_every_column_lines_up(start, width):
    app = start(width)
    app.go("/")
    page, dialog = app.page, open_skills(app)
    app.button("添加对白", dialog).click()
    said(dialog, "已添加「对白」")
    dialog.locator(".sk-row__done").wait_for()
    app.shot("Skill_推荐_对齐")
    assert len(page.evaluate(LEFTS, ".sk-row small")) == 1
    assert len(page.evaluate(LEFTS, ".sk-row__act > *")) == 1
    assert not dialog.locator(".sk-row .sk-pick__btn").count()  # 推荐的只是字，不能点
    long = "(e, i) => i % 3 || (e.textContent = '一个特别特别长的分类名字')"
    page.evaluate(f"document.querySelectorAll('.sk-row small').forEach({long})")
    assert len(page.evaluate(LEFTS, ".sk-row small")) == 1
    assert page.evaluate("[...document.querySelectorAll('.sk-row small')].every((e) => e.offsetWidth <= 110)")
    data = pack({"a/SKILL.md": main("听雪"), "b/SKILL.md": main("观火"), "c/SKILL.md": main("没写", when="")})
    choose(app, dialog, ("一包.zip", data))
    app.button("添加听雪", dialog).click()
    dialog.locator(".sk-row__done").wait_for()
    app.shot("Skill_好几个_对齐")
    assert len(page.evaluate(LEFTS, ".sk-row__act > *")) == 1
    app.button("‹ 全部 Skill", dialog).click()
    shows(page, "听雪", "未分类")
    chips = dialog.locator(".sk-row .sk-pick__btn")
    assert len({round(x.bounding_box()["x"]) for x in chips.all()}) == 1


# ---- 开书 ----


def test_the_cards_of_a_new_book_say_which_were_used(start):
    app = start(1600)
    install(app.svc, "打斗节奏", "写打斗的时候")
    app.new_book("捡破烂的")
    app.page.get_by_text("使用", exact=True).first.click()
    settle_until(app, "想在哪一处和别人不一样")
    assert not app.leaf.locator(".ui-skills").count()
    app.say("/打斗节奏 主角专捡别人不要的")
    settle_until(app, "整套世界观这样定")
    used = app.leaf.locator(".ui-skills")
    assert used.inner_text() == "用了 Skill：打斗节奏"
    app.shot("开书_世界_用了")
    assert app.scan() == []
    app.page.reload()
    used.wait_for()
    assert used.inner_text() == "用了 Skill：打斗节奏"
    settle_until(app, "主角这样写")
    assert used.inner_text() == "用了 Skill：打斗节奏"  # 指定过一次，写主角时也带着
    done = app.report("世界观和主角都定好了")
    app.settle(done)
    assert done.locator(".ui-skills").inner_text() == "用了 Skill：打斗节奏"
    app.shot("开书_交代_用了")


# ---- 历史按时间排 ----


def test_history_goes_by_time_and_he_can_move_one(start):
    app = start(1600)
    nid = builders.book(app.svc.root, "送货")
    with novels.session(app.svc.root, nid) as s:
        for name, when in (
            ("井枯了", "十年前"),
            ("王死了", "三年前的冬天"),
            ("开国", "天元元年"),
            ("众神", "很久以前"),
        ):
            entries.create(s, kinds.HISTORY, name, intro=f"{name}的那一回", happened=when, rules=["一条规则"])
    app.go(f"/n/{nid}/world")
    page = app.page
    app.button("历史", exact=False).first.click()
    cards = page.locator(".wp-era .wp-cname")
    page.locator(".wp-moves").first.wait_for()
    assert cards.all_inner_texts() == ["众神", "井枯了", "王死了", "开国"]
    assert not app.button("按时间排好").count()
    app.shot("历史_顺的")
    assert app.scan() == []

    def order(*wanted):
        page.wait_for_function(
            "(w) => [...document.querySelectorAll('.wp-era .wp-cname')].map((e) => e.innerText).join() === w",
            arg=",".join(wanted),
        )

    assert app.button("把「众神」往前挪").is_disabled() and app.button("把「开国」往后挪").is_disabled()
    app.button("把「王死了」往前挪").focus()
    page.keyboard.press("Enter")
    order("众神", "王死了", "井枯了", "开国")
    page.wait_for_function("document.activeElement.getAttribute('aria-label') === '把「王死了」往前挪'")
    page.keyboard.press("Enter")
    order("王死了", "众神", "井枯了", "开国")
    app.button("按时间排好").click()
    order("众神", "井枯了", "王死了", "开国")
    app.button("按时间排好").wait_for(state="detached")
    app.button("把「王死了」往前挪").click()
    order("众神", "王死了", "井枯了", "开国")
    app.button("按时间排好").wait_for()
    app.shot("历史_挪过")
    assert app.scan() == []


def test_what_this_book_is_using_is_shown_and_can_be_taken_off(app):
    nid = builders.book(app.svc.root, "送货")
    app.go("/")
    install(app.svc, "没用过的")
    app.page.reload()
    assert not open_skills(app).locator(".sk-using").count()  # 没开着书，不摆
    for name, use, by in (("末世求生", "全程", "auto"), ("节奏与爽点", "想剧情", "author"), ("去AI味", "改文字", "ai")):
        app.svc.book_skills.load(nid, install(app.svc, name, use=use)["id"], by)
    app.go(f"/n/{nid}/world")
    app.page.reload()
    dialog = open_skills(app)
    using = dialog.locator(".sk-using__one")
    using.first.wait_for()
    assert [x.split("\n") for x in using.all_inner_texts()] == [
        ["末世求生", "全程"],
        ["节奏与爽点", "想剧情"],
        ["去AI味", "改文字"],
    ]
    assert app.scan() == []
    app.shot("这本书在用")
    app.button("不再用「节奏与爽点」", dialog).click()
    using.filter(has_text="节奏与爽点").wait_for(state="detached")
    assert [x["name"] for x in app.svc.book_skills.listing(nid)] == ["末世求生", "去AI味"]
    dialog.get_by_role("switch", name="末世求生").click()
    using.filter(has_text="停用了").wait_for()

    # 看一个的时候能改它用在哪
    dialog.locator(".sk-row__main", has_text="去AI味").click()
    dialog.get_by_role("radio", name="全程").click()
    dialog.get_by_role("radio", name="全程", checked=True).wait_for()
    assert app.svc.skills.named("去AI味")["use"] == "全程"
    assert app.scan() == []
    app.shot("用在哪")
