"""故事卡页的中间内容区（frontend/js/cardpage）：用无头浏览器打开 tests/ui_gallery_cardpage，1600 和 1280 两种窗口宽各跑一遍
（1280 宽时整页缩放 0.8，拿鼠标位置定位的地方算错了会在这里露出来）。

开页面、抓报错、量出框的办法和界面底座共用（ui_kit.py）。
设了环境变量 UI_GALLERY_SHOTS=<文件夹> 就把各种情况的截图存进去。
"""

import json

import pytest
import ui_kit

pytest.importorskip("playwright.sync_api")

PAGE = "/tests/ui_gallery_cardpage/"
CASES = 35  # 演示页上一共摆了几种情况
WAIT = 260  # 演示页里「等结果」的动作 120 毫秒后才有结果
FAILED = "保存失败：连不上本机服务。"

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


def did(g) -> dict:
    """等结果回来，返回交出去的那个动作。"""
    g.page.wait_for_timeout(WAIT)
    return {k: v for k, v in last(g).items() if k != "how"}


def button(where, name: str, exact=True):
    return where.get_by_role("button", name=name, exact=exact)


def test_every_case_renders_and_the_fixed_frame_holds(show):
    g, _ = show()
    page = g.page
    assert page.locator("[data-case]").count() == CASES
    # 页头、卡纲、路线图、下半块都在框里，下半块至少还剩得下几行
    squeezed = page.evaluate(
        """() => [...document.querySelectorAll(".g-frame")].filter((f) => {
          const cp = f.querySelector(".cp"), low = f.querySelector(".cp-low");
          return cp.scrollHeight - cp.clientHeight > 1 || cp.scrollWidth - cp.clientWidth > 1 || (low && low.clientHeight < 200);
        }).map((f) => f.closest("[data-case]").dataset.case)"""
    )
    assert squeezed == []
    for name in (
        "empty",
        "main",
        "people",
        "inbox",
        "review",
        "review-running",
        "review-stopped",
        "review-old",
        "review-held",
        "read",
        "read-diff",
        "writing",
        "broken",
        "finished",
        "long",
    ):
        g.shot("故事卡页_" + name, page.locator(f"[data-case='{name}'] .g-frame"))


def test_header_menu_switches_cards_renames_and_says_how_far_it_is(show):
    g, case = show("main")
    head = case.locator(".cp-head")
    assert head.locator(".cp-head__status").inner_text() == "写作中 · 已写 26 章"
    assert button(head, "上一张故事卡").is_disabled()

    # 点卡名：换卡、新建、改名、删除都在这一个菜单里
    head.locator(".cp-head__name").click()
    menu = case.locator(".cp-head .ui-pop")
    assert [r.inner_text() for r in menu.locator(".cp-head__cards .ui-row").all()] == [
        "没有领地的英雄",
        "故事二",
        "蓝星的集市",
    ]
    ui_kit.settle(g.page)
    assert ui_kit.inside(menu.bounding_box(), case.locator(".g-frame").bounding_box(), slack=2)
    menu.get_by_text("蓝星的集市").click()
    assert last(g) == {"how": "go", "value": "card:k3"}
    for name, type_ in (("＋ 新建故事卡", "new-card"), ("删除这张故事卡", "remove-card")):
        head.locator(".cp-head__name").click()
        button(menu, name).click()
        assert last(g) == {"how": "act", "type": type_}
    assert menu.count() == 0

    # 改名：存上了才收起输入框；失败留在输入框里，原因写在旁边
    head.locator("button[aria-label='改名']").click()
    box = head.locator("input")
    box.fill("改错了的名字")
    box.press("Enter")
    g.page.wait_for_timeout(WAIT)
    assert head.locator(".ui-edit__err").inner_text() == FAILED
    box.fill("流民也是英雄")
    box.press("Enter")
    assert did(g) == {"type": "edit-card", "field": "name", "value": "流民也是英雄"}
    assert head.locator(".cp-head__name").inner_text().strip() == "流民也是英雄"

    # 等你定几件：页头、页签上是同一个数，点了去看
    assert head.locator(".cp-head__todo").inner_text() == "等你定 3 件"
    assert case.locator(".cp-badge").inner_text() == "3"
    head.locator(".cp-head__todo").click()
    assert case.get_by_role("tab", name="审核").get_attribute("aria-selected") == "true"
    button(head, "收起内容区").click()
    assert last(g)["how"] == "close"


def test_outline_is_one_line_opens_over_the_map_and_edits(show):
    g, case = show("main")
    kg, lower = case.locator(".cp-kg"), case.locator(".cp-low")
    before = lower.bounding_box()
    button(kg, "展开").click()
    full = kg.locator(".cp-kg__full")
    assert "藏着的本事也再藏不住" in full.locator(".cp-kg__body").inner_text()
    assert lower.bounding_box() == before  # 盖在图上，不挤动别的
    # 想看的场景：写过的划掉
    scenes = full.locator(".cp-kg__scene")
    lined = [s.evaluate("(e) => getComputedStyle(e).textDecorationLine") for s in scenes.all()]
    assert lined == ["line-through", "line-through", "none"]
    g.shot("故事卡页_卡纲展开", case.locator(".g-frame"))
    case.locator(".cp-head__status").click()  # 点外面收起
    assert full.count() == 0

    button(kg, "修改").click()
    area = full.locator("textarea")
    area.fill("写错了")
    button(full, "保存").click()
    g.page.wait_for_timeout(WAIT)
    assert full.locator("[role=alert]").inner_text() == FAILED
    case.locator(".cp-head__status").click()
    assert area.input_value() == "写错了"  # 没存的字，点外面不收
    button(full, "取消").click()
    assert "人人穿越来当领主" in full.locator(".cp-kg__body").inner_text()
    button(full, "修改").click()
    area.fill("一段新的卡纲。")
    button(full, "保存").click()
    assert did(g) == {"type": "edit-card", "field": "premise", "value": "一段新的卡纲。"}
    # 没写过的场景能改、能删、能加；写过的只看
    assert full.locator(".cp-kg__scene--used button").count() == 0
    button(full, "藏着的本事当众露出来").click()
    line = full.locator(".cp-kg__sceneedit input")
    line.fill("藏着的本事被同伴撞见")
    line.press("Enter")
    texts = did(g)["value"]
    assert texts[2:] == ["藏着的本事被同伴撞见"] and len(texts) == 3  # 写过的原样带着
    button(full, "＋ 加一个").click()
    line.fill("藏着的本事被同伴撞见")
    assert button(full, "保存").is_disabled() and "已经有这个场景了" in full.inner_text()
    line.fill("写错了")
    line.press("Enter")
    g.page.wait_for_timeout(WAIT)
    assert full.locator("[role=alert]").inner_text() == FAILED and line.input_value() == "写错了"
    line.fill("雨里收摊")
    button(full, "保存").click()
    assert did(g)["value"][-1] == "雨里收摊"
    button(full, "去掉「雨里收摊」").click()
    assert len(did(g)["value"]) == 3
    button(full, "收起").click()
    assert kg.locator(".cp-kg__text").inner_text() == "一段新的卡纲。"
    button(kg, "升级为卷").click()
    assert last(g) == {"how": "act", "type": "promote-ask"}


def test_an_empty_card_has_one_way_forward(show):
    g, case = show("empty")
    assert case.locator(".cp-head__status").inner_text() == "还没开始"
    assert button(case, "升级为卷").count() == 0
    assert "还没有章节" in case.locator(".cp-empty").inner_text()
    case.locator(".sr-first").click()
    assert did(g) == {"type": "next"}
    case.get_by_role("tab", name="人物与伏笔").click()
    assert case.locator(".cp-empty b").all_inner_texts() == ["还没有伏笔", "还没有人物"]


def test_chapter_list_groups_by_stage_and_ends_with_the_next_thing(show):
    g, case = show("main")
    rows = case.locator(".cp-row[data-chapter]")
    assert rows.count() == 26
    assert [t.split("\n")[0] for t in case.locator(".cp-grp__head b").all_inner_texts()] == [
        "① 流民营地",
        "② 精灵村",
        "③ 领地考核",
    ]
    # 一打开停在最后写的地方
    follow = case.locator("[data-next=chapter]")
    assert ui_kit.inside(follow.bounding_box(), case.locator(".cp-list").bounding_box(), slack=2)
    button(follow, "定第 27 章").click()
    assert did(g) == {"type": "next"}
    # 阶段能收起
    button(case.locator(".cp-grp").nth(1), "② 精灵村", exact=False).click()
    assert rows.count() == 9
    turning = case.locator("[data-chapter=c5].cp-row")
    turning.scroll_into_view_if_needed()
    assert turning.locator(".cp-tag").inner_text() == "转折点"

    g, case = show("stage-done")
    button(case.locator("[data-next=stage]"), "定下一张阶段卡").click()
    assert did(g) == {"type": "next"}

    # 定好了还没写的一章：能写，能不要；前面还有没写的，不出「定下一章」
    g, case = show("planned")
    assert case.locator("[data-next]").count() == 0
    row = case.locator("[data-chapter=c27].cp-row")
    button(row, "删除").click()
    assert did(g) == {"type": "remove-chapter", "chapterId": "c27"}
    button(row, "写这一章").click()
    assert did(g) == {"type": "write-chapter", "chapterId": "c27"}

    # 几十章：前面的阶段先收着；整张写完就没有「下一步」那一行
    _, case = show("long")
    assert case.locator(".cp-row[data-chapter]").count() == 13
    _, case = show("finished")
    assert case.locator("[data-next]").count() == 0
    assert case.locator(".cp-head__status").inner_text() == "已写完 · 48 章"


def test_a_chapter_opens_in_place_and_the_map_gets_low(show):
    g, case = show("main")
    case.locator("[data-chapter=c22].cp-row").click()
    reader = case.locator(".cp-read")
    assert reader.locator("h2").inner_text() == "修女来投"
    assert case.get_by_role("radio", name="压矮").get_attribute("aria-checked") == "true"
    assert case.locator(".sr-low__word").inner_text() == "在看第 22 章"
    assert reader.locator(".cp-num").all_inner_texts() == ["20", "21", "22", "23", "24"]
    button(reader, "下一章").click()
    assert reader.locator("h2").inner_text() == "全村聚餐"
    # 回到清单：停在刚看过的那一章，图也回到大图
    button(reader, "‹ 章节").click()
    row = case.locator("[data-chapter=c23].cp-row")
    assert "cp-row--at" in row.get_attribute("class")
    assert ui_kit.inside(row.bounding_box(), case.locator(".cp-list").bounding_box(), slack=2)
    assert case.locator(".sr-map").count() == 1


def test_what_this_chapter_is_about_can_be_read_changed_and_rewritten(show):
    g, case = show("read")
    brief = case.locator(".cp-brief")
    assert "关系修女伊芙琳来投" in brief.inner_text().replace(" ", "")
    assert button(brief, "按此重写正文").count() == 0
    brief.locator(".cp-brief__line").click()
    area = brief.locator("textarea")
    assert area.input_value().startswith("修女伊芙琳傍晚找上门")
    assert button(brief, "按此重写正文").count() == 0  # 没改过不出现
    area.fill("写错了的一段")
    button(brief, "保存").click()
    g.page.wait_for_timeout(WAIT)
    assert brief.locator("[role=alert]").inner_text() == FAILED and area.input_value() == "写错了的一段"
    area.fill("她只待了一夜。")
    button(brief, "按此重写正文").click()
    assert did(g) == {"type": "rewrite-chapter", "chapterId": "c22", "story": "她只待了一夜。"}

    # 写章过程收成一行，点开看
    line = case.locator(".cp-process__line")
    assert "写这一章时 AI 做了什么" in line.inner_text()
    line.click()
    assert case.locator(".cp-process__sec b").all_inner_texts() == ["想", "写", "查", "改"]


def test_the_little_edit_button_never_covers_the_words(show):
    for name in ("read", "narrow"):
        g, case = show(name)
        if name == "narrow":
            case.locator(".cp-row[data-chapter]").first.click()
            continue
        para = case.locator("p.cp-para").first
        para.hover()
        words, op = para.bounding_box(), para.locator(".cp-para__op").bounding_box()
        assert op["x"] >= words["x"] + words["width"] - 1
        assert ui_kit.inside(op, case.locator(".cp-read__body").bounding_box(), slack=1)


def test_an_opinion_on_a_few_words_is_seen_before_and_after_then_decided(show):
    g, case = show("read")
    para = case.locator(".cp-para").nth(1)
    # 选中几个字：旁边浮出「修改这一段」
    para.scroll_into_view_if_needed()
    box = para.bounding_box()
    scale = g.page.evaluate("Number(getComputedStyle(document.documentElement).zoom) || 1")
    y = box["y"] + 14 * scale
    g.page.mouse.move(box["x"] + 60 * scale, y)
    g.page.mouse.down()
    g.page.mouse.move(box["x"] + 180 * scale, y, steps=4)
    g.page.mouse.up()
    pick = case.locator(".cp-pick")
    assert abs(ui_kit.center(pick)[0] - (box["x"] + 120 * scale)) < 14 * scale
    pick.click()
    quote = case.locator(".cp-op__quote").inner_text()
    assert quote and quote in para.inner_text()
    area = case.locator(".cp-op textarea")
    area.fill("压短一点")
    area.press("Enter")
    sent = did(g)
    assert (sent["type"], sent["index"], sent["text"]) == ("opinion", 1, f"针对「{quote}」：压短一点")
    assert case.locator(".cp-op--wait").count() == 1
    assert button(case, "编辑正文").is_disabled()

    # 改好了：改前改后摆在那一段下面，写着他刚才的意见
    g.page.evaluate("window.__scenes.read.revised()")
    diff = case.locator(".cp-diff")
    assert "压短一点" in diff.locator(".cp-diff__said").inner_text()
    g.shot("故事卡页_改前改后", case.locator(".g-frame"))
    button(diff, "重新修改").click()
    assert did(g) == {"type": "inbox", "id": "rework:7", "answer": {"key": "no"}}
    assert "压短一点" in case.locator(".cp-op textarea").input_value()  # 上一次的意见放回来接着改
    button(case.locator(".cp-op"), "取消").click()

    g, case = show("read-diff")
    button(case, "采用").click()
    assert did(g) == {"type": "inbox", "id": "rework:7", "answer": {"key": "yes"}}
    assert case.locator(".cp-diff").count() == 0


def test_editing_the_whole_text_only_sends_what_changed(show):
    g, case = show("read")
    top = case.locator(".cp-read__top")
    assert button(top, "删除这一章").count() == 0
    button(top, "编辑正文").click()
    areas = case.locator(".cp-para--edit")
    assert areas.count() == 7
    areas.nth(0).fill("写错了")
    button(top, "保存").click()
    g.page.wait_for_timeout(WAIT)
    assert top.locator("[role=alert]").inner_text() == FAILED and areas.nth(0).input_value() == "写错了"
    areas.nth(0).fill("她是夜里到的。")
    areas.nth(4).fill("")
    # 去看别的再回来，没存的字还在
    button(top, "‹ 章节").click()
    case.locator("[data-chapter=c22].cp-row").click()
    assert areas.nth(0).input_value() == "她是夜里到的。"
    button(top, "保存").click()
    sent = did(g)
    assert [(e["index"], e["value"]) for e in sent["edits"]] == [(0, "她是夜里到的。"), (4, "")]
    assert case.locator("p.cp-para").count() == 6


def test_writing_can_be_stopped_and_a_broken_chapter_goes_on(show):
    g, case = show("writing")
    assert case.locator(".cp-caret").count() == 1
    assert "正在写" in case.locator(".cp-process__line").inner_text()
    assert case.locator(".sr-low__word").inner_text() == "正在写第 27 章"
    assert case.locator(".cp-para__op").count() == 0
    button(case.locator(".cp-read__top"), "停止").click()
    assert did(g)["type"] == "stop"

    g, case = show("broken")
    broke = case.locator(".cp-broke")
    assert "模型额度用完。已写的 190 字都在。" in broke.inner_text()
    button(broke, "从断的地方接着写").click()
    assert did(g) == {"type": "resume-chapter", "chapterId": "c27"}
    button(broke, "重写这一章").click()
    assert did(g) == {"type": "rewrite-chapter", "chapterId": "c27"}

    _, case = show("thinking")
    assert "想好以后，正文从这里开始出现" in case.locator(".cp-read__wait").inner_text()
    g, case = show("unwritten")
    button(case.locator(".cp-read__none"), "写这一章").click()
    assert did(g) == {"type": "write-chapter", "chapterId": "c27"}
    g, case = show("read-error")
    button(case, "重试").click()
    assert last(g) == {"how": "act", "type": "reload-chapter"}


def test_inbox_answers_in_place_and_filters(show):
    g, case = show("inbox")
    case.locator(".rv-stage--all").click()
    items = case.locator(".cp-it")
    assert items.count() == 4
    assert case.locator(".cp-chip").all_inner_texts() == ["等你定 3", "待决定 1", "问题 1", "待入库 1", "建议 1"]
    # 一批新内容：去掉一样的勾，只收勾着的
    batch = case.locator("[data-kind=new]")
    batch.get_by_role("checkbox", name="薇薇安").click()
    button(batch, "采纳 3 样").click()
    assert did(g) == {"type": "inbox", "id": "pending:3", "answer": {"key": "yes", "picks": ["p1", "s1", "r1"]}}
    case.get_by_role("radio", name="问题 1").click()
    assert items.count() == 1
    items.locator(".cp-it__title").click()
    assert last(g) == {"how": "go", "value": "chapter:c15"}
    button(items, "在对话中讨论").click()
    assert last(g) == {"how": "act", "type": "discuss-item", "id": "issue:1"}
    g.page.evaluate("window.__failNext = '这件事已经处理过了'")
    button(items, "解决").click()
    g.page.wait_for_timeout(WAIT)
    assert items.locator("[role=alert]").inner_text() == "这件事已经处理过了"
    assert ui_kit.greys_out(button(items, "解决"), clicks=2) or button(items, "解决").count() == 0
    assert did(g) == {"type": "inbox", "id": "issue:1", "answer": {"key": "fix"}}
    # 这一类处理完了，自己回到全部
    assert case.get_by_role("radio", name="等你定").get_attribute("aria-checked") == "true"
    items.filter(has_text="四位神").get_by_role("button", name="保留为伏笔", exact=False).click()
    assert did(g)["answer"] == {"key": "b"}

    _, case = show("inbox-empty")
    assert "还没有审过" in case.locator(".cp-empty").inner_text()


def test_reviews_are_shelved_by_stage_and_an_opinion_can_be_reworded(show):
    g, case = show("review")
    side, right = case.locator(".rv-side"), case.locator(".cp-inbox")
    # 左边每个阶段几件；一上来看的是头一件等他定的那一段
    assert (
        side.locator(".rv-stage--all .cp-badge").inner_text() == case.locator(".cp-tabs .cp-badge").inner_text() == "4"
    )
    assert [x.count() for x in (s.locator(".cp-badge") for s in side.locator("[data-stage]").all())] == [0, 1, 0]
    assert case.locator(".cp-chip").all_inner_texts() == ["等你定 3", "待决定 1", "问题 1", "报错 1", "建议 2"]

    # 改图的：采纳前的提醒一直看得见；合好的一章当场能看
    drop, merge = (case.locator(f"[data-todo='map:{x}']") for x in ("drop", "merge"))
    assert "删除后无法恢复" in drop.locator(".rv-warn").inner_text()
    assert "会影响第 18、19 章" in drop.locator(".rv-warn").inner_text()
    assert "两窝怪一天清完" in merge.locator(".rv-merged").inner_text()
    button(merge, "换成这一章").click()
    assert did(g) == {"type": "inbox", "id": "map:merge", "answer": {"key": "yes"}}

    # 写一句让 AI 改这一条：没交成字还在；改着的时候这一条不能点
    issue = case.locator("[data-kind=issue]")
    issue.get_by_role("button", name="第 19 章").click()
    assert last(g) == {"how": "go", "value": "chapter:c19"}
    button(issue, "修改").click()
    box = issue.locator("textarea")
    box.fill("同意，但保留其中一段")
    g.page.evaluate("window.__failNext = '现在改不了'")
    box.press("Enter")
    g.page.wait_for_timeout(WAIT)
    assert issue.locator("[role=alert]").inner_text() == "现在改不了"
    assert box.input_value() == "同意，但保留其中一段"
    issue.locator(".ui-say__go").click()
    assert did(g) == {"type": "inbox", "id": "issue:9", "answer": {"key": "revise", "text": "同意，但保留其中一段"}}
    assert "正在照你的话改这条意见" in issue.inner_text()
    assert issue.locator(".cp-it__acts").count() == 0

    # AI 改过的：换回来；后来又改过的不放按钮
    right.locator(".rv-fold--fix").click()
    fixes = right.locator(".rv-fix")
    assert [f.get_by_role("button", name="换回来").count() for f in fixes.all()] == [1, 0]
    button(fixes.first, "换回来").click()
    assert did(g) == {"type": "review-back", "id": "v2", "where": {"chapter_id": "c14", "round": 3, "index": 0}}
    assert "已换回原来的" in fixes.first.inner_text()

    # 审过的记录收着，点开翻旧账
    side.locator("[data-stage]").first.click()
    assert "这一段没有等你定的事" in right.inner_text()
    old = right.locator(".rv-batch")
    assert old.locator(".rv-old").count() == 0
    old.locator(".rv-batch__open").click()
    old.get_by_text("处理过的 2 件").click()
    assert old.locator(".rv-old em").all_inner_texts() == ["解决了", "忽略了"]
    side.locator("[data-stage]").nth(2).click()
    assert "这一段还没审过" in right.inner_text()


def test_a_running_review_says_what_it_does_and_can_be_stopped_and_gone_on(show):
    g, case = show("review-running")
    live = case.locator("[data-state=running]")
    assert "正在审 · 第 1 轮，最多 3 轮" in live.inner_text()
    assert "正在通读第 10～26 章" in live.inner_text()
    assert "正在审" in case.locator("[data-stage]").nth(1).inner_text()
    assert button(case, "审这一段").is_disabled()
    g.page.evaluate(
        "(n) => Object.assign(window.__scenes[n].reviews.data.at(-1), { step: 'revising', round: 1, at: 'c14' })",
        "review-running",
    )
    assert "正在改第 14 章" in live.inner_text()
    button(live, "停").click()
    assert did(g) == {"type": "review-stop", "jobId": "j2"}
    assert button(live, "正在停…").is_disabled()  # 等正在想的那一句回来，不能像没点着

    g, case = show("review-stopped")
    button(case, "接着审完").click()
    assert did(g) == {"type": "review-go-on", "id": "v2"}
    assert case.locator("[data-state=running]").count() == 1

    # 没审完的不算审过
    g, case = show("review-stopped")
    side = case.locator("[data-stage]").nth(1)
    assert "没审完" in side.inner_text() and side.locator(".rv-ok").count() == 0

    _, case = show("review-error")
    assert "连不上本机服务" in case.locator(".cp-inbox [role=alert]").inner_text()


def test_people_and_seeds_point_at_the_map(show):
    g, case = show("people")
    who = case.locator("[data-person='person:莎莎']")
    assert "出场 5 章 · 最近第 25 章" in who.inner_text()
    assert case.locator("[data-person='person:林烬'] .cp-lead").inner_text() == "主角"
    who.get_by_role("radio", name="主要人物").click()
    assert did(g) == {"type": "set-tier", "personId": "莎莎", "tier": "main"}
    assert who.get_by_role("radio", name="主要人物").get_attribute("aria-checked") == "true"
    # 点名字，图上圈出来
    button(who, "莎莎").click()
    assert "莎莎出场的章" in case.locator(".sr-chip--on").inner_text()
    assert case.locator(".sr-pin").count() == 5
    case.locator(".sr-chip--on").click()
    seed = case.locator("[data-seed=debt]")
    assert "第 15 章埋下 · 还没收" in seed.inner_text()
    button(seed, "第 15 章").click()
    case.locator(".sr-dot--on[data-chapter=c15]").wait_for()
    case.get_by_role("tab", name="章节").click()
    assert "cp-row--at" in case.locator("[data-chapter=c15].cp-row").get_attribute("class")  # 清单里跟着标出来
    case.get_by_role("tab", name="人物与伏笔").click()
    case.locator(".cp-find").fill("修女")
    assert case.locator(".cp-who").count() == 1

    g, case = show("people-error")
    button(case, "重试").click()
    assert last(g) == {"how": "act", "type": "reload-people"}


def test_a_stage_is_edited_beside_the_map(show):
    g, case = show("main")
    case.locator(".sr-rule").nth(2).click(position={"x": 60, "y": 10})  # 最后一段画到了框外，点看得见的这头
    panel = case.locator(".sr-panel")
    panel.get_by_role("button", name="阶段目标").click()
    area = panel.locator("textarea")
    area.fill("别让米薇尔输")
    area.press("Enter")
    assert did(g) == {"type": "edit-stage", "stageId": "s3", "cells": {"goal": "别让米薇尔输"}}
    panel.get_by_role("button", name="结尾").click()
    area.fill("写错了")
    area.press("Enter")
    g.page.wait_for_timeout(WAIT)
    assert panel.locator("[role=alert]").inner_text() == FAILED
    area.press("Escape")
    panel.get_by_role("button", name="阶段名").click()
    panel.locator("input").fill("考核")
    panel.locator("input").press("Enter")
    assert did(g)["cells"] == {"name": "考核"}
    # 还没写到的转折点能换、能删；改成舒缓，没写到的一起拿掉
    button(panel, "换一个：去掉这一个，由 AI 另提一个").click()
    assert did(g) == {"type": "swap-turn", "stageId": "s3", "index": 0}
    button(panel, "删除").click()
    assert did(g)["cells"] == {"turns": []}
    button(panel, "由 AI 建议").click()
    assert did(g) == {"type": "ask-turn", "stageId": "s3"}
    panel.get_by_role("radio", name="舒缓").click()
    assert did(g)["cells"] == {"pace": "舒缓", "turns": []}
    assert button(panel, "这个阶段到这里结束").count() == 0  # 一章都没写，还不能结束

    # 写完的：结尾能改；目标最后怎么样了不给他看
    case.locator(".sr-rule").nth(1).click()
    assert panel.get_by_role("button", name="结尾").count() == 1
    assert "办成" not in panel.inner_text()
    g.shot("故事卡页_阶段小块", case.locator(".g-frame"))


def test_crowded_and_long_names_stay_inside(show):
    for name in ("crowd", "long-names", "long-names-inbox", "people-narrow", "narrow", "lines"):
        g, case = show(name)
        frame = case.locator(".g-frame").bounding_box()
        for part in (".cp-head", ".cp-kg", ".sr", ".cp-low"):
            assert ui_kit.inside(case.locator(part).first.bounding_box(), frame, slack=2), (name, part)
        head = case.locator(".cp-head")
        assert head.evaluate("(e) => e.scrollWidth - e.clientWidth") <= 1, name
        assert case.locator(".cp-head__status").evaluate("(e) => e.scrollWidth - e.clientWidth") <= 1, name


def test_a_review_starts_on_the_chosen_stage_and_old_stages_say_so(show):
    g, case = show("review-old")
    first = case.locator("[data-stage]").first
    assert "升级以前写的，没审" in first.inner_text()
    first.click()
    assert "这一段是升级以前写的，没审过" in case.locator(".cp-inbox").inner_text()
    button(case, "审这一段").click()
    assert did(g)["type"] == "review-now"
    assert did(g)["stageId"] == first.get_attribute("data-stage")

    # 审过的那次：重写过没看的、用上的 Skill 写在下面，忽略过的建议能摆回来
    g, case = show("review")
    case.locator(".rv-stage--all").click()
    assert button(case, "审还没审过的").is_enabled()  # 重写过、上次跳过的那章还没审
    case.locator("[data-stage]").first.click()
    old = case.locator("[data-review=v1]")
    assert "第 4 章重写过，这次没看" in old.inner_text()
    assert old.locator(".ui-skills").inner_text().endswith("收尾检查")
    old.locator(".rv-batch__open").click()
    old.get_by_text("处理过的 2 件").click()
    assert old.get_by_role("button", name="恢复").count() == 1
    button(old, "恢复").click()
    assert did(g) == {"type": "review-restore", "id": "v1", "ideaId": "o2"}


def test_while_the_next_chapter_is_written_only_what_needs_the_card_waits(show):
    g, case = show("review-held")
    issue = case.locator("[data-kind=issue]")
    assert button(issue, "解决").is_disabled() and button(issue, "忽略").is_enabled()
    assert "正在写第 27 章" in case.locator(".rv-hold").inner_text()
    assert "AI 试了两次没改出来" in issue.locator(".rv-fail").inner_text()
    # 窄的时候按钮在字下面，字不被挤成一条
    text, acts = issue.locator(".cp-it__main").bounding_box(), issue.locator(".cp-it__acts").bounding_box()
    assert text["width"] > acts["width"] * 0.6 and acts["y"] >= text["y"] + text["height"] - 1
    g.page.evaluate("window.__scenes['review-held'].doing = ''")
    assert button(issue, "解决").is_enabled()  # 写完自己亮
    case.locator(".rv-stage--all").click()
    button(case.locator("[data-kind=new]"), "逐项修改").click()
    assert last(g) == {"how": "act", "type": "discuss-item", "id": "pending:5"}
