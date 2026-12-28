"""左边改过的几处：顶框右段、清单、回执、卡和输入框上的小标记。用聊天栏的演示页（tests/ui_gallery_chatpanel），假数据。

接着真后台的在 test_ui_edits_app.py。设了 UI_GALLERY_SHOTS=<文件夹> 就存截图。
"""

import re

import pytest
import ui_kit
from test_ui_chatpanel import calls

sync_api = pytest.importorskip("playwright.sync_api")

expect = sync_api.expect
show = ui_kit.show_cases("/tests/ui_gallery_chatpanel/")


def crowded(g) -> list[dict]:
    """量一遍切字、出框、重叠。清单和回执浮在聊天上，本来就盖着，量的时候先不画。"""
    style = g.page.add_style_tag(content=".ui-edits, .ui-rcpt { display: none !important }")
    found = g.scan()
    style.evaluate("(e) => e.remove()")
    return found


def act(g, name: str, code: str) -> None:
    """s 是演示页上这一格的数据。"""
    g.page.evaluate(f"(name) => {{ const s = __cases[name]; {code} }}", name)


def segment(area):
    return area.locator(".ui-eds__seg")


def three(area) -> list[int]:
    """顶框、卡、输入框上写的数；没有那一处就是 0。"""
    found = []
    for where in (".ui-eds__cap", ".ch-leaf .ui-mark", ".ch-in .ui-mark"):
        text = area.locator(where).inner_text() if area.locator(where).count() else ""
        found.append(int(m[1]) if (m := re.search(r"(\d+) 处", text)) else 0)
    return found


def open_list(area):
    segment(area).locator(".ui-eds__go").click()
    box = area.locator(".ui-edits")
    expect(box).to_be_visible()
    return box


def test_three_places_always_say_the_same_number(show):
    g, area = show("edits")
    assert three(area) == [4, 4, 4]
    for n, kind in enumerate(("add", "edit", "del"), 1):
        act(g, "edits", f"s.edit(__editOf({20 + n}, {{ kind: '{kind}' }}))")
        assert three(area) == [4 + n] * 3
    act(g, "edits", "s.edit(__editOf(30, { kind: 'edit', direct: true, read: true, text: '改了一个错字' }))")
    assert three(area) == [7, 7, 7]  # 直接改好的不算进去
    expect(area.locator(".ui-rcpt--on")).to_contain_text("改了一个错字")  # 照样探出一行
    act(g, "edits", "s.readAll()")
    assert area.locator(".ch-in .ui-mark").count() == 0
    expect(area.locator(".ch-leaf .ui-mark")).to_have_text("已带上 7 处")
    assert "已读" in segment(area).inner_text()


def test_only_direct_edits_never_reach_the_ai(show):
    g, area = show("start")
    expect(segment(area)).to_be_disabled()
    assert "暂无" in segment(area).inner_text()
    act(g, "start", "s.edits = __editsOf(3, { direct: 3 })")
    expect(segment(area).locator(".ui-eds__cap")).to_have_text("改动3 处")
    assert area.locator(".ui-mark").count() == 0
    box = open_list(area)
    expect(box.locator("h5")).to_have_text(["直接改好 · 3 处"])
    segment(area).locator("[data-dot=e1]").hover()
    box.locator(".ui-pill--away").first.click()
    expect(box.locator(".ui-place")).to_have_count(2)  # 不提醒「AI 已按这一处写过」


def test_receipt_shows_new_edits_only_and_joins_quick_ones(show):
    g, area = show("edits")
    receipt = area.locator(".ui-rcpt")
    assert area.locator(".ui-rcpt--on, .ui-dot--drop, .ui-dot--hollow").count() == 0  # 打开时已有的不算新改的
    act(g, "edits", "s.edit(__editOf(21, { kind: 'add', text: '主角怕水' }))")
    expect(area.locator(".ui-rcpt--on")).to_have_text("新增「主角怕水」")
    assert area.locator(".ui-eds .ui-dot--drop").count() == 1
    act(g, "edits", "s.edit(__editOf(22, { kind: 'add' }))")
    act(g, "edits", "s.edit(__editOf(23, { kind: 'add', text: '主角怕火' }))")
    expect(receipt).to_have_text("新增 3 处「主角怕火」")
    ui_kit.settle(g.page)
    g.shot("回执", area.locator(".ch"))
    act(g, "edits", "s.edit(__editOf(24, { kind: 'del' }))")
    expect(receipt).to_contain_text("改动 4 处")
    assert area.locator(".ui-eds .ui-dot--hollow").count() == 1
    expect(area.locator(".ui-rcpt--on")).to_have_count(0, timeout=4000)
    # 同一处又改了一次：还是一处，再说一声
    act(
        g,
        "edits",
        "s.edits = { ...s.edits, items: [{ ...s.edits.items[0], text: '又改了', changes: ['a', 'b'] }, ...s.edits.items.slice(1)] }",
    )
    expect(area.locator(".ui-rcpt--on")).to_contain_text("又改了")
    receipt.locator("button").click()
    expect(area.locator(".ui-place--hit")).to_contain_text("又改了")


def test_list_floats_and_closes_every_way(show):
    g, area = show("edits")
    log = area.locator(".ch-box")
    before = log.bounding_box()
    box = open_list(area)
    ui_kit.settle(g.page)
    g.shot("清单", area.locator(".ch"))
    assert log.bounding_box() == before and "收起" in segment(area).inner_text()
    assert ui_kit.inside(box.bounding_box(), area.locator(".ch").bounding_box())
    assert [x for x in g.scan() if x["kind"] != "文字重叠"] == []  # 清单浮在聊天上，本来就盖着
    segment(area).locator(".ui-eds__go").click()
    expect(box).to_have_count(0)
    open_list(area)
    g.page.keyboard.press("Escape")
    expect(box).to_have_count(0)
    open_list(area)
    area.locator(".ch-in").click(position={"x": 60, "y": 8})
    expect(box).to_have_count(0)
    # 键盘：空格打开，往下就进清单，Esc 收起后停在原来的按钮上
    segment(area).focus()
    g.page.keyboard.press("Space")
    g.page.keyboard.press("Tab")
    assert g.page.evaluate("!!document.activeElement.closest('.ui-edits')")
    g.page.keyboard.press("Escape")
    expect(segment(area)).to_be_focused()
    area.locator(".ch-in .ui-mark").focus()
    g.page.keyboard.press("Enter")
    expect(box).to_be_focused()


def test_hovering_a_dot_tells_what_it_was(show):
    g, area = show("edits")
    segment(area).locator("[data-dot=e6]").hover()
    tip = area.locator(".ui-eds__tip")
    expect(tip).to_contain_text("新增 · AI 未读")
    expect(tip).to_contain_text("不要一开始就给主角靠山")
    segment(area).locator("[data-dot=e3]").hover()
    expect(tip).to_contain_text("直接改好")
    ui_kit.settle(g.page)
    assert ui_kit.inside(tip.bounding_box(), area.locator(".ch").bounding_box())
    segment(area).locator("[data-dot=e3]").click()
    expect(area.locator(".ui-place--hit")).to_have_attribute("data-edit", "e3")


def test_list_goes_there_and_takes_back(show):
    g, area = show("edits")
    box = open_list(area)
    row = lambda n: box.locator(f"[data-edit=e{n}]")
    expect(box.locator("h5")).to_have_text(["AI 未读 · 4 处", "AI 已读 · 2 处", "直接改好 · 1 处"])
    expect(row(7)).to_contain_text("删除的 AI 内容 · 人物 · 阿满")
    row(6).get_by_role("button", name="定位").click()
    assert calls(g, "look") == ["entry:x6"] and box.is_visible()
    assert [row(n).locator(".ui-pill--away").inner_text() for n in (6, 7, 5)] == ["删除", "恢复", "撤销"]
    expect(row(5)).to_contain_text("原来：渡口的规矩：天黑以后不开船")
    row(7).get_by_role("button", name="恢复").click()
    expect(row(7)).to_have_count(0)
    assert three(area) == [3, 3, 3]
    # AI 读过的先提醒，取消就不动
    row(1).locator(".ui-pill--away").click()
    expect(row(1)).to_contain_text("AI 已按这一处写过，写好的内容不会自动改。")
    row(1).get_by_role("button", name="取消").click()
    assert row(1).locator(".ui-place__ask").count() == 0
    row(1).locator(".ui-pill--away").click()
    row(1).get_by_role("button", name=re.compile("仍要")).click()
    expect(row(1)).to_have_count(0)
    assert calls(g, "undo-edit") == ["e7", "e1"]
    # 没撤成：原因写在那一处下面，东西还在
    act(g, "edits", "s.edits.items[0].text = '会失败的一处'")
    row(6).locator(".ui-pill--away").click()
    expect(row(6).get_by_role("alert")).to_contain_text("没有保存成功")
    act(g, "edits", "s.edits = __editsOf(0)")
    expect(box).to_contain_text("改动已全部撤销")
    expect(box).to_have_count(0)


def test_reading_shows_until_read(show):
    g, area = show("edits")
    act(g, "edits", "s.reply = {}")
    expect(segment(area).locator(".ui-eds__cap")).to_have_text("AI正在读4 处")
    assert area.locator(".ui-eds .ui-dot--sending").count() == 4
    act(g, "edits", "s.edit(__editOf(21))")  # 发出去以后才改的：这一次读不到
    expect(segment(area)).to_contain_text("未读")
    assert area.locator(".ui-eds .ui-dot--sending").count() == 4
    act(g, "edits", "s.reply = null")  # 没回成
    assert three(area) == [5, 5, 5] and area.locator(".ui-dot--sending").count() == 0


@pytest.mark.parametrize("name", ["edits", "editsnarrow"])
def test_the_box_never_grows(show, name):
    g, area = show(name)
    box, seg = area.locator(".ui-next"), area.locator(".ui-eds")
    sizes = set()
    for n in (0, 1, 5, 85, 1220):
        act(g, name, f"s.edits = __editsOf({n})")
        g.page.wait_for_timeout(300)
        a, b = box.bounding_box(), seg.bounding_box()
        sizes.add((round(a["width"]), round(a["height"]), round(b["width"]), round(b["height"])))
        assert crowded(g) == [], n
        g.shot(f"{name}_{n}处", area.locator(".ch"))
        if not n:
            continue
        act(g, name, "s.reply = {}")
        assert seg.locator(".ui-eds__cap").evaluate("(e) => e.scrollWidth <= e.clientWidth"), (n, "正在读")
        act(g, name, "s.reply = null")
        for part in (".ui-eds__cap", ".ui-eds__row"):
            assert seg.locator(part).evaluate("(e) => e.scrollWidth <= e.clientWidth"), (n, part)
        opened = open_list(area)
        assert ui_kit.inside(opened.bounding_box(), area.locator(".ch").bounding_box())
        segment(area).locator(".ui-eds__go").click()
    expect(segment(area)).to_contain_text("999+ 处")
    box = open_list(area)
    expect(box.locator(".ui-edits__head")).to_contain_text("共 1220 处，列出最近 200 处")
    assert box.locator(".ui-place").count() == 40
    box.get_by_role("button", name="再显示 40 处").click()
    assert box.locator(".ui-place").count() == 80
    segment(area).locator(".ui-eds__go").click()
    act(
        g, name, "s.edits = __editsOf(0); s.edit(__editOf(1, { kind: 'add', text: '每逢大潮要对三遍账，'.repeat(80) }))"
    )
    g.page.wait_for_timeout(400)
    a, b = area.locator(".ui-next").bounding_box(), seg.bounding_box()
    sizes.add((round(a["width"]), round(a["height"]), round(b["width"]), round(b["height"])))
    assert ui_kit.inside(area.locator(".ui-rcpt").bounding_box(), area.locator(".ch").bounding_box())
    assert open_list(area).bounding_box()["height"] < 400 * a["height"] / 46
    assert len(sizes) == 1, sizes


@pytest.mark.parametrize("name", ["edits", "editsnarrow"])
def test_every_kind_of_next_step_fits_beside_the_edits(show, name):
    g, area = show(name)
    for state, button in (("todo", "去做"), ("see", "去看"), ("here", "在下面"), ("running", "停"), ("idle", "")):
        act(
            g,
            name,
            f"s.step = {{ state: '{state}', small: '下一步', text: '定第 20 章写什么：他拿着旧账去对质', tip: '', button: '{button}' }}",
        )
        g.page.wait_for_timeout(50)
        assert crowded(g) == [], state
        assert area.locator(".ui-next__main b").bounding_box()["width"] > 50
        g.shot(f"{name}_{state}", area.locator(".ui-next"))
        if state == "running":
            area.locator(".ui-next").get_by_role("button", name="停", exact=True).click()
            assert "stop-job" in g.log()


def test_reduced_motion_plays_nothing(show):
    g, area = show("edits")
    g.page.emulate_media(reduced_motion="reduce")
    act(g, "edits", "s.edit(__editOf(21), __editOf(22))")
    act(g, "edits", "s.reply = {}")
    g.page.wait_for_timeout(60)
    assert area.locator(".ui-next").evaluate("(e) => e.getAnimations({ subtree: true }).length") == 0
    open_list(area).locator("[data-edit=e22] .ui-pill--away").click()
    expect(area.locator("[data-dot=e22]")).to_have_count(0)
    assert area.locator(".ui-dot--leaving").count() == 0


def test_a_note_line_is_not_his_words_and_can_be_rewound(show):
    g, area = show("notice")
    row = area.locator("[data-kind=notice]")
    expect(row).to_contain_text("你加了 2 条要求")
    assert row.locator(".ch-u").count() == 0
    row.hover()
    row.get_by_label("更多操作").click()
    row.get_by_role("button", name="退回到这里").click()
    g.page.get_by_role("dialog").or_(g.page.get_by_role("alertdialog")).get_by_role(
        "button", name="退回", exact=True
    ).click()
    expect(row).to_have_count(0)
    assert area.locator(".ch-ta").input_value() == ""  # 不是他的话，不放回输入框


# ---- 他说了要逐条确认的一批 ----


def test_one_by_one_is_unticked_and_the_button_says_how_many(show):
    g, area = show("onebyone")
    boxes = area.locator(".ch-leaf [role=checkbox]")
    count = boxes.count()
    assert count > 2 and {x.get_attribute("aria-checked") for x in boxes.all()} == {"false"}
    yes = area.locator(".ch-leaf .ui-b1")
    expect(yes).to_be_disabled()
    expect(yes).to_have_text("采纳 0 样")
    boxes.nth(0).click()
    boxes.nth(1).click()
    expect(yes).to_have_text("采纳 2 样")
    boxes.nth(1).click()
    yes.click()
    [said] = calls(g, "card")
    assert len(said["picks"]) == 1
    # 别的来路照旧先全勾上
    _, area = show("batch")
    assert {x.get_attribute("aria-checked") for x in area.locator(".ch-leaf [role=checkbox]").all()} == {"true"}
    expect(area.locator(".ch-leaf .ui-b1")).to_have_text(re.compile(r"采纳 [1-9]\d* 样"))


@pytest.mark.parametrize("name", ["onebyone", "edits", "editsnarrow"])
def test_what_is_not_confirmed_yet_is_said_beside_the_next_step(show, name):
    g, area = show(name)
    act(g, name, "s.unsure = { count: 12, link: 'entry:x1' }")
    note = area.locator(".ui-next__unsure")
    expect(note).to_have_text("12 样没确认")
    assert crowded(g) == []
    assert ui_kit.inside(note.bounding_box(), area.locator(".ui-next__seg").bounding_box())
    g.shot(f"{name}_没确认", area.locator(".ui-next"))
    note.click()
    assert calls(g, "look") == ["entry:x1"]


def test_long_words_can_be_read_whole_before_taking_them(show):
    _, area = show("long")
    cut = area.locator(".ch-it__text").evaluate_all(
        "(all) => all.filter((e) => e.scrollHeight > e.clientHeight + 1).length"
    )
    assert cut == 0
