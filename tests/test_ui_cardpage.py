"""故事卡页的中间内容区（frontend/js/cardpage）：用无头浏览器打开 tests/ui_gallery_cardpage，1600 和 1280 两种窗口宽各跑一遍
（1280 宽时整页缩放 0.8，拿鼠标位置定位的地方算错了会在这里露出来）。

开页面、抓报错、量出框的办法和界面底座共用（ui_kit.py）。
设了环境变量 UI_GALLERY_SHOTS=<文件夹> 就把各种情况的截图存进去。
"""

import json
from itertools import pairwise

import pytest
import ui_kit

pytest.importorskip("playwright.sync_api")

PAGE = "/tests/ui_gallery_cardpage/"
CASES = 26  # 演示页上一共摆了几种情况
WAIT = 260  # 演示页里「等结果」的动作 120 毫秒后才有结果


show = ui_kit.show_cases(PAGE, scan=True)


def acts(g) -> list[dict]:
    """右下角记下来的动作（最近 6 条），每条是 {"how": "act" | "perform" | …, **动作}。"""
    out = []
    for line in g.log().splitlines():
        _, how, *rest = line.split(" ", 2)
        payload = json.loads(rest[0]) if rest else {}
        out.append({"how": how, **(payload if isinstance(payload, dict) else {"value": payload})})
    return out


def last(g) -> dict:
    return acts(g)[-1]


def fits(page, outer: str, inner: str) -> bool:
    """inner 整个在 outer 里面（固定的结构不许被挤出去）。"""
    return ui_kit.inside(page.locator(inner).first.bounding_box(), page.locator(outer).first.bounding_box(), slack=2)


def test_every_case_renders_and_the_fixed_frame_holds(show):
    g, _ = show()
    page = g.page
    assert page.locator("[data-case]").count() == CASES + 1  # 另有一格放单独的小件
    # 页头、底条一直在框里：中间不管放什么都不能把它们挤出去
    squeezed = page.evaluate(
        """() => [...document.querySelectorAll(".g-frame")].filter((f) => {
          const cp = f.querySelector(".cp");
          const foot = f.querySelector(".cp-next");
          return cp.scrollHeight - cp.clientHeight > 1 || (foot && foot.getBoundingClientRect().bottom > f.getBoundingClientRect().bottom + 1);
        }).map((f) => f.closest("[data-case]").dataset.case)"""
    )
    assert squeezed == []
    for name in ("main", "stage", "draft", "chapter", "many", "blank"):
        g.shot("故事卡页_" + name, page.locator(f"[data-case='{name}'] .g-frame"))


def test_old_styles_loaded_together_change_nothing(ui_site):
    probe = """() => ["cp-head__name", "cp-tile__name", "cp-chrow", "cp-filter", "cp-todo__title", "cp-next", "cp-switch"].map((c) => {
      const el = document.querySelector("." + c);
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return [c, cs.color, cs.backgroundColor, cs.fontSize, cs.fontFamily, cs.borderRadius, Math.round(r.width), Math.round(r.height)];
    })"""
    alone = ui_kit.Gallery(ui_site, PAGE, 1600, "?case=main")
    both = ui_kit.Gallery(ui_site, PAGE, 1600, "?case=main&old=1")
    try:
        assert both.page.evaluate(probe) == alone.page.evaluate(probe)
        assert both.scan() == []
        assert both.all_problems() == []
    finally:
        alone.close()
        both.close()


def test_header_switches_cards_and_renames_in_place(show):
    g, case = show("main")
    assert case.locator(".cp-head__phase").inner_text() == "写作中"
    assert case.locator(".cp-head__progress").inner_text() == "已写 14／20 章"
    assert case.locator("button[aria-label='上一张卡']").is_disabled()
    case.locator("button[aria-label='下一张卡']").click()
    assert last(g) == {"how": "go", "value": "card:k2"}

    # 点卡名：故事卡列表；没起名的写「新故事卡」
    case.locator(".cp-head__name").click()
    rows = case.locator(".cp-head__cards .ui-row")
    assert rows.nth(1).inner_text().split() == ["新故事卡", "新卡", "·", "还是空的"]
    assert fits(g.page, "[data-case='main'] .g-frame", "[data-case='main'] .ui-pop")
    rows.nth(2).click()
    assert last(g) == {"how": "go", "value": "card:k3"}
    assert case.locator(".cp-head .ui-pop").count() == 0

    # 改名：存上了才收起输入框；失败留在输入框里，原因写在下面
    case.locator("button[aria-label='改名']").click()
    box = case.locator(".cp-head__rename input")
    box.fill("改错了的名字")
    box.press("Enter")
    g.page.wait_for_timeout(WAIT)
    assert case.locator(".cp-head__rename .ui-edit__err").inner_text() == "保存失败：连不上本机服务。"
    box.fill("欠债四亿的冒险者")
    box.press("Enter")
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "edit-card", "field": "name", "value": "欠债四亿的冒险者"}
    assert case.locator(".cp-head__name").inner_text().strip() == "欠债四亿的冒险者"

    case.locator(".cp-head__todo").click()
    case.locator(".cp-head__close").click()
    assert last(g)["how"] == "close"


def test_outline_expands_in_place_edits_and_picks_settings(show):
    g, case = show("main")
    text = case.locator(".cp-outline__text")
    two_lines = text.bounding_box()["height"]
    case.locator(".cp-tile[data-stage='z2']").click()
    assert case.locator(".cp-detail").count() == 1
    # 展开卡纲：原地撑开，出相关设定；展开着的阶段卡先收起
    case.get_by_role("button", name="展开卡纲").click()
    assert case.locator(".cp-outline__sets .ui-cap2").count() == 4
    assert case.locator(".cp-detail").count() == 0
    assert text.bounding_box()["height"] >= two_lines
    case.locator(".cp-outline__sets .ui-cap2").first.click()
    assert last(g) == {"how": "go", "value": "person:e1"}

    # ＋：小搜索框，从世界观挑一条；已经在里面的不列
    case.locator("button[aria-label='添加相关设定']").click()
    case.locator(".cp-outline input[type='search']").fill("戒指")
    options = case.locator(".cp-outline__options .ui-row")
    assert options.count() == 1
    options.first.click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "add-setting", "ref": "entry:e7"}

    # 引用、修改：鼠标移上去才出现
    text.hover()
    case.locator(".cp-outline .cp-cap", has_text="引用").click()
    assert last(g) == {"how": "act", "type": "quote", "what": "premise"}
    text.hover()
    case.locator(".cp-outline .cp-cap", has_text="修改").click()
    area = case.locator(".cp-outline__edit textarea")
    area.fill("一段新的卡纲。")
    case.locator(".cp-outline__edit").get_by_role("button", name="取消").click()
    assert "和真死后" in text.inner_text()
    text.hover()
    case.locator(".cp-outline .cp-cap", has_text="修改").click()
    case.locator(".cp-outline__edit textarea").fill("一段新的卡纲。")
    case.locator(".cp-outline__edit").get_by_role("button", name="保存").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "edit-card", "field": "premise", "value": "一段新的卡纲。"}
    assert text.inner_text() == "一段新的卡纲。"

    case.get_by_role("button", name="升级为卷").click()
    assert last(g) == {"how": "act", "type": "promote-ask"}


def test_stage_strip_tiles_gaps_lines_merge_and_route_switch(show):
    g, case = show("main")
    page = g.page
    tiles = case.locator(".cp-cell .cp-tile")
    assert tiles.count() == 4
    assert case.locator(".cp-tile[data-stage='z4'] .cp-tile__cur").inner_text() == "当前"
    assert [t.inner_text() for t in case.locator(".cp-tile__meta").all()] == [
        "①\n章 1–4",
        "②\n章 5–8",
        "③\n章 9–13",
        "④\n章 14–20",
    ]
    assert [t.inner_text() for t in case.locator(".cp-gap__event").all()] == [
        "阿克娅被吞",
        "干部找上门",
    ]  # 自然过去的只有箭头
    assert case.locator(".cp-tile[data-stage='z1'] .cp-tile__pip--done").count() == 4

    # 点一张：下半区换成它；再点收起；点两张之间：展开前一张
    tiles.nth(1).click()
    assert case.locator(".cp-detail .cp-sno").inner_text() == "②"
    assert "cp-strip--compact" in case.locator(".cp-strip").get_attribute("class")
    tiles.nth(1).click()
    assert case.locator(".cp-detail").count() == 0
    case.locator(".cp-gap__btn").nth(2).click()
    assert case.locator(".cp-detail .cp-sno").inner_text() == "③"
    case.locator(".cp-detail button[aria-label='收起这张阶段卡']").click()

    # 细路：鼠标停在有颜色的一截上，同一条线的几截一起变粗，出只看的线卡；点了去线库那条线
    seg = case.locator(".cp-seg[data-line='l1']").first
    seg.hover()
    card = case.locator(".cp-strip .rt-linecard")
    card.wait_for(state="visible")
    assert card.locator(".rt-linecard__name b").inner_text() == "魔王军线"
    assert card.locator(".rt-linecard__act").count() == 0
    assert case.locator(".cp-seg--hot").count() == case.locator(".cp-seg[data-line='l1']").count() == 5
    assert ui_kit.inside(card.bounding_box(), case.locator(".g-frame").bounding_box())
    seg.click()
    assert last(g) == {"how": "go", "value": "line:l1"}
    page.mouse.move(*ui_kit.center(case.locator(".cp-head__phase")))
    assert card.count() == 0

    # 合并视图：间隔收成 0，分界上的小旗写那件事
    width = case.locator(".cp-gap").first.bounding_box()["width"]
    assert round(width / (page.evaluate("Number(getComputedStyle(document.documentElement).zoom) || 1"))) == 112
    case.get_by_role("button", name="合并视图").click()
    page.wait_for_timeout(700)
    assert case.locator(".cp-gap").first.bounding_box()["width"] < 1
    assert [f.inner_text() for f in case.locator(".cp-flag").all()] == ["阿克娅被吞", "干部找上门"]
    g.shot("故事卡页_合并视图", case.locator(".g-frame"))
    case.get_by_role("button", name="拆分视图").click()
    page.wait_for_timeout(400)
    assert case.locator(".cp-flag").count() == 0

    # 剧情路线图的开关：默认关着，整块不出现；打开多一条细路；从细路摊开，阶段卡缩成一条，底条还在
    assert case.locator(".rt").count() == 0
    switch = case.locator(".cp-switch")
    switch.click()
    assert switch.get_attribute("aria-checked") == "true"
    assert case.locator(".rt-mini").count() == 1
    case.locator(".rt-mini .ui-lk").click()
    assert case.locator(".rt-card").count() == 1
    assert case.locator(".cp-low").count() == 0
    assert fits(page, "[data-case='main'] .g-frame", "[data-case='main'] .cp-next")
    # 路线图开着时点一张阶段卡：图挪到那一段，不换下半区
    tiles.nth(3).click()
    page.wait_for_timeout(700)
    assert case.locator(".cp-detail").count() == 0
    assert ui_kit.inside(
        case.locator(".rt-dot[data-step='s12']").bounding_box(), case.locator(".rt-view").bounding_box()
    )
    switch.click()
    assert case.locator(".rt").count() == 0
    assert case.locator(".cp-low").count() == 1


def test_expanded_stage_edits_in_place_and_hands_over_intents(show):
    g, case = show("stage")
    page = g.page
    assert case.locator(".cp-detail__head .ui-pm").inner_text() == "第 4–7 步 · 第 5–8 章"
    assert [h.inner_text() for h in case.locator(".cp-chap__head b").all()] == [
        "第 5 章",
        "第 6 章",
        "第 7 章",
        "第 8 章",
    ]
    step = case.locator(".cp-step[data-step='s5']")
    assert step.locator(".cp-okay").inner_text() == "未达成"

    # 三格就地改：点了变单行输入，回车就存；Esc 取消；失败留在输入框里
    step.locator(".cp-cellbox").nth(1).locator(".ui-edit__view").click()
    box = step.locator(".cp-cellbox input")
    box.fill("当场答应")
    box.press("Enter")
    page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "edit-step", "stepId": "s5", "field": "choice", "value": "当场答应"}
    assert step.locator(".cp-cellbox").nth(1).locator(".cp-cellbox__text").inner_text() == "当场答应"
    step.locator(".cp-cellbox").nth(0).locator(".ui-edit__view").click()
    step.locator(".cp-cellbox input").fill("不要了")
    step.locator(".cp-cellbox input").press("Escape")
    assert "觉得拿命换钱不划算" in step.locator(".cp-cellbox").nth(0).inner_text()
    step.locator(".cp-cellbox").nth(2).locator(".ui-edit__view").click()
    step.locator(".cp-cellbox input").fill("写错了")
    step.locator(".cp-cellbox input").press("Enter")
    page.wait_for_timeout(WAIT)
    assert step.locator(".ui-edit__err").inner_text() == "保存失败：连不上本机服务。"
    step.locator(".cp-cellbox input").press("Escape")

    # 线名点了换线；没有线的移上去才出现「＋ 故事线」
    first = case.locator(".cp-step[data-step='s4']")
    first.locator(".cp-step__line").click()
    first.locator(".ui-linepick__item", has_text="欠债线").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "assign-line", "stepIds": ["s4"], "lineId": "l2"}
    assert first.locator(".cp-step__line").inner_text() == "欠债线"
    none = step.locator(".cp-step__line--none")
    assert none.evaluate("(e) => getComputedStyle(e).opacity") == "0"
    step.hover()
    assert none.evaluate("(e) => getComputedStyle(e).opacity") == "1"

    # 从此处拆分：第一步没有
    assert first.locator(".cp-step__split").count() == 0
    step.locator(".cp-step__split").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "split-stage", "stepId": "s5"}
    assert case.locator(".cp-detail__head .ui-pm").inner_text() == "第 4 步 · 第 5 章"
    assert case.locator(".cp-cell .cp-tile").count() == 5

    # 这一章的介绍能改；章名点了看这一章
    case.locator(".cp-chap[data-chapter='c5'] .cp-chap__story").click()
    area = case.locator(".cp-chap[data-chapter='c5'] textarea")
    area.fill("惠惠来应征。")
    area.press("Enter")
    page.wait_for_timeout(WAIT)
    assert last(g) == {
        "how": "perform",
        "type": "edit-chapter",
        "chapterId": "c5",
        "field": "story",
        "value": "惠惠来应征。",
    }
    case.locator(".cp-chap[data-chapter='c5'] .cp-chap__name").click()
    assert case.locator(".cp-sheet__name").inner_text() == "只会爆裂魔法"
    assert case.locator(".ui-seg__opt--on").inner_text() == "正文"


def test_stage_aside_intro_neighbours_notices_and_repush(show):
    g, case = show("stage-multi")
    page = g.page
    # 一步跨几章：几个章头连着排，下面共用这一步，步号旁写第几章到第几章
    block = case.locator(".cp-step[data-step='s14']")
    assert block.locator(".cp-step__no").inner_text() == "步 14 · 第 17–19 章"
    assert block.locator(".ui-kd", has_text="正文待同步").count() == 1
    heads = case.locator(".cp-block", has=page.locator(".cp-step[data-step='s14']")).locator(".cp-chap__head b")
    assert [h.inner_text() for h in heads.all()] == ["第 17 章", "第 18 章", "第 19 章"]

    aside = case.locator(".cp-aside")
    assert aside.locator(".cp-box b").first.inner_text() == "AI 已重写：名称、阶段介绍"
    aside.get_by_role("button", name="确认").click()
    page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "confirm-rewrite", "stageId": "z4"}
    aside.get_by_role("button", name="已检查").click()
    page.wait_for_timeout(WAIT)
    assert aside.locator(".cp-box").count() == 0

    # 阶段介绍：回车存，Shift+回车换行
    aside.locator(".cp-aside__intro").click()
    area = aside.locator(".cp-aside__intro textarea")
    area.fill("第一段。")
    area.press("Shift+Enter")
    area.type("第二段。")
    area.press("Enter")
    page.wait_for_timeout(WAIT)
    assert last(g) == {
        "how": "perform",
        "type": "edit-stage",
        "stageId": "z4",
        "field": "intro",
        "value": "第一段。\n第二段。",
    }

    # 中间那件事：能改、能清空；清空了箭头下就不写字
    aside.locator(".cp-chain__event").first.click()
    box = aside.locator(".cp-chain__link input")
    assert box.input_value() == "干部找上门"
    box.fill("")
    box.press("Enter")
    page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "edit-stage", "stageId": "z4", "field": "leadIn", "value": ""}
    assert aside.locator(".cp-chain__event").first.inner_text() == "＋ 中间发生了什么"
    assert [t.inner_text() for t in case.locator(".cp-gap__event").all()] == ["阿克娅被吞"]
    assert aside.locator(".cp-chain__end").inner_text() == "这是最后一张。"

    # 点上一阶段：打开它；重新推演：先出一条说明，下一阶段有「中间的事」时勾选项写那件事
    aside.locator("button.cp-chain__stage").click()
    assert case.locator(".cp-detail .cp-sno").inner_text() == "③"
    case.get_by_role("button", name="重新推演本阶段").click()
    bar = case.locator(".cp-repush")
    assert "重新推演第 8–11 步，前后阶段不受影响。" in bar.inner_text()
    check = bar.locator(".cp-check")
    assert (
        check.inner_text().split("\n")[-1] == "仍能接上下一阶段"
    )  # 下一阶段没有「中间的事」；有的话写「仍以「……」进入下一阶段」
    check.click()
    assert bar.locator(".cp-repush__warn").inner_text() == "下一阶段将标为「待检查」。"
    bar.get_by_role("button", name="开始推演").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "repush-stage", "stageId": "z3", "keepLink": False}
    assert case.locator(".cp-repush").count() == 0


def test_adjust_range_by_buttons_typing_cells_and_dragging(show):
    g, case = show("stage")
    page = g.page
    case.locator(".cp-tile[data-stage='z3']").click()
    case.get_by_role("button", name="调整范围").click()
    rng = case.locator(".cp-range")
    first = rng.locator("input[aria-label='开头是第几步']")
    final = rng.locator("input[aria-label='结尾是第几步']")
    assert (first.input_value(), final.input_value()) == ("8", "11")
    apply = rng.get_by_role("button", name="应用")
    assert apply.is_disabled()
    assert rng.locator(".cp-range__summary").inner_text() == "未调整。"

    # 加减、直接打数字
    rng.locator("button[aria-label='开头是第几步：减一步']").click()
    assert first.input_value() == "7"
    first.fill("6")
    first.press("Tab")
    assert rng.locator(".cp-range__summary").inner_text() == "纳入第 6–7 步。已写章节不受影响，可撤销"
    assert rng.locator(".cp-range__cell--in").count() == 6
    # 打过头的数字被拉回来：不能把前一张整张吞掉（它从第 4 步起，至少留一步）
    first.fill("1")
    first.press("Tab")
    assert first.input_value() == "5"
    first.fill("6")
    first.press("Tab")

    # 拖结尾的把手：松在第 12 步那一格的右边，结尾变成 12
    handle = rng.locator("[data-handle='last']")
    target = rng.locator(".cp-range__cell").nth(11).bounding_box()
    x, y = ui_kit.center(handle)
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(target["x"] + target["width"] - 2, y, steps=5)
    page.mouse.up()
    assert final.input_value() == "12"
    assert rng.locator(".cp-range__summary").inner_text() == "纳入第 6–7 步、第 12 步。已写章节不受影响，可撤销"
    # 点格子：离哪头近挪哪头
    rng.locator(".cp-range__cell").nth(10).click()
    assert final.input_value() == "11"
    assert [
        r.inner_text().split("\n")[0]
        for r in rng.locator(".cp-range__cols > div").first.locator(".cp-range__row").all()
    ] == ["步 5", "步 6", "步 7"]
    g.shot("故事卡页_调整范围", case.locator(".g-frame"))

    apply.click()
    page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "stage-range", "stageId": "z3", "first": 6, "last": 11}
    assert case.locator(".cp-range").count() == 0
    assert case.locator(".cp-detail__head .ui-pm").inner_text().startswith("第 6–11 步")

    # 第一张的开头不能动
    case.locator(".cp-tile[data-stage='z1']").click()
    case.get_by_role("button", name="调整范围").click()
    assert case.locator("input[aria-label='开头是第几步']").is_disabled()
    assert case.locator("[data-handle='first']").is_disabled()


def test_add_a_stage_premise_expand_draft_accept(show):
    g, case = show("compose")
    page = g.page
    # ＋ 阶段卡：末尾多一张虚线卡，下半区写梗概。没写时两个按钮灰，旁边写缺什么
    assert case.locator(".cp-tile--ghost .cp-tile__no").inner_text() == "⑤"
    compose = case.locator(".cp-compose")
    expand = compose.get_by_role("button", name="AI 展开")
    assert expand.is_disabled() and compose.get_by_role("button", name="仅保存").is_disabled()
    assert compose.locator(".cp-compose__need").inner_text() == "缺少梗概：写一句话或一段话"
    compose.locator("textarea").fill("欠了一身债，和真只好去接危险的活。")
    assert compose.locator(".cp-compose__need").count() == 0
    expand.click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "stage-expand", "premise": "欠了一身债，和真只好去接危险的活。"}
    # 展开中：原文留着，四步进度；停了梗概还在
    assert compose.locator(".cp-source").inner_text() == "欠了一身债，和真只好去接危险的活。"
    assert compose.locator(".cp-progress__step--done").count() == 1
    assert compose.locator(".cp-progress__step--now").inner_text() == "划分阶段"
    compose.get_by_role("button", name="停止").click()
    g.page.wait_for_timeout(WAIT)
    assert compose.locator("textarea").input_value() == "欠了一身债，和真只好去接危险的活。"

    expand.click()
    g.page.wait_for_timeout(WAIT)
    case.locator("[data-act='finish-expand']").click()
    draft = case.locator(".cp-draft")
    assert draft.locator(".cp-compose__title").inner_text() == "草稿 · 3 张阶段卡"
    assert draft.locator(".cp-draft__where").inner_text() == "将加在 ④ 魔王军干部 之后，成为 ⑤–⑦"
    # 上面那排末尾同时出现这几张：虚线黄边、签「草稿」，而且滚到看得见
    drafts = case.locator(".cp-tile--draft")
    assert drafts.count() == 3
    assert [t.inner_text() for t in case.locator(".cp-tile--draft .cp-tile__tag").all()] == ["草稿"] * 3
    assert ui_kit.inside(drafts.last.bounding_box(), case.locator(".cp-strip__scroll").bounding_box(), slack=3)
    assert draft.locator(".cp-draftstep .cp-step__no").first.inner_text() == "步 16"
    g.shot("故事卡页_草稿", case.locator(".g-frame"))

    # 预计章数 1～12；名字、每一步都能改
    card = draft.locator(".cp-draftcard").nth(2)
    card.locator("button[aria-label='少一章']").click()
    page.wait_for_timeout(WAIT)
    assert last(g) == {
        "how": "perform",
        "type": "edit-draft-stage",
        "stageId": "d3",
        "field": "estChapters",
        "value": 1,
    }
    assert card.locator("button[aria-label='少一章']").is_disabled()
    card.locator(".cp-cellbox .ui-edit__view").first.click()
    card.locator(".cp-cellbox input").fill("听说有个新迷宫")
    card.locator(".cp-cellbox input").press("Enter")
    page.wait_for_timeout(WAIT)
    assert last(g) == {
        "how": "perform",
        "type": "edit-draft-step",
        "stepId": "ds5",
        "field": "event",
        "value": "听说有个新迷宫",
    }

    # 重新展开：能补一句要求
    draft.get_by_role("button", name="重新展开").click()
    draft.locator("input[aria-label='补充要求（可选）']").fill("再紧张一点")
    draft.get_by_role("button", name="重新展开").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g)["type"] == "stage-expand" and last(g)["ask"] == "再紧张一点"
    case.locator("[data-act='finish-expand']").click()

    # 采纳：同一处变成绿框，给「分章」「前往写作」
    case.get_by_role("button", name="采纳 3 张").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "draft-accept"}
    assert draft.locator(".cp-compose__title").inner_text() == "已采纳 3 张阶段卡"
    assert draft.locator(".cp-draftcard--ok").count() == 3
    assert case.locator(".cp-cell .cp-tile").count() == 7 and case.locator(".cp-tile--draft").count() == 0
    draft.get_by_role("button", name="分章").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "plan-chapters"}
    draft.get_by_role("button", name="前往写作 ›").click()
    assert case.locator(".cp-low").count() == 1


def test_ignoring_a_draft_puts_the_premise_back(show):
    g, case = show("draft")
    case.get_by_role("button", name="忽略").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "draft-drop"}
    assert case.locator(".cp-compose textarea").input_value().startswith("欠了一身债，冬天镇上又没有简单任务")
    assert case.locator(".cp-tile--draft").count() == 0
    case.locator(".cp-compose").get_by_role("button", name="取消").click()
    assert case.locator(".cp-low").count() == 1


def test_blank_card_starts_with_the_premise_box(show):
    g, case = show("blank")
    assert case.locator(".cp-head__name").inner_text().strip() == "新故事卡"
    assert case.locator(".cp-outline__text").inner_text() == "故事梗概？可留空，AI 将根据阶段卡自动生成。"
    assert case.locator(".cp-tile--ghost").count() == 1 and case.locator(".cp-add").count() == 0
    assert case.locator(".cp-switch").count() == 0 and case.get_by_role("button", name="升级为卷").count() == 0
    assert case.locator(".cp-compose button[aria-label='关闭']").count() == 0  # 空白卡上没有别的可看
    case.locator(".cp-compose textarea").fill("和真想躺平。")
    case.locator(".cp-compose").get_by_role("button", name="仅保存").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "stage-save", "premise": "和真想躺平。"}
    # 只存了梗概的一张：虚线、写着那句话；章和待处理是空的样子
    assert case.locator(".cp-tile--blank .cp-tile__line").inner_text() == "和真想躺平。"
    assert "未分章" in case.locator(".cp-chapters").inner_text()
    assert "现在没有。" in case.locator(".cp-inbox__empty").inner_text()
    assert case.locator(".cp-next__text").inner_text().startswith("第 1 张已有梗概")
    case.locator("[data-next='push']").click()
    assert last(g) == {"how": "act", "type": "push"}


def test_chapter_list_folds_and_opens_the_right_side_of_a_chapter(show):
    g, case = show("main")
    rows = case.locator(".cp-chrow[data-chapter]")
    assert rows.count() == 7  # 第 1–13 章折成一行，留第 14 章
    fold = case.locator(".cp-chrow--fold")
    assert fold.inner_text().split("\n") == ["✓", "第 1–13 章 · 已写", "展开 ▾"]
    fold.click()
    assert rows.count() == 20
    fold.click()
    nxt = case.locator(".cp-chrow--next")
    assert nxt.locator(".cp-chrow__side").inner_text() == "下一章"
    assert "把阿克娅关进铁笼" in nxt.locator(".cp-chrow__story").inner_text()
    assert case.locator(".cp-chrow[data-chapter='c18'] .cp-chrow__side").inner_text() == "来源：第 14 步"
    case.get_by_role("button", name="重新规划").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "plan-chapters", "replan": True}

    # 写过的先到正文，没写的先到章纲
    case.locator(".cp-chrow[data-chapter='c14']").click()
    assert case.locator(".ui-seg__opt--on").inner_text() == "正文"
    case.get_by_role("button", name="‹ 回到卡").click()
    case.locator(".cp-chrow[data-chapter='c16']").click()
    assert case.locator(".ui-seg__opt--on").inner_text() == "章纲"


def test_inbox_filters_and_each_action_runs_once(show):
    g, case = show("main")
    page = g.page
    todo = case.locator(".cp-todo")
    assert case.locator(".cp-inbox .cp-pan__head .ui-pm").inner_text() == "7 条"  # 优化建议不算
    assert case.locator(".cp-head__todo").inner_text().strip() == "待处理 7 件 ›"
    assert todo.count() == 8 and todo.last.locator(".cp-todo__kind").inner_text() == "建议"
    assert [t.inner_text() for t in case.locator(".cp-filter").all()] == [
        "全部",
        "待决定",
        "问题",
        "待入库",
        "报错",
        "建议",
    ]

    case.locator(".cp-filter", has_text="问题").click()
    assert todo.count() == 1
    case.get_by_role("button", name="再审一轮").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "review-again"}
    todo.locator(".cp-todo__title--link").click()
    assert last(g) == {"how": "go", "value": "step:s14"}
    todo.locator(".cp-todo__talk").click()
    assert last(g) == {"how": "act", "type": "discuss", "id": "i3"}

    # 点按钮：立刻变灰、不能点第二次；做完这一行消失，件数跟着少
    button = todo.get_by_role("button", name="解决")
    button.click()
    assert todo.locator(".cp-todo__acts").inner_text() == "正在处理…"
    assert todo.locator(".cp-todo__acts button").count() == 0
    page.wait_for_timeout(WAIT)
    assert [a for a in acts(g) if a.get("type") == "inbox"] == [
        {"how": "perform", "type": "inbox", "id": "i3", "answer": {"key": "yes"}}
    ]
    assert case.locator(".cp-inbox__empty").inner_text() == "这一类现在没有。"
    assert case.locator(".cp-head__todo").inner_text().strip() == "待处理 6 件 ›"

    # 批量的一条在这里是一样一行：处理一样只带那一样
    case.locator(".cp-filter", has_text="待入库").click()
    assert [t.inner_text() for t in case.locator(".cp-todo__title").all()] == ["窃盗", "飞行高丽菜", "维兹"]
    todo.nth(1).get_by_role("button", name="采纳").click()
    page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "inbox", "id": "i4", "answer": {"key": "yes", "picks": ["p2"]}}
    assert [t.inner_text() for t in case.locator(".cp-todo__title").all()] == ["窃盗", "维兹"]


def test_chapter_view_process_text_and_outline(show):
    g, case = show("chapter-checking")
    assert [n.inner_text() for n in case.locator(".cp-num").all()] == ["13", "14", "15", "16", "17"]
    assert case.locator(".cp-num--cur").inner_text() == "15"
    assert case.locator(".cp-srcbar__step").inner_text().split("\n")[0] == "第 12 步"
    # 写章过程：一行小字，默认收着；点了展开四段里做到的那几段，正在做的标「进行中」
    line = case.locator(".cp-process__line")
    assert line.inner_text() == "正在检查有没有前后矛盾"
    assert case.locator(".cp-process__body").count() == 0
    line.click()
    assert [s.get_attribute("data-sec") for s in case.locator(".cp-process__sec").all()] == [
        "thought",
        "wrote",
        "found",
    ]
    assert case.locator(".cp-process__sec[data-sec='found'] b").inner_text() == "查进行中"
    assert (
        case.locator(".cp-cursor").count() == 0 and case.locator(".cp-caps").count() == 0
    )  # 正在检查：不能改，也没有打字光标
    assert case.locator(".cp-next__text").inner_text().startswith("第 15 章 · 正在检查")
    assert case.locator(".cp-next button").count() == 0
    g.shot("故事卡页_写章过程", case.locator(".g-frame"))
    line.click()
    assert case.locator(".cp-process__body").count() == 0


def test_chapter_text_can_be_quoted_and_edited_paragraph_by_paragraph(show):
    g, case = show("chapter")
    page = g.page
    assert case.locator(".cp-sheet__status").inner_text() == "进行中 · 1,180 字"
    assert case.locator(".cp-process__line").inner_text() == "想好了，生成中断"
    assert case.locator(".cp-text__foot").inner_text() == "正文在此中断，可继续生成。"
    para = case.locator(".cp-para[data-para='1']")
    para.hover()
    para.locator(".cp-cap", has_text="引用").click()
    assert last(g)["type"] == "quote" and last(g)["index"] == 1 and last(g)["chapterId"] == "c15"
    para.hover()
    para.locator(".cp-cap", has_text="批注").click()
    assert last(g)["type"] == "annotate"
    para.hover()
    para.locator(".cp-cap", has_text="修改").click()
    area = case.locator(".cp-text__edit textarea")
    area.fill("湖水清得见底。")
    case.locator(".cp-text__edit").get_by_role("button", name="保存").click()
    page.wait_for_timeout(WAIT)
    assert last(g) == {
        "how": "perform",
        "type": "edit-paragraph",
        "chapterId": "c15",
        "index": 1,
        "before": "湖水清得能看见底。阿克娅蹲在铁笼里，一边哭一边净化，哭声隔着半个湖都听得见。",
        "value": "湖水清得见底。",
    }
    assert case.locator(".cp-para[data-para='1']").inner_text() == "湖水清得见底。"

    # 底条：没写完 → 继续生成，另给「重写这一章」
    assert [b.inner_text() for b in case.locator(".cp-next button").all()] == ["重写这一章", "继续生成"]
    case.locator("[data-next='resume']").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "resume-chapter", "chapterId": "c15"}

    # 改章名；换章；出处条点了回卡上展开那一段
    case.locator(".cp-sheet button[aria-label='改名']").click()
    box = case.locator(".cp-sheet__rename input")
    box.fill("魔剑的主人")
    box.press("Enter")
    page.wait_for_timeout(WAIT)
    assert case.locator(".cp-sheet__name").inner_text() == "魔剑的主人"
    case.locator("button[aria-label='前一章']").click()
    assert case.locator(".cp-num--cur").inner_text() == "14"
    case.locator(".cp-srcbar__stage").click()
    assert case.locator(".cp-detail .cp-sno").inner_text() == "④"


def test_chapter_outline_is_one_editable_text_with_computed_lists(show):
    g, case = show("chapter-done")
    page = g.page
    outline = case.locator(".cp-co")
    assert outline.locator(".cp-co__story").count() == 1  # 一段能直接改的文字，不拆成「本章功能」「章末情形」
    outline.locator(".cp-co__story").click()
    area = outline.locator("textarea")
    area.fill("第一句写这一章要做到什么。\n然后按先后写。")
    outline.get_by_role("button", name="保存").click()
    page.wait_for_timeout(WAIT)
    assert last(g) == {
        "how": "perform",
        "type": "edit-chapter",
        "chapterId": "c14",
        "field": "story",
        "value": "第一句写这一章要做到什么。\n然后按先后写。",
    }
    assert outline.locator(".cp-co__storytext").inner_text() == "第一句写这一章要做到什么。\n然后按先后写。"

    outline.locator(".cp-co__chips .ui-cap2").first.click()
    assert last(g) == {"how": "go", "value": "person:e1"}
    # 技巧：点一个原地展开做法；只有名字的旧章不能展开
    techs = outline.locator(".cp-tech")
    techs.first.locator("button").click()
    assert "前两段只写御剑看见了什么" in techs.first.locator(".cp-tech__how").inner_text()
    assert techs.nth(2).locator("button").count() == 0
    # 交给 AI 的材料：默认折着，点一项跳过去
    assert outline.locator(".cp-kv").count() == 0
    outline.locator(".cp-fold__head").click()
    assert outline.locator(".cp-kv").count() == 5
    outline.locator("button.cp-kv").nth(1).click()
    assert last(g) == {"how": "go", "value": "stage:z4"}

    case.locator(".ui-seg__opt", has_text="正文").click()
    assert case.locator(".cp-process__line").inner_text() == "想了 2 分钟，改了 3 处"
    case.locator(".cp-process__line").click()
    changed = case.locator(".cp-process__sec[data-sec='changed'] .cp-process__item")
    assert changed.count() == 3
    assert changed.first.locator("q").all_inner_texts() == ["湖水还是浑的", "湖水已经清了"]


def test_unwritten_chapter_and_loading_and_error_states(show):
    g, case = show("chapter-none")
    assert "本章未写。写完后，用到的技巧列在这里。" in case.locator(".cp-co").inner_text()
    assert case.locator(".cp-next__text").inner_text() == "第 16 章未写"
    case.locator("[data-next='write']").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "write-chapter", "chapterId": "c16"}
    case.locator(".ui-seg__opt", has_text="正文").click()
    assert case.locator(".cp-text__foot").inner_text() == "本章未写。"

    g, case = show("chapter-loading")
    assert case.locator(".cp-sheet .ui-state__dots").count() == 1
    g, case = show("chapter-error")
    case.locator(".cp-sheet").get_by_role("button", name="重试").click()
    assert last(g) == {"how": "act", "type": "reload-chapter", "chapterId": "c14"}
    g, case = show("loading")
    assert case.locator(".cp__state .ui-state__dots").count() == 1 and case.locator(".cp-next").count() == 0
    g, case = show("error")
    case.get_by_role("button", name="重试").click()
    assert last(g)["how"] == "retry"


def test_next_bar_goes_to_the_outline_first_then_writes(show):
    g, case = show("main")
    assert case.locator(".cp-next__text").inner_text().split("\n") == ["写第 15 章「魔剑勇者」", "· 来源：第 12 步"]
    case.locator("[data-next='open-next']").click()
    # 先跳到那一章的章纲，再点「写这一章」才开写
    assert case.locator(".cp-sheet__name").inner_text() == "魔剑勇者"
    assert case.locator(".ui-seg__opt--on").inner_text() == "章纲"
    assert [a for a in acts(g) if a.get("type") == "write-chapter"] == []
    case.locator("[data-next='write']").click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "write-chapter", "chapterId": "c15"}


def test_adjust_direction_form_on_the_route_map(show):
    g, case = show("route")
    # 点一条没选的选项的「切换」：右侧换成表单，新的选择已填好；缺原因时不能提交
    case.locator("button.rt-opt", has_text="让阿克娅去讨钱").click()
    form = case.locator(".cp-form")
    assert form.locator(".rt-panel__no").inner_text() == "第 1 步 · 调整走向"
    assert form.locator("textarea").first.input_value() == "让阿克娅去讨钱"
    submit = form.get_by_role("button", name="重新推演")
    assert submit.is_disabled()
    assert form.locator(".fm-need").inner_text() == "缺少「原因」"
    # 默认接回原剧情：最近能接回的是隔一步的第 3 步；图上那一段铺淡黄底
    assert form.locator(".cp-form__at").inner_text().startswith("第 3 步")
    assert case.locator(".rt-redo-flag").inner_text() == "这一段重推 · 1 步"
    assert form.locator("button[aria-label='接回早一点']").is_disabled()
    form.locator("button[aria-label='接回晚一点']").click()
    assert form.locator(".cp-form__at").inner_text().startswith("第 4 步")
    assert case.locator(".rt-redo-flag").inner_text() == "这一段重推 · 2 步"
    assert "将重新推演 2 步，其中 2 步已写成章，正文不会自动修改。" in form.inner_text()
    g.shot("故事卡页_调整走向", case.locator(".g-frame"))
    form.locator(".ui-seg__opt", has_text="重新推演后续").click()
    assert "将重新推演 14 步" in form.inner_text()
    form.locator(".ui-seg__opt", has_text="接回原剧情").click()

    form.locator("textarea").nth(1).fill("让她出点力")
    submit.click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {
        "how": "perform",
        "type": "repush",
        "stepId": "s1",
        "choice": "让阿克娅去讨钱",
        "reason": "让她出点力",
        "rejoinStepId": "s3",
    }
    assert case.locator(".cp-form").count() == 0 and case.locator(".rt-redo-flag").count() == 0

    # 添加选项：新的选择是空的；取消回到这一步
    case.locator("button.rt-opt--new").click()
    assert case.locator(".cp-form textarea").first.input_value() == ""
    case.locator(".cp-form").get_by_role("button", name="取消").click()
    assert case.locator(".rt-panel__no").inner_text() == "第 1 步"


def test_insert_event_form_on_the_route_map(show):
    g, case = show("route")
    page = g.page
    case.locator(".rt-panel").get_by_role("button", name="＋ 在此插入变故").click()
    form = case.locator(".cp-form")
    assert form.locator(".rt-panel__head .ui-pm").inner_text() == "插在第 1 步后面"
    ai = form.get_by_role("button", name="AI 生成选项")
    submit = form.get_by_role("button", name="插入")
    assert ai.is_disabled() and submit.is_disabled()
    form.locator("textarea").first.fill("阿克娅掉进湖里")
    ai.click()
    page.wait_for_timeout(WAIT)
    options = form.locator(".rt-opt--ai")
    assert options.count() == 3
    options.nth(1).click()
    assert form.locator("textarea").nth(1).input_value() == "回镇上搬救兵"
    form.locator("textarea").nth(1).fill("回镇上搬救兵，顺便吃个饭")  # 点了填进去还能改
    g.shot("故事卡页_插入变故", case.locator(".g-frame"))
    submit.click()
    g.page.wait_for_timeout(WAIT)
    assert last(g) == {
        "how": "perform",
        "type": "insert-event",
        "afterStepId": "s1",
        "event": "阿克娅掉进湖里",
        "choice": "回镇上搬救兵，顺便吃个饭",
    }
    assert case.locator(".cp-form").count() == 0


def test_route_map_opens_by_itself_when_ai_starts_pushing(show):
    _, case = show("review")
    assert case.locator(".ui-kd", has_text="AI 推演 · 待确认").count() == 1
    assert case.locator(".cp-tile__tag").all_inner_texts() == ["AI 重写 · 待确认", "待检查"]
    assert case.locator(".cp-tile__meta").first.inner_text() == "①\n3 步"
    assert case.locator(".rt-mini").count() == 1
    assert case.locator(".cp-next__text").inner_text().startswith("有 7 件待处理")
    assert case.locator(".cp-next button").all_inner_texts() == ["规划章节"]
    case.locator("[data-act='start-push']").click()
    assert case.locator(".rt-card").count() == 1
    assert case.locator(".cp-next__text").inner_text().startswith("AI 正在推演")
    assert case.locator(".cp-next .cp-gold").count() == 1


def test_many_stages_scroll_sideways_and_long_text_stays_inside(show):
    g, case = show("many")
    page = g.page
    scroller = case.locator(".cp-strip__scroll")
    assert case.locator(".cp-cell .cp-tile").count() == 12
    assert case.locator(".cp-tile__no").nth(9).inner_text() == "⑩"
    wide, seen = scroller.evaluate("(e) => [e.scrollWidth, e.clientWidth]")
    assert wide > seen
    # 滚轮改成横滚
    page.mouse.move(*ui_kit.center(scroller))
    page.mouse.wheel(0, 300)
    page.wait_for_timeout(100)
    assert scroller.evaluate("(e) => e.scrollLeft") > 0
    assert case.locator(".cp-todo").count() == 30
    assert fits(page, "[data-case='many'] .g-frame", "[data-case='many'] .cp-next")
    # 点最后一张：滚到看得见
    last_tile = case.locator(".cp-tile[data-stage='m11']")
    scroller.evaluate("(e) => (e.scrollLeft = e.scrollWidth)")
    last_tile.click()
    scroller.evaluate("(e) => (e.scrollLeft = 0)")
    case.locator(".cp-tile[data-stage='m0']").click()
    case.locator(".cp-detail button[aria-label='收起这张阶段卡']").click()
    g, case = show("many-chapter")
    assert case.locator(".cp-para").count() == 60
    assert fits(g.page, "[data-case='many-chapter'] .g-frame", "[data-case='many-chapter'] .cp-next")


def test_writing_process_says_what_ai_is_doing(show):
    _, case = show("small")
    assert [p.locator(".cp-process__line").inner_text() for p in case.locator("[data-process]").all()] == [
        "正在想这一章怎么写",
        "正在检查有没有前后矛盾",
        "正在修改 3 处",
        "想好了，生成中断",
        "想了 2 分钟，改了 3 处",
        "想了 2 分钟，没有改动",
    ]


# ---- 没存的字不丢 ----


def unsaved(g) -> bool:
    return g.page.evaluate("import('/frontend/js/ui/drafts.js').then((m) => m.hasDrafts())")


def test_text_stays_with_its_own_card_when_the_card_is_switched(show):
    """换了卡：旧卡的字不出现在新卡的框里、更存不进去；换回来还在。"""
    g, case = show("compose")
    page = g.page
    box = case.locator(".cp-compose textarea")
    box.fill("第一张卡写到一半的梗概")
    case.locator(".cp-outline__text").hover()
    case.locator(".cp-outline .cp-cap", has_text="修改").click()
    case.locator(".cp-outline__edit textarea").fill("第一张卡改到一半的卡纲")
    assert unsaved(g)

    case.locator("[data-act='other-card']").click()
    assert case.locator(".cp-head__name").inner_text().strip() == "新故事卡"
    assert case.locator(".cp-outline__edit").count() == 0
    assert box.input_value() == ""
    box.fill("第二张卡的梗概")
    case.locator(".cp-compose").get_by_role("button", name="仅保存").click()
    page.wait_for_timeout(WAIT)
    assert last(g) == {"how": "perform", "type": "stage-save", "premise": "第二张卡的梗概"}

    case.locator("[data-act='first-card']").click()
    case.locator(".cp-add").click()
    assert case.locator(".cp-outline__edit textarea").input_value() == "第一张卡改到一半的卡纲"
    assert box.input_value() == "第一张卡写到一半的梗概"
    # 存上了、取消了，就都清掉
    case.locator(".cp-outline__edit").get_by_role("button", name="取消").click()
    case.locator(".cp-compose").get_by_role("button", name="取消").click()
    assert not unsaved(g)


def test_failed_save_stays_on_its_own_stage(show):
    """改 ② 的介绍没存上，换到 ③：框里不是 ② 的字；回到 ② 字和原因都还在。"""
    g, case = show("stage")
    page = g.page
    case.locator(".cp-aside__intro").click()
    area = case.locator(".cp-aside__intro textarea")
    area.fill("改到一半的介绍")
    page.evaluate("window.__failNext = '保存失败：磁盘满了。'")
    case.locator(".cp-tile[data-stage='z3']").click()  # 点别处就存，存不上
    page.wait_for_timeout(WAIT)
    assert last(g)["stageId"] == "z2"
    assert area.count() == 0 and "磁盘满了" not in case.locator(".cp-aside").inner_text()
    case.locator(".cp-tile[data-stage='z2']").click()
    assert area.input_value() == "改到一半的介绍"
    assert case.locator(".cp-aside__intro .ui-edit__err").inner_text() == "保存失败：磁盘满了。"


def test_half_filled_route_forms_survive_closing_the_map(show):
    g, case = show("route")
    case.locator(".rt-panel").get_by_role("button", name="＋ 在此插入变故").click()
    form = case.locator(".cp-form")
    form.locator("textarea").first.fill("阿克娅掉进湖里")
    case.locator(".rt-card button[aria-label='收起剧情路线图']").click()
    assert form.count() == 0 and unsaved(g)
    case.locator(".rt-mini .ui-lk").click()
    assert form.locator("textarea").first.input_value() == "阿克娅掉进湖里"
    form.get_by_role("button", name="取消").click()

    # 调整走向写到一半，去看别的步再回来
    case.locator("button.rt-opt", has_text="让阿克娅去讨钱").click()
    form.locator("textarea").nth(1).fill("写到一半的原因")
    case.locator(".rt-card button[aria-label='收起剧情路线图']").click()
    case.locator(".rt-mini .ui-lk").click()
    assert form.locator("textarea").nth(1).input_value() == "写到一半的原因"


def test_page_warns_before_closing_only_when_something_is_unsaved(show):
    g, case = show("compose")
    blocked = """() => { const e = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(e); return e.defaultPrevented; }"""
    assert g.page.evaluate(blocked) is False
    case.locator(".cp-compose textarea").fill("写到一半")
    assert g.page.evaluate(blocked) is True
    case.locator(".cp-compose").get_by_role("button", name="取消").click()
    assert g.page.evaluate(blocked) is False


# ---- 要等结果的动作 ----


def test_actions_run_once_and_say_why_they_failed(show):
    g, case = show("main")
    page = g.page
    # 底条：连点只发一次，等的时候变灰
    case.locator("[data-next='open-next']").click()
    write = case.locator("[data-next='write']")
    assert ui_kit.greys_out(write, clicks=2)
    page.wait_for_timeout(WAIT)
    assert [a["type"] for a in acts(g) if a["how"] == "perform"] == ["write-chapter"]
    page.evaluate("window.__failNext = '这一章正在被别的任务使用。'")
    write.click()
    page.wait_for_timeout(WAIT)
    assert case.locator(".cp-next [role='alert']").inner_text() == "这一章正在被别的任务使用。"
    assert not write.is_disabled()


def test_a_failed_repush_keeps_the_form_and_a_failed_expand_keeps_the_text(show):
    g, case = show("route")
    case.locator("button.rt-opt", has_text="让阿克娅去讨钱").click()
    form = case.locator(".cp-form")
    form.locator("textarea").nth(1).fill("让她出点力")
    g.page.evaluate("window.__failNext = '推演没有开始：模型没连上。'")
    form.get_by_role("button", name="重新推演", exact=True).last.click()
    g.page.wait_for_timeout(WAIT)
    assert form.locator("[role='alert']").inner_text() == "推演没有开始：模型没连上。"
    assert form.locator("textarea").nth(1).input_value() == "让她出点力"

    g, case = show("compose")
    case.locator(".cp-compose textarea").fill("一段梗概")
    g.page.evaluate("window.__failNext = '展开没有开始：模型没连上。'")
    case.locator(".cp-compose").get_by_role("button", name="AI 展开").click()
    g.page.wait_for_timeout(WAIT)
    assert case.locator(".cp-compose [role='alert']").inner_text() == "展开没有开始：模型没连上。"
    assert case.locator(".cp-compose textarea").input_value() == "一段梗概"


def test_a_failed_line_change_on_the_map_is_reported_there(show):
    g, case = show("route")
    g.page.evaluate("window.__failNext = '没有换成：这条线已经删除。'")
    case.locator(".rt-panel .ui-linechip--pill", has_text="欠债线").click()
    g.page.wait_for_timeout(WAIT)
    assert case.locator(".rt-card .ui-notice span").inner_text() == "没有换成：这条线已经删除。"


# ---- AI 开推时 ----


def test_a_typing_author_is_not_pulled_away_when_ai_starts_pushing(show):
    _, case = show("review")
    case.locator(".cp-tile[data-stage='z2']").click()
    case.locator(".cp-aside__intro").click()
    area = case.locator(".cp-aside__intro textarea")
    area.fill("正在写的介绍")
    # 演示按钮会抢走焦点，所以直接改数据
    case.locator("[data-act='start-push']").evaluate("(b) => b.click()")
    assert case.locator(".rt-card").count() == 0
    assert area.input_value() == "正在写的介绍" and area.evaluate("(e) => e === document.activeElement")
    assert case.locator(".cp-switch .ui-kd").inner_text() == "推演中"


# ---- 小处 ----


def test_the_last_step_line_menu_is_not_cut_off(show):
    _, case = show("stage")
    steps = case.locator(".cp-step")
    steps.last.scroll_into_view_if_needed()
    steps.last.hover()
    steps.last.locator(".cp-step__line").click()
    menu = steps.last.locator(".ui-pop")
    ui_kit.settle(case.page)
    assert ui_kit.inside(menu.bounding_box(), case.locator(".cp-steps").bounding_box(), slack=2)
    case.page.keyboard.press("Escape")  # 开着的小窗盖住下面的字，会被量成重叠


def test_merged_view_flags_do_not_overlap(show):
    g, case = show("many")
    case.get_by_role("button", name="合并视图").click()
    g.page.wait_for_timeout(700)
    boxes = [f.bounding_box() for f in case.locator(".cp-flag").all()]
    assert len(boxes) > 3
    assert all(a["x"] + a["width"] <= b["x"] + 0.5 for a, b in pairwise(boxes))


def test_a_late_chapter_is_not_shown_under_another_title(show):
    _, case = show("chapter")
    case.locator("button[aria-label='前一章']").click()  # 演示页给的内容还是第 15 章的
    assert case.locator(".cp-num--cur").inner_text() == "14"
    assert case.locator(".cp-para").count() == 0 and case.locator(".cp-sheet .ui-state__dots").count() == 1
