"""书架、总览、线库、正文四页的主区（frontend/js/shelfpage、overviewpage、linespage、readpage）：
用无头浏览器打开 tests/ui_gallery_restpages，1600 和 1280 两种窗口宽各跑一遍。

开页面、抓报错、量出框的办法和界面底座共用（ui_kit.py）。
设了环境变量 UI_GALLERY_SHOTS=<文件夹> 就把各种情况的截图存进去。
"""

import re

import pytest
import ui_kit

pytest.importorskip("playwright.sync_api")

PAGE = "/tests/ui_gallery_restpages/"


show = ui_kit.show_cases(PAGE)


def calls(g, name: str) -> list:
    return [c["payload"] for c in g.page.evaluate("window.__calls") if c["name"] == name]


def wait_call(g, name: str, count: int = 1) -> list:
    g.page.wait_for_function("([n, k]) => __calls.filter((c) => c.name === n).length >= k", arg=[name, count])
    return calls(g, name)


def button(area, text: str, exact: bool = True):
    return area.get_by_role("button", name=text, exact=exact)


def scan(g) -> list:
    # 线的大图故意比窗口宽，靠左右移动看：和路线图一样不算裁掉
    g.page.evaluate("document.querySelectorAll('.lp-view').forEach((e) => e.classList.add('rt-view'))")
    found = g.scan()
    # 136 像素的章号：字体给数字上下留了空，框会压到章名那一行，画出来的数字没有碰到
    found = [f for f in found if not f["el"].startswith("div.rp-no")]
    # 滚到一半时吸顶的组标题盖着下面的行，是它的本分
    return [f for f in found if not (f["kind"] == "文字重叠" and "seeds-flas" in f["where"])]


# ---- 全部摆开 ----


def test_every_case_draws_without_overflow_or_overlap(show):
    g, _ = show()
    assert g.page.locator("[data-case]").count() == g.page.evaluate("Object.keys(__cases).length") > 35
    assert scan(g) == []
    for case in g.page.locator("[data-case]").all():
        g.shot(case.get_attribute("data-case"), case.locator(".g-frame"))


def test_nothing_sticks_out_of_the_page(show):
    g, _ = show()
    out = g.page.evaluate(
        """() => [...document.querySelectorAll('.lp, .rp, .sp, .op')].flatMap((page) => {
          const p = page.closest('.g-frame').getBoundingClientRect(); // 标签、文字按钮按画布往外让几像素，好让字对齐，所以按整页量
          return [...page.querySelectorAll('button, input, h1, h2, p')]
            .filter((e) => !e.closest('.lp-map, .lp-over'))
            .filter((e) => { const r = e.getBoundingClientRect(); return r.width && (r.left < p.left - 1 || r.right > p.right + 1); })
            .map((e) => page.closest('[data-case]').dataset.case + ' ' + e.className);
        })"""
    )
    assert out == []


def test_old_styles_loaded_together_change_nothing(ui_site):
    selectors = {
        "lines": [".lp-row", ".lp-name b", ".lp-tab--on", ".ui-search input"],
        "seeds": [".lp-seed__main", ".lp-half", ".lp-group__head"],
        "read": [".rp-p", ".rp-title", ".rp-no", ".rp-tool"],
        "shelf": [".sp-hero", ".sp-name", ".sp-go"],
        "overview": [".op-title", ".op-next__title", ".op-row__go", ".op-big b"],
    }
    probe = """(names) => names.map((c) => {
      const el = document.querySelector(c), cs = getComputedStyle(el), r = el.getBoundingClientRect();
      return [c, cs.color, cs.backgroundColor, cs.fontSize, cs.fontFamily, cs.margin, cs.lineHeight, Math.round(r.width), Math.round(r.height)];
    })"""
    for case, names in selectors.items():
        alone, both = (
            ui_kit.Gallery(ui_site, PAGE, 1600, f"?case={case}"),
            ui_kit.Gallery(ui_site, PAGE, 1600, f"?case={case}&old=1"),
        )
        try:
            assert both.page.evaluate(
                "[...document.styleSheets].some((s) => (s.href || '').endsWith('/css/components.css'))"
            )
            assert both.page.evaluate(probe, names) == alone.page.evaluate(probe, names)
        finally:
            alone.close()
            both.close()


# ---- 线库 · 故事线 ----


def test_create_line_needs_both_fields_and_keeps_text_on_failure(show):
    g, area = show("lines")
    button(area, "＋ 新建故事线").click()
    form = area.get_by_role("group", name="新建故事线")
    submit = button(form, "创建")
    assert submit.is_disabled()
    assert form.locator(".fm-need").inner_text() == "缺少「名称」「简介」"
    form.get_by_label("名称").fill("魔王军线")
    assert form.get_by_text("已存在同名的").is_visible()
    form.get_by_label("名称").fill("错线")
    form.get_by_label("简介").fill("一句介绍")
    submit.click()
    form.get_by_role("alert").wait_for()
    assert form.get_by_label("名称").input_value() == "错线"
    form.get_by_label("名称").fill("新线")
    # 输入法选字时的回车不提交
    form.get_by_label("名称").evaluate(
        "(el) => el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, isComposing: true }))"
    )
    submit.click()
    made = wait_call(g, "perform")[0]
    assert (made["type"], made["name"], made["intro"]) == ("line-create", "新线", "一句介绍")
    assert re.fullmatch(r"#[0-9A-F]{6}", made["color"]) and made["color"] not in ("#5F7F9E", "#9A7B1F")
    first = area.locator(".lp-row").first
    first.get_by_text("新线").wait_for()
    assert "lp-flash" in first.get_attribute("class")


def test_pending_line_accept_and_ignore(show):
    g, area = show("lines")
    button(area, "待确认 1 条 ›").click()
    assert "lp-flash" in area.locator(".lp-pend").get_attribute("class")
    button(area, "采纳").click()
    assert wait_call(g, "perform") == [{"type": "line-pending", "id": "p1", "accept": True}]
    area.locator(".lp-row", has_text="干部为什么怕水").wait_for()
    assert area.locator(".lp-pend").count() == 0


def test_search_covers_both_open_and_closed(show):
    _, area = show("lines")
    area.get_by_label("搜索名称、介绍或人物").fill("和真")
    assert area.locator(".lp-sec").all_inner_texts() == ["进行中 · 找到 3 条", "已完结 · 找到 1 条"]
    area.get_by_label("搜索名称、介绍或人物").fill("没有这种线")
    assert "无匹配结果" in area.locator(".lp-none").inner_text()
    button(area, "清空").click()
    area.get_by_role("radio", name="已完结 1").click()
    assert area.locator(".lp-row b").all_inner_texts() == ["登记费"]


def test_step_opens_its_card_route(show):
    g, area = show("lines")
    area.locator(".lp-row", has_text="魔王军线").click()
    nodes = area.locator(".lp-node")
    assert nodes.count() == 5
    nodes.nth(1).click()
    panel = area.locator(".lp-step")
    assert "把干部彻底惹上了" in panel.inner_text()
    button(panel, "在剧情路线图中查看 ›", exact=False).click()
    step = g.page.evaluate("__cases.lines.lines[0].steps[1].id")
    assert calls(g, "go") == ["step:" + step]
    # 选中的那一步在看得见的窗口里（面板开着，窗口变窄了）
    g.page.wait_for_timeout(450)
    assert ui_kit.inside(nodes.nth(1).bounding_box(), area.locator(".lp-view").bounding_box())
    button(panel, "下一步").click()
    assert nodes.nth(2).get_attribute("aria-pressed") == "true"
    # 换了一步，图跟着把它挪到中间附近
    g.page.wait_for_timeout(450)
    view = area.locator(".lp-view").bounding_box()
    assert abs(ui_kit.center(nodes.nth(2))[0] - (view["x"] + view["width"] / 2)) < 100
    nodes.nth(2).click()
    assert panel.count() == 0


def test_step_can_move_and_relate(show):
    g, area = show("line-step")
    panel = area.locator(".lp-step")
    button(panel, "移至其他故事线…").click()
    # 移动只列进行中的线
    assert panel.locator(".ui-linepick__item").all_inner_texts() == ["债务线", "维兹线", "御剑线"]
    button(panel, "交汇…").click()
    assert panel.locator(".ui-linepick__item").count() == 4
    panel.locator(".ui-linepick__item", has_text="维兹线").click()
    step = g.page.evaluate("__cases['line-step'].view.stepId")
    assert wait_call(g, "perform") == [{"type": "relation-add", "step_id": step, "kind": "hit", "line_id": "wiz"}]
    panel.get_by_text("和「维兹线」交汇").wait_for()
    button(panel, "移除").click()
    assert wait_call(g, "perform", 2)[1] == {
        "type": "relation-remove",
        "step_id": step,
        "kind": "hit",
        "line_id": "wiz",
    }
    button(panel, "移出故事线").click()
    assert wait_call(g, "perform", 3)[2] == {"type": "step-line", "step_id": step, "line_id": None}
    g.page.wait_for_function("document.querySelectorAll('.lp-node').length === 4")


def test_crossing_step_of_another_line_is_read_only(show):
    g, area = show("line-crossed")
    panel = area.locator(".lp-step")
    assert "此步归入「魔王军线」" in panel.inner_text()
    assert button(panel, "移出故事线").count() == 0
    button(panel, "移除").click()
    step = g.page.evaluate("__cases['line-crossed'].view.stepId")
    assert wait_call(g, "perform") == [{"type": "relation-remove", "step_id": step, "kind": "hit", "line_id": "sword"}]


def test_line_edit_merge_and_delete(show):
    g, area = show("line")
    button(area, "修改").click()
    form = area.get_by_role("group", name="修改故事线")
    form.get_by_label("名称").fill("改过的名")
    button(form, "保存").click()
    area.locator("h2", has_text="改过的名").wait_for()
    more = button(area, "合并到其他故事线、删除故事线")
    more.click()
    button(area, "删除故事线").click()
    dialog = g.page.locator("dialog[open]")
    assert "5 个步骤（变为无故事线）" in dialog.inner_text()
    button(dialog, "取消").click()
    more.click()
    button(area, "合并到其他故事线…").click()
    area.locator(".lp-pick .ui-linepick__item", has_text="维兹线").click()
    assert calls(g, "perform")[1:] == []  # 先问一句，不直接并
    assert "归入「维兹线」" in dialog.inner_text() and "可以撤销" in dialog.inner_text()
    button(dialog, "合并").click()
    assert wait_call(g, "perform", 2)[1] == {"type": "line-merge", "id": "army", "into_id": "wiz"}
    area.locator("h2", has_text="维兹线").wait_for()
    assert area.locator(".lp-node").count() == 7
    more.click()
    button(area, "删除故事线").click()
    button(g.page.locator("dialog[open]"), "删除故事线").click()
    area.locator(".lp-row").first.wait_for()
    assert area.locator(".lp-row", has_text="维兹线").count() == 0


def test_close_line_at_last_step_then_reopen(show):
    g, area = show("line")
    area.locator(".lp-node").nth(4).click()
    button(area.locator(".lp-step"), "故事线在此完结").click()
    area.locator(".lp-end").wait_for()
    assert wait_call(g, "perform")[0]["type"] == "line-close"
    button(area, "重新开启").click()
    g.page.wait_for_function("!document.querySelector('.lp-end')")


def test_long_line_pans_and_opens_at_the_newest_step(show):
    g, area = show("line-many")
    view = area.locator(".lp-view").bounding_box()
    nodes = area.locator(".lp-node")
    g.page.wait_for_timeout(400)
    assert ui_kit.inside(nodes.last.bounding_box(), view)
    assert button(area, "下一屏").is_disabled()
    before = nodes.last.bounding_box()["x"]
    button(area, "上一屏").click()
    g.page.wait_for_timeout(450)
    assert nodes.last.bounding_box()["x"] > before
    area.locator(".lp-over__hit").first.click()
    g.page.wait_for_timeout(450)
    assert ui_kit.inside(nodes.first.bounding_box(), view)


def test_words_on_the_map_stay_in_their_own_column(show):
    g, _ = show("line-many")
    out = g.page.evaluate(
        """() => [...document.querySelectorAll('.lp-below, .lp-above')].flatMap((column) => {
          const c = column.getBoundingClientRect();
          return [...column.querySelectorAll('span')].filter((e) => { const r = e.getBoundingClientRect(); return r.right > c.right + 1 || r.left < c.left - 1; }).map((e) => e.textContent);
        })"""
    )
    assert out == []


def leave_and_return(g, case: str) -> None:
    """切到别的页（整页卸掉）再回来。"""
    g.page.evaluate("(c) => (__cases[c].away = true)", case)
    g.page.wait_for_function("(c) => !document.querySelector(`[data-case='${c}']`)", arg=case)
    g.page.evaluate("(c) => (__cases[c].away = false)", case)


def test_unsaved_line_and_seed_text_survives_leaving(show):
    g, area = show("lines")
    button(area, "＋ 新建故事线").click()
    form = area.get_by_role("group", name="新建故事线")
    form.get_by_label("名称").fill("还没想好的线")
    leave_and_return(g, "lines")
    assert form.get_by_label("名称").input_value() == "还没想好的线"
    assert g.page.evaluate("__hasDrafts()") is True
    button(form, "取消").click()
    assert g.page.evaluate("__hasDrafts()") is False
    # 改一条线：另一条线的填写框里不能是它的字
    area.locator(".lp-row", has_text="魔王军线").click()
    button(area, "修改").click()
    edit = area.get_by_role("group", name="修改故事线")
    edit.get_by_label("简介").fill("改到一半")
    g.page.evaluate("__cases.lines.view = { tab: 'lines', lineId: 'debt', stepId: '' }")
    area.locator("h2", has_text="债务线").wait_for()
    assert edit.count() == 0
    button(area, "修改").click()
    assert "巨债" in edit.get_by_label("简介").input_value()
    g.page.evaluate("__cases.lines.view = { tab: 'lines', lineId: 'army', stepId: '' }")
    area.locator("h2", has_text="魔王军线").wait_for()
    assert edit.get_by_label("简介").input_value() == "改到一半"
    button(edit, "保存").click()
    assert wait_call(g, "perform")[0]["id"] == "army"
    g.page.wait_for_function("__hasDrafts() === false")
    # 回收伏笔填到一半
    area.get_by_role("tab", name="伏笔").click()
    row = area.locator(".lp-seed", has_text="达克妮丝从来不提自己家里")
    row.locator(".lp-seed__main").click()
    button(row, "标记为已回收").click()
    row.get_by_label("回收方式").fill("她爸找上门来")
    leave_and_return(g, "lines")
    assert row.get_by_label("回收方式").input_value() == "她爸找上门来"


def test_deleting_a_seed_asks_the_same_way(show):
    g, area = show("seeds")
    row = area.locator(".lp-seed", has_text="惠惠的黑猫会飞")
    row.locator(".lp-seed__main").click()
    button(row, "删除").click()
    dialog = g.page.locator("dialog[open]")
    assert "可以撤销" in dialog.inner_text() and "无法恢复" not in dialog.inner_text()
    button(dialog, "删除").click()
    row.wait_for(state="detached")


# ---- 线库 · 伏笔 ----


def test_seed_close_checks_chapter_and_meets(show):
    g, area = show("seeds")
    row = area.locator(".lp-seed", has_text="达克妮丝从来不提自己家里")
    row.locator(".lp-seed__main").click()
    button(row, "标记为已回收").click()
    form = row.get_by_role("group", name="标记为已回收")
    save, no = button(form, "保存"), form.get_by_label("回收章节")
    for text, problem in (
        ("", "缺少「回收章节」"),
        ("abc", "章节请填写数字，例：12"),
        ("3", "回收章节不能早于埋设的第 6 章"),
    ):
        no.fill(text)
        assert form.locator(".fm-need").inner_text() == problem
        assert save.is_disabled()
    no.fill("30")
    save.click()
    assert wait_call(g, "perform") == [{"id": "f3", "type": "seed-close", "chapter_no": 30, "text": ""}]
    button(row, "第 30 章").wait_for()
    button(row, "取消回收").click()
    row.locator(".lp-ripple").wait_for()


def test_seed_create_rejects_unwritten_chapter(show):
    g, area = show("seeds")
    button(area, "＋ 新建伏笔").click()
    form = area.get_by_role("group", name="新建伏笔")
    form.get_by_label("伏笔内容").fill("新的伏笔")
    form.get_by_label("埋设章节").fill("16")
    assert "第 16 章未写" in form.locator(".fm-need").inner_text()
    assert button(form, "保存").is_disabled()
    form.get_by_label("埋设章节").fill("12")
    button(form, "魔王军线").click()
    button(form, "保存").click()
    assert wait_call(g, "perform") == [{"type": "seed-create", "text": "新的伏笔", "chapter_no": 12, "line_id": "army"}]
    area.locator(".lp-seed", has_text="新的伏笔").wait_for()


def test_seed_filters_fold_and_jump(show):
    g, area = show("seeds")
    area.get_by_role("radio", name="未回收 6").click()
    assert area.locator(".lp-seed").count() == 6
    area.locator(".lp-linebtn").click()
    area.locator(".lp-linelist .ui-row", has_text="魔王军线").click()
    assert area.locator(".lp-seed").count() == 2
    button(area, "清除筛选").click()
    button(area, "全部收起").click()
    assert area.locator(".lp-seed").count() == 0
    button(area, "全部展开").click()
    button(area.locator(".lp-seed").first, "第 1 章").click()
    assert calls(g, "go") == ["read:ch1"]


def test_named_seed_scrolls_into_view(show):
    _, area = show("seeds-flash")
    row = area.locator("[data-row='g90']")
    assert ui_kit.inside(row.bounding_box(), area.locator(".lp-scroll").bounding_box())
    assert "lp-flash" in row.get_attribute("class")


def test_ripple_moves_and_stops_when_motion_is_reduced(show):
    g, _ = show("seeds")
    playing = "getComputedStyle(document.querySelector('.lp-seed .lp-ripple i')).animationName"
    assert g.page.evaluate(playing) == "lp-ripple"
    g.page.emulate_media(reduced_motion="reduce")
    assert g.page.evaluate(playing) == "none"
    g.page.emulate_media(reduced_motion="no-preference")


# ---- 正文 ----


def title(area) -> str:
    return area.locator(".rp-title").inner_text()


def test_turn_pages_by_key_and_by_button(show):
    g, area = show("read")
    page = g.page
    area.locator(".rp-p").first.wait_for()
    area.locator(".rp-scroll").evaluate("(e) => (e.scrollTop = 400)")
    page.keyboard.press("ArrowRight")
    page.wait_for_function("document.querySelector('.rp-title')?.innerText === '最弱的职业'")
    assert page.evaluate("[__cases.read.place, document.querySelector('.rp-scroll').scrollTop]") == ["ch2", 0]
    page.keyboard.press("ArrowLeft")
    assert title(area) == "登记费"
    page.keyboard.press("ArrowLeft")  # 第一章再往前：不动
    assert title(area) == "登记费"
    # 在输入框里按 → 不翻页
    page.evaluate(
        "document.querySelector('.rp-foot').append(Object.assign(document.createElement('input'), { id: 'probe' }))"
    )
    page.locator("#probe").press("ArrowRight")
    assert title(area) == "登记费"
    area.locator(".rp-turn__to--next").click()
    assert title(area) == "最弱的职业"
    # 下一章提前取好了，来回翻不重读
    page.wait_for_timeout(200)
    loads = calls(g, "loadChapter")
    assert sorted(loads) == ["ch1", "ch2", "ch3"]


def test_unwritten_part_has_its_own_page(show):
    g, area = show("read-gap")
    assert area.locator(".rp-no").inner_text() == "15 ~ 20"
    button(area, "前往写作 ›").click()
    assert calls(g, "go") == ["card:c1"]
    assert button(area, "编辑本章").is_disabled()
    area.locator(".rp-turn__to--next").click()
    assert title(area) == "第 21 章"


def test_toc_size_and_night(show):
    _, area = show("read")
    button(area, "目录").click()
    toc = area.locator(".rp-toc")
    assert toc.locator("[aria-current=page]").inner_text().split() == ["1", "登记费", "当前"]
    toc.get_by_role("button", name="窃盗").click()
    assert title(area) == "窃盗"
    assert toc.is_visible()
    # 目录盖在空白上，不压正文
    assert toc.bounding_box()["x"] + toc.bounding_box()["width"] <= area.locator(".rp-article").bounding_box()["x"] + 1
    area.locator(".rp-p").first.wait_for()
    button(area, "大号字").click()
    assert area.locator(".rp-p").first.evaluate("(e) => getComputedStyle(e).fontSize") == "21px"
    button(area, "夜间").click()
    assert area.locator(".rp").evaluate("(e) => getComputedStyle(e).getPropertyValue('--ui-paper').trim()") == "#1E2521"


def test_export_names_missing_chapters_first(show):
    g, area = show("read-holes")
    button(area, "导出 txt").click()
    box = area.get_by_role("dialog", name="导出 txt")
    assert "只含已写的章节" in box.inner_text()
    assert calls(g, "export") == []
    button(box, "导出 txt").click()
    wait_call(g, "export")
    g.page.wait_for_function("!document.querySelector('.rp-export')")


def test_export_failure_says_why_on_the_spot(show):
    g, area = show("read")  # 全写完的书点「导出」直接导，没有小窗：失败时要自己弹出来
    g.page.evaluate("__cases.read.toc = __cases.read.toc.slice(1, 2); __cases.read.exportAs = '错'")
    button(area, "导出 txt").click()
    box = area.get_by_role("dialog", name="导出 txt")
    box.get_by_role("alert").wait_for()
    assert "连不上本机服务" in box.inner_text()
    g.page.evaluate("__cases.read.exportAs = ''")
    button(box, "重试").click()
    wait_call(g, "export")
    g.page.wait_for_function("!document.querySelector('.rp-export')")


def test_failed_chapter_can_retry(show):
    _, area = show("read-chapter-error")
    button(area, "重试").click()
    area.locator(".rp-p").first.wait_for()


def test_slow_chapter_never_overwrites_the_one_on_screen(show):
    g, area = show("read")
    g.page.evaluate("__cases.read.slow = 400")
    g.page.evaluate("__cases.read.place = 'ch5'")
    g.page.wait_for_timeout(50)
    g.page.evaluate("__cases.read.slow = 0; __cases.read.place = 'ch9'")
    g.page.wait_for_timeout(700)
    assert area.locator(".rp-p").first.inner_text() == "ch9 的正文。"


def select(g, start: int, end: int, paragraph: int = 2) -> None:
    """在正文的一段里划中 [start, end)，像松开鼠标那样发一个 mouseup。"""
    g.page.evaluate(
        """([a, b, i]) => {
          const node = document.querySelectorAll('.rp-p')[i].firstChild, range = document.createRange();
          range.setStart(node, a); range.setEnd(node, b);
          getSelection().removeAllRanges(); getSelection().addRange(range);
          document.querySelector('.rp-article').dispatchEvent(new MouseEvent('mouseup', { bubbles: true }));
        }""",
        [start, end, paragraph],
    )


def test_mark_sentence_as_change_and_undo(show):
    g, area = show("read")
    area.locator(".rp-p").nth(2).wait_for()
    select(g, 1, 6)
    mark = area.locator(".rp-mark")
    mark.wait_for()
    # 按钮在划中那句的正上方
    above = g.page.evaluate(
        "(() => { const r = getSelection().getRangeAt(0).getBoundingClientRect(); return [r.left + r.width / 2, r.top]; })()"
    )
    box = mark.bounding_box()
    assert abs(box["x"] + box["width"] / 2 - above[0]) < 3 and 0 <= above[1] - (box["y"] + box["height"]) < 20
    mark.click()
    form = area.get_by_role("dialog", name="记为变化")
    button(form, "和真").click()
    save = button(form, "保存")
    assert form.locator(".fm-need").inner_text() == "缺少「变化的项目」"
    button(form, "能力").click()
    button(form, "窃盗").click()
    button(form, "关系").click()  # 换了项目，原来挑的能力不作数
    assert form.locator(".fm-need").inner_text() == "缺少「与谁的关系」"
    button(form, "和阿克娅").click()
    form.get_by_label("变化后的内容").fill("欠她一顿饭")
    assert ui_kit.inside(form.bounding_box(), area.locator(".rp").bounding_box())
    save.click()
    sent = wait_call(g, "record")[0]
    text = g.page.evaluate("__cases.read.text")
    assert text[sent["start"] : sent["end"]] == sent["quote"] == "是的，两位"
    # 和世界观页的「变化」同一种形状
    assert {k: sent[k] for k in ("chapter_id", "target", "track", "good", "to")} == {
        "chapter_id": "ch1", "target": "person:u1", "track": "with:u2", "good": None, "to": "欠她一顿饭",
    }  # fmt: skip
    bar = area.locator(".rp-saved")
    assert "已记入「和真」的关系：欠她一顿饭，自第 1 章起" in bar.inner_text()
    button(bar, "撤销").click()
    assert wait_call(g, "undo") == ["x1"]
    bar.wait_for(state="detached")


def test_change_box_takes_focus_and_keeps_text_across_pages(show):
    g, area = show("read")
    area.locator(".rp-p").nth(2).wait_for()
    select(g, 1, 6)
    area.locator(".rp-mark").click()
    form = area.get_by_role("dialog", name="记为变化")
    assert form.evaluate("(e) => e.contains(document.activeElement)")
    button(form, "和真").click()
    button(form, "身份").click()
    form.get_by_label("变化后的内容").fill("写到一半")
    assert form.locator("input").first.evaluate("(e) => e === document.activeElement")
    # 切到别的章再回来：再划一句点开，填过的还在；别的章不能带出来
    for place, value in (("ch2", None), ("ch1", "写到一半")):
        g.page.evaluate("(p) => (__cases.read.place = p)", place)
        area.locator(".rp-p").nth(2).wait_for()
        g.page.wait_for_timeout(100)
        select(g, 1, 6)
        area.locator(".rp-mark").click()
        field = form.get_by_label("变化后的内容")
        field.wait_for()
        assert field.input_value() == (value or "")
    # 状态按「有利／不利」记，箭头和字都有
    button(form, "状态").click()
    form.locator(".rp-option", has_text="不利").click()
    form.get_by_label("变化后的内容").fill("发低烧")
    button(form, "保存").click()
    sent = wait_call(g, "record")[0]
    assert (sent["target"], sent["track"], sent["good"], sent["to"]) == ("person:u1", "new:state", False, "发低烧")


def test_change_box_stays_on_the_page_with_many_people(show):
    g, area = show("read-many")
    area.locator(".rp-p").nth(2).wait_for()
    select(g, 1, 6, paragraph=6)  # 靠近页脚的一句
    area.locator(".rp-mark").click()
    form = area.get_by_role("dialog", name="记为变化")
    form.get_by_label("搜索人物").fill("路人1")
    form.locator(".rp-option").first.click()
    button(form, "能力").click()
    foot = area.locator(".rp-foot").bounding_box()
    box = form.bounding_box()
    assert box["y"] + box["height"] <= foot["y"]
    assert form.evaluate("(e) => e.offsetHeight") > 500  # 往上让出了地方，不是压成一小条
    assert ui_kit.inside(button(form, "保存").bounding_box(), box)
    form.press("Escape")
    assert form.count() == 0


# ---- 书架 ----


def test_shelf_rename_and_delete(show):
    g, area = show("shelf")
    row = area.locator(".sp-book").nth(1)
    row.hover()
    button(row, "改名、删除").click()
    button(row, "改名").click()
    row.get_by_label("书名").fill("错名")
    button(row, "保存").click()
    row.get_by_role("alert").wait_for()
    row.get_by_label("书名").fill("新书名")
    row.get_by_label("书名").press("Enter")
    row.locator(".sp-name", has_text="新书名").wait_for()
    button(row, "改名、删除").click()
    button(row, "删除").click()
    dialog = g.page.locator("dialog[open]")
    assert "61 章正文" in dialog.inner_text() and "删除后无法恢复" in dialog.inner_text()
    button(dialog, "删除小说").click()
    g.page.wait_for_function("document.querySelectorAll('.sp-book').length === 3")
    button(area.locator(".sp"), "继续创作", exact=False).click()
    assert calls(g, "open") == ["b1"]


def test_half_typed_names_and_forms_survive_leaving(show):
    g, area = show("shelf")
    row = area.locator(".sp-book").nth(1)
    row.hover()
    button(row, "改名、删除").click()
    button(row, "改名").click()
    row.get_by_label("书名").fill("改到一半的书名")
    leave_and_return(g, "shelf")
    assert row.get_by_label("书名").input_value() == "改到一半的书名"
    assert area.locator(".sp-book").nth(2).get_by_label("书名").count() == 0

    o, over = show("overview")
    button(over.locator(".op"), "＋ 新故事卡").click()
    form = over.get_by_role("group", name="新故事卡")
    form.get_by_label("故事梗概").fill("想到一半的卡")
    leave_and_return(o, "overview")
    assert form.get_by_label("故事梗概").input_value() == "想到一半的卡"
    button(over.locator(".op"), "改名").click()
    over.get_by_label("书名").fill("改到一半")
    leave_and_return(o, "overview")
    assert over.get_by_label("书名").input_value() == "改到一半"


def test_broken_books_are_listed_with_the_reason(show):
    g, area = show("shelf-broken")
    broken = area.locator(".sp-book--broken")
    assert broken.count() == 2
    assert "第 22 版的格式" in broken.first.inner_text()
    assert broken.first.locator(".sp-go").count() == 0
    button(broken.first, "打开文件夹").click()
    assert calls(g, "open-folder") == ["x1"]
    # 全都打不开时没有「接着写」，书还在列
    _, only = show("shelf-only-broken")
    assert only.locator(".sp-lead").count() == 0 and only.locator(".sp-book--broken").count() == 2


def test_shelf_tools_appear_only_when_many(show):
    _, area = show("shelf")
    assert area.locator(".sp-tools").count() == 0
    _, area = show("shelf-many")
    area.get_by_role("radio", name="卡片").click()
    assert area.locator(".sp-book--tile").count() == 22
    button(area, "排序：上次打开").click()
    assert button(area, "排序：书名").is_visible()
    area.get_by_label("搜索书名").fill("没有这本")
    button(area, "清除搜索和筛选").click()
    assert area.locator(".sp-book").count() == 22


# ---- 总览 ----


@pytest.mark.parametrize("case", ["overview", "overview-1080p", "overview-new", "overview-many", "overview-many-1080p"])
def test_overview_side_column_is_never_cut(show, case):
    _, area = show(case)
    side = area.locator(".op-side")
    assert side.evaluate("(e) => [e.scrollHeight - e.clientHeight, getComputedStyle(e).overflowY]") == [0, "visible"]
    bottom = side.locator(".op-block").last.bounding_box()
    assert ui_kit.inside(bottom, area.locator(".g-frame").bounding_box())
    tight = "op-side--tight" in side.get_attribute("class")
    assert tight == (case not in ("overview", "overview-new"))


def test_overview_side_column_follows_window_height(show):
    g, area = show("overview")
    side = area.locator(".op-side")
    for height, tight in ((790, True), (1010, False)):
        g.page.evaluate("(h) => (__cases.overview.height = h)", height)
        g.page.wait_for_function(
            "(t) => document.querySelector('.op-side').classList.contains('op-side--tight') === t", arg=tight
        )
        assert side.evaluate("(e) => e.scrollHeight <= e.clientHeight")


def test_overview_actions(show):
    g, area = show("overview")
    main = area.locator(".op")
    button(main, "写第 15 章", exact=False).first.click()
    main.locator(".op-wait__box").click()
    main.locator(".op-row__go", has_text="废柴四重奏").click()
    main.locator(".op-block__head", has_text="故事线").click()
    button(main, "接着读 ›").click()
    names = [(c["name"], c["payload"]) for c in g.page.evaluate("__calls")]
    assert names == [
        ("go", "chapter:ch15"),
        ("inbox", None),
        ("go", "card:c3"),
        ("go", "page:lines"),
        ("go", "page:read"),
    ]
    rows = main.locator(".op-row").count()
    button(main, "展开或收起此卷").click()
    assert main.locator(".op-row").count() == rows - 4


def test_overview_creates_in_place(show):
    g, area = show("overview")
    button(area.locator(".op"), "＋ 新故事卡").click()
    form = area.get_by_role("group", name="新故事卡")
    premise = form.get_by_label("故事梗概")
    assert premise.evaluate("(e) => e === document.activeElement")
    assert button(form, "创建").is_disabled()
    premise.fill("写错了")
    button(form, "创建").click()
    form.get_by_role("alert").wait_for()
    assert premise.input_value() == "写错了"
    premise.fill("一张新卡")
    button(form, "创建").click()
    assert wait_call(g, "create") == [{"kind": "card", "premise": "一张新卡", "name": ""}]
    row = area.locator(".op-row--flash", has_text="一张新卡")
    row.wait_for()
    assert form.count() == 0
